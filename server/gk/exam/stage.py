"""Exam emulator: a stage config → a playable `Session` with undo, previews and a JSON view.

    s = Session(config, seed=1)     # a compiled stage config (data/road/stages/<key>.json, or
                                    # gk.exam.compiler.ensure_compiled(config) for a hand-built one)
    s.play(inst) / s.play("skip")   # end_turn runs by itself once the turn is over
    s.undo(); s.set_hand(["名前", …]); s.recommend(1.0); s.autoplay(1.0)
    s.view()                        # the dict the gateway serves (docs/architecture.md, Exam emulator)

The emulator always starts at turn 1, even when the config was read mid-battle (`from_turn` > 1). It runs
from rules only: cards from the rule DB (gk.exam.rulelang), events, P items and customised cards from the
config's `rules` section. No text is parsed here.
"""
from __future__ import annotations

import json
import math
import random
import secrets
import time
from collections import Counter
from pathlib import Path

from .effects import Card, Drink
from .rulelang import (RuleError, card_db, card_to_rule, drink_db, effects_of, is_compiled, item_db, load_cards,
                       load_drinks, render_card, rules_of, stage_rules)
from .search import evaluate, evaluate_spread, projection, spread
from .speculate import MAX_CACHE, SPECULATOR, Spec, decision_key, next_decision
from .sim import (HAND_MAX, REST, State, add_stage, apply, begin, close_turn, drink_action, drink_slot, end_turn,
                  is_drink_action, legal_actions, new_state, playable, stamina_cost)

TYPES = ("vo", "da", "vi")
LABELS = {
    "score": "スコア", "stamina": "体力", "genki": "元気", "impression": "好印象", "motivation": "やる気",
    "focus": "集中", "good": "好調", "perfect": "絶好調", "fullpower": "全力値", "enthusiasm": "熱意",
    "stance_level": "指針段階", "cost_cut": "消費体力削減", "debuff_immune": "低下状態無効",
    "half_cost": "消費体力減少", "double_cost": "消費体力増加", "score_down": "スコア上昇量減少",
    "score_boost": "スコア上昇量増加", "bad": "不調", "anxiety": "不安", "no_genki": "元気増加無効",
    "impression_extra": "好印象追加発動",
}
STANCE_JA = {"strength": "強気", "preserve": "温存", "fullpower": "全力", "leisure": "のんびり"}
MAX_AUTOPLAY = 120.0


class ConfigError(ValueError):
    pass


def catalogue() -> tuple[dict[str, Card], dict[str, dict]]:
    """(name → Card, name → card rule entry) from the rule DB, re-read when its files change."""
    return load_cards(), card_db()


def icon_url(entry: dict | None) -> str | None:
    return "/zukan/" + entry["icon"] if entry and entry.get("icon") else None


def card_list() -> list[dict]:
    """Every catalogue card for a deck builder, with its rules next to its source text."""
    lib, db = catalogue()
    out = []
    for name, e in db.items():
        c = lib[name]
        cost = e.get("cost") or {}
        res = cost.get("resources") or {}
        out.append({
            "name": name, "plan": c.plan, "type": c.card_type, "rarity": c.rarity, "upgraded": c.upgraded,
            "cost": next(iter(res.values())) if res and not c.cost else c.cost,
            "cost_kind": "resource" if res and not c.cost else "stamina_direct" if c.direct else "stamina",
            "icon": icon_url(e), "effects": list(e.get("source_text") or []), "parsed": c.parsed,
            "status": e.get("status", "ok"), "rules": e.get("rules", []), "use_if": e.get("use_if", []),
            "rule_text": e.get("rule_text", ""),
        })
    return out


def card_rules(c: Card) -> dict:
    """{rules, rule_text, rule} of a card: its effects as JSON rules, their readable rendering, and its
    whole DB entry (type, cost, flags, use_if, rules, source_text) for the web's rule renderer."""
    return {"rules": rules_of(c.effects), "rule_text": render_card(c), "rule": card_to_rule(c)}


def rule_db() -> dict:
    """{cards: name → card rule entry, items: name → P item rule entry, drinks: name → P drink rule entry}."""
    return {"cards": card_db(), "items": item_db(), "drinks": drink_db()}


def _rule_key(rules) -> str:
    return json.dumps(rules, ensure_ascii=False, sort_keys=True)


