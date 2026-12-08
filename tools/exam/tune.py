#!/usr/bin/env python3
"""Fit the rollout policy's value weights (search.WEIGHTS) by self-play on saved stage configs.

    server/.venv/bin/python tools/exam/tune.py [--stages GLOB] [--seeds 40] [--rounds 4] [--jobs N]
        [--start PLAN] [--eps 0]

The objective is the mean, over stages, of the one-step greedy policy's mean final score (search.playout
with those weights, whole games from turn 1, seeds 10000…) divided by the starting weights' mean. A
coordinate search tries each weight ×step and ÷step (horizons ±1) and keeps a change that helps; the step
shrinks every round. Then it checks the result on other seeds (20000…) and prints a WEIGHTS entry to paste
into server/gk/exam/search.py. Every candidate plays the same seeds, so comparisons are paired.
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench import load_stages  # noqa: E402
from gk.exam import search  # noqa: E402
from gk.exam.stage import build  # noqa: E402

STAGES: dict[str, dict] = {}
HORIZONS = ("focus_h", "mot_h")
FIXED = ("timed",)
# a weight at 0 starts from this value (its sign is the direction tried first), then scales like the rest
INIT = {"good_focus": 0.3, "boost": 0.5, "low": -2.0, "perfect_good": 0.5}


def game(job: tuple) -> tuple[str, int]:
    key, seed, w, eps, depth = job
    s, rng = build(STAGES[key], seed)
    return key, search.playout(s, rng, w, eps, depth=depth)


def scores(pool, w: dict, seeds: range, eps: float, depth: int = 1) -> dict[str, float]:
    out: dict[str, list[int]] = {}
    for k, v in pool.map(game, [(k, sd, w, eps, depth) for k in STAGES for sd in seeds], chunksize=4):
        out.setdefault(k, []).append(v)
    return {k: statistics.mean(v) for k, v in out.items()}


def ratio(sc: dict[str, float], ref: dict[str, float]) -> float:
    return statistics.mean(sc[k] / ref[k] for k in ref)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="*")
    ap.add_argument("--seeds", type=int, default=40)
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--step", type=float, default=1.6)
    ap.add_argument("--eps", type=float, default=0.0)
    ap.add_argument("--depth", type=int, default=1, help="search.playout lookahead depth")
    ap.add_argument("--start", default="", help="the WEIGHTS entry to start from")
    ap.add_argument("--set", default="", help="weights to set before starting, k=v,… (e.g. timed=1)")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--data", type=Path)
    a = ap.parse_args()
    from gk.config import CONFIG
    STAGES.update(load_stages(a.data or CONFIG.data, a.stages))
    w = {**{k: 0.0 for k in INIT}, **search.WEIGHTS.get(a.start, search.WEIGHTS[""])}
    w.update({k: float(v) for k, v in (x.split("=") for x in a.set.split(",") if x)})
    train, test = range(10000, 10000 + a.seeds), range(20000, 20000 + a.seeds)
    with mp.get_context("fork").Pool(a.jobs) as pool:
        ref = scores(pool, w, train, a.eps, a.depth)
        best = 1.0
        step = a.step
        for rnd in range(a.rounds):
            for k in [k for k in w if k not in FIXED]:
                if k in HORIZONS:
                    cands = (w[k] + 1, max(1, w[k] - 1))
                elif not w[k]:
                    cands = (INIT.get(k, 0.1), -INIT.get(k, 0.1))
                else:
                    cands = (w[k] * step, w[k] / step, 0.0) if k in INIT else (w[k] * step, w[k] / step)
                for cand in cands:
                    t = dict(w, **{k: round(cand, 4)})
                    r = ratio(scores(pool, t, train, a.eps, a.depth), ref)
                    if r > best + 0.002:
                        best, w = r, t
                        print(f"round {rnd} {k} = {t[k]}: {r:.4f}", flush=True)
                        break
            step = 1 + (step - 1) / 2
        start = dict(search.WEIGHTS.get(a.start, search.WEIGHTS[""]))
        held = ratio(scores(pool, w, test, a.eps, a.depth), scores(pool, start, test, a.eps, a.depth))
    print(f"train ratio {best:.4f}, held-out seeds ratio {held:.4f}")
    print(repr(w))


if __name__ == "__main__":
    main()
