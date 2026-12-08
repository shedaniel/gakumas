"""Pick a card to play: Monte-Carlo rollouts over random draws, with a greedy heuristic as rollout policy.

    a = choose(state, budget=1.0)     # card instance id or sim.REST

Each root action (playable card or REST) is tried by UCB1; one rollout copies the state, plays the
action, then finishes the exam with `greedy` (one-step lookahead on `heuristic`, ε-random) under fresh
random draws, and scores the final total. The action with the best mean final score wins.
"""
from __future__ import annotations

import math
import random
import time

from .sim import REST, State, apply, end_turn, legal_actions

W_FOCUS = 1.0
W_GOOD = 4.0
W_PERFECT = 3.0
W_MOTIVATION = 0.6
W_GENKI = 0.35
W_STAMINA = 0.15
W_FULLPOWER = 1.0


def heuristic(s: State) -> float:
    """Final-score estimate: score so far plus a rough value of the resources still to pay out."""
    left = s.max_turns - s.turn + (0 if s.turn_over else 1)
    if left <= 0 or s.done:
        return float(s.score)
    mults = s.mults[s.turn - 1:]
    m = sum(mults) / len(mults) if mults else 1.0
    imp = s.impression
    k = min(imp, left)
    v = k * imp - k * (k - 1) / 2
    v += W_FOCUS * s.focus * min(left, 6)
    v += W_GOOD * min(s.good, left) + W_PERFECT * min(s.perfect, left)
    v += W_MOTIVATION * s.motivation * min(left, 6)
    v += W_GENKI * s.genki + W_STAMINA * s.stamina + W_FULLPOWER * s.fullpower
    return s.score + m * v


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


def evaluate(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
             eps: float = 0.15) -> dict[int, tuple[float, int]]:
    """action → (mean final score, rollouts)."""
    rng = rng or random.Random()
    acts = legal_actions(s)
    if len(acts) <= 1:
        return {a: (float(s.score), 0) for a in acts}
    total = {a: 0.0 for a in acts}
    count = {a: 0 for a in acts}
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
        total[a] += rollout(c, rng, eps)
        count[a] += 1
    return {a: (total[a] / count[a], count[a]) for a in acts}


def choose(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None) -> int:
    stats = evaluate(s, budget, rng, max_rollouts)
    return max(stats, key=lambda a: (stats[a][0], stats[a][1]))
