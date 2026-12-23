"""The road agent's battle traces (data/road/traces), listed and replayed in the engine.

Each `<idol>-<stage>-<start>.jsonl` holds one row per play (gk.agent.road.trace; docs/architecture.md, Battle
traces), and newer ones a `<same name>.config.json` stage config snapshot. Traces from before 2026-12-09 have
`x` for the stage and no snapshot.

    listing(d)                  # one summary per trace, newest first, cached on (mtime, size)
    find(d, name)               # the file of a listed trace (never a path built from input)
    config_for(path, stages)    # (config, info): the snapshot, else the stage file, else a guess for an -x- trace
    run(rows, config)           # the whole battle free-running in the engine (tools/exam/replay.py's rules)
    replay(rows, config)        # run() as the console's step list (GET /api/road/traces/{name}/replay)
    resume_state(rows, config)  # the road agent's mirror after the last row, for a battle resumed in this trace

The trace-reading helpers tools/exam/fidelity.py uses (Mirror, played, answers, clean, STATUS) live here too, so
the console, fidelity.py and replay.py read a trace the same way. Nothing here writes.
"""
from __future__ import annotations

import collections
import copy
import json
import random
import re
from pathlib import Path

from . import search, sim
from .compiler import compile_stage
from .rulelang import stage_rules
from .stage import (TYPES, _cards, _snap, battle_view, catalogue, icon_url, observed_turn_type, stage_items, stage_turns,
                    turn_mults, unparsed)

NAME = re.compile(r"^(?P<idol>.+)-(?P<stage>\d+|x)-(?P<start>\d+)\.jsonl$")
RESUME_GAP = 120.0  # seconds between two rows of one file that mean the battle was cut off and resumed

# status list name → (engine attribute or buff key, which number to compare); only the statuses the road
# agent reads (road.STATUS_NAMES), so a status missing from the list really is 0
STATUS = {
    "集中": ("focus", "n"), "好印象": ("impression", "n"), "やる気": ("motivation", "n"),
    "好調": ("good", "turns"), "絶好調": ("perfect", "turns"), "全力値": ("fullpower", "n"),
    "消費体力減少": ("tbuff:half_cost", "turns"), "消費体力増加": ("tbuff:double_cost", "turns"),
    "消費体力削減": ("cost_cut", "n"), "不調": ("tbuff:bad", "turns"), "不安": ("tbuff:anxiety", "turns"),
    "低下状態無効": ("debuff_immune", "n"),
    "パラメータ上昇量増加": ("pct:score_boost", "pct"), "パラメータ上昇量減少": ("pct:score_down", "pct"),
    "好印象強化": ("pct:boost_impression", "pct"),
}


def fold(name: str) -> str:
    """A card name with the kanji 一 after katakana read as the long vowel ー and spaces dropped (P図鑑 spells
    the base cards 虹色ドリーマ一 and スタンドプレ一 so; road.name_key does the same)."""
    return re.sub(r"(?<=[ァ-ヶ])[一—―−]", "ー", name).replace(" ", "").replace("＋", "+")


def _pile_name(n: str, held: set[str]) -> str:
    """The name of the pile card a hand read `n` means, when no pile card has that exact name: the same name
    folded (虹色ドリーマー for 虹色ドリーマ一); a base card P図鑑 spells with 一 that the hand read gave as the
    + card (the road agent matches the battle's 「虹色ドリーマー」 to the catalogue, where 「虹色ドリーマー+」 is the
    closer spelling: 藤田ことね-24 traces, whose memory holds 虹色ドリーマ一, 好印象+1, read as 虹色ドリーマー+, 好印象+4);
    a short read (シュプレヒコール for シュプレヒコール+): the card it starts. Else `n`."""
    f = fold(n)
    for h in sorted(held):
        if fold(h) == f:
            return h
    if f.endswith("+"):
        for h in sorted(held):
            if fold(h) == f[:-1] and fold(h) != h.replace(" ", "") and fold(h + "+") not in {fold(x) for x in held}:
                return h
    return next((h for h in sorted(held) if h.startswith(n)), n)


def in_hand(s: sim.State, hand: list[int], name: str) -> int | None:
    """The hand card a trace's play name means (the same matching as `Mirror.sync_hand`), or None."""
    want = _pile_name(name, {s.cards[x].name for x in hand}) if all(s.cards[x].name != name for x in hand) else name
    return next((x for x in hand if s.cards[x].name == want), None)


def status_value(s: sim.State, key: str) -> float:
    if key.startswith("tbuff:"):
        return s.tbuff.get(key[6:], 0)
    if key.startswith("pct:"):
        return sum(v for v, _ in s.pct.get(key[4:], ()))
    if key == "cost_cut":
        return max(0, s.cost_cut)
    return getattr(s, key)


_DURATION_SUFFIX = re.compile(r"(?<=\d)\s*[タ夕](?:[ー\-−―─一][ンソ]?|[ンソ])?(?=$|\s)")


def duration_line(line):
    line = re.sub(r"(?<=\d)\s+(?=\d+(?:\s+\d+)*\s*[タ夕])", "", line)
    return _DURATION_SUFFIX.sub("ターン", line)


def observed_buff(s, key, info, *, pending=None):
    """Compare against the post-action state, which already paid costs and ticked durations."""
    timed = key in ("good", "perfect")
    stack = key in ("impression", "motivation", "focus")
    prior = pending.pop(key, None) if (timed or stack) and pending is not None else None
    line = duration_line(info.get("line") or "")
    value = read_value(info, "turns" if timed else "n")
    if timed and line:
        match = re.fullmatch(r"(\d+)\s*ターン", line.strip())
        if not match:
            return None
        value = int(match[1])
    if type(value) is not int or value < 0 or info.get("ambiguous"):
        return None
    current = getattr(s, key)
    # A single list OCR cannot undo a known spend or erase a long stack.
    # Allow a one-turn boundary and independent HUD corroboration.
    turn = getattr(s, "turn", 0)
    if (not current or abs(current - value) <= 1 or info.get("corroborated")
            or (turn <= 1 and not (timed and current >= 10))):
        return value

    # A simulated extra/missed trigger can drift durations or stacks across turns.
    # Require two consecutive turns with consistent errors (within one tick/point).
    # Never use this to clear a buff, or to shorten a double-digit timed stack.
    if pending is not None and value > 0:
        error = current - value
        if timed and line and value < current:
            if current < 10 and prior and prior[0] == turn - 1 and abs(prior[1] - error) <= 1:
                return value
            pending[key] = (turn, error)
        elif stack:
            if prior and prior[0] == turn - 1 and abs(prior[1] - error) <= 1:
                return value
            pending[key] = (turn, error)
    return None


