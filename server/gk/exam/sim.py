"""学マス exam / stage battle simulator over the typed card effects of `effects.py`.

Use:

    lib = load_cards()
    s = new_state([lib[n] for n in deck], turns=[18.99, 16.5, ...], stamina=30, rng=rng, lib=lib)
    while not s.done:
        a = choose(s)                 # search.py, or any policy over legal_actions(s)
        step(s, a, rng)               # apply + end_turn when the turn is over

`apply(s, a, rng)` plays one card (a = card instance id) or rests (REST); it sets `s.turn_over` when no
plays are left. `end_turn(s, rng)` runs turn-end and the next turn's start (draw). Rules that are guesses
are marked ASSUMPTION and listed in docs/architecture.md (Exam engine).
"""
from __future__ import annotations

import math
import random
import re

from .effects import (
    Buff, Card, CardMod, Cond, Consume, Convert, Delayed, Draw, ExtraPlay, ExtraTurn, Gain,
    Growth, Heal, If, LoseStamina, MulRes, NextCost, RepeatNext, ResCost, Score, ScorePct, SetRes, Stance,
    StageStart, Trigger, Zone,
)
from .rulelang import effects_of

REST = -1
HAND_MAX = 5
DRAW_PER_TURN = 3
REST_HEAL = 2

# Score, cost and status rules follow the replay-calibrated gakumas-tools engine (github.com/surisuririsu/
# gakumas-tools, packages/gakumas-engine, resolvers.js / TurnManager.js / constants.js) and the wikis; see
# docs/architecture.md (Exam engine) for what is confirmed by road traces and what is still taken on trust.
GOOD_MULT = 1.5          # 好調: ×1.5
PERFECT_PER_TURN = 0.1   # 絶好調: +10% of 好調's bonus per remaining 好調 turn
# 指針 score multipliers (wiki: 強気 +100% / +150%, 温存 −50% / −75%, 全力 +200%, のんびり −100%)
STANCE_SCORE = {("strength", 1): 2.0, ("strength", 2): 2.5, ("preserve", 1): 0.5, ("preserve", 2): 0.25,
                ("fullpower", 1): 3.0, ("leisure", 1): 0.0}
# 指針 体力 cost multipliers (強気 ×2, 温存 ×0.5 / ×0.25, のんびり ×0)
STANCE_COST = {("strength", 1): 2.0, ("strength", 2): 2.0, ("preserve", 1): 0.5, ("preserve", 2): 0.25,
               ("leisure", 1): 0.0}
# leaving 温存: (熱意, 固定元気, plays) at level 1 / 2; leaving のんびり: 固定元気+5, one play, 熱意+10 (not into 全力)
PRESERVE_RELEASE = {1: (5, 0, 1), 2: (8, 5, 1)}
LEISURE_RELEASE = (10, 5, 1)
HALF_COST_MULT, DOUBLE_COST_MULT = 0.5, 2
FULLPOWER_AT = 10
# 不調: card score ×0.667 (master data ExamSetting.examGimmickParameterDebuffPermil = 667)
BAD_MULT = 0.667
# 不安: 元気 gains ×0.67 (wiki: 元気増加量33%減少)
ANXIETY_MULT = 0.67
# メタモルフォーゼ (氷渡香名江): (支度) the first half of the turns: 集中/好調/絶好調 gains +1, score ×0.75;
# (披露) after: gains −1, score ×1.25, a factor of its own (stage 19: with 増加100% a hit is ×2.5, not ×2.25).
# Road trace 氷渡香名江-11 (20 turns) switched after T10.
META_PREP, META_SHOW = 1, 2
META_SCORE = {META_PREP: 0.75, META_SHOW: 1.25}
META_GAIN = {META_PREP: 1, META_SHOW: -1}
DEBUFFS = ("score_down", "bad", "anxiety", "double_cost", "no_genki", "whim", "slump", "timid", "hand_down",
           "no_active", "no_mental", "no_card", "cost_add")
WHIM_COSTS = (1, 2, 3, 4, 5, 6, 7, 7, 8, 8, 9, 9, 10, 11, 12, 13, 14, 15)

# 眠気: cost 0, no effect, レッスン中1回 — playing it spends a play and removes it (the user confirmed it is playable)
SLEEPY = Card(name="眠気", plan="", card_type="trouble", rarity="", upgraded=False, cost=0, direct=False,
              res_costs=(), conds=(), effects=(), once=True, unique=False, start_in_hand=False)

_TURN_BUFFS = ("half_cost", "double_cost", "no_genki", "stance_lock", "pride", "enthusiasm_extend",
               "no_active", "no_mental", "no_card", "bad", "anxiety", "whim", "slump")



class State:
    __slots__ = (
        "lib", "cards", "mods", "deck", "hand", "discard", "removed", "held",
        "turn", "max_turns", "mults", "score", "stamina", "max_stamina",
        "genki", "impression", "focus", "motivation", "good", "perfect", "fullpower", "fullpower_total",
        "enthusiasm", "consumed_genki", "consumed_impression", "consumed_stamina",
        "stance", "stance_level", "stance_counts", "stance_changes",
        "tbuff", "cost_cut", "debuff_immune", "pct", "fresh",
        "plays_left", "cards_used", "turn_uses", "delayed", "triggers", "repeat", "next_cost",
        "turn_over", "done", "skipped", "trouble", "last_type", "turn_types", "extra_draw",
        "meta", "meta_half", "unfresh", "whim", "forced", "chosen", "known",
    )

    def copy(self) -> "State":   # replaced below by a generated, unrolled version (the hot path of search)
        n = State.__new__(State)
        for k in State.__slots__:
            v = getattr(self, k)
            setattr(n, k, v.copy() if k in _COPIED else v)
        return n

    # convenience views
    @property
    def turns_left(self) -> int:
        return self.max_turns - self.turn + 1

    def hand_cards(self) -> list[tuple[int, Card]]:
        return [(i, self.cards[i]) for i in self.hand]

    def summary(self) -> str:
        return (f"T{self.turn}/{self.max_turns} score={self.score} hp={self.stamina}/{self.max_stamina} "
                f"元気={self.genki} 好印象={self.impression} 集中={self.focus} やる気={self.motivation} "
                f"好調={self.good} 絶好調={self.perfect} 全力値={self.fullpower} 指針={self.stance}{self.stance_level} "
                f"hand={[self.cards[i].name for i in self.hand]}")


