"""Pick a card to play: Monte-Carlo search over random draws, with a tuned greedy policy as rollout.

    stats = evaluate(state, budget=2.0)              # action → (mean final score, rollouts)
    stats = evaluate(state, 2.0, target=80000)       # action → (mean, rollouts, P(final ≥ target))
    rows = evaluate_spread(state, 2.0)               # action → {mean, rollouts, p10, p50, p90, sd, se}
    proj = projection(rows, action, state.turn)       # per future turn end: score p10/p25/p50/p75/p90
    a = choose(state, budget=2.0)                     # card instance id or sim.REST
    stats.choices[a]                                  # its best answer to the play's choice points (sim.choose)
    rows = evaluate_choices(state, a, 1.0)            # every answer raced, 1 s each: [(keys, mean, n, value)]

Solvers (SOLVERS, `solver=`; DEFAULT is "race"):
- "race": racing with common random numbers. Each round samples one world (a shuffle of the draw pile,
  whose order is unknown, and a seed) and plays every action still in the race in it to the end with
  `playout` (one-step greedy on `value`, weights fitted per plan by tools/exam/tune.py); an action whose
  paired difference to the leader is significantly below zero drops out; it stops at the budget or when one
  action is left. With `workers` > 1, helper processes race their own worlds and the results are pooled.
  A play that meets choice points is one candidate per answer (`variants`): the answer is searched with it.
- "plan": race over whole turn plans (`turn_plans`), reported per first play; with `weights="センス-timed"`
  the rollouts value resources by the multipliers of the turns that pay them out (`value_timed`). Not
  better than "race" on the bench (docs/architecture.md, Search), kept for experiments.
- "ucb": the first solver, kept for comparison: UCB1 over the root actions with `rollout` (greedy on
  `heuristic`, 15% random), the stored draw order taken as known.
tools/exam/bench.py compares them on saved stages (docs/architecture.md, Search).
"""
from __future__ import annotations

import functools
import logging
import math
import os
import random
import threading
import time

from . import _rust
from . import effects as _ef
from .sim import (
    REST, State, apply, choice_points, drink_slot, end_turn, is_drink_action, legal_actions, playable, shuffle_pile,
)

log = logging.getLogger("gk.exam.search")
_RUST_FALLBACK_LOGGED = False
_RUST_WEIGHTS = frozenset(("", "センス", "センス-timed", "ロジック", "アノマリー",
                           "sense", "sense-timed", "logic", "anomaly"))
_RUST_RACE_KEYS = frozenset(("eps", "z", "zf", "min_rounds", "elim0", "depth", "expand",
                             "only", "weights", "model", "horizon", "tuned"))
_RUST_BEAM_KEYS = frozenset(("width", "depth", "worlds", "expand", "only", "weights",
                             "model", "rollout_depth", "mode"))
_RUST_BEAM_MODES = frozenset(("auto", "pimc", "world", "worlds", "shared", "coupled"))

RACE_Z = 2.5
W_FOCUS = 1.0
W_GOOD = 4.0
W_PERFECT = 3.0
W_MOTIVATION = 0.6
W_GENKI = 0.35
W_STAMINA = 0.15
W_FULLPOWER = 1.0
W_DRINK_HOLD = 0.5
LESSON_HP_WEIGHT = 10.0
LESSON_DRINK_WEIGHT = 2.0


def lesson_outcome(s: State) -> float:
    """Terminal utility for produce lessons: perfect > clear > raw score, rewarding
    remaining stamina (and unused P-drinks) once the target score is reached."""
    goal = s.perfect_score if s.perfect_score is not None else s.clear_score
    rem_drinks = s.remaining_drinks()
    if goal is None:
        return float(s.score) + LESSON_HP_WEIGHT * s.stamina + LESSON_DRINK_WEIGHT * rem_drinks
    tier = max(1000.0, 2.0 * float(goal))
    if s.perfect_score is not None and s.score >= s.perfect_score:
        return 2.0 * tier + float(s.perfect_score) + LESSON_HP_WEIGHT * s.stamina + LESSON_DRINK_WEIGHT * rem_drinks
    if s.clear_score is not None and s.score >= s.clear_score:
        return tier + float(s.score) + 0.5 * s.stamina + 0.1 * rem_drinks
    return float(s.score)


def heuristic(s: State) -> float:
    """Final-score estimate: score so far plus a rough value of the resources still to pay out."""
    if s.is_lesson and (s.done or (s.perfect_score is not None and s.score >= s.perfect_score)):
        return lesson_outcome(s)
    left = s.max_turns - s.turn + (0 if s.turn_over else 1)
    if left <= 0 or s.done:
        return lesson_outcome(s) if s.is_lesson else float(s.score)
    mults = s.mults[s.turn - 1:]
    m = sum(mults) / len(mults) if mults else 1.0
    imp = s.impression
    k = min(imp, left)
    v = k * imp - k * (k - 1) / 2
    v += W_FOCUS * s.focus * min(left, 6)
    v += W_GOOD * min(s.good, left) + W_PERFECT * min(s.perfect, left)
    v += W_MOTIVATION * s.motivation * min(left, 6)
    v += W_GENKI * s.genki + W_STAMINA * s.stamina + W_FULLPOWER * s.fullpower
    if rem := s.remaining_drinks():
        v += W_DRINK_HOLD * rem
    est = s.score + m * v
    if s.is_lesson:
        if s.perfect_score is not None:
            est = min(est, float(s.perfect_score))
        est += 0.3 * s.stamina + 0.1 * s.remaining_drinks()
    return est


def greedy(s: State, rng: random.Random, eps: float = 0.0) -> int:
    acts = legal_actions(s)
    if len(acts) == 1:
        return acts[0]
    if eps and rng.random() < eps:
        return rng.choice(acts)
    best, best_v = REST, -math.inf
    scratch = random.Random(rng.random())
    for a in acts:
        c = s.copy()
        apply(c, a, scratch)
        v = heuristic(c)
        if v > best_v:
            best, best_v = a, v
    return best


def rollout(s: State, rng: random.Random, eps: float = 0.15) -> int:
    while not s.done:
        if s.turn_over:
            end_turn(s, rng)
            continue
        apply(s, greedy(s, rng, eps), rng)
    return s.score


# Weights of `value` (the rollout policy's state evaluation), fitted per plan by self-play of the
# one-step greedy policy (tools/exam/tune.py); a plan without its own entry takes the default.
WEIGHTS = {
    "": {"imp": 1.0, "focus": 1.0, "focus_h": 6, "good": 4.0, "perfect": 3.0, "motivation": 0.6, "mot_h": 6,
         "genki": 0.35, "stamina": 0.15, "fullpower": 1.0},
    "センス": {"imp": 1.0, "focus": 10.6436, "focus_h": 18, "good": 80.0, "perfect": 19.2308, "motivation": 0.6,
              "mot_h": 6, "genki": 0.35, "stamina": 2.5, "fullpower": 1.0, "good_focus": 0.88, "boost": 0.5,
              "low": -12.48, "perfect_good": 1.5, "timed": 1, "good_excess": 25.0, "play": 1.2, "turn_val": 40.0,
              "buff": 0.625, "debuff": 12.0, "trig": 1.664, "delayed": 0.5312, "trouble": 12.8},
    "センス-timed": {"imp": 1.0, "focus": 8.1874, "focus_h": 18, "good": 118.8818, "perfect": 20.4579,
                    "motivation": 0.6, "mot_h": 6, "genki": 0.3281, "stamina": 0.15, "fullpower": 1.0,
                    "good_focus": 0.6694, "boost": 0.5, "timed": 1},
    "ロジック": {"imp": 1.3, "focus": 1.0, "focus_h": 6, "good": 4.0, "perfect": 3.0, "motivation": 10.0,
                "mot_h": 18, "genki": 1.0, "stamina": 1.5, "fullpower": 1.0, "timed": 1,
                "finisher": 0.95, "imp_finisher": 0.25, "mot_genki": 1.0, "play": 1.0, "turn_val": 40.0,
                "buff": 1.0, "debuff": 20.0, "trig": 0.8, "delayed": 0.8, "trouble": 14.0, "no_genki": 1.0},
}


def plan_of(s: State) -> str:
    plans = [c.plan for c in s.cards if c.plan and c.plan != "フリー"]
    return max(set(plans), key=plans.count) if plans else ""


def weights_for(s: State) -> dict:
    return WEIGHTS.get(plan_of(s), WEIGHTS[""])


def value(s: State, w: dict) -> float:
    """`heuristic` with weights `w`: score so far plus a value of the resources still to pay out."""
    if s.is_lesson and (s.done or (s.perfect_score is not None and s.score >= s.perfect_score)):
        return lesson_outcome(s)
    if w.get("timed"):
        return value_timed(s, w)
    left = s.max_turns - s.turn + (0 if s.turn_over else 1)
    if left <= 0 or s.done:
        return lesson_outcome(s) if s.is_lesson else float(s.score)
    mults = s.mults[s.turn - 1:]
    m = sum(mults) / len(mults) if mults else 1.0
    imp = s.impression
    k = min(imp, left)
    v = w["imp"] * (k * imp - k * (k - 1) / 2)
    v += w["focus"] * s.focus * min(left, w["focus_h"])
    v += w["good"] * min(s.good, left) + w["perfect"] * min(s.perfect, left)
    v += w["motivation"] * s.motivation * min(left, w["mot_h"])
    v += w["genki"] * s.genki + w["stamina"] * s.stamina + w["fullpower"] * s.fullpower
    if rem := s.remaining_drinks():
        v += W_DRINK_HOLD * rem
    if w.get("good_focus"):
        v += w["good_focus"] * min(s.good, left) * s.focus
    if w.get("boost") and (b := s.pct.get("score_boost")):
        v += w["boost"] * sum(x * min(t or left, left) for x, t in b) / 100 * (10 + s.focus)
    if w.get("low"):
        v += w["low"] * max(0, 8 - s.stamina - s.genki) * min(left, 4)
    if w.get("perfect_good"):   # 絶好調 adds 10% per remaining 好調 turn to every hit it covers
        v += w["perfect_good"] * min(s.perfect, s.good, left) * min(s.good, left)
    est = s.score + m * v
    if s.is_lesson:
        if s.perfect_score is not None:
            est = min(est, float(s.perfect_score))
        est += 0.3 * s.stamina + 0.1 * s.remaining_drinks()
    return est