def read_value(d: dict, which: str) -> int | None:
    if which == "turns" and (line := d.get("line")):
        if match := re.search(r"(\d+)\s*ターン", duration_line(line)):
            return int(match[1])
    v = d.get(which)
    return d.get("n") if v is None else v


class Mirror:
    """The engine state kept in step with a trace, as the road agent's mirror does."""

    def __init__(self, config: dict, first_turn: int):
        deck, lib = _cards(config)
        self.duration_errors = {}
        self.rng = random.Random(0)
        st = stage_turns(config)  # {mults: per type, turns: [type]}; old per-turn files too
        mults = turn_mults(st)
        types = [t if t in TYPES else "" for t in st["turns"]]
        self.known = dict(st["mults"])
        lesson = bool(config.get("is_lesson"))
        self.s = s = sim.new_state(
            deck, mults, int(config.get("stamina") or 30), self.rng, lib=lib, start=False,
            max_stamina=int(config.get("max_stamina") or 0) or None, is_lesson=lesson,
            clear_score=config.get("clear_score") if lesson else None,
            perfect_score=config.get("perfect_score") if lesson else None,
            drinks=[sim.load_drinks().get(name) for name in config.get("drinks") or ()],
        )
        if config.get("battle_utility"):
            sim.set_battle_utility(s, config["battle_utility"])
        s.deck, s.hand = list(range(len(deck))), []
        s.turn = first_turn
        events, items, _ = stage_rules(config)
        sim.init_observed_stage(s, config, events, items, types, int(config.get("extra_draw") or 0), self.rng)
        self.challenge = bool(config["rules"].get("challenge"))

    def observe_turn(self, row: dict, turn: int | None = None) -> None:
        """This turn's type and multiplier as the HUD shows them (the schedule read can miss a turn). The
        schedule's % for that type wins over the HUD's (a misread digit), when the schedule has it."""
        s = self.s
        t = (turn or s.turn) - 1
        if row.get("turn") and row.get("turns_left") == 1:  # an added turn: played after N, at dial 1
            total = row["turn"]
            if total > s.max_turns:
                s.mults = s.mults + [s.mults[-1]] * (total - s.max_turns)
                if s.turn_types:
                    s.turn_types = s.turn_types + [s.turn_types[-1]] * (total - s.max_turns)
                s.max_turns = total
        scheduled = s.turn_types[t] if 0 <= t < len(s.turn_types) else None
        kind = observed_turn_type(scheduled, row.get("type"), row.get("mult"), self.known)
        mult = self.known.get(kind) or (row.get("mult") or 0) / 100
        if mult and 0 <= t < len(s.mults):
            s.mults[t] = mult
        if kind in TYPES:
            while len(s.turn_types) <= t:
                s.turn_types.append("")
            s.turn_types[t] = kind

    def end_turn(self) -> None:
        s = self.s
        sim.end_turn(s, self.rng)
        s.deck += s.hand
        s.hand = []
        s.whim = {}

    def sync_hand(self, names: list[str]) -> list[int]:
        s = self.s
        s.deck += s.hand
        s.hand = []
        out = []
        for n in names:
            piles = (s.deck, s.discard, s.removed, s.held)
            if not any(s.cards[i].name == n for p in piles for i in p):
                n = _pile_name(n, {s.cards[i].name for p in piles for i in p})
            pool = next((p for p in piles if any(s.cards[i].name == n for i in p)), None)
            if pool is None:
                card = s.lib.get(n)
                if card is None:
                    continue
                out.append(sim._new_card(s, card))
                continue
            i = next(i for i in pool if s.cards[i].name == n)
            pool.remove(i)
            out.append(i)
        s.hand = out
        return out

    def sync(self, row: dict, statuses: bool) -> None:
        s = self.s
        hud = row["hud"]
        if hud.get("hp") is not None:
            s.stamina = hud["hp"]
            s.max_stamina = max(s.max_stamina, s.stamina)
        if hud.get("genki") is not None:
            s.genki = hud["genki"]
        if hud.get("score") is not None:
            s.score = hud["score"]
        st = row.get("statuses")
        if not statuses or st is None:
            return
        for name, (key, which) in STATUS.items():
            # Match live Mirror.sync_status. The engine spends and ticks these itself.
            # Only an observed number (including an explicit zero) overrides the model.
            if name not in st and (key in ("good", "perfect", "focus", "impression", "motivation")
                                   or (self.challenge and key == "pct:score_boost")):
                continue
            v = read_value(st[name], which) if name in st else 0
            if key in ("good", "perfect", "focus", "impression", "motivation"):
                v = observed_buff(s, key, st[name], pending=getattr(self, "duration_errors", None))
            if v is None:
                # Permanent/∞-turn turn-buffs (e.g. 不安/不調 with empty line on stages 23/26/27)
                if key.startswith("tbuff:") and name in st and not (st[name].get("line") or "").strip():
                    v = 99
                else:
                    continue
            if key.startswith("tbuff:"):
                if v:
                    s.tbuff[key[6:]] = v
                else:
                    s.tbuff.pop(key[6:], None)
            elif key.startswith("pct:"):
                if v:
                    s.pct[key[4:]] = ((v, st[name].get("turns")),)
                else:
                    s.pct.pop(key[4:], None)
            else:
                setattr(s, key, v)
        # Sync extra stage debuffs (stages 23/26/27) and preserve application order for LIFO debuff_cure
        extra_order = []
        for raw_name, info in st.items():
            clean_name = raw_name.lstrip("?")
            if clean_name == "スランプ":
                s.tbuff["slump"] = read_value(info, "turns") or 99
                extra_order.append("slump")
            elif clean_name == "パラメータ上昇量減少":
                extra_order.append("score_down")
            elif clean_name == "不調":
                extra_order.append("bad")
            elif clean_name == "緊張":
                v = read_value(info, "n") or 0
                if v:
                    s.pct["nervous"] = ((v, None),)
                    extra_order.append("nervous")
            elif clean_name == "体力回復無効":
                s.tbuff["no_heal"] = read_value(info, "turns") or 99
                extra_order.append("no_heal")
            elif clean_name == "不安":
                extra_order.append("anxiety")
            elif clean_name == "弱気":
                v = read_value(info, "n") or 0
                if v:
                    s.pct["timid"] = ((v, None),)
                    extra_order.append("timid")
            elif clean_name == "元気増加無効":
                s.tbuff["no_genki"] = read_value(info, "turns") or 99
                extra_order.append("no_genki")
            elif clean_name == "消費体力追加":
                v = read_value(info, "n") or 0
                if v and s.cost_cut >= 0:
                    s.cost_cut = -v
                extra_order.append("cost_add")
            elif clean_name in ("手札減少", "手札减少"):
                v = read_value(info, "n") or 1
                s.pct["hand_down"] = ((v, read_value(info, "turns") or 99),)
                extra_order.append("hand_down")
            elif "スキルカード使用不可" in clean_name:
                dk = "no_active" if "アクティブ" in clean_name else "no_mental" if "メンタル" in clean_name else "no_card"
                s.tbuff[dk] = read_value(info, "turns") or 99
                extra_order.append(dk)
        if extra_order and not s.debuff_order:
            s.debuff_order = extra_order
        if "スキルカード使用数追加" in st:
            s.plays_left = 1 + (st["スキルカード使用数追加"].get("n") or 0)


