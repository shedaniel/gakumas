"""Unit tests for gk-actions bus keepalive and reconnect resilience."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
import websockets.exceptions as ws_exc
from websockets.frames import Close

from gk.agent import actions as act
from gk.agent import perception as perc
from gk.agent.scene import View
from gk.config import Config


class _ClosedWS:
    """Fake WebSocket whose `send` raises `ConnectionClosedError` (1011 keepalive ping timeout)."""

    async def send(self, _text: str) -> None:
        raise ws_exc.ConnectionClosedError(
            rcvd=None,
            sent=Close(1011, "keepalive ping timeout"),
        )


class _RecordingWS:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str) -> None:
        self.sent.append(text)


def test_bus_keepalive_constants_tolerate_busy_periods():
    assert act.BUS_PING_INTERVAL >= 30.0
    assert act.BUS_PING_TIMEOUT >= 60.0
    assert perc.BUS_PING_INTERVAL >= 30.0
    assert perc.BUS_PING_TIMEOUT >= 60.0


def test_send_catches_connection_closed_and_clears_ws(tmp_path):
    async def _run():
        svc = act.Actions(Config(data=tmp_path))
        broken = _ClosedWS()
        svc.ws = broken

        delivered = await svc.send('{"topic":"perceive","payload":{}}')
        assert delivered is False
        assert svc.ws is None

    asyncio.run(_run())


def test_request_read_marks_pending_on_disconnect_and_clears_on_scene(tmp_path):
    async def _run():
        svc = act.Actions(Config(data=tmp_path))
        svc.ws = _ClosedWS()

        sent = await svc.request_read()
        assert sent is False
        assert svc._read_pending is True
        assert svc.ws is None

        # Receiving a scene clears the pending read flag.
        await svc._on({"topic": "scene", "payload": {"ts": time.time(), "elements": []}})
        assert svc._read_pending is False

    asyncio.run(_run())


def test_run_scene_survives_transient_connection_closed_and_recovers(tmp_path):
    async def _run():
        svc = act.Actions(Config(data=tmp_path))
        svc.game = {"state": "running", "pid": 1234}
        svc.ws = _ClosedWS()

        async def _noop(_r):
            return "ok"

        proc = act.Procedure("dummy", "Dummy", _noop)
        run = act.Run(svc, proc)
        run.tapped_at = time.time() - act.SETTLE_AFTER_TAP - 1.0
        svc.current = run

        # Reconnect and deliver a fresh scene shortly after the first failed request_read().
        reconnected = _RecordingWS()

        async def _reconnect_and_deliver():
            await asyncio.sleep(0.05)
            assert svc._read_pending is True
            svc.ws = reconnected
            assert await svc.request_read() is True
            assert svc._read_pending is False
            await svc._on({
                "topic": "scene",
                "payload": {
                    "ts": time.time(),
                    "elements": [{"kind": "text", "box": [0.1, 0.1, 0.2, 0.05], "text": "復帰後"}],
                },
            })

        helper = asyncio.create_task(_reconnect_and_deliver())
        try:
            view = await run.scene(what="recovered screen", timeout=3.0)
        finally:
            await helper

        assert isinstance(view, View)
        assert view.find("復帰後") is not None
        assert any(json.loads(msg)["topic"] == "perceive" for msg in reconnected.sent)

    asyncio.run(_run())


def test_actions_run_reconnect_republishes_active_run_and_pending_read(tmp_path, monkeypatch):
    async def _run():
        svc = act.Actions(Config(data=tmp_path))
        svc.game = {"state": "running", "pid": 1234}
        svc._read_pending = True

        async def _sleeper(_r):
            await asyncio.sleep(10)
            return "ok"

        proc = act.Procedure("dummy", "Dummy", _sleeper)
        run = act.Run(svc, proc)
        svc.current = run
        svc.task = asyncio.create_task(asyncio.sleep(10))

        connect_kwargs: list[dict] = []
        sent_messages: list[dict] = []

        class _FakeConn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, text: str) -> None:
                sent_messages.append(json.loads(text))

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise asyncio.CancelledError

        def _fake_connect(url, **kwargs):
            connect_kwargs.append({"url": url, **kwargs})
            return _FakeConn()

        monkeypatch.setattr(act.websockets, "connect", _fake_connect)

        with pytest.raises(asyncio.CancelledError):
            await svc.run()

        svc.task.cancel()
        try:
            await svc.task
        except asyncio.CancelledError:
            pass

        assert len(connect_kwargs) == 1
        assert connect_kwargs[0]["ping_interval"] == act.BUS_PING_INTERVAL
        assert connect_kwargs[0]["ping_timeout"] == act.BUS_PING_TIMEOUT
        topics = [m["topic"] for m in sent_messages]
        assert "actions" in topics
        assert "action-queue" in topics
        assert "action-run" in topics
        assert "perceive" in topics
        assert svc._read_pending is False

    asyncio.run(_run())
