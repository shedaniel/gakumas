"""Controller-stop watcher smoke tests, with no real gateway or game needed."""
import asyncio
from pathlib import Path
import runpy


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/agent/watch_produce_stop.py"))
Watch = MODULE["Watch"]


def action(state="running", started=20, reason="starting", proc="produce-play"):
    return {"topic": "action-run", "payload": dict(proc=proc, id=1, started=started,
                                                    state=state, steps=[{"text": reason}])}


def details(updated=21, **extra):
    return {"topic": "produce", "payload": {"updated": updated, "run_id": "current", "week": 7,
                                             "screen": "lesson", **extra}}


def test_before_persistence_failure_cannot_wait_for_missing_produce_json():
    w = Watch(cutoff=10)
    assert w.event(action("failed", 5)) is None
    assert w.event(action("failed", reason="missing evidence")) is None
    assert w.event(details(updated=3)) is None
    result = w.timeout(w.ended + 1, 60)
    assert result["state"] == "failed" and result["reason"] == "missing evidence"
    assert "run_id" not in result


def test_cached_safe_stop_attaches_produce_context():
    w = Watch()
    assert w.event(action("done", reason="stopped safely: incomplete inventory")) is None
    result = w.event(details(active=False, status="stopped"))
    assert result["state"] == "stopped" and result["week"] == 7
    assert result["screen"] == "lesson"


def test_reused_action_id_and_disconnected_layer_alert():
    w = Watch()
    assert w.event(action()) is None
    assert w.event(action(started=30))["state"] == "replaced"
    assert w.event(dict(topic="layers", payload={}))["state"] == "unavailable"


def test_quiet_status_is_advisory_and_inactive_is_terminal():
    w = Watch()
    assert w.timeout(w.activity+4, 120)["state"] == "idle"
    assert w.event(action()) is None
    assert w.timeout(w.activity+121, 120)["state"] == "quiet"
    assert w.event(details(active=False, status="guard_blocked")) is None
    assert w.timeout(w.activity+2, 120)["state"] == "guard_blocked"


def test_listener_only_receives_and_finishes_cleanly(monkeypatch):
    class Reader:
        reports = iter([action(), details(active=True, status="running"),
                        details(active=False, status="done"), action("done", reason="finished")])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def recv(self):
            import json
            return json.dumps(next(self.reports))

    monkeypatch.setattr(MODULE["websockets"], "connect", lambda *a, **kw: Reader())
    assert asyncio.run(MODULE["watch"](False, 120))["state"] == "done"
