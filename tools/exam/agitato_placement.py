"""Offline paired final policies, including expected placement, stat bonuses and SS+ probability."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from functools import lru_cache
import json
import math
from pathlib import Path
from statistics import mean, stdev
import subprocess
import time

from agitato_search import capture, initial, run
from produce_deck_review import ROOT
from gk.exam import produce_master

TARGET = 18_000


def grade(score, rank):
    """Rust oracle. Rental +37 occurs only after the exam. All decks have at least 15 cards."""
    obs = dict(pre_final_stats=[1361, 928, 2459], midterm=dict(score=74393, rank=1),
               final_exam=dict(score=score, rank=rank), evaluation=15893)
    return json.loads(subprocess.check_output([ROOT / "target/debug/examples/grade_observation"],
                                              input=json.dumps(obs), text=True))["estimated_post_final"]


def score_component(score):
    # Use the grader's floating-point floor including its exact segment boundaries.
    if score <= 300000:
        return .015*score
    if score <= 500000:
        return .010*score + 1500
    if score <= 600000:
        return .008*score + 2500
    return min(.001*score + 6700, 8700)


def raw_score(utility):
    """A final sample is score-curve value + constant bonus. No HP or drink component."""
    q = utility - 1700
    if not 0 <= q <= 8700:
        raise ValueError("expected a Legend final utility sample")
    if q <= 4500:
        return round(q/.015)
    if q <= 6500:
        return round((q-1500)/.01)
    if q <= 7300:
        return round((q-2500)/.008)
    return round((q-6700)/.001)


class Forecast:
    def __init__(self, spec, factor):
        if spec.kind != "final" or not spec.rivals or not factor:
            raise ValueError("no final rival forecast")
        self.factor = factor
        self.rivals = [(r["min"], r["max"]) for r in spec.rivals]
        self.base = [grade(0, rank)["total"] for rank in range(1, 5)]
        for score in (175135, 272133, 272134, 300001, 500001, 600001, 1078000):
            assert raw_score(score_component(score)+1700) == score
            assert grade(score, 2)["total"] == self.base[1] + math.floor(score_component(score))

    def probabilities(self, score):
        # Rust rank_against_rivals draws integer scores inclusively, rounds half up after scaling,
        # and counts strictly larger values. Bucket 3 collects fourth and worse.
        above = math.ceil((score+.5)/self.factor)
        p1, p2, p3 = 1., 0., 0.
        for lo, hi in self.rivals:
            beat = max(0, min(1, (hi - above + 1)/(hi-lo+1)))
            p1, p2, p3 = p1*(1-beat), p2*(1-beat)+p1*beat, p3*(1-beat)+p2*beat
        return p1, p2, p3, max(0., 1-p1-p2-p3)

    @lru_cache(maxsize=65536)
    def utility(self, score):
        points = math.floor(score_component(score))
        probs = self.probabilities(score)
        expected = sum(p*(b+points) for p, b in zip(probs, self.base, strict=True))
        success = sum(p for p, b in zip(probs, self.base, strict=True) if b+points >= TARGET)
        return success, expected


def rerank(forecast, policy, counters):
    """Rerank the evaluated legal actions on their existing samples, never looking at the actual field."""
    def select(ranked, baseline, forced):
        if len(ranked) < 2:
            return baseline, forced
        rows = []
        for action in ranked:
            options = [(keys, vals) for (a, keys), vals in ranked.vsamples.items() if a == action]
            if not options:
                options = [(ranked.choices.get(action, ()), ranked.samples.get(action))]
            for keys, vals in options:
                if not vals:
                    return baseline, forced
                outcomes = [forecast.utility(raw_score(v)) for v in vals]
                expected = sum(v[1] for v in outcomes)/len(vals)
                hits = sum(v[0] for v in outcomes)/len(vals)
                value = (round(hits, 12), expected) if policy == "ssplus" else (expected,)
                rows.append((value, action, keys))
        counters["choices"] += 1
        _, action, keys = max(rows, key=lambda row: (row[0], row[1] == baseline and row[2] == forced))
        counters["switched"] += int(action != baseline or keys != forced)
        return action, keys
    return select


def metrics(score, field, model):
    # Actual opponent scores enter here, after action selection is complete. Ties lose conservatively.
    rank = 1+sum(r >= score for r in field)
    grades = [b + math.floor(score_component(score)) for b in model.base]
    actual = grades[min(rank, 4)-1]
    probs = model.probabilities(score)
    return {
        "fixed": [int(actual >= TARGET), actual, int(rank>3), int(actual >= 20000)],
        "forecast": [sum(p for p,v in zip(probs, grades) if v >= TARGET), model.utility(score)[1],
                     probs[-1], sum(p for p,v in zip(probs, grades) if v >= 20000)],
    }


def report(rows):
    for deck in ("observed", "swap"):
        for field in ("fixed", "forecast"):
            print(deck, field, "SS+ %, paired pp (95% CI), mean grade (paired delta), p10 grade, fail %, SSS %")
            baseline = [r[deck]["live"][field] for r in rows]
            for policy in ("live", "placement", "ssplus"):
                values = [r[deck][policy][field] for r in rows]
                pairs = [100*(v[0]-b[0]) for v,b in zip(values, baseline, strict=True)]
                delta = mean(pairs)
                interval = 1.96*stdev(pairs)/math.sqrt(len(pairs))
                print(policy, round(100*mean(v[0] for v in values), 2),
                      round(delta, 2), (round(delta-interval, 2), round(delta+interval, 2)),
                      round(mean(v[1] for v in values)), round(mean(v[1]-b[1] for v,b in zip(values, baseline))),
                      round(sorted(v[1] for v in values)[len(values)//10]), round(100*mean(v[2] for v in values),2),
                      round(100*mean(v[3] for v in values),2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=40)
    parser.add_argument("--seed", type=int, default=12318000)
    parser.add_argument("--rollouts", type=int, default=128)
    parser.add_argument("--seconds", type=int, default=230)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.pairs < 2 or args.rollouts < 1:
        parser.error("need at least two pairs and a positive rollout limit")
    stage = capture()
    field = stage["rivals_seen"][-1]["rivals"]
    assert field == [387596, 256693, 143025, 121901]
    model = Forecast(produce_master.exam_spec("final", idol=stage["idol"]), 2.25)
    assert metrics(175135, field, model)["fixed"][1] == 15893
    decks = {"observed": stage["deck"], "swap": list(stage["deck"])}
    decks["swap"][decks["swap"].index("バズワード")] = "静かな意志"
    rows = []
    start = time.monotonic()
    with args.output.open("x") if args.output else nullcontext() as out:
        for seed in range(args.seed, args.seed + args.pairs):
            row = dict(seed=seed)
            for label, deck in decks.items():
                state = initial(dict(stage, deck=deck), seed)
                result = row[label] = {}
                for policy in ("live", "placement", "ssplus"):
                    counts = dict(choices=0, switched=0)
                    choose = None if policy == "live" else rerank(model, policy, counts)
                    score = run(state, seed ^ 0xAD170, args.rollouts, True, chooser=choose)["score"]
                    result[policy] = dict(score=score, **metrics(score, field, model), **counts)
            if out:
                print(json.dumps(row), file=out, flush=True)
            rows.append(row)
            if len(rows) >= 2 and time.monotonic()-start >= args.seconds:
                break
    print("seeds", args.seed, "pairs", len(rows), "seconds", round(time.monotonic()-start, 2))
    report(rows)


if __name__ == "__main__":
    main()