# State fields that copy() duplicates; the rest are immutable or shared (`skipped` is a shared tally,
# informational only; `lib`, `mults`, `turn_types` are never mutated in place)
_COPIED = frozenset(("mods", "cards", "deck", "hand", "discard", "removed", "held", "stance_counts", "tbuff", "pct",
                     "fresh", "delayed", "triggers", "repeat"))


def _gen_copy():
    body = "".join(f"    n.{k} = self.{k}{'.copy()' if k in _COPIED else ''}\n" for k in State.__slots__)
    ns = {"State": State}
    exec(f"def copy(self):\n    n = State.__new__(State)\n{body}    return n\n", ns)
    ns["copy"].__doc__ = "A copy that shares nothing mutable with this state (the rng is never in it)."
    return ns["copy"]


State.copy = _gen_copy()


def new_state(deck: list[Card], turns: list[float], stamina: int, rng: random.Random, *, max_stamina: int | None = None,
              lib: dict[str, Card] | None = None, start: bool = True) -> State:
    """A fresh exam. `turns` is each turn's parameter multiplier (1899% → 18.99), so len(turns) turns."""
    s = State.__new__(State)
    s.lib = lib or {}
    s.cards = list(deck)
    s.mods = [(0, 0, 0, 0)] * len(deck)   # (param, times, cost, genki) per instance
    order = list(range(len(deck)))
    rng.shuffle(order)
    innate = [i for i in order if deck[i].start_in_hand]
    rest = [i for i in order if not deck[i].start_in_hand]
    s.deck = rest + innate          # top of the deck is the end of the list
    s.hand, s.discard, s.removed, s.held = [], [], [], []
    s.turn, s.max_turns, s.mults = 1, len(turns), list(turns)
    s.score = 0
    s.stamina, s.max_stamina = stamina, max_stamina or stamina
    s.genki = s.impression = s.focus = s.motivation = s.good = s.perfect = 0
    s.fullpower = s.fullpower_total = s.enthusiasm = s.consumed_genki = s.consumed_impression = s.consumed_stamina = 0
    s.stance, s.stance_level, s.stance_counts, s.stance_changes = "", 0, {}, 0
    s.tbuff = {}          # name → remaining turns
    s.cost_cut = s.debuff_immune = 0
    s.pct = {}            # boost/gain/add/score_boost → tuple of (value, turns or None)
    s.fresh = set()
    s.plays_left = 1
    s.cards_used = s.turn_uses = 0
    s.delayed = []        # (turn, at_end, effects)
    s.triggers = []       # (Trigger, remaining limit or None, expiry turn or None, counter, owner inst)
    s.repeat = []         # RepeatNext still waiting
    s.next_cost = None    # (value, uses)
    s.turn_over = s.done = False
    s.skipped = {}
    s.trouble = 0
    s.last_type = ""      # card type of the last card played (直前に…を使用した状態)
    s.turn_types = []     # per turn 'vo'/'da'/'vi' (add_stage), empty when unknown
    s.extra_draw = 0      # cards drawn each turn start on top of DRAW_PER_TURN (応援)
    s.meta = 0            # メタモルフォーゼ: 0 none, META_PREP (支度), META_SHOW (披露)
    s.meta_half = 0       # 支度 becomes 披露 once this many turns have ended
    s.unfresh = False     # in the turn-start phase: statuses gained now tick at this turn's end
    s.whim = {}
    s.forced = ()
    s.chosen = ()
    s.known = 0           # the top cards of the draw pile whose order is known (a fixed deal, gk.exam.deals)
    for i, c in enumerate(deck):   # 成長 effects watch from the start
        for e in c.effects:
            if isinstance(e, Growth):
                s.triggers.append((Trigger(e.event.event, e.mods, e.event.filter, e.event.n, e.event.limit,
                                           cond=e.event.cond), None, None, 0, i))
    if start:
        _start_turn(s, rng, first=True)
    return s


# ───────────────────────────── helpers ─────────────────────────────

def _skip(s: State, what: str) -> None:
    s.skipped[what] = s.skipped.get(what, 0) + 1


def _pct(s: State, key: str) -> float:
    return sum(v for v, _ in s.pct.get(key, ()))


def _add_pct(s: State, key: str, value: float, turns: int | None) -> None:
    have = s.pct.get(key, ())
    if not s.unfresh and not any(f.startswith(f"pct:{key}:") for f in s.fresh):
        s.fresh.add(f"pct:{key}:{len(have)}")   # entries from this index on were gained this turn
    s.pct[key] = have + ((value, turns),)


def _turn_mult(s: State) -> float:
    return s.mults[min(s.turn, s.max_turns) - 1]


def turn_type(s: State, turn: int | None = None) -> str:
    t = (turn or s.turn) - 1
    return s.turn_types[t] if 0 <= t < len(s.turn_types) else ""


def _down(s: State) -> float:
    """パラメータ上昇量減少: (1 − sum of %), floored at 0."""
    return max(0.0, 1 - _pct(s, "score_down") / 100)


def _stance_mult(s: State) -> float:
    return STANCE_SCORE.get((s.stance, s.stance_level), 1.0) if s.stance else 1.0


def _ceil(x: float) -> int:
    return math.ceil(x - 1e-9)


