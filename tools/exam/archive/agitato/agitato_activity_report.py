"""Validate and summarize complete paired W11 activity forecasts. Offline reporting only."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from math import isclose, sqrt
from pathlib import Path
from statistics import mean, stdev


def summarize(reports):
    if not reports:
        raise ValueError("no activity reports")
    scores = defaultdict(dict)
    status = None
    state_source = None
    midterms = set()
    seconds = 0.
    for report in reports:
        snapshot = report["comparison"]
        if not snapshot or report["week"] != 11 or snapshot["status"]["week"] != 11:
            raise ValueError("expected a reached week 11")
        if status is not None and (status != snapshot["status"] or state_source != report["run_seed"]):
            raise ValueError("different starting states")
        status = snapshot["status"]
        state_source = report["run_seed"]
        seconds += report["seconds"]
        scenario, = snapshot["scenarios"]
        choices = scenario["ranked"]
        if (len(choices) != 3 or {a["venue"] for a in choices} != {"allowance","outing","rest"}
                or snapshot["aligned_choice"] != "outing"):
            raise ValueError("expected all three W11 actions and the outing baseline")
        seeds = set()
        for choice in choices:
            rows = choice["samples"]
            group = scores[choice["venue"]]
            ids = {r["seed"] for r in rows}
            if len(rows) != report["repeats"] or len(ids) != len(rows) or ids.intersection(group):
                raise ValueError("missing or duplicate future worlds")
            if seeds and ids != seeds:
                raise ValueError("unpaired futures")
            seeds = ids
            for row in rows:
                if "unresolved" in row["receipt"]:
                    raise ValueError("unresolved current activity, inspect the menu before comparing")
                group[row["seed"]] = row
                midterms.add((row["midterm_score"],row["midterm_rank"]))
        for choice in choices:
            values = [scores[choice["venue"]][seed]["grade"] for seed in sorted(seeds)]
            diffs = [v-scores["outing"][seed]["grade"] for v,seed in zip(values,sorted(seeds),strict=True)]
            for observed, expected in ((mean(values),choice["value"]), (mean(diffs),choice["delta"]),
                                       (stdev(diffs)/sqrt(len(diffs)),choice["paired_se"])):
                if not isclose(observed,expected,abs_tol=1e-8):
                    raise ValueError("paired summary mismatch")
    if len(midterms)!=1:
        raise ValueError("midterm changed after branching")
    print("W11", status["stamina"], "/", status["max_stamina"], "HP", status["p_points"], "P",
          "cards", status["deck_size"], "drinks", status["drinks_count"], "midterm", midterms.pop())
    n = len(scores["outing"])
    print(n, "paired futures including failures,", round(seconds,2), "seconds")
    for name,values in scores.items():
        print(name, "mean final points", round(mean(r["final_points"] for r in values.values()),1),
              "mean evaluation", round(mean(r["grade"] for r in values.values()),1),
              "passed", sum(r["passed"] for r in values.values()),
              "SS+", sum(r["grade"]>=18000 for r in values.values()))
    for x, y in (("rest","outing"), ("allowance","outing"), ("rest","allowance")):
        delta = [r["grade"] - scores[y][seed]["grade"] for seed,r in scores[x].items()]
        m, half = mean(delta), 1.96*stdev(delta)/sqrt(n)
        print(x, "vs", y, round(m), "approximate 95% interval", (round(m-half),round(m+half)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",nargs="*",type=Path,default=[Path(__file__).with_name("agitato_activity_trials.jsonl")])
    args = parser.parse_args()
    summarize([json.loads(line) for f in args.files for line in f.read_text().splitlines() if line.strip()])
