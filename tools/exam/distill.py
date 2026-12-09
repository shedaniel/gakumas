#!/usr/bin/env python3
"""Distil search advantages into a fast move-ranking model (gk.exam.learned, `qmode`): research prototype.

    server/.venv/bin/python tools/exam/distill.py --out q1.npz [--games 1500] [--worlds 16] [--sample 0.2]
        [--stages GLOB] [--perturb 0.5] [--jobs 3] [--epochs 20] [--save-data d.npz] [--load-data d.npz ...]

Games are played on saved stages (decks perturbed with probability `--perturb`, as learn_value.py). At a
share `--sample` of the decisions with more than one legal action, every action gets its paired Q: the
mean final of `--worlds` tuned-greedy rollouts (or greedy on `--rollout`, a previous round's model), each world (pile shuffle and seed) shared by all actions,
as `race` does. The game then follows the best action. Each action's state after the play (in a scratch
world) is a sample, with target (Q − mean Q of the decision) / M_left; the model is trained on group-
centred outputs (learn_value.adam_train with groups), so it learns only which play is better. Greedy on it
(learned.playout) is then checked against the tuned greedy, paired, on every matched stage.
"""
from __future__ import annotations

import argparse
import json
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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gk.exam import learned, search, sim  # noqa: E402
from gk.exam.stage import build, catalogue  # noqa: E402
from learn_value import adam_train, load_stages, perturb, play_check  # noqa: E402


_ROLL: dict = {}


def paired_q(s: sim.State, acts: list[int], worlds: int, seed: int, rollout: str | None = None) -> list[float]:
    w = search.weights_for(s)
    m = None
    if rollout:
        m = _ROLL.get(rollout) or _ROLL.setdefault(rollout, learned.Model.load(rollout))
    tot = [0.0] * len(acts)
    for k in range(worlds):
        ws = hash((seed, k)) & (2 ** 63 - 1)
        for j, a in enumerate(acts):
            r = random.Random(ws)
            c = s.copy()
            r.shuffle(c.deck)
            sim.apply(c, a, r)
            tot[j] += learned.playout(c, r, m) if m else search.playout(c, r, w)
    return [x / worlds for x in tot]


def gen(job: tuple) -> list:
    cfg, seed, worlds, sample, pert, rollout = job
    r = random.Random(f"pert:{seed}")
    if r.random() < pert:
        cfg = perturb(cfg, r)
    s, rng = build(cfg, seed)
    w = search.weights_for(s)
    pick = random.Random(f"sample:{seed}")
    out = []
    k = 0
    while not s.done:
        if s.turn_over:
            sim.end_turn(s, rng)
            continue
        acts = sim.legal_actions(s)
        if len(acts) > 1 and pick.random() < sample:
            q = paired_q(s, acts, worlds, seed * 1000 + k, rollout)
            k += 1
            mq = sum(q) / len(q)
            ml = learned.m_left(s)
            rows = []
            for a, qa in zip(acts, q):
                c = s.copy()
                sim.apply(c, a, random.Random(0))
                rows.append((learned.dense(c), [[c.cards[i].name for i in z] for z in (c.deck, c.hand, c.discard + c.held)],
                             (qa - mq) / ml))
            out.append(rows)
            a = acts[max(range(len(acts)), key=q.__getitem__)]
            sim.apply(s, a, rng)
        elif len(acts) == 1:
            sim.apply(s, acts[0], rng)
        else:
            best, bv = None, None
            for a in acts:
                c = s.copy()
                sim.apply(c, a, rng)
                v = search.value(c, w)
                if bv is None or v > bv:
                    best, bv = c, v
            s = best
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--games", type=int, default=1500)
    ap.add_argument("--seed0", type=int, default=300000)
    ap.add_argument("--worlds", type=int, default=16)
    ap.add_argument("--sample", type=float, default=0.2)
    ap.add_argument("--stages", default="*")
    ap.add_argument("--perturb", type=float, default=0.5)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 4))
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--dim", type=int, default=16)
    ap.add_argument("--check", type=int, default=8)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--rollout", help="a distilled model whose greedy plays the Q rollouts (the next round of "
                    "expert iteration); default the tuned greedy")
    ap.add_argument("--save-data", type=Path)
    ap.add_argument("--load-data", type=Path, nargs="+")
    a = ap.parse_args()
    from gk.config import CONFIG
    stages = load_stages(a.data or CONFIG.data, a.stages)
    keys = sorted(stages)
    lib, _ = catalogue()
    if a.load_data:
        dec = [d for f in a.load_data for d in json.loads(f.read_text())]
    else:
        jobs = [(stages[keys[i % len(keys)]], a.seed0 + i, a.worlds, a.sample, a.perturb, a.rollout)
                for i in range(a.games)]
        t0 = time.time()
        dec = []
        with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
            for k, d in enumerate(pool.map(gen, jobs, chunksize=2), 1):
                dec += d
                if k % max(1, a.games // 10) == 0:
                    print(f"{k}/{a.games} games, {len(dec)} decisions, {time.time() - t0:.0f}s", flush=True)
        if a.save_data:
            a.save_data.write_text(json.dumps(dec, ensure_ascii=False))
    names = sorted(set(lib) | {n for d in dec for row in d for z in row[1] for n in z})
    vocab = learned.Vocab(names)
    X = np.array([row[0] for d in dec for row in d], np.float32)
    Y = np.array([row[2] for d in dec for row in d], np.float32)
    G = np.array([g for g, d in enumerate(dec) for _ in d], np.int64)
    zl = [[[vocab.idx(n) for n in z] for z in row[1]] for d in dec for row in d]
    Z = (np.array([[len(z) for z in zz] for zz in zl], np.int64), np.array([i for zz in zl for z in zz for i in z], np.int64))
    print(f"data: {len(dec)} decisions, {len(Y)} actions", flush=True)
    m = learned.Model.init(vocab, X.shape[1], d=a.dim)
    info = adam_train(m, X, Z, Y, a.epochs, groups=G)
    m.p["qmode"] = np.array([1], np.int8)
    m.save(a.out)
    print(f"saved {a.out}")
    # top-1 agreement with the paired Q on the validation-free whole set (a training-fit check)
    if a.check:
        ck = [(stages[k], 50000 + i, pol) for k in keys for i in range(a.check) for pol in (None, str(a.out))]
        with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
            res = list(pool.map(play_check, ck, chunksize=4))
        ratios = []
        for j, k in enumerate(keys):
            g = res[j * a.check * 2:(j + 1) * a.check * 2]
            base, mine = statistics.mean(g[0::2]), statistics.mean(g[1::2])
            ratios.append(mine / base)
            print(f"  {k:16s} greedy {base:9.0f}  distilled {mine:9.0f}  ×{mine / base:.3f}")
        print(f"check: distilled greedy / tuned greedy, mean ratio {statistics.mean(ratios):.3f} over {len(keys)} stages")
        info["check"] = statistics.mean(ratios)
    print(json.dumps(info))


if __name__ == "__main__":
    main()
