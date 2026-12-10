"""Search prototypes measured against `race` (docs/architecture.md, Search research). Not the default.

Registered into search.SOLVERS on first use, so `solver="mcts"` / `"sh"` work in evaluate() and bench.py:
- "mcts": open-loop MCTS (UCT over the same action sequences in sampled worlds; the draws and every
  chance event are re-sampled each iteration, so a node is an action sequence, not a state), with
  availability counts for actions that are only legal in some worlds (ISMCTS), progressive widening
  ordered by a computed prior (the tuned `value` after the move, or a learned model's), and the greedy
  `playout` (or a learned model's) below the tree. The root decision is the most visited action.
- "sh": successive halving with common random numbers: the budget in ⌈log2 K⌉ equal rounds, every
  candidate still in plays the same worlds, the worse half (paired means) drops after each round.
"""
from __future__ import annotations

import math
import random
import time

from . import search
from .sim import REST, State, apply, drink_slot, end_turn, is_drink_action, legal_actions


def _key(s: State, a: int) -> tuple:
    if a == REST:
        return ("REST",)
    if is_drink_action(a):
        slot = drink_slot(a)
        d = s.drinks[slot] if 0 <= slot < len(s.drinks) else None
        return ("DRINK", d.name if d is not None else str(slot))
    return (s.cards[a].name, s.mods[a])


class _Node:
    __slots__ = ("n", "total", "sq", "avail", "kids", "prior")

    def __init__(self):
        self.n = 0
        self.total = 0.0
        self.sq = 0.0
        self.avail = 0
        self.kids: dict = {}
        self.prior = 0.0


def _mcts(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
          c: float = 0.7, pw: float = 0.0, pw_k: float = 1.0, model: str | None = None, horizon: float = 0,
          prior: bool = True, max_depth: float = 40) -> dict[int, tuple]:
    """Open-loop MCTS: each iteration samples a world (the draw pile shuffled, a seed), walks the tree by UCB1
    on the actions legal in that world (exploration over each child's availability count), expands one
    new action, finishes with the rollout policy and backs the final score up the path. `c` is the
    exploration constant on scores scaled by the root's standard deviation. `pw` > 0: progressive widening,
    a node with n visits considers only its ⌈pw_k · n^pw⌉ best actions by the prior (`prior`: the tuned
    value, or the model, after the move). With a target the value is reaching it (plus a small score tie-break)."""
    acts = legal_actions(s)
    w = search.weights_for(s)
    lm = None
    if model:
        from . import learned
        lm = learned.cached(str(model))
    root = _Node()
    cands = [(a, f) for a in acts for f in search.variants(s, a)]
    deadline = time.perf_counter() + budget
    played = 0
    scale = [0.0, 0.0, 0]   # running sum, sum of squares, count of returns, for the UCB scale
    vals: dict[tuple, list[float]] = {}
    root_key = {(_key(s, a), f): (a, f) for a, f in cands}

    def evaluate_after(x: State, kids: list[State]) -> list[float]:
        if lm is not None:
            return lm.values(kids)
        return [search.value(k, w) for k in kids]

    while played < 2 * len(acts) or (time.perf_counter() < deadline if max_rollouts is None
                                     else played < max_rollouts):
        r = random.Random(rng.getrandbits(64))
        x = s.copy()
        r.shuffle(x.deck)
        node = root
        path = [root]
        first = None
        depth = 0
        expanded = False
        while not x.done and not expanded and depth < max_depth:
            if x.turn_over:
                end_turn(x, r)
                continue
            if node is root:   # root candidates: each play with each answer to its choice points
                legal = [a for a, _ in cands]
                keys = list(root_key)
            else:
                legal = legal_actions(x)
                keys = [_key(x, a) for a in legal]
            if len(legal) == 1:
                apply(x, legal[0], r)
                continue
            for k in keys:
                if k not in node.kids:
                    node.kids[k] = _Node()
            if prior and pw and any(node.kids[k].prior == 0.0 for k in keys):
                kids = []
                for a in legal:
                    y = x.copy()
                    apply(y, a, random.Random(0))
                    kids.append(y)
                pv = evaluate_after(x, kids)
                top = max(pv)
                for k, v in zip(keys, pv):
                    if node.kids[k].prior == 0.0:
                        node.kids[k].prior = v - top - 1e-9
            order = sorted(range(len(legal)), key=lambda i: -node.kids[keys[i]].prior) if pw else range(len(legal))
            allow = list(order)[:max(1, math.ceil(pw_k * max(1, node.n) ** pw))] if pw else list(order)
            for i in allow:
                node.kids[keys[i]].avail += 1
            fresh = [i for i in allow if node.kids[keys[i]].n == 0]
            if fresh:
                i = fresh[0] if pw else fresh[r.randrange(len(fresh))]
                expanded = True
            else:
                sd = math.sqrt(max(1.0, scale[1] / scale[2] - (scale[0] / scale[2]) ** 2)) if scale[2] > 1 else 1.0
                i = max(allow, key=lambda j: node.kids[keys[j]].total / node.kids[keys[j]].n
                        + c * sd * math.sqrt(math.log(node.kids[keys[j]].avail) / node.kids[keys[j]].n))
            a = legal[i]
            forced = keys[i][1] if node is root else ()
            if first is None:
                first = keys[i]
            node = node.kids[keys[i]]
            path.append(node)
            x.forced = forced
            apply(x, a, r)
            x.forced = ()
            depth += 1
        if lm is not None:
            v = learned.playout(x, r, lm, int(horizon))
        else:
            v = float(search.playout(x, r, w))
        played += 1
        u = v if target is None else (v >= target) + 1e-4 * v / max(target, 1.0)
        scale[0] += u
        scale[1] += u * u
        scale[2] += 1
        for nd in path:
            nd.n += 1
            nd.total += u
        if first is not None:
            vals.setdefault(first, []).append(v)
    per = {}
    for k, p in root_key.items():
        nd = root.kids.get(k)
        xs = vals.get(k, [])
        per[p] = (sum(xs) / len(xs) if xs else float(s.score), nd.n if nd else 0)
    lead = max(per, key=lambda p: (per[p][1], per[p][0]))   # the most visited
    lm_ = per[lead][0]
    per = {p: (v if p == lead else (min(v[0], lm_ - 1e-6), v[1])) for p, v in per.items()}
    return _report(s, acts, list(per), per, {p: vals.get(k, []) for k, p in root_key.items()}, lead, target)


