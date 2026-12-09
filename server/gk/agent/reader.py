"""Reads frames into elements: on the gk-ocr helper at GK_OCR_URL when set, else (or when it fails) locally.

Shared by perception and by actions that read their own frames, such as the P図鑑 scrape.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request

import cv2
import numpy as np

from gk.agent.vision import Recogniser

log = logging.getLogger("gk.reader")

REMOTE_TIMEOUT = 8.0  # seconds for one remote read before falling back to the local recogniser
REMOTE_RETRY = 60.0  # seconds to stay local after a remote failure


class Reader:
    def __init__(self, url: str | None = None):
        self.remote = (url if url is not None else os.environ.get("GK_OCR_URL", "")).rstrip("/")
        self.remote_down_until = 0.0
        self.recogniser: Recogniser | None = None  # loaded on the first local read
        self.local = threading.Lock()  # reads may come from several threads; the recogniser is not thread-safe

    @property
    def remote_up(self) -> bool:
        """Reads go to the remote helper now (set, and not inside the 60 s after a failure)."""
        return bool(self.remote) and time.time() >= self.remote_down_until

    def __call__(self, frame: np.ndarray) -> dict:
        """`{"size", "ms", "by", "elements"}`, boxes normalised to the frame; remote reads add `ocr_ms`, `misses`."""
        h, w = frame.shape[:2]
        if self.remote and time.time() >= self.remote_down_until:
            started = time.perf_counter()
            try:
                png = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tobytes()
                req = urllib.request.Request(f"{self.remote}/recognise", data=png, method="POST",
                                             headers={"Content-Type": "image/png"})
                with urllib.request.urlopen(req, timeout=REMOTE_TIMEOUT) as r:
                    scene = json.load(r)
                scene["ocr_ms"] = scene["ms"]
                scene["ms"] = round((time.perf_counter() - started) * 1000)
                scene["by"] = "remote"
                return scene
            except Exception as e:
                log.warning("remote ocr %s failed (%s); reading locally for %.0f s", self.remote, e, REMOTE_RETRY)
                self.remote_down_until = time.time() + REMOTE_RETRY
        with self.local:
            if self.recogniser is None:
                self.recogniser = Recogniser()
            started = time.perf_counter()
            elements = self.recogniser(frame)
        return {"size": [w, h], "ms": round((time.perf_counter() - started) * 1000), "by": "local",
                "elements": [e.as_dict((w, h)) for e in elements]}
