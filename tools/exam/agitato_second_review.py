"""Print original Agitato campaign two evidence, without running the controller."""
from collections import Counter
import json
import os
from pathlib import Path

DATA = Path(os.environ.get("GK_DATA", Path(__file__).resolve().parents[2] / "data"))
RUNS = DATA / "produce/runs"
TRACES = DATA / "road/traces"
BATTLES = {
    "4a": 1797071374, "4b": 1797072730, "7": 1797084408, "10": 1797087333,
    "12": 1797091626, "14": 1797093340, "16": 1797094067, "18": 1797101489,
}


def segment(stamp):
    path, = RUNS.glob(f"20261212-{stamp}-初-legend-*Agitato*.json")
    run = json.loads(path.read_text())
    assert run["run_id"] == path.stem
    return run


def main():
    # Include the setup before campaign_origin. Bound the pause count at first
    # handoff, so that later retries and other runs cannot affect the figure.
    stamps = sorted(p.name[9:15] for p in RUNS.glob("20261212-*-初-legend-*Agitato*.json")
                    if "101342" <= p.name[9:15] <= "184231")
    runs = {stamp: run for stamp in stamps if not (run := segment(stamp))["dry_run"]}
    print("Through first final handoff", Counter(r["status"] for r in runs.values()))
    print("Seconds from setup to original final trace",
          round(BATTLES["18"] - runs["101342"]["started_at"]))
    for stamp, run in runs.items():
        for row in run["history"]:
            if row["screen"] != "week_schedule" or not row.get("planned_tap"):
                continue
            # Print stale reads too. A schedule value alone is not a receipt.
            print(stamp, row["step"], row["planned_tap"]["label"],
                  row["stats"], row["stamina"], row["p_points"])
        for i, guard in enumerate(run["guard_audit"], 1):
            summary = guard["screen_summary"]
            if any(x in summary for x in ("再抽選確認", "まだカスタマイズ", "メモリー効果",
                                          "タイミングの基本", "休み確認", "強化しました")):
                print(stamp, "guard", i, guard["label"], summary)
    assert runs["143532"]["history"][34]["recommendation"]["options"] == []
    assert runs["160414"]["midterm_result"] == {"midterm_score": 36833, "midterm_rank": 1}
    for stamp in ("162741", "163243", "174250", "174541", "180502", "181929", "184231"):
        print(stamp, "closing P", runs[stamp]["p_points"])
    for week, stamp in BATTLES.items():
        path, = TRACES.glob(f"*Agitato*-produce-*-{stamp}.jsonl")
        cfg = json.loads(path.with_suffix(".config.json").read_text())
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        print("W" + week, stamp, "deck read", cfg.get("deck_read", {}).get("complete"),
              cfg["deck"], "drinks", cfg["drinks"])
        print("Recorded decisions", [(r["turn"], r["play"]) for r in rows if r.get("play")])
        for row in rows:
            if row.get("kind") == "final":
                print("Recorded end (can include estimated scores)", row)
    assert cfg["deck_read"]["complete"] and cfg["deck_read"]["tab_count"] == 26
    assert not cfg["deck_read"]["zones"]["除外"]
    assert sum("基本" in name for name in cfg["deck"]) == 5
    print("Original opening", cfg["mults"], rows[0]["statuses"], cfg["items"])


if __name__ == "__main__":
    main()