def _hit(s: State, base: float, focus_mult: float = 1.0, good_mult: float = 1.0, enth_mult: float = 1.0) -> int:
    """One parameter hit, rounded up: v = ceil(base + ceil(集中 × (1 + 集中強化)) × mult + 熱意);
    v = ceil(v × 好調/絶好調 × 指針 × (1 + 増加%) × (1 − 減少%) [× メタモルフォーゼ 0.75 / 1.25] [× 不調]);
    points = ceil(v × turn multiplier). Nothing when base ≤ 0."""
    if base <= 0 or s.tbuff.get("slump"):   # スランプ: スコアが上昇しない
        return 0
    focus = _ceil(s.focus * (1 + _pct(s, "boost_focus") / 100))   # 集中強化 rounds up first (stage 19 T11)
    v = _ceil(base + focus * focus_mult + s.enthusiasm * enth_mult)
    m = 1.0
    if s.good > 0:
        bonus = GOOD_MULT - 1 + (PERFECT_PER_TURN * s.good if s.perfect > 0 else 0)
        m *= 1 + bonus * good_mult * (1 + _pct(s, "boost_good") / 100)
    m *= _stance_mult(s)
    m *= 1 + _pct(s, "score_boost") / 100
    m *= max(0.0, 1 - _pct(s, "score_down") / 100)
    if s.meta:   # メタモルフォーゼ: its own factor, not one more 増加/減少 % (stage 19: ×2 boost × 1.25 披露)
        m *= META_SCORE[s.meta]
    if s.tbuff.get("bad"):
        m *= BAD_MULT
    pts = _ceil(_ceil(v * m) * _turn_mult(s))
    s.score += pts
    return pts


def _value(s: State, res: str) -> float:
    if res == "stamina":
        return s.stamina
    return getattr(s, res)


def check(s: State, c: Cond) -> bool:
    k = c.kind
    if k == "res":
        v = _value(s, c.res)
        op = c.op
        return (v >= c.value if op == ">=" else v <= c.value if op == "<=" else v < c.value if op == "<"
                else v > c.value if op == ">" else v == c.value)
    if k == "buff":
        return bool(s.tbuff.get(c.name)) != c.negate
    if k == "last_type":
        return s.last_type == c.name
    if k == "turn_type":
        return turn_type(s) == c.name
    if k == "active":
        return _value(s, c.res) > 0
    if k == "inactive":
        return _value(s, c.res) <= 0
    if k == "stamina_pct":
        v = 100 * s.stamina / max(1, s.max_stamina)
        return v >= c.value if c.op == ">=" else v <= c.value if c.op == "<=" else v >= c.value
    if k == "stance":
        r = s.stance == c.name and (not c.value or s.stance_level == c.value)
        return r != c.negate
    if k == "any_stance":
        return bool(s.stance)
    if k == "turn_ge":
        return s.turn >= c.value
    if k == "turns_left_le":
        return s.turns_left <= c.value
    if k == "turn_eq":
        return s.turn == c.value
    if k == "last_turn":
        return s.turn == s.max_turns
    if k == "trouble_ge":
        return s.trouble >= c.value
    if k == "pile_trouble_ge":
        return sum(1 for i in s.deck + s.discard if s.cards[i].card_type == "trouble") >= c.value
    if k == "removed_ge":
        return len(s.removed) >= c.value
    if k == "pile_ge":
        return len(s.deck) + len(s.discard) >= c.value
    if k == "stance_count":
        return s.stance_counts.get(c.name, 0) >= c.value
    if k == "stance_changes":
        return s.stance_changes >= c.value
    if k == "clear_pct_le":
        return True   # lessons only; an exam has no CLEAR bar
    if k == "fullpower_total_ge":
        return s.fullpower_total >= c.value
    if k == "hand_named_ge":
        return sum(1 for i in s.hand if s.cards[i].name.startswith(c.name)) >= c.value
    if k == "never":
        return False
    return True


def stamina_cost(s: State, inst: int) -> int:
    """ceil(cost × 指針 × (½ under 消費体力減少) × (2 under 消費体力増加)) − 消費体力削減, at least 0."""
    c = s.cards[inst]
    cost = max(0, c.cost + s.mods[inst][2])
    if s.whim and inst in s.whim:
        cost = s.whim[inst]   # ASSUMPTION: 気まぐれ fixes the base cost; 指針 and 消費体力減少/増加 still apply
    if s.next_cost is not None:
        cost = s.next_cost[0]
    m = STANCE_COST.get((s.stance, s.stance_level), 1.0) if s.stance else 1.0
    if s.tbuff.get("half_cost"):
        m *= HALF_COST_MULT
    if s.tbuff.get("double_cost"):
        m *= DOUBLE_COST_MULT
    return max(0, _ceil(cost * m) - s.cost_cut)


def playable(s: State, inst: int) -> bool:
    c = s.cards[inst]
    if s.tbuff.get("no_card"):
        return False
    if (c.card_type == "active" and s.tbuff.get("no_active")) or (c.card_type == "mental" and s.tbuff.get("no_mental")):
        return False
    if s.tbuff and any(k.startswith("no_tag:") and k[7:] in c.tags for k in s.tbuff):
        return False
    for cond in c.conds:
        if not check(s, cond):
            return False
    for res, amt in c.res_costs:
        if _value(s, res) < amt:
            return False
    cost = stamina_cost(s, inst)
    if c.direct:
        return cost <= s.stamina
    return cost <= s.stamina + s.genki


def legal_actions(s: State) -> list[int]:
    """Playable card instance ids in hand, then REST (always legal while the exam runs)."""
    if s.done or s.turn_over:
        return []
    acts = []
    seen = set()
    for i in s.hand:
        if playable(s, i):
            key = (s.cards[i].name, s.mods[i])   # identical copies are one action
            if key not in seen:
                seen.add(key)
                acts.append(i)
    acts.append(REST)
    return acts


# ───────────────────────────── zones ─────────────────────────────

def shuffle_pile(s: State, rng: random.Random) -> None:
    """Sample the draw pile's unknown order: shuffle all but its top `s.known` cards, whose order is known."""
    k = min(s.known, len(s.deck))
    if k:
        below = s.deck[:len(s.deck) - k]
        rng.shuffle(below)
        s.deck[:len(below)] = below
    else:
        rng.shuffle(s.deck)