def _hp_ceiling(rows: list[dict], config: dict) -> int:
    return max(int(config.get("max_stamina") or config.get("stamina") or 30),
               rows[0]["hud"].get("hp") or 0 if rows else 0)


def clean(rows: list[dict], max_hp: int) -> None:
    """Drop HUD reads that cannot be right: a score off the longest non-decreasing run of scores (a score
    never drops, so a misread digit shows up as a dip or a spike), 体力 above the maximum."""
    idx = [i for i, r in enumerate(rows) if r["hud"].get("score") is not None]
    vals = [rows[i]["hud"]["score"] for i in idx]
    best: list[int] = []   # longest non-decreasing subsequence, O(n²) is fine for a battle
    prev = [-1] * len(vals)
    length = [1] * len(vals)
    for j in range(len(vals)):
        for k in range(j):
            if vals[k] <= vals[j] and length[k] + 1 > length[j]:
                length[j], prev[j] = length[k] + 1, k
    if vals:
        j = max(range(len(vals)), key=lambda x: length[x])
        while j >= 0:
            best.append(j)
            j = prev[j]
    keep = {idx[j] for j in best}
    for i in idx:
        if i not in keep:
            rows[i]["hud"]["score"] = None
    for r in rows:
        if r["hud"].get("hp") is not None and not 0 <= r["hud"]["hp"] <= max_hp:
            r["hud"]["hp"] = None


def misplay(row: dict, nxt: dict | None) -> dict | None:
    """The next row's `misplay` for the play at `row` (the road agent found the tap played another card),
    unless the hands contradict it: in the same turn, the card it says was played is still in the next hand
    as often as before while the card meant left it. The agent's check (`which_landed`) compares its mirror
    with a HUD read, so a mirror already off, or a HUD read before the animation ends, can blame the wrong
    card: 16 of the 22 same-turn misplays in the 2026-12-09 traces are contradicted this way (氷渡香名江-24
    T1, five battles: 大胆不敵+ left the hand and the next turn showed its 集中+6 / 好調+4, but the misplay
    named 表情の基本, still in hand)."""
    mis = (nxt or {}).get("misplay")
    if not mis or mis.get("meant") != row["play"]:
        return None
    if (nxt.get("turn") is not None and nxt.get("turn") == row.get("turn") and "hand" in row and "hand" in nxt
            and not nxt.get("hand_partial")):   # a partial read may just have missed the meant card
        had, has = collections.Counter(row["hand"]), collections.Counter(nxt["hand"])
        other, meant = mis.get("played"), row["play"]
        if had[other] and has[other] >= had[other] and has[meant] < had[meant]:
            return None
    return mis


def played(row: dict, nxt: dict | None) -> str | None:
    """The card the trace says was played at `row` ("SKIP" for a rest), or None when it stayed in the
    next hand (a missed tap); the next row's `misplay` (the road agent found the tap played another card)
    wins unless the hands contradict it (`misplay`)."""
    p = row["play"]
    mis = misplay(row, nxt)
    if mis:
        return mis["played"]
    # A confirmed drink normally leaves the same cards in the same turn.
    if p == "SKIP" or (p or "").startswith("drink:") or nxt is None or nxt["turn"] != row["turn"]:
        return p
    if collections.Counter(nxt["hand"])[p] < collections.Counter(row["hand"])[p]:
        return p
    return None


def answers(row: dict, nxt: dict | None) -> tuple:
    """The popup answers to force on the play at `row` (sim.State.forced; card names, None for none): the
    row's `choices`, or the next row's `misplay` ones when the tap played another card (the same tiles
    named other cards then)."""
    mis = misplay(row, nxt)
    got = mis.get("choices") if mis and "choices" in mis else row.get("choices")
    return tuple(None if c == "なし" else c for _, c in got or ())


# ───────────────────────────── files ─────────────────────────────

def traces_dir() -> Path:
    from gk.config import CONFIG
    return CONFIG.data / "road" / "traces"


MARKS = ("resume", "final")  # the `kind`s of the rows that are not plays


def read_file(p: Path) -> tuple[list[dict], list[dict]]:
    """(play rows, marks) of a trace. A mark is a non-play row (`kind` resume or final, written since
    2026-12-10) with `at` added: the number of play rows before it. A line that does not parse (the one being
    written) is left out."""
    out: list[dict] = []
    marks: list[dict] = []
    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("kind") in MARKS:
            marks.append({**r, "at": len(out)})
        elif isinstance(r.get("hud"), dict) and isinstance(r.get("turn"), int):
            out.append(r)
    return game_turns(out), marks


