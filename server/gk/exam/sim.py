"""学マス exam / stage battle simulator — thin Python facade over Rust `gk_py.PyExam` (`crates/gk-exam`).

Use:

    lib = load_cards()
    s = new_state([lib[n] for n in deck], turns=[18.99, 16.5, ...], stamina=30, rng=rng, lib=lib)
    while not s.done:
        a = choose(s)                 # search.py, or any policy over legal_actions(s)
        step(s, a, rng)               # apply + end_turn when the turn is over

All battle rule execution (`begin`, `apply`, `close_turn`, `end_turn`, `step`, `legal_actions`,
`playable`, `stamina_cost`, `shuffle_pile`, `choice_points`, `add_stage`, `run`, effect/trigger/
delayed/buff/drink/lesson simulation) runs in Rust `crates/gk-exam` via `gk_py.PyExam`.
"""
from __future__ import annotations

import json
import random
from typing import Any, Mapping

from . import _rust
from .effects import Card, Drink, RepeatNext
from .rulelang import card_to_rule, effects_of, load_cards, load_drinks, rules_of, to_rule

REST = -1
DRINK_BASE = -2
HAND_MAX = 5


def drink_action(slot: int) -> int:
    """Encode P-drink slot `slot` (0, 1, 2, …) as a negative action id without colliding with REST."""
    return DRINK_BASE - slot


def is_drink_action(action: int) -> bool:
    return action <= DRINK_BASE


def drink_slot(action: int) -> int:
    return DRINK_BASE - action


DRAW_PER_TURN = 3
REST_HEAL = 2

# Rule constants mirrored from `crates/gk-exam/src/state.rs` (checked against master data by `master_values.py`).
GOOD_MULT = 1.5
PERFECT_PER_TURN = 0.1
STANCE_SCORE = {
    ("strength", 1): 2.0, ("strength", 2): 2.5,
    ("preserve", 1): 0.5, ("preserve", 2): 0.25,
    ("fullpower", 1): 3.0, ("leisure", 1): 0.0,
}
STANCE_COST = {
    ("strength", 1): 2.0, ("strength", 2): 2.0,
    ("preserve", 1): 0.5, ("preserve", 2): 0.25,
    ("leisure", 1): 0.0,
}
PRESERVE_RELEASE = {1: (5, 0, 1), 2: (8, 5, 1)}
LEISURE_RELEASE = (10, 5, 1)
HALF_COST_MULT, DOUBLE_COST_MULT = 0.5, 2
FULLPOWER_AT = 10
BAD_MULT = 0.667
ANXIETY_MULT = 0.667
META_PREP, META_SHOW = 1, 2
META_SCORE = {META_PREP: 0.75, META_SHOW: 1.25}
META_GAIN = {META_PREP: 1, META_SHOW: -1}
DEBUFFS = (
    "score_down", "bad", "anxiety", "double_cost", "no_genki", "whim", "slump", "timid", "nervous",
    "no_heal", "hand_down", "no_active", "no_mental", "no_card", "cost_add",
)
WHIM_COSTS = (1, 2, 3, 4, 5, 6, 7, 7, 8, 8, 9, 9, 10, 11, 12, 13, 14, 15)

# 眠気: cost 0, no effect, レッスン中1回
SLEEPY = Card(
    name="眠気", plan="", card_type="trouble", rarity="", upgraded=False, cost=0, direct=False,
    res_costs=(), conds=(), effects=(), once=True, unique=False, start_in_hand=False,
)

_U64_MASK = (1 << 64) - 1


def _seed(rng: random.Random | None) -> int:
    return 0 if rng is None else (rng.getrandbits(64) & _U64_MASK)


# ───────────────────────────── dirty-tracked container proxies ─────────────────────────────

def _make_tracked(base: type, mutators: tuple[str, ...]) -> type:
    def __init__(self, items, dirty: set[str], key: str):
        base.__init__(self, items)
        self._dirty = dirty
        self._key = key

    def copy(self):
        return base(self)

    ns: dict[str, Any] = {"__slots__": ("_dirty", "_key"), "__init__": __init__, "copy": copy}
    for m in mutators:
        orig = getattr(base, m)

        def _wrap(fn):
            def method(self, *args, **kw):
                out = fn(self, *args, **kw)
                self._dirty.add(self._key)
                return out
            return method

        ns[m] = _wrap(orig)
    return type(f"_Tracked{base.__name__.title()}", (base,), ns)


