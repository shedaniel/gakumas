"""Live battle feed: a real battle (a road stage, later a produce exam) in the emulator's JSON shapes.

The player that drives the battle keeps a `LiveFeed` next to its mirror state and tells it what happened;
each call returns the bus message (`exam-live`, docs/architecture.md, Exam live feed) for the console's
assist view, and `publish` sends it. Nothing here searches: the feed shows the ranking the player already
computed.

    feed = LiveFeed("road", config, stage_turns(config), idol=…, stage=3, send=service.send)
    await feed.emit(feed.start, m.s)
    await feed.emit(feed.synced, m.s)                   # the screen was read: new hand, before the search
    await feed.emit(feed.decide, m.s, stats, a, took)   # stats: search.evaluate's, before the play
    await feed.emit(feed.played, m.s, a, before)        # once the play landed and the mirror applied it
    await feed.emit(feed.end, m.s, result="合格", rank=2)

`emit` never raises: a failure to build or send a message is logged and the battle goes on.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable

from gk.proto import envelope

from .sim import REST, State, is_drink_action
from .stage import (
    _action_label,
    battle_view,
    catalogue,
    icon_url,
    prediction,
    project,
    rank_rows,
    stage_items,
    unparsed,
)

log = logging.getLogger("gk.exam.live")

TOPIC = "exam-live"
SOURCES = ("road", "produce")


def _turn_type(s: State) -> str:
    t = min(s.turn, s.max_turns)
    return (s.turn_types[t - 1] if 0 < t <= len(s.turn_types) else "") or "?"


class LiveFeed:
    def __init__(self, source: str, config: dict, stage: dict, idol: str | None = None, stage_no=None,
                 send: Callable[[str], Awaitable[None]] | None = None):
        self.source = source
        self.config = config
        self.stage = stage  # stage_turns form {mults, turns}; replace it when the player restages
        self.idol = idol
        self.stage_no = stage_no
        self.send = send
        self.active = False
        self.history: list[dict] = []
        self.log: list[dict] = []
        self.recommend: dict | None = None
        self.last_played: dict | None = None
        self.projection: dict | None = None   # the decided play's per-turn score projection (stage.project)
        self._rules: dict = {}
        self._last_view: dict | None = None
        self._items: list[dict] = []
        self._unparsed: list[str] = []
        self._entries: dict = {}
        try:
            self._items = stage_items(config)
            _, self._entries = catalogue()
        except Exception:
            log.exception("live feed: stage items / catalogue")

    # ── messages ──

    def _view(self, s: State) -> dict:
        if not self._unparsed:
            self._unparsed = unparsed(s, self.config)
        v = battle_view(s, self.config, self.stage, self._items, self._entries, self._unparsed, self._rules)
        # The turn ended (a SKIP, or the last play): the hand shown is what is left of it, not 不可 cards;
        # the console says so until the next screen read (`synced`) brings the new hand.
        v["turn_over"] = bool(s.turn_over and not s.done)
        return {"id": None, "seed": None, **v, "log": self.log, "can_undo": False, "timeline": self.timeline(s),
                "projection": None if s.done else self.projection}

    def timeline(self, s: State) -> list[dict]:
        """The emulator's timeline shape: one point per play so far, then the current position."""
        out = [{"move": h["move"], "turn": h["turn"], "type": h["type"], "score": h["score"], "pred": h["pred"]}
               for h in self.history if not h["pending"]]
        cur = next((h for h in self.history if h["pending"]), None)
        out.append({"move": len(out), "turn": min(s.turn, s.max_turns), "type": _turn_type(s), "score": s.score,
                    "pred": cur["pred"] if cur else None})
        return out

    def _payload(self, s: State | None, active: bool, **extra) -> dict:
        p = {"active": active, "source": self.source, "idol": self.idol, "stage": self.stage_no,
             "updated": time.time(), "view": None, "recommend": self.recommend, "played": self.last_played,
             "history": [{k: v for k, v in h.items() if k != "pred"} for h in self.history], **extra}
        if s is not None:
            try:
                self._last_view = self._view(s)
            except Exception:
                log.exception("live feed: view")
        if self.config.get("drink_reserve"):
            p["drink_reserve"] = self.config["drink_reserve"]
        p["view"] = self._last_view
        return p

    def start(self, s: State) -> dict:
        """The battle was read and the mirror built: no ranking yet."""
        self.recommend, self.last_played, self.active, self.projection = None, None, True, None
        return self._payload(s, True, event="start")

    def decide(self, s: State, stats: dict, action: int, took: float | None = None) -> dict:
        """The player ranked the plays (search.evaluate or evaluate_spread output, on `s` before the play)
        and is about to play `action`. A decision not followed by `played` (the tap did not land) is
        replaced by the next one."""
        try:
            ranked = rank_rows(s, stats)
        except Exception:
            log.exception("live feed: ranking")
            ranked = []
        self.recommend = {"ranked": ranked, "objective": getattr(stats, "objective", "mean"),
                          "took": round(took, 3) if took is not None else None}
        try:
            self.projection = project(s, stats, action)
        except Exception:
            log.exception("live feed: projection")
            self.projection = None
        key, name = _action_label(s, action)
        row = next((r for r in ranked if r["action"] == key), None)
        self.last_played = {"action": key, "name": name, "best": bool(ranked) and ranked[0]["action"] == key}
        if self.history and self.history[-1]["pending"]:
            self.history.pop()
        self.history.append({
            "move": sum(not h["pending"] for h in self.history), "turn": min(s.turn, s.max_turns),
            "type": _turn_type(s), "action": key, "name": name, "score": s.score,
            "predicted": row["mean"] if row else None, "p10": (row or {}).get("p10"), "p90": (row or {}).get("p90"),
            "pending": True, "pred": prediction(row),
        })
        return self._payload(s, True, event="decide")

    def synced(self, s: State) -> dict:
        """The player read the screen and synced the mirror (new hand, statuses), before it searches: the
        view updates at once; the last ranking no longer applies, so it is dropped until `decide`."""
        self.recommend, self.projection = None, None
        return self._payload(s, True, event="synced")

    def played(self, s: State, action: int, before: State | None = None) -> dict:
        """The play landed (`action` may differ from the decision: a fallback SKIP). Call after the
        mirror applied it, with `s` the state after (published at once, so the view follows the game) and
        `before` the state before when `action` indexes a card that left the hand."""
        ref = before or s
        key, name = _action_label(ref, action)
        if self.history and self.history[-1]["pending"]:
            h = self.history[-1]
            if h["action"] != key:  # not what was ranked: its prediction does not apply
                h.update(action=key, name=name, predicted=None, p10=None, p90=None, pred=None)
                self.last_played = {"action": key, "name": name, "best": False}
            h["pending"] = False
        if action == REST:
            card, kind = {}, "rest"
        elif is_drink_action(action):
            card, kind = {"name": name}, "drink"
        else:
            card, kind = {"name": name, "icon": icon_url(self._entries.get(name))}, "play"
        self.log.append({"turn": min(ref.turn, s.max_turns), "text": name, "kind": kind, **card})
        return self._payload(s, True, event="played")

    def end(self, s: State | None, result: str | None = None, rank: int | None = None) -> dict:
        """The battle is over: `result` as the player reports it (合格 / 不合格, or why it stopped: failed,
        cancelled), our final rank when known. `s` None (no state at hand) repeats the last view."""
        self.active, self.projection = False, None
        if self.history and self.history[-1]["pending"]:
            self.history.pop()
        score = s.score if s is not None else (self._last_view or {}).get("score")
        return self._payload(s, False, result=result, rank=rank, score=score, event="end")

    async def emit(self, fn: Callable[..., dict | None], *args, **kw) -> None:
        """`await feed.emit(feed.decide, s, stats, a, took)`: call one of the methods above and publish what
        it returns. Never raises, so a player can call it inline."""
        try:
            payload = fn(*args, **kw)
        except Exception:
            log.exception("live feed: %s", getattr(fn, "__name__", fn))
            return
        await self.publish(payload)

    async def publish(self, payload: dict | None) -> None:
        if payload is None or self.send is None:
            return
        try:
            await self.send(envelope(TOPIC, payload))
        except Exception:
            log.exception("live feed: send")


def idle() -> dict:
    """What GET /api/exam/live returns before any battle was seen."""
    return {"active": False, "source": None, "updated": None, "view": None, "recommend": None, "played": None,
            "history": []}