def game_turns(rows: list[dict]) -> list[dict]:
    """The rows with `turn` in the game's own numbering, the one its schedule, stage events and turn types
    use; the road agent's count is kept as `turn_agent`. The game's turn is N − dial + 1, N the scheduled
    turn count: a ターン追加 never moves the dial (turns left) or the schedule, and the added turns are played
    after turn N, the dial staying at 1 (docs/architecture.md, Added turns). Before 2026-12-10 the agent took
    any hand change under a dial that did not drop for an added turn (a missed tap, a redraw within the turn,
    a stale dial read) and counted one more turn from there on, so its `turn` ran ahead of the game's.

    Rows whose dial read lower than the row before are placed by it. Rows in between (the dial held, or not
    read) are placed by the agent's own turn changes only when their count from one drop to the next equals
    the turns the dial moved (then a stale read hid a real turn change); otherwise they stay at the last
    drop's turn. A held row whose HUD turn type differs from the row before's is a new turn whatever the
    count (up to the next drop's turn). Rows at dial 1 count the agent's turn changes from N on (the added
    turns)."""
    out = [dict(r, turn_agent=r.get("turn_agent", r["turn"])) for r in rows]
    if not out:
        return out
    known = [r["turn_agent"] + r["turns_left"] - 1 for r in out if r.get("turns_left")]
    if not known:
        return out
    n = min(known)
    dial = [n - r["turns_left"] + 1 if r.get("turns_left") else None for r in out]
    moved = [i > 0 and out[i]["turn_agent"] > out[i - 1]["turn_agent"] for i in range(len(out))]
    out[0]["turn"] = dial[0] if dial[0] is not None else out[0]["turn_agent"]
    p = 0  # the last row placed by its dial
    for i in range(1, len(out) + 1):
        if i < len(out) and (dial[i] is None or dial[i] <= out[p]["turn"]):
            continue  # held: placed once the next drop (or the end) is known
        held = range(p + 1, i)
        if i < len(out):
            out[i]["turn"] = last = dial[i]
            agree = sum(moved[j] for j in range(p + 1, i + 1)) == dial[i] - out[p]["turn"]
        else:
            agree, last = out[p].get("turns_left") == 1, None
        t = out[p]["turn"]
        for j in held:
            retyped = out[j].get("type") in TYPES and out[j - 1].get("type") in TYPES and out[j]["type"] != out[j - 1]["type"]
            t += retyped or (agree and moved[j])
            out[j]["turn"] = t = t if last is None else min(t, last)
        p = i
    return out


def read_rows(p: Path) -> list[dict]:
    """The play rows of a trace (read_file without the marks)."""
    return read_file(p)[0]


def after(rows: list[dict], marks: list[dict], i: int) -> dict | None:
    """The record written right after play row `i`: a mark at i + 1, else row i + 1, else None."""
    return next((k for k in marks if k["at"] == i + 1), None) or (rows[i + 1] if i + 1 < len(rows) else None)


def landed(rows: list[dict], marks: list[dict], i: int) -> bool | None:
    """Whether row i's tap played the card meant, as the next read confirmed: the next record's `prev_landed`.
    None when not recorded (a trace before 2026-12-10, the last play before a cut or the battle's end)."""
    nxt = after(rows, marks, i)
    return None if nxt is None else nxt.get("prev_landed")


def final_mark(marks: list[dict]) -> dict | None:
    return next((k for k in reversed(marks) if k.get("kind") == "final"), None)


def snapshot_path(p: Path) -> Path:
    return p.with_name(p.name[: -len(".jsonl")] + ".config.json")


def state_snapshot_path(p: Path) -> Path:
    return p.with_name(p.name[: -len(".jsonl")] + ".state.json")


def resumes(rows: list[dict], marks: list[dict] = ()) -> list[int]:
    """Row indexes where the battle went on after a cut (game exit, a restart): a resume mark before the row,
    or, for traces without marks, a gap of RESUME_GAP s or more since the last row, or the turn going back."""
    out = {k["at"] for k in marks if k.get("kind") == "resume" and 0 < k["at"] < len(rows)}
    for i in range(1, len(rows)):
        a, b = rows[i - 1], rows[i]
        if ((b.get("t") or 0) - (a.get("t") or 0) >= RESUME_GAP
                or b.get("turn_agent", b["turn"]) < a.get("turn_agent", a["turn"])):
            out.add(i)
    return sorted(out)


def scheduled_turns(rows: list[dict]) -> int | None:
    """The stage's scheduled turn count N, without the added turns (rows in the game's numbering)."""
    return min((r["turn"] + r["turns_left"] - 1 for r in rows if r.get("turns_left")), default=None)


def total_turns(rows: list[dict]) -> int | None:
    for r in reversed(rows):
        if r.get("turns_left"):
            return r["turn"] + r["turns_left"] - 1
    return None


def summarize(p: Path, rows: list[dict], marks: list[dict] = ()) -> dict:
    m = NAME.match(p.name)
    last = rows[-1] if rows else {}
    first = rows[0] if rows else {}
    kept = [{"hud": dict(r["hud"])} for r in rows]
    clean(kept, 10 ** 6)
    hud = next((r["hud"]["score"] for r in reversed(kept) if r["hud"].get("score") is not None), None)
    mirror = next(((r.get("sim_after") or {}).get("score") for r in reversed(rows)
                   if (r.get("sim_after") or {}).get("score") is not None), None)
    memset = next((r["memset"] for r in rows if isinstance(r.get("memset"), dict)), None)
    complete = bool(rows) and first.get("turn") == 1 and (last.get("turns_left") or 99) <= 1
    return {
        "name": p.name, "idol": m["idol"], "stage": None if m["stage"] == "x" else int(m["stage"]),
        "started": int(m["start"]), "mtime": int(p.stat().st_mtime), "rows": len(rows),
        "first_turn": first.get("turn"), "last_turn": last.get("turn"), "total_turns": total_turns(rows),
        "turns": len({r["turn"] for r in rows}), "last_hud": hud, "last_mirror": mirror,
        "config": snapshot_path(p).is_file(), "memset": (memset or {}).get("key"), "complete": complete,
        "resumes": len(resumes(rows, marks)), "misplays": sum(1 for r in rows if r.get("misplay")),
        "choices": sum(1 for r in rows if r.get("choices")),
        "missed": sum(1 for i in range(len(rows)) if landed(rows, marks, i) is False),
        "partial_hands": sum(1 for r in rows if r.get("hand_partial")),
        "final": _final_out(final_mark(marks)),
    }


def _final_out(k: dict | None) -> dict | None:
    """A final mark as the API gives it: {result, score, rank, rivals, mirror, t}, or None without one."""
    return None if k is None else {f: k.get(f) for f in ("result", "score", "rank", "rivals", "mirror", "t")}


_summaries: dict[Path, tuple[tuple, dict]] = {}


def listing(d: Path) -> list[dict]:
    """One summary per trace file, newest first; each parsed once per (mtime, size, snapshot)."""
    out = []
    for p in d.glob("*.jsonl") if d.is_dir() else []:
        if not NAME.match(p.name) or not p.is_file():
            continue
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size, snapshot_path(p).is_file())
        hit = _summaries.get(p)
        if hit is None or hit[0] != sig:
            try:
                hit = (sig, summarize(p, *read_file(p)))
            except (OSError, ValueError):
                continue
            _summaries[p] = hit
        out.append(hit[1])
    out.sort(key=lambda x: (-x["started"], x["name"]))
    return out


