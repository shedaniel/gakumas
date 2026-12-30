"""The rule language: typed, JSON-serialisable rules the exam engine runs from.

Card, P item and stage text is parsed once, by the compiler (`compiler.py`, `tools/exam/compile_rules.py`),
into the effect dataclasses of `effects.py`; this module writes those as JSON rules and reads them back.
The runtime (sim, search, the emulator, the road mirror) only ever loads rules, never text.

    to_rule(Score(5, times=2))          → {"do": "score", "value": 5, "times": 2}
    from_rule({"do": "score", ...})     → Score(5, times=2)
    render([If(Cond("res", "focus", ">=", 3), (Score(2, 3),)), Gain("focus", 4)])
                                        → "if focus>=3: score 2x3; gain focus +4"

An effect is an object with `do` (the dataclass name in snake_case: score, score_pct, gain, if, delayed,
trigger, …) and its non-default fields; a condition is an object with `test` (the `Cond.kind`) and its
fields. Nested effects (`then`, `mods`, a growth's `event`) are lists / objects of the same shape. The
mapping is generic over the dataclasses, so a field added in effects.py needs no change here, and the
round trip from_rule(to_rule(x)) == x holds for every rule (tests/exam/test_rules.py).

The card DB is `rules/cards.json` (name → card rule, written by the compiler) with `rules/overrides.json`
(name → hand-written corrections) applied on top; `load_cards()` reads both. `GK_RULES` points at
another rules directory.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from . import effects as fx
from .effects import Card, Cond, Drink, Effect, Unknown, _effect_tags, _walk

RULES_DIR = Path(__file__).resolve().parent / "rules"


class RuleError(ValueError):
    pass


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _effect_classes() -> dict[str, type]:
    out = {}
    for v in vars(fx).values():
        if isinstance(v, type) and issubclass(v, Effect) and v is not Effect and dataclasses.is_dataclass(v):
            out[_snake(v.__name__)] = v
    return out


OPS: dict[str, type] = _effect_classes()
OP_OF: dict[type, str] = {v: k for k, v in OPS.items()}
assert not any(f.name == "do" for c in OPS.values() for f in dataclasses.fields(c)), "`do` is the rule key"
assert not any(f.name == "test" for f in dataclasses.fields(Cond)), "`test` is the condition key"


# ───────────────────────────── JSON ⇄ dataclasses ─────────────────────────────

def _fields(x, skip: str = "") -> dict:
    d = {}
    for f in dataclasses.fields(x):
        if f.name == skip:
            continue
        v = getattr(x, f.name)
        if f.default is not dataclasses.MISSING and v == f.default and type(v) is type(f.default):
            continue
        d[f.name] = _enc(v)
    return d


def _enc(v):
    if isinstance(v, (Effect, Cond)):
        return to_rule(v)
    if isinstance(v, (tuple, list)):
        return [_enc(x) for x in v]
    return v


def to_rule(x: Effect | Cond) -> dict:
    """An effect or condition as a JSON rule."""
    if isinstance(x, Cond):
        return {"test": x.kind, **_fields(x, "kind")}
    op = OP_OF.get(type(x))
    if op is None:
        raise RuleError(f"not a rule type: {type(x).__name__}")
    return {"do": op, **_fields(x)}


def _dec(v):
    if isinstance(v, dict):
        return from_rule(v)
    if isinstance(v, list):
        return tuple(_dec(x) for x in v)
    return v


def from_rule(d: dict) -> Effect | Cond:
    """A JSON rule back as its dataclass."""
    if not isinstance(d, dict):
        raise RuleError(f"a rule is an object, not {d!r}")
    try:
        if "test" in d:
            return Cond(kind=d["test"], **{k: _dec(v) for k, v in d.items() if k != "test"})
        cls = OPS[d["do"]]
        return cls(**{k: _dec(v) for k, v in d.items() if k != "do"})
    except KeyError as e:
        raise RuleError(f"unknown rule op {e} in {d}") from None
    except TypeError as e:
        raise RuleError(f"bad rule {d}: {e}") from None


def rules_of(effects) -> list[dict]:
    return [to_rule(e) for e in effects]


def effects_of(rules) -> tuple[Effect, ...]:
    return tuple(from_rule(r) for r in rules or ())


# ───────────────────────────── readable rendering ─────────────────────────────

def _n(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


_OPS_TEXT = {">=": ">=", "<=": "<=", "==": "=", "<": "<", ">": ">"}


def render_cond(c: Cond) -> str:
    k, v = c.kind, _n(c.value)
    op = _OPS_TEXT.get(c.op, c.op)
    if k == "res":
        return f"{c.res}{op}{v}"
    if k == "active":
        return f"{c.res}>0"
    if k == "inactive":
        return f"{c.res}=0"
    if k == "stamina_pct":
        return f"stamina{op}{v}%"
    if k == "stance":
        s = f"stance={c.name}{v if c.value else ''}"
        return "not " + s if c.negate else s
    simple = {
        "any_stance": "any stance", "turn_ge": f"turn>={v}", "turns_left_le": f"turns left<={v}",
        "last_turn": "last turn", "turn_eq": f"turn={v}", "trouble_ge": f"troubles>={v}",
        "removed_ge": f"removed{op}{v}", "removed_rarity": f"removed ({c.name}){op}{v}",
        "deck_rarity_ge": f"cards ({c.name}+){op}{v}",
        "debuff_count": f"debuffs{op}{v}", "pile_ge": f"deck+discard>={v}",
        "pile_trouble_ge": f"trouble in deck+discard>={v}", "stance_count": f"times {c.name}{op}{v}",
        "stance_changes": f"stance changes{op}{v}", "clear_pct_le": f"clear<={v}%",
        "fullpower_total_ge": f"fullpower total{op}{v}",
        "hand_named_ge": f"hand has {v}x {c.name}" if op == ">=" else f"hand {c.name}{op}{v}",
        "hand_trouble_ge": f"trouble in hand{op}{v}",
        "last_type": f"last card {c.name}", "turn_type": f"{c.name} turn", "never": "never", "buff": f"{c.name} on",
    }
    if k in simple:
        return ("not " if c.negate else "") + simple[k]
    return k + "(" + ", ".join(f"{a}={_n(b)}" for a, b in _fields(c, "kind").items()) + ")"


_EVENTS = {
    "turn_start": "turn start", "turn_drawn": "turn start after the draw", "turn_end": "turn end", "use": "card use", "used": "after card use",
    "skip": "skip", "cost_stamina": "stamina paid for a cost", "cost_buff": "buff spent for a cost",
    "lose_stamina": "stamina lost", "removed": "card removed",
    "fullpower_end": "fullpower ends", "stance_change": "stance change",
}


def render_event(t) -> str:
    ev, f, n = t.event, t.filter, t.n
    if ev in ("use", "used"):
        s = _EVENTS[ev] + (f" [{f}]" if f else "")
    elif ev == "every_use":
        if f == "turn":
            s = f"every {n} card uses in a turn"
        elif f.startswith("turn:"):
            s = f"every {n} card uses [{f[5:]}] in a turn"
        else:
            s = f"every {n} card uses" + (f" [{f}]" if f else "")
    elif ev == "gain":
        s = f"{f} gained" + (f" (>={n})" if n else "")
    elif ev == "gain_count":
        s = f"{f} gained {n} times"
    elif ev == "stance_enter":
        s = f"enter {f}{n or ''}"
    elif ev == "stance_change" and n and n > 1:
        s = f"every {n} stance changes"
    elif ev == "move":
        s = f"moved to {f}"
    elif ev == "every_turns":
        s = f"every {n} turns"
    else:
        s = _EVENTS.get(ev, ev) + (f" [{f}]" if f else "")
    if getattr(t, "direct", False):
        s = "direct " + s
    if t.cond is not None:
        s += f", if {render_cond(t.cond)}"
    return s


def _body(effects) -> str:
    effects = tuple(effects)
    s = render(effects)
    return f"[{s}]" if len(effects) > 1 else s


def render_effect(e: Effect) -> str:
    t = type(e).__name__
    if t == "Score":
        s = f"score {_n(e.value)}" + (f"x{e.times}" if e.times != 1 else "")
        extra = [f"{k} x{_n(getattr(e, m))}" for k, m in (("focus", "focus_mult"), ("good", "good_mult"),
                                                          ("enthusiasm", "enth_mult")) if getattr(e, m) != 1]
        if e.fp_pct:
            extra.append(f"+{e.fp_pct}% of fullpower total")
        if e.per_used:
            extra.append(f"+{e.per_used[1]} per {e.per_used[0]} cards used")
        return s + (f" ({', '.join(extra)})" if extra else "")
    if t == "ScorePct":
        s = f"score {_n(e.pct)}% of {e.res}"
        return f"{s} per {e.per}" if e.per else s
    if t == "Gain":
        s = f"gain {e.res} +{_n(e.amount)}"
        extra = []
        if e.fixed:
            extra.append("fixed")
        if e.mot_mult != 1:
            extra.append(f"motivation x{_n(e.mot_mult)}")
        if e.per_used:
            n, inc = e.per_used
            extra.append(f"+{inc} per {n} cards used" if n > 0 else f"{inc} per {-n} cards in deck+discard")
        if e.turns:
            extra.append(f"{e.turns} turns")
        return s + (f" ({', '.join(extra)})" if extra else "")
    if t == "Consume":
        return f"consume {e.res} {_n(e.amount)}"
    if t == "SetRes":
        return f"halve {e.res}" if e.half else f"set {e.res} {_n(e.value)}"
    if t == "MulRes":
        return f"multiply {e.res} x{_n(e.factor)}"
    if t == "Convert":
        return f"gain {e.dst} +{_n(e.pct)}% of {e.src}"
    if t == "Heal":
        return " + ".join(x for x in (f"heal {e.amount}" if e.amount else "",
                                      f"heal {_n(e.pct_max)}% of max stamina" if e.pct_max else "") if x) or "heal 0"
    if t == "LoseStamina":
        return f"lose {_n(e.pct_max)}% of max stamina"
    if t == "Buff":
        s = f"buff {e.kind}" + (f" {_n(e.value)}" if e.value else "")
        if e.per:
            s += f" per {e.per}"
        return s + (f" for {e.turns} turns" if e.turns else "")
    if t == "Draw":
        return f"draw {e.n}"
    if t == "ExtraPlay":
        return f"plays +{e.n}"
    if t == "ExtraTurn":
        return f"turns +{e.n}"
    if t == "Stance":
        return f"stance {e.kind}{e.level if e.level != 1 else ''}"
    if t == "Zone":
        parts = [f"x{e.n}" if e.n != 1 else "", f"from {e.src}" if e.src else "", f"to {e.where}" if e.where else "",
                 f"「{e.name}」" if e.name else ""]
        return " ".join(["zone " + e.op] + [p for p in parts if p])
    if t == "CardMod":
        return f"mod {e.scope} {e.field} {e.delta:+d}" + (f" (max {e.limit})" if e.limit else "")
    if t == "RepeatNext":
        extra = [f"{e.uses} uses" if e.uses != 1 else "", f"{e.turns} turns" if e.turns else ""]
        extra = [x for x in extra if x]
        who = f" [{e.filter}]" if e.filter else ""
        return (f"repeat next {'active ' if e.active_only else ''}card{who} +{e.n}"
                + (f" ({', '.join(extra)})" if extra else ""))
    if t == "NextCost":
        who = f" [{e.filter}]" if e.filter else ""
        return f"next card{who} costs {e.value}" + (f" ({e.uses} uses)" if e.uses != 1 else "")
    if t == "If":
        return f"if {render_cond(e.cond)}: {_body(e.then)}"
    if t == "Delayed":
        when = ("last turn" if e.turns < 0 else "next turn" if e.turns == 1 else f"in {e.turns} turns")
        return f"{when}{' at turn end' if e.at_end else ''}: {_body(e.then)}"
    if t == "Trigger":
        lim = [f"max {e.limit}" if e.limit is not None else "", f"for {e.turns} turns" if e.turns else "",
               f"until turn {e.until}" if e.until is not None else ""]
        lim = [x for x in lim if x]
        return f"whenever {render_event(e)}" + (f" ({', '.join(lim)})" if lim else "") + f": {_body(e.then)}"
    if t == "StageStart":
        return f"at stage start: {_body(e.then)}"
    if t == "Growth":
        return f"growth, whenever {render_event(e.event)}: {_body(e.mods)}"
    if t == "Replay":
        return f"replay self, whenever {render_event(e.event)} (max {e.limit}, {e.per_turn} per turn)"
    if t == "UseCond":
        return f"use if {render_cond(e.cond)}"
    if t == "ResCost":
        return f"cost {e.res} {e.amount}"
    if t == "Unknown":
        return f"?「{e.text}」"
    d = to_rule(e)
    op = d.pop("do")
    return op + "(" + ", ".join(f"{k}={v}" for k, v in d.items()) + ")"


def render(effects) -> str:
    """Effects as one readable line, `; ` between them."""
    return "; ".join(render_effect(e) for e in effects)


def render_card(c: Card) -> str:
    """A card's rules as readable lines: cost, use conditions, flags, then `on use: …`."""
    out = []
    cost = f"cost {c.cost}" + (" direct" if c.direct else "")
    for res, amt in c.res_costs:
        cost += f", {res} {amt}"
    out.append(cost)
    if c.conds:
        out.append("use if " + " and ".join(render_cond(x) for x in c.conds))
    flags = [n for n, on in (("once", c.once), ("unique", c.unique), ("starts in hand", c.start_in_hand)) if on]
    if flags:
        out.append(", ".join(flags))
    grow = [e for e in c.effects if type(e).__name__ in ("Growth", "Replay")]
    use = [e for e in c.effects if e not in grow]
    if use:
        out.append("on use: " + render(use))
    out.extend(render_effect(e) for e in grow)
    return "\n".join(out)


