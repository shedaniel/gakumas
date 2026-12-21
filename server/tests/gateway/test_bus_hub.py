"""Unit tests for gateway Hub bounded browser/layer fan-out and WS keepalive config."""
from __future__ import annotations

import asyncio

import pytest


class _FastWS:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed = False

    async def send_text(self, text: str) -> None:
        self.sent.append(text)

    async def close(self, code: int = 1000) -> None:
        self.closed = True


class _StalledWS:
    def __init__(self, release: asyncio.Event) -> None:
        self.release = release
        self.closed = False

    async def send_text(self, _text: str) -> None:
        await self.release.wait()

    async def close(self, code: int = 1000) -> None:
        self.closed = True


def test_gateway_ws_keepalive_constants():
    pytest.importorskip("starlette")
    from gk.gateway import app as gw

    assert gw.WS_PING_INTERVAL >= 30.0
    assert gw.WS_PING_TIMEOUT >= 60.0


def test_hub_to_browsers_evicts_stalled_rpc_without_blocking_others():
    pytest.importorskip("starlette")
    from gk.gateway import app as gw

    async def _run():
        hub = gw.Hub()
        hub.RPC_SEND_TIMEOUT = 0.05
        release = asyncio.Event()
        stalled = _StalledWS(release)
        healthy = _FastWS()
        hub.rpc.add(stalled)
        hub.rpc.add(healthy)

        await asyncio.wait_for(hub.to_browsers('{"topic":"scene","payload":{}}'), timeout=1.0)

        assert healthy.sent == ['{"topic":"scene","payload":{}}']
        assert healthy in hub.rpc
        assert stalled not in hub.rpc
        assert stalled.closed is True
        release.set()

    asyncio.run(_run())


def test_hub_to_layer_times_out_stalled_layer_write():
    pytest.importorskip("starlette")
    from gk.gateway import app as gw

    async def _run():
        hub = gw.Hub()
        hub.LAYER_SEND_TIMEOUT = 0.05
        release = asyncio.Event()
        stalled = _StalledWS(release)
        hub.layers["actions"] = stalled

        ok = await asyncio.wait_for(hub.to_layer("actions", '{"topic":"scene","payload":{}}'), timeout=1.0)
        assert ok is False
        release.set()

    asyncio.run(_run())
