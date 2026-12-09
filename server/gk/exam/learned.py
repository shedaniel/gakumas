"""A learned state value for the exam engine (research prototype, not used by default).

    m = Model.load(path)                    # trained by tools/exam/learn_value.py
    v = m.value(state)                      # predicted final score of `state`, played on by the policy it was
                                            # trained on (its own greedy, after a few iterations)
    vs = m.values([s1, s2, ...])            # batched
    final = playout(state, rng, m)          # one-step greedy on m.value to the end (or `horizon` turn ends,
                                            # then m.value): a rollout policy for search
    rows, idx = encode(states)              # the model's inputs, for training

The model is a small MLP over generic state features (resources, the next turns' multipliers, buffs, piles)
plus a set encoder over cards: each card name has a learned embedding, summed per zone (draw pile, hand,
discard). It predicts the points still to come per unit of remaining multiplier, so one model serves every
stage: value = score + M_left × out, M_left the sum of the multipliers of the turns still to score. Nothing
in it is hand-weighted: the features are raw state, the weights are fitted on the engine's own self-play.
numpy only (no GPU on this box). docs/architecture.md, Search research.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np

from .sim import REST, State, apply, end_turn, legal_actions

RES = ("stamina", "max_stamina", "genki", "impression", "focus", "motivation", "good", "perfect", "fullpower",
       "enthusiasm", "cost_cut", "debuff_immune", "consumed_genki", "consumed_impression", "consumed_stamina")
TBUFFS = ("half_cost", "double_cost", "no_genki", "stance_lock", "pride", "enthusiasm_extend", "no_active",
          "no_mental", "no_card", "bad", "anxiety", "whim", "slump")
PCTS = ("score_boost", "gain_focus", "gain_impression", "gain_good", "gain_motivation", "gain_genki",
        "boost_impression", "timid", "hand_down", "score_down")
STANCES = ("", "strength", "preserve", "fullpower", "lazy")
AHEAD = 8   # multipliers of the next turns given one by one; the rest as a sum


def m_left(s: State) -> float:
    """Sum of the multipliers of the turns whose points are still to come (the current one unless over)."""
    start = s.turn if s.turn_over else s.turn - 1
    return max(1.0, float(sum(s.mults[start:s.max_turns])))


def dense(s: State) -> list[float]:
    start = s.turn if s.turn_over else s.turn - 1
    fut = s.mults[start:s.max_turns]
    tot = sum(fut) or 1.0
    head = [x / tot for x in fut[:AHEAD]] + [0.0] * (AHEAD - min(AHEAD, len(fut)))
    left = len(fut)
    out = [s.turn / max(1, s.max_turns), left, left / max(1, s.max_turns), float(s.turn_over), float(s.done),
           s.plays_left, s.stance_level, s.next_cost[0] if s.next_cost else -1.0, len(s.triggers), len(s.delayed), len(s.repeat),
           len(s.deck), len(s.hand), len(s.discard), len(s.removed), len(s.held), s.score / tot, tot / max(1, left)]
    out += head
    for k in RES:
        v = getattr(s, k)
        out.append(float(v))
    out += [float(s.focus * min(left, 6)), float(s.good * s.focus), float(min(s.impression, left))]
    out += [float(s.tbuff.get(k, 0)) for k in TBUFFS]
    for k in PCTS:
        xs = s.pct.get(k) or ()
        out.append(float(sum(x for x, _ in xs)))
        out.append(float(sum(x * min(t or left, left) for x, t in xs)))
    out += [float(s.stance == k) for k in STANCES]
    return out


N_DENSE = None


class Vocab:
    """Card name → embedding row; unknown names share row 0."""

    def __init__(self, names: list[str]):
        self.names = ["?"] + sorted(set(names) - {"?"})
        self.index = {n: i for i, n in enumerate(self.names)}

    def idx(self, name: str) -> int:
        return self.index.get(name, 0)


def zones(s: State, vocab: Vocab) -> tuple[list[int], list[int], list[int]]:
    cards = s.cards
    return ([vocab.idx(cards[i].name) for i in s.deck], [vocab.idx(cards[i].name) for i in s.hand],
            [vocab.idx(cards[i].name) for i in s.discard + s.held])


def encode(states: list[State], vocab: Vocab) -> tuple[np.ndarray, list]:
    return np.array([dense(s) for s in states], dtype=np.float32), [zones(s, vocab) for s in states]


def pool(idx: list, n: int, emb: np.ndarray) -> np.ndarray:
    """Per row, the summed embeddings of each zone's cards, concatenated: (len(idx), 3·d)."""
    d = emb.shape[1]
    out = np.zeros((len(idx), 3 * d), dtype=np.float32)
    for r, zs in enumerate(idx):
        for z, ids in enumerate(zs):
            if ids:
                out[r, z * d:(z + 1) * d] = emb[ids].sum(0)
    return out


