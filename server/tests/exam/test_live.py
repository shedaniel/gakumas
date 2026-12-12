"""Live battle feed (gk.exam.live): a real battle's mirror in the emulator's shapes, and the gateway's copy."""
import asyncio
import json
import random

import pytest
from test_emulator import cfg, zukan  # noqa: F401  (zukan: the fake rule DB, autouse)

from gk.exam import live, search, stage
from gk.exam.sim import REST, apply

SESSION_ONLY = {"id", "seed", "log", "can_undo", "timeline", "projection"}


def feed_for(config, sent):
    async def send(text):
        sent.append(json.loads(text))
    return live.LiveFeed("road", config, stage.stage_turns(config), idol="テスト", stage_no=1, send=send)


def test_session_view_is_battle_view_plus_session_fields():
    s = stage.Session(cfg(), seed=1)
    v = s.view()
    bv = stage.battle_view(s.state, s.config, s.stage, s._items, s._entries, s._unparsed)
    assert v.keys() == bv.keys() | SESSION_ONLY
    assert {k: v[k] for k in bv} == bv


def test_rank_rows_takes_plain_evaluate_stats():
    s, _ = stage.build(cfg(), seed=2)
    stats = search.evaluate(s.copy(), 1.0, random.Random(1), max_rollouts=60)
    rows = stage.rank_rows(s, stats)
    assert rows[0]["mean"] >= rows[-1]["mean"]
    assert {"action", "name", "mean", "rollouts", "p10", "p50", "p90", "sd", "se"} <= rows[0].keys()
    assert stage.prediction(rows[0]) == {k: rows[0][k] for k in stage.PRED_KEYS}
    assert stage.prediction({"mean": 1, "rollouts": 0}) is None


def test_a_battle_through_the_feed():
    config = cfg()
    s, rng = stage.build(config, seed=3)
    sent = []
    f = feed_for(config, sent)

    async def go():
        await f.emit(f.start, s)
        moves = 0
        while not s.done:
            stats = search.evaluate(s.copy(), 1.0, random.Random(moves), max_rollouts=40)
            a = search.best(stats)
            await f.emit(f.decide, s, stats, a, 0.01)
            if moves == 0:  # a tap that did not land: decided again, the first decision is dropped
                await f.emit(f.decide, s, stats, a, 0.01)
            await f.emit(f.played, s, a)
            apply(s, a, rng)
            if s.turn_over and not s.done:
                from gk.exam.sim import end_turn
                end_turn(s, rng)
            moves += 1
        await f.emit(f.end, s, result="合格", rank=1)
        return moves

    moves = asyncio.run(go())
    assert all(m["topic"] == "exam-live" for m in sent)
    first, mid, last = sent[0]["payload"], sent[1]["payload"], sent[-1]["payload"]
    assert first["active"] and first["source"] == "road" and first["recommend"] is None and first["history"] == []
    assert first["view"].keys() == stage.Session(config, seed=1).view().keys() | {"turn_over"}  # live only
    assert first["idol"] == "テスト" and first["stage"] == 1
    assert mid["recommend"]["ranked"] and mid["recommend"]["took"] == 0.01
    assert mid["played"]["action"] == mid["recommend"]["ranked"][0]["action"] and mid["played"]["best"]
    h = mid["history"][-1]
    assert h["pending"] and h["predicted"] == mid["recommend"]["ranked"][0]["mean"] and h["p10"] <= h["p90"]
    assert mid["view"]["timeline"][-1]["pred"]["mean"] == h["predicted"]
    assert not last["active"] and last["result"] == "合格" and last["rank"] == 1 and last["score"] == s.score
    assert len(last["history"]) == moves and [x["move"] for x in last["history"]] == list(range(moves))
    assert not any(x["pending"] for x in last["history"])
    assert len(last["view"]["timeline"]) == moves + 1
    assert [x["kind"] for x in last["view"]["log"]] == ["rest" if x["action"] == "skip" else "play"
                                                        for x in last["history"]]


def test_a_fallback_play_drops_the_prediction():
    s, _ = stage.build(cfg(), seed=4)
    f = live.LiveFeed("road", cfg(), stage.stage_turns(cfg()))
    stats = search.evaluate(s.copy(), 1.0, random.Random(0), max_rollouts=30)
    a = next(x for x in stats if x != REST)
    f.decide(s, stats, a)
    f.played(s, REST)
    h = f.history[-1]
    assert h["action"] == "skip" and h["predicted"] is None and not h["pending"] and not f.last_played["best"]


def test_feed_failures_never_raise():
    s, _ = stage.build(cfg(), seed=5)

    async def broken(_text):
        raise OSError("bus down")

    f = live.LiveFeed("produce", cfg(), stage.stage_turns(cfg()), send=broken)

    async def go():
        await f.emit(f.start, s)
        await f.emit(f.decide, s, {}, 9999)          # an action the state does not have
        await f.emit(f.end, None, result="failed")

    asyncio.run(go())
    assert not f.active


def test_gateway_serves_and_replays_the_feed():
    starlette = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw
    from gk.proto import envelope

    c = starlette.TestClient(gw.app)
    gw.hub.last_exam_live = None
    assert c.get("/api/exam/live").json() == live.idle()
    payload = {"active": True, "source": "road", "view": {"turn": 1}, "history": []}
    gw.hub.last_exam_live = json.loads(envelope("exam-live", payload))
    try:
        assert c.get("/api/exam/live").json() == payload
        with c.websocket_connect("/ws/rpc") as ws:
            topics = [json.loads(ws.receive_text())["topic"] for _ in range(3)]
            assert topics[:2] == ["hello", "layers"] and topics[2] == "exam-live"
    finally:
        gw.hub.last_exam_live = None


def test_decide_carries_the_projection():
    config = cfg()
    s, _ = stage.build(config, seed=4)
    f = feed_for(config, [])
    stats = search.evaluate(s.copy(), 1.0, random.Random(2), max_rollouts=40, workers=1)
    a = search.best(stats)
    p = f.decide(s, stats, a)["view"]["projection"]
    assert p["action"] == ("skip" if a == REST else a) and p["turns"][0]["turn"] == s.turn
    assert p["turns"][-1]["turn"] == s.max_turns
    assert f.end(s, result="合格")["view"]["projection"] is None


def test_envelope_drops_nan():
    import json

    from gk.proto import envelope
    msg = json.loads(envelope("t", {"a": float("nan"), "b": [1.0, float("inf")], "c": 2}))
    assert msg["payload"] == {"a": None, "b": [1.0, None], "c": 2}


def test_live_drink_forecast_survives_decisions_and_end():
    config = cfg()
    forecast = {"drinks": ["ブーストエキス"], "exam_kind": "final", "drink_values": [29.]}
    config["drink_reserve"] = forecast
    s, _ = stage.build(config, seed=2)
    feed = feed_for(config, [])
    stats = search.Stats({REST: (100, 2)})
    stats.objective = "lesson"
    stats.value = {REST: 100.000157}
    start = feed.start(s)
    decision = feed.decide(s, stats, REST)
    assert decision["recommend"]["objective"] == "lesson"
    assert decision["recommend"]["ranked"][0]["value"] == 100.000157
    for payload in (start, decision, feed.end(s, result="CLEAR")):
        assert payload["drink_reserve"] == forecast
