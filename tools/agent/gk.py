#!/usr/bin/env python3
"""Explore the game by hand: grab lossless frames and tap, as the agent will.

  gk.py shot [name]        save a PNG under data/shots/ (default name: the time)
  gk.py tap X Y [name]     tap at pixel X,Y of the 540x960 game, wait 1.5 s, save a shot
  gk.py crop name X Y W H  cut a reference crop from data/shots/name.png into server/gk/agent/refs/
"""
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import websockets

from gk.agent.frames import Grabber
from gk.config import Config

SHOTS = ROOT / "data" / "shots"
REFS = ROOT / "server" / "gk" / "agent" / "refs"


def shot(name: str | None = None) -> Path:
    g = Grabber(Config())
    img = g.grab()
    if img is None:
        sys.exit("no game window")
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{name or time.strftime('%H%M%S')}.png"
    cv2.imwrite(str(path), img)
    print(path)
    return path


async def tap(x: float, y: float) -> None:
    g = Grabber(Config())
    r = g.refresh_region()
    async with websockets.connect(f"ws://127.0.0.1:{Config().gateway_port}/ws/rpc") as ws:
        for kind, pause in (("move", 0.05), ("down", 0.08), ("up", 0.2)):
            payload = {"kind": kind, "x": x / (r.w - 1), "y": y / (r.h - 1)}
            await ws.send(json.dumps({"topic": "input", "payload": payload}))
            await asyncio.sleep(pause)


def main() -> None:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "shot":
        shot(args[0] if args else None)
    elif cmd == "tap":
        asyncio.run(tap(float(args[0]), float(args[1])))
        time.sleep(1.5)
        shot(args[2] if len(args) > 2 else None)
    elif cmd == "crop":
        name, x, y, w, h = args[0], *map(int, args[1:5])
        img = cv2.imread(str(SHOTS / f"{name}.png"))
        REFS.mkdir(parents=True, exist_ok=True)
        out = REFS / f"{args[5] if len(args) > 5 else name}.png"
        cv2.imwrite(str(out), img[y:y + h, x:x + w])
        print(out)


main()