# ───────────────────────────── cards ─────────────────────────────

FLAGS = ("once", "unique", "start_in_hand")


def card_to_rule(c: Card) -> dict:
    """A Card as its DB entry (without status / icon, which the compiler adds)."""
    cost: dict = {"stamina": c.cost}
    if c.direct:
        cost["direct"] = True
    if c.res_costs:
        cost["resources"] = {r: a for r, a in c.res_costs}
    d = {"plan": c.plan, "type": c.card_type, "rarity": c.rarity, "upgraded": c.upgraded, "cost": cost,
         "flags": [f for f in FLAGS if getattr(c, f)]}
    if c.conds:
        d["use_if"] = [to_rule(x) for x in c.conds]
    d["rules"] = rules_of(c.effects)
    d["rule_text"] = render_card(c)
    d["source_text"] = list(c.lines)
    if "idol-unique" in c.tags:
        d["search_tag"] = "idol-unique"
    return d


def card_from_rule(name: str, d: dict) -> Card:
    try:
        effects = effects_of(d.get("rules"))
        conds = effects_of(d.get("use_if"))
        cost = d.get("cost") or {}
        flags = set(d.get("flags") or ())
        return Card(
            name=name, plan=d.get("plan") or "", card_type=d.get("type") or "active", rarity=d.get("rarity") or "",
            upgraded=bool(d.get("upgraded")), cost=int(cost.get("stamina") or 0), direct=bool(cost.get("direct")),
            res_costs=tuple((k, v) for k, v in (cost.get("resources") or {}).items()), conds=conds,
            effects=effects, once="once" in flags, unique="unique" in flags, start_in_hand="start_in_hand" in flags,
            lines=tuple(d.get("source_text") or ()),
            unknown=tuple(e.text for e in _walk(effects) if isinstance(e, Unknown)),
            tags=frozenset(_effect_tags(effects)) | (frozenset({"idol-unique"})
                    if d.get("search_tag") == "idol-unique" else frozenset()),
        )
    except RuleError as e:
        raise RuleError(f"{name}: {e}") from None


