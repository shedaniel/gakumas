"""Project the archived Agitato shop evidence to JSON on stdout, without touching the archive."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "data/produce"


def segment(stamp, steps):
    path, = (ROOT / "runs").glob(f"20261212-{stamp}-*Agitato*.json")
    run = json.loads(path.read_text())
    events = {}
    for step in steps:
        row = run["history"][step - 1]
        assert row["step"] == step
        rec = row["recommendation"]
        event = {key: row[key] for key in ("week", "screen", "p_points")}
        event.update({key: rec[key] for key in ("best", "action", "delete", "upgrade") if key in rec})
        event["tap"] = (row["planned_tap"] or {}).get("label")
        if "ranked" in rec and row["screen"].endswith("_pick"):
            event["ranking"] = [r["candidate"] for r in rec["ranked"]]
        events[step] = event
    return {"source": path.name, "end_deck": run["deck"], "events": events}


if __name__ == "__main__":
    print(json.dumps({
        "134007": segment("134007", range(2, 9)),
        "162741": segment("162741", range(8, 12)),
        "163243": segment("163243", [1, *range(6, 17), 19, 25]),
    }, ensure_ascii=False, indent=2))
