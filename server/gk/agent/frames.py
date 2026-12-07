"""Lossless game frames straight from the X display, for perception."""
from __future__ import annotations

import json
import threading
import urllib.request
from dataclasses import dataclass

import numpy as np
from Xlib import X, display

from gk.config import Config


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    w: int
    h: int


class Grabber:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._d = display.Display(cfg.display_name)
        self.region: Region | None = None
        # One X request at a time: python-xlib's connection is not thread-safe, and overlapping grabs from
        # executor threads deadlocked the actions service (every later grab blocked on Xlib's own lock).
        self._lock = threading.Lock()

    def refresh_region(self) -> Region | None:
        """The game window's place on the display, as the game host reports it."""
        url = f"http://127.0.0.1:{self.cfg.gateway_port}/api/status"
        with urllib.request.urlopen(url, timeout=2) as r:
            status = json.load(r).get("status") or {}
        reg = ((status.get("payload") or {}).get("capture") or {}).get("region")
        self.region = Region(reg["x"], reg["y"], reg["w"], reg["h"]) if reg else None
        return self.region

    def grab(self, part: tuple[int, int, int, int] | None = None) -> np.ndarray | None:
        """The game window, or `part` (x, y, w, h) of it, as a BGR array (OpenCV order); None without a
        window. A small part is much cheaper: polling a 512x220 panel takes a few ms instead of ~28."""
        r = self.region or self.refresh_region()
        if r is None:
            return None
        x, y, w, h = part or (0, 0, r.w, r.h)
        with self._lock:
            img = self._d.screen().root.get_image(r.x + x, r.y + y, w, h, X.ZPixmap, 0xFFFFFFFF)
        return np.frombuffer(img.data, np.uint8).reshape(h, w, 4)[:, :, :3].copy()
