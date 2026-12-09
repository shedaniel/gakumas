#!/usr/bin/env python3
"""Train the learned state value (gk.exam.learned) on the engine's self-play: approximate policy iteration.

    server/.venv/bin/python tools/exam/learn_value.py --out v1.npz [--policy v0.npz] [--games 20000]
        [--stages GLOB] [--perturb 0.6] [--jobs 6] [--epochs 12] [--data DIR] [--check 8]

Each game is a saved stage (`stage.build`), its deck perturbed with probability `--perturb` (0–3 cards
dropped, 0–10 of the plan's or フリー cards from the rule DB added, so decks of 5–30 cards), played to the end
by the data policy: the tuned greedy `search.playout` without `--policy`, else one-step greedy on that model
(`learned.playout`, ε = `--eps`). Every state after a play or a turn end is kept with the game's final score;
the model learns (final − score) / M_left. Then `--check` seeds × every matched stage (unperturbed) are played
by the tuned greedy and by greedy on the new model, paired, and the mean ratio printed: whether the model
is a better rollout policy. Iterating (`--policy` the last model) is policy iteration.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import multiprocessing as mp
import os
import random
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import learned, search, sim  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402
from gk.exam.stage import build, catalogue  # noqa: E402


def load_stages(data: Path, pattern: str) -> dict[str, dict]:
    out = {}
    for p in sorted((data / "road" / "stages").glob("*.json")):
        if fnmatch.fnmatch(p.stem, pattern):
            out[p.stem] = ensure_compiled(json.loads(p.read_text()))
    return out


_POOLS: dict[str, list[str]] = {}


def card_pool(plan: str) -> list[str]:
    """Cards a deck of this plan could hold: the plan's and フリー, no trouble cards, fully parsed."""
    if plan not in _POOLS:
        lib, _ = catalogue()
        _POOLS[plan] = sorted(n for n, c in lib.items() if c.plan in (plan, "フリー") and c.card_type != "trouble"
                              and not c.unknown and c.rarity)
    return _POOLS[plan]


def perturb(cfg: dict, r: random.Random) -> dict:
    lib, _ = catalogue()
    deck = list(cfg["deck"])
    plans = [lib[n].plan for n in deck if n in lib and lib[n].plan not in ("", "フリー")]
    plan = max(set(plans), key=plans.count) if plans else "フリー"
    for _ in range(r.randint(0, min(3, len(deck) - 4))):
        deck.pop(r.randrange(len(deck)))
    pool = card_pool(plan)
    deck += [r.choice(pool) for _ in range(r.randint(0, 10))]
    return {**cfg, "deck": deck}


_MODEL: dict = {}


def _model(path: str | None):
    if path and path not in _MODEL:
        _MODEL[path] = learned.Model.load(path)
    return _MODEL.get(path) if path else None


def gen(job: tuple) -> tuple:
    """One self-play game: (dense rows, zone name lists, y, final)."""
    cfg, seed, policy, pert, eps, keep = job
    r = random.Random(f"pert:{seed}")
    if r.random() < pert:
        cfg = perturb(cfg, r)
    s, rng = build(cfg, seed)
    m = _model(policy)
    w = search.weights_for(s)
    states = []
    while not s.done:
        if s.turn_over:
            sim.end_turn(s, rng)
            if not s.done:
                states.append(s.copy())
            continue
        acts = sim.legal_actions(s)
        if len(acts) == 1 or (eps and rng.random() < eps):
            sim.apply(s, acts[0] if len(acts) == 1 else rng.choice(acts), rng)
        else:
            kids = []
            for a in acts:
                c = s.copy()
                sim.apply(c, a, rng)
                kids.append(c)
            vs = m.values(kids) if m else [search.value(c, w) for c in kids]
            s = kids[max(range(len(kids)), key=vs.__getitem__)]
        if not s.done:
            states.append(s.copy())
    final = float(s.score)
    pick = random.Random(f"keep:{seed}")
    states = [x for x in states if pick.random() < keep]
    rows = [learned.dense(x) for x in states]
    zs = [tuple([x.cards[i].name for i in z] for z in (x.deck, x.hand, x.discard + x.held)) for x in states]
    ys = [(final - x.score) / learned.m_left(x) for x in states]
    return rows, zs, ys, final


def play_check(job: tuple) -> tuple:
    cfg, seed, policy = job
    s, rng = build(cfg, seed)
    if policy:
        return learned.playout(s, rng, _model(policy))
    return float(search.playout(s, rng, search.weights_for(s)))