def _draw(s: State, rng: random.Random, n: int = 1) -> None:
    for _ in range(n):
        if not s.deck:
            if not s.discard:
                return
            s.deck = s.discard
            s.discard = []
            rng.shuffle(s.deck)
        i = s.deck.pop()
        if len(s.hand) < HAND_MAX:
            s.hand.append(i)
            _fire(s, rng, "move", filt="hand", owner=i)
        else:
            s.discard.append(i)


def _new_card(s: State, card: Card) -> int:
    s.cards.append(card)
    s.mods.append((0, 0, 0, 0))
    return len(s.cards) - 1


def _upgrade(s: State, i: int) -> None:
    c = s.cards[i]
    # P図鑑 spells some base cards with a kanji 一 (虹色ドリーマ一) but their + card with ー
    if not c.upgraded and (u := s.lib.get(c.name + "+") or s.lib.get(re.sub(r"(?<=[ァ-ヶ])一", "ー", c.name) + "+")):
        s.cards[i] = u


def _mod(s: State, i: int, field: str, delta: int) -> None:
    p, t, c, g = s.mods[i]
    if field == "param":
        p += delta
    elif field == "times":
        t += delta
    elif field in ("cost", "stamina_cost"):
        c += delta
    elif field == "genki":
        g += delta
    else:
        _skip(s, "CardMod:" + field)
        return
    s.mods[i] = (p, t, c, g)


def _scope(s: State, scope: str, owner: int | None) -> list[int]:
    if scope == "self":
        return [owner] if owner is not None else []
    if scope == "hand":
        return list(s.hand)
    if scope == "held":
        return list(s.held)
    every = s.deck + s.hand + s.discard + s.held
    if scope == "all":
        return every
    if scope in ("active", "mental"):
        return [i for i in every if s.cards[i].card_type == scope]
    if scope.startswith("tag:"):
        tag, _, only = scope[4:].partition("+")
        return [i for i in every if tag in s.cards[i].tags and (not only or s.cards[i].card_type == only)]
    if scope.startswith("name:"):
        return [i for i in every if s.cards[i].name.startswith(scope[5:])]
    return []


def _zone(s: State, z: Zone, rng: random.Random, owner: int | None) -> None:
    op = z.op
    if op == "upgrade_hand":
        for i in s.hand:
            _upgrade(s, i)
    elif op == "replace_hand":
        n = len(s.hand)
        s.discard.extend(s.hand)
        s.hand = []
        _draw(s, rng, n)
    elif op == "gen_sleepy":
        for _ in range(z.n):
            if s.debuff_immune > 0:    # ASSUMPTION: 低下状態無効 also blocks 眠気
                s.debuff_immune -= 1
                continue
            i = _new_card(s, SLEEPY)
            s.trouble += 1
            if z.where == "top":
                s.deck.append(i)
            elif z.where == "discard":
                s.discard.append(i)
            else:
                s.deck.insert(rng.randrange(len(s.deck) + 1), i)
    elif op == "unremove":
        if z.src in ("cost", "rarity"):  # only cards costing at least n (消費体力がN以上) / of these rarities
            ok = ((lambda c: c.cost >= z.n) if z.src == "cost" else (lambda c: c.rarity.upper() in z.name.split(",")))
            moved = [i for i in s.removed if ok(s.cards[i])]
            s.removed = [i for i in s.removed if not ok(s.cards[i])]
        else:
            moved, s.removed = s.removed, []
        s.trouble += sum(1 for i in moved if s.cards[i].card_type == "trouble")
        if z.where == "random":
            for i in moved:
                s.deck.insert(rng.randrange(len(s.deck) + 1), i)
        else:
            s.deck[:0] = moved
    elif op == "copy_hand_bottom":
        # 手札をN枚まで選択し、山札の一番下に複製: a choice of none or one hand card (trouble cards excluded:
        # ASSUMPTION), N times; the trigger's use is spent whatever is chosen (the 選択 page opening spends it)
        taken: set[int] = set()
        for _ in range(z.n):
            pool = [i for i in s.hand if s.cards[i].card_type != "trouble" and i not in taken]
            i = choose(s, rng, op, [None] + distinct(s, pool))
            if i is None:
                break
            taken.add(i)
            s.deck.insert(0, _new_card(s, s.cards[i]))
    elif op == "remove_trouble":  # every trouble card in the deck and discard to 除外
        for pile in (s.deck, s.discard):
            gone = [i for i in pile if s.cards[i].card_type == "trouble"]
            for i in gone:
                pile.remove(i)
                s.removed.append(i)
            s.trouble -= len(gone)
    elif op == "remove_sleepy":
        for pile in (s.deck, s.discard):
            for i in pile:
                if s.cards[i] is SLEEPY:
                    pile.remove(i)
                    s.removed.append(i)
                    s.trouble -= 1
                    return
    elif op in ("hold_pick", "hold_hand"):
        # ASSUMPTION: no none option, the parser keeps no 「まで」 (only 本領発揮's 「2枚まで」 has it)
        src = s.hand if op == "hold_hand" else (s.deck if z.src == "deck" else None)
        for _ in range(z.n):
            pool = src if src is not None else s.deck + s.discard
            pool = [i for i in pool if s.cards[i] is not SLEEPY and i != owner]
            if not pool:
                break
            best = choose(s, rng, op, distinct(s, pool))
            for pile in (s.hand, s.deck, s.discard):
                if best in pile:
                    pile.remove(best)
                    break
            s.held.append(best)
            _fire(s, rng, "move", filt="held", owner=best)
    elif op == "hold_self":
        if owner is not None:
            for pile in (s.discard, s.removed):
                if owner in pile:
                    pile.remove(owner)
                    s.held.append(owner)
                    break
    elif op == "unhold_to_hand":
        while s.held and len(s.hand) < HAND_MAX:
            s.hand.append(s.held.pop(0))
    elif op == "gen_upgraded_to_hand":
        ups = [c for c in s.lib.values() if c.upgraded and c.card_type != "trouble" and c.plan in ("", "フリー")]
        if ups and len(s.hand) < HAND_MAX:
            s.hand.append(_new_card(s, rng.choice(ups)))
    elif op == "move_random":
        for _ in range(z.n):
            pool = [i for i in s.deck + s.discard if not z.name or s.cards[i].card_type == z.name
                    or s.cards[i].rarity == z.name]
            if not pool:
                break
            i = rng.choice(pool)
            (s.deck if i in s.deck else s.discard).remove(i)
            s.deck.append(i)
    elif op == "move_named" and z.where == "hand":
        for pile in (s.deck, s.discard):
            for i in list(pile):
                if s.cards[i].name.startswith(z.name) and len(s.hand) < HAND_MAX:
                    pile.remove(i)
                    s.hand.append(i)
    else:
        _skip(s, "Zone:" + op)


