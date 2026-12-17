"""Reads frames into elements: on the gk-ocr helper at GK_OCR_URL when set, else (or when it fails) locally.

Shared by perception and by actions that read their own frames, such as the P図鑑 scrape.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import threading
import time
import urllib.parse

import cv2
import numpy as np

from gk.agent.vision import Recogniser

log = logging.getLogger("gk.reader")

REMOTE_TIMEOUT = 8.0  # seconds for one remote read before falling back to the local recogniser
REMOTE_RETRY = 60.0  # seconds to stay local after a remote failure
IMAGE_FORMATS = {"bmp": "image/bmp", "png": "image/png"}


def _parse_format(image_format: str | None = None) -> str:
    raw = os.environ.get("GK_OCR_FORMAT", "bmp") if image_format is None else image_format
    fmt = raw.strip().lower() or "bmp"
    if fmt not in IMAGE_FORMATS:
        raise ValueError(f"Unsupported GK_OCR_FORMAT {raw!r}; expected 'bmp' or 'png'")
    return fmt


class Reader:
    def __init__(self, url: str | None = None, image_format: str | None = None):
        self.remote = (url if url is not None else os.environ.get("GK_OCR_URL", "")).rstrip("/")
        self.image_format = _parse_format(image_format)
        self.remote_down_until = 0.0
        self.recogniser: Recogniser | None = None  # loaded on the first local read
        self.local = threading.Lock()  # reads may come from several threads; the recogniser is not thread-safe
        self._tls = threading.local()

    @property
    def remote_up(self) -> bool:
        """Reads go to the remote helper now (set, and not inside the 60 s after a failure)."""
        return bool(self.remote) and time.time() >= self.remote_down_until

    def close(self) -> None:
        """Close the current thread's persistent remote HTTP connection, if any."""
        self._close_conn()

    def _parse_remote(self) -> tuple[str, str, int | None, str]:
        parts = urllib.parse.urlsplit(self.remote)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"Invalid GK_OCR_URL {self.remote!r}")
        return scheme, parts.hostname, parts.port, parts.path.rstrip("/")

    def _get_conn(self, scheme: str, host: str, port: int | None) -> http.client.HTTPConnection:
        key = (scheme, host, port)
        conn = getattr(self._tls, "conn", None)
        if conn is not None and getattr(self._tls, "conn_key", None) == key:
            return conn
        self._close_conn()
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = cls(host, port, timeout=REMOTE_TIMEOUT)
        self._tls.conn = conn
        self._tls.conn_key = key
        return conn

    def _close_conn(self) -> None:
        conn = getattr(self._tls, "conn", None)
        self._tls.conn = None
        self._tls.conn_key = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _encode(self, frame: np.ndarray) -> tuple[bytes, str]:
        if self.image_format == "bmp":
            ok, buf = cv2.imencode(".bmp", frame)
        else:
            ok, buf = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise RuntimeError(f"failed to encode frame as {self.image_format}")
        return buf.tobytes(), IMAGE_FORMATS[self.image_format]

    def _post(self, path: str, payload: bytes, content_type: str) -> dict:
        scheme, host, port, base_path = self._parse_remote()
        key = (scheme, host, port)
        full_path = f"{base_path}{path}"
        headers = {"Content-Type": content_type, "Connection": "keep-alive"}
        for attempt in range(2):
            reused = (
                getattr(self._tls, "conn", None) is not None
                and getattr(self._tls, "conn_key", None) == key
            )
            conn = self._get_conn(scheme, host, port)
            try:
                conn.request("POST", full_path, body=payload, headers=headers)
                resp = conn.getresponse()
                body = resp.read()
                if resp.will_close:
                    self._close_conn()
                if resp.status >= 400:
                    raise RuntimeError(f"HTTP {resp.status}: {body[:200].decode('utf-8', 'replace')}")
                return json.loads(body)
            except (http.client.HTTPException, BrokenPipeError, ConnectionResetError) as e:
                self._close_conn()
                if attempt == 0:
                    log.debug("remote ocr %s connection dropped (%s); reconnecting", self.remote, e)
                    continue
                raise
            except (TimeoutError, OSError) as e:
                self._close_conn()
                if attempt == 0 and reused:
                    log.debug("remote ocr %s stale socket (%s); reconnecting", self.remote, e)
                    continue
                raise
        raise AssertionError("unreachable")

    def __call__(self, frame: np.ndarray, *, ocr_only: bool = False) -> dict:
        """`{"size", "ms", "by", "elements"}`, boxes normalised to the frame; remote reads add `ocr_ms`, `misses`."""
        h, w = frame.shape[:2]
        if self.remote and time.time() >= self.remote_down_until:
            started = time.perf_counter()
            try:
                payload, content_type = self._encode(frame)
                path = "/recognise?ocr_only=1" if ocr_only else "/recognise"
                scene = self._post(path, payload, content_type)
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
            elements = self.recogniser.ocr(frame) if ocr_only else self.recogniser(frame)
        return {"size": [w, h], "ms": round((time.perf_counter() - started) * 1000), "by": "local",
                "elements": [e.as_dict((w, h)) for e in elements]}