_TrackedList = _make_tracked(list, (
    "__setitem__", "__delitem__", "append", "extend", "insert", "pop", "remove", "clear",
    "reverse", "sort", "__iadd__", "__imul__",
))
_TrackedDict = _make_tracked(dict, (
    "__setitem__", "__delitem__", "pop", "popitem", "clear", "update", "setdefault", "__ior__",
))
_TrackedSet = _make_tracked(set, (
    "add", "remove", "discard", "pop", "clear", "update", "intersection_update",
    "difference_update", "symmetric_difference_update", "__ior__", "__iand__", "__isub__", "__ixor__",
))


# ───────────────────────────── rule JSON helpers ─────────────────────────────

def _card_rule_if_custom(c: Card, base_cards: dict[str, Card]) -> str | None:
    if c.name == "眠気" and c == SLEEPY:
        return None
    base = base_cards.get(c.name)
    if base is c or base == c:
        return None
    return json.dumps(card_to_rule(c), ensure_ascii=False)


def _drink_to_spec(d: Drink | None, base_drinks: dict[str, Drink]) -> dict | None:
    if d is None:
        return None
    base = base_drinks.get(d.name)
    if base is d or base == d:
        return {"name": d.name}
    return {
        "name": d.name,
        "rule": {
            "plan": d.plan,
            "rarity": d.rarity,
            "rules": rules_of(d.effects),
            "source_text": list(d.lines),
        },
    }


def _drinks_json(drinks) -> str:
    base_drinks = load_drinks()
    return json.dumps([_drink_to_spec(d, base_drinks) for d in drinks], ensure_ascii=False)


def _delayed_to_json(delayed) -> str:
    return json.dumps([[int(t), bool(at_end), rules_of(effs)] for t, at_end, effs in delayed], ensure_ascii=False)


def _delayed_from_json(js: str) -> list[tuple[int, bool, tuple]]:
    return [(int(t), bool(at_end), effects_of(effs)) for t, at_end, effs in json.loads(js)]


def _triggers_to_json(triggers) -> str:
    out = []
    for trig, left, expiry, count, owner in triggers:
        raw = rules_of([trig])[0]
        raw.pop("do", None)
        out.append({
            "trigger": raw,
            "left": left,
            "expiry": expiry,
            "count": int(count),
            "owner": owner,
        })
    return json.dumps(out, ensure_ascii=False)


def _triggers_from_json(js: str) -> list[tuple]:
    out = []
    for row in json.loads(js):
        trig = effects_of([{"do": "trigger", **row["trigger"]}])[0]
        out.append((trig, row["left"], row["expiry"], int(row["count"]), row["owner"]))
    return out


# ───────────────────────────── State facade ─────────────────────────────

def _scalar_prop(name: str):
    def getter(self: State):
        return getattr(self._exam, name)

    def setter(self: State, value):
        setattr(self._exam, name, value)

    return property(getter, setter)


def _list_prop(name: str):
    def getter(self: State):
        c = self._cache.get(name)
        if c is None:
            c = _TrackedList(getattr(self._exam, name), self._dirty, name)
            self._cache[name] = c
        return c

    def setter(self: State, value):
        lst = list(value)
        setattr(self._exam, name, lst)
        self._cache[name] = _TrackedList(lst, self._dirty, name)
        self._dirty.discard(name)

    return property(getter, setter)


def _dict_prop(name: str):
    def getter(self: State):
        c = self._cache.get(name)
        if c is None:
            c = _TrackedDict(getattr(self._exam, name), self._dirty, name)
            self._cache[name] = c
        return c

    def setter(self: State, value):
        d = dict(value)
        setattr(self._exam, name, d)
        self._cache[name] = _TrackedDict(d, self._dirty, name)
        self._dirty.discard(name)

    return property(getter, setter)