_CARD_EVAL_CACHE: dict[int, tuple[bool, bool, float, float, float]] = {}


def _card_eval_info(card) -> tuple[bool, bool, float, float, float]:
    """Cached `(once, is_trouble, genki_pct, mot_pct, imp_pct)` matching Rust `CardPool::eval_info`."""
    cid = id(card)
    info = _CARD_EVAL_CACHE.get(cid)
    if info is not None:
        return info
    gpct = mpct = ipct = 0.0

    def walk(effs) -> None:
        nonlocal gpct, mpct, ipct
        for e in effs:
            if isinstance(e, _ef.ScorePct):
                if e.res == "genki":
                    gpct += e.pct / 100.0
                elif e.res == "motivation":
                    mpct += e.pct / 100.0
                elif e.res == "impression":
                    ipct += e.pct / 100.0
            elif isinstance(e, _ef.If):
                walk(e.then)

    walk(card.effects)
    info = (bool(card.once), card.card_type == "trouble", gpct, mpct, ipct)
    if len(_CARD_EVAL_CACHE) > 4096:
        _CARD_EVAL_CACHE.clear()
    _CARD_EVAL_CACHE[cid] = info
    return info


def _eval_triggers_val(s: State, n: int, avg_m: float, eff_avg_m: float, w_foc: float, w_mot_scale: float) -> float:
    val = 0.0
    cur_t = s.turn if s.turn_over else max(0, s.turn - 1)
    good_m = (1.5 + (0.1 * s.good if s.perfect > 0 else 0.0)) if s.good > 0 else 1.0
    for trig, left, expiry, _count, _owner in s.triggers:
        rem_t = n if expiry is None else min(max(0, expiry - cur_t), n)
        if rem_t == 0:
            continue
        rem_f = float(rem_t)
        ev = trig.event
        if ev in ("turn_start", "turn_end", "turn_drawn"):
            fires = rem_f
        elif ev == "use":
            fires = 0.75 * rem_f if trig.filter in ("active", "mental") else 1.3 * rem_f
        elif ev == "every_use":
            fires = 1.3 * rem_f / max(1, trig.n)
        elif ev == "every_turns":
            fires = rem_f / max(1, trig.n)
        else:
            fires = 0.5 * rem_f
        if left is not None:
            fires = min(fires, float(max(0, left)))
        if fires <= 0.0:
            continue
        if trig.cond is not None:
            fires *= 0.7
        for e in trig.then:
            if isinstance(e, _ef.Gain):
                if e.res == "motivation":
                    val += fires * e.amount * (rem_f * 0.5) * w_mot_scale * avg_m
                elif e.res == "focus":
                    val += fires * e.amount * (rem_f * 0.5) * w_foc * avg_m
                elif e.res == "impression":
                    val += fires * e.amount * (rem_f * 0.5) * avg_m
                elif e.res == "good":
                    val += fires * e.amount * 30.0 * avg_m
                elif e.res == "genki":
                    g = e.amount + (0.0 if e.fixed else s.motivation * e.mot_mult)
                    val += fires * g * 1.5 * avg_m
            elif isinstance(e, _ef.Score):
                hit = (e.value + s.focus * e.focus_mult + s.enthusiasm * e.enth_mult) * e.times * good_m
                val += fires * hit * eff_avg_m
            elif isinstance(e, _ef.ScorePct):
                if e.res == "genki":
                    val += fires * (e.pct / 100.0) * (s.genki + s.motivation * rem_f * 0.4) * eff_avg_m
                elif e.res == "impression":
                    val += fires * (e.pct / 100.0) * s.impression * eff_avg_m
                elif e.res == "motivation":
                    val += fires * (e.pct / 100.0) * s.motivation * eff_avg_m
                elif e.res == "consumed_stamina":
                    val += fires * (e.pct / 100.0) * s.consumed_stamina * eff_avg_m
                elif e.res == "consumed_genki":
                    val += fires * (e.pct / 100.0) * s.consumed_genki * eff_avg_m
                elif e.res == "consumed_impression":
                    val += fires * (e.pct / 100.0) * s.consumed_impression * eff_avg_m
                elif e.res == "fullpower_total":
                    val += fires * (e.pct / 100.0) * s.fullpower_total * eff_avg_m
            elif isinstance(e, _ef.Buff):
                if e.kind == "score_boost":
                    val += fires * (e.value / 100.0) * 15.0 * avg_m
    return val


def _state_res_num(s: State, res: str) -> float:
    return float(getattr(s, res, 0))


def _eval_if_then_reward(s: State, then, dist: int, rem_after: int, tm_raw: float, tm_eff: float, max_m: float) -> float:
    rew = 0.0
    rem_f = float(rem_after)
    dist_f = float(dist)
    for te in then:
        if isinstance(te, _ef.Buff):
            kind = te.kind
            if kind == "score_boost":
                bt = float(min(max(0, te.turns), rem_after) if te.turns is not None else rem_after)
                scale = max(60.0, s.genki * 0.5 + s.motivation * 4.0 + s.impression * 3.0 + s.focus * 8.0 + s.good * 4.0)
                rew += (te.value / 100.0) * scale * bt * tm_raw * 0.35
            elif kind in ("gain_focus", "gain_motivation", "gain_impression", "gain_genki"):
                rew += (te.value / 100.0) * 18.0 * min(rem_after, 6) * tm_raw
            elif kind == "debuff_immune":
                rew += min(te.value, 5.0) * 20.0 * tm_raw
            elif kind == "debuff_cure":
                rew += te.value * 30.0 * min(len(s.debuff_order), 6) * tm_raw
            elif kind in ("cost_add", "whim", "no_active", "no_mental", "no_card", "slump",
                          "double_cost", "bad", "anxiety", "no_genki"):
                dt = float(max(1, min(max(0, te.turns), rem_after) if te.turns is not None else rem_after))
                rew -= 35.0 * dt * tm_raw
        elif isinstance(te, _ef.ScorePct):
            if te.res == "genki":
                rew += (te.pct / 100.0) * (s.genki + s.motivation * dist_f * 0.5) * tm_eff * 0.7
            elif te.res == "motivation":
                rew += (te.pct / 100.0) * s.motivation * tm_eff * 0.7
            elif te.res == "impression":
                rew += (te.pct / 100.0) * s.impression * tm_eff * 0.7
            elif te.res == "consumed_stamina":
                rew += (te.pct / 100.0) * s.consumed_stamina * tm_eff * 0.7
        elif isinstance(te, _ef.MulRes) and te.factor > 1.0:
            if te.res == "genki":
                rew += (te.factor - 1.0) * (s.genki + s.motivation * dist_f * 0.5) * max_m * 1.5
            elif te.res == "impression":
                rew += (te.factor - 1.0) * s.impression * rem_f * tm_raw
        elif isinstance(te, _ef.Gain):
            if te.res == "motivation":
                rew += te.amount * min(rem_after, 12) * 8.0 * tm_raw
            elif te.res == "focus":
                rew += te.amount * min(rem_after, 12) * 10.0 * tm_raw
            elif te.res == "good":
                rew += te.amount * 40.0 * tm_raw
            elif te.res == "perfect":
                rew += te.amount * 35.0 * tm_raw
            elif te.res == "impression":
                rew += te.amount * min(rem_after, 12) * 1.5 * tm_raw
            elif te.res == "genki":
                g = te.amount + (0.0 if te.fixed else s.motivation * te.mot_mult)
                rew += g * 1.5 * tm_raw
        elif isinstance(te, (_ef.ExtraPlay, _ef.ExtraTurn)):
            rew += te.n * 80.0 * max_m
        elif isinstance(te, _ef.Zone):
            if te.op == "unremove":
                rew += 120.0 * min(len(s.removed), 6) * max_m
        elif isinstance(te, _ef.Trigger):
            for sub in te.then:
                if isinstance(sub, _ef.ScorePct) and sub.res == "genki":
                    rew += rem_f * (sub.pct / 100.0) * (s.genki + s.motivation * dist_f * 0.4) * tm_raw * 0.5
                elif isinstance(sub, _ef.Gain) and sub.res in ("motivation", "focus", "good", "genki"):
                    rew += rem_f * sub.amount * 15.0 * tm_raw
                elif isinstance(sub, _ef.ExtraTurn):
                    rew += min(rem_after, 2) * sub.n * 100.0 * max_m
    return rew