def stage_items(config: dict) -> list[dict]:
    """A stage's P items: {text, rules, rule_text, name, icon}. `name`/`icon` are the P図鑑 item whose
    compiled rules are the same (the stage text is the item's effect, not its name), else null."""
    r = config.get("rules") or {}
    by_rules: dict[str, str] = {}
    by_spec: dict[str, str] = {}
    db = item_db()
    for name, e in db.items():
        if spec := e.get("item_spec"):
            by_spec.setdefault(_rule_key(spec), name)
        else:
            by_rules.setdefault(_rule_key(e.get("rules") or []), name)
    out = []
    for i, text in enumerate(config.get("items") or []):
        rules = (r.get("items") or [])[i] if i < len(r.get("items") or []) else []
        name = by_rules.get(_rule_key(rules)) if rules and not any(x.get("do") == "unknown" for x in rules) else None
        spec = r.get("item_specs", {}).get(str(i))
        if spec:
            name = by_spec.get(_rule_key(spec))
        name = r.get("challenge", {}).get(str(i), name)
        if isinstance(text, list):
            text = "".join(text)
        out.append({"text": text, **({"item_spec": spec} if spec else {}), "rules": rules, "rule_text": (r.get("item_text") or [""] * (i + 1))[i],
                    "name": name, "icon": icon_url(db.get(name)) if name else None})
    return out


def item_uses(s: State, items: list[dict]) -> list[list[int | None]]:
    """Per stage item, the uses left of each top-level trigger with a limit (in rule order): the count
    on its installed trigger, 0 once it is used up or expired, the full limit before it is installed."""
    pool = [(t, left) for t, left, _, _, inst in s.triggers if inst is None]
    out = []
    for it in items:
        lefts = []
        for e in effects_of([x for x in it["rules"] if x.get("do") == "trigger" and x.get("limit") is not None]):
            k = next((j for j, (t, _) in enumerate(pool) if t == e), None)
            if k is not None:
                lefts.append(pool.pop(k)[1])
            else:
                lefts.append(e.limit if s.turn < 1 else 0)
        out.append(lefts)
    return out


def _cards(config: dict) -> tuple[list[Card], dict[str, Card]]:
    lib, _ = catalogue()
    try:
        _, _, custom = stage_rules(config)
    except RuleError as e:
        raise ConfigError(str(e)) from None
    deck = []
    missing = []
    from . import instances
    edits = instances.compiled(config)
    for index, name in enumerate(config["deck"]):
        c = edits.get(index) or custom.get(name) or lib.get(name)
        if c is None:
            missing.append(name)
            continue
        deck.append(c)
    if missing:
        raise ConfigError("not in the card rule DB: " + ", ".join(dict.fromkeys(missing)))
    return deck, lib


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def stage_turns(config: dict) -> dict:
    """{mults: {vo, da, vi}, turns: [type, …]} of a stage config. A stage has one multiplier per turn
    type for the whole battle; each turn is a type, "?" when the schedule did not read it.

    Old configs (`turns: [{type, mult}]`) still load: each type's multiplier is the most common value
    among its turns ("?" turns are skipped), so one misread turn does not count. A type with no turn
    left is solved from a "?" turn (which was written as the average of the three), else the average
    of the known ones."""
    turns = config.get("turns")
    if not isinstance(turns, list) or not turns:
        raise ConfigError("turns: a non-empty list of turn types")
    types, seen = [], {k: [] for k in TYPES}
    unknown = []
    for t in turns:
        typ = t.get("type") if isinstance(t, dict) else t
        typ = typ if typ in TYPES else "?"
        types.append(typ)
        if isinstance(t, dict) and (m := _num(t.get("mult"))) is not None:
            (seen[typ] if typ in TYPES else unknown).append(round(m, 4))
    given = config.get("mults") if isinstance(config.get("mults"), dict) else {}
    mults: dict[str, float | None] = {}
    for k in TYPES:
        m = _num(given.get(k))
        if m is None and seen[k]:
            m = Counter(seen[k]).most_common(1)[0][0]
        mults[k] = m
    missing = [k for k in TYPES if mults[k] is None]
    if len(missing) == 1 and unknown:
        rest = 3 * Counter(unknown).most_common(1)[0][0] - sum(mults[k] for k in TYPES if k not in missing)
        if rest > 0:
            mults[missing[0]] = round(rest, 4)
    known = [v for v in mults.values() if v is not None]
    for k in TYPES:
        if mults[k] is None:
            mults[k] = round(sum(known) / len(known), 4) if known else 1.0
    return {"mults": mults, "turns": types}


