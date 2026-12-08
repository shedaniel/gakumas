"""Pick a card to play: Monte-Carlo rollouts over random draws, with a greedy heuristic as rollout policy.

    a = choose(state, budget=1.0)     # card instance id or sim.REST

Each root action (playable card or REST) is tried by UCB1; one rollout copies the state, plays the
action, then finishes the exam with `greedy` (one-step lookahead on `heuristic`, ε-random) under fresh
random draws, and scores the final total. The action with the best mean final score wins.
"""
from __future__ import annotations

import functools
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


# Weights of `value` (the rollout policy's state evaluation), fitted per plan by self-play of the
# one-step greedy policy (tools/exam/tune.py); a plan without its own entry takes the default.
WEIGHTS = {
    "": {"imp": 1.0, "focus": 1.0, "focus_h": 6, "good": 4.0, "perfect": 3.0, "motivation": 0.6, "mot_h": 6,
         "genki": 0.35, "stamina": 0.15, "fullpower": 1.0},
    "センス": {"imp": 1.0, "focus": 3.5162, "focus_h": 11, "good": 17.6816, "perfect": 6.5236, "motivation": 0.6,
              "mot_h": 6, "genki": 0.2187, "stamina": 0.15, "fullpower": 1.0},
}


def plan_of(s: State) -> str:
    plans = [c.plan for c in s.cards if c.plan and c.plan != "フリー"]
    return max(set(plans), key=plans.count) if plans else ""


def weights_for(s: State) -> dict:
    return WEIGHTS.get(plan_of(s), WEIGHTS[""])


def value(s: State, w: dict) -> float:
    """`heuristic` with weights `w`: score so far plus a value of the resources still to pay out."""
    left = s.max_turns - s.turn + (0 if s.turn_over else 1)
    if left <= 0 or s.done:
        return float(s.score)
    mults = s.mults[s.turn - 1:]
    m = sum(mults) / len(mults) if mults else 1.0
    imp = s.impression
    k = min(imp, left)
    v = w["imp"] * (k * imp - k * (k - 1) / 2)
    v += w["focus"] * s.focus * min(left, w["focus_h"])
    v += w["good"] * min(s.good, left) + w["perfect"] * min(s.perfect, left)
    v += w["motivation"] * s.motivation * min(left, w["mot_h"])
    v += w["genki"] * s.genki + w["stamina"] * s.stamina + w["fullpower"] * s.fullpower
    if w.get("good_focus"):
        v += w["good_focus"] * min(s.good, left) * s.focus
    if w.get("boost") and (b := s.pct.get("score_boost")):
        v += w["boost"] * sum(x * min(t or left, left) for x, t in b) / 100 * (10 + s.focus)
    if w.get("low"):
        v += w["low"] * max(0, 8 - s.stamina - s.genki) * min(left, 4)
    return s.score + m * v


def playout(s: State, rng: random.Random, w: dict, eps: float = 0.0) -> int:
    """Finish the exam from `s` (changed in place, or dropped) with the one-step greedy policy on `value`,
    ε-random; the lookahead copy of the chosen action becomes the next state. Returns the final score."""
    while not s.done:
        if s.turn_over:
            end_turn(s, rng)
            continue
        acts = legal_actions(s)
        if len(acts) == 1 or (eps and rng.random() < eps):
            apply(s, acts[0] if len(acts) == 1 else rng.choice(acts), rng)
            continue
        nxt, bv = s, -math.inf
        for a in acts:
            c = s.copy()
            apply(c, a, rng)
            v = value(c, w)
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
        hits[a] += target is not None and v >= target
    return {a: _stat(total[a] / count[a], count[a], hits[a], target) for a in acts}


