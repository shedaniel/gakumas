"""gk-perception: watches the game and publishes what is on screen as `scene` messages on the bus.

Grabs the game window a few times a second. Once the picture has settled (idle animation aside), and it
differs from the last one read or that one is getting old, it runs the recogniser and publishes the scene.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import cv2
import numpy as np
import websockets

from gk.agent.catalogue import Catalogue
from gk.agent.frames import Grabber
from gk.agent.reader import Reader
from gk.config import Config
from gk.proto import envelope

log = logging.getLogger("gk.perception")

GRAB_EVERY = 0.25
SETTLED = 1.5  # mean grey-level change between grabs below which the screen counts as still
CHANGED = 2.5  # change from the last read frame that makes it worth reading again
REREAD_AFTER = 15.0  # seconds; timers and badges change without the picture moving much


def thumb(bgr: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (54, 96), interpolation=cv2.INTER_AREA).astype(np.int16)


def diff(a: np.ndarray | None, b: np.ndarray) -> float:
    return 255.0 if a is None else float(np.abs(a - b).mean())


class Perception:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.grabber = Grabber(cfg)
        self.reader = Reader()
        self.catalogue = Catalogue()
        self.ws: websockets.ClientConnection | None = None
        self.force = False  # read the next settled frame even if it looks unchanged

    async def run(self) -> None:
        asyncio.create_task(self._watch())
        while True:
            try:
                async with websockets.connect(f"{self.cfg.bus_url}?role=perception", compression=None,
                                              max_size=None) as ws:
                    self.ws = ws
                    log.info("connected to gateway")
                    async for raw in ws:
                        if isinstance(raw, str) and json.loads(raw).get("topic") == "perceive":
                            self.force = True
            except (OSError, websockets.WebSocketException) as e:
                log.warning("bus: %s", e)
            self.ws = None
            await asyncio.sleep(1)

    async def _watch(self) -> None:
        prev = read = None
        read_at = 0.0
        region_at = 0.0
        while True:
            await asyncio.sleep(GRAB_EVERY)
            now = time.time()
            try:
                if now - region_at > 5:
                    await asyncio.to_thread(self.grabber.refresh_region)
                    region_at = now
                frame = await asyncio.to_thread(self.grabber.grab)
            except Exception as e:  # the game or the gateway may be restarting
                log.debug("grab: %s", e)
                self.grabber.region = None
                continue
            if frame is None:
                continue
            t = thumb(frame)
            settled = diff(prev, t) < SETTLED
            prev = t
            if not settled or (not self.force and diff(read, t) < CHANGED and now - read_at < REREAD_AFTER):
                continue
            read, read_at, self.force = t, now, False
            scene = await asyncio.to_thread(self.reader, frame)
            await asyncio.to_thread(self.name_tiles, frame, scene)
            scene["ts"] = now
            if self.ws:
                try:
                    await self.ws.send(envelope("scene", scene))
                except websockets.WebSocketException:
                    pass

    def name_tiles(self, frame: np.ndarray, scene: dict) -> None:
        """Give each tile its P図鑑 entry: `text` the name, `ref` {kind, id}, `score` the match."""
        self.catalogue.refresh()
        fh, fw = frame.shape[:2]
        for e in scene.get("elements", []):
            if e["kind"] != "tile":
                continue
            x, y, w, h = e["box"]
            x0, y0 = max(0, round(x * fw)), max(0, round(y * fh))
            m = self.catalogue.match(frame[y0:round((y + h) * fh), x0:round((x + w) * fw)])
            if m:
                entry, score = m
                e.update(text=entry["name"], ref={"kind": entry["kind"], "id": entry["id"]}, score=round(score, 3))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(Perception(Config()).run())