def turn_mults(st: dict) -> list[float]:
    """Each turn's multiplier from `stage_turns`: its type's, the average of the three for a "?" turn."""
    m = st["mults"]
    mean = sum(m.values()) / 3
    return [m[t] if t in TYPES else mean for t in st["turns"]]


def plausible(read: float, known: float | None, tol: float = 0.2) -> bool:
    """A multiplier read off the HUD is believable next to the one already known for its type (or when
    none is): OCR adds or drops digits (670% read as 1670%), the game never changes it mid-battle."""
    return known is None or abs(read / known - 1) <= tol


def observed_turn_type(scheduled: str | None, observed: str | None, percent: int | None,
                       known: dict[str, float]) -> str | None:
    """A unique exact multiplier agreeing with the schedule beats a conflicting colour or OCR label."""
    if scheduled in TYPES and observed != scheduled and percent:
        matches = [k for k, value in known.items() if round(value * 100) == percent]
        if matches == [scheduled]:
            return scheduled
    return observed


def restage(s: State, st: dict) -> None:
    """Put `stage_turns` multipliers and types into a running state. Turns an event added past the
    schedule keep the last turn's."""
    mults, types = turn_mults(st), [t if t in TYPES else "" for t in st["turns"]]
    n = min(len(mults), len(s.mults))
    s.mults[:n] = mults[:n]
    for i in range(n, len(s.mults)):
        s.mults[i] = s.mults[n - 1]
    if s.turn_types:
        k = min(len(types), len(s.turn_types))
        s.turn_types[:k] = types[:k]
        for i in range(k, len(s.turn_types)):
            s.turn_types[i] = s.turn_types[k - 1]


def _turns(config: dict) -> tuple[list[float], list[str]]:
    st = stage_turns(config)
    return turn_mults(st), [t if t in TYPES else "" for t in st["turns"]]


def _drinks(config: dict) -> list[Drink]:
    names = config.get("drinks") or []
    if not names:
        return []
    lib = load_drinks()
    out = []
    missing = []
    for name in names:
        d = lib.get(name)
        if d is None:
            missing.append(name)
            continue
        out.append(d)
    if missing:
        raise ConfigError("not in the drink rule DB: " + ", ".join(dict.fromkeys(missing)))
    return out


def build(config: dict, seed: int | None = None) -> tuple[State, random.Random]:
    """A fresh battle at turn 1 from a stage config."""
    if not isinstance(config.get("deck"), list) or not config["deck"]:
        raise ConfigError("deck: a non-empty list of card names")
    if not is_compiled(config):
        raise ConfigError("the config has no up-to-date `rules` section: compile it (gk.exam.compiler.ensure_compiled)")
    deck, lib = _cards(config)
    drinks = _drinks(config)
    mults, types = _turns(config)
    rng = random.Random(seed)
    clear_score = int(config["clear_score"]) if config.get("clear_score") is not None else None
    perfect_score = int(config["perfect_score"]) if config.get("perfect_score") is not None else None
    is_lesson = config.get("is_lesson")
    s = new_state(deck, mults, int(config.get("stamina") or 30), rng, lib=lib, start=False,
                  max_stamina=int(config.get("max_stamina") or 0) or None, drinks=drinks,
                  is_lesson=is_lesson, clear_score=clear_score, perfect_score=perfect_score)
    try:
        events, items, _ = stage_rules(config)
    except RuleError as e:
        raise ConfigError(str(e)) from None
    add_stage(s, events=events, items=items, turn_types=types,
              extra_draw=int(config.get("extra_draw") or 0), now=0)
    begin(s, rng)
    return s, rng


# ───────────────────────────── view ─────────────────────────────

def statuses(s: State) -> dict:
    """Nonzero statuses: resources, 指針, turn buffs (turns left) and % buffs (summed %)."""
    d: dict = {}
    for k in ("impression", "motivation", "focus", "good", "perfect", "fullpower", "enthusiasm"):
        if v := getattr(s, k):
            d[k] = v
    if s.stance:
        d["stance"] = s.stance
        d["stance_level"] = s.stance_level
    for k in ("cost_cut", "debuff_immune"):
        if v := getattr(s, k):
            d[k] = v
    for k, v in s.tbuff.items():
        if v:
            d[k] = v
    for k, lst in s.pct.items():
        if v := sum(x for x, _ in lst):
            d[k] = v
    return d