def _sh(s: State, budget: float, rng: random.Random, max_rollouts: int | None, target: float | None,
        model: str | None = None, horizon: float = 0, expand: bool = True) -> dict[int, tuple]:
    """Successive halving with common random numbers. Candidates as in race: each legal action, one per
    answer to its choice points (`search.variants`) with `expand`."""
    acts = legal_actions(s)
    w = search.weights_for(s)
    lm = None
    if model:
        from . import learned
        lm = learned.cached(str(model))
    cands = [(a, f) for a in acts for f in (search.variants(s, a) if expand else [()])]
    rounds = max(1, math.ceil(math.log2(len(cands))))
    vals: dict[tuple, list[float]] = {p: [] for p in cands}
    util: dict[tuple, list[float]] = {p: [] for p in cands}
    alive = list(cands)
    t0 = time.perf_counter()
    used = 0
    for k in range(rounds):
        end = t0 + budget * (k + 1) / rounds
        cap = None if max_rollouts is None else max_rollouts * (k + 1) // rounds
        first = True
        while first or (time.perf_counter() < end if cap is None else used + len(alive) <= cap):
            first = False
            seed = rng.getrandbits(64)
            for p in alive:
                a, forced = p
                r = random.Random(seed)
                c = s.copy()
                r.shuffle(c.deck)
                c.forced = forced
                apply(c, a, r)
                c.forced = ()
                if lm is not None:
                    v = learned.playout(c, r, lm, int(horizon))
                else:
                    v = float(search.playout(c, r, w))
                vals[p].append(v)
                util[p].append(v if target is None else (v >= target) + 1e-4 * v / max(target, 1.0))
            used += len(alive)
        if len(alive) > 1 and k < rounds - 1:
            alive.sort(key=lambda p: -sum(util[p]) / len(util[p]))
            alive = alive[:max(1, math.ceil(len(alive) / 2))]
    lead = max(alive, key=lambda p: sum(util[p]) / len(util[p]))
    lv = vals[lead]
    lm_ = sum(lv) / len(lv)
    per = {}
    for p in cands:
        xs = vals[p]
        n = len(xs)
        per[p] = (lm_ if p == lead else min(lm_ - sum(x - y for x, y in zip(lv, xs)) / n, lm_ - 1e-6), n)
    return _report(s, acts, cands, per, vals, lead, target)


def _report(s, acts, cands, per, vals, lead, target):
    """Per action its best candidate's (mean, n), the answers to its choice points in `variants`."""
    out, tops = {}, {}
    for a in acts:
        mine = [p for p in cands if p[0] == a]
        top = tops[a] = lead if lead in mine else max(mine, key=lambda p: per[p][0])
        m, n = per[top]
        hits = sum(v >= target for v in vals[top]) if target is not None else 0
        out[a] = search._stat(m, n, hits, target)
    st = search._with_samples(out, {a: vals[p] for a, p in tops.items()})
    if any(f for _, f in cands):
        st.variants = {p: per[p] for p in cands}
        st.vsamples = {p: vals[p] for p in cands}
    return st


SOLVERS = {"mcts": _mcts, "sh": _sh}