def _race(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
          eps: float = 0.15, z: float = 2.5, min_rounds: int = 2, tuned: bool = False) -> dict[int, tuple]:
    """Racing with common random numbers: each round samples one world (a shuffle of the draw pile, whose
    order is unknown, and a rollout seed) and plays every action still in the race in it; an action whose
    paired difference to the leader is below zero by `z` standard errors drops out."""
    acts = legal_actions(s)
    w = weights_for(s) if tuned else None
    vals: dict[int, list[float]] = {a: [] for a in acts}
    util: dict[int, list[float]] = {a: [] for a in acts}
    alive = list(acts)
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
        for a in alive:
            r = random.Random(seed)
            c = s.copy()
            r.shuffle(c.deck)
            apply(c, a, r)
            v = playout(c, r, w, eps) if w else rollout(c, r, eps)
            vals[a].append(v)
            util[a].append(v if target is None else (v >= target) + 1e-4 * v / max(target, 1.0))
        done_n += len(alive)
        rounds += 1
        if rounds >= 8 and rounds % 2 == 0:
            lead = max(alive, key=lambda a: sum(util[a]))
            ul = util[lead]
            keep = []
            for a in alive:
                if a != lead:
                    d = [x - y for x, y in zip(ul, util[a])]
                    m = sum(d) / len(d)
                    var = sum((x - m) ** 2 for x in d) / (len(d) - 1)
                    if m > 0 and m * m * len(d) > z * z * var:
                        continue
                keep.append(a)
            alive = keep
    lead = max(alive, key=lambda a: (sum(util[a]) / max(1, len(util[a])), len(util[a])))
    lv = vals[lead]
    lm = sum(lv) / len(lv) if lv else float(s.score)
    out = {}
    for a in acts:
        n = len(vals[a])
        if a == lead or not n:
            m = sum(vals[a]) / n if n else float(s.score)
        else:   # anchored on the leader by the paired difference over the worlds both played
            d = sum(x - y for x, y in zip(lv, vals[a])) / n
            m = min(lm - d, lm - 1e-6) if a not in alive else lm - d
            if a in alive:
                m = min(m, lm)
        hits = sum(v >= target for v in vals[a]) if target is not None else 0
        out[a] = _stat(m, n, hits, target)
    if target is not None:   # the leader ranks first: never let a P(reach) tie put another action above it
        p = out[lead][2]
        out = {a: (v if a == lead else v[:2] + (min(v[2], p),)) for a, v in out.items()}
    return out


def _stat(mean: float, n: int, hits: int, target: float | None) -> tuple:
    return (mean, n) if target is None else (mean, n, hits / n if n else 0.0)


SOLVERS = {"ucb": _ucb, "race": _race}
for _e in (0.0, 0.05, 0.1, 0.15):
    SOLVERS[f"racew{int(_e * 100)}"] = functools.partial(_race, eps=_e, tuned=True)
DEFAULT = "ucb"


# ── parallel: helper processes each run the solver on their own worlds; results are pooled ──

_HELPERS: list = []   # [process, connection, id of the card library it holds]


def _helper_main(conn) -> None:
    libs: dict = {}
    while True:
        try:
            msg = conn.recv()
        except EOFError:
            return
        token, lib, st, budget, seed, max_rollouts, target, solver = msg
        if lib is not None:
            libs = {token: lib}
        st.lib = libs.get(token, {})
        try:
            conn.send(SOLVERS[solver](st, budget, random.Random(seed), max_rollouts, target))
        except Exception as e:   # noqa: BLE001 (the parent falls back to its own result)
            conn.send(e)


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
    return out


def _parallel(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
              solver: str, workers: int) -> dict[int, tuple]:
    hs = _helpers(workers - 1)
    lib, s.lib = s.lib, None
    sent = []
    try:
        for h in hs:
            token = id(lib)
            try:
                h[1].send((token, lib if h[2] != token else None, s, budget, rng.getrandbits(64), max_rollouts,
                           target, solver))
                h[2] = token
                sent.append(h)
            except (OSError, ValueError):
                h[0].kill()
    finally:
        s.lib = lib
    parts = [SOLVERS[solver](s, budget, rng, max_rollouts, target)]
    for h in sent:
        try:
            if h[1].poll(budget + 5.0):
                r = h[1].recv()
                if isinstance(r, dict):
                    parts.append(r)
                continue
        except (OSError, EOFError):
            pass
        h[0].kill()
    return _merge(parts, target)


def evaluate(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
             target: float | None = None, solver: str | None = None, workers: int = 1) -> dict[int, tuple]:
    """action → (mean final score, rollouts), or (mean, rollouts, P(final ≥ target)) with a target.

    `solver` picks one of SOLVERS (default DEFAULT); `max_rollouts` replaces the time budget (for tests).
    The best action is the one `choose` returns: the highest P(reach) with a target, else mean."""
    rng = rng or random.Random()
    acts = legal_actions(s)
    if len(acts) <= 1:
        return {a: _stat(float(s.score), 0, 0, target) for a in acts}
    if workers > 1:
        return _parallel(s, budget, rng, max_rollouts, target, solver or DEFAULT, workers)
    return SOLVERS[solver or DEFAULT](s, budget, rng, max_rollouts, target)


def best(stats: dict[int, tuple]) -> int:
    """The action evaluate() ranks first: highest P(reach target) when given, then mean, then rollouts."""
    return max(stats, key=lambda a: (stats[a][2] if len(stats[a]) > 2 else 0.0, stats[a][0], stats[a][1]))


def choose(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
           target: float | None = None, solver: str | None = None, workers: int = 1) -> int:
    return best(evaluate(s, budget, rng, max_rollouts, target, solver, workers))
