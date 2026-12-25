"""Check parity, count every Produce start, and regrade the alternative 512-rollout final."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import statistics

from agitato_order_results import grade, rows
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_rerolls import interval
from produce_deck_review import DATA


def outcome(r, alternate=None):
    if alternate is None:
        return r["eval_score"], r["failed_week"], r["final_rank"], r["final_score"]
    value = grade(r, alternate)
    return value, 18 if alternate["rank"] > 3 else None, alternate["rank"], alternate["score"]


def summarize(series):
    n = len(series)
    totals = {
        "starts": n,
        "mean_evaluation": round(statistics.mean(v[0] for v in series), 2),
        "mean_score_reached": round(statistics.mean(v[3] for v in series if v[1] != 10)),
        "outcomes": dict(Counter(f"W{x[1]}" if x[1] else "pass" for x in series)),
        "final_placement": dict(Counter(x[2] for x in series if x[1] != 10)),
    }
    for target in (18000, 20000, 23000):
        success = sum(v[0] >= target and v[1] is None for v in series)
        totals[str(target)] = dict(count=success, percent=round(100*success/n, 2),
                                   wilson_95=interval(success, n))
    return totals


def compare(a, b):
    rng = random.Random(12300901)
    n = len(a)
    def ci(sample):
        draws = sorted(sum(rng.choices(sample, k=n))/n for _ in range(10000))
        return [round(draws[k], 2) for k in (250, 9749)]

    changes = [float(y[0]-x[0]) for x, y in zip(a, b, strict=True)]
    result = {"mean_evaluation_change": round(statistics.mean(changes), 2),
              "paired_95": ci(changes), "median_change": statistics.median(changes),
              "higher": sum(v > 0 for v in changes), "lower": sum(v < 0 for v in changes)}
    for target in (18000, 20000, 23000):
        gains = [100 * (int(y[1] is None and y[0] >= target) - int(x[1] is None and x[0] >= target))
                 for x, y in zip(a, b, strict=True)]
        result[str(target)] = dict(gained=gains.count(100), lost=gains.count(-100),
                                   difference_pp=round(statistics.mean(gains), 2),
                                   paired_95_pp=ci(gains) if any(gains) else None)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    archive = DATA / "produce/reviews/20261212-agitato-redraws"
    sets = {}
    combined = []
    for label, seed, count in [("pilot", 12200000, 32), ("replication", 12210000, 64)]:
        controls = {a["seed"]: (a, b) for a, b in rows(archive/f"{label}.jsonl")}
        pairs = sorted(rows(args.path/f"{label}.jsonl"), key=lambda x: x[0]["seed"])
        assert [r["seed"] for r, in pairs] == list(range(seed, seed+count))
        data = []
        for r, in pairs:
            zero, full = controls[r["seed"]]
            ex = r["exams"]
            # A failed midterm is counted in both arms and has no final to rerun.
            if r["failed_week"] == 10:
                assert r == full
                data.append((outcome(zero), outcome(full), outcome(full)))
                continue
            assert [x["kind"] for x in ex] == ["midterm", "final", "final"]
            assert dict(r, exams=ex[:2]) == full, r["seed"]
            for key in ("deck", "drinks", "stats", "stamina", "mults", "turn_types",
                        "rivals", "rival_mult", "pass_line"):
                assert ex[1][key] == ex[2][key], (r["seed"], key)
            assert grade(r, ex[1]) == full["eval_score"]
            data.append((outcome(zero), outcome(full), outcome(r, ex[2])))
        sets[label] = data
        combined.extend(data)

    sets["combined"] = combined
    results = {}
    for label, data in sets.items():
        old, a, b = map(list, zip(*data, strict=True))
        results[label] = {"0/128": summarize(old), "5/128": summarize(a), "5/512": summarize(b),
                          "128_to_512_with_redraw": compare(a, b), "joint_change": compare(old, b)}
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