def _eval_delayed_val(s: State, start: int, eff_fut: list[float], avg_m: float, eff_avg_m: float, max_m: float) -> float:
    val = 0.0
    good_m = (1.5 + (0.1 * s.good if s.perfect > 0 else 0.0)) if s.good > 0 else 1.0
    for at_turn, at_end, effs in s.delayed:
        if at_turn > s.max_turns:
            continue
        idx = max(0, at_turn - 1)
        tm_raw = s.mults[idx] if (at_turn > 0 and idx < len(s.mults)) else avg_m
        tm_eff = eff_fut[idx - start] if (at_turn > 0 and idx >= start and idx - start < len(eff_fut)) else eff_avg_m
        is_future = at_turn > s.turn or (at_turn == s.turn and at_end)
        for e in effs:
            if isinstance(e, _ef.Score):
                gm = (good_m ** e.good_mult) if s.good > 0 else 1.0
                hit = (e.value + s.focus * e.focus_mult) * e.times * gm
                val += hit * tm_eff * 0.85
            elif isinstance(e, _ef.ScorePct):
                if e.res == "genki":
                    src = float(s.genki)
                elif e.res == "impression":
                    src = float(s.impression)
                elif e.res == "motivation":
                    src = float(s.motivation)
                elif e.res == "consumed_stamina":
                    src = float(s.consumed_stamina)
                elif e.res == "consumed_genki":
                    src = float(s.consumed_genki)
                elif e.res == "consumed_impression":
                    src = float(s.consumed_impression)
                elif e.res == "fullpower_total":
                    src = float(s.fullpower_total)
                else:
                    src = 0.0
                if src != 0.0:
                    val += (e.pct / 100.0) * src * tm_eff * 0.85
            elif isinstance(e, _ef.Draw):
                val += e.n * 12.0 * tm_raw
            elif isinstance(e, _ef.If) and is_future:
                dist = max(0, at_turn - s.turn)
                rem_after = max(0, s.max_turns - at_turn) + 1
                rew = _eval_if_then_reward(s, e.then, dist, rem_after, tm_raw, tm_eff, max_m)
                if rew == 0.0:
                    continue
                dist_f = float(dist)
                c = e.cond
                if c.kind == "stamina_pct" and c.op == ">=":
                    pct = 100.0 * s.stamina / max(1, s.max_stamina)
                    sat = 1.0 if pct >= c.value else max(0.0, 1.0 - (c.value - pct) / 30.0)
                    val += sat * rew / (1.0 + 0.15 * dist_f)
                elif c.kind == "res" and c.op == ">=" and c.value > 0.0:
                    have = _state_res_num(s, c.res)
                    sat = 1.0 if have >= c.value else min(1.0, max(0.0, have / c.value)) * 0.85
                    val += sat * rew / (1.0 + 0.10 * dist_f)
                elif c.kind == "res" and c.op == "<=":
                    have = _state_res_num(s, c.res)
                    if have <= c.value:
                        val += rew / (1.0 + 0.15 * dist_f)
                elif c.kind == "active":
                    if _state_res_num(s, c.res) > 0.0:
                        val += rew / (1.0 + 0.15 * dist_f)
                elif c.kind == "last_type" and ((at_turn == s.turn + 1 and not at_end) or (at_turn == s.turn and at_end)):
                    ok = (s.last_type == c.name) ^ bool(c.negate)
                    if ok:
                        val += rew
    return val


def value_timed(s: State, w: dict) -> float:
    """`value` that knows the schedule: a resource is worth the multipliers of the turns that will pay it
    out (集中 the next `focus_h` turns, 好調 its remaining turns, 好印象 each turn end while it lasts), not
    the average, so building on a weak turn type and cashing out on a strong one can show. Mirrors Rust
    `gk_exam::search::value_timed`."""
    if s.is_lesson and (s.done or (s.perfect_score is not None and s.score >= s.perfect_score)):
        return lesson_outcome(s)
    start = s.turn if s.turn_over else max(0, s.turn - 1)   # index of the first turn still to play or end
    end = min(s.max_turns, len(s.mults))
    if start >= end or s.done:
        return lesson_outcome(s) if s.is_lesson else float(s.score)
    fut = s.mults[start:end]
    n = len(fut)
    n_f = float(n)
    pre = [0.0]
    max_m = 0.0
    for x in fut:
        pre.append(pre[-1] + x)
        if x > max_m:
            max_m = x

    def S(k) -> float:
        return pre[max(0, min(n, int(k)))]

    avg_m = pre[n] / n_f
    cur_m = fut[0]

    # Exact per-turn effective multipliers (`fut[i] * score_boost * score_down`), accounting for
    # finite buff expiry at the end of the current turn when `s.turn_over` is true.
    sb_per = [0.0] * n
    sd_per = [0.0] * n
    imp_extra_sum = 0.0
    imp_boost_sum = 0.0
    bsum = 0.0
    gain_buff_v = 0.0
    w_buff = w.get("buff", 0.0)
    tick_off = 1 if s.turn_over else 0
    for x, turns in s.pct.get("score_boost", ()):
        t_raw = turns if (turns is not None and turns > 0) else n
        bsum += x * S(t_raw)
        rem = n if turns is None else min(max(0, turns - tick_off), n)
        add = x / 100.0
        for i in range(rem):
            sb_per[i] += add
    for x, turns in s.pct.get("score_down", ()):
        rem = n if turns is None else min(max(0, turns - tick_off), n)
        add = x / 100.0
        for i in range(rem):
            sd_per[i] += add
    for x, _ in s.pct.get("impression_extra", ()):
        imp_extra_sum += x
    for x, _ in s.pct.get("boost_impression", ()):
        imp_boost_sum += x
    if w_buff:
        for kind, kw in (("gain_motivation", 20.0), ("gain_impression", 12.0),
                         ("gain_genki", 18.0), ("gain_focus", 25.0)):
            for x, turns in s.pct.get(kind, ()):
                rem = min(turns, n) if (turns is not None and turns > 0) else n
                gain_buff_v += kw * (x / 100.0) * rem * avg_m
    eff_fut = []
    eff_sum = 0.0
    max_eff_m = 0.0
    for i in range(n):
        f = max(0.25, (1.0 + sb_per[i]) * max(0.25, 1.0 - sd_per[i]))
        em = fut[i] * f
        eff_fut.append(em)
        eff_sum += em
        if em > max_eff_m:
            max_eff_m = em
    eff_avg_m = eff_sum / n_f

    future_turns = n if s.turn_over else max(0, n - 1)

    imp = s.impression
    v = 0.0
    if imp > 0:   # 好印象 scores at each turn end, one less each turn; the current turn's end comes first
        end_start = max(0, s.turn - 1) if not s.turn_over else start
        end_fut = s.mults[end_start:end] if end_start < end else ()
        imp_v = sum((imp - i) * end_fut[i] for i in range(min(imp, len(end_fut))))
        imp_hits = float(max(0, 1 + int(imp_extra_sum)))
        imp_boost = 1.0 + imp_boost_sum / 100.0
        v += w["imp"] * imp_v * imp_hits * imp_boost
    g = S(s.good)
    v += w["focus"] * s.focus * S(w["focus_h"])
    v += w["good"] * g + w["perfect"] * S(s.perfect)
    v += w["motivation"] * s.motivation * S(w["mot_h"])
    v += (w["genki"] * s.genki + w["stamina"] * s.stamina + w["fullpower"] * s.fullpower) * avg_m
    if w.get("good_focus"):
        v += w["good_focus"] * g * s.focus
    if w.get("boost") and bsum != 0.0:
        v += w["boost"] * bsum / 100.0 * (10.0 + s.focus)
    if w.get("low"):
        whim_on = s.tbuff.get("whim", 0) > 0
        thresh = 14 if whim_on else 8
        deficit = max(0, thresh - s.stamina - s.genki)
        if deficit > 0:
            scale = 1.0 + 0.04 * (s.focus + s.good) + (1.5 if whim_on else 0.0)
            v += w["low"] * deficit * scale * S(4)
    if w.get("perfect_good"):
        v += w["perfect_good"] * S(min(s.perfect, s.good)) * s.good
    if w.get("good_excess") and s.good > n:
        v += w["good_excess"] * (s.good - n) * avg_m

    # Reachable deck finishers (やる気 / 好印象) & trouble count
    w_fin = w.get("finisher", 0.0)
    w_ifin = w.get("imp_finisher", 0.0)
    w_trb = w.get("trouble", 0.0)
    if w_fin or w_ifin or w_trb:
        draws_per_turn = max(1, 3 + s.extra_draw)
        future_draws = future_turns * draws_per_turn
        deck_len = len(s.deck)
        hand_len = len(s.hand)
        cycle = max(1, deck_len + len(s.discard) + (hand_len if s.turn_over else 0))
        rem_after_deck = max(0, future_draws - deck_len)
        r_deck = min(1.0, future_draws / max(1, deck_len)) if future_draws > 0 else 0.0
        r_disc = min(1.0, rem_after_deck / cycle) if rem_after_deck > 0 else 0.0
        r_hand = r_disc if s.turn_over else 1.0

        once_gpct = rep_gpct = once_mpct = once_ipct = rep_ipct = 0.0
        troubles = 0
        for pile, reach, count_troubles in (
            (s.deck, r_deck, True),
            (s.hand, r_hand, True),
            (s.discard, r_disc, True),
            (s.held, 1.0, False),
        ):
            for inst in pile:
                once, is_trouble, gpct, mpct, ipct = _card_eval_info(s.cards[inst])
                if count_troubles and is_trouble:
                    troubles += 1
                if reach > 0.0:
                    if gpct > 0.0:
                        if once:
                            once_gpct += gpct * reach
                        else:
                            rep_gpct += gpct
                    if mpct > 0.0 and once:
                        once_mpct += mpct * reach
                    if ipct > 0.0:
                        if once:
                            once_ipct += ipct * reach
                        else:
                            rep_ipct += ipct

        build_t = float(min(future_turns, int(w["mot_h"])))
        k_mot = w.get("mot_genki", 0.0)
        proj_genki = s.genki + k_mot * s.motivation * build_t
        if w_fin:
            if once_gpct > 0.0:
                v += w_fin * once_gpct * proj_genki * max_eff_m
            if once_mpct > 0.0:
                v += w_fin * 0.85 * once_mpct * s.motivation * max_eff_m
            if rep_gpct > 0.0:
                mid_genki = s.genki + 0.5 * k_mot * s.motivation * build_t
                v += w_fin * 0.65 * rep_gpct * mid_genki * (n_f / 4.0) * eff_avg_m
        if w_ifin:
            if once_ipct > 0.0:
                v += w_ifin * once_ipct * (s.impression + 0.5 * future_turns) * max_eff_m
            if rep_ipct > 0.0:
                v += w_ifin * 0.5 * rep_ipct * s.impression * (n_f / 4.0) * eff_avg_m
        if w_trb and troubles > 0:
            v -= w_trb * troubles * min(n, 8) * avg_m

    # Extra plays remaining this turn
    w_play = w.get("play", 0.0)
    if w_play and not s.turn_over and s.plays_left > 0 and s.hand:
        non_trouble = sum(1 for inst in s.hand if not _card_eval_info(s.cards[inst])[1])
        usable = min(s.plays_left, non_trouble)
        if usable > 0:
            scale = max(18.0, 0.35 * (s.motivation + s.impression + s.focus * 2.0 + s.good * 2.0 + 0.1 * s.genki))
            v += w_play * usable * scale * cur_m

    # Baseline extra-turn value (rewards 私がスター+ etc.)
    if w.get("turn_val"):
        v += w["turn_val"] * n_f * max_m

    # Active buffs: gain_*, cost_cut, half_cost, repeat, debuff_immune
    if w_buff:
        v += w_buff * gain_buff_v
        v += w_buff * 8.0 * s.cost_cut * min(n, 10) * avg_m
        hc = s.tbuff.get("half_cost", 0)
        if hc > 0:
            v += w_buff * 12.0 * min(hc, n) * avg_m
        if s.repeat:
            rep_scale = max(25.0, s.genki * 0.4 + s.motivation * 2.0 + s.impression * 2.0 + s.focus * 4.0 + s.good * 3.0)
            v += w_buff * len(s.repeat) * rep_scale * max_m
        if s.debuff_immune > 0:
            v += w_buff * min(s.debuff_immune, 6) * 25.0 * avg_m

    # Debuffs, turn-lockout debuffs, & no_genki penalty
    if w.get("debuff"):
        if s.debuff_order:
            v -= w["debuff"] * len(s.debuff_order) * min(n, 12) * avg_m
        lockout = (
            min(s.tbuff.get("no_mental", 0), n)
            + min(s.tbuff.get("no_active", 0), n)
            + min(s.tbuff.get("no_card", 0), n)
            + min(s.tbuff.get("slump", 0), n)
        )
        if lockout > 0:
            lscale = 2.5 + 0.05 * (s.motivation + s.focus + s.impression)
            v -= w["debuff"] * lockout * lscale * avg_m
    if w.get("no_genki"):
        ng = s.tbuff.get("no_genki", 0)
        if ng > 0:
            v -= w["no_genki"] * min(ng, n) * (15.0 + s.motivation * 1.5) * max_m

    # Installed triggers & pending delayed effects
    if w.get("trig"):
        v += w["trig"] * _eval_triggers_val(s, n, avg_m, eff_avg_m, w["focus"] * 0.5, w.get("mot_genki", 0.0) * 2.0)
    if w.get("delayed"):
        v += w["delayed"] * _eval_delayed_val(s, start, eff_fut, avg_m, eff_avg_m, max_m)

    if rem := s.remaining_drinks():
        v += W_DRINK_HOLD * rem * avg_m
    est = s.score + v
    if s.is_lesson:
        if s.perfect_score is not None:
            est = min(est, float(s.perfect_score))
        est += 0.3 * s.stamina + 0.1 * s.remaining_drinks()
    return est


