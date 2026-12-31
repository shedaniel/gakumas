"""Score the Produce SKIP plate against archived HUD and scene observations."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from gk.agent import battle_targets, road


def observations(run):
    with (run / "events.jsonl").open(encoding="utf-8") as events:
        for line in events:
            event = json.loads(line)
            name = (event.get("image") or {}).get("file")
            if not name:
                continue
            if event["event"] == "hud_image":
                yield name, True
            elif event["event"] == "scene" and not any(
                "SKIP" in (el.get("text") or "").upper() for el in event["scene"]["elements"]
            ):
                yield name, False


def replay(run, exclude):
    counts = Counter()
    for name, positive in observations(run):
        if Path(name).stem in exclude:
            continue
        frame = cv2.imread(str(run / name))
        if frame is None:
            raise ValueError(f"Cannot decode {run / name}")
        box = battle_targets.skip_plate(frame)
        if not box:
            counts["unlocated HUD" if positive else "unlocated scene"] += 1
            if positive:
                print("unlocated", name)
            continue
        x, y, w, h = box
        visible = road._skip_patch_visible(frame[y:y+h, x:x+w])
        if positive:
            counts["hits" if visible else "misses"] += 1
        else:
            counts["false accepts" if visible else "rejects"] += 1
        if positive != visible:
            print("miss" if positive else "false accept", name)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Archived Produce evidence directory")
    parser.add_argument("--exclude", nargs="*", default=[], help="Calibration image stems to omit")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    print(args.run.name, dict(replay(args.run, set(args.exclude))))