class State:
    """Rust-backed exam battle state wrapping `gk_py.PyExam`.

    All scalar fields read/write straight through to Rust; mutable containers use dirty-tracked
    proxies flushed automatically before any Rust execution call (`_flush()`).
    """

    _FIELDS = (
        "lib", "cards", "mods", "deck", "hand", "discard", "removed", "held",
        "turn", "max_turns", "mults", "score", "stamina", "max_stamina",
        "genki", "impression", "focus", "motivation", "good", "perfect", "fullpower", "fullpower_total",
        "enthusiasm", "consumed_genki", "consumed_impression", "consumed_stamina",
        "stance", "stance_level", "stance_counts", "stance_changes",
        "tbuff", "cost_cut", "debuff_immune", "debuff_order", "pct", "fresh",
        "plays_left", "cards_used", "turn_uses", "turn_active_uses", "turn_mental_uses",
        "delayed", "triggers", "repeat", "next_cost",
        "turn_over", "done", "skipped", "trouble", "last_type", "turn_types", "extra_draw",
        "meta", "meta_half", "unfresh", "whim", "forced", "chosen", "known",
        "reshuffle_u", "reshuffle_pos",
        "drinks", "is_lesson", "clear_score", "perfect_score",
    )

    __slots__ = (
        "_exam", "_lib", "_cards", "_cards_stale", "_drinks", "_drinks_stale",
        "_cache", "_dirty", "_card_by_name",
    )

    def __new__(cls) -> "State":
        return cls._wrap(_rust.load().PyExam.blank(), {}, [], [])

    @classmethod
    def _wrap(
        cls,
        exam: Any,
        lib: dict[str, Card],
        cards: list[Card],
        drinks: list[Drink | None],
        card_by_name: dict[str, Card] | None = None,
    ) -> "State":
        s = object.__new__(cls)
        s._exam = exam
        s._lib = lib
        s._dirty = set()
        s._cache = {}
        s._cards = _TrackedList(cards, s._dirty, "cards")
        s._cards_stale = False
        s._drinks = _TrackedList(drinks, s._dirty, "drinks")
        s._drinks_stale = False
        s._card_by_name = (
            dict(card_by_name)
            if card_by_name is not None
            else {c.name: c for c in cards}
        )
        return s

    # ── internal sync between Python proxies and Rust PyExam ──

    def _invalidate(self) -> None:
        self._cache.clear()
        self._cards_stale = True
        self._drinks_stale = True

    def _sync_cards(self) -> None:
        if not self._cards_stale:
            return
        names = self._exam.card_names
        cur = self._cards
        base_cards = None
        for i, name in enumerate(names):
            if i < len(cur):
                if cur[i].name != name:
                    c = self._lib.get(name)
                    if c is None:
                        if base_cards is None:
                            base_cards = load_cards()
                        c = base_cards.get(name)
                    if c is not None:
                        list.__setitem__(cur, i, c)
                        self._card_by_name.setdefault(name, c)
            else:
                if name == "眠気":
                    c = SLEEPY
                else:
                    c = self._card_by_name.get(name) or self._lib.get(name)
                    if c is None:
                        if base_cards is None:
                            base_cards = load_cards()
                        c = base_cards.get(name)
                if c is None:
                    c = Card(
                        name=name, plan="", card_type="active", rarity="", upgraded=name.endswith("+"),
                        cost=0, direct=False, res_costs=(), conds=(), effects=(), once=False,
                        unique=False, start_in_hand=False,
                    )
                list.append(cur, c)
                self._card_by_name.setdefault(name, c)
        if len(cur) > len(names):
            del cur[len(names):]
            self._dirty.discard("cards")
        self._cards_stale = False

    def _sync_drinks(self) -> None:
        if not self._drinks_stale:
            return
        names = self._exam.drinks
        cur = self._drinks
        base_drinks = None
        for i, name in enumerate(names):
            if i < len(cur):
                if name is None:
                    if cur[i] is not None:
                        list.__setitem__(cur, i, None)
                elif cur[i] is None or cur[i].name != name:
                    if base_drinks is None:
                        base_drinks = load_drinks()
                    list.__setitem__(cur, i, base_drinks.get(name))
            else:
                if name is None:
                    list.append(cur, None)
                else:
                    if base_drinks is None:
                        base_drinks = load_drinks()
                    list.append(cur, base_drinks.get(name))
        if len(cur) > len(names):
            del cur[len(names):]
            self._dirty.discard("drinks")
        self._drinks_stale = False

    def _flush(self) -> None:
        if not self._dirty:
            return
        dirty = self._dirty
        exam = self._exam
        # Order matters: `cards` before `mods`, and `pct` before `fresh`.
        if "cards" in dirty:
            base_cards = load_cards()
            specs = []
            for c in self._cards:
                self._card_by_name[c.name] = c
                specs.append((c.name, _card_rule_if_custom(c, base_cards)))
            exam.sync_cards(_rust.library(), specs)
            self._cards_stale = False
            dirty.discard("cards")
        if "mods" in dirty:
            exam.mods = [tuple(m) for m in self._cache["mods"]]
            dirty.discard("mods")
        if "pct" in dirty:
            exam.pct = {
                k: [(float(v), None if t is None else int(t)) for v, t in xs]
                for k, xs in self._cache["pct"].items()
            }
            dirty.discard("pct")
        if "fresh" in dirty:
            exam.fresh = list(self._cache["fresh"])
            dirty.discard("fresh")
        if "drinks" in dirty:
            exam.set_drinks_json(_rust.library(), _drinks_json(self._drinks))
            self._drinks_stale = False
            dirty.discard("drinks")
        if "triggers" in dirty:
            exam.triggers_json = _triggers_to_json(self._cache["triggers"])
            dirty.discard("triggers")
        if "delayed" in dirty:
            exam.delayed_json = _delayed_to_json(self._cache["delayed"])
            dirty.discard("delayed")
        if "repeat" in dirty:
            exam.repeat = [
                (int(r.n), bool(r.active_only), int(r.uses), r.turns, str(r.filter))
                for r in self._cache["repeat"]
            ]
            dirty.discard("repeat")
        for k in list(dirty):
            val = self._cache.get(k)
            if val is not None:
                setattr(exam, k, dict(val) if isinstance(val, dict) else list(val))
            dirty.discard(k)

    def copy(self) -> "State":
        """A copy that shares nothing mutable with this state (the rng is never in it)."""
        self._flush()
        self._sync_cards()
        self._sync_drinks()
        return State._wrap(
            self._exam.clone_exam(),
            self._lib,
            list(self._cards),
            list(self._drinks),
            self._card_by_name,
        )

    def to_exam(self, seed: int = 0) -> Any:
        """Return a cloned `gk_py.PyExam` synchronized with this state."""
        self._flush()
        return self._exam.clone_exam(int(seed) & _U64_MASK)

    def to_snapshot(self) -> dict[str, Any]:
        """Serialize the entire Rust `State` to a JSON-compatible dict for full-state persistence."""
        self._flush()
        return json.loads(self._exam.to_snapshot_json(_rust.library()))

    @classmethod
    def from_snapshot(
        cls,
        snapshot: Mapping[str, Any] | str,
        *,
        lib: dict[str, Card] | None = None,
        custom_cards: Mapping[str, Card] | None = None,
        seed: int = 0,
    ) -> "State":
        """Restore a full `State` from a `to_snapshot()` dict or JSON string."""
        if isinstance(snapshot, str):
            snap_json = snapshot
            snap_dict = json.loads(snapshot)
        else:
            snap_dict = dict(snapshot)
            snap_json = json.dumps(snap_dict, ensure_ascii=False)
        custom_json = (
            json.dumps({n: card_to_rule(c) for n, c in custom_cards.items()}, ensure_ascii=False)
            if custom_cards
            else None
        )
        exam = _rust.load().PyExam.from_snapshot(
            _rust.library(), snap_json, custom_json, int(seed) & _U64_MASK
        )
        lib_dict = dict(lib) if lib is not None else load_cards()
        if custom_cards:
            lib_dict.update(custom_cards)
        s = cls._wrap(exam, lib_dict, [], [])
        s._cards_stale = True
        s._drinks_stale = True
        s._sync_cards()
        overrides = snap_dict.get("card_overrides") or {}
        if overrides:
            from .rulelang import card_from_rule

            names = snap_dict.get("card_names") or []
            for raw_idx, rule in overrides.items():
                idx = int(raw_idx)
                if 0 <= idx < len(s._cards) and idx < len(names):
                    list.__setitem__(s._cards, idx, card_from_rule(names[idx], rule))
        s._sync_drinks()
        return s

    # ── tuple properties (immutable values) ──

    @property
    def reshuffle_u(self) -> tuple[tuple[float, float], ...]:
        return tuple(self._exam.reshuffle_u)

    @reshuffle_u.setter
    def reshuffle_u(self, value) -> None:
        self._exam.reshuffle_u = [(float(lo), float(hi)) for lo, hi in (value or ())]

    @property
    def forced(self) -> tuple:
        return tuple(self._exam.forced)

    @forced.setter
    def forced(self, value) -> None:
        self._exam.set_forced(list(value or ()))

    @property
    def chosen(self) -> tuple:
        return tuple(self._exam.chosen)

    @chosen.setter
    def chosen(self, value) -> None:
        self._exam.chosen = [(k, list(opts), ch) for k, opts, ch in (value or ())]

    # ── structured container properties ──

    @property
    def lib(self) -> dict[str, Card]:
        return self._lib

    @lib.setter
    def lib(self, value: dict[str, Card]) -> None:
        self._lib = value or {}

    @property
    def cards(self) -> list[Card]:
        self._sync_cards()
        return self._cards

    @cards.setter
    def cards(self, value) -> None:
        self._cards = _TrackedList(value, self._dirty, "cards")
        self._cards_stale = False
        self._dirty.add("cards")

    @property
    def drinks(self) -> list[Drink | None]:
        self._sync_drinks()
        return self._drinks

    @drinks.setter
    def drinks(self, value) -> None:
        self._drinks = _TrackedList(value, self._dirty, "drinks")
        self._drinks_stale = False
        self._dirty.add("drinks")

    @property
    def pct(self) -> dict[str, tuple[tuple[float, int | None], ...]]:
        c = self._cache.get("pct")
        if c is None:
            raw = self._exam.pct
            c = _TrackedDict({k: tuple(xs) for k, xs in raw.items()}, self._dirty, "pct")
            self._cache["pct"] = c
        return c

    @pct.setter
    def pct(self, value: dict) -> None:
        norm = {k: tuple(xs) for k, xs in value.items()}
        self._exam.pct = {k: [(float(v), None if t is None else int(t)) for v, t in xs] for k, xs in norm.items()}
        self._cache["pct"] = _TrackedDict(norm, self._dirty, "pct")
        self._dirty.discard("pct")

    @property
    def fresh(self) -> set[str]:
        c = self._cache.get("fresh")
        if c is None:
            c = _TrackedSet(self._exam.fresh, self._dirty, "fresh")
            self._cache["fresh"] = c
        return c

    @fresh.setter
    def fresh(self, value) -> None:
        s = set(value)
        self._exam.fresh = list(s)
        self._cache["fresh"] = _TrackedSet(s, self._dirty, "fresh")
        self._dirty.discard("fresh")

    @property
    def delayed(self) -> list[tuple[int, bool, tuple]]:
        c = self._cache.get("delayed")
        if c is None:
            c = _TrackedList(_delayed_from_json(self._exam.delayed_json), self._dirty, "delayed")
            self._cache["delayed"] = c
        return c

    @delayed.setter
    def delayed(self, value) -> None:
        lst = list(value)
        self._exam.delayed_json = _delayed_to_json(lst)
        self._cache["delayed"] = _TrackedList(lst, self._dirty, "delayed")
        self._dirty.discard("delayed")

    @property
    def triggers(self) -> list[tuple]:
        c = self._cache.get("triggers")
        if c is None:
            c = _TrackedList(_triggers_from_json(self._exam.triggers_json), self._dirty, "triggers")
            self._cache["triggers"] = c
        return c

    @triggers.setter
    def triggers(self, value) -> None:
        lst = list(value)
        self._exam.triggers_json = _triggers_to_json(lst)
        self._cache["triggers"] = _TrackedList(lst, self._dirty, "triggers")
        self._dirty.discard("triggers")

    @property
    def repeat(self) -> list[RepeatNext]:
        c = self._cache.get("repeat")
        if c is None:
            c = _TrackedList(
                [RepeatNext(n, active_only, uses, turns, flt) for n, active_only, uses, turns, flt in self._exam.repeat],
                self._dirty,
                "repeat",
            )
            self._cache["repeat"] = c
        return c

    @repeat.setter
    def repeat(self, value) -> None:
        lst = list(value)
        self._exam.repeat = [(int(r.n), bool(r.active_only), int(r.uses), r.turns, str(r.filter)) for r in lst]
        self._cache["repeat"] = _TrackedList(lst, self._dirty, "repeat")
        self._dirty.discard("repeat")

    # ── convenience views ──

    @property
    def turns_left(self) -> int:
        return self.max_turns - self.turn + 1

    def hand_cards(self) -> list[tuple[int, Card]]:
        cards = self.cards
        return [(i, cards[i]) for i in self.hand]

    def remaining_drinks(self) -> int:
        return sum(1 for d in self.drinks if d is not None)

    def summary(self) -> str:
        drinks_s = f" drinks={[d.name for d in self.drinks if d is not None]}" if any(d is not None for d in self.drinks) else ""
        return (
            f"T{self.turn}/{self.max_turns} score={self.score} hp={self.stamina}/{self.max_stamina} "
            f"元気={self.genki} 好印象={self.impression} 集中={self.focus} やる気={self.motivation} "
            f"好調={self.good} 絶好調={self.perfect} 全力値={self.fullpower} 指針={self.stance}{self.stance_level} "
            f"hand={[self.cards[i].name for i in self.hand]}{drinks_s}"
        )