def apply_override(entry: dict, ov) -> dict:
    """An override is a rule list (replaces `rules`) or an object of fields to replace (rules, use_if, cost,
    flags, type, …). The result has status "override" and a fresh rule_text."""
    patch = {"rules": ov} if isinstance(ov, list) else {k: v for k, v in ov.items() if not k.startswith("_")}
    out = {**entry, **patch, "status": "override"}
    out["rule_text"] = render_card(card_from_rule("", out))
    return out


def rules_dir() -> Path:
    return Path(os.environ["GK_RULES"]) if os.environ.get("GK_RULES") else RULES_DIR


def _read(p: Path) -> dict:
    return json.loads(p.read_text()) if p.is_file() else {}


@lru_cache(maxsize=4)
def _db(d: str, mtimes: tuple) -> dict[str, dict]:
    root = Path(d)
    db = _read(root / "cards.json")
    if not db:
        raise FileNotFoundError(f"no card rule DB at {root / 'cards.json'} (run tools/exam/compile_rules.py)")
    for name, ov in _read(root / "overrides.json").items():
        if name.startswith("_"):
            continue
        db[name] = apply_override(db.get(name) or {}, ov)
    return db


def _mtimes(root: Path) -> tuple:
    return tuple(p.stat().st_mtime if p.is_file() else 0 for p in (root / "cards.json", root / "overrides.json"))


