#!/usr/bin/env python3
"""What a short hand read costs: paired games where the solver sees only some of the hand.

    server/.venv/bin/python tools/exam/blind.py --stages '*-19' [--hand 3] [--seeds 12] [--budget 1] [--jobs 4]

Each game is `stage.build(config, seed)` played to the end as in bench.py, once with the solver seeing the
whole hand and once seeing at most `--hand` cards of it (a random subset; the rest go back into its draw
pile, as the road mirror's `sync_hand` leaves unread cards in the deck). The play is checked legal on the
real state. Prints the mean final per view and the paired difference ± its standard error. The road
agent's hand read gave 2–3 cards where the game held 4–5 (stage 19); this measures what that costs.
GK_DATA picks the data directory.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import random
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import search, sim  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402
from gk.exam.stage import build  # noqa: E402


def play(job: tuple) -> tuple:
    key, config, seed, hand, budget = job
    s, rng = build(config, seed)
    hidden = random.Random(f"hide:{seed}")
    k = 0
    while not s.done:
        acts = sim.legal_actions(s)
        a = acts[0]
        if len(acts) > 1:
            v = s.copy()
            if hand and len(v.hand) > hand:
                keep = hidden.sample(v.hand, hand)
                v.deck += [x for x in v.hand if x not in keep]
                v.hand = [x for x in v.hand if x in keep]
            hidden.shuffle(v.deck)
            got = search.choose(v, budget, random.Random(f"{hand}:{seed}:{k}"), workers=1)
            if got in acts or (got in s.hand and sim.playable(s, got)):
                a = got
            k += 1
        sim.step(s, a, rng)
    return key, seed, hand, s.score


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--stages", default="*")
    ap.add_argument("--hand", type=int, default=3)
    ap.add_argument("--seeds", type=int, default=12)
    ap.add_argument("--budget", type=float, default=1.0)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    os.environ.setdefault("GK_DATA", a.data)
    stages = {p.stem: ensure_compiled(json.loads(p.read_text()))
              for p in sorted((Path(a.data) / "road" / "stages").glob("*.json")) if fnmatch.fnmatch(p.stem, a.stages)}
    jobs = [(k, c, sd, h, a.budget) for k, c in stages.items() for sd in range(a.seeds) for h in (0, a.hand)]
    res = {}
    with ProcessPoolExecutor(a.jobs) as ex:
        for key, seed, hand, score in ex.map(play, jobs):
            res[(key, seed, hand)] = score
    for key in stages:
        full = [res[(key, sd, 0)] for sd in range(a.seeds)]
        part = [res[(key, sd, a.hand)] for sd in range(a.seeds)]
        d = [p - f for p, f in zip(part, full)]
        se = statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0
        print(f"{key:16s} whole hand {statistics.mean(full):8.0f}  ≤{a.hand} cards {statistics.mean(part):8.0f}  "
              f"Δ {statistics.mean(d):+8.0f} ± {se:6.0f}")


if __name__ == "__main__":
    main()
