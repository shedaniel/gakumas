"""Compare tracked stat jumps with saved schedule OCR and local column rereads."""
import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import growth, produce
from gk.agent.reader import Reader
from gk.agent.stat_filter import StatFilter


def jumps(previous, stats):
    tracker = StatFilter()
    tracker.seed_all(previous, ignore_placeholder=True)
    return {k: (previous[k], v) for k, v in stats.items()
            if v is not None and tracker.exceeds_jump_limit(k, v)}


async def audit(path, reader):
    previous = {}
    with path.open() as stream:
        for row in map(json.loads, stream):
            stats = row.get("stats") or {}
            if changes := jumps(previous, stats):
                print(path.stem, row["step"], "tracked", changes)
            previous = stats

    folder = path.parent.parent / "evidence" / path.stem
    events = folder / "events.jsonl"
    if not events.exists():
        print(path.stem, "missing evidence")
        return 0
    snapshot = None
    scenes = 0
    with events.open() as stream:
        for event in map(json.loads, stream):
            if event["event"] == "checkpoint":
                snapshot = event["snapshot"]
            if event["event"] != "scene":
                continue
            view = produce._as_view(event["scene"])
            if not view.find("P手帳") or not produce._is_week_schedule_view(view):
                continue
            scenes += 1
            raw = produce.parse_week_status(view).stats
            if not snapshot or not (changes := jumps(snapshot["stats"], raw)):
                continue
            image = (event.get("image") or {}).get("file")
            corrected = {}
            if image:
                frame = cv2.imread(str(folder / Path(image).name))
                run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame),
                                      service=SimpleNamespace(reader=reader))
                state = produce.ProduceState.from_dict(snapshot)
                recovered = await growth.missing_map_stats(run, view, state)
                parsed = produce.parse_week_status(growth.apply_map_stats(view, recovered))
                corrected = {k: parsed.stats[k] for k in changes if k in recovered}
            print(path.stem, event["step"], image, "parsed", changes, "recovered", corrected)
    return scenes


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+", help="archived produce/runs/*.jsonl")
    args = parser.parse_args()
    reader = Reader(url="")
    count = 0
    for path in args.runs:
        count += await audit(path, reader)
    print(len(args.runs), "runs,", count, "saved schedule scenes")


if __name__ == "__main__":
    asyncio.run(main())