def find(d: Path, name: str) -> Path | None:
    """The trace file called `name` (with or without .jsonl), only when it is one of the files in `d`."""
    if not name.endswith(".jsonl"):
        name += ".jsonl"
    if not NAME.match(name) or not d.is_dir():
        return None
    return next((p for p in d.glob("*.jsonl") if p.name == name and p.is_file()), None)


# ───────────────────────────── stage config ─────────────────────────────

def _stage_files(stages: Path) -> list[Path]:
    return sorted(stages.glob("*.json")) if stages.is_dir() else []


def _deck_names(config: dict) -> set[str]:
    return set(config.get("deck") or [])


def deck_missing(rows: list[dict], config: dict) -> list[str]:
    """Card names in the trace's hands that the config's deck does not hold (not even as a longer name):
    another deck (a different memory set) or a card made in battle."""
    deck = _deck_names(config)
    seen = dict.fromkeys(n for r in rows for n in r.get("hand") or [])
    return [n for n in seen if n not in deck and not any(d.startswith(n) for d in deck) and n != "眠気"]


def _fit(rows: list[dict], config: dict) -> tuple[int, int, int, int] | None:
    """How badly a stage config fits a trace, lower is better: (turn count and turn types that disagree with
    the HUD, type multipliers off by more than 1%, hand cards its deck lacks, turns it has as "?"). None for a
    config that does not read."""
    try:
        st = stage_turns(config)
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    total = scheduled_turns(rows)
    wrong = int(total is not None and len(st["turns"]) != total)
    unknown = 0
    mults: dict[str, float] = {}
    for r in rows:
        t = min(r["turn"], total or r["turn"]) - 1
        have = st["turns"][t] if 0 <= t < len(st["turns"]) else None
        if have is None:
            wrong += 1
            continue
        if have in TYPES and r.get("type") in TYPES and have != r["type"]:
            wrong += 1
        unknown += have not in TYPES
        if r.get("type") in TYPES and r.get("mult"):
            mults[r["type"]] = r["mult"] / 100
    off = sum(1 for k, v in mults.items() if abs((st["mults"].get(k) or 0) - v) > 0.01 * v)
    return wrong, off, len(deck_missing(rows, config)), unknown


def config_for(p: Path, rows: list[dict], stages: Path, key: str | None = None) -> tuple[dict | None, dict]:
    """The stage config to replay trace `p` with, and where it came from: `info` {source, key, note,
    candidates, deck_missing}. `source` is
      chosen    `key`, a stage file named by the caller
      snapshot  `<trace>.config.json`, the config as that battle read it
      stage     data/road/stages/<idol>-<stage>.json: overwritten by every battle of that stage, so it may differ
      guess     an -x- trace (stage unknown): the idol's stage file whose turn count, turn types and type
                multipliers all match the HUD's, the one whose deck holds the most of the trace's hand cards
      none      nothing fits
    `candidates` are all the idol's stage files, best fit first, as {key, fit} (`fit` true when it would have been
    guessed)."""
    m = NAME.match(p.name)
    idol, stage_no = m["idol"], m["stage"]
    files = {f.stem: f for f in _stage_files(stages)}
    fits = []
    for stem, f in files.items():
        if not stem.startswith(idol + "-"):
            continue
        try:
            c = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        fit = _fit(rows, c)
        if fit is not None:
            fits.append((fit, stem, c))
    fits.sort(key=lambda x: (x[0], x[1]))
    cands = [{"key": s, "fit": f[0] == 0 and f[1] == 0} for f, s, _ in fits]

    def done(config, source, k, note):
        info = {"source": source, "key": k, "note": note, "candidates": cands,
                "deck_missing": deck_missing(rows, config) if config else []}
        return config, info

    if key is not None:
        f = files.get(key)
        if f is None:
            raise KeyError(key)
        return done(json.loads(f.read_text()), "chosen", key, "chosen stage file: the config may differ from the battle's")
    snap = snapshot_path(p)
    if snap.is_file():
        try:
            return done(json.loads(snap.read_text()), "snapshot", None, None)
        except (OSError, ValueError):
            pass
    if stage_no != "x" and f"{idol}-{stage_no}" in files:
        k = f"{idol}-{stage_no}"
        return done(json.loads(files[k].read_text()), "stage", k,
                    "no snapshot: the current stage file, which a later battle of the stage may have overwritten")
    if fits and cands[0]["fit"]:
        (_, _, miss, _), k, c = fits[0]
        return done(c, "guess", k, f"stage unknown: guessed from the turns, multipliers and deck "
                                   f"({miss} hand cards not in it)")
    return done(None, "none", None, "no stage config fits this trace")


def compiled(config: dict) -> dict:
    """The config compiled with the current parser (as fidelity.py and replay.py do)."""
    cfg = dict(config)
    cfg.pop("rules", None)
    return compile_stage(cfg)


# ───────────────────────────── replay ─────────────────────────────

def _status_pairs(s: sim.State, st: dict) -> dict:
    game = {n: read_value(st[n], w) if n in st else 0 for n, (k, w) in STATUS.items()}
    eng = {n: status_value(s, k) for n, (k, w) in STATUS.items()}
    return {n: (eng[n], game[n]) for n in STATUS if eng[n] or game[n]}