# ───────────────────────────── choice points (docs/architecture.md, Choice points) ─────────────────────────────

def option_key(s: State, i: int | None):
    return None if i is None else (s.cards[i].name, s.mods[i])


def distinct(s: State, pool: list[int]) -> list[int]:
    """`pool` without the instances identical to an earlier one (the same option)."""
    seen = set()
    out = []
    for i in pool:
        k = (s.cards[i].name, s.mods[i])
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out


def choose(s: State, rng: random.Random, kind: str, opts: list) -> int | None:
    """A choice point among `opts` (card instances, None for none): the next `s.forced` key if it is one of
    them (or a card name naming one; a forced key is used up either way), else a uniform draw. Logged in
    `s.chosen`."""
    keys = tuple(option_key(s, i) for i in opts)
    k = None
    if s.forced:
        want, s.forced = s.forced[0], s.forced[1:]
        if want in keys:
            k = keys.index(want)
        elif isinstance(want, str):
            k = next((j for j, x in enumerate(keys) if x and x[0] == want), None)
    if k is None:
        k = rng.randrange(len(opts)) if len(opts) > 1 else 0
    s.chosen = s.chosen + ((kind, keys, keys[k]),)
    return opts[k]


def choice_points(s: State, action: int, forced: tuple = ()) -> tuple:
    """The choice points (kind, option keys, key taken) that playing `action` from `s` meets, on a copy with a
    fixed rng, taking the `forced` keys at the first ones."""
    c = s.copy()
    c.forced, c.chosen = tuple(forced), ()
    apply(c, action, random.Random(0))
    return c.chosen


# ───────────────────────────── effects ─────────────────────────────