def card_db(root: str | Path | None = None) -> dict[str, dict]:
    """name → card rule entry, overrides applied; re-read when the files change."""
    root = Path(root or rules_dir())
    return _db(str(root), _mtimes(root))


@lru_cache(maxsize=4)
def _cards(d: str, mtimes: tuple) -> dict[str, Card]:
    return {n: card_from_rule(n, e) for n, e in _db(d, mtimes).items()}


def load_cards(root: str | Path | None = None) -> dict[str, Card]:
    """name → Card for every compiled skill card (rules/cards.json + overrides.json). No text is parsed."""
    root = Path(root or rules_dir())
    return _cards(str(root), _mtimes(root))


def item_db(root: str | Path | None = None) -> dict[str, dict]:
    """name → P item rule entry (rules/items.json)."""
    return _read(Path(root or rules_dir()) / "items.json")


def drink_from_rule(name: str, d: dict) -> Drink:
    try:
        effects = effects_of(d.get("rules"))
        return Drink(
            name=name, plan=d.get("plan") or "", rarity=d.get("rarity") or "",
            effects=effects, lines=tuple(d.get("source_text") or ()),
            unknown=tuple(e.text for e in _walk(effects) if isinstance(e, Unknown)),
        )
    except RuleError as e:
        raise RuleError(f"{name}: {e}") from None