def _lookahead(c: State, w: dict, seed: int) -> float:
    """value after `c`'s turn ends (with the draw a fixed seed gives) and the best next play."""
    if not c.turn_over or c.done:
        return value(c, w)
    c = c.copy()
    r = random.Random(seed)
    end_turn(c, r)
    if c.done:
        return float(c.score)
    best = -math.inf
    for b in legal_actions(c):
        d = c.copy()
        apply(d, b, r)
        best = max(best, value(d, w))
    return best


def playout(s: State, rng: random.Random, w: dict, eps: float = 0.0, trace: list | None = None,
            depth: int = 1) -> int:
    """Finish the exam from `s` (changed in place, or dropped) with the one-step greedy policy on `value`,
    ε-random; the lookahead copy of the chosen action becomes the next state. Returns the final score.
    `trace` gets the score after each turn end, so trace[i] is the score at the end of the (i+1)-th turn
    from here (the current one first when it is not over yet). depth 2 scores each play after the turn
    end, the next draw (the same for every candidate) and the best next play, not right after it."""
    while not s.done:
        if s.turn_over:
            end_turn(s, rng)
            if trace is not None:
                trace.append(s.score)
            continue
        acts = legal_actions(s)
        if len(acts) == 1 or (eps and rng.random() < eps):
            apply(s, acts[0] if len(acts) == 1 else rng.choice(acts), rng)
            continue
        nxt, bv = s, -math.inf
        seed = rng.getrandbits(32) if depth > 1 else 0
        for a in acts:
            c = s.copy()
            apply(c, a, rng)
            v = _lookahead(c, w, seed) if depth > 1 else value(c, w)
            if v > bv:
                nxt, bv = c, v
        s = nxt
    return s.score


def _ucb(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
         eps: float = 0.15) -> dict[int, tuple]:
    """The first solver ("ucb"): UCB1 over the root actions, the draw pile's order taken as known."""
    acts = legal_actions(s)
    total = {a: 0.0 for a in acts}
    count = {a: 0 for a in acts}
    hits = {a: 0 for a in acts}
    vals: dict[int, list[int]] = {a: [] for a in acts}
    deadline = time.perf_counter() + budget
    n = 0
    while True:
        n += 1
        if n > len(acts):
            if max_rollouts is not None and n > max_rollouts:
                break
            if max_rollouts is None and time.perf_counter() > deadline:
                break
        if n <= len(acts):
            a = acts[n - 1]
        else:
            means = {x: total[x] / count[x] for x in acts}
            lo, hi = min(means.values()), max(means.values())
            scale = max(hi - lo, 1.0)
            ln = math.log(n)
            a = max(acts, key=lambda x: means[x] + scale * math.sqrt(2 * ln / count[x]))
        c = s.copy()
        apply(c, a, rng)
        v = rollout(c, rng, eps)
        total[a] += v
        count[a] += 1
        vals[a].append(v)
        hits[a] += target is not None and v >= target
    return _with_samples({a: _stat(total[a] / count[a], count[a], hits[a], target) for a in acts}, vals)


def _signature(c: State) -> tuple:
    return (c.score, c.stamina, c.genki, c.impression, c.focus, c.motivation, c.good, c.perfect, c.fullpower,
            c.enthusiasm, c.stance, c.stance_level, c.turn_over, c.done, c.plays_left, tuple(sorted(c.hand)),
            tuple(sorted(c.removed)), tuple(sorted(c.tbuff.items())), tuple(sorted(c.pct.items())),
            len(c.triggers), len(c.delayed), c.next_cost, len(c.repeat), tuple(c.mods),
            tuple(None if d is None else d.name for d in c.drinks))


def turn_plans(s: State, limit: int = 48) -> list[tuple[int, ...]]:
    """The ways to play out this turn: ordered plays ending in the turn's end (a REST, or no plays left),
    one per distinct result in a scratch world (so the order of two independent cards counts once).
    Plans that would end the turn early by REST are kept; past `limit`, the rest are cut to one play."""
    plans: list[tuple[int, ...]] = []
    seen: set = set()
    scratch = random.Random(0)

    def walk(c: State, seq: tuple[int, ...]) -> None:
        for a in legal_actions(c):
            if len(plans) >= limit and seq:
                return
            n = c.copy()
            apply(n, a, scratch)
            sig = _signature(n)
            if sig in seen:
                continue
            seen.add(sig)
            if n.turn_over or len(plans) >= limit:
                plans.append(seq + (a,))
            else:
                walk(n, seq + (a,))

    walk(s, ())
    return plans or [(a,) for a in legal_actions(s)]


def _follow(c: State, plan: tuple[int, ...], rng: random.Random) -> None:
    """Play `plan` in this world; a step that is not playable here (a draw went otherwise) ends the plan."""
    for k, a in enumerate(plan):
        if c.turn_over or c.done:
            return
        if k and a != REST:
            if is_drink_action(a):
                slot = drink_slot(a)
                if not (0 <= slot < len(c.drinks) and c.drinks[slot] is not None):
                    return
            elif not (a in c.hand and playable(c, a)):
                return
        apply(c, a, rng)


def _unread_turns(s: State) -> tuple[list[int], dict[str, float]] | None:
    """Future turns whose type was not read ('' in turn_types, at the average multiplier), and each type's
    multiplier from the turns that were read; None when there are none or a type was never read."""
    per: dict[str, float] = {}
    for i, ty in enumerate(s.turn_types[:s.max_turns]):
        if ty:
            per.setdefault(ty, s.mults[i])
    idx = [i for i in range(s.turn, min(s.max_turns, len(s.turn_types))) if not s.turn_types[i]]
    return (idx, per) if idx and len(per) == 3 else None


def _sample_types(c: State, r: random.Random, idx: list[int], per: dict[str, float]) -> None:
    """One world's guess at the unread turns: each a type drawn uniformly (the average they stand for is the
    mean of the three), with its multiplier."""
    kinds = sorted(per)
    c.mults, c.turn_types = list(c.mults), list(c.turn_types)
    for i in idx:
        ty = r.choice(kinds)
        c.turn_types[i], c.mults[i] = ty, per[ty]


MAX_VARIANTS = 24   # root candidates per play from its later choice points (the first one is always all)


