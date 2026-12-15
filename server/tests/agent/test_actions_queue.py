"""Unit tests for the FIFO action run queue in gk.agent.actions."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from gk.agent import actions as act
from gk.config import Config


class DummyWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    def by_topic(self, topic: str) -> list[dict]:
        return [m["payload"] for m in self.sent if m.get("topic") == topic]


def _make_actions(tmp_path: Path) -> tuple[act.Actions, DummyWS]:
    cfg = Config(root=tmp_path, data=tmp_path / "data")
    svc = act.Actions(cfg)
    ws = DummyWS()
    svc.ws = ws  # type: ignore[assignment]
    svc.game = {"state": "running", "pid": 1234}
    return svc, ws


async def _wait_for(pred, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.01)


def test_queue_add_idle_starts_immediately(tmp_path: Path, monkeypatch):
    async def _run():
        started: list[dict] = []

        async def fast_proc(r: act.Run) -> str:
            started.append(dict(r.args))
            return "ok"

        proc = act.Procedure("demo", "Demo", fast_proc, (act.Param("idol", "Idol", "咲季"),))
        monkeypatch.setattr(act, "PROCEDURES", [proc])

        svc, ws = _make_actions(tmp_path)
        await svc._on({"topic": "action", "payload": {"queue_add": "demo", "args": {"idol": "手毬"}}})
        assert svc.task is not None
        await svc.task

        assert started == [{"idol": "手毬"}]
        assert list(svc.queue) == []
        queues = ws.by_topic("action-queue")
        assert queues and queues[-1] == {"items": []}
        runs = ws.by_topic("action-run")
        assert any(r["proc"] == "demo" and r["state"] == "done" for r in runs)

    asyncio.run(_run())


def test_queue_add_while_busy_and_auto_advance(tmp_path: Path, monkeypatch):
    async def _run():
        gate = asyncio.Event()
        order: list[str] = []

        async def gated_proc(r: act.Run) -> str:
            order.append(r.args["name"])
            if r.args["name"] == "first":
                await gate.wait()
            return f"ran {r.args['name']}"

        proc = act.Procedure("job", "Job", gated_proc, (act.Param("name", "Name", ""),))
        monkeypatch.setattr(act, "PROCEDURES", [proc])

        svc, ws = _make_actions(tmp_path)
        await svc._on({"topic": "action", "payload": {"run": "job", "args": {"name": "first"}}})
        await _wait_for(lambda: order == ["first"])

        await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": "second"}}})
        await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": "third"}}})

        assert [item["args"]["name"] for item in svc.queue] == ["second", "third"]
        assert ws.by_topic("action-queue")[-1]["items"][0]["proc"] == "job"
        assert len(ws.by_topic("action-queue")[-1]["items"]) == 2

        # Release first job; second and third should auto-advance in FIFO order.
        gate.set()
        await _wait_for(lambda: order == ["first", "second", "third"] and not svc._is_busy())

        assert list(svc.queue) == []
        assert ws.by_topic("action-queue")[-1] == {"items": []}

    asyncio.run(_run())


def test_queue_remove_and_clear_do_not_kill_active(tmp_path: Path, monkeypatch):
    async def _run():
        gate = asyncio.Event()
        ran: list[str] = []

        async def gated_proc(r: act.Run) -> str:
            ran.append(r.args["name"])
            if r.args["name"] == "first":
                await gate.wait()
            return "ok"

        proc = act.Procedure("job", "Job", gated_proc, (act.Param("name", "Name", ""),))
        monkeypatch.setattr(act, "PROCEDURES", [proc])

        svc, ws = _make_actions(tmp_path)
        await svc._on({"topic": "action", "payload": {"run": "job", "args": {"name": "first"}}})
        await _wait_for(lambda: ran == ["first"])

        for n in ("second", "third", "fourth"):
            await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": n}}})

        ids = [item["id"] for item in svc.queue]
        assert len(ids) == 3

        # Remove middle item
        await svc._on({"topic": "action", "payload": {"queue_remove": ids[1]}})
        assert [item["args"]["name"] for item in svc.queue] == ["second", "fourth"]
        assert svc._is_busy()

        # Unknown id is a no-op
        assert await svc.queue_remove("does-not-exist") is False

        # Clear remaining queue without killing active run
        await svc._on({"topic": "action", "payload": {"queue_clear": True}})
        assert list(svc.queue) == []
        assert svc._is_busy()
        assert ws.by_topic("action-queue")[-1] == {"items": []}

        gate.set()
        assert svc.task is not None
        await svc.task
        assert ran == ["first"]

    asyncio.run(_run())


def test_cancel_keeps_queue_by_default_and_advances(tmp_path: Path, monkeypatch):
    async def _run():
        gate = asyncio.Event()
        ran: list[str] = []

        async def gated_proc(r: act.Run) -> str:
            ran.append(r.args["name"])
            if r.args["name"] == "first":
                await gate.wait()
            return "ok"

        proc = act.Procedure("job", "Job", gated_proc, (act.Param("name", "Name", ""),))
        monkeypatch.setattr(act, "PROCEDURES", [proc])

        svc, ws = _make_actions(tmp_path)
        await svc._on({"topic": "action", "payload": {"run": "job", "args": {"name": "first"}}})
        await _wait_for(lambda: ran == ["first"])
        await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": "second"}}})

        # Manual cancel with default clear_queue=False skips first and runs second.
        await svc._on({"topic": "action", "payload": {"cancel": True}})
        await _wait_for(lambda: ran == ["first", "second"] and not svc._is_busy())
        assert list(svc.queue) == []
        runs = ws.by_topic("action-run")
        assert any(r["args"]["name"] == "first" and r["state"] == "cancelled" for r in runs)
        assert any(r["args"]["name"] == "second" and r["state"] == "done" for r in runs)

    asyncio.run(_run())


def test_cancel_with_clear_queue_stops_everything(tmp_path: Path, monkeypatch):
    async def _run():
        gate = asyncio.Event()
        ran: list[str] = []

        async def gated_proc(r: act.Run) -> str:
            ran.append(r.args["name"])
            if r.args["name"] == "first":
                await gate.wait()
            return "ok"

        proc = act.Procedure("job", "Job", gated_proc, (act.Param("name", "Name", ""),))
        monkeypatch.setattr(act, "PROCEDURES", [proc])

        svc, _ws = _make_actions(tmp_path)
        await svc._on({"topic": "action", "payload": {"run": "job", "args": {"name": "first"}}})
        await _wait_for(lambda: ran == ["first"])
        await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": "second"}}})
        await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": "third"}}})

        await svc._on({"topic": "action", "payload": {"cancel": True, "clear_queue": True}})
        assert svc.task is not None
        await svc.task

        assert list(svc.queue) == []
        assert ran == ["first"]

    asyncio.run(_run())


def test_game_abort_preserves_queue_without_draining(tmp_path: Path, monkeypatch):
    async def _run():
        gate = asyncio.Event()
        ran: list[str] = []

        async def gated_proc(r: act.Run) -> str:
            ran.append(r.args["name"])
            await gate.wait()
            return "ok"

        proc = act.Procedure("job", "Job", gated_proc, (act.Param("name", "Name", ""),))
        monkeypatch.setattr(act, "PROCEDURES", [proc])

        svc, _ws = _make_actions(tmp_path)
        await svc._on({"topic": "action", "payload": {"run": "job", "args": {"name": "first"}}})
        await _wait_for(lambda: ran == ["first"])
        await svc._on({"topic": "action", "payload": {"queue_add": "job", "args": {"name": "second"}}})

        # Game stops mid-run: active run aborts, queued item stays pending instead of burning through.
        await svc._on({"topic": "status", "payload": {"game": {"state": "stopped", "pid": None}}})
        assert svc.task is not None
        await svc.task

        assert ran == ["first"]
        assert [item["args"]["name"] for item in svc.queue] == ["second"]

    asyncio.run(_run())


def test_actions_run_sent_raises_only_on_explicit_false():
    from types import SimpleNamespace

    dummy = SimpleNamespace(tapped_at=123.0, produce_evidence=None)
    act.Run._sent(dummy, "tap", True)
    act.Run._sent(dummy, "tap", None)
    with pytest.raises(act.Failed, match="not delivered"):
        act.Run._sent(dummy, "tap", False)