def _snap(s: State) -> dict:
    return {"score": s.score, "stamina": s.stamina, "genki": s.genki, **statuses(s)}


def _diff(a: dict, b: dict) -> dict:
    out = {}
    for k in a.keys() | b.keys():
        x, y = a.get(k, 0), b.get(k, 0)
        if x == y:
            continue
        if isinstance(x, str) or isinstance(y, str):
            out[k] = y or ""
        else:
            out[k] = round(y - x, 2) if isinstance(y - x, float) else y - x
    return out


def _diff_text(d: dict) -> str:
    parts = []
    for k in ("score", "stamina", "genki"):
        if k in d:
            parts.append(f"{LABELS[k]} {d[k]:+}")
    for k, v in sorted(d.items()):
        if k in ("score", "stamina", "genki"):
            continue
        if k == "stance":
            parts.append(f"指針 → {STANCE_JA.get(v, v) or 'なし'}")
        elif not isinstance(v, str):
            parts.append(f"{LABELS.get(k, k)} {v:+}")
    return " · ".join(parts) or "変化なし"


PREVIEW_SEED = 0


def _turn_end_score(s: State, action: int) -> int:
    """Score after playing `action` (or REST) on a copy and closing the turn right after it (`close_turn`: the
    turn end up to its triggers and 好印象 scoring, without the next turn's start or draw), with a scratch rng
    seeded `PREVIEW_SEED`. Plays the card leaves are not used."""
    c = s.copy()
    r = random.Random(PREVIEW_SEED)
    apply(c, action, r)
    if not c.done:
        close_turn(c, r)
    return c.score


def skip_turn_end(s: State) -> int:
    """`_turn_end_score` of スキップ: the baseline every card's `turn_end_gain` is measured against."""
    return _turn_end_score(s, REST)


def preview(s: State, inst: int, base: int | None = None) -> dict:
    """apply() on a copy with a scratch rng: what playing `inst` changes right away, and `turn_end_gain`: the
    score by the end of this turn if `inst` is played, less the score by then after スキップ (`base`, from
    `skip_turn_end(s)`; computed when None). Both branches use the same seed."""
    c = s.copy()
    apply(c, inst, random.Random(PREVIEW_SEED))
    d = _diff(_snap(s), _snap(c))
    if base is None:
        base = skip_turn_end(s)
    return {"score_gain": d.pop("score", 0), "turn_end_gain": _turn_end_score(s, inst) - base,
            "stamina": d.pop("stamina", 0), "genki": d.pop("genki", 0), "statuses": d}


def unparsed(s: State, config: dict) -> list[str]:
    """Card lines and event / P item text the compiler could not read (kept as `unknown` rules)."""
    out = []
    seen = set()
    for c in s.cards:
        for line in c.unknown:
            if (c.name, line) not in seen:
                seen.add((c.name, line))
                out.append(f"{c.name}: {line}")
    out += [p for p in (config.get("rules") or {}).get("partial", []) if "(custom)" not in p]
    return out


PRED_KEYS = ("mean", "p10", "p50", "p90", "se", "name")


def _action_label(s: State, a: int) -> tuple[int | str, str]:
    if a == REST:
        return "skip", "スキップ"
    if is_drink_action(a):
        slot = drink_slot(a)
        d = s.drinks[slot] if 0 <= slot < len(s.drinks) else None
        return f"drink:{slot}", (d.name if d is not None else f"ドリンク{slot + 1}")
    return a, s.cards[a].name


