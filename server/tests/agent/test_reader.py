"""Tests for Reader (lossless BMP default, GK_OCR_FORMAT, HTTP Keep-Alive, reconnect retry, ocr_only)
and gk-ocr server endpoint (?ocr_only=1, shared worker cache, keep-alive timeout).
"""
from __future__ import annotations

import asyncio
import http.client
import json
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import ocrserver
from gk.agent.reader import Reader
from gk.agent.vision import Element, Ocr, Recogniser


def _sample_frame() -> np.ndarray:
    rng = np.random.default_rng(12345)
    return rng.integers(0, 256, size=(64, 48, 3), dtype=np.uint8)


class _KeepAliveServer:
    """Real HTTP/1.1 loopback server recording wire details and optional scripted socket drops."""

    def __init__(self, drop_requests: set[int] | None = None):
        self.requests: list[dict] = []
        self.drop_requests = set(drop_requests or ())
        self._lock = threading.Lock()
        self._count = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length else b""
                with outer._lock:
                    outer._count += 1
                    idx = outer._count
                    outer.requests.append({
                        "idx": idx,
                        "path": self.path,
                        "content_type": self.headers.get("Content-Type"),
                        "connection": self.headers.get("Connection"),
                        "client_port": self.client_address[1],
                        "body": body,
                    })
                if idx in outer.drop_requests:
                    # Simulate an idle/stale persistent socket closed by the server mid-request.
                    self.close_connection = True
                    return
                img = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
                assert img is not None
                h, w = img.shape[:2]
                ocr_only = "ocr_only=1" in self.path
                elements = [{"kind": "text", "box": [0.1, 0.1, 0.2, 0.1], "text": "hello"}]
                if not ocr_only:
                    elements.append({"kind": "button", "box": [0.1, 0.1, 0.2, 0.1], "text": "hello"})
                payload = json.dumps({
                    "ms": 12,
                    "size": [w, h],
                    "misses": 1,
                    "elements": elements,
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=2)


def test_default_bmp_bit_exact_and_keep_alive_reuse(monkeypatch):
    monkeypatch.delenv("GK_OCR_FORMAT", raising=False)
    frame = _sample_frame()
    with _KeepAliveServer() as srv:
        reader = Reader(srv.url)
        try:
            for _ in range(4):
                scene = reader(frame)
                assert scene["by"] == "remote"
                assert scene["ocr_ms"] == 12
                assert [e["kind"] for e in scene["elements"]] == ["text", "button"]
        finally:
            reader.close()

        assert len(srv.requests) == 4
        # Every request uses lossless BMP and reuses the single persistent TCP connection.
        assert {r["client_port"] for r in srv.requests} == {srv.requests[0]["client_port"]}
        for req in srv.requests:
            assert req["path"] == "/recognise"
            assert req["content_type"] == "image/bmp"
            assert req["connection"] == "keep-alive"
            assert req["body"].startswith(b"BM")
            decoded = cv2.imdecode(np.frombuffer(req["body"], np.uint8), cv2.IMREAD_COLOR)
            assert np.array_equal(decoded, frame)


def test_gk_ocr_format_png_and_validation(monkeypatch):
    frame = _sample_frame()
    monkeypatch.setenv("GK_OCR_FORMAT", "png")
    with _KeepAliveServer() as srv:
        reader = Reader(srv.url)
        try:
            scene = reader(frame)
            assert scene["by"] == "remote"
        finally:
            reader.close()
        assert srv.requests[0]["content_type"] == "image/png"
        assert srv.requests[0]["body"].startswith(b"\x89PNG\r\n\x1a\n")

    for bad in ("jpg", "jpeg", "webp"):
        monkeypatch.setenv("GK_OCR_FORMAT", bad)
        with pytest.raises(ValueError, match="GK_OCR_FORMAT"):
            Reader("http://127.0.0.1:7001")


def test_path_prefix_and_ocr_only_query():
    frame = _sample_frame()
    with _KeepAliveServer() as srv:
        reader = Reader(f"{srv.url}/helper/v1/")
        try:
            full = reader(frame)
            only = reader(frame, ocr_only=True)
        finally:
            reader.close()
        assert srv.requests[0]["path"] == "/helper/v1/recognise"
        assert srv.requests[1]["path"] == "/helper/v1/recognise?ocr_only=1"
        assert [e["kind"] for e in full["elements"]] == ["text", "button"]
        assert [e["kind"] for e in only["elements"]] == ["text"]


def test_keep_alive_thread_local_isolation():
    frame = _sample_frame()
    with _KeepAliveServer() as srv:
        reader = Reader(srv.url)

        def worker():
            try:
                r1 = reader(frame)
                r2 = reader(frame)
                return r1["by"], r2["by"]
            finally:
                reader.close()

        with ThreadPoolExecutor(max_workers=2) as ex:
            results = list(ex.map(lambda _: worker(), range(2)))
        assert results == [("remote", "remote"), ("remote", "remote")]
        assert len(srv.requests) == 4
        # Two threads -> at most 2 distinct TCP client ports (each thread reused its own connection).
        assert len({r["client_port"] for r in srv.requests}) <= 2


def test_transparent_reconnect_on_stale_keep_alive_drop():
    frame = _sample_frame()
    # Drop request #2 (the first reuse of the persistent socket); request #3 is the transparent retry.
    with _KeepAliveServer(drop_requests={2}) as srv:
        reader = Reader(srv.url)
        try:
            s1 = reader(frame)
            s2 = reader(frame)
        finally:
            reader.close()
        assert s1["by"] == "remote"
        assert s2["by"] == "remote"
        assert reader.remote_up
        assert reader.remote_down_until == 0.0
        assert len(srv.requests) == 3
        assert srv.requests[0]["client_port"] == srv.requests[1]["client_port"]
        assert srv.requests[2]["client_port"] != srv.requests[1]["client_port"]


def test_double_drop_falls_back_to_local_and_trips_cooldown():
    frame = _sample_frame()
    # Drop both the initial attempt and the single retry.
    with _KeepAliveServer(drop_requests={1, 2}) as srv:
        reader = Reader(srv.url)
        calls = []

        class StubRecogniser:
            def __call__(self, bgr):
                calls.append("full")
                return [Element("button", (2, 4, 10, 8), "ok")]

            def ocr(self, bgr):
                calls.append("ocr")
                return [Element("text", (2, 4, 10, 8), "ok")]

        reader.recogniser = StubRecogniser()
        try:
            scene = reader(frame, ocr_only=True)
        finally:
            reader.close()
        assert scene["by"] == "local"
        assert not reader.remote_up
        assert calls == ["ocr"]
        assert scene["size"] == [48, 64]
        assert scene["elements"] == [{"kind": "text", "box": [0.0417, 0.0625, 0.2083, 0.125], "text": "ok", "score": 1.0}]


def test_stale_socket_timeout_retries_once_but_fresh_timeout_does_not(monkeypatch):
    frame = _sample_frame()
    attempts = []

    class FakeResp:
        status = 200
        will_close = False

        def read(self):
            return json.dumps({"ms": 5, "size": [48, 64], "misses": 0, "elements": []}).encode()

    class FakeConn:
        def __init__(self, host, port, timeout=None):
            self.id = len(attempts) + 1

        def request(self, method, path, body=None, headers=None):
            attempts.append(path)
            if len(attempts) == 2:
                raise TimeoutError("stale socket timed out")

        def getresponse(self):
            return FakeResp()

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", FakeConn)
    reader = Reader("http://127.0.0.1:7002")
    try:
        assert reader(frame)["by"] == "remote"  # attempt 1 -> opens conn
        assert reader(frame)["by"] == "remote"  # attempt 2 times out on reused conn -> retries as attempt 3
        assert len(attempts) == 3
        assert reader.remote_up
    finally:
        reader.close()

    # Fresh connection timeout should NOT retry (avoids doubling REMOTE_TIMEOUT on an overloaded server).
    fresh_attempts = []

    class AlwaysTimeoutConn:
        def __init__(self, host, port, timeout=None):
            pass

        def request(self, method, path, body=None, headers=None):
            fresh_attempts.append(path)
            raise TimeoutError("server stalled")

        def close(self):
            pass

    class EmptyRec:
        def __call__(self, bgr):
            return []

        def ocr(self, bgr):
            return []

    monkeypatch.setattr(http.client, "HTTPConnection", AlwaysTimeoutConn)
    reader2 = Reader("http://127.0.0.1:7002")
    reader2.recogniser = EmptyRec()
    res = reader2(frame)
    assert res["by"] == "local"
    assert len(fresh_attempts) == 1


def test_local_reader_ocr_only_skips_ui_vision():
    frame = _sample_frame()
    calls = []

    class StubRec:
        def __call__(self, bgr):
            calls.append("full")
            return [Element("button", (0, 0, 24, 16), "btn")]

        def ocr(self, bgr):
            calls.append("ocr")
            return [Element("text", (0, 0, 24, 16), "txt")]

    reader = Reader("")
    reader.recogniser = StubRec()
    s_only = reader(frame, ocr_only=True)
    s_full = reader(frame, ocr_only=False)
    assert calls == ["ocr", "full"]
    assert s_only["elements"][0]["kind"] == "text"
    assert s_full["elements"][0]["kind"] == "button"


def test_ocrserver_ocr_only_and_shared_cache(monkeypatch):
    """ocrserver ?ocr_only=1 skips Recogniser UI vision, accepts BMP, and shares one cache across workers."""
    box = np.array([[0, 0], [20, 0], [20, 10], [0, 10]], np.float32)

    class StubEngine:
        def _load_det_model(self):
            return lambda bgr: SimpleNamespace(boxes=[box])

        def crop_text_regions(self, bgr, boxes):
            return [bgr[0:10, 0:20]]

        def _load_rec_model(self):
            return lambda inp: SimpleNamespace(txts=[f"v{int(c.mean())}" for c in inp.img], scores=[0.95] * len(inp.img))

    full_calls = []

    class StubRecogniser(Recogniser):
        def __init__(self, cache=None, cache_lock=None):
            ocr = Ocr.__new__(Ocr)
            ocr.engine = StubEngine()
            ocr.cache = cache if cache is not None else OrderedDict()
            ocr.cache_lock = cache_lock
            ocr.last_misses = 0
            self.ocr = ocr

        def __call__(self, bgr):
            full_calls.append(bgr.shape)
            texts = self.ocr(bgr)
            return [Element("button", t.box, t.text, t.score) for t in texts]

    monkeypatch.setenv("GK_OCR_WORKERS", "2")
    monkeypatch.setattr(ocrserver, "Recogniser", StubRecogniser)

    from starlette.applications import Starlette
    from starlette.routing import Route

    app = Starlette(
        routes=[Route("/recognise", ocrserver.recognise, methods=["POST"]), Route("/health", ocrserver.health)],
        lifespan=ocrserver.lifespan,
    )
    frame = np.full((32, 40, 3), 77, np.uint8)
    bmp = cv2.imencode(".bmp", frame)[1].tobytes()

    async def asgi_call(method: str, path: str, query: bytes = b"", body: bytes = b"", content_type: str = "") -> tuple[int, dict]:
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        status = 0
        chunks: list[bytes] = []

        async def send(msg):
            nonlocal status
            if msg["type"] == "http.response.start":
                status = msg["status"]
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))

        headers = [(b"content-type", content_type.encode())] if content_type else []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query,
            "headers": headers,
        }
        await app(scope, receive, send)
        return status, json.loads(b"".join(chunks))

    async def exercise():
        async with ocrserver.lifespan(app):
            st_h, dh = await asgi_call("GET", "/health")
            assert st_h == 200 and dh["workers"] == 2
            warmup_calls = len(full_calls)
            assert warmup_calls == 2

            # Request 1 (?ocr_only=1) runs on worker 1: skips Recogniser.__call__, caches crop (1 miss).
            st1, d1 = await asgi_call("POST", "/recognise", b"ocr_only=1", bmp, "image/bmp")
            assert st1 == 200
            assert len(full_calls) == warmup_calls
            assert d1["misses"] == 1
            assert [e["kind"] for e in d1["elements"]] == ["text"]
            assert d1["elements"][0]["text"] == "v77"

            # Request 2 (?ocr_only=1) runs on worker 2 (FIFO queue): hits the shared cache (0 misses)!
            st2, d2 = await asgi_call("POST", "/recognise", b"ocr_only=1", bmp, "image/bmp")
            assert st2 == 200
            assert len(full_calls) == warmup_calls
            assert d2["misses"] == 0
            assert d2["elements"][0]["text"] == "v77"

            # Request 3 (default full read) runs Recogniser.__call__ and still gets 0 OCR misses.
            st3, d3 = await asgi_call("POST", "/recognise", b"", bmp, "image/bmp")
            assert st3 == 200
            assert len(full_calls) == warmup_calls + 1
            assert d3["misses"] == 0
            assert [e["kind"] for e in d3["elements"]] == ["button"]

    asyncio.run(exercise())


def test_ocrserver_main_passes_keepalive_timeout(monkeypatch):
    captured = {}

    def fake_run(app, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(ocrserver.uvicorn, "run", fake_run)
    monkeypatch.delenv("GK_OCR_KEEPALIVE", raising=False)
    ocrserver.main()
    assert captured["timeout_keep_alive"] == 60

    captured.clear()
    monkeypatch.setenv("GK_OCR_KEEPALIVE", "90")
    ocrserver.main()
    assert captured["timeout_keep_alive"] == 90