def run(rows: list[dict], config: dict, skips: dict[tuple[int, str], str] | None = None, sync_status: bool = False,
        think: float = 0.0, on_play=None, upto: int | None = None, follow: bool = False,
        strict_draws: bool = False, before_sync=None) -> list[dict]:
    """Replay a whole road battle in the engine, free-running: the engine keeps its own 体力 / 元気 / score /
    statuses from the start and takes only each row's hand (the draws are luck), the card that really left the
    hand (`played`) and the popup answers (`answers`). A trace that starts mid-battle (a resume filed as its own
    trace) starts the engine synced to its first row. `config` is compiled.

    Returns events: {at: "start"} at each turn start with a status read (engine vs game statuses), {at:
    "search"} with `think` > 0, {at: "play"} per row (card None: a missed tap or a card not in the synced
    hand), {at: "end"} for the turn ends after the last row, {at: "final"}. `skips` {(turn, card): other}
    marks a play that did not land ("") or played another card; `sync_status` re-syncs 集中 / 好調 / 絶好調 at
    each turn start. `on_play(i, s, act, event)` is called before each play is applied (act None when none);
    `upto` stops before row `upto` is played and returns with the state in the last event's `state` (`upto` =
    len(rows): after the last row's play, before any turn end). `follow` syncs the engine to each row's HUD
    (体力, 元気, score) and status list before its play, as the road agent's mirror did live (resume_state).
    The optional before_sync(i, s) observer sees the state after turn transitions and before any HUD
    or status correction at this row. A trace starting mid-battle is seeded from its first observation.
    With strict_draws, a trace hand requiring an unobserved new card or a pull from discard/exclusion
    invalidates the fast resume proof. Ordinary replay keeps its historical repair behavior."""
    skips = skips or {}
    first = rows[0]["turn"]
    if first > 1:
        m = Mirror(config, first)
        s = m.s
        m.observe_turn(rows[0], first)
        m.sync(rows[0], statuses=True)
    else:
        m = Mirror(config, 0)
        s = m.s
        s.stamina = int(config.get("stamina") or 30)
        s.max_stamina = max(s.stamina, int(config.get("max_stamina") or s.stamina))
        m.observe_turn(rows[0], 1)
        # Keep the historical turn-zero deal and transition into turn one.
        # Starting directly at one changes the draw pool and replay RNG.
        sim.begin(s, m.rng)
        s.deck += s.hand
        s.hand = []
    out: list[dict] = []
    for i, row in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        while row["turn"] > s.turn:
            if s.done:
                # A simulated perfect can precede a real trace row. Resume from
                # that row’s HUD without repeating the already-ended turn.
                s.turn = row["turn"]
                break
            m.observe_turn(row, s.turn + 1)
            before = s.score
            m.end_turn()
            out.append(dict(turn=s.turn - 1, at="turn_end", gain=s.score - before, engine=s.score, row=i))
        if before_sync is not None:
            before_sync(i, s)
        st = row.get("statuses")
        if st is not None and (i == 0 or rows[i - 1]["turn"] != row["turn"]):
            pairs = _status_pairs(s, st)
            out.append(dict(turn=row["turn"], at="start", hud=row["hud"].get("score"), engine=s.score,
                            status=pairs, row=i))
            if sync_status:
                for n, attr in (("集中", "focus"), ("好調", "good"), ("絶好調", "perfect")):
                    if (value := observed_buff(s, attr, st.get(n, {}))) is not None:
                        setattr(s, attr, value)
        m.observe_turn(row)
        if follow:
            m.sync(row, statuses=True)
        if strict_draws:
            pool = collections.Counter(s.cards[i].name for i in s.deck + s.hand)
            if collections.Counter(row["hand"]) - pool:
                raise ValueError("trace hand unavailable in the draw pool")
        hand = m.sync_hand(row["hand"])
        if row.get("hand_instances"):
            sim.align_previews(s, row["hand_instances"], strict=strict_draws)
            hand = list(s.hand)
        s.turn_over = s.done = False
        s.plays_left = max(1, s.plays_left)
        if upto is not None and i == upto:
            out.append(dict(at="stop", row=i, state=s, rng=m.rng))
            return out
        p = played(row, nxt)
        if p is not None and (row["turn"], p) in skips:
            p = skips[(row["turn"], p)]
            if p and p not in [s.cards[x].name for x in hand]:
                hand = m.sync_hand(row["hand"] + [p])
        act = None
        if p and p.startswith("drink:"):
            # Newer rows record slots immediately before the verified spend.
            # A recovered inventory can differ from the original opening.
            if isinstance(row.get("drink_slots"), list):
                s.drinks = [sim.load_drinks().get(n) for n in row["drink_slots"]]
            slot = row.get("drink_slot")
            act = next((sim.drink_action(k) for k, d in enumerate(s.drinks)
                        if (slot is None or slot == k) and d and d.name == p.removeprefix("drink:")), None)
        elif p:
            if row.get("hand_instances") and p != "SKIP" and p == row["play"]:
                slot = row.get("play_slot")
                if type(slot) is not int or not 0 <= slot < len(hand) or s.cards[hand[slot]].name != p:
                    raise ValueError("unverified training play slot")
                act = hand[slot]
            else:
                act = sim.REST if p == "SKIP" else in_hand(s, hand, p)
        ev = dict(turn=row["turn"], at="play", row=i, card=p if act is not None else None, meant=row["play"],
                  ok=False, gain=0, engine=s.score, hud_next=nxt["hud"].get("score") if nxt else None)
        if p and act is None:
            ev["missing"] = p
        if on_play is not None:
            on_play(i, s, act, ev)
        if act is None:
            out.append(ev)
            continue
        if think and len(sim.legal_actions(s)) > 1:
            objective = config.get("objective")
            stats = search.evaluate(s.copy(), think, rng=random.Random(row["turn"] * 100 + i), workers=2,
                                    objective=objective, target=config.get("target") if objective == "target" else None)

            def name(x):
                if sim.is_drink_action(x):
                    return "drink:" + s.drinks[sim.drink_slot(x)].name
                return "SKIP" if x == sim.REST else s.cards[x].name
            ranked = sorted(stats.items(), key=lambda kv: -stats.value.get(kv[0], kv[1][0]))
            real = next((v[0] for x, v in stats.items() if x == act or name(x) == p), None)
            out.append(dict(at="search", best=name(ranked[0][0]), best_mean=ranked[0][1][0], real=real,
                            ranked=[(name(x), round(v[0])) for x, v in ranked[:4]]))
        before = s.score
        if sim.is_drink_action(act):
            ev["ok"] = act in sim.legal_actions(s)
            ev["card"] = p
        else:
            ev["ok"] = act == sim.REST or sim.playable(s, act)
            ev["card"] = "SKIP" if act == sim.REST else s.cards[act].name
        s.forced = ev["forced"] = answers(row, nxt)
        sim.apply(s, act, m.rng)
        s.forced = ()
        ev.update(gain=s.score - before, engine=s.score, stamina=s.stamina, genki=s.genki, ended=bool(s.turn_over))
        out.append(ev)
        if nxt is not None and nxt["turn"] == row["turn"]:
            s.turn_over = False
    if upto is not None and upto >= len(rows):
        out.append(dict(at="stop", row=len(rows), state=s, rng=m.rng))
        return out
    if (rows[-1].get("turns_left") or 99) <= 1:   # the trace reached the last turn: finish it
        while not s.done and s.turn <= len(s.mults):
            before = s.score
            m.end_turn()
            out.append(dict(turn=s.turn - 1, at="end", gain=s.score - before, engine=s.score))
            if s.turn > len(s.mults):
                break
    out.append(dict(at="final", engine=s.score, done=bool(s.done) or s.turn > len(s.mults)))
    return out