def adam_train(model: learned.Model, X: np.ndarray, Z: tuple, Y: np.ndarray, epochs: int, lr: float = 2e-3,
               batch: int = 512, l2: float = 1e-5, val: float = 0.05, seed: int = 0,
               log=lambda m: print(m, flush=True), groups: np.ndarray | None = None) -> dict:
    """Adam on the MSE of the standardised target. With `groups` (a group id per sample, each group's
    samples contiguous: one decision's actions), the loss is on group-centred outputs and targets, so the
    model learns only the differences between sibling actions (advantages), not the state's level."""
    p = model.p
    p["mu"] = X.mean(0).astype(np.float32)
    p["sd"] = (X.std(0) + 1e-3).astype(np.float32)
    p["ymu"] = np.array([0.0 if groups is not None else Y.mean()], np.float32)
    p["ysd"] = np.array([Y.std() + 1e-6], np.float32)
    y = (Y - p["ymu"][0]) / p["ysd"][0]
    n = len(Y)
    r = np.random.default_rng(seed)
    if groups is not None:
        gs = np.concatenate([[0], np.nonzero(np.diff(groups))[0] + 1, [n]])
        spans = [np.arange(gs[k], gs[k + 1]) for k in range(len(gs) - 1)]
        go = r.permutation(len(spans))
        nvg = int(len(spans) * val)
        vi = np.concatenate([spans[k] for k in go[:nvg]])
        tspans = [spans[k] for k in go[nvg:]]
        ti = np.concatenate(tspans)
        nv = len(vi)
    else:
        order = r.permutation(n)
        nv = int(n * val)
        vi, ti = order[:nv], order[nv:]

    def centre(b, v):
        if groups is None:
            return v
        _, inv = np.unique(groups[b], return_inverse=True)
        m = np.bincount(inv, v) / np.bincount(inv)
        return v - m[inv]
    keys = ["emb", "w1", "b1", "w2", "b2", "w3", "b3"]
    mom = {k: np.zeros_like(p[k]) for k in keys}
    vel = {k: np.zeros_like(p[k]) for k in keys}
    t = 0
    d = p["emb"].shape[1]
    # all samples' card ids in one flat array (zone order deck, hand, discard), with per-sample offsets and
    # per-(sample, zone) counts, for segmented sums (np.add.at is far slower)
    cnt, flat = Z
    off = np.concatenate([[0], np.cumsum(cnt.sum(1))])

    def pooled(b):
        ii = np.concatenate([flat[off[j]:off[j + 1]] for j in b])
        c = cnt[b].reshape(-1)
        seg = np.nonzero(c)[0]
        starts = np.concatenate([[0], np.cumsum(c[seg])[:-1]])
        out = np.zeros((len(b) * 3, d), np.float32)
        if len(ii):
            out[seg] = np.add.reduceat(p["emb"][ii], starts)
        return out.reshape(len(b), 3 * d), (ii, np.repeat(np.arange(len(b) * 3), c))

    def fwd(b):
        xd = (X[b] - p["mu"]) / p["sd"]
        e, flat = pooled(b)
        h0 = np.concatenate([xd, e], 1)
        a1 = h0 @ p["w1"] + p["b1"]
        r1 = np.maximum(a1, 0)
        a2 = r1 @ p["w2"] + p["b2"]
        r2 = np.maximum(a2, 0)
        out = (r2 @ p["w3"] + p["b3"])[:, 0]
        return out, (h0, a1, r1, a2, r2, flat)

    def vloss():
        ls = []
        for k in range(0, nv, 4096):
            b = vi[k:k + 4096]
            out, _ = fwd(b)
            ls.append(((centre(b, out) - y[b]) ** 2).sum())
        return float(sum(ls) / max(1, nv))

    hist = []
    t_start = time.time()
    for ep in range(epochs):
        if groups is not None:
            perm = r.permutation(len(tspans))
            ti = np.concatenate([tspans[k] for k in perm])   # whole groups stay together; a batch edge
        else:                                                 # splits at most one, centred within the batch
            r.shuffle(ti)
        tl = 0.0
        for k in range(0, len(ti), batch):
            b = ti[k:k + batch]
            out, (h0, a1, r1, a2, r2, (ii, segof)) = fwd(b)
            oc = centre(b, out)
            g = centre(b, 2 * (oc - y[b]) / len(b))
            tl += float(((oc - y[b]) ** 2).sum())
            grads = {"w3": r2.T @ g[:, None], "b3": np.array([g.sum()], np.float32)}
            g2 = (g[:, None] @ p["w3"].T) * (a2 > 0)
            grads["w2"], grads["b2"] = r1.T @ g2, g2.sum(0)
            g1 = (g2 @ p["w2"].T) * (a1 > 0)
            grads["w1"], grads["b1"] = h0.T @ g1, g1.sum(0)
            gh0 = g1 @ p["w1"].T
            ge = gh0[:, X.shape[1]:].reshape(len(b) * 3, d)
            gemb = np.zeros_like(p["emb"])
            if len(ii):
                order = np.argsort(ii, kind="stable")
                si = ii[order]
                us = np.concatenate([[0], np.nonzero(np.diff(si))[0] + 1])
                gemb[si[us]] = np.add.reduceat(ge[segof[order]], us)
            grads["emb"] = gemb
            t += 1
            if t % 500 == 0:
                log(f"  step {t}, {time.time() - t_start:.0f}s")
            for kk in keys:
                gk = grads[kk].astype(np.float32) + (l2 * p[kk] if kk.startswith("w") or kk == "emb" else 0)
                mom[kk] = 0.9 * mom[kk] + 0.1 * gk
                vel[kk] = 0.999 * vel[kk] + 0.001 * gk * gk
                mh = mom[kk] / (1 - 0.9 ** t)
                vh = vel[kk] / (1 - 0.999 ** t)
                p[kk] -= (lr * mh / (np.sqrt(vh) + 1e-8)).astype(np.float32)
        lr *= 0.85
        v = vloss()
        hist.append(v)
        log(f"epoch {ep + 1} ({time.time() - t_start:.0f}s): train {tl / len(ti):.4f}  val {v:.4f} (standardised MSE; R² ≈ {1 - v:.3f})")
    return {"val_mse": hist[-1] if hist else None, "n": n}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--policy", help="model the data games are played by (default: the tuned greedy)")
    ap.add_argument("--games", type=int, default=20000)
    ap.add_argument("--seed0", type=int, default=100000)
    ap.add_argument("--stages", default="*")
    ap.add_argument("--perturb", type=float, default=0.6)
    ap.add_argument("--eps", type=float, default=0.03)
    ap.add_argument("--keep", type=float, default=0.5, help="share of each game's states kept")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--dim", type=int, default=16)
    ap.add_argument("--check", type=int, default=8, help="seeds per stage for the greedy-vs-model check (0: none)")
    ap.add_argument("--data", type=Path)
    ap.add_argument("--save-data", type=Path, help="keep the generated states (npz) to train again without replaying")
    ap.add_argument("--load-data", type=Path, nargs="+", help="train on saved states (several files are pooled)")
    a = ap.parse_args()
    from gk.config import CONFIG
    stages = load_stages(a.data or CONFIG.data, a.stages)
    keys = sorted(stages)
    lib, _ = catalogue()
    gen_s = 0.0
    if a.load_data:
        parts = [np.load(f, allow_pickle=False) for f in a.load_data]
        names = sorted(set(lib) | {str(x) for z in parts for x in z["names"]})
        vocab = learned.Vocab(names)
        X = np.concatenate([z["X"] for z in parts])
        Y = np.concatenate([z["Y"] for z in parts])
        cnt = np.concatenate([z["cnt"] for z in parts])
        flat = np.concatenate([np.array([vocab.idx(str(x)) for x in z["names"]], np.int64)[z["flat"]] for z in parts])
        Z = (cnt, flat)
        print(f"loaded {len(Y)} states from {len(parts)} files", flush=True)
    else:
        jobs = [(stages[keys[i % len(keys)]], a.seed0 + i, a.policy, a.perturb, a.eps if a.policy else 0.0, a.keep)
                for i in range(a.games)]
        t0 = time.time()
        rows, zs, ys = [], [], []
        with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
            for k, (r, z, y, f) in enumerate(pool.map(gen, jobs, chunksize=16), 1):
                rows += r
                zs += z
                ys += y
                if k % max(1, a.games // 5) == 0:
                    print(f"{k}/{a.games} games, {len(ys)} states, {time.time() - t0:.0f}s", flush=True)
        gen_s = time.time() - t0
        names = sorted(set(lib) | {n for z in zs for zone in z for n in zone})
        vocab = learned.Vocab(names)
        X = np.array(rows, np.float32)
        Zl = [tuple([vocab.idx(n) for n in zone] for zone in z) for z in zs]
        Z = (np.array([[len(ids) for ids in zz] for zz in Zl], np.int64),
             np.array([i for zz in Zl for ids in zz for i in ids], np.int64))
        Y = np.array(ys, np.float32)
        print(f"data: {len(Y)} states from {a.games} games in {gen_s:.0f}s ({a.jobs} jobs); features {X.shape[1]}")
        if a.save_data:
            np.savez(a.save_data, X=X, Y=Y, cnt=Z[0], flat=Z[1], names=np.array(vocab.names))
    m = learned.Model.init(vocab, X.shape[1], d=a.dim)
    t1 = time.time()
    info = adam_train(m, X, Z, Y, a.epochs)
    print(f"train: {time.time() - t1:.0f}s")
    m.save(a.out)
    print(f"saved {a.out}")
    if a.check:
        ck = [(stages[k], 50000 + i, pol) for k in keys for i in range(a.check) for pol in (None, str(a.out))]
        with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
            res = list(pool.map(play_check, ck, chunksize=4))
        ratios = []
        for j, k in enumerate(keys):
            g = res[j * a.check * 2:(j + 1) * a.check * 2]
            base, mine = statistics.mean(g[0::2]), statistics.mean(g[1::2])
            ratios.append(mine / base)
            print(f"  {k:16s} greedy {base:9.0f}  model {mine:9.0f}  ×{mine / base:.3f}")
        print(f"check: model greedy / tuned greedy, mean ratio {statistics.mean(ratios):.3f} over {len(keys)} stages")
        info["check"] = statistics.mean(ratios)
    info["gen_s"] = gen_s
    print(json.dumps(info))


if __name__ == "__main__":
    main()
