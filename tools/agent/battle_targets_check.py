"""Report battle control detections from saved HUD frames. This tool cannot send input."""
import argparse
import json
from pathlib import Path
import sys

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import battle_targets as targets  # noqa: E402
from gk.agent.lesson_hud import lesson_boxes  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=Path, nargs="+")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    for path in args.frames:
        frame = cv2.imread(str(path))
        if frame is None:
            raise ValueError(f"Unreadable frame {path}")
        print(json.dumps(dict(
            name=path.name, exam_dial=targets.dial(frame), lesson=bool(lesson_boxes(frame)),
            status=targets.status(frame), popup_close=targets.popup_close(frame),
            tooltip=targets.tooltip(frame), card_row=targets.card_row(frame),
            exam_layout=bool(targets.exam_regions(frame)),
        ), ensure_ascii=False))


if __name__ == "__main__":
    main()
