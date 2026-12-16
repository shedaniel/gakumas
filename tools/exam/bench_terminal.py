"""Replay a Wave 4 terminal comparison against the selected Rust extension."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import time


def verify(base, result):
    expected = base["ranked"]
    actual = result["ranked"]
    seeds = base["request"]["seeds"]
    choices = len(base["request"]["choices"])
    if sorted(row["index"] for row in expected) != list(range(choices)):
        raise ValueError("incomplete baseline")
    if result["best_index"] != base["best_index"] or [
        row["index"] for row in actual
    ] != [row["index"] for row in expected]:
        raise AssertionError("best_index or ranked order differs")
    errors = []
    for ref, row in zip(expected, actual, strict=True):
        index = ref["index"]
        if ref["passes"] != row["passes"]:
            errors.append((index, "passes", ref["passes"], row["passes"]))
        for seed, a, b in zip(seeds, ref["grades"], row["grades"], strict=True):
            if a != b:
                errors.append((index, seed, a, b))
    if errors:
        raise AssertionError(f"{len(errors)} mismatches, first 10 {errors[:10]}")
    return len(seeds) * choices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--race-choices", action="store_true")
    parser.add_argument("--effort", choices=("lossless", "high", "balanced", "semifast", "fast", "turbofast"), default="lossless")
    parser.add_argument("--value-model", type=Path)
    args = parser.parse_args()
    base = json.loads(args.baseline.read_text())
    request = base["request"]
    workers = base["workers"] if args.workers is None else args.workers
    if not 1 <= workers <= len(request["choices"]) * len(request["seeds"]):
        parser.error("workers must be between 1 and the job count")
    request["workers"] = workers
    if args.race_choices:
        request["race_choices"] = True
    if args.effort != "lossless":
        request["effort"] = args.effort
    if args.value_model is not None:
        request["value_model_path"] = str(args.value_model)
    spec = importlib.util.spec_from_file_location("gk_py", os.environ["GK_PY_SO"])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if hashlib.sha256(Path(base["model"]).read_bytes()).hexdigest() != base["model_sha256"]:
        raise ValueError("policy model differs from baseline")
    model = module.PyDistillModel.load(base["model"])
    start = time.perf_counter()
    cpu_start = time.process_time()
    result = module.produce_terminal(
        base["master"], base["rules"], json.dumps(request, ensure_ascii=False),
        json.dumps(base["setup"], ensure_ascii=False), model,
    )
    elapsed = time.perf_counter() - start
    cpu = time.process_time() - cpu_start
    total_possible = len(request["seeds"]) * len(request["choices"])
    seeds_eval = sum(row.get("seeds_evaluated", len(row["grades"])) for row in result["ranked"])
    true_means = {row["index"]: row["mean_grade"] for row in base["ranked"]}
    baseline_best_index = base["best_index"]
    tier_best_index = result["best_index"]
    baseline_best_mean = true_means[baseline_best_index]
    tier_pick_true_mean = true_means[tier_best_index]
    true_ev_regret = baseline_best_mean - tier_pick_true_mean
    if args.effort != "lossless":
        print(json.dumps(dict(
            baseline=args.baseline.name, workers=workers, effort=args.effort,
            race_choices=bool(args.race_choices),
            baseline_best_index=baseline_best_index,
            tier_best_index=tier_best_index,
            winner_match=(tier_best_index == baseline_best_index),
            baseline_best_mean=baseline_best_mean,
            tier_pick_true_mean=tier_pick_true_mean,
            true_ev_regret=true_ev_regret,
            stage1_survivors=result.get("stage1_survivors"),
            stage1_seconds=result.get("stage1_seconds"),
            stage2_seconds=result.get("stage2_seconds"),
            seeds_evaluated=seeds_eval,
            total_possible=total_possible,
            exam_rollouts_used=result.get("exam_rollouts_used"),
            elapsed_seconds=elapsed, cpu_seconds=cpu,
            baseline_workers=base["workers"], baseline_seconds=base["elapsed_seconds"],
            baseline_cpu_seconds=base["cpu_seconds"],
            speedup=base["elapsed_seconds"] / elapsed, cpu_speedup=base["cpu_seconds"] / cpu,
        )))
    elif args.race_choices:
        if result["best_index"] != base["best_index"]:
            raise AssertionError(
                f"race_choices best_index {result['best_index']} != baseline {base['best_index']}"
            )
        eliminated = [row["index"] for row in result["ranked"] if row.get("eliminated")]
        print(json.dumps(dict(
            baseline=args.baseline.name, workers=workers, effort="lossless", race_choices=True,
            best_index=result["best_index"],
            ranked_order=[row["index"] for row in result["ranked"]],
            total_possible=total_possible, seeds_evaluated=seeds_eval, eliminated=eliminated,
            exam_rollouts_used=result.get("exam_rollouts_used"),
            elapsed_seconds=elapsed, cpu_seconds=cpu,
            baseline_workers=base["workers"], baseline_seconds=base["elapsed_seconds"],
            baseline_cpu_seconds=base["cpu_seconds"],
            speedup=base["elapsed_seconds"] / elapsed, cpu_speedup=base["cpu_seconds"] / cpu,
        )))
    else:
        count = verify(base, result)
        print(json.dumps(dict(
            baseline=args.baseline.name, workers=workers, effort="lossless",
            grades=count, mismatches=0,
            exam_rollouts_used=result.get("exam_rollouts_used"),
            elapsed_seconds=elapsed, cpu_seconds=cpu,
            baseline_workers=base["workers"], baseline_seconds=base["elapsed_seconds"],
            baseline_cpu_seconds=base["cpu_seconds"],
            speedup=base["elapsed_seconds"] / elapsed, cpu_speedup=base["cpu_seconds"] / cpu,
        )))


if __name__ == "__main__":
    main()