_SCALAR_PROPS = (
    "turn", "max_turns", "score", "stamina", "max_stamina", "genki", "impression", "focus",
    "motivation", "good", "perfect", "fullpower", "fullpower_total", "enthusiasm",
    "consumed_genki", "consumed_impression", "consumed_stamina", "stance", "stance_level",
    "stance_changes", "cost_cut", "debuff_immune", "plays_left", "cards_used", "turn_uses",
    "turn_active_uses", "turn_mental_uses", "turn_over", "done", "trouble", "last_type",
    "extra_draw", "meta", "meta_half", "unfresh", "known", "reshuffle_pos", "is_lesson",
    "clear_score", "perfect_score", "next_cost",
)
_LIST_PROPS = ("deck", "hand", "discard", "removed", "held", "mults", "turn_types", "mods", "debuff_order")
_DICT_PROPS = ("stance_counts", "tbuff", "whim", "skipped")

for _k in _SCALAR_PROPS:
    setattr(State, _k, _scalar_prop(_k))
for _k in _LIST_PROPS:
    setattr(State, _k, _list_prop(_k))
for _k in _DICT_PROPS:
    setattr(State, _k, _dict_prop(_k))


# ───────────────────────────── constructors & battle API ─────────────────────────────

def new_state(
    deck: list[Card],
    turns: list[float],
    stamina: int,
    rng: random.Random,
    *,
    max_stamina: int | None = None,
    lib: dict[str, Card] | None = None,
    start: bool = True,
    drinks: list[Drink | None] | tuple[Drink | None, ...] = (),
    is_lesson: bool | None = None,
    clear_score: int | None = None,
    perfect_score: int | None = None,
) -> State:
    """A fresh exam backed by Rust `gk_py.PyExam`. `turns` is each turn's parameter multiplier."""
    mod = _rust.load()
    rs_lib = _rust.library()
    base_cards = load_cards()

    deck_list = list(deck)
    deck_names = [c.name for c in deck_list]
    deck_overrides: dict[str, dict] = {}
    for idx, c in enumerate(deck_list):
        if c.name == "眠気" and c == SLEEPY:
            continue
        base = base_cards.get(c.name)
        if base is c or base == c:
            continue
        deck_overrides[str(idx)] = card_to_rule(c)

    eff_lib = lib or {}
    if not eff_lib:
        use_base_lib = False
        custom_lib: dict[str, dict] | None = None
    elif eff_lib is base_cards:
        use_base_lib = True
        custom_lib = None
    elif len(eff_lib) <= 64:
        use_base_lib = False
        custom_lib = {n: card_to_rule(c) for n, c in eff_lib.items()}
    else:
        diffs = {
            n: card_to_rule(c)
            for n, c in eff_lib.items()
            if (b := base_cards.get(n)) is None or (b is not c and b != c)
        }
        if len(eff_lib) >= len(base_cards) - 50:
            use_base_lib = True
            custom_lib = diffs or None
        else:
            use_base_lib = False
            custom_lib = {n: card_to_rule(c) for n, c in eff_lib.items()}

    drinks_list = list(drinks)
    drinks_js = _drinks_json(drinks_list) if drinks_list else None
    lesson_flag = (clear_score is not None or perfect_score is not None) if is_lesson is None else bool(is_lesson)

    exam = mod.PyExam.create(
        rs_lib,
        deck_names,
        [float(x) for x in turns],
        int(stamina),
        _seed(rng),
        None if max_stamina is None else int(max_stamina),
        bool(start),
        use_base_lib,
        json.dumps(deck_overrides, ensure_ascii=False) if deck_overrides else None,
        json.dumps(custom_lib, ensure_ascii=False) if custom_lib else None,
        drinks_js,
        lesson_flag,
        None if clear_score is None else int(clear_score),
        None if perfect_score is None else int(perfect_score),
    )
    return State._wrap(exam, eff_lib, deck_list, drinks_list)


