"""Offline Wave 76B experiment. Run from the repo root with a fresh output directory."""

import argparse
import json
import os
import statistics
import subprocess
from pathlib import Path

from loadout_crn import (
    base_sim_cmd,
    fmt_mean_se,
    is_final_pass,
    load_rows,
    rental_args,
    run_sim_batch,
    verify_inventory_digests,
)

SEKAI = "i_card-fktn-3-000"
GARAKUTA = "i_card-fktn-3-018"
RENTALS = ("0079", "0100", "0105", "0119", "0094", "0112", "0118", "0074")
RUNS = 64
# Trace directory, fresh seed, deals per pick, exam rollouts, lesson rollouts
BUDGETS = ((".", 76062000, 2, 24, 8), ("held", 76063000, 4, 64, 16))


def scores(path, seed, count):
    rows = load_rows(path, seed, count)
    passed = sum(is_final_pass(row) for row in rows)
    values = [row["eval_score"] for row in rows]
    print(path.stem, fmt_mean_se(values), f"Final {passed}/{count}", flush=True)
    return values


def report(out, seed):
    print(f"Matched seeds {seed}–{seed + RUNS - 1}")
    arms = {arm: scores(out / f"{arm}.jsonl", seed, RUNS)
            for arm in ("kotone_garakuta", "garakuta_76a", "hakusen", "rental_only", "searched")}
    for a, b in [
        ("hakusen", "kotone_garakuta"), ("searched", "kotone_garakuta"), ("searched", "hakusen"),
        ("rental_only", "hakusen"), ("searched", "rental_only"), ("rental_only", "garakuta_76a"),
        ("garakuta_76a", "kotone_garakuta"), ("hakusen", "garakuta_76a"), ("searched", "garakuta_76a"),
    ]:
        differences = [x - y for x, y in zip(arms[a], arms[b], strict=True)]
        print(a, "minus", b, fmt_mean_se(differences), "wins", sum(d > 0 for d in differences))


def garakuta_arms(data, out):
    """Recover both reference formations from the same archived search report."""
    saved = json.loads((data / "produce/loadout_kotone_garakuta.json").read_text())
    candidates = {row["idx"]: row for row in saved["candidates"]["memories"]}
    arms = {}
    for arm, indices in [("kotone_garakuta", (21, 64, 132, 147)), ("garakuta_76a", (64, 94, 132, 147))]:
        spec = {k: saved[k] for k in ("idol", "plan", "supports", "rental_support")}
        spec["memories"] = [candidates[i] for i in indices]
        arms[arm] = out / f"{arm}.json"
        arms[arm].write_text(json.dumps(spec, ensure_ascii=False))
    return arms


def experiment(out):
    data = Path(os.environ["GK_DATA"])
    sim = base_sim_cmd(Path("target/release/produce_sim"), data, Path("server/gk/exam/rules"), workers=8)
    hakusen = data / "produce/loadout_hakusen.json"

    def run(path, idol, loadout, seed, count, deals, *extra):
        run_sim_batch(sim, idol, loadout, path, seed, count, deals, extra)
        return scores(path, seed, count)

    # These row numbers identify fixtures only within the recorded December snapshot.
    verify_inventory_digests(data, [("memories", "c4501a68ae750118"), ("supports", "19a5f9d4cd1e52b3")])
    out.mkdir(parents=True, exist_ok=False)
    # The simulator reads the saved card and ability records directly, never by inventory row.
    screen = ("--exam-rollouts", "24", "--lesson-rollouts", "8")
    candidates = {r: run(out / f"rental-{r}.jsonl", SEKAI, hakusen, 76060000, 8, 1, *screen, *rental_args(r))
                  for r in RENTALS}
    rental = max(candidates, key=lambda r: statistics.mean(candidates[r]))
    winner = out / "search.json"
    # Score the winner independently below. Ignore the CLI's small built-in preset comparison.
    subprocess.run([*sim, *screen, "--search-loadout", "--inventory", data / "inventory", "--idol", SEKAI,
                    "--seed", "76061000", "--deals", "2", "--final-runs", "2",
                    *rental_args(rental), "--out", winner], check=True)
    garakuta = garakuta_arms(data, out)
    for directory, seed, deals, exam, lesson in BUDGETS:
        traces = out / directory
        traces.mkdir(exist_ok=True)
        budget = (seed, RUNS, deals, "--exam-rollouts", str(exam), "--lesson-rollouts", str(lesson))
        run(traces / "hakusen.jsonl", SEKAI, hakusen, *budget)
        for arm, path in garakuta.items():
            run(traces / f"{arm}.jsonl", GARAKUTA, path, *budget)
        run(traces / "searched.jsonl", SEKAI, winner, *budget)
        run(traces / "rental_only.jsonl", SEKAI, hakusen, *budget, *rental_args(rental))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if not args.report_only:
        experiment(args.output)
    for directory, seed, *_ in BUDGETS:
        report(args.output / directory, seed)