def rank_rows(s: State, rows: dict) -> list[dict]:
    """The `ranked` list of a recommend: best first, `action` an inst, `"drink:<slot>"`, or `"skip"`.

    `rows` is search.evaluate_spread's (action → {mean, rollouts, p10, p50, p90, sd, se}) or plain
    search.evaluate stats (action → (mean, rollouts[, p_reach])); the spread fields come from the stats'
    rollout samples then, and are left out without any (a forced move). Stats searched for an objective
    other than the mean rank by it and add `value` (and `p_reach` with a target)."""
    obj = getattr(rows, "objective", "mean")
    value = {} if obj == "mean" else getattr(rows, "value", {})
    choices = getattr(rows, "choices", {})
    if rows and not isinstance(next(iter(rows.values())), dict):
        sp = spread(rows)
        rows = {a: {"mean": st[0], "rollouts": st[1], **({"p_reach": st[2]} if len(st) > 2 else {}),
                    **({"value": value[a]} if a in value and math.isfinite(value[a]) else {}), **(sp[a] or {})}
                for a, st in rows.items()}
    ranked = sorted(rows.items(), key=lambda kv: (kv[1].get("value", -math.inf), kv[1]["mean"], kv[1]["rollouts"]),
                    reverse=True)
    out = []
    value_digits = 6 if obj == "lesson" else 3 if obj == "target" else 1
    for a, r in ranked:
        act, name = _action_label(s, a)
        out.append({"action": act, "name": name,
                    **{k: (v if k == "rollouts" else round(v, value_digits if k == "value" else 3 if k == "p_reach" else 1))
                       for k, v in r.items()},
                    **({"choice": [None if k is None else k[0] for k in choices[a]]} if choices.get(a) else {})})
    return out


def project(s: State, stats: dict, action) -> dict | None:
    """`search.projection` of `action` (an inst, `"drink:<slot>"`, REST or `"skip"`) from `s`, with its name: the view's
    `projection` {action, name, rollouts, turns: [{turn, p10, p25, p50, p75, p90}]}; None without traces."""
    if action in ("skip", REST):
        a = REST
    elif isinstance(action, str) and action.startswith("drink:"):
        a = drink_action(int(action.split(":", 1)[1]))
    else:
        a = action
    p = projection(stats, a, min(s.turn, s.max_turns))
    if p is None:
        return None
    act, name = _action_label(s, a)
    return {"action": act, "name": name, **p}


def prediction(row: dict | None) -> dict | None:
    """A ranked row as a timeline prediction {mean, p10, p50, p90, se, name}; None without a spread."""
    return {k: row[k] for k in PRED_KEYS} if row and "p10" in row else None


def battle_view(s: State, config: dict, stage: dict, items: list[dict], entries: dict, unparsed_: list[str],
                rules_cache: dict | None = None) -> dict:
    """The battle part of the emulator's view (docs/architecture.md, Exam emulator → View) of any state:
    an emulator session's or a real battle's mirror. `config` is a compiled stage config, `stage` its
    `stage_turns`, `items` its `stage_items`, `entries` the card rule DB (`catalogue()[1]`), `unparsed_` its
    `unparsed`. `rules_cache` (id(card) → card_rules) saves re-rendering a card's rules on every call."""
    rules_cache = {} if rules_cache is None else rules_cache
    names = lambda ids: [s.cards[i].name for i in ids]  # noqa: E731
    hand = []
    base = skip_turn_end(s) if not s.done and not s.turn_over else None
    for i in s.hand:
        c = s.cards[i]
        ok = not s.done and not s.turn_over and playable(s, i)
        e = entries.get(c.name)
        if id(c) not in rules_cache:
            rules_cache[id(c)] = card_rules(c)
        hand.append({
            "inst": i, "name": c.name, "playable": ok, "cost": stamina_cost(s, i),
            "preview": preview(s, i, base) if ok else None, "icon": icon_url(e),
            "effects": list(c.lines) if c.lines else list((e or {}).get("source_text", [])),
            **rules_cache[id(c)],
        })
    ev = config.get("events") or {}
    ev_rules = config.get("rules") or {}
    cur = s.turn_types[s.turn - 1] if not s.done and s.turn - 1 < len(s.turn_types) else ""
    return {
        "turn": min(s.turn, s.max_turns), "max_turns": s.max_turns,
        "done": s.done, "score": s.score, "stamina": s.stamina, "max_stamina": s.max_stamina,
        "genki": s.genki, "plays_left": s.plays_left,
        "mults": stage["mults"],
        "turns": [{"type": (s.turn_types[i] if i < len(s.turn_types) else "") or "?", "mult": m}
                  for i, m in enumerate(s.mults)],
        "current_type": cur, "statuses": statuses(s), "hand": hand,
        "deck": names(s.deck), "discard": names(s.discard), "removed": names(s.removed), "held": names(s.held),
        "events_ahead": [{"turn": int(t), "text": ev[t], "rules": (ev_rules.get("events") or {}).get(str(t), []),
                          "rule_text": (ev_rules.get("event_text") or {}).get(str(t), "")}
                         for t in sorted(ev, key=int) if int(t) > s.turn],
        "pass_rank": config.get("pass_rank"), "unparsed": unparsed_,
        "items": [{**it, "uses_left": left} for it, left in zip(items, item_uses(s, items))],
    }


