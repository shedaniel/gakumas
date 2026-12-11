"""Lossless game frames from the X display or the ADB gamehost frame IPC, for perception."""
from __future__ import annotations

import contextlib
import json
import logging
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass

import cv2
import numpy as np
from Xlib import X, display

from gk.config import Config

log = logging.getLogger(__name__)

REGION_TTL = 5.0  # seconds before grab() re-checks /api/status if no bus status arrived

# Must match gk.gamehost.adb FrameServer wire format
_FRAME_REQ = struct.Struct("<4i")
_FRAME_RESP = struct.Struct("<IIIId")
_FRAME_STATUS_EMPTY = 0
_FRAME_STATUS_OK = 1
_FRAME_STATUS_BAD_RECT = 2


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


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray(n)
    mv = memoryview(buf)
    got = 0
    while got < n:
        r = sock.recv_into(mv[got:], n - got)
        if not r:
            raise EOFError(f"socket closed after {got}/{n} bytes")
        got += r
    return bytes(buf)


def _recv_into_array(sock: socket.socket, arr: np.ndarray) -> None:
    mv = memoryview(arr).cast("B")
    total = len(mv)
    got = 0
    while got < total:
        r = sock.recv_into(mv[got:], total - got)
        if not r:
            raise EOFError(f"socket closed after {got}/{total} bytes")
        got += r


class Grabber:
    def __init__(self, cfg: Config, region_ttl: float = REGION_TTL, screencap_fallback: bool = True):
        self.cfg = cfg
        self.region_ttl = region_ttl
        self._screencap_fallback = screencap_fallback
        self._use_adb = cfg.backend == "adb" or cfg.adb_frame_socket.is_socket()
        self._d = None if self._use_adb else display.Display(cfg.display_name)
        self._sock: socket.socket | None = None
        self.region: Region | None = None
        self._region_at: float = 0.0
        # One X or IPC request at a time: python-xlib's connection is not thread-safe, and overlapping grabs from
        # executor threads deadlocked the actions service (every later grab blocked on Xlib's own lock).
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            if self._sock is not None:
                with contextlib.suppress(OSError):
                    self._sock.close()
                self._sock = None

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

    def _connect_ipc(self) -> socket.socket:
        if self._sock is not None:
            return self._sock
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(2.0)
        s.connect(str(self.cfg.adb_frame_socket))
        self._sock = s
        return s

    def _grab_ipc(self, part: tuple[int, int, int, int] | None) -> tuple[int, np.ndarray | None]:
        req = _FRAME_REQ.pack(*(part if part is not None else (0, 0, 0, 0)))
        for attempt in range(2):
            try:
                s = self._connect_ipc()
                s.sendall(req)
                hdr = _recv_exact(s, _FRAME_RESP.size)
                status, w, h, ch, _ts = _FRAME_RESP.unpack(hdr)
                if status != _FRAME_STATUS_OK:
                    return status, None
                arr = np.empty((h, w, ch), dtype=np.uint8)
                _recv_into_array(s, arr)
                return status, arr
            except (OSError, EOFError):
                if self._sock is not None:
                    with contextlib.suppress(OSError):
                        self._sock.close()
                    self._sock = None
                if attempt == 1:
                    raise
        return _FRAME_STATUS_EMPTY, None

    def _grab_adb_screencap(self, part: tuple[int, int, int, int] | None) -> np.ndarray | None:
        """Graceful fallback via `adb exec-out screencap -p` when scrcpy hasn't decoded a frame yet."""
        if not self._screencap_fallback:
            return None
        from gk.gamehost.adb import ViewportTransform

        cmd = ["adb"]
        if self.cfg.adb_serial:
            cmd.extend(["-s", self.cfg.adb_serial])
        cmd.extend(["exec-out", "screencap", "-p"])
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=5.0)
        except Exception:
            return None
        if res.returncode != 0 or not res.stdout:
            return None
        img = cv2.imdecode(np.frombuffer(res.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        h, w = img.shape[:2]
        tf = ViewportTransform.from_video(w, h, crop_spec=self.cfg.adb_crop)
        frame = tf.normalize_bgr(img)
        if self.region is None:
            self.set_region(Region(0, 0, frame.shape[1], frame.shape[0]))
        if part is None:
            return frame
        x, y, pw, ph = part
        fh, fw = frame.shape[:2]
        if x < 0 or y < 0 or x + pw > fw or y + ph > fh:
            return None
        return np.ascontiguousarray(frame[y:y + ph, x:x + pw])

    def _grab_adb(self, part: tuple[int, int, int, int] | None) -> np.ndarray | None:
        with self._lock:
            try:
                status, arr = self._grab_ipc(part)
            except (OSError, EOFError) as e:
                log.debug("adb frame IPC unavailable (%s); trying screencap fallback", e)
                return self._grab_adb_screencap(part)
            if status == _FRAME_STATUS_OK and arr is not None:
                if part is None and (self.region is None or self.region.w != arr.shape[1] or self.region.h != arr.shape[0]):
                    self.set_region(Region(0, 0, arr.shape[1], arr.shape[0]))
                return arr
            if status == _FRAME_STATUS_EMPTY:
                return self._grab_adb_screencap(part)
            return None

    def grab(self, part: tuple[int, int, int, int] | None = None) -> np.ndarray | None:
        """The game window, or `part` (x, y, w, h) of it, as a BGR array (OpenCV order); None without a
        window. A small part is much cheaper: polling a 512x220 panel takes a few ms instead of ~28."""
        if self._use_adb:
            return self._grab_adb(part)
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
            assert self._d is not None
            img = self._d.screen().root.get_image(r.x + x, r.y + y, w, h, X.ZPixmap, 0xFFFFFFFF)
        return np.frombuffer(img.data, np.uint8).reshape(h, w, 4)[:, :, :3].copy()