class Model:
    def __init__(self, params: dict, vocab: Vocab):
        self.p = params
        self.vocab = vocab

    @classmethod
    def init(cls, vocab: Vocab, n_dense: int, d: int = 16, h1: int = 128, h2: int = 64, seed: int = 0) -> "Model":
        r = np.random.default_rng(seed)
        nin = n_dense + 3 * d
        p = {"emb": r.normal(0, 0.1, (len(vocab.names), d)).astype(np.float32),
             "w1": (r.normal(0, 1, (nin, h1)) * math.sqrt(2 / nin)).astype(np.float32), "b1": np.zeros(h1, np.float32),
             "w2": (r.normal(0, 1, (h1, h2)) * math.sqrt(2 / h1)).astype(np.float32), "b2": np.zeros(h2, np.float32),
             "w3": (r.normal(0, 1, (h2, 1)) * math.sqrt(1 / h2)).astype(np.float32), "b3": np.zeros(1, np.float32),
             "mu": np.zeros(n_dense, np.float32), "sd": np.ones(n_dense, np.float32),
             "ymu": np.zeros(1, np.float32), "ysd": np.ones(1, np.float32)}
        return cls(p, vocab)

    def save(self, path: Path) -> None:
        np.savez(path, names=np.array(self.vocab.names), **self.p)

    @classmethod
    def load(cls, path: str | Path) -> "Model":
        z = np.load(path, allow_pickle=False)
        return cls({k: z[k] for k in z.files if k != "names"}, Vocab(list(z["names"])))

    def forward(self, x: np.ndarray, idx: list, keep: bool = False):
        p = self.p
        xd = (x - p["mu"]) / p["sd"]
        e = pool(idx, len(self.vocab.names), p["emb"])
        h0 = np.concatenate([xd, e], 1)
        a1 = h0 @ p["w1"] + p["b1"]
        r1 = np.maximum(a1, 0)
        a2 = r1 @ p["w2"] + p["b2"]
        r2 = np.maximum(a2, 0)
        y = (r2 @ p["w3"] + p["b3"])[:, 0]
        if keep:
            return y, (xd, e, h0, a1, r1, a2, r2)
        return y

    def _prep(self) -> None:
        """Inference form: the input standardisation folded into layer 1, and each card's embedding already
        projected through layer 1 per zone (so a state's cards cost one gather-add)."""
        p = self.p
        nd = p["mu"].shape[0]
        d = p["emb"].shape[1]
        w1d = p["w1"][:nd] / p["sd"][:, None]
        self._w1 = w1d.astype(np.float64)
        self._b1 = (p["b1"] - (p["mu"] / p["sd"]) @ p["w1"][:nd]).astype(np.float64)
        self._proj = np.concatenate([p["emb"] @ p["w1"][nd + z * d:nd + (z + 1) * d] for z in range(3)]).astype(np.float64)
        self._w2, self._b2 = p["w2"].astype(np.float64), p["b2"].astype(np.float64)
        self._w3 = p["w3"][:, 0].astype(np.float64)
        self._b3 = float(p["b3"][0])
        self._ys, self._ym = float(p["ysd"][0]), float(p["ymu"][0])
        self._nv = len(self.vocab.names)
        self._idx = self.vocab.index

    def raw(self, live: list[State]) -> np.ndarray:
        if not hasattr(self, "_w1"):
            self._prep()
        x = np.array([dense(s) for s in live])
        a1 = x @ self._w1 + self._b1
        starts, ids, has = [], [], []
        get, nv = self._idx.get, self._nv
        for r, s in enumerate(live):
            cards = s.cards
            k = len(ids)
            ids += [get(cards[i].name, 0) for i in s.deck]
            ids += [nv + get(cards[i].name, 0) for i in s.hand]
            ids += [2 * nv + get(cards[i].name, 0) for i in s.discard + s.held]
            if len(ids) > k:
                starts.append(k)
                has.append(r)
        if ids:   # rows are contiguous: one gather, one segmented sum
            sums = np.add.reduceat(self._proj[ids], starts)
            if len(has) == len(live):
                a1 += sums
            else:
                a1[has] += sums
        h = np.maximum(a1, 0) @ self._w2 + self._b2
        return (np.maximum(h, 0) @ self._w3 + self._b3) * self._ys + self._ym

    def values(self, states: list[State]) -> list[float]:
        if "qmode" in self.p:   # a distilled advantage model (tools/exam/distill.py): ranks sibling plays only
            return [float(x) for x in self.raw(states)]
        live = [s for s in states if not s.done]
        if live:
            y = self.raw(live)
        out, k = [], 0
        for s in states:
            if s.done:
                out.append(float(s.score))
            else:
                out.append(s.score + m_left(s) * float(y[k]))
                k += 1
        return out

    def value(self, s: State) -> float:
        return self.values([s])[0]


