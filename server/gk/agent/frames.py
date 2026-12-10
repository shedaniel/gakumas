"""Lossless game frames straight from the X display, for perception."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from dataclasses import dataclass

import numpy as np
from Xlib import X, display

from gk.config import Config

log = logging.getLogger(__name__)

REGION_TTL = 5.0  # seconds before grab() re-checks /api/status if no bus status arrived


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    w: int
    h: int

    @classmethod
    def from_dict(cls, raw: dict | None) -> Region | None:
        if not isinstance(raw, dict):
            return None
        try:
            return cls(int(raw["x"]), int(raw["y"]), int(raw["w"]), int(raw["h"]))
        except (KeyError, TypeError, ValueError):
            return None


def region_from_status(payload: dict | None) -> Region | None:
    """Extract capture.region from a gamehost status payload."""
    if not isinstance(payload, dict):
        return None
    return Region.from_dict((payload.get("capture") or {}).get("region"))


class Grabber:
    def __init__(self, cfg: Config, region_ttl: float = REGION_TTL):
        self.cfg = cfg
        self.region_ttl = region_ttl
        self._d = display.Display(cfg.display_name)
        self.region: Region | None = None
        self._region_at: float = 0.0
        # One X request at a time: python-xlib's connection is not thread-safe, and overlapping grabs from
        # executor threads deadlocked the actions service (every later grab blocked on Xlib's own lock).
        self._lock = threading.Lock()

    def set_region(self, region: Region | None) -> Region | None:
        prev = self.region
        self.region = region
        self._region_at = time.monotonic()
        if region != prev:
            log.info("grabber region %s -> %s", prev, region)
        return self.region

    def apply_status(self, payload: dict | None) -> bool:
        """Update the cached window region from a bus `status` payload. Returns True if capture was present."""
        if not isinstance(payload, dict) or "capture" not in payload:
            return False
        self.set_region(region_from_status(payload))
        return True

    def refresh_region(self) -> Region | None:
        """The game window's place on the display, as the game host reports it."""
        url = f"http://127.0.0.1:{self.cfg.gateway_port}/api/status"
        with urllib.request.urlopen(url, timeout=2) as r:
            status = json.load(r).get("status") or {}
        return self.set_region(region_from_status(status.get("payload")))

    def grab(self, part: tuple[int, int, int, int] | None = None) -> np.ndarray | None:
        """The game window, or `part` (x, y, w, h) of it, as a BGR array (OpenCV order); None without a
        window. A small part is much cheaper: polling a 512x220 panel takes a few ms instead of ~28."""
        r = self.region
        if r is None:
            r = self.refresh_region()
        elif self._region_at and time.monotonic() - self._region_at > self.region_ttl:
            try:
                r = self.refresh_region()
            except Exception as e:
                log.debug("refresh_region failed (%s); keeping %s", e, r)
                self._region_at = time.monotonic()
        if r is None:
            return None
        x, y, w, h = part or (0, 0, r.w, r.h)
        with self._lock:
            img = self._d.screen().root.get_image(r.x + x, r.y + y, w, h, X.ZPixmap, 0xFFFFFFFF)
        return np.frombuffer(img.data, np.uint8).reshape(h, w, 4)[:, :, :3].copy()