def _ranking(s: sim.State, hand: list[int], ranked: list, slots=None) -> list[dict]:
    """The trace's `ranked` [[name, mean]…] as recommend rows on the engine's hand (insts by name, in order)."""
    left = list(hand)
    out = []
    for rank, item in enumerate(ranked or []):
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        name, mean = item[0], item[1]
        q = {"p10": item[2] if len(item) > 2 else None, "p90": item[3] if len(item) > 3 else None}
        if name == "SKIP":
            out.append({"action": "skip", "name": "スキップ", "mean": mean, "rollouts": 0, **q})
            continue
        if slots:
            pos = slots[rank] if rank < len(slots) else None
            if type(pos) is not int or not 0 <= pos < len(hand) or hand[pos] not in left or s.cards[hand[pos]].name != name:
                continue
            x = hand[pos]
        else:
            x = next((x for x in left if s.cards[x].name == name), None)
        if x is None:
            x = next((x for x in left if s.cards[x].name.startswith(name)), None)
        if x is None:
            continue
        left.remove(x)
        out.append({"action": x, "name": s.cards[x].name, "mean": mean, "rollouts": 0, **q})
    return out


def replay(rows: list[dict], config: dict, marks: list[dict] = ()) -> dict:
    """`run` as the console's step list: per trace row the engine's view before the play (the hand synced, in
    the emulator's view shape, without log or timeline), the agent's ranking on it, the play, the engine after
    it next to the HUD after (the next row's), statuses at a turn start read vs engine, and notes. `config` is
    compiled. Plus `log` (emulator log rows; `step` is the first step whose view comes after it), the final
    engine score and the game's result when the trace has a final mark (`marks`, read_file)."""
    rows = copy.deepcopy(rows)
    raw_scores = [r["hud"].get("score") for r in rows]
    clean(rows, _hp_ceiling(rows, config))
    stage = stage_turns(config)
    items = stage_items(config)
    _, entries = catalogue()
    rules_cache: dict = {}
    unparsed_: list[str] | None = None
    cuts = set(resumes(rows, marks))
    resume_marks = {k["at"]: k for k in marks if k.get("kind") == "resume"}
    steps: list[dict] = []
    log: list[dict] = []
    views: dict[int, dict] = {}

    def on_play(i: int, s: sim.State, act, ev: dict) -> None:
        nonlocal unparsed_
        if unparsed_ is None:
            unparsed_ = unparsed(s, config)
        v = battle_view(s, config, stage, items, entries, unparsed_, rules_cache)
        v.update(id=None, seed=None, turn_over=False, log=[], can_undo=False, timeline=[], projection=None)
        views[i] = {"view": v, "before": _snap(s), "ranking": _ranking(s, s.hand, rows[i].get("ranked"), rows[i].get("ranked_slots")),
                    "played": None if act is None else ("skip" if act == sim.REST else act),
                    "icon": None if act in (None, sim.REST) or sim.is_drink_action(act)
                    else icon_url(entries.get(s.cards[act].name))}

    events = run(rows, config, on_play=on_play)
    starts = {e["row"]: e for e in events if e["at"] == "start"}
    turn_ends = collections.defaultdict(list)
    for e in events:
        if e["at"] == "turn_end":
            turn_ends[e["row"]].append(e)
    plays = {e["row"]: e for e in events if e["at"] == "play"}
    for i, row in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        for e in turn_ends.get(i, []):
            log.append({"step": i, "turn": e["turn"], "text": f"ターン {e['turn']} 終了: スコア {e['gain']:+}",
                        "kind": "turn_end"})
        if i == 0 or row["turn"] != rows[i - 1]["turn"]:
            ty = row.get("type") or "?"
            mult = (row.get("mult") or 0) / 100
            log.append({"step": i, "turn": row["turn"], "text": f"ターン {row['turn']} 開始 ({ty} ×{mult:g})",
                        "kind": "turn"})
            if ev := (config.get("events") or {}).get(str(row["turn"])):
                log.append({"step": i, "turn": row["turn"], "text": f"イベント: {ev}", "kind": "event"})
        e = plays[i]
        v = views[i]
        notes = []
        if i in resume_marks:
            k = resume_marks[i]
            gap = (k.get("t") or 0) - (rows[i - 1].get("t") or 0) if i else 0
            notes.append({"kind": "resume", "text": f"resumed at turn {k.get('turn')}"
                          + (f" after {gap / 60:.0f} min" if i else "")
                          + f": {k['replayed']} rows replayed into the mirror" if k.get("replayed")
                          else f"resumed at turn {k.get('turn')}: the mirror was rebuilt from the reads"})
        elif i in cuts:
            gap = (row.get("t") or 0) - (rows[i - 1].get("t") or 0)
            notes.append({"kind": "resume", "text": f"resumed after {gap / 60:.0f} min"})
        if i == 0 and row["turn"] > 1 and i not in resume_marks:
            notes.append({"kind": "resume", "text": f"starts at turn {row['turn']}: the engine is synced to this row"})
        raw = (nxt or {}).get("misplay")
        if misplay(row, nxt):
            notes.append({"kind": "misplay", "text": f"tapped {raw.get('meant')}, played {raw.get('played')}"})
        elif raw and raw.get("meant") == row["play"]:
            notes.append({"kind": "misplay", "text": f"the agent said the tap played {raw.get('played')}, but the "
                                                     f"hands say {row['play']} left the hand: taken as played"})
        if row.get("choices"):
            notes.append({"kind": "choice", "text": " · ".join(f"{k}: {c}" for k, c in row["choices"])})
        land = landed(rows, marks, i)
        if land is False:
            notes.append({"kind": "landed", "text": f"the next read did not confirm {row['play']}"})
        if row.get("hand_partial"):
            notes.append({"kind": "read", "text": f"hand read {len(row['hand'])} of {row.get('hand_count')} cards"})
        if e["card"] is None and e.get("missing"):
            notes.append({"kind": "warn", "text": f"{e['missing']} is not in the engine's hand"})
        elif e["card"] is None and row.get("retired"):
            notes.append({"kind": "info", "text": "retired after reading the hand"})
        elif e["card"] is None and row.get("play") is not None:
            notes.append({"kind": "warn", "text": f"{row['play']} stayed in hand (missed tap)"})
        elif not e["ok"]:
            notes.append({"kind": "warn", "text": f"the engine says {e['card']} is not playable"})
        if e["card"] is not None and nxt is not None:
            same = nxt["turn"] == row["turn"]
            if e.get("ended") and same:
                notes.append({"kind": "warn", "text": f"the engine ended the turn after {e['card']}, the game did not"})
            elif not e.get("ended") and not same and e["card"] != "SKIP":
                notes.append({"kind": "warn", "text": f"the game ended the turn after {e['card']}, the engine did not"})
        if raw_scores[i] is not None and row["hud"].get("score") is None:
            notes.append({"kind": "read", "text": f"HUD score {raw_scores[i]:,} dropped as a misread"})
        if e["card"] is not None:
            name = "スキップ" if e["card"] == "SKIP" else e["card"]
            log.append({"step": i + 1, "turn": row["turn"], "text": f"{name}: スコア {e['gain']:+}",
                        "kind": "rest" if e["card"] == "SKIP" else "play", "name": name, "icon": v["icon"]})
        st = starts.get(i)
        steps.append({
            "i": i, "turn": row["turn"], "turns_left": row.get("turns_left"), "type": row.get("type"),
            "mult": row.get("mult"), "t": row.get("t"),
            "view": v["view"], "ranking": v["ranking"], "played": v["played"],
            "card": e["card"], "meant": row["play"], "ok": e["ok"], "gain": e["gain"], "forced": e.get("forced"),
            "engine": {"before": v["before"]["score"], "after": e["engine"], "stamina": v["before"]["stamina"],
                       "genki": v["before"]["genki"], "stamina_after": e.get("stamina", v["before"]["stamina"]),
                       "genki_after": e.get("genki", v["before"]["genki"])},
            "hud": {**row["hud"], "score_raw": raw_scores[i]},
            "hud_next": None if nxt is None else {k: nxt["hud"].get(k) for k in ("hp", "genki", "score")},
            "mirror": {"before": (row.get("sim_before") or {}).get("score"),
                       "after": (row.get("sim_after") or {}).get("score")},
            "statuses_read": row.get("statuses"),
            "status_cmp": None if st is None else [{"name": n, "engine": a, "game": b} for n, (a, b) in st["status"].items()],
            "ranked": row.get("ranked") or [],
            "landed": land, "hand_count": row.get("hand_count"), "hand_partial": row.get("hand_partial"),
            "notes": notes,
        })
    for e in events:
        if e["at"] == "end":
            log.append({"step": len(rows), "turn": e["turn"], "text": f"ターン {e['turn']} 終了: スコア {e['gain']:+}",
                        "kind": "turn_end"})
    final = next(e for e in events if e["at"] == "final")
    log.append({"step": len(rows), "turn": rows[-1]["turn"], "text": f"終了: スコア {final['engine']}", "kind": "end"})
    game = _final_out(final_mark(marks))
    if game is not None:
        rank = f" {game['rank']}位" if game.get("rank") else ""
        log.append({"step": len(rows), "turn": rows[-1]["turn"],
                    "text": f"結果: {game.get('result') or '?'}{rank} スコア {game.get('score')}", "kind": "result"})
    return {"steps": steps, "log": log, "final": {"engine": final["engine"], "done": final["done"], "game": game},
            "marks": list(marks)}