def playout(s: State, rng: random.Random, m: Model, horizon: int = 0, trace: list | None = None,
            eps: float = 0.0) -> float:
    """Finish the exam from `s` with the one-step greedy policy on `m.value` (all legal plays scored in one
    batch); with `horizon` > 0, stop after that many turn ends and return m.value of the state then."""
    ends = 0
    while not s.done:
        if s.turn_over:
            end_turn(s, rng)
            ends += 1
            if trace is not None:
                trace.append(s.score)
            if horizon and ends >= horizon and not s.done:
                return m.value(s)
            continue
        acts = legal_actions(s)
        if len(acts) == 1 or (eps and rng.random() < eps):
            apply(s, acts[0] if len(acts) == 1 else rng.choice(acts), rng)
            continue
        kids = []
        for a in acts:
            c = s.copy()
            apply(c, a, rng)
            kids.append(c)
        vs = m.values(kids)
        s = kids[max(range(len(kids)), key=vs.__getitem__)]
    return float(s.score)


def leaf_playout(s: State, rng: random.Random, w: dict, m: Model, horizon: int, trace: list | None = None) -> float:
    """The tuned greedy rollout (search.playout's policy on `w`) for `horizon` turn ends, then m.value: a
    model trained on that policy's own games estimates the rest, so the rollout is shorter and its draw
    noise past the horizon is averaged out."""
    from .search import value
    ends = 0
    while not s.done:
        if s.turn_over:
            end_turn(s, rng)
            ends += 1
            if trace is not None:
                trace.append(s.score)
            if ends >= horizon and not s.done:
                return m.value(s)
            continue
        acts = legal_actions(s)
        if len(acts) == 1:
            apply(s, acts[0], rng)
            continue
        nxt, bv = s, -math.inf
        for a in acts:
            c = s.copy()
            apply(c, a, rng)
            v = value(c, w)
            if v > bv:
                nxt, bv = c, v
        s = nxt
    return float(s.score)


_CACHE: dict[str, Model] = {}


def cached(path: str) -> Model:
    if path not in _CACHE:
        _CACHE[path] = Model.load(path)
    return _CACHE[path]


__all__ = ["Model", "Vocab", "encode", "dense", "m_left", "playout", "cached", "REST"]