def variants(s: State, a: int) -> list[tuple]:
    """The ways to answer the choice points playing `a` meets (`sim.choice_points`), each a tuple of option
    keys to force: every option of the first point, and of each later one while that keeps the count within
    MAX_VARIANTS (past it the later points are left to the rollout's uniform draw). [()] when it meets none."""
    frontier: list[tuple] = [()]
    for _ in range(4):
        nxt, grew = [], False
        for p in frontier:
            pts = choice_points(s, a, p)
            if len(pts) > len(p):
                nxt.append([p + (k,) for k in pts[len(p)][1]])
                grew = True
            else:
                nxt.append([p])
        n = sum(len(x) for x in nxt)
        if not grew or (n > MAX_VARIANTS and len(frontier) > 1):
            break
        frontier = [q for x in nxt for q in x]
    return frontier


def _race(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
          eps: float = 0.15, z: float = RACE_Z, min_rounds: int = 2, tuned: bool = False,
          weights: str | None = None, plans: bool = False, depth: int = 1,
          zf: float = 0.0, types: bool = False, expand: bool = True, only: float | None = None,
          model: str | None = None, horizon: float = 0, elim0: float = 8,
          leaf: str | None = None) -> dict[int, tuple]:
    """Racing with common random numbers: each round samples one world (a shuffle of the draw pile, whose
    order is unknown, and a rollout seed) and plays every candidate still in the race in it; a candidate
    whose paired difference to the leader is below zero by `z` standard errors drops out. Candidates are
    the legal actions, or with `plans` whole turn plans (`turn_plans`), reported per first action. With
    `expand`, a play that meets choice points (sim.choose) is one candidate per answer (`variants`), so the
    choice is searched like the play; an action reports its best answer's stats and `Stats.variants` keeps
    each. `only`: race just that action's answers. `model` (research, gk.exam.learned): the rollouts are
    one-step greedy on that learned value instead, cut after `horizon` turn ends (0: to the end) and scored
    by the model. `leaf`: the tuned rollouts stop after `horizon` (default 3) turn ends and that learned
    model values the rest. `elim0`: the first round that may drop a candidate."""
    acts = legal_actions(s)
    w = WEIGHTS[weights] if weights else weights_for(s) if tuned else None
    lm_ = leaf_ = None
    if model or leaf:
        from . import learned
        lm_ = learned.cached(str(model)) if model else None
        leaf_ = learned.cached(str(leaf)) if leaf else None
    if plans and s.plays_left > 1:
        cands = [(p, ()) for p in turn_plans(s)]
    else:
        cands = [((a,), f) for a in acts if only is None or a == int(only)
                 for f in (variants(s, a) if expand else [()])]
    unread = _unread_turns(s) if types else None
    vals: dict[tuple, list[float]] = {p: [] for p in cands}
    traces: dict[tuple, list[tuple]] = {p: [] for p in cands}
    util: dict[tuple, list[float]] = {p: [] for p in cands}
    alive = list(cands)
    deadline = time.perf_counter() + budget
    done_n = 0
    rounds = 0
    while len(alive) > 1:
        if rounds >= min_rounds:
            if max_rollouts is not None and done_n >= max_rollouts:
                break
            if max_rollouts is None and time.perf_counter() > deadline:
                break
        seed = rng.getrandbits(64)
        for p in alive:
            plan, forced = p
            r = random.Random(seed)
            c = s.copy()
            shuffle_pile(c, r)
            if unread:
                _sample_types(c, r, *unread)
            if len(plan) == 1:
                c.forced = forced
                apply(c, plan[0], r)
                c.forced = ()
            else:
                _follow(c, plan, r)
            tr: list[int] = []
            if leaf_ is not None:
                v = learned.leaf_playout(c, r, w, leaf_, int(horizon) or 3, tr)
            elif lm_ is not None:
                v = learned.playout(c, r, lm_, int(horizon), tr)
            else:
                v = playout(c, r, w, eps, tr, int(depth)) if w else rollout(c, r, eps)
            vals[p].append(v)
            if tr:
                traces[p].append(tuple(tr))
            if target is not None:
                u = (v >= target) + 1e-4 * v / max(target, 1.0)
            elif s.is_lesson:
                u = lesson_outcome(c)
            else:
                u = float(v)
            util[p].append(u)
        done_n += len(alive)
        rounds += 1
        if rounds >= elim0 and rounds % 2 == 0:
            lead = max(alive, key=lambda p: sum(util[p]))
            ul = util[lead]
            keep = []
            for p in alive:
                if p != lead:
                    d = [x - y for x, y in zip(ul, util[p])]
                    m = sum(d) / len(d)
                    var = sum((x - m) ** 2 for x in d) / (len(d) - 1)
                    zz = zf if zf and len(alive) == 2 else z   # the last runner-up can need more evidence
                    if m > 0 and m * m * len(d) > zz * zz * var:
                        continue
                keep.append(p)
            alive = keep
    lead = max(alive, key=lambda p: (sum(util[p]) / max(1, len(util[p])), len(util[p])))
    lv = vals[lead]
    lm = sum(lv) / len(lv) if lv else float(s.score)
    per: dict[tuple, tuple] = {}
    for p in cands:
        n = len(vals[p])
        if p == lead or not n:
            m = sum(vals[p]) / n if n else float(s.score)
        else:   # anchored on the leader by the paired difference over the worlds both played
            m = min(lm - sum(x - y for x, y in zip(lv, vals[p])) / n, lm - 1e-6)
        hits = sum(v >= target for v in vals[p]) if target is not None else 0
        per[p] = (m, n, hits)
    out = {}
    tops: dict[int, tuple] = {}
    for a in acts:
        mine = [p for p in cands if p[0][0] == a]
        if not mine:   # a duplicate of another plan's result, or not raced (`only`): least
            out[a] = _stat(min(m for m, _, _ in per.values()) - 1e-6, 0, 0, target)
            continue
        top = tops[a] = lead if lead in mine else max(mine, key=lambda p: per[p][0])
        m, n, hits = per[top]
        out[a] = _stat(m, n, hits, target)
    if target is not None:   # the leader ranks first: never let a P(reach) tie put another action above it
        p = out[lead[0][0]][2]
        out = {a: (v if a == lead[0][0] else v[:2] + (min(v[2], p),)) for a, v in out.items()}
    st = _with_samples(out, {a: vals[p] for a, p in tops.items()}, {a: traces[p] for a, p in tops.items()})
    if s.is_lesson and target is None:
        st.util_means = {a: sum(util[p]) / len(util[p]) for a, p in tops.items() if util[p]}
    if any(f for _, f in cands):
        st.variants = {(p[0][0], p[1]): per[p][:2] for p in cands if len(p[0]) == 1}
        st.vsamples = {(p[0][0], p[1]): vals[p] for p in cands if len(p[0]) == 1}
    return st


def _stat(mean: float, n: int, hits: int, target: float | None) -> tuple:
    return (mean, n) if target is None else (mean, n, hits / n if n else 0.0)


class Stats(dict):
    """What evaluate() returns: action → tuple as documented, plus `samples`, action → the final scores of
    that action's rollouts (pooled across helper processes), for `spread`. Empty when nothing was rolled."""
    samples: dict
    traces: dict   # action → per rollout, the score at each future turn end (playout's `trace`); race only
    objective: str          # what `value` holds (OBJECTIVES); set by evaluate
    value: dict             # action → the objective's value, what `best` ranks by
    variants: dict          # (action, forced option keys) → (mean, rollouts): each answer to its choice points
    vsamples: dict          # (action, forced option keys) → its rollouts' final scores
    choices: dict
    choice_values: dict
    util_means: dict

    def __init__(self, *a, samples: dict | None = None, traces: dict | None = None, **kw):
        super().__init__(*a, **kw)
        self.samples = samples or {}
        self.traces = traces or {}
        self.objective = "mean"
        self.value = {}
        self.variants = {}
        self.vsamples = {}
        self.choices = {}
        self.choice_values = {}
        self.util_means = {}


def _with_samples(out: dict, vals: dict, traces: dict | None = None) -> Stats:
    return Stats(out, samples={a: list(vals.get(a, ())) for a in out},
                 traces={a: list((traces or {}).get(a, ())) for a in out})


PROJ_Q = (("p10", 0.1), ("p25", 0.25), ("p50", 0.5), ("p75", 0.75), ("p90", 0.9))


def projection(stats: dict, action: int, turn: int) -> dict | None:
    """The score trajectory after playing `action` from a state on `turn` (not over): per future turn end,
    the p10/p25/p50/p75/p90 of the rollouts' scores then (`Stats.traces`), the last being the final score.
    {rollouts, turns: [{turn, p10, …, p90}]}, or None without traces. A rollout that ended early keeps its
    final score for the turns after. This is the rollout policy's play, like `spread`."""
    rows = getattr(stats, "traces", {}).get(action) or []
    if not rows:
        return None
    n = max(len(r) for r in rows)
    cols = [sorted(r[i] if i < len(r) else r[-1] for r in rows) for i in range(n)]
    return {"rollouts": len(rows),
            "turns": [{"turn": turn + i, **{k: round(_quantile(c, q), 1) for k, q in PROJ_Q}}
                      for i, c in enumerate(cols)]}


def _quantile(xs: list[float], q: float) -> float:
    """Linear-interpolated quantile of sorted `xs`."""
    k = (len(xs) - 1) * q
    i = int(k)
    return xs[i] + (xs[min(i + 1, len(xs) - 1)] - xs[i]) * (k - i)