@lru_cache(maxsize=4)
def _drinks_db(d: str, mtime: float) -> dict[str, dict]:
    return _read(Path(d) / "drinks.json")


def _drink_mtime(root: Path) -> float:
    p = root / "drinks.json"
    return p.stat().st_mtime if p.is_file() else 0.0


def drink_db(root: str | Path | None = None) -> dict[str, dict]:
    """name → P drink rule entry (rules/drinks.json); re-read when the file changes."""
    root = Path(root or rules_dir())
    return _drinks_db(str(root), _drink_mtime(root))


@lru_cache(maxsize=4)
def _drinks(d: str, mtime: float) -> dict[str, Drink]:
    return {n: drink_from_rule(n, e) for n, e in _drinks_db(d, mtime).items()}


def load_drinks(root: str | Path | None = None) -> dict[str, Drink]:
    """name → Drink for every compiled P drink (rules/drinks.json). No text is parsed."""
    root = Path(root or rules_dir())
    return _drinks(str(root), _drink_mtime(root))


# ───────────────────────────── stage configs ─────────────────────────────

def _parser_hash() -> str:
    """The text parser's source: a stage compiled by an older parser is compiled again."""
    global _PARSER
    if _PARSER is None:
        directory = Path(__file__).parent
        _PARSER = hashlib.sha1(b"".join((directory / f).read_bytes()
                                       for f in ("effects.py", "compiler.py"))).hexdigest()[:8]
    return _PARSER


_PARSER: str | None = None


def stage_source(config: dict) -> str:
    """A hash of the text a stage's `rules` section was compiled from (events, items, custom) and of the
    parser that compiled it."""
    src = {"events": {str(k): v for k, v in (config.get("events") or {}).items()},
           "items": list(config.get("items") or []), "custom": config.get("custom") or {}, "parser": _parser_hash()}
    if config.get("custom_instances") or config.get("custom_unresolved"):
        src.update(deck=config["deck"], custom_instances=config.get("custom_instances"),
                   custom_unresolved=config.get("custom_unresolved"))
    if config.get("challenge") or config.get("is_lesson"):
        src.update(challenge=config.get("challenge"), is_lesson=bool(config.get("is_lesson")))
    return hashlib.sha1(json.dumps(src, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def is_compiled(config: dict) -> bool:
    r = config.get("rules")
    return isinstance(r, dict) and r.get("source") == stage_source(config)


def stage_rules(config: dict) -> tuple[dict[int, tuple[Effect, ...]], list[tuple[Effect, ...]], dict[str, Card]]:
    """(turn → event effects, [item effects], name → customised Card) from a compiled stage config."""
    if not is_compiled(config):
        raise RuleError("stage config has no up-to-date `rules` section (gk.exam.compiler.compile_stage)")
    r = config["rules"]
    try:
        events = {int(k): effects_of(v) for k, v in (r.get("events") or {}).items()}
    except ValueError:
        raise RuleError("rules.events: keys must be turn numbers") from None
    items = [effects_of(x) for x in r.get("items") or ()]
    custom = {n: card_from_rule(n, e) for n, e in (r.get("custom") or {}).items()}
    return events, items, custom