def turn_type(s: State, turn: int | None = None) -> str:
    t = (turn or s.turn) - 1
    tts = s.turn_types
    return tts[t] if 0 <= t < len(tts) else ""


def set_battle_utility(s: State, utility: Mapping[str, Any] | None) -> None:
    """Attach a `BattleUtility` (dict: `kind`, `fail_score`, `hp_weight`, `drink_weight`,
    optional per-slot `drink_values`, `clear_bonus`, unified `lesson_eval`, and multi-tier
    `rivals`/`segments`) to `s`, or clear it with `None`. Copies and searches of `s` inherit it."""
    s._exam.set_battle_utility(dict(utility) if utility else None)


def battle_utility(s: State) -> dict[str, Any] | None:
    """The `BattleUtility` attached to `s` as a dict, or `None`."""
    u = s._exam.battle_utility
    return dict(u) if u is not None else None


def stamina_cost(s: State, inst: int) -> int:
    s._flush()
    return int(s._exam.stamina_cost(int(inst)))


def playable(s: State, inst: int) -> bool:
    s._flush()
    return bool(s._exam.playable(int(inst)))


def legal_actions(s: State) -> list[int]:
    """Playable card instance ids in hand, usable P-drink slots, then REST."""
    s._flush()
    return list(s._exam.legal_actions())


