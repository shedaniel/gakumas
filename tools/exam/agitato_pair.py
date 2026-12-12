"""Summarize the paired Agitato simulator example against the December 12 run."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
# Values recorded in about/produce-retrospective.md. Pre-final stats are the
# last schedule read, which may omit effects between the schedule and exam.
OBSERVED = {"midterm": 74393, "pre_final": [1361, 928, 2422], "final": 175135,
            "evaluation": 15893, "deck": 26, "rivals": [387596, 256693, 143025]}


def summarize(run: dict, cards: dict) -> None:
    print("Seed", run["seed"], "midterm", run["midterm_score"], "rank", run["midterm_rank"])
    print("Schedule", " ".join(f"{row['week']}:{row['action']}" for row in run["trace"]))
    midterm = next(row for row in run["trace"] if row["week"] == 10)
    print(midterm["detail"])
    final = next((ex for ex in run["exams"] if ex["kind"] == "final"), None)
    if final is None:
        print("No final reached.")
        return
    names = final["deck"]
    rarities = [cards[name]["rarity"].upper() for name in names]
    print("Cards", len(names), "R+ including legend", sum(r in {"R", "SR", "SSR", "LEGEND"} for r in rarities),
          "named 基本", sum("基本" in n for n in names))
    print("Pre-final stats", final["stats"], "final", run["final_score"], "rank", run["final_rank"],
          "evaluation", run["eval_score"], run["grade"], "opponents", final["rivals"])
    print("Change from recorded run", {
        "stats": [x - y for x, y in zip(final["stats"], OBSERVED["pre_final"], strict=True)],
        "midterm": run["midterm_score"] - OBSERVED["midterm"],
        "final": run["final_score"] - OBSERVED["final"],
        "evaluation": run["eval_score"] - OBSERVED["evaluation"],
        "deck": len(names) - OBSERVED["deck"],
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=argparse.FileType("r"), default=sys.stdin)
    args = parser.parse_args()
    cards = json.loads((ROOT / "server/gk/exam/rules/cards.json").read_text())
    print("Observed", OBSERVED)
    for line in args.input:
        if line.strip():
            summarize(json.loads(line), cards)


if __name__ == "__main__":
    main()