class Session:
    def __init__(self, config: dict, seed: int | None = None, sid: str | None = None):
        self.seed = seed if seed is not None else secrets.randbelow(2 ** 31)
        self.config = config
        self.stage = stage_turns(config)
        self.state, self.rng = build(config, self.seed)
        self.id = sid or secrets.token_hex(6)
        self.history: list[tuple[State, tuple, int]] = []
        self.preds: dict[int, dict] = {}   # move (len(history) when searched) → the best action's prediction
        self.projs: dict[int, dict] = {}   # move → the best action's per-turn score projection (`project`)
        self.specs: dict[tuple, Spec] = {}   # decision_key → its search (speculative or asked for), oldest first
        self.log: list[dict] = []
        self._log_start()
        self._unparsed = unparsed(self.state, config)
        self._items = stage_items(config)
        _, self._entries = catalogue()
        self._rules: dict[int, dict] = {}

    # ── log ──

    def _note(self, text: str, kind: str, **extra) -> None:
        s = self.state
        self.log.append({"turn": min(s.turn, s.max_turns), "text": text, "kind": kind, **extra})

    def _log_start(self) -> None:
        s = self.state
        t = s.turn_types[s.turn - 1] if s.turn - 1 < len(s.turn_types) else ""
        self._note(f"ターン {s.turn} 開始 ({t or '?'} ×{s.mults[s.turn - 1]:g})", "turn")
        if ev := (self.config.get("events") or {}).get(str(s.turn)):
            self._note(f"イベント: {ev}", "event")

    # ── actions ──

    def set_stage(self, mults: dict | None = None, turns: list | None = None) -> None:
        """Change the type multipliers ({vo, da, vi}, any subset) and/or each turn's type ("?" for
        unknown) in place: the current state and every undo step are rescored from here on."""
        st = {"mults": dict(self.stage["mults"]), "turns": list(self.stage["turns"])}
        for k, v in (mults or {}).items():
            if k not in TYPES or _num(v) is None:
                raise ValueError(f"mults.{k}: a positive number for vo, da or vi")
            st["mults"][k] = round(float(v), 4)
        if turns is not None:
            if not isinstance(turns, list) or len(turns) != len(st["turns"]):
                raise ValueError(f"turns: a list of {len(st['turns'])} types")
            if any(t not in (*TYPES, "?") for t in turns):
                raise ValueError('turns: each vo, da, vi or "?"')
            st["turns"] = list(turns)
        self.stage = st
        self.config = {**self.config, "mults": st["mults"], "turns": st["turns"]}
        for s in [self.state, *(h[0] for h in self.history)]:
            restage(s, st)
        self.preds.clear()   # searched under the old multipliers
        self.projs.clear()
        SPECULATOR.retarget(self, None)
        self.specs.clear()

    def _push(self) -> None:
        self.history.append((self.state.copy(), self.rng.getstate(), len(self.log)))

    def play(self, action: int | str, choice: list | None = None) -> None:
        """Play `action`; `choice` answers the choice points it meets in order (card names, None for none;
        a recommend row's `choice`), the rest drawn uniformly."""
        s = self.state
        if s.done:
            raise ValueError("the battle is over")
        if action == "skip" or action == REST:
            a = REST
        elif isinstance(action, str) and action.startswith("drink:"):
            slot = int(action.split(":", 1)[1])
            if not (0 <= slot < len(s.drinks)) or s.drinks[slot] is None:
                raise ValueError(f"drink slot {slot} is empty")
            a = drink_action(slot)
        elif isinstance(action, int) and not isinstance(action, bool) and is_drink_action(action):
            slot = drink_slot(action)
            if not (0 <= slot < len(s.drinks)) or s.drinks[slot] is None:
                raise ValueError(f"drink slot {slot} is empty")
            a = action
        elif isinstance(action, int) and not isinstance(action, bool):
            a = action
            if a not in s.hand:
                raise ValueError(f"card {a} is not in hand")
            if not playable(s, a):
                raise ValueError(f"{s.cards[a].name} cannot be played now")
        else:
            raise ValueError("action: a hand card's inst, \"drink:<slot>\", or \"skip\"")
        self._push()
        before = _snap(s)
        _, name = _action_label(s, a)
        s.forced = tuple(choice or ())
        apply(s, a, self.rng)
        s.forced = ()
        d = _diff(before, _snap(s))
        if a == REST:
            card, kind = {}, "rest"
        elif is_drink_action(a):
            card, kind = {"name": name, "icon": icon_url(drink_db().get(name))}, "drink"
        else:
            card, kind = {"name": name, "icon": icon_url(self._entries.get(name))}, "play"
        self._note(f"{name}: {_diff_text(d)}", kind, diff=d, **card)
        if s.turn_over and not s.done:
            self._end_turn()
        elif s.turn_over:
            self._note(f"終了: スコア {s.score}", "end")
        self._moved()

    def _end_turn(self) -> None:
        s = self.state
        before = _snap(s)
        turn = s.turn
        end_turn(s, self.rng)
        d = _diff(before, _snap(s))
        gain = d.get("score", 0)
        self.log.append({"turn": turn, "text": f"ターン {turn} 終了: スコア {gain:+}", "kind": "turn_end", "diff": d})
        if s.done:
            self._note(f"終了: スコア {s.score}", "end")
        else:
            self._log_start()

    def undo(self) -> None:
        if not self.history:
            raise ValueError("nothing to undo")
        st, rs, n = self.history.pop()
        self.state = st
        self.rng.setstate(rs)
        del self.log[n:]
        k = len(self.history)
        self.preds = {m: p for m, p in self.preds.items() if m <= k}
        self.projs = {m: p for m, p in self.projs.items() if m <= k}
        self._moved()

    def set_hand(self, names: list[str]) -> None:
        """Make the hand exactly these cards, taken from the hand, the deck, then the discard. Cards
        dropped from the hand go back into the deck, which is reshuffled (the real draws are unknown)."""
        s = self.state
        if s.done:
            raise ValueError("the battle is over")
        if len(names) > HAND_MAX:
            raise ValueError(f"at most {HAND_MAX} cards in hand")
        old, deck, disc = list(s.hand), list(s.deck), list(s.discard)
        hand = []
        for n in names:
            for pile in (old, deck, disc):
                i = next((i for i in pile if s.cards[i].name == n), None)
                if i is not None:
                    pile.remove(i)
                    hand.append(i)
                    break
            else:
                raise ValueError(f"no {n} left in hand, deck or discard")
        self._push()
        s.hand, s.deck, s.discard = hand, deck + old, disc
        self.rng.shuffle(s.deck)
        self._note("手札を変更: " + "、".join(names), "hand")
        self._moved()

    # ── search, with speculation ──

    def _moved(self) -> None:
        """The state changed: queued speculation for any other state stops (finished results stay cached)."""
        SPECULATOR.retarget(self, None if self.state.done else decision_key(self.state))

    def _remember(self, sp: Spec) -> None:
        self.specs.pop(sp.key, None)
        self.specs[sp.key] = sp
        while len(self.specs) > MAX_CACHE:
            del self.specs[next(iter(self.specs))]

    def _cached(self, key: tuple, budget: float) -> Spec | None:
        """A search of this state with at least `budget` seconds: finished, or finished now if one is queued."""
        sp = self.specs.get(key)
        if sp is None or sp.cancelled:
            return None
        if sp.searched < budget - 1e-6 and SPECULATOR.queued(sp):
            sp.target = max(sp.target, budget)
            SPECULATOR.submit(sp, first=True)
            sp.done.wait(timeout=2 * budget + 2)
        return sp if sp.ready and sp.searched >= budget - 1e-6 else None

    def _speculate(self, ranked: list[dict], budget: float, refine: Spec | None) -> None:
        """Queue searches for the deterministic next decisions after the best and second-best plays, and
        between them `refine` (the state just served from the cache) up to twice the budget."""
        s = self.state
        jobs: list[Spec] = []
        for r in ranked[:2]:
            act = r["action"]
            if act == "skip":
                a = REST
            elif isinstance(act, str) and act.startswith("drink:"):
                a = drink_action(int(act.split(":", 1)[1]))
            else:
                a = act
            nxt = next_decision(s, a)
            if nxt is None:
                continue
            k = decision_key(nxt)
            if (old := self.specs.get(k)) is not None and old.ready and old.searched >= budget - 1e-6:
                continue
            sp = Spec(self, k, nxt, budget)
            self._remember(sp)
            jobs.append(sp)
        if refine is not None:
            refine.target = 2 * budget
            jobs.insert(1, refine)
        for sp in jobs:
            SPECULATOR.submit(sp)

    def recommend(self, budget: float = 1.0, speculate: bool = True, objective: str | None = None,
                  target: float | None = None) -> dict:
        """The ranked plays. Served from the speculation cache when this exact decision (decision_key) was
        searched ahead for at least `budget`; `precomputed` then says how long ago and how long it searched,
        and `refining` that it keeps searching (to twice the budget) for a later call. Afterwards the next
        decisions that do not depend on luck are queued for speculation."""
        s = self.state
        if s.done:
            return {"ranked": [], "took": 0.0, "precomputed": None, "projection": None}
        budget = max(0.05, min(5.0, budget))
        t0 = time.perf_counter()
        if (objective or "mean") != "mean" or target is not None:   # not what the speculation cache holds
            with SPECULATOR.user_search():
                stats = evaluate(s.copy(), budget, random.Random(), target=target, objective=objective)
            out = rank_rows(s, stats)
            return {"ranked": out, "took": round(time.perf_counter() - t0, 3), "precomputed": None,
                    "projection": project(s, stats, out[0]["action"]) if out else None,
                    "objective": stats.objective}
        key = decision_key(s)
        sp = self._cached(key, budget)
        pre = None
        if sp is not None:
            refine = sp if speculate and sp.rows is None and sp.searched < 2 * budget - 1e-6 else None
            pre = {"age": round(max(0.0, time.time() - sp.at), 2), "searched": round(sp.searched, 2),
                   "refining": refine is not None}
        else:
            refine = None
            sp = Spec(self, key, s.copy(), budget)
            with SPECULATOR.user_search():
                if len(legal_actions(s)) <= 1:
                    sp.rows = evaluate_spread(s.copy(), budget, random.Random())
                else:
                    sp.parts.append(evaluate(s.copy(), budget, random.Random()))
            sp.searched, sp.at = budget, time.time()
            self._remember(sp)
        stats = sp.stats()
        out = rank_rows(s, stats)
        if pred := prediction(out[0] if out else None):
            self.preds[len(self.history)] = pred
        proj = project(s, stats, out[0]["action"]) if out else None
        if proj:
            self.projs[len(self.history)] = proj
        if speculate:
            self._speculate(out, budget, refine)
        return {"ranked": out, "took": round(time.perf_counter() - t0, 3), "precomputed": pre, "projection": proj}

    def autoplay(self, budget: float = 1.0, cap: float = MAX_AUTOPLAY, objective: str | None = None,
                 target: float | None = None) -> None:
        """Play the best action until the battle ends or `cap` seconds pass."""
        end = time.monotonic() + cap
        while not self.state.done and time.monotonic() < end:
            left = end - time.monotonic()
            r = self.recommend(min(budget, max(0.05, left)), objective=objective, target=target)
            self.play(r["ranked"][0]["action"], r["ranked"][0].get("choice"))

    # ── view ──

    def timeline(self) -> list[dict]:
        """One point per move so far and the current position: turn, its type, the score at that point and
        the solver's prediction of the final score if one was searched there (see `recommend`)."""
        states = [h[0] for h in self.history] + [self.state]
        out = []
        for m, st in enumerate(states):
            t = min(st.turn, st.max_turns)
            ty = st.turn_types[t - 1] if t - 1 < len(st.turn_types) else ""
            out.append({"move": m, "turn": t, "type": ty or "?", "score": st.score, "pred": self.preds.get(m)})
        return out

    def view(self) -> dict:
        return {"id": self.id, "seed": self.seed,
                **battle_view(self.state, self.config, self.stage, self._items, self._entries, self._unparsed,
                              self._rules),
                "log": self.log, "can_undo": bool(self.history), "timeline": self.timeline(),
                "projection": None if self.state.done else self.projs.get(len(self.history))}


# ───────────────────────────── stage configs ─────────────────────────────

def stages_dir() -> Path:
    from gk.config import CONFIG
    return CONFIG.data / "road" / "stages"