def shuffle_pile(s: State, rng: random.Random) -> None:
    """Sample the draw pile's unknown order: shuffle all but its top `s.known` cards."""
    s._flush()
    s._exam.shuffle_pile(_seed(rng))
    s._invalidate()


def _draw(s: State, rng: random.Random, n: int = 1) -> None:
    s._flush()
    s._exam.draw_seeded(int(n), _seed(rng))
    s._invalidate()


def _new_card(s: State, card: Card) -> int:
    s._flush()
    s._sync_cards()
    rule_js = _card_rule_if_custom(card, load_cards())
    idx = int(s._exam.push_card(_rust.library(), card.name, rule_js))
    list.append(s._cards, card)
    s._card_by_name[card.name] = card
    s._cache.pop("mods", None)
    return idx


def _upgrade(s: State, i: int) -> None:
    s._flush()
    s._exam.upgrade_inst(int(i))
    s._cards_stale = True


def option_key(s: State, i: int | None):
    return None if i is None else (s.cards[i].name, s.mods[i])


def distinct(s: State, pool: list[int]) -> list[int]:
    """`pool` without the instances identical to an earlier one (the same option)."""
    seen = set()
    out = []
    cards, mods = s.cards, s.mods
    for i in pool:
        k = (cards[i].name, mods[i])
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out