def resume_state(rows: list[dict], config: dict) -> tuple[sim.State, random.Random]:
    """The engine after the last row's play, replayed as the road agent's mirror ran it (`run` with `follow`:
    each row's HUD and status list synced before its play, the card that really left the hand, the popup
    answers). For a battle resumed in this trace: the state the status list cannot show (delayed effects,
    「以降…」 triggers, once-per-battle uses, the piles) comes back from the plays. `config` is compiled."""
    rows = copy.deepcopy(rows)
    clean(rows, _hp_ceiling(rows, config))
    ev = run(rows, config, upto=len(rows), follow=True)[-1]
    return ev["state"], ev["rng"]


def state_at(rows: list[dict], config: dict, step: int) -> tuple[sim.State, random.Random]:
    """The engine's state at row `step` before its play (hand synced), for an emulator session."""
    rows = copy.deepcopy(rows)
    clean(rows, _hp_ceiling(rows, config))
    ev = run(rows, config, upto=step)[-1]
    if ev.get("at") != "stop":
        raise IndexError(step)
    return ev["state"], ev["rng"]


# ───────────────────────────── for the gateway ─────────────────────────────

class TraceError(Exception):
    def __init__(self, msg: str, code: int = 400, info: dict | None = None):
        super().__init__(msg)
        self.code = code
        self.info = info


def open_trace(d: Path, stages: Path, name: str, key: str | None = None) -> tuple[Path, list[dict], dict, dict, list]:
    """(file, rows, compiled config, config info, marks) of trace `name`, or a TraceError with the HTTP status."""
    p = find(d, name)
    if p is None:
        raise TraceError("no such trace", 404)
    rows, marks = read_file(p)
    if not rows:
        raise TraceError("the trace has no rows", 409)
    try:
        cfg, info = config_for(p, rows, stages, key)
    except KeyError:
        raise TraceError(f"no stage file {key}", 404) from None
    if cfg is None:
        raise TraceError(info["note"], 409, info)
    try:
        return p, rows, compiled(cfg), info, marks
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise TraceError(f"bad stage config: {e}", 400, info) from None


def replay_trace(d: Path, stages: Path, name: str, key: str | None = None) -> dict:
    """POST /api/road/traces/{name}/replay: the trace's summary, its config info and `replay`."""
    p, rows, config, info, marks = open_trace(d, stages, name, key)
    try:
        r = replay(rows, config, marks)
    except ValueError as e:   # a deck card the rule DB lacks (stage.ConfigError)
        raise TraceError(str(e), 400, info) from None
    return {"name": p.name, "summary": summarize(p, rows, marks), "config": info, **r}


def session_at(d: Path, stages: Path, name: str, step: int, key: str | None = None):
    """An emulator session (gk.exam.stage.Session) holding the replayed engine at row `step` before its play."""
    from .stage import Session

    _, rows, config, _, _ = open_trace(d, stages, name, key)
    if not 0 <= step < len(rows):
        raise TraceError(f"step: 0 to {len(rows) - 1}")
    try:
        s = Session(config, seed=0)
        s.state, s.rng = state_at(rows, config, step)
    except ValueError as e:
        raise TraceError(str(e)) from None
    s.log = []
    s._log_start()
    s._unparsed = unparsed(s.state, config)
    return s