def spread(stats: dict[int, tuple]) -> dict[int, dict | None]:
    """action → {p10, p50, p90, sd, se} of its rollouts' final scores, or None without samples.

    Two different uncertainties: p10–p90 is the outcome spread (draw luck: where 80% of finals land if
    this action is played and the rest played by the rollout policy); se = sd/√n is how sure the reported
    mean itself is. The quantiles are shifted by (reported mean − sample mean), so they sit around the
    reported mean, which racing anchors on the leader's worlds for actions that dropped out."""
    out: dict[int, dict | None] = {}
    samples = getattr(stats, "samples", {})
    for a, st in stats.items():
        xs = sorted(samples.get(a) or ())
        if not xs:
            out[a] = None
            continue
        n = len(xs)
        mu = sum(xs) / n
        shift = st[0] - mu
        sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
        out[a] = {"p10": _quantile(xs, 0.1) + shift, "p50": _quantile(xs, 0.5) + shift,
                  "p90": _quantile(xs, 0.9) + shift, "sd": sd, "se": sd / math.sqrt(n)}
    return out


def _gcode(s: State, a: int) -> tuple:
    if a == REST:
        lbl = "REST"
    elif is_drink_action(a):
        slot = drink_slot(a)
        d = s.drinks[slot] if 0 <= slot < len(s.drinks) else None
        lbl = f"DRINK:{d.name}" if d is not None else f"DRINK:{slot}"
    else:
        lbl = s.cards[a].name
    return (s.turn, s.turn_uses, lbl)


def _gplay(world: State, seed: int, w: dict, prng: random.Random, rest_bias: float,
           prior: dict | None) -> tuple[int, list, int | None]:
    """One GNRPA playout in a fixed world: moves drawn from softmax(w[code] + bias). Returns the final
    score, the steps (codes, biases, chosen index) and the first move."""
    s = world.copy()
    r = random.Random(seed)
    steps = []
    first = None
    while not s.done:
        if s.turn_over:
            end_turn(s, r)
            continue
        acts = legal_actions(s)
        if len(acts) == 1:
            k = 0
            codes = biases = None
        else:
            codes = [_gcode(s, a) for a in acts]
            if prior is not None:
                vals = []
                for a in acts:
                    c = s.copy()
                    apply(c, a, random.Random(0))
                    vals.append(value(c, prior["w"]))
                top = max(vals)
                biases = [(v - top) / prior["temp"] for v in vals]
            else:
                biases = [rest_bias if a == REST else 0.0 for a in acts]
            logits = [w.get(c, 0.0) + b for c, b in zip(codes, biases)]
            mx = max(logits)
            ex = [math.exp(x - mx) for x in logits]
            u = prng.random() * sum(ex)
            k = 0
            while k < len(ex) - 1 and u > ex[k]:
                u -= ex[k]
                k += 1
            steps.append((codes, biases, k))
        if first is None:
            first = acts[k]
        apply(s, acts[k], r)
    return s.score, steps, first


def _gadapt(w: dict, steps: list, alpha: float) -> dict:
    """NRPA adaptation: raise the best line's moves, lower every legal move by its probability under `w`."""
    nw = dict(w)
    for codes, biases, k in steps:
        logits = [w.get(c, 0.0) + b for c, b in zip(codes, biases)]
        mx = max(logits)
        ex = [math.exp(x - mx) for x in logits]
        z = sum(ex)
        nw[codes[k]] = nw.get(codes[k], 0.0) + alpha
        for c, e in zip(codes, ex):
            nw[c] = nw.get(c, 0.0) - alpha * e / z
    return nw


def _gnrpa(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
           level: int = 2, iters: int = 6, alpha: float = 1.0, rest_bias: float = -1.0,
           prior_temp: float = 0.0) -> dict[int, tuple]:
    """Sampled worlds (draw pile order and seed) each solved by GNRPA (Cazenave 2020, generalized nested
    rollout policy adaptation): level 0 is a softmax playout over move codes (turn, play of the turn,
    card) with a bias (REST `rest_bias`, or with `prior_temp` > 0 the tuned `value` after the move over
    that temperature); level l runs `iters` level l−1 searches, adapting the policy toward the best line
    so far. Each world votes for the first move of its best line; the most votes win. A world's line
    knows that world's draws, so means are optimistic (docs/architecture.md, Search)."""
    acts = legal_actions(s)
    level, iters = int(level), int(iters)
    prior = {"w": weights_for(s), "temp": prior_temp} if prior_temp else None
    votes: dict[int, list[float]] = {a: [] for a in acts}
    deadline = time.perf_counter() + budget
    played = 0
    prng = random.Random(rng.getrandbits(64))

    def nested(world: State, seed: int, lvl: int, w: dict) -> tuple:
        nonlocal played
        if lvl == 0:
            played += 1
            return _gplay(world, seed, w, prng, rest_bias, prior)
        best = None
        for _ in range(iters):
            got = nested(world, seed, lvl - 1, w)
            if best is None or got[0] >= best[0]:
                best = got
            w = _gadapt(w, best[1], alpha)
        return best

    worlds = 0
    while worlds < 2 or (time.perf_counter() < deadline if max_rollouts is None else played < max_rollouts):
        world = s.copy()
        seed = rng.getrandbits(64)
        shuffle_pile(world, random.Random(seed ^ 0x5DEECE66D))
        score, _, first = nested(world, seed, level, {})
        if first in votes:
            votes[first].append(float(score))
        worlds += 1
    lead = max(acts, key=lambda a: (len(votes[a]), sum(votes[a]) / max(1, len(votes[a]))))
    lm = sum(votes[lead]) / len(votes[lead])
    out = {}
    for a in acts:
        v = votes[a]
        m = lm if a == lead else min(sum(v) / len(v), lm - 1e-6) if v else lm - 1e-6 - (len(acts) - len(v))
        hits = sum(x >= target for x in v) if target is not None else 0
        out[a] = _stat(m, len(v), hits, target)
    if target is not None:
        p = out[lead][2]
        out = {a: (v if a == lead else v[:2] + (min(v[2], p),)) for a, v in out.items()}
    return _with_samples(out, votes)


def _beam_py_fallback(s: State, budget: float, rng: random.Random, max_rollouts: int | None,
                      target: float | None, **_kw) -> dict[int, tuple]:
    """Pure-Python fallback for `solver="beam"` when `gk_py` is disabled or not built."""
    return _race(s, budget, rng, max_rollouts, target, eps=0.0, tuned=True)


SOLVERS = {"ucb": _ucb, "race": functools.partial(_race, eps=0.0, tuned=True),
           "beam": _beam_py_fallback,
           "plan": functools.partial(_race, eps=0.0, tuned=True, plans=True),
           "race-untuned": _race, "gnrpa": _gnrpa}


def solver_fn(name: str):
    """A SOLVERS name, optionally with keyword overrides for experiments: "race:z=1.5,eps=0.05"."""
    base, _, args = name.partition(":")
    if base not in SOLVERS:
        from .research import SOLVERS as more
        SOLVERS.update(more)
    fn = SOLVERS[base]
    if args:
        def val(v: str):
            if v in ("True", "False"):
                return v == "True"
            try:
                return float(v)
            except ValueError:
                return v
        kw = {k: val(v) for k, v in (x.split("=") for x in args.split(","))}
        fn = functools.partial(fn, **kw)
    return fn


DEFAULT = "race"


# ── parallel: helper processes each run the solver on their own worlds; results are pooled ──

