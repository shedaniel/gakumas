"""Pick a card to play: Monte-Carlo search over random draws, with a tuned greedy policy as rollout.

    stats = evaluate(state, budget=2.0)              # action → (mean final score, rollouts)
    stats = evaluate(state, 2.0, target=80000)       # action → (mean, rollouts, P(final ≥ target))
    rows = evaluate_spread(state, 2.0)               # action → {mean, rollouts, p10, p50, p90, sd, se}
    proj = projection(rows, action, state.turn)       # per future turn end: score p10/p25/p50/p75/p90
    a = choose(state, budget=2.0)                     # card instance id or sim.REST

Solvers (SOLVERS, `solver=`; DEFAULT is "race"):
- "race": racing with common random numbers. Each round samples one world (a shuffle of the draw pile,
  whose order is unknown, and a seed) and plays every action still in the race in it to the end with
  `playout` (one-step greedy on `value`, weights fitted per plan by tools/exam/tune.py); an action whose
  paired difference to the leader is significantly below zero drops out; it stops at the budget or when one
  action is left. With `workers` > 1, helper processes race their own worlds and the results are pooled.
- "ucb": the first solver, kept for comparison: UCB1 over the root actions with `rollout` (greedy on
  `heuristic`, 15% random), the stored draw order taken as known.
tools/exam/bench.py compares them on saved stages (docs/architecture.md, Search).
"""
from __future__ import annotations

import functools
import math
import os
import random
import threading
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
    "センス": {"imp": 1.0, "focus": 8.1874, "focus_h": 17, "good": 63.4036, "perfect": 15.3434, "motivation": 0.6,
              "mot_h": 6, "genki": 0.2187, "stamina": 0.15, "fullpower": 1.0, "good_focus": 0.42, "boost": 0.5},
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


def playout(s: State, rng: random.Random, w: dict, eps: float = 0.0, trace: list | None = None) -> int:
    """Finish the exam from `s` (changed in place, or dropped) with the one-step greedy policy on `value`,
    ε-random; the lookahead copy of the chosen action becomes the next state. Returns the final score.
    `trace` gets the score after each turn end, so trace[i] is the score at the end of the (i+1)-th turn
    from here (the current one first when it is not over yet)."""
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


def _race(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
          eps: float = 0.15, z: float = 2.5, min_rounds: int = 2, tuned: bool = False,
          weights: str | None = None) -> dict[int, tuple]:
    """Racing with common random numbers: each round samples one world (a shuffle of the draw pile, whose
    order is unknown, and a rollout seed) and plays every action still in the race in it; an action whose
    paired difference to the leader is below zero by `z` standard errors drops out."""
    acts = legal_actions(s)
    w = WEIGHTS[weights] if weights else weights_for(s) if tuned else None
    vals: dict[int, list[float]] = {a: [] for a in acts}
    traces: dict[int, list[tuple]] = {a: [] for a in acts}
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
            tr: list[int] = []
            v = playout(c, r, w, eps, tr) if w else rollout(c, r, eps)
            vals[a].append(v)
            if tr:
                traces[a].append(tuple(tr))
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
    return _with_samples(out, vals, traces)


def _stat(mean: float, n: int, hits: int, target: float | None) -> tuple:
    return (mean, n) if target is None else (mean, n, hits / n if n else 0.0)


class Stats(dict):
    """What evaluate() returns: action → tuple as documented, plus `samples`, action → the final scores of
    that action's rollouts (pooled across helper processes), for `spread`. Empty when nothing was rolled."""
    samples: dict
    traces: dict   # action → per rollout, the score at each future turn end (playout's `trace`); race only

    def __init__(self, *a, samples: dict | None = None, traces: dict | None = None, **kw):
        super().__init__(*a, **kw)
        self.samples = samples or {}
        self.traces = traces or {}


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


