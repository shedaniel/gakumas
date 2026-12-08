#!/usr/bin/env python3
"""Map the game's screens by hand: tap, wait for the screen to settle, and keep the frame and what
perception read, under data/shots/screens/<name>.png and <name>.json. Prints a compact summary (title,
buttons, the first texts) so a screen can be judged without opening the picture.

  screens.py tap X Y NAME      tap at pixel X,Y of the 540x960 game, then capture as NAME
  screens.py swipe X0 Y0 X1 Y1 NAME   drag from X0,Y0 to X1,Y1, then capture as NAME
  screens.py shot NAME         capture the screen as it is
  screens.py sheet [NAME ...]  a contact sheet of captured screens (default: all) in data/shots/screens/sheet.png
"""
import asyncio
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import numpy as np
import websockets

from gk.agent.frames import Grabber
from gk.config import Config

OUT = ROOT / "data" / "shots" / "screens"
GATEWAY = f"http://127.0.0.1:{Config().gateway_port}"


async def tap(x: float, y: float) -> None:
    r = Grabber(Config()).refresh_region()
    async with websockets.connect(f"ws://127.0.0.1:{Config().gateway_port}/ws/rpc") as ws:
        for kind, pause in (("move", 0.03), ("down", 0.06), ("up", 0.05)):
            payload = {"kind": kind, "x": x / (r.w - 1), "y": y / (r.h - 1)}
            await ws.send(json.dumps({"topic": "input", "payload": payload}))
            await asyncio.sleep(pause)


async def swipe(x0: float, y0: float, x1: float, y1: float, steps: int = 12) -> None:
    r = Grabber(Config()).refresh_region()
    pt = lambda x, y: {"x": x / (r.w - 1), "y": y / (r.h - 1)}
    async with websockets.connect(f"ws://127.0.0.1:{Config().gateway_port}/ws/rpc") as ws:
        send = lambda kind, x, y: ws.send(json.dumps({"topic": "input", "payload": {"kind": kind, **pt(x, y)}}))
        await send("move", x0, y0)
        await send("down", x0, y0)
        for i in range(1, steps + 1):
            await asyncio.sleep(0.03)
            await send("move", x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)
        await asyncio.sleep(0.25)  # hold at the end so the list doesn't fling
        await send("up", x1, y1)


def settle(g: Grabber, timeout: float = 6.0) -> np.ndarray:
    """The frame once it has stopped changing for 0.6 s (idle animation aside), or at the timeout."""
    small = lambda f: cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (54, 96)).astype(np.int16)
    end, prev, since = time.time() + timeout, None, time.time()
    f = g.grab()
    while time.time() < end:
        time.sleep(0.15)
        f = g.grab()
        s = small(f)
        if prev is None or np.abs(s - prev).mean() > 1.5:
            since = time.time()
        elif time.time() - since > 0.6:
            break
        prev = s
    return f


def scene_after(t: float, timeout: float = 15.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        try:
            d = json.loads(urllib.request.urlopen(f"{GATEWAY}/api/scene", timeout=3).read())["payload"]
            if d.get("ts", 0) >= t:
                return d
        except Exception:
            pass
        time.sleep(0.3)
    return {}


def capture(name: str, since: float) -> None:
    """Keep the settled screen and the first scene perception took after `since` (a scene is stamped when
    its frame was grabbed, before the read)."""
    OUT.mkdir(parents=True, exist_ok=True)
    g = Grabber(Config())
    g.refresh_region()
    for _ in range(6):  # a NOW LOADING screen holds still too: wait it out
        f = settle(g)
        scene = scene_after(since)
        if not any("LOADING" in e.get("text", "").replace(" ", "").upper() for e in scene.get("elements", [])):
            break
        time.sleep(1.5)
        since = time.time()
    cv2.imwrite(str(OUT / f"{name}.png"), f)
    (OUT / f"{name}.json").write_text(json.dumps(scene, ensure_ascii=False))
    els = scene.get("elements", [])
    px = lambda e: f"{round((e['box'][0] + e['box'][2] / 2) * 540)},{round((e['box'][1] + e['box'][3] / 2) * 960)}"
    buttons = [f"{e.get('text', '')}[{e.get('state', '')[:1]}]@{px(e)}" for e in els if e["kind"] == "button"]
    icons = [f"{e.get('text')}@{px(e)}" for e in els if e["kind"] == "icon" and e.get("text") in
             ("home", "back", "menu", "close", "more")]
    texts = [e.get("text", "") for e in els if e["kind"] in ("text", "timer")][:14]
    tiles = sum(e["kind"] == "tile" for e in els)
    print(f"[{name}] buttons: {' | '.join(buttons)}")
    print(f"  icons: {' '.join(icons)}  tiles: {tiles}  dialog: {next((e['text'] for e in els if e['kind'] == 'dialog'), '-')}")
    print(f"  texts: {' / '.join(texts)}")


def sheet(names: list[str]) -> None:
    files = [OUT / f"{n}.png" for n in names] if names else sorted(OUT.glob("*.png"))
    files = [f for f in files if f.exists() and f.stem != "sheet"]
    cells = []
    for f in files:
        img = cv2.resize(cv2.imread(str(f)), (135, 240))
        cv2.rectangle(img, (0, 0), (135, 14), (255, 255, 255), -1)
        cv2.putText(img, f.stem[:20], (2, 11), cv2.FONT_HERSHEY_PLAIN, 0.8, (0, 0, 200), 1)
        cells.append(img)
    while len(cells) % 8:
        cells.append(np.zeros_like(cells[0]))
    cv2.imwrite(str(OUT / "sheet.png"), np.vstack([np.hstack(cells[i:i + 8]) for i in range(0, len(cells), 8)]))
    print(OUT / "sheet.png", len(files))


def main() -> None:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "tap":
        asyncio.run(tap(float(args[0]), float(args[1])))
        t = time.time() + 0.6  # the game draws a tap's result a few frames later
        time.sleep(0.4)
        capture(args[2], t)
    elif cmd == "swipe":
        asyncio.run(swipe(*map(float, args[:4])))
        t = time.time() + 0.6
        time.sleep(0.4)
        capture(args[4], t)
    elif cmd == "shot":
        capture(args[0], time.time() - 20)
    elif cmd == "sheet":
        sheet(args)


main()