def choice_points(s: State, action: int, forced: tuple = ()) -> tuple:
    """The choice points (kind, option keys, key taken) that playing `action` from `s` meets."""
    s._flush()
    pts = s._exam.choice_points(int(action), list(forced) if forced else None)
    return tuple((kind, tuple(opts), chosen) for kind, opts, chosen in pts)


def run(
    s: State,
    effects,
    rng: random.Random,
    inst: int | None = None,
    depth: int = 0,
    direct: bool = False,
) -> None:
    """Run compiled effects directly against `s` in Rust."""
    s._flush()
    eff_js = json.dumps(rules_of(effects), ensure_ascii=False)
    s._exam.run_effects_json(eff_js, _seed(rng), inst, int(depth), bool(direct))
    s._invalidate()


def align_previews(s, proof, *, strict=False):
    """Apply repeated tooltip evidence to the bound instance only, including on replay."""
    from dataclasses import replace
    from . import instances
    from .effects import Score

    # Validate numeric evidence on a private binding so a malformed later
    # slot cannot leave a partially reordered hand.
    if not isinstance(proof, dict) or not any(isinstance(row, dict) and "battle_score" in row
                                             for row in proof.values()):
        instances.align_hand(s, proof, strict=strict)
        return
    bound = s.copy()
    instances.align_hand(bound, proof, strict=strict)
    updates = {}
    for pos, row in proof.items():
        if "battle_score" not in row:
            continue
        value = row["battle_score"]
        index = bound.hand[int(pos)]
        card = bound.cards[index]
        scores = [e for e in card.effects if isinstance(e, Score)]
        if (not row["custom"] or type(value) is not int or not 1 <= value <= 999
                or len(scores) != 1 or scores[0].per_used or scores[0].fp_pct):
            raise ValueError("ambiguous battle score")
        # Rust adds the per-instance parameter modifier at play time.
        base = value - bound.mods[index][0]
        updates[index] = replace(card, effects=tuple(
            replace(e, value=base) if isinstance(e, Score) else e for e in card.effects))
    s.hand[:], s.deck[:], s.discard[:] = bound.hand, bound.deck, bound.discard
    for index, card in updates.items():
        s.cards[index] = card


