"""Regression tests for live window-region propagation to Grabber, gk-actions, and gk-perception."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from gk.agent import actions as act
from gk.agent import frames
from gk.agent import perception as perc
from gk.config import Config


class FakeRoot:
    def __init__(self) -> None:
        self.calls: list[tuple[int, int, int, int]] = []

    def get_image(self, x: int, y: int, w: int, h: int, _fmt: int, _mask: int):
        self.calls.append((x, y, w, h))
        # Return BGRA bytes matching (h, w, 4), encoding (x, y) in the first pixel for verification.
        buf = np.zeros((h, w, 4), dtype=np.uint8)
        buf[0, 0, 0] = x % 256
        buf[0, 0, 1] = y % 256
        buf[0, 0, 2] = w % 256
        return SimpleNamespace(data=buf.tobytes())


class FakeDisplay:
    def __init__(self, _name: str) -> None:
        self._root = FakeRoot()

    def screen(self):
        return SimpleNamespace(root=self._root)


class DummyWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))


def _status_env(region: dict | None, state: str = "running", pid: int = 1234) -> dict:
    return {
        "topic": "status",
        "payload": {
            "game": {"state": state, "pid": pid},
            "capture": {"region": region},
        },
    }


def test_actions_run_frame_updates_region_mid_run(tmp_path: Path, monkeypatch):
    """Mid-run status update (542x962 -> 540x960) propagates immediately to Run.frame() and Run.poke()."""
    monkeypatch.setattr(frames.display, "Display", FakeDisplay)

    async def _run():
        cfg = Config(root=tmp_path, data=tmp_path / "data")
        svc = act.Actions(cfg)
        ws = DummyWS()
        svc.ws = ws  # type: ignore[assignment]

        # Initial status while window is transiently 542x962 at (600, 29).
        await svc._on(_status_env({"x": 600, "y": 29, "w": 542, "h": 962, "full": False}))

        proc = act.Procedure("probe", "Probe", lambda _r: asyncio.sleep(0))
        r = act.Run(svc, proc)

        # First grab uses 542x962 at (600, 29).
        f1 = await r.frame()
        assert f1.shape == (962, 542, 3)
        assert svc.grabber._d.screen().root.calls[-1] == (600, 29, 542, 962)

        # Gamehost moves/resizes to 540x960 at (690, 73) mid-run and pushes status over the bus.
        await svc._on(_status_env({"x": 690, "y": 73, "w": 540, "h": 960, "full": False}))

        # Next grab immediately uses 540x960 at (690, 73), never pinned to stale 542x962.
        f2 = await r.frame()
        assert f2.shape == (960, 540, 3)
        assert svc.grabber._d.screen().root.calls[-1] == (690, 73, 540, 960)

        # poke() normalizes against the updated 540x960 region.
        await r.poke(269.5, 479.5)
        inp = next(m["payload"] for m in reversed(ws.sent) if m.get("topic") == "input")
        assert abs(inp["x"] - 0.5) < 1e-6
        assert abs(inp["y"] - 0.5) < 1e-6

    asyncio.run(_run())


def test_actions_status_before_lazy_grabber_and_partial_status(tmp_path: Path, monkeypatch):
    """Status received before grabber init seeds its region; partial status without capture does not clobber it."""
    monkeypatch.setattr(frames.display, "Display", FakeDisplay)

    async def _run():
        cfg = Config(root=tmp_path, data=tmp_path / "data")
        svc = act.Actions(cfg)

        # Push status before svc.grabber is ever accessed.
        await svc._on(_status_env({"x": 690, "y": 73, "w": 540, "h": 960, "full": False}))
        assert svc._grabber is None

        # Accessing grabber uses the pushed region without calling HTTP refresh_region().
        def _forbid_http(*_a, **_kw):
            raise AssertionError("HTTP /api/status should not be called when bus status already provided region")

        monkeypatch.setattr(frames.urllib.request, "urlopen", _forbid_http)
        assert svc.grabber.region == frames.Region(690, 73, 540, 960)

        # Partial status without "capture" leaves region intact.
        await svc._on({"topic": "status", "payload": {"game": {"state": "running", "pid": 1234}}})
        assert svc.grabber.region == frames.Region(690, 73, 540, 960)

        # Explicit capture.region = None clears the cached region.
        await svc._on(_status_env(None))
        assert svc.region is None
        assert svc._grabber.region is None

    asyncio.run(_run())


def test_grabber_ttl_fallback_refreshes_stale_region(tmp_path: Path, monkeypatch):
    """Standalone Grabber refreshes via /api/status once region_ttl expires without a bus push."""
    monkeypatch.setattr(frames.display, "Display", FakeDisplay)
    cfg = Config(root=tmp_path, data=tmp_path / "data")

    now = [100.0]
    monkeypatch.setattr(frames.time, "monotonic", lambda: now[0])

    responses = iter([
        {"status": {"payload": {"capture": {"region": {"x": 600, "y": 29, "w": 542, "h": 962}}}}},
        {"status": {"payload": {"capture": {"region": {"x": 690, "y": 73, "w": 540, "h": 960}}}}},
    ])

    class _Resp:
        def __init__(self, body: dict):
            self._raw = json.dumps(body).encode()

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(frames.urllib.request, "urlopen", lambda _url, timeout=2: _Resp(next(responses)))

    g = frames.Grabber(cfg, region_ttl=5.0)
    f1 = g.grab()
    assert f1 is not None and f1.shape == (962, 542, 3)

    # Within TTL: no HTTP refresh, still uses cached region.
    now[0] = 104.0
    f2 = g.grab()
    assert f2 is not None and f2.shape == (962, 542, 3)

    # Past TTL: refreshes from /api/status and switches to 540x960.
    now[0] = 106.0
    f3 = g.grab()
    assert f3 is not None and f3.shape == (960, 540, 3)
    assert g.region == frames.Region(690, 73, 540, 960)


def test_perception_applies_bus_status_region_immediately(tmp_path: Path, monkeypatch):
    """Perception._on('status') updates its Grabber region immediately (542x962 -> 540x960)."""
    monkeypatch.setattr(frames.display, "Display", FakeDisplay)
    cfg = Config(root=tmp_path, data=tmp_path / "data")
    p = perc.Perception.__new__(perc.Perception)
    p.cfg = cfg
    p.grabber = frames.Grabber(cfg)
    p.force = False

    p._on(_status_env({"x": 600, "y": 29, "w": 542, "h": 962, "full": False}))
    assert p.grabber.region == frames.Region(600, 29, 542, 962)

    p._on(_status_env({"x": 690, "y": 73, "w": 540, "h": 960, "full": False}))
    assert p.grabber.region == frames.Region(690, 73, 540, 960)
    f = p.grabber.grab()
    assert f is not None and f.shape == (960, 540, 3)
