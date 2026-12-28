"""gk-perception: watches the game and publishes what is on screen as `scene` messages on the bus.

Grabs the game window a few times a second. Once the picture has settled (idle animation aside), and it
differs from the last one read or that one is getting old, it runs the recogniser and publishes the scene.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import time

import cv2
import numpy as np
import websockets

from gk.agent.catalogue import Catalogue, MATCH
from gk.agent.detector import Detector
from gk.agent.frames import Grabber
from gk.agent.reader import Reader
from gk.agent.produce_evidence import perception_image, mode as evidence_mode
from gk.agent.vision import (
    Box,
    Element,
    Frame,
    _iou,
    find_dropped_pill_candidates,
    read_pill_text,
)
from gk.config import Config
from gk.proto import envelope

log = logging.getLogger("gk.perception")

GRAB_EVERY = 0.10
SETTLED = 1.5  # mean grey-level change between grabs below which the screen counts as still
CALM = 5.0  # below this for CALM_FOR seconds also counts: screens with a moving 3D idol or effects never
CALM_FOR = 1.5  # get under SETTLED (the gacha and contest tabs sit around 2.5); a transition is far above
FORCE_CALM_FOR = 0.40  # shorter calm settle when an action explicitly requested `perceive`
RESTLESS = 3.0  # seconds a screen may stay unreadable before it is read anyway: the contest battle screen
# has a 3D stage and crowd behind its buttons and never calms down
FORCE_RESTLESS = 1.5  # shorter restless cap when an action explicitly requested `perceive`
CHANGED = 2.5  # change from the last read frame that makes it worth reading again
REREAD_AFTER = 15.0  # seconds; timers and badges change without the picture moving much
ACTIVE_PASSIVE_GRACE = 10.0  # seconds after an active `perceive` to suppress passive background reads
PASSIVE_THROTTLE_POLL = 0.5  # max wait slice while passive reads are throttled
BUS_PING_INTERVAL = 30.0  # seconds between client keepalive pings on loopback /ws/bus
BUS_PING_TIMEOUT = 60.0  # tolerate local OCR bursts without spurious 1011 disconnects


def thumb(bgr: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (54, 96), interpolation=cv2.INTER_AREA).astype(np.int16)


def diff(a: np.ndarray | None, b: np.ndarray) -> float:
    return 255.0 if a is None else float(np.abs(a - b).mean())


def frame_digest(bgr: np.ndarray) -> tuple[tuple[int, ...], str, bytes]:
    h = hashlib.blake2b(digest_size=16)
    h.update(memoryview(np.ascontiguousarray(bgr)))
    return bgr.shape, str(bgr.dtype), h.digest()


def is_blank_frame(bgr: np.ndarray) -> bool:
    return float(bgr.mean()) < 10.0 and float(bgr.std()) < 8.0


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
        self.settled_locally = False  # caller already settled locally: read first non-blank grab
        self._last_perceive_at = 0.0  # timestamp of last `perceive` request for passive-read throttling
        self._wake = asyncio.Event()
        self._last_frame_cache: tuple[
            tuple[tuple[int, ...], str, bytes],
            tuple[float, int | None, int | None],
            dict,
            list,
        ] | None = None

    def _wake_event(self) -> asyncio.Event:
        wake = getattr(self, "_wake", None)
        if wake is None:
            wake = asyncio.Event()
            self._wake = wake
        return wake

    def _catalogue_stamp(self) -> tuple[float, int | None, int | None]:
        cat = getattr(self, "catalogue", None)
        if cat is None:
            return (0.0, None, None)
        root = getattr(cat, "root", None)
        mtime_ns: int | None = None
        size: int | None = None
        if root is not None:
            try:
                st = (root / "zukan.json").stat()
                mtime_ns, size = st.st_mtime_ns, st.st_size
            except OSError:
                pass
        return (getattr(cat, "mtime", 0.0), mtime_ns, size)

    async def run(self) -> None:
        asyncio.create_task(self._watch())
        while True:
            try:
                async with websockets.connect(
                    f"{self.cfg.bus_url}?role=perception",
                    compression=None,
                    max_size=None,
                    ping_interval=BUS_PING_INTERVAL,
                    ping_timeout=BUS_PING_TIMEOUT,
                ) as ws:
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
            self._last_perceive_at = time.time()
            payload = env.get("payload")
            if isinstance(payload, dict):
                self.evidence_request = payload.get("produce_evidence")
                self.settled_locally = bool(payload.get("settled_locally"))
            else:
                self.evidence_request = None
                self.settled_locally = False
            self._wake_event().set()
        elif topic == "status":
            self.grabber.apply_status(env.get("payload"))

    async def _watch(self) -> None:
        wake = self._wake_event()
        prev = read = None
        read_at = calm_since = 0.0
        moving_since: float | None = None
        while True:
            last_perceive = getattr(self, "_last_perceive_at", 0.0)
            wait_s = GRAB_EVERY
            if not self.force and last_perceive > 0.0:
                rem = ACTIVE_PASSIVE_GRACE - (time.time() - last_perceive)
                if rem > 0.0:
                    wait_s = min(rem, PASSIVE_THROTTLE_POLL)
            try:
                await asyncio.wait_for(wake.wait(), timeout=wait_s)
            except TimeoutError:
                pass
            wake.clear()
            now = time.time()
            if not self.force:
                last_perceive = getattr(self, "_last_perceive_at", 0.0)
                if last_perceive > 0.0 and now - last_perceive < ACTIVE_PASSIVE_GRACE:
                    continue
            try:
                frame = await asyncio.to_thread(self.grabber.grab)
            except Exception as e:  # the game or the gateway may be restarting
                log.debug("grab: %s", e)
                self.grabber.region = None
                continue
            if frame is None:
                continue
            t = thumb(frame)
            settled_locally = bool(self.force and getattr(self, "settled_locally", False))
            blank = is_blank_frame(frame)
            if settled_locally and not blank:
                settled = True
                moving_since = None
                calm_since = now
            else:
                change = diff(prev, t)
                if change >= CALM or (settled_locally and blank):
                    calm_since = now
                calm_for = FORCE_CALM_FOR if self.force else CALM_FOR
                restless = FORCE_RESTLESS if self.force else RESTLESS
                settled = (not (settled_locally and blank)) and (change < SETTLED or now - calm_since >= calm_for)
                if settled:
                    moving_since = None
                else:
                    moving_since = moving_since or now
                    if now - moving_since >= restless and (self.force or diff(read, t) >= CHANGED):
                        settled, moving_since = True, None
            prev = t
            if not settled or (not self.force and diff(read, t) < CHANGED and now - read_at < REREAD_AFTER):
                continue
            forced = self.force
            read, read_at, self.force, self.settled_locally = t, now, False, False
            request, self.evidence_request = self.evidence_request, None
            digest = frame_digest(frame)
            cat_stamp = self._catalogue_stamp()
            cached = getattr(self, "_last_frame_cache", None)
            if forced and cached is not None and cached[0] == digest and cached[1] == cat_stamp:
                scene = copy.deepcopy(cached[2])
                scene["ms"] = 0
                scene["cached"] = True
            else:
                # The read is usually remote, so detect icons here meanwhile.
                try:
                    if blank:
                        scene = await asyncio.to_thread(self.reader, frame)
                        found = []
                    else:
                        scene, found = await asyncio.gather(asyncio.to_thread(self.reader, frame),
                                                            asyncio.to_thread(self.detector, frame))
                except Exception:  # one bad frame must not stop the reads for good
                    log.exception("reading a frame")
                    cv2.imwrite(str(self.cfg.logs / "perception-failed.png"), frame)
                    continue
                named_ok = True
                try:
                    if not blank:
                        await asyncio.to_thread(self.recover_dropped_buttons, frame, scene)
                    await asyncio.to_thread(self.name_tiles, frame, scene, found)
                except Exception:  # naming is extra: a bug in it must not stop the reads
                    named_ok = False
                    log.exception("naming tiles")
                if named_ok:
                    cat_stamp = self._catalogue_stamp()
                    snapshot = {k: copy.deepcopy(v) for k, v in scene.items() if k not in ("ts", "produce_frame")}
                    self._last_frame_cache = (digest, cat_stamp, snapshot, copy.deepcopy(found))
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

    def recover_dropped_buttons(self, frame: np.ndarray, scene: dict) -> None:
        """Recover primary orange pills and dialog-bottom white secondary pills dropped by remote OCR `Det`.

        Local `Recogniser` already runs `find_dropped_pill_candidates`; doing the same fast geometry check
        here ensures remote `gk-ocr` helpers also recover dropped pills before they are rebuilt.
        """
        if scene.get("by") != "remote":
            return
        fh, fw = frame.shape[:2]
        elements = scene.get("elements")
        if not isinstance(elements, list):
            return
        covered_boxes: list[Box] = []
        dialog_boxes: list[Box] = []
        for e in elements:
            if not isinstance(e, dict):
                continue
            b = e.get("box")
            if not (isinstance(b, (list, tuple)) and len(b) == 4):
                continue
            px_box = (round(b[0] * fw), round(b[1] * fh), round(b[2] * fw), round(b[3] * fh))
            kind = e.get("kind")
            if kind == "dialog":
                dialog_boxes.append(px_box)
            elif kind in ("button", "text", "icon", "tile"):
                covered_boxes.append(px_box)
        candidates = find_dropped_pill_candidates(Frame(frame), covered_boxes, dialog_boxes=dialog_boxes)
        if not candidates:
            return
        for box, fill_rgb, state in candidates:
            px, py, pw, ph = box
            crop = frame[py:py + ph, px:px + pw]
            sub = self.reader(crop, ocr_only=True)
            parsed = read_pill_text(sub.get("elements", []))
            if parsed is not None:
                text, score = parsed
                elements.append(Element("button", box, text, score, fill_rgb, state).as_dict((fw, fh)))

    @staticmethod
    def _tile_crop(frame: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
        x, y, w, h = box
        crop = frame[max(0, y):y + h, max(0, x):x + w]
        if crop.shape[0] < h:  # runs off the frame
            crop = cv2.copyMakeBorder(crop, 0, h - crop.shape[0], 0, 0, cv2.BORDER_REPLICATE)
        return crop

    def name_tiles(self, frame: np.ndarray, scene: dict, found: list) -> None:
        """Name every tile from the P図鑑 catalogue (`text` the name, `ref` {kind, id}, `score` the match), and
        add the icons the detector finds that the grid finder did not (`detected`: its confidence)."""
        self.catalogue.refresh()
        fh, fw = frame.shape[:2]
        tiles = [e for e in scene.get("elements", []) if e["kind"] == "tile"]
        boxes = []
        pending: list[tuple[dict, np.ndarray, float, float]] = []
        for e in tiles:
            x, y, w, h = e["box"]
            box = (round(x * fw), round(y * fh), round(w * fw), round(h * fh))
            boxes.append(box)
            pending.append((e, self._tile_crop(frame, box), 1.0, MATCH))
        for kind, box, conf in found:
            if any(_iou(box, b) > 0.3 for b in boxes):
                continue
            x, y, w, h = box
            e = {"kind": "tile", "box": [round(x / fw, 4), round(y / fh, 4), round(w / fw, 4), round(h / fh, 4)],
                 "detected": round(conf, 3), "class": kind}
            # A box shorter than it is wide is an icon with its foot covered: compare the part in view.
            # Memory-card icons are drawn without their frame and score 0.45-0.6 when right; small
            # non-catalogue icons (memory abilities) pass for items, so those need more.
            pending.append((e, self._tile_crop(frame, (x, y, w, w)), min(1.0, h / max(1, w)),
                            0.45 if kind == "card" else 0.55))
            scene["elements"].append(e)
        if not pending:
            return
        matches = self.catalogue.match_many([(crop, visible, least) for _, crop, visible, least in pending])
        for (e, _, _, _), m in zip(pending, matches):
            if m:
                entry, score = m
                e.update(text=entry["name"], ref={"kind": entry["kind"], "id": entry["id"]}, score=round(score, 3))

    def name(self, frame: np.ndarray, e: dict, box: tuple[int, int, int, int], visible: float,
             least: float | None = None) -> None:
        crop = self._tile_crop(frame, box)
        m = self.catalogue.match(crop, visible, **({"least": least} if least else {}))
        if m:
            entry, score = m
            e.update(text=entry["name"], ref={"kind": entry["kind"], "id": entry["id"]}, score=round(score, 3))


def main() -> None:
    cv2.setNumThreads(2)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("Produce evidence mode=%s schema=1", evidence_mode())
    asyncio.run(Perception(Config()).run())
