"""Reproduce the offline loadout timing and paired formation comparisons."""

import argparse
import json
import os
from pathlib import Path
import resource
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "target/release/produce_sim"
FIXTURE = ROOT / "crates/gk-produce/tests/fixtures/inventory"
# docs/architecture.md, "Fixture run after the review fixes". Preserve candidate order.
SLOW_WINNER = "s_card-2-0057,s_card-3-0003,s_card-3-0041,s_card-3-0100,s_card-3-0111:0,1,4,9"
# The previous Agitato formation from the 2026-12-12 scrape, in its saved slot order.
HAND_PICK = "s_card-3-0111,s_card-3-0007,s_card-3-0025,s_card-3-0070,s_card-3-0017:4,81,54,2"


def cpu_seconds():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def run(*args):
    args = (*args, "--workers", "2")
    print(BIN.name, *args, "load", os.getloadavg(), flush=True)
    start, cpu = time.monotonic(), cpu_seconds()
    output = subprocess.check_output([BIN, *args], cwd=ROOT, text=True)
    print(f"{time.monotonic() - start:.2f}s wall, {cpu_seconds() - cpu:.2f}s CPU",
          "load", os.getloadavg(), flush=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["profile", "quality", "fixture", "real", "hand", "pilot"])
    parser.add_argument("--out", type=Path, help="save the search report atomically")
    args = parser.parse_args()
    if args.mode == "profile":
        if args.out:
            parser.error("--out needs a search")
        for deals, exam, lesson in [(2, 128, 16), (2, 8, 16), (2, 8, 4), (1, 24, 8), (8, 128, 16)]:
            print(run("--preset", "agitato-live", "--runs", "12", "--deals", str(deals),
                      "--exam-rollouts", str(exam), "--lesson-rollouts", str(lesson)), flush=True)
        return
    flags = ["--search-loadout", "--plv", "60"]
    if args.mode in ("fixture", "quality"):
        flags.extend(["--inventory", str(FIXTURE)])
    if args.mode == "quality":
        flags.extend(["--compare-formation", SLOW_WINNER, "--final-runs", "64", "--exam-rollouts", "128"])
    if args.mode in ("hand", "pilot"):
        flags.extend(["--compare-formation", HAND_PICK, "--rental-support", "s_card-3-0099:60:4"])
        if args.mode == "pilot":
            flags.extend(["--first-rung", "2", "--final-runs", "6"])
        else:
            flags.extend(["--final-runs", "64"])
    report = run(*flags)
    parsed = json.loads(report)
    print(json.dumps({k: parsed[k] for k in ("expected", "preset_expected", "delta_vs_preset",
                                           "sanity", "search_runs", "final_runs")}, ensure_ascii=False))
    if args.out:
        tmp = args.out.with_name(f".{args.out.name}.{os.getpid()}")
        tmp.write_text(report)
        tmp.replace(args.out)


if __name__ == "__main__":
    main()