SOLVERS = {"ucb": _ucb, "race": functools.partial(_race, eps=0.0, tuned=True),
           "race-untuned": _race}


def solver_fn(name: str):
    """A SOLVERS name, optionally with keyword overrides for experiments: "race:z=1.5,eps=0.05"."""
    base, _, args = name.partition(":")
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
    return Stats(out, samples={a: [v for sm in samples for v in sm.get(a, ())] for a in out},
                 traces={a: [v for tr in traces for v in tr.get(a, ())] for a in out})


def pool(parts: list[dict[int, tuple]]) -> Stats:
    """Pool the stats of several evaluate() calls on the same state (no target) as one, samples included."""
    return _merge(parts, None)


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


def evaluate(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
             target: float | None = None, solver: str | None = None, workers: int | None = None) -> dict[int, tuple]:
    """action → (mean final score, rollouts), or (mean, rollouts, P(final ≥ target)) with a target.

    `solver` picks one of SOLVERS (default DEFAULT; "name:key=value,…" overrides its parameters);
    `max_rollouts` replaces the time budget (per process); `workers` processes in all (default WORKERS,
    GK_SEARCH_WORKERS). A seeded rng with max_rollouts and one worker gives the same result every time.
    The best action is the one `choose` returns: the highest P(reach) with a target, else mean."""
    rng = rng or random.Random()
    acts = legal_actions(s)
    if len(acts) <= 1:
        return Stats({a: _stat(float(s.score), 0, 0, target) for a in acts})
    workers = WORKERS if workers is None else workers
    if workers > 1 and _HELPERS_LOCK.acquire(blocking=False):
        try:
            return _parallel(s, budget, rng, max_rollouts, target, solver or DEFAULT, workers)
        finally:
            _HELPERS_LOCK.release()
    return solver_fn(solver or DEFAULT)(s, budget, rng, max_rollouts, target)


def evaluate_spread(s: State, budget: float = 1.0, rng: random.Random | None = None,
                    max_rollouts: int | None = None, solver: str | None = None,
                    workers: int | None = None) -> dict[int, dict]:
    """evaluate() with the outcome spread: action → {mean, rollouts, p10, p50, p90, sd, se} (see `spread`).
    A forced move (one legal action) is not searched by evaluate, so here it gets its own playouts with
    the tuned policy (a share of the budget, at most 200), so a prediction exists for every position."""
    rng = rng or random.Random()
    acts = legal_actions(s)
    if len(acts) == 1:
        a, w = acts[0], weights_for(s)
        vals: list[int] = []
        trs: list[tuple] = []
        cap = max_rollouts or 200
        end = time.perf_counter() + min(budget, 0.3)
        while len(vals) < cap and (max_rollouts or not vals or time.perf_counter() < end):
            r = random.Random(rng.getrandbits(64))
            c = s.copy()
            r.shuffle(c.deck)
            apply(c, a, r)
            tr: list[int] = []
            vals.append(playout(c, r, w, trace=tr))
            if tr:
                trs.append(tuple(tr))
        stats: dict = _with_samples({a: _stat(sum(vals) / len(vals), len(vals), 0, None)}, {a: vals}, {a: trs})
    else:
        stats = evaluate(s, budget, rng, max_rollouts, None, solver, workers)
    sp = spread(stats)
    return Stats({a: {"mean": st[0], "rollouts": st[1], **(sp[a] or {})} for a, st in stats.items()},
                 traces=getattr(stats, "traces", {}))


def best(stats: dict[int, tuple]) -> int:
    """The action evaluate() ranks first: highest P(reach target) when given, then mean, then rollouts."""
    return max(stats, key=lambda a: (stats[a][2] if len(stats[a]) > 2 else 0.0, stats[a][0], stats[a][1]))


def choose(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
           target: float | None = None, solver: str | None = None, workers: int | None = None) -> int:
    return best(evaluate(s, budget, rng, max_rollouts, target, solver, workers))