def _gain(s: State, rng: random.Random, g: Gain, inst: int | None, depth: int) -> None:
    res = g.res
    amt = g.amount
    if g.per_used:
        n, inc = g.per_used
        if n > 0:
            amt += inc * (s.cards_used // n)
        else:   # 山札か捨札にあるスキルカードN枚につき
            amt = inc * ((len(s.deck) + len(s.discard)) // -n)
    if res == "genki":
        if s.tbuff.get("no_genki") and not g.fixed:
            return   # 元気増加無効 does not block 固定元気 (road trace 氷渡香名江-11 T9)
        if inst is not None and g is _first_genki(s.cards[inst]):
            amt += s.mods[inst][3]
        if not g.fixed:
            amt += s.motivation * g.mot_mult    # やる気 adds to every 元気 gain
            if s.tbuff.get("anxiety"):
                amt *= ANXIETY_MULT
            amt = max(0, amt - _pct(s, "timid"))   # 弱気: each stack −1 (no turns, no decay)
        amt = amt * (1 + _pct(s, "gain_genki") / 100) + _pct(s, "add_genki")
    elif res in ("impression", "focus", "motivation", "good", "perfect", "fullpower", "enthusiasm"):
        if s.meta and amt > 0 and res in ("focus", "good", "perfect"):
            amt += META_GAIN[META_PREP if s.meta == META_PREP else META_SHOW]   # メタモルフォーゼ
        amt = amt * (1 + _pct(s, "gain_" + res) / 100) + _pct(s, "add_" + res)
    amt = math.ceil(amt - 1e-9)
    if res == "stamina":
        s.stamina = min(s.max_stamina, s.stamina + amt)
        return
    if res == "fullpower":
        s.fullpower_total += amt
    had = getattr(s, res)
    setattr(s, res, had + amt)
    if res in ("good", "perfect", "impression") and had <= 0 < amt and not s.unfresh:
        s.fresh.add(res)   # newly applied: no tick at this turn's end (added to a running one: ticks)
    if depth < 3 and amt > 0:
        _fire(s, rng, "gain", filt=res, n=amt, depth=depth + 1)


def _first_genki(c: Card):
    for e in c.effects:
        if isinstance(e, Gain) and e.res == "genki":
            return e
    return None


def _stance(s: State, rng: random.Random, kind: str, level: int, depth: int = 0) -> None:
    if s.tbuff.get("stance_lock") or (s.stance == "fullpower" and kind) or (s.stance == "leisure" and kind == "preserve"):
        return   # 全力 holds until the next turn start; のんびり cannot go to 温存
    old, old_level = s.stance, s.stance_level
    if kind == old and kind in ("strength", "preserve"):
        level = min(2, max(level, old_level + 1))   # the same 指針 again steps up a level
    if old == "preserve" and kind != "preserve" and kind != "leisure":
        enth, genki, plays = PRESERVE_RELEASE.get(old_level, (0, 0, 0))
        s.enthusiasm += enth
        s.genki += genki
        s.plays_left += plays
    if old == "leisure" and kind != "leisure":
        enth, genki, plays = LEISURE_RELEASE
        s.genki += genki
        s.plays_left += plays
        if kind != "fullpower":
            s.enthusiasm += enth
    if not kind:
        s.stance, s.stance_level = "", 0
        return
    s.stance, s.stance_level = kind, (1 if kind in ("fullpower", "leisure") else level)
    s.stance_changes += 1
    s.stance_counts[kind] = s.stance_counts.get(kind, 0) + 1
    if depth < 3:
        _fire(s, rng, "stance_enter", filt=kind, n=s.stance_level, depth=depth + 1)
        _fire(s, rng, "stance_change", depth=depth + 1)


def run(s: State, effects, rng: random.Random, inst: int | None = None, depth: int = 0) -> None:
    mods = s.mods[inst] if inst is not None else (0, 0, 0, 0)
    for e in effects:
        t = type(e)
        if t is Score:
            base = e.value + mods[0]
            if e.fp_pct:
                base += s.fullpower_total * e.fp_pct / 100
            if e.per_used:
                base += e.per_used[1] * (s.cards_used // e.per_used[0])
            for _ in range(max(1, e.times + mods[1])):
                _hit(s, base, e.focus_mult, e.good_mult, e.enth_mult)
        elif t is Gain:
            _gain(s, rng, e, inst, depth)
        elif t is ScorePct:
            if e.res in ("consumed_genki", "consumed_stamina"):
                v = getattr(s, e.res)
            elif e.res == "fullpower_total":
                v = s.fullpower_total
            else:
                v = _value(s, e.res)
            # ASSUMPTION: %-of-resource score goes through the same 集中/好調 modifiers as パラメータ+N
            _hit(s, v * e.pct / 100)
        elif t is If:
            if check(s, e.cond):
                run(s, e.then, rng, inst, depth)
        elif t is Draw:
            _draw(s, rng, e.n)
        elif t is ExtraPlay:
            s.plays_left += e.n
        elif t is Stance:
            _stance(s, rng, e.kind, e.level, depth)
        elif t is Buff:
            _buff(s, e)
        elif t is Delayed:
            at = s.max_turns if e.turns < 0 else s.turn + e.turns
            s.delayed.append((at, e.at_end, e.then))
        elif t is Trigger:
            _install(s, e, inst, s.turn)
        elif t is StageStart:
            run(s, e.then, rng, inst, depth)
        elif t is Consume or t is ResCost:
            _consume(s, e.res, e.amount)
        elif t is SetRes:
            setattr(s, e.res, getattr(s, e.res) // 2 if e.half else e.value)
        elif t is MulRes:
            setattr(s, e.res, math.ceil(getattr(s, e.res) * e.factor - 1e-9))
        elif t is Convert:
            src = getattr(s, e.src) if not e.src.startswith("consumed_") else getattr(s, e.src, 0)
            _gain(s, rng, Gain(e.dst, src * e.pct / 100, fixed=True), None, depth)
        elif t is Heal:
            s.stamina = min(s.max_stamina, s.stamina + e.amount + math.ceil(s.max_stamina * e.pct_max / 100))
        elif t is LoseStamina:
            s.stamina = max(0, s.stamina - math.ceil(s.max_stamina * e.pct_max / 100))
        elif t is CardMod:
            for i in _scope(s, e.scope, inst):
                _mod(s, i, e.field, e.delta)
        elif t is Zone:
            _zone(s, e, rng, inst)
        elif t is RepeatNext:
            s.repeat.append(e)
        elif t is NextCost:
            s.next_cost = (e.value, e.uses)
        elif t is ExtraTurn:
            s.max_turns += e.n
            s.mults = s.mults + [s.mults[-1]] * e.n   # ASSUMPTION: an added turn keeps the last turn's multiplier
            if s.turn_types:
                s.turn_types = s.turn_types + [s.turn_types[-1]] * e.n
        elif t is Growth:
            continue
        else:
            _skip(s, t.__name__)


def _install(s: State, e: Trigger, inst: int | None, at: int) -> None:
    """Register trigger `e` as installed at the start of (or during) turn `at`."""
    if e.until is not None:
        expiry = e.until
    elif e.turns:
        expiry = at + e.turns - 1
        if e.event in ("turn_start", "turn_drawn"):
            expiry += 1   # 以降のNターンの間、ターン開始時 starts next turn
    else:
        expiry = None
    s.triggers.append((e, e.limit, expiry, 0, inst))


def _buff(s: State, e: Buff) -> None:
    k = e.kind
    if (k in DEBUFFS or k.startswith("no_tag:")) and s.debuff_immune > 0:
        s.debuff_immune -= 1
        return
    if k in _TURN_BUFFS or k.startswith("no_tag:"):
        if not s.tbuff.get(k) and not s.unfresh:
            s.fresh.add(k)
        s.tbuff[k] = s.tbuff.get(k, 0) + (e.turns or 1)
    elif k == "cost_cut":
        s.cost_cut += int(e.value)
    elif k == "cost_add":
        s.cost_cut -= int(e.value)
    elif k == "debuff_immune":
        s.debuff_immune += int(e.value)
    elif k.startswith(("boost_", "gain_", "add_")) or k in ("score_boost", "score_down", "impression_extra", "timid",
                                                             "hand_down"):
        _add_pct(s, k, e.value, e.turns)
    elif k == "metamorphosis":
        s.meta = int(e.value) or META_PREP
        s.meta_half = len(s.mults) // 2
    else:
        _skip(s, "Buff:" + k)


def _consume(s: State, res: str, amount: int) -> None:
    if res == "stamina":
        s.stamina = max(0, s.stamina - amount)
        return
    have = getattr(s, res)
    setattr(s, res, max(0, have - amount))
    if res == "genki":
        s.consumed_genki += min(have, amount)
    elif res == "impression":
        s.consumed_impression += min(have, amount)


def _fire(s: State, rng: random.Random, event: str, *, filt: str = "", n: int = 0, card: Card | None = None,
          owner: int | None = None, depth: int = 0, skip: frozenset = frozenset()) -> None:
    """Run the triggers for `event`; entries whose id() is in `skip` sit this one out."""
    if not s.triggers or depth > 3:
        return
    keep = []
    changed = False
    for entry in s.triggers:
        trig, left, expiry, count, inst = entry
        if skip and id(entry) in skip:
            keep.append(entry)
            continue
        if trig.event != event or (expiry is not None and s.turn > expiry):
            if expiry is not None and s.turn > expiry:
                changed = True
                continue
            keep.append(entry)
            continue
        if not _match(s, trig, filt, n, card, owner, inst):
            keep.append(entry)
            continue
        if trig.event == "every_use":
            count += 1
            # 「ターン内に…N回使用するごとに」 counts this turn's uses only; the rest count the whole battle
            if (s.turn_uses if trig.filter == "turn" else count) % max(1, trig.n):
                keep.append((trig, left, expiry, count, inst))
                changed = True
                continue
        if trig.cond is not None and not check(s, trig.cond):
            keep.append((trig, left, expiry, count, inst))
            continue
        run(s, trig.then, rng, inst, depth)
        changed = True
        if left is not None:
            left -= 1
            if left <= 0:
                continue
        keep.append((trig, left, expiry, count, inst))
    if changed or len(keep) != len(s.triggers):
        s.triggers = keep


def _match(s: State, trig: Trigger, filt: str, n: int, card: Card | None, owner: int | None, inst: int | None) -> bool:
    f = trig.filter
    ev = trig.event
    if ev in ("use", "used", "every_use"):
        if not f or f == "turn":
            return True
        if f == "self":
            return owner == inst
        if f in ("active", "mental"):
            return card is not None and card.card_type == f
        if f.startswith("tag:"):
            return card is not None and f[4:] in card.tags
        if f.startswith("name:"):
            return card is not None and card.name.startswith(f[5:])
        return False
    if ev == "gain":
        return f == filt and n >= trig.n
    if ev == "stance_enter":
        return f == filt and (not trig.n or trig.n == n)
    if ev == "move":
        return f == filt and owner == inst
    return True


# ───────────────────────────── turn flow ─────────────────────────────

def _start_turn(s: State, rng: random.Random, first: bool = False) -> None:
    s.plays_left = 1
    s.turn_uses = 0
    s.turn_over = False
    s.fresh = set()
    s.whim = {}
    s.unfresh = True   # statuses gained while the turn starts tick at its end like any other
    # 全力 lasts until the next turn start; 全力値 ≥ 10 enters it here (not the moment it reaches 10)
    entered = False
    if s.stance == "fullpower":
        s.stance, s.stance_level = "", 0
        _fire(s, rng, "fullpower_end")
    if s.fullpower >= FULLPOWER_AT and not s.tbuff.get("stance_lock"):
        s.fullpower -= FULLPOWER_AT
        _stance(s, rng, "fullpower", 1)
        entered = True
    due = [d for d in s.delayed if d[0] == s.turn and not d[1]]
    if due:
        s.delayed = [d for d in s.delayed if not (d[0] == s.turn and not d[1])]
        for _, _, eff in due:
            run(s, eff, rng)
    _fire(s, rng, "turn_start")
    n = max(0, DRAW_PER_TURN - int(_pct(s, "hand_down"))) + s.extra_draw   # 手札減少: draw fewer
    if first:
        n = max(n, sum(1 for i in s.deck if s.cards[i].start_in_hand))
    _draw(s, rng, n)
    if entered:   # 全力: one more play, and the 保留 cards come to hand
        s.plays_left += 1
        while s.held and len(s.hand) < HAND_MAX:
            s.hand.append(s.held.pop(0))
    if s.tbuff.get("whim") and not first:
        s.whim = {i: rng.choice(WHIM_COSTS) for i in s.hand}
    _fire(s, rng, "turn_drawn")
    s.unfresh = False


def apply(s: State, action: int, rng: random.Random) -> None:
    """Play card instance `action` from hand, or REST. Sets s.turn_over when the turn is done."""
    if action == REST:
        s.stamina = min(s.max_stamina, s.stamina + REST_HEAL)
        _fire(s, rng, "skip")
        s.turn_over = True
        return
    c = s.cards[action]
    cost = stamina_cost(s, action)
    if s.next_cost is not None:
        v, uses = s.next_cost
        s.next_cost = (v, uses - 1) if uses > 1 else None
    if c.direct:
        s.stamina -= cost
        s.consumed_stamina += cost  # ASSUMPTION: 消費した体力 counts what came off 体力, not what 元気 absorbed
    else:
        g = min(s.genki, cost)
        s.genki -= g
        s.consumed_genki += g
        s.stamina -= cost - g
        s.consumed_stamina += cost - g
        if cost - g > 0:
            _fire(s, rng, "cost_stamina")
    for res, amt in c.res_costs:
        _consume(s, res, amt)
    if s.stance == "strength" and s.stance_level == 2:
        s.stamina = max(0, s.stamina - 1)   # 強気2: 固定体力 −1 for every card used
    s.hand.remove(action)
    s.plays_left -= 1
    s.cards_used += 1
    s.turn_uses += 1
    _fire(s, rng, "use", card=c, owner=action)
    reps = 1
    if s.repeat:
        r = s.repeat[0]
        if not r.active_only or c.card_type == "active":
            reps += r.n
            s.repeat = s.repeat[1:] if r.uses <= 1 else [RepeatNext(r.n, r.active_only, r.uses - 1, r.turns)] + s.repeat[1:]
    had = list(s.triggers)   # held, not just their id()s: a dropped entry's id can be reused by a new one
    for _ in range(reps):
        run(s, c.effects, rng, action)
    old = {id(e) for e in had}
    fresh = frozenset(id(e) for e in s.triggers if id(e) not in old and e[0].event == "every_use"
                      and e[0].filter != "turn")
    if action not in s.held:
        (s.removed if c.once else s.discard).append(action)
        if c.once:
            if c.card_type == "trouble":
                s.trouble -= 1   # 除外以外にあるトラブルカード counts it no more
            _fire(s, rng, "removed")
    _fire(s, rng, "used", card=c, owner=action)
    _fire(s, rng, "every_use", card=c, owner=action, skip=fresh)
    s.last_type = c.card_type   # after every trigger: 直前に… means the card before the one being played
    if s.plays_left <= 0:
        s.turn_over = True


def end_turn(s: State, rng: random.Random) -> None:
    """Turn end (delayed end effects, triggers, 好印象, ticks, discard) and the next turn's start."""
    if close_turn(s, rng):
        _start_turn(s, rng)


def close_turn(s: State, rng: random.Random) -> bool:
    """Turn end alone: delayed end effects, turn_end triggers, 好印象 scoring, discard, ticks and the turn
    count; no next-turn start (delayed start effects, turn_start triggers, draw). True when a next turn
    should start (`end_turn` starts it), False when the battle is over."""
    due = [d for d in s.delayed if d[0] == s.turn and d[1]]
    if due:
        s.delayed = [d for d in s.delayed if not (d[0] == s.turn and d[1])]
        for _, _, eff in due:
            run(s, eff, rng)
    _fire(s, rng, "turn_end")
    # 好印象 scores like a card hit of 好印象 × (1 + 好印象強化) (so 集中, 好調, 指針 and the rounding apply too),
    # once more per 好印象追加発動 stack
    for _ in range(1 + int(_pct(s, "impression_extra"))):
        if s.impression > 0:
            _hit(s, s.impression * (1 + _pct(s, "boost_impression") / 100))
    s.discard.extend(s.hand)
    s.hand = []
    if s.turn >= s.max_turns:
        s.turn += 1
        s.done = True
        s.turn_over = True
        return False
    # turn-count statuses (好印象 too) tick down after scoring, except one newly applied (from 0) this turn
    # outside the turn-start phase; turns added to a running one do tick (road trace: 好調 1 + 8 + 4 at
    # turn 5 showed 12 at turn 6)
    for k in ("good", "perfect", "impression"):
        if getattr(s, k) > 0 and k not in s.fresh:
            setattr(s, k, getattr(s, k) - 1)
    for k in list(s.tbuff):
        if k not in s.fresh:
            s.tbuff[k] -= 1
            if s.tbuff[k] <= 0:
                del s.tbuff[k]
    for key, lst in list(s.pct.items()):
        new_from = next((int(f.rsplit(":", 1)[1]) for f in s.fresh if f.startswith(f"pct:{key}:")), len(lst))
        nl = tuple((v, t) if i >= new_from or t is None else (v, t - 1) for i, (v, t) in enumerate(lst))
        nl = tuple((v, t) for v, t in nl if t is None or t > 0)
        if nl:
            s.pct[key] = nl
        else:
            del s.pct[key]
    if not s.tbuff.get("enthusiasm_extend"):
        s.enthusiasm = 0     # 熱意 lasts the turn it was gained
    s.turn += 1
    if s.meta == META_PREP and s.turn - 1 >= s.meta_half:
        s.meta = META_SHOW   # メタモルフォーゼ(支度) → (披露) once the first half of the turns has ended
    if s.turn > s.max_turns:
        s.done = True
        s.turn_over = True
        return False
    return True


def begin(s: State, rng: random.Random) -> None:
    """Start turn 1 of a state made with `new_state(..., start=False)` (after `add_stage`)."""
    _start_turn(s, rng, first=True)


# ───────────────────────────── stage ─────────────────────────────

def add_stage(s: State, events: dict | None = None, items: list | tuple = (),
              turn_types: list[str] | None = None, *, extra_draw: int = 0, now: int = 0) -> None:
    """Put a stage's schedule into the state. Everything comes in as compiled rules (effects, or their JSON
    rules), never text: `gk.exam.rulelang.stage_rules(config)` reads them from a compiled stage config, and
    `gk.exam.compiler.compile_stage` / `compile_text` make them.

    events: absolute turn → that event's effects, run at that turn's start (after 好印象's decrement, before
    the draw); its conditions are checked then, and an `以降、…` event installs a trigger from then on.
    items: each P item's effects. Event-led items are triggers from the stage start; `試験・ステージ開始時、…`
    (StageStart) runs at turn 1's start and each `Nターン後、` part at turn 1+N. turn_types: 'vo'/'da'/'vi'
    per turn (ダンスターンなら). extra_draw: a permanent 応援 drawing that many more cards each turn start.
    now: the last turn whose start has already happened (0: none, so build the state with start=False and
    call `begin` after this). Anything scheduled at or before `now` is dropped as already applied, except
    triggers, which are installed as of their turn."""
    if turn_types is not None:
        s.turn_types = list(turn_types)
    s.extra_draw += extra_draw
    for t, eff in sorted((events or {}).items()):
        _schedule(s, _compiled(eff), int(t), now)
    for eff in items:
        _schedule(s, _compiled(eff), 1, now)


def _compiled(eff) -> tuple:
    if isinstance(eff, str) or any(isinstance(x, str) for x in eff):
        raise TypeError("add_stage takes compiled effects, not text (gk.exam.compiler.compile_text)")
    return tuple(effects_of([x])[0] if isinstance(x, dict) else x for x in eff)


def _schedule(s: State, effects, at: int, now: int) -> None:
    for e in effects:
        if isinstance(e, StageStart):
            _schedule(s, e.then, 1, now)
        elif isinstance(e, Delayed) and e.turns >= 0:
            when = at + e.turns
            if e.at_end:
                if when >= now:
                    s.delayed.append((when, True, e.then))
            else:
                _schedule(s, e.then, when, now)
        elif isinstance(e, Trigger) and at <= now:
            _install(s, e, None, at)
        elif isinstance(e, Buff) and e.kind == "metamorphosis" and at <= now:
            # a mode the status list does not show, so a mirror started later still needs it
            _buff(s, e)
            if s.meta == META_PREP and now > s.meta_half:
                s.meta = META_SHOW
        elif at > now:
            s.delayed.append((at, False, (e,)))


def step(s: State, action: int, rng: random.Random) -> None:
    apply(s, action, rng)
    if s.turn_over and not s.done:
        end_turn(s, rng)