_HELPERS: list = []   # [process, connection, id of the card library it holds]
_HELPERS_LOCK = threading.Lock()   # one parallel search at a time; a concurrent caller runs alone
WORKERS = int(os.environ.get("GK_SEARCH_WORKERS") or max(1, min(4, (os.cpu_count() or 1) // 3)))


def _helper_main(conn) -> None:
    libs: dict = {}
    while True:
        try:
            cid, token, lib, st, deadline, seed, max_rollouts, target, solver = conn.recv()
        except EOFError:
            return
        if lib is not None:
            libs = {token: lib}
        st.lib = libs.get(token, {})
        budget = deadline - time.monotonic()   # CLOCK_MONOTONIC is system-wide: a late start gets less
        if max_rollouts is None and budget < 0.05:
            conn.send((cid, None))
            continue
        try:
            conn.send((cid, solver_fn(solver)(st, budget, random.Random(seed), max_rollouts, target)))
        except Exception:   # noqa: BLE001 (the parent pools what it gets)
            conn.send((cid, None))


_LIB_REFS: dict[int, dict] = {}   # libraries sent to helpers, kept alive so their ids stay theirs


def _helpers(n: int) -> list:
    import multiprocessing as mp
    alive = [h for h in _HELPERS if h[0].is_alive()]
    _HELPERS[:] = alive
    ctx = mp.get_context("spawn")   # never fork: the gateway has threads
    while len(_HELPERS) < n:
        a, b = ctx.Pipe()
        p = ctx.Process(target=_helper_main, args=(b,), daemon=True)
        p.start()
        _HELPERS.append([p, a, None])
    return _HELPERS[:n]


def _merge(parts: list[dict[int, tuple]], target: float | None) -> dict[int, tuple]:
    out = {}
    for a in parts[0]:
        got = [p[a] for p in parts if a in p]
        n = sum(g[1] for g in got)
        mean = sum(g[0] * g[1] for g in got) / n if n else got[0][0]
        hits = round(sum(g[2] * g[1] for g in got)) if target is not None else 0
        out[a] = _stat(mean, n, hits, target)
    samples = [getattr(p, "samples", {}) for p in parts]
    traces = [getattr(p, "traces", {}) for p in parts]
    st = Stats(out, samples={a: [v for sm in samples for v in sm.get(a, ())] for a in out},
               traces={a: [v for tr in traces for v in tr.get(a, ())] for a in out})
    for p in parts:
        for k, (m, n) in getattr(p, "variants", {}).items():
            m0, n0 = st.variants.get(k, (0.0, 0))
            st.variants[k] = ((m0 * n0 + m * n) / (n0 + n) if n0 + n else m, n0 + n)
            st.vsamples.setdefault(k, []).extend(p.vsamples.get(k, ()))
    if any(getattr(p, "util_means", None) for p in parts):
        for a in out:
            ws = [(p.util_means[a], p[a][1]) for p in parts if a in getattr(p, "util_means", {}) and a in p]
            tot = sum(w for _, w in ws)
            if tot:
                st.util_means[a] = sum(u * w for u, w in ws) / tot
    return st


def pool(parts: list[dict[int, tuple]]) -> Stats:
    """Pool the stats of several evaluate() calls on the same state (no target) as one, samples included."""
    return _score(_merge(parts, None), "mean", None)


_CALLS = iter(range(1, 1 << 62))


def _parallel(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
              solver: str, workers: int) -> dict[int, tuple]:
    hs = _helpers(workers - 1)
    cid = next(_CALLS)
    deadline = time.monotonic() + budget
    lib, s.lib = s.lib, None
    token = id(lib)
    if _LIB_REFS.get(token) is not lib:   # hold the library: a freed one's id is reused by the next session's
        if len(_LIB_REFS) >= 8:
            _LIB_REFS.clear()
            for h in _HELPERS:
                h[2] = None               # what a helper holds may now share an id with a new library
        _LIB_REFS[token] = lib
    sent = []
    try:
        for h in hs:
            try:
                h[1].send((cid, token, lib if h[2] != token else None, s, deadline, rng.getrandbits(64),
                           max_rollouts, target, solver))
                h[2] = token
                sent.append(h)
            except (OSError, ValueError):
                h[0].kill()
    finally:
        s.lib = lib
    parts = [solver_fn(solver)(s, budget, rng, max_rollouts, target)]
    until = time.monotonic() + (0.3 if max_rollouts is None else 60.0)   # a helper later than this is left out
    for h in sent:
        try:
            while h[1].poll(max(0.0, until - time.monotonic())):
                got, r = h[1].recv()
                if got == cid:   # an older call's late answer is dropped
                    if r:
                        parts.append(r)
                    break
        except (OSError, EOFError, TypeError, ValueError):
            h[0].kill()
    return _merge(parts, target)


OBJECTIVES = {"mean": None, "target": None, "upside": 0.9, "safe": 0.1, "lesson": None}


def _log_rust_fallback(exc: Exception) -> None:
    global _RUST_FALLBACK_LOGGED
    if not _RUST_FALLBACK_LOGGED:
        _RUST_FALLBACK_LOGGED = True
        log.warning("Rust search fallback to Python: %s", exc)


def _parse_rust_race(name: str) -> dict | None:
    """Parse a `SOLVERS` name if it can run on the Rust CRN racing core, else return None."""
    base, _, args = name.partition(":")
    if base != "race":
        return None
    kw: dict = {}
    if args:
        def val(v: str):
            if v in ("True", "False"):
                return v == "True"
            try:
                return float(v)
            except ValueError:
                return v
        try:
            kw = {k: val(v) for k, v in (x.split("=", 1) for x in args.split(","))}
        except ValueError:
            return None
    if not set(kw) <= _RUST_RACE_KEYS:
        return None
    if kw.get("tuned") is False:
        return None
    plan_weights = kw.get("weights")
    if plan_weights is not None:
        plan_weights = str(plan_weights)
        if plan_weights not in _RUST_WEIGHTS:
            return None
    model = None
    if kw.get("model"):
        try:
            model = _rust.distill_model(str(kw["model"]))
        except Exception as exc:  # noqa: BLE001
            _log_rust_fallback(exc)
            return None
        if model is None:
            return None
    only = kw.get("only")
    return {
        "eps": float(kw.get("eps", 0.0)),
        "z": float(kw.get("z", RACE_Z)),
        "zf": float(kw.get("zf", 0.0)),
        "min_rounds": int(kw.get("min_rounds", 2)),
        "elim0": int(kw.get("elim0", 8)),
        "depth": max(1, int(kw.get("depth", 1))),
        "expand": bool(kw.get("expand", True)),
        "only": None if only is None else int(only),
        "horizon": int(kw.get("horizon", 0)),
        "plan_weights": plan_weights,
        "model": model,
    }


def _parse_rust_beam(name: str) -> dict | None:
    """Parse a `SOLVERS` name if it can run on the Rust multi-turn beam core (`beam_evaluate`), else None."""
    base, _, args = name.partition(":")
    if base != "beam":
        return None
    kw: dict = {}
    if args:
        def val(v: str):
            if v in ("True", "False"):
                return v == "True"
            try:
                return float(v)
            except ValueError:
                return v
        try:
            kw = {k: val(v) for k, v in (x.split("=", 1) for x in args.split(","))}
        except ValueError:
            return None
    if not set(kw) <= _RUST_BEAM_KEYS:
        return None
    plan_weights = kw.get("weights")
    if plan_weights is not None:
        plan_weights = str(plan_weights)
        if plan_weights not in _RUST_WEIGHTS:
            return None
    mode = str(kw.get("mode", "auto"))
    if mode not in _RUST_BEAM_MODES:
        return None
    model = None
    if kw.get("model"):
        try:
            model = _rust.distill_model(str(kw["model"]))
        except Exception as exc:  # noqa: BLE001
            _log_rust_fallback(exc)
            return None
        if model is None:
            return None
    only = kw.get("only")
    return {
        "width": max(1, int(kw.get("width", 48))),
        "depth": max(0, int(kw.get("depth", 10))),
        "worlds": max(0, int(kw.get("worlds", 8))),
        "expand": bool(kw.get("expand", True)),
        "only": None if only is None else int(only),
        "rollout_depth": max(1, int(kw.get("rollout_depth", 1))),
        "mode": mode,
        "plan_weights": plan_weights,
        "model": model,
    }


def _rust_stats(res: dict) -> Stats:
    """Wrap `gk_py.PyExam.evaluate()` output in the exact Python `Stats` shape."""
    st = Stats(
        res["stats"],
        samples={a: list(xs) for a, xs in res["samples"].items()},
        traces={a: [tuple(tr) for tr in trs] for a, trs in res["traces"].items()},
    )
    st.objective = res["objective"]
    st.value = dict(res["value"])
    st.choices = dict(res["choices"])
    st.variants = dict(res["variants"])
    st.vsamples = {k: list(xs) for k, xs in res.get("vsamples", {}).items()}
    st.choice_values = dict(res["choice_values"])
    return st


def evaluate(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
             target: float | None = None, solver: str | None = None, workers: int | None = None,
             objective: str | None = None) -> dict[int, tuple]:
    """action → (mean final score, rollouts), or (mean, rollouts, P(final ≥ target)) with a target.

    `solver` picks one of SOLVERS (default DEFAULT; "name:key=value,…" overrides its parameters);
    `max_rollouts` replaces the time budget (per process); `workers` threads (Rust) or processes
    (Python fallback; default `GK_RUST_WORKERS` or `GK_SEARCH_WORKERS`). A seeded rng with
    max_rollouts and one worker gives the same result every time.
    `objective` (OBJECTIVES; default "lesson" when `s.is_lesson`, "target" with a target, else "mean") is
    what `best` maximises, in `stats.value`: the mean, P(final ≥ target), lesson utility (perfect > clear >
    score, then remaining HP), or the 90th / 10th percentile of the rollouts' finals. For the percentiles
    racing drops nothing early, so every action is rolled in the same worlds."""
    rng = rng or random.Random()
    obj = objective or ("lesson" if s.is_lesson and target is None else "target" if target is not None else "mean")
    if obj not in OBJECTIVES:
        raise ValueError(f"objective: one of {', '.join(OBJECTIVES)}")
    if obj == "target" and target is None:
        raise ValueError("objective target needs a target score")
    name = solver or DEFAULT
    if OBJECTIVES[obj] is not None and name.partition(":")[0] in ("race", "plan", "race-untuned"):
        name += ("," if ":" in name else ":") + "z=1e9"
    acts = legal_actions(s)
    if len(acts) <= 1:
        return _score(Stats({a: _stat(float(s.score), 0, 0, target) for a in acts}), obj, target)
    if _rust.enabled() and (bcfg := _parse_rust_beam(name)) is not None:
        try:
            exam = _rust.state_to_exam(s, seed=0)
        except Exception as exc:  # noqa: BLE001
            _log_rust_fallback(exc)
            exam = None
        if exam is not None:
            res = exam.beam_evaluate(
                budget=float(budget),
                max_rollouts=max_rollouts,
                target=None if target is None else float(target),
                objective=obj,
                workers=_rust.rust_workers(workers),
                seed=rng.getrandbits(64),
                model=bcfg["model"],
                width=bcfg["width"],
                depth=bcfg["depth"],
                worlds=bcfg["worlds"],
                expand=bcfg["expand"],
                only=bcfg["only"],
                collect_traces=True,
                rollout_depth=bcfg["rollout_depth"],
                mode=bcfg["mode"],
                plan_weights=bcfg["plan_weights"],
            )
            return _rust_stats(res)
    if _rust.enabled() and (rcfg := _parse_rust_race(name)) is not None:
        try:
            exam = _rust.state_to_exam(s, seed=0)
        except Exception as exc:  # noqa: BLE001
            _log_rust_fallback(exc)
            exam = None
        if exam is not None:
            res = exam.evaluate(
                budget=float(budget),
                max_rollouts=max_rollouts,
                target=None if target is None else float(target),
                objective=obj,
                workers=_rust.rust_workers(workers),
                seed=rng.getrandbits(64),
                model=rcfg["model"],
                eps=rcfg["eps"],
                depth=rcfg["depth"],
                z=rcfg["z"],
                zf=rcfg["zf"],
                min_rounds=rcfg["min_rounds"],
                elim0=rcfg["elim0"],
                expand=rcfg["expand"],
                only=rcfg["only"],
                collect_traces=True,
                horizon=rcfg["horizon"],
                plan_weights=rcfg["plan_weights"],
            )
            return _rust_stats(res)
    workers = WORKERS if workers is None else workers
    solver_target = target if obj == "target" else None
    if workers > 1 and _HELPERS_LOCK.acquire(blocking=False):
        try:
            stats = _parallel(s, budget, rng, max_rollouts, solver_target, name, workers)
        finally:
            _HELPERS_LOCK.release()
    else:
        stats = solver_fn(name)(s, budget, rng, max_rollouts, solver_target)
    return _score(stats, obj, target)


def _score(stats: dict, obj: str, target: float | None) -> Stats:
    """Set `objective` / `value` on evaluate's stats; with a target the tuples carry P(final ≥ target)."""
    if not isinstance(stats, Stats):
        stats = Stats(stats)
    samples = stats.samples
    if target is not None:
        for a, st in list(stats.items()):
            if len(st) < 3:
                xs = samples.get(a) or ()
                stats[a] = (st[0], st[1], sum(x >= target for x in xs) / len(xs) if xs else 0.0)
    q = OBJECTIVES[obj]
    stats.objective = obj
    _pick_variants(stats, q, obj, target)
    if q is not None:
        stats.value = {a: _quantile(sorted(samples[a]), q) if samples.get(a) else -math.inf for a in stats}
    elif obj == "target":
        stats.value = {a: st[2] for a, st in stats.items()}
    elif obj == "lesson":
        stats.value = {a: stats.util_means.get(a, st[0]) for a, st in stats.items()}
    else:
        stats.value = {a: st[0] for a, st in stats.items()}
    return stats


def _variant_value(stats: Stats, k: tuple, q: float | None, obj: str, target: float | None) -> float:
    xs = stats.vsamples.get(k) or ()
    if q is not None:
        return _quantile(sorted(xs), q) if xs else -math.inf
    if obj == "target":
        return sum(x >= target for x in xs) / len(xs) if xs else -math.inf
    return stats.variants[k][0] if stats.variants[k][1] else -math.inf


def _pick_variants(stats: Stats, q: float | None, obj: str, target: float | None) -> None:
    """Per action searched with answers to its choice points (`Stats.variants`): the best answer by the
    objective goes to `stats.choices`, and its numbers and samples become the action's."""
    by: dict[int, list] = {}
    for k in stats.variants:
        by.setdefault(k[0], []).append(k)
    stats.choice_values = {k: _variant_value(stats, k, q, obj, target) for k in stats.variants}
    for a, ks in by.items():
        if a not in stats or not any(f for _, f in ks):
            continue
        top = max(ks, key=lambda k: (stats.choice_values[k], stats.variants[k][1]))
        stats.choices[a] = top[1]
        m, n = stats.variants[top]
        xs = stats.vsamples.get(top) or []
        stats[a] = (m, n) if target is None else (m, n, sum(x >= target for x in xs) / len(xs) if xs else 0.0)
        stats.samples[a] = list(xs)


def evaluate_choices(s: State, a: int, budget: float = 1.0, rng: random.Random | None = None,
                     max_rollouts: int | None = None, target: float | None = None, workers: int | None = None,
                     objective: str | None = None) -> list[tuple]:
    """Every answer to the choice points of playing `a` (`variants`), raced against each other from `s` with
    `budget` seconds (or `max_rollouts`) per answer: [(forced option keys, mean, rollouts, objective value)],
    best first. [] when the play meets no choice with more than one answer."""
    rng = rng or random.Random()
    obj = objective or ("target" if target is not None else "mean")
    if obj not in OBJECTIVES:
        raise ValueError(f"objective: one of {', '.join(OBJECTIVES)}")
    if obj == "target" and target is None:
        raise ValueError("objective target needs a target score")
    if _rust.enabled():
        try:
            exam = _rust.state_to_exam(s, seed=0)
        except Exception as exc:  # noqa: BLE001
            _log_rust_fallback(exc)
            exam = None
        if exam is not None:
            return list(exam.evaluate_choices(
                action=int(a),
                budget=float(budget),
                max_rollouts=max_rollouts,
                target=None if target is None else float(target),
                objective=obj,
                workers=_rust.rust_workers(workers),
                seed=rng.getrandbits(64),
            ))
    vs = variants(s, a)
    if len(vs) < 2:
        return []
    stats = evaluate(s, budget * len(vs), rng, None if max_rollouts is None else max_rollouts * len(vs), target,
                     f"race:only={a}", workers, objective)
    rows = [(k[1], *stats.variants[k], stats.choice_values[k]) for k in stats.variants if k[0] == a]
    return sorted(rows, key=lambda x: (-x[3], -x[2]))


# Predicted final (the chosen action's mean) vs the game's real final, by fraction of turns left: the
# greedy rollouts under-predict early (race −20% with ≥75% of the turns left). Factors 1 / mean(pred/final)
# per bucket from tools/exam/bench.py (2 s, 12 seeds × 16 stages), as (fraction left, factor) points
# interpolated linearly; flat past the last. Display only: decisions never use it.
CALIBRATION = {
    "race": ((0.0, 1.0), (0.125, 1.007), (0.375, 1.041), (0.625, 1.132), (0.875, 1.248)),
    "ucb": ((0.0, 1.0), (0.125, 1.061), (0.375, 1.208), (0.625, 1.533), (0.875, 2.098)),
}


def calibrated(s: State, mean: float, solver: str | None = None) -> float:
    """`mean` (a predicted final from evaluate) corrected for the rollout policy's bias at this turn."""
    pts = CALIBRATION.get((solver or DEFAULT).partition(":")[0])
    if not pts or s.max_turns <= 0:
        return mean
    f = max(0.0, (s.max_turns - s.turn + 1) / s.max_turns)
    x0, y0 = pts[0]
    for x1, y1 in pts[1:]:
        if f <= x1:
            return mean * (y0 + (y1 - y0) * (f - x0) / (x1 - x0))
        x0, y0 = x1, y1
    return mean * y0


def evaluate_spread(s: State, budget: float = 1.0, rng: random.Random | None = None,
                    max_rollouts: int | None = None, solver: str | None = None,
                    workers: int | None = None) -> dict[int, dict]:
    """evaluate() with the outcome spread: action → {mean, calibrated, rollouts, p10, p50, p90, sd, se} (see
    `spread`; `calibrated` is the mean corrected by `calibrated`, for display).
    A forced move (one legal action) is not searched by evaluate, so here it gets its own playouts with
    the tuned policy (a share of the budget, at most 200), so a prediction exists for every position."""
    rng = rng or random.Random()
    acts = legal_actions(s)
    name = solver or DEFAULT
    if len(acts) == 1:
        rcfg = _parse_rust_race(name) if _rust.enabled() else None
        if rcfg is None and _rust.enabled() and (bcfg := _parse_rust_beam(name)) is not None:
            rcfg = {"model": bcfg["model"], "eps": 0.0, "depth": bcfg["rollout_depth"],
                    "plan_weights": bcfg["plan_weights"]}
        if rcfg is not None:
            try:
                exam = _rust.state_to_exam(s, seed=0)
            except Exception as exc:  # noqa: BLE001
                _log_rust_fallback(exc)
                exam = None
            if exam is not None:
                res = exam.evaluate_spread(
                    budget=float(budget),
                    max_rollouts=max_rollouts,
                    workers=_rust.rust_workers(workers),
                    seed=rng.getrandbits(64),
                    model=rcfg["model"],
                    eps=rcfg["eps"],
                    depth=rcfg["depth"],
                    collect_traces=True,
                    plan_weights=rcfg["plan_weights"],
                )
                return Stats(
                    {a: {"mean": r["mean"], "calibrated": calibrated(s, r["mean"], solver), "rollouts": r["rollouts"],
                         **{k: r[k] for k in ("p10", "p50", "p90", "sd", "se") if k in r}}
                     for a, r in res["rows"].items()},
                    traces={a: [tuple(tr) for tr in trs] for a, trs in res["traces"].items()},
                )
        a, w = acts[0], weights_for(s)
        vals: list[int] = []
        trs: list[tuple] = []
        cap = max_rollouts or 200
        end = time.perf_counter() + min(budget, 0.3)
        while len(vals) < cap and (max_rollouts or not vals or time.perf_counter() < end):
            r = random.Random(rng.getrandbits(64))
            c = s.copy()
            shuffle_pile(c, r)
            apply(c, a, r)
            tr: list[int] = []
            vals.append(playout(c, r, w, trace=tr))
            if tr:
                trs.append(tuple(tr))
        stats: dict = _with_samples({a: _stat(sum(vals) / len(vals), len(vals), 0, None)}, {a: vals}, {a: trs})
    else:
        stats = evaluate(s, budget, rng, max_rollouts, None, solver, workers)
    sp = spread(stats)
    return Stats({a: {"mean": st[0], "calibrated": calibrated(s, st[0], solver), "rollouts": st[1], **(sp[a] or {})}
                  for a, st in stats.items()},
                 traces=getattr(stats, "traces", {}))


def best(stats: dict[int, tuple]) -> int:
    """The action evaluate() ranks first: the highest objective value (`stats.value`), then mean, then
    rollouts; for plain stats without one, the highest P(reach target) when given, then mean."""
    v = getattr(stats, "value", None)
    if v:
        return max(stats, key=lambda a: (v.get(a, -math.inf), stats[a][0], stats[a][1]))
    return max(stats, key=lambda a: (stats[a][2] if len(stats[a]) > 2 else 0.0, stats[a][0], stats[a][1]))


def choose(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
           target: float | None = None, solver: str | None = None, workers: int | None = None,
           objective: str | None = None) -> int:
    return best(evaluate(s, budget, rng, max_rollouts, target, solver, workers, objective))
