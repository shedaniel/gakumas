#!/usr/bin/env python3
"""Run the recogniser on saved shots (or the live game) and write boxed copies next to them.

  recognise.py [shot.png ...]   default: every PNG in data/shots/; "live" grabs the game now
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2

from gk.agent.vision import Recogniser, draw

OUT = ROOT / "data" / "shots" / "boxed"


def main() -> None:
    rec = Recogniser()
    paths = sys.argv[1:] or sorted((ROOT / "data" / "shots").glob("*.png"))
    OUT.mkdir(parents=True, exist_ok=True)
    for p in paths:
        if str(p) == "live":
            from gk.agent.frames import Grabber
            from gk.config import Config
            img, p = Grabber(Config()).grab(), Path("live.png")
        else:
            img = cv2.imread(str(p))
        t = time.perf_counter()
        els = rec(img)
        ms = (time.perf_counter() - t) * 1000
        print(f"== {Path(p).name} {ms:.0f} ms")
        for e in els:
            if e.kind != "text":
                print(f"  {e.kind:7} {e.box} {e.text!r} {e.state} {'badge' if e.badge else ''}")
        cv2.imwrite(str(OUT / Path(p).name), draw(img, els))


main()
