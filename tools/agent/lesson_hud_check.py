"""Read lesson screens offline, with the action host's OCR pipeline but no input device."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.agent import road  # noqa: E402
from gk.agent.lesson_hud import lesson_sp_visible  # noqa: E402
from gk.agent.reader import Reader  # noqa: E402


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=Path, nargs="+")
    parser.add_argument("--turns", type=int, required=True)
    parser.add_argument("--clear", type=int, required=True)
    parser.add_argument("--perfect", type=int, required=True)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    reader = Reader(url="")
    names = sorted(road.load_cards())
    for path in args.frames:
        frame = cv2.imread(str(path))
        if frame is None:
            raise ValueError(f"Unreadable frame {path}")
        run = SimpleNamespace(service=SimpleNamespace(reader=reader),
                              road_lesson=dict(clear_score=args.clear, perfect_score=args.perfect),
                              frame=lambda: asyncio.sleep(0, result=frame))
        hud = await road.read_hud(run, names)
        hud.pop("frame")
        hud.pop("deselect", None)
        print(json.dumps(dict(frame=path.name, sp=lesson_sp_visible(frame),
                              turn=road.lesson_position(hud["turns_left"], args.turns), **hud),
                         ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