def seed_observed_piles(s: State, config: dict) -> None:
    """Restore an already-open scan by instance index. Turn zero runs begin() instead."""
    report = config.get("deck_read") or {}
    if s.turn <= 0 or not report.get("complete") or report.get("source") == "tracked":
        return
    zones = report.get("zones") or {}
    order = ("手札", "山札", "捨札", "除外")
    if any(not isinstance(zones.get(z), list) for z in order):
        return
    deck = [name for z in order for name in zones[z]]
    if (deck != config["deck"] or report.get("tab_count") != len(deck)
            or report.get("counts") != {z: len(zones[z]) for z in order}
            or s.deck != list(range(len(deck))) or s.hand or s.discard or s.removed or s.held):
        return
    # Scans flatten these four zones in order. Keep duplicate/custom copies distinct.
    ids = iter(s.deck)
    s.hand, s.deck, s.discard, s.removed = ([next(ids) for _ in zones[z]] for z in order)


def init_observed_stage(s, config, events, items, types, extra_draw, rng):
    """Run opening effects once, discarding synthetic draws in favour of the scan."""
    opening = s.turn == 1 and (config.get("deck_read") or {}).get("opening")
    add_stage(s, events, items, types, extra_draw=extra_draw, now=0 if opening else s.turn)
    if opening:
        hp = s.stamina
        begin(s, rng)
        # The scan already includes generated cards and removals. Its indices
        # identify trained copies. Keep triggers, counters and freshness from begin.
        s.stamina = hp
        s.deck, s.hand, s.discard, s.removed, s.held = list(range(len(config["deck"]))), [], [], [], []
        s.known = 0
    else:
        seed_challenge(s, config, items, rng)
    seed_observed_piles(s, config)


def seed_challenge(s: State, config: dict, items, rng: random.Random) -> None:
    """An already open battle skips turn-one effects in add_stage. Seed only its persistent
    Challenge effects before status observations overwrite the estimates. A turn-zero
    simulator instead runs these same item rules through begin()."""
    if s.turn > 0 and not config.get("is_lesson"):
        for index in config["rules"].get("challenge", {}):
            if effects := items[int(index)]:
                run(s, effects, rng)


def apply(s: State, action: int, rng: random.Random) -> None:
    """Play card instance `action` from hand, use a P-drink (`DRINK_BASE - slot`), or REST."""
    s._flush()
    s._exam.apply_seeded(int(action), _seed(rng))
    s._invalidate()


def close_turn(s: State, rng: random.Random) -> bool:
    """Turn end alone: delayed end effects, turn_end triggers, 好印象 scoring, discard, ticks."""
    s._flush()
    cont = bool(s._exam.close_turn_seeded(_seed(rng)))
    s._invalidate()
    return cont


def end_turn(s: State, rng: random.Random) -> None:
    """Turn end and the next turn's start."""
    s._flush()
    s._exam.end_turn_seeded(_seed(rng))
    s._invalidate()


def begin(s: State, rng: random.Random) -> None:
    """Start turn 1 of a state made with `new_state(..., start=False)` (after `add_stage`)."""
    s._flush()
    s._exam.begin_seeded(_seed(rng))
    s._invalidate()


def _compiled_rules(eff) -> list[dict]:
    if isinstance(eff, str) or any(isinstance(x, str) for x in eff):
        raise TypeError("add_stage takes compiled effects, not text (gk.exam.compiler.compile_text)")
    return [x if isinstance(x, dict) else to_rule(x) for x in eff]


def add_stage(
    s: State,
    events: dict | None = None,
    items: list | tuple = (),
    turn_types: list[str] | None = None,
    *,
    extra_draw: int = 0,
    now: int = 0,
) -> None:
    """Install compiled stage events, P items, turn types, and extra draw onto `s` in Rust."""
    ev_rules = {str(int(t)): _compiled_rules(eff) for t, eff in sorted((events or {}).items())}
    item_rules = [_compiled_rules(eff) for eff in items]
    s._flush()
    s._exam.add_stage(
        json.dumps(ev_rules, ensure_ascii=False),
        json.dumps(item_rules, ensure_ascii=False),
        list(turn_types) if turn_types is not None else None,
        int(extra_draw),
        int(now),
    )
    s._invalidate()


def step(s: State, action: int, rng: random.Random) -> None:
    s._flush()
    s._exam.step_seeded(int(action), _seed(rng))
    s._invalidate()


def trace_fired(s: State, enabled: bool) -> None:
    """Enable or disable Rust fired-effect attribution on `s` (for offline fidelity/divergence tools)."""
    s._exam.set_trace_fired(bool(enabled))


def take_fired(s: State) -> list[tuple]:
    """Drain and return fired-effect attribution records collected on `s`."""
    return list(s._exam.take_fired())
