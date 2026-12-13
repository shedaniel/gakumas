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
from gk.agent.detector import Detector
from gk.agent.frames import Grabber
from gk.agent.reader import Reader
from gk.agent.produce_evidence import perception_image, mode as evidence_mode
from gk.config import Config
from gk.proto import envelope

log = logging.getLogger("gk.perception")

GRAB_EVERY = 0.25
SETTLED = 1.5  # mean grey-level change between grabs below which the screen counts as still
CALM = 5.0  # below this for CALM_FOR seconds also counts: screens with a moving 3D idol or effects never
CALM_FOR = 1.5  # get under SETTLED (the gacha and contest tabs sit around 2.5); a transition is far above
RESTLESS = 3.0  # seconds a screen may stay unreadable before it is read anyway: the contest battle screen
# has a 3D stage and crowd behind its buttons and never calms down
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
        self.detector = Detector()
        self.ws: websockets.ClientConnection | None = None
        self.evidence_request = None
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
                        if isinstance(raw, str):
                            self._on(json.loads(raw))
            except (OSError, websockets.WebSocketException) as e:
                log.warning("bus: %s", e)
            self.ws = None
            await asyncio.sleep(1)

    def _on(self, env: dict) -> None:
        topic = env.get("topic")
        if topic == "perceive":
            self.force = True
            payload = env.get("payload")
            self.evidence_request = payload.get("produce_evidence") if isinstance(payload, dict) else None
        elif topic == "status":
            self.grabber.apply_status(env.get("payload"))

    async def _watch(self) -> None:
        prev = read = None
        read_at = calm_since = 0.0
        moving_since: float | None = None
        while True:
            await asyncio.sleep(GRAB_EVERY)
            now = time.time()
            try:
                frame = await asyncio.to_thread(self.grabber.grab)
            except Exception as e:  # the game or the gateway may be restarting
                log.debug("grab: %s", e)
                self.grabber.region = None
                continue
            if frame is None:
                continue
            t = thumb(frame)
            change = diff(prev, t)
            if change >= CALM:
                calm_since = now
            settled = change < SETTLED or now - calm_since >= CALM_FOR
            if settled:
                moving_since = None
            else:
                moving_since = moving_since or now
                if now - moving_since >= RESTLESS and diff(read, t) >= CHANGED:
                    settled, moving_since = True, None
            prev = t
            if not settled or (not self.force and diff(read, t) < CHANGED and now - read_at < REREAD_AFTER):
                continue
            read, read_at, self.force = t, now, False
            request, self.evidence_request = self.evidence_request, None
            # The read is usually remote, so detect icons here meanwhile.
            try:
                scene, found = await asyncio.gather(asyncio.to_thread(self.reader, frame),
                                                    asyncio.to_thread(self.detector, frame))
            except Exception:  # one bad frame must not stop the reads for good
                log.exception("reading a frame")
                cv2.imwrite(str(self.cfg.logs / "perception-failed.png"), frame)
                continue
            try:
                await asyncio.to_thread(self.name_tiles, frame, scene, found)
            except Exception:  # naming is extra: a bug in it must not stop the reads
                log.exception("naming tiles")
            scene["ts"] = now
            if request:
                # A timed-out thread can still leave a valid but unlinked file.
                # Full recording needs the original receipt before AP verification.
                full = isinstance(request, dict) and request.get("mode") == "full" and evidence_mode() == "full"
                try:
                    image = await asyncio.wait_for(
                        asyncio.to_thread(perception_image, self.cfg.data, request, scene, frame),
                        timeout=0.600 if full else 0.075)
                except TimeoutError:
                    image = None
                    log.warning("Produce image receipt timed out at scene %.6f", now)
                if image:
                    scene["produce_frame"] = image
            if self.ws:
                try:
                    await self.ws.send(envelope("scene", scene))
                except websockets.WebSocketException:
                    pass

    def name_tiles(self, frame: np.ndarray, scene: dict, found: list) -> None:
        """Name every tile from the P図鑑 catalogue (`text` the name, `ref` {kind, id}, `score` the match), and
        add the icons the detector finds that the grid finder did not (`detected`: its confidence)."""
        self.catalogue.refresh()
        fh, fw = frame.shape[:2]
        tiles = [e for e in scene.get("elements", []) if e["kind"] == "tile"]
        boxes = []
        for e in tiles:
            x, y, w, h = e["box"]
            box = (round(x * fw), round(y * fh), round(w * fw), round(h * fh))
            boxes.append(box)
            self.name(frame, e, box, 1.0)
        for kind, box, conf in found:
            if any(_iou(box, b) > 0.3 for b in boxes):
                continue
            x, y, w, h = box
            e = {"kind": "tile", "box": [round(x / fw, 4), round(y / fh, 4), round(w / fw, 4), round(h / fh, 4)],
                 "detected": round(conf, 3), "class": kind}
            # A box shorter than it is wide is an icon with its foot covered: compare the part in view.
            # Memory-card icons are drawn without their frame and score 0.45-0.6 when right; small
            # non-catalogue icons (memory abilities) pass for items, so those need more.
            self.name(frame, e, (x, y, w, w), min(1.0, h / max(1, w)), least=0.45 if kind == "card" else 0.55)
            scene["elements"].append(e)

    def name(self, frame: np.ndarray, e: dict, box: tuple[int, int, int, int], visible: float,
             least: float | None = None) -> None:
        x, y, w, h = box
        crop = frame[max(0, y):y + h, max(0, x):x + w]
        if crop.shape[0] < h:  # runs off the frame
            crop = cv2.copyMakeBorder(crop, 0, h - crop.shape[0], 0, 0, cv2.BORDER_REPLICATE)
        m = self.catalogue.match(crop, visible, **({"least": least} if least else {}))
        if m:
            entry, score = m
            e.update(text=entry["name"], ref={"kind": entry["kind"], "id": entry["id"]}, score=round(score, 3))


def _iou(a: tuple, b: tuple) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / max(1, aw * ah + bw * bh - inter)

def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("Produce evidence mode=%s schema=1", evidence_mode())
    asyncio.run(Perception(Config()).run())
