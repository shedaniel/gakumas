#!/usr/bin/env python3
"""Play simulated exams and compare policies (random, greedy, Monte-Carlo search).

    server/.venv/bin/python tools/exam/play.py [--plan センス] [--games 6] [--budget 0.2] [--turns 12]
        [--mult 10] [--stamina 30] [--deck "name,name,…"] [--verbose]

Without --deck each game draws a random 14-card deck of the plan's base cards. GK_DATA / GK_ZUKAN pick
the P図鑑 catalogue.
"""
import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam.effects import load_cards  # noqa: E402
from gk.exam.search import choose, greedy  # noqa: E402
from gk.exam.sim import REST, legal_actions, new_state, step  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", default="センス")
    ap.add_argument("--games", type=int, default=6)
    ap.add_argument("--budget", type=float, default=0.2)
    ap.add_argument("--turns", type=int, default=12)
    ap.add_argument("--mult", type=float, default=10.0)
    ap.add_argument("--stamina", type=int, default=30)
    ap.add_argument("--deck")
    ap.add_argument("--policies", default="random,greedy,mc")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    lib = load_cards()
    pool = [n for n, c in lib.items() if c.plan == a.plan and c.card_type != "trouble" and not c.upgraded]
    for pol in a.policies.split(","):
        total, t0 = 0, time.time()
        for g in range(a.games):
            names = a.deck.split(",") if a.deck else random.Random(g).sample(pool, 14)
            rng = random.Random(1000 + g)
            s = new_state([lib[n] for n in names], [a.mult] * a.turns, a.stamina, rng, lib=lib)
            while not s.done:
                if pol == "random":
                    act = rng.choice(legal_actions(s))
                elif pol == "greedy":
                    act = greedy(s, rng)
                else:
                    act = choose(s, budget=a.budget, rng=random.Random(g))
                if a.verbose and pol == "mc":
                    print(" ", s.summary(), "→", "REST" if act == REST else s.cards[act].name)
                step(s, act, rng)
            total += s.score
        print(f"{a.plan} {pol:7s} mean score {total / a.games:9.1f}  ({time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
