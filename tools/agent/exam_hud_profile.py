#!/usr/bin/env python3
"""Profile saved exam HUD images offline with local recognition and a trace deck."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from gk.agent import road
from gk.agent.reader import Reader


async def profile(config, images):
    cv2.setNumThreads(1)
    names = sorted(set(json.loads(config.read_text())["deck"]) | {"眠気"})
    reader = Reader("")  # never contact the running helper
    for image in images:
        calls = []
        frame = cv2.imread(str(image))
        if frame is None:
            raise ValueError(f"invalid image {image}")

        def measured(canvas):
            start = perf_counter()
            scene = reader(canvas)
            calls.append(("scene" if canvas is frame else "region", round(perf_counter()-start, 3)))
            return scene

        run = SimpleNamespace(service=SimpleNamespace(reader=measured), road_produce=True,
                              frame=lambda: asyncio.sleep(0, result=frame))
        start = perf_counter()
        hud = await road.read_hud(run, names)
        print(json.dumps(dict(image=image.name, seconds=round(perf_counter()-start, 3),
                              calls=calls, **{k: hud.get(k) for k in (
                                  "turns_left", "hp", "genki", "score", "hand", "slot_source", "skip", "select")}),
                         ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="original .config.json battle snapshot")
    parser.add_argument("images", type=Path, nargs="+")
    args = parser.parse_args()
    asyncio.run(profile(args.config, args.images))
