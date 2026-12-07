#!/usr/bin/env python3
"""Name the tiles on the game screen from the P図鑑 catalogue, as perception does, and print them in
reading order (state, kind, id, score, name). On a P図鑑 grid the ids should run consecutively, since
catalogue ids follow the grid order.

  tiles.py [shot name]     a saved data/shots/<name>.png instead of the live screen
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2

from gk.agent.catalogue import Catalogue
from gk.agent.frames import Grabber
from gk.agent.vision import Frame, find_tiles
from gk.config import Config


def main() -> None:
    frame = cv2.imread(str(ROOT / "data" / "shots" / f"{sys.argv[1]}.png")) if len(sys.argv) > 1 \
        else Grabber(Config()).grab()
    cat = Catalogue()
    cat.refresh()
    tiles = sorted(find_tiles(Frame(frame)), key=lambda t: (t.box[1], t.box[0]))
    started = time.perf_counter()
    for t in tiles:
        x, y, w, h = t.box
        m = cat.match(frame[max(0, y):y + h, max(0, x):x + w])
        e, score = m if m else ({"kind": "-", "id": -1, "name": "?"}, 0.0)
        print(f"{t.state or 'tile':9} {e['kind']:5} {e['id']:4} {score:.2f} {e['name']}")
    print(f"{len(tiles)} tiles in {(time.perf_counter() - started) * 1000:.0f} ms")


main()
