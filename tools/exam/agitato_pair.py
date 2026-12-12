"""Summarize the paired Agitato simulator example against the December 12 run."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
# Values recorded in about/produce-retrospective.md. Pre-final stats are the
# last schedule read, which may omit effects between the schedule and exam.
OBSERVED = {"midterm": 74393, "pre_final": [1361, 928, 2422], "final": 175135,
            "evaluation": 15893, "deck": 26, "rivals": [387596, 256693, 143025]}


def observed_setup() -> dict:
    """Evidence for the dated run. Use the rental trigger to identify its level. Unverified memories stay unset."""
    data = Path(os.environ.get("GK_DATA", ROOT / "data"))

    def segment(stamp: str) -> dict:
        return json.loads(next((data / "produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")).read_text())

    confirm = segment("082053")["guard_audit"][1]
    assert "confirm selected friend rental" in confirm["reason"] and "素敵なお仕事" in confirm["screen_summary"]
    assert all("素敵なお仕事" in segment(stamp)["items"] for stamp in ("084016", "092213"))
    supports = json.loads((data / "master/supports.json").read_text())["supports"]
    rental, = [s for s in supports if "素敵なお仕事" in json.dumps(s, ensure_ascii=False)]
    trigger = segment("092213")["guard_audit"][83]["screen_summary"]
    assert "2459" in trigger and "上昇+37" in trigger and "15枚以上" in trigger
    level, = [entry["card_level"] for skill in rental["skills"] for entry in skill["levels"]
              if "試験・オーディション終了時" in entry["text"] and "15枚以上" in entry["text"]
              and entry["effect"]["min"] == 37]
    assert level == rental["max_level"] == 60
    lb = rental["level_caps"].index(level)
    audit = segment("082537")["guard_audit"]
    assert "140 | 182 | 321" in audit[17]["screen_summary"]
    assert "メモリー効果 | 存在感+" in audit[19]["screen_summary"]
    assert "45/45 | 110" in audit[20]["screen_summary"]
    assert "初星ホエイプロテイン" in audit[22]["screen_summary"]
    assert all("140 | 186 | 323" in audit[i]["screen_summary"] for i in (23, 28))
    return {
        "rental": {"id": rental["id"], "name": rental["name"], "level": level,
                   "limit_break": lb, "item": "素敵なお仕事", "exam_end_vi": 37},
        "before_drink_stats": [140, 182, 321], "week_one_stats": [140, 186, 323],
        "stamina": 45, "max_stamina": 45, "p_points": 110, "drink": "初星ホエイプロテイン",
        "confirmed_memory_cards": ["存在感+"],
    }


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
    parser.add_argument("--setup", action="store_true", help="verify the first run and print confirmed setup inputs")
    args = parser.parse_args()
    if args.setup:
        print(json.dumps(observed_setup(), indent=2, ensure_ascii=False))
        return
    cards = json.loads((ROOT / "server/gk/exam/rules/cards.json").read_text())
    print("Observed", OBSERVED)
    for line in args.input:
        if line.strip():
            summarize(json.loads(line), cards)


if __name__ == "__main__":
    main()
