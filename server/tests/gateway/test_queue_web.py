"""Gateway REST + WebSocket tests for /api/actions/queue and `action-queue` broadcasts."""
from __future__ import annotations

import json

import pytest

from gk.proto import envelope


def _reset_hub(gw) -> None:
    gw.hub.layers.clear()
    gw.hub.rpc.clear()
    gw.hub.last_queue = None
    gw.hub.last_actions = None
    gw.hub.last_run = None


def test_queue_rest_validation_and_offline_503():
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw

    _reset_hub(gw)
    client = tc.TestClient(gw.app, client=("127.0.0.1", 50000))

    r_get = client.get("/api/actions/queue")
    assert r_get.status_code == 200
    assert r_get.headers.get("cache-control") == "no-cache"
    assert r_get.json() == {"items": []}

    assert client.post("/api/actions/queue", json={}).status_code == 400
    assert client.post("/api/actions/queue", json={"proc": "   "}).status_code == 400
    assert client.post("/api/actions/queue", json={"proc": "road-clear", "args": ["bad"]}).status_code == 400

    # Actions service not connected -> 503 for mutations
    assert client.post("/api/actions/queue", json={"proc": "road-clear", "args": {"idol": "花海咲季"}}).status_code == 503
    assert client.delete("/api/actions/queue/q1").status_code == 503
    assert client.delete("/api/actions/queue").status_code == 503


def test_queue_rest_and_ws_forwarding():
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw

    _reset_hub(gw)
    client = tc.TestClient(gw.app, client=("127.0.0.1", 50000))

    with client.websocket_connect("/ws/bus?role=actions") as bus_ws:
        with client.websocket_connect("/ws/rpc") as rpc_ws:
            # Drain initial hello + layers
            hello = json.loads(rpc_ws.receive_text())
            assert hello["topic"] == "hello"
            layers = json.loads(rpc_ws.receive_text())
            assert layers["topic"] == "layers"
            assert layers["payload"].get("actions") is True

            # POST /api/actions/queue -> forwarded to actions bus
            r_post = client.post("/api/actions/queue", json={"proc": "road-clear", "args": {"idol": "花海咲季", "stage": "24"}})
            assert r_post.status_code == 200
            assert r_post.json()["ok"] is True

            bus_msg = json.loads(bus_ws.receive_text())
            assert bus_msg["topic"] == "action"
            assert bus_msg["payload"] == {"queue_add": "road-clear", "args": {"idol": "花海咲季", "stage": "24"}}

            # actions publishes action-queue -> cached by gateway and broadcast to /ws/rpc
            sample_items = [{
                "id": "q1",
                "proc": "road-clear",
                "label": "Road clear",
                "args": {"idol": "花海咲季", "stage": "24"},
                "queued_at": 1796800000.0,
            }]
            bus_ws.send_text(envelope("action-queue", {"items": sample_items}))

            rpc_msg = json.loads(rpc_ws.receive_text())
            assert rpc_msg["topic"] == "action-queue"
            assert rpc_msg["payload"] == {"items": sample_items}

            # GET /api/actions/queue returns cached snapshot
            r_get = client.get("/api/actions/queue")
            assert r_get.status_code == 200
            assert r_get.json() == {"items": sample_items}

            # Newly connected /ws/rpc client receives cached action-queue replay
            with client.websocket_connect("/ws/rpc") as rpc_ws2:
                replayed = [json.loads(rpc_ws2.receive_text()) for _ in range(3)]
                topics = [m["topic"] for m in replayed]
                assert "action-queue" in topics
                q_env = next(m for m in replayed if m["topic"] == "action-queue")
                assert q_env["payload"] == {"items": sample_items}

            # DELETE /api/actions/queue/q1 -> forwards queue_remove
            r_del = client.delete("/api/actions/queue/q1")
            assert r_del.status_code == 200
            assert r_del.json() == {"ok": True, "id": "q1"}
            del_msg = json.loads(bus_ws.receive_text())
            assert del_msg["topic"] == "action"
            assert del_msg["payload"] == {"queue_remove": "q1"}

            # DELETE /api/actions/queue -> forwards queue_clear
            r_clr = client.delete("/api/actions/queue")
            assert r_clr.status_code == 200
            assert r_clr.json() == {"ok": True}
            clr_msg = json.loads(bus_ws.receive_text())
            assert clr_msg["topic"] == "action"
            assert clr_msg["payload"] == {"queue_clear": True}

    # After actions disconnects, cached queue resets to empty
    assert client.get("/api/actions/queue").json() == {"items": []}
