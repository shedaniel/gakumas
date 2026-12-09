"""Road battle traces (gk.exam.traces) and their gateway routes: listing, safe lookup, config choice, replay."""
import json

import pytest

from gk.exam import stage, traces
from gk.exam.compiler import compile_catalogue, ensure_compiled, write_json

from tests.exam.test_emulator import CARDS, CONFIG

IDOL = "テスト"


def row(t, turn, hand, play, score, type_="vi", mult=200, statuses=None, **kw):
    return {"t": t, "turn": turn, "turns_left": 4 - turn, "type": type_, "mult": mult,
            "hud": {"hp": 30, "genki": 0, "score": score, "rivals": []}, "statuses": statuses, "hand": hand,
            "play": play, "ranked": [[play, 100.0], ["SKIP", 50.0]], "sim_before": {"score": score},
            "sim_after": {"score": score}, **kw}


ROWS = [
    row(1000, 1, ["hit", "imp", "genki"], "hit", 0, statuses={}, memset={"key": "A#0 + B#1"}),
    row(1010, 2, ["hit+", "genki", "big"], "genki", 20, "da", 300, statuses={}),
    row(1020, 2, ["hit+", "genki", "big"], "big", 20, "da", 300),          # the genki tap missed
    row(1500, 3, ["imp", "hit", "genki"], "hit", 200, "vo", 400, statuses={}),   # resumed after a cut
]


def write(d, name, rows):
    (d / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


@pytest.fixture
def data(tmp_path, monkeypatch):
    cards, _ = compile_catalogue({"kinds": {"card": CARDS}})
    write_json(tmp_path / "rules" / "cards.json", cards)
    monkeypatch.setenv("GK_RULES", str(tmp_path / "rules"))
    stages = tmp_path / "stages"
    stages.mkdir()
    (stages / f"{IDOL}-1.json").write_text(json.dumps(CONFIG, ensure_ascii=False))
    other = {**CONFIG, "turns": [{"type": "vo", "mult": 2.0}] * 3}   # the turn types do not fit
    (stages / f"{IDOL}-2.json").write_text(json.dumps(other, ensure_ascii=False))
    d = tmp_path / "traces"
    d.mkdir()
    write(d, f"{IDOL}-1-1796700000.jsonl", ROWS)
    write(d, f"{IDOL}-x-1796700100.jsonl", ROWS)
    write(d, f"{IDOL}-1-1796700200.jsonl", ROWS[:2])
    (d / f"{IDOL}-1-1796700200.config.json").write_text(json.dumps(ensure_compiled(CONFIG), ensure_ascii=False))
    (d / "stray.jsonl").write_text("{}\n")
    (tmp_path / "secret.jsonl").write_text(json.dumps(ROWS[0]) + "\n")
    monkeypatch.setattr(traces, "traces_dir", lambda: d)
    monkeypatch.setattr(stage, "stages_dir", lambda: stages)
    return tmp_path


def test_listing(data):
    got = traces.listing(data / "traces")
    assert [x["name"] for x in got] == [f"{IDOL}-1-1796700200.jsonl", f"{IDOL}-x-1796700100.jsonl",
                                        f"{IDOL}-1-1796700000.jsonl"]   # newest first, stray.jsonl left out
    full, x, cut = got[2], got[1], got[0]
    assert full["stage"] == 1 and x["stage"] is None and full["complete"] and not cut["complete"]
    assert (full["rows"], full["turns"], full["total_turns"], full["last_turn"]) == (4, 3, 3, 3)
    assert full["last_hud"] == 200 and full["memset"] == "A#0 + B#1" and full["resumes"] == 1
    assert cut["config"] and not full["config"]


def test_find_is_safe(data):
    d = data / "traces"
    assert traces.find(d, f"{IDOL}-1-1796700000") == traces.find(d, f"{IDOL}-1-1796700000.jsonl") is not None
    for bad in ("../secret.jsonl", "../secret", "stray", f"../traces/{IDOL}-1-1796700000.jsonl",
                f"{IDOL}-1-9.jsonl", "", "/etc/passwd"):
        assert traces.find(d, bad) is None


def test_config_choice(data):
    d, st = data / "traces", data / "stages"
    for name, source, key in ((f"{IDOL}-1-1796700200.jsonl", "snapshot", None),
                              (f"{IDOL}-1-1796700000.jsonl", "stage", f"{IDOL}-1"),
                              (f"{IDOL}-x-1796700100.jsonl", "guess", f"{IDOL}-1")):
        p = traces.find(d, name)
        cfg, info = traces.config_for(p, traces.read_rows(p), st)
        assert (info["source"], info["key"]) == (source, key) and cfg["deck"]
        assert [c["key"] for c in info["candidates"]] == [f"{IDOL}-1", f"{IDOL}-2"]
        assert [c["fit"] for c in info["candidates"]] == [True, False]
    p = traces.find(d, f"{IDOL}-x-1796700100.jsonl")
    _, info = traces.config_for(p, traces.read_rows(p), st, f"{IDOL}-2")
    assert info["source"] == "chosen" and info["note"]
    with pytest.raises(KeyError):
        traces.config_for(p, traces.read_rows(p), st, "../secret")
    (st / f"{IDOL}-1.json").unlink()
    cfg, info = traces.config_for(p, traces.read_rows(p), st)
    assert cfg is None and info["source"] == "none"


def test_replay_follows_the_trace_and_is_deterministic(data):
    d, st = data / "traces", data / "stages"
    a = traces.replay_trace(d, st, f"{IDOL}-1-1796700000")
    b = traces.replay_trace(d, st, f"{IDOL}-1-1796700000")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    steps = a["steps"]
    assert len(steps) == 4 and [s["card"] for s in steps] == ["hit", None, "big", "hit"]
    assert [s["engine"]["after"] for s in steps] == [20, 20, 200, 240]   # 10×2, missed tap, 60×3, 10×4
    assert a["final"] == {"engine": 240, "done": True, "game": None} and a["marks"] == []
    assert all(s["landed"] is None and s["hand_partial"] is None for s in steps)   # an old trace: not recorded
    first = steps[0]
    assert sorted(c["name"] for c in first["view"]["hand"]) == ["genki", "hit", "imp"]
    assert first["played"] == next(c["inst"] for c in first["view"]["hand"] if c["name"] == "hit")
    assert first["ranking"][0]["action"] == first["played"] and first["ranking"][1]["action"] == "skip"
    assert any("missed tap" in n["text"] for n in steps[1]["notes"])
    assert any(n["kind"] == "resume" for n in steps[3]["notes"])
    assert steps[3]["status_cmp"] == [] and steps[2]["status_cmp"] is None
    assert [e["kind"] for e in a["log"]][-2:] == ["turn_end", "end"]
    assert a["config"]["source"] == "stage" and a["summary"]["complete"]


def test_session_at_a_step(data):
    s = traces.session_at(data / "traces", data / "stages", f"{IDOL}-1-1796700000", 2)
    v = s.view()
    assert v["turn"] == 2 and v["score"] == 20 and sorted(c["name"] for c in v["hand"]) == ["big", "genki", "hit+"]
    big = next(c for c in v["hand"] if c["name"] == "big")
    s.play(big["inst"])
    assert s.view()["score"] == 200
    with pytest.raises(traces.TraceError):
        traces.session_at(data / "traces", data / "stages", f"{IDOL}-1-1796700000", 9)


def test_routes(data):
    starlette = pytest.importorskip("starlette.testclient")
    from gk.gateway.app import app
    c = starlette.TestClient(app)
    got = c.get("/api/road/traces").json()
    assert len(got) == 3 and got[0]["config"]
    name = f"{IDOL}-1-1796700000.jsonl"
    r = c.get(f"/api/road/traces/{name}").json()
    assert r["name"] == name and len(r["rows"]) == 4
    assert "rows" not in c.get("/api/road/traces/..%2Fsecret.jsonl").text
    for bad in ("..secret.jsonl", "stray", "nope"):
        assert c.get(f"/api/road/traces/{bad}").status_code == 404
        assert c.post(f"/api/road/traces/{bad}/replay", json={}).status_code == 404
    r = c.post(f"/api/road/traces/{name}/replay", json={}).json()
    assert r["final"]["engine"] == 240 and len(r["steps"]) == 4
    r = c.post(f"/api/road/traces/{IDOL}-x-1796700100/replay", json={"config": f"{IDOL}-2"}).json()
    assert r["config"]["source"] == "chosen"
    assert c.post(f"/api/road/traces/{name}/replay", json={"config": "nope"}).status_code == 404
    v = c.post(f"/api/road/traces/{name}/session", json={"step": 2}).json()
    assert v["turn"] == 2 and v["config"]["deck"]
    assert c.get(f"/api/exam/sessions/{v['id']}").json()["score"] == 20
    assert c.post(f"/api/road/traces/{name}/session", json={"step": "2"}).status_code == 400


NEW = [   # a trace with the 2026-12-10 fields: hand_count / hand_partial, prev_landed, ranked p10 / p90, marks
    row(1000, 1, ["hit", "imp", "genki"], "hit", 0, statuses={}, hand_count=3, hand_partial=False),
    row(1010, 2, ["hit+", "genki"], "genki", 20, "da", 300, statuses={}, hand_count=3, hand_partial=True,
        prev_landed=True, ranked=[["genki", 230, 200, 260], ["SKIP", 210, None, None]]),
    {"kind": "resume", "t": 1400, "turn": 3, "turns_left": 1, "replayed": 2, "config": "snapshot", "note": None,
     "prev_landed": None},
    row(1500, 3, ["imp", "hit", "genki"], "hit", 200, "vo", 400, statuses={}, hand_count=3, hand_partial=False),
    {"kind": "final", "t": 1600, "turn": 3, "result": "合格", "score": 241, "rank": 1, "rivals": [200, 150],
     "mirror": 240, "prev_landed": None},
]


def test_marks_and_new_fields(data):
    d, st = data / "traces", data / "stages"
    name = f"{IDOL}-1-1796700300.jsonl"
    write(d, name, NEW)
    rows, marks = traces.read_file(d / name)
    assert len(rows) == 3 and traces.read_rows(d / name) == rows
    assert [(k["kind"], k["at"]) for k in marks] == [("resume", 2), ("final", 3)]
    assert [traces.landed(rows, marks, i) for i in range(3)] == [True, None, None]
    assert traces.resumes(rows, marks) == [2]
    summ = traces.summarize(d / name, rows, marks)
    assert summ["resumes"] == 1 and summ["partial_hands"] == 1 and summ["missed"] == 0
    assert summ["final"] == {"result": "合格", "score": 241, "rank": 1, "rivals": [200, 150], "mirror": 240, "t": 1600}
    a = traces.replay_trace(d, st, name)
    steps = a["steps"]
    assert [s["landed"] for s in steps] == [True, None, None]
    assert [s["hand_count"] for s in steps] == [3, 3, 3] and steps[1]["hand_partial"] is True
    assert steps[1]["ranking"][0] | {"action": 0} == {"action": 0, "name": "genki", "mean": 230, "rollouts": 0,
                                                       "p10": 200, "p90": 260}
    assert steps[1]["ranking"][1]["p10"] is None and steps[0]["ranking"][0]["p10"] is None
    assert any(n["kind"] == "read" and "2 of 3" in n["text"] for n in steps[1]["notes"])
    assert any(n["kind"] == "resume" and "2 rows replayed" in n["text"] for n in steps[2]["notes"])
    assert a["final"]["game"]["score"] == 241 and a["log"][-1]["kind"] == "result"
    assert [k["kind"] for k in a["marks"]] == ["resume", "final"]
    starlette = pytest.importorskip("starlette.testclient")
    from gk.gateway.app import app
    r = starlette.TestClient(app).get(f"/api/road/traces/{name}").json()
    assert len(r["rows"]) == 3 and [k["at"] for k in r["marks"]] == [2, 3] and r["summary"]["final"]["rank"] == 1


def test_a_tap_the_next_read_did_not_confirm(data):
    d, st = data / "traces", data / "stages"
    name = f"{IDOL}-1-1796700400.jsonl"
    write(d, name, [NEW[0], {**NEW[1], "prev_landed": False}])
    a = traces.replay_trace(d, st, name)
    assert a["steps"][0]["landed"] is False and a["summary"]["missed"] == 1
    assert any(n["kind"] == "landed" for n in a["steps"][0]["notes"])


def test_misplay_contradicted_by_the_hands_is_ignored():
    row = {"turn": 1, "hand": ["表情の基本", "スポットライト+", "大胆不敵+"], "play": "大胆不敵+",
           "choices": [["copy_hand_bottom", "なし"]]}
    nxt = {"turn": 1, "hand": ["表情の基本", "スポットライト+"],
           "misplay": {"meant": "大胆不敵+", "played": "表情の基本", "choices": [["copy_hand_bottom", "x"]]}}
    assert traces.played(row, nxt) == "大胆不敵+"
    assert traces.answers(row, nxt) == (None,)
    nxt2 = {**nxt, "hand": ["スポットライト+", "大胆不敵+"]}
    assert traces.played(row, nxt2) == "表情の基本"
    assert traces.answers(row, nxt2) == ("x",)
    assert traces.played(row, {**nxt, "turn": 2}) == "表情の基本"
    assert traces.played(row, {**nxt, "hand_partial": True}) == "表情の基本"


def test_hand_read_of_a_base_card_spelt_with_kanji_one(tmp_path, monkeypatch):
    # P図鑑 spells the base card ドリーマ一 (kanji 一); the hand read matched the battle's 「ドリーマー」 to the + card
    from tests.exam.test_emulator import entry
    cards, _ = compile_catalogue({"kinds": {"card": [entry(0, "ドリーマ一", ["好印象+1"], card_type="mental"),
                                                     entry(1, "ドリーマー+", ["好印象+4"], card_type="mental"),
                                                     entry(2, "hit", ["パラメータ+10"])]}})
    write_json(tmp_path / "rules" / "cards.json", cards)
    monkeypatch.setenv("GK_RULES", str(tmp_path / "rules"))
    m = traces.Mirror(ensure_compiled({**CONFIG, "deck": ["ドリーマ一", "hit"], "custom": {}, "events": {}}), 1)
    hand = m.sync_hand(["ドリーマー+", "hit"])
    assert [m.s.cards[x].name for x in hand] == ["ドリーマ一", "hit"]
    assert m.s.cards[traces.in_hand(m.s, hand, "ドリーマー+")].name == "ドリーマ一"
    m = traces.Mirror(ensure_compiled({**CONFIG, "deck": ["ドリーマ一", "ドリーマー+"], "custom": {}, "events": {}}), 1)
    assert [m.s.cards[x].name for x in m.sync_hand(["ドリーマー+"])] == ["ドリーマー+"]


def test_pile_name():
    held = {"虹色ドリーマ一", "シュプレヒコール+", "hit"}
    assert traces._pile_name("虹色ドリーマー", held) == "虹色ドリーマ一"
    assert traces._pile_name("虹色ドリーマー+", held) == "虹色ドリーマ一"
    assert traces._pile_name("シュプレヒコール", held) == "シュプレヒコール+"
    assert traces._pile_name("hit+", held) == "hit+"


def test_session_sends_custom_records_as_lines(data):
    starlette = pytest.importorskip("starlette.testclient")
    from gk.gateway.app import app
    rec = {"effects": [{"kind": "value", "line": "パラメータ+40", "to": "パラメータ+60"}], "source": "master"}
    name = f"{IDOL}-1-1796700300"
    write(data / "traces", f"{name}.jsonl", ROWS[:2])
    (data / "traces" / f"{name}.config.json").write_text(
        json.dumps(ensure_compiled({**CONFIG, "custom": {"big": rec}}), ensure_ascii=False))
    v = starlette.TestClient(app).post(f"/api/road/traces/{name}.jsonl/session", json={"step": 1}).json()
    assert v["config"]["custom"] == {"big": ["パラメータ+60"]} and v["config"]["custom_effects"] == {"big": rec}


def dial(agent, left, type_="vi", play="hit"):
    return {"turn": agent, "turns_left": left, "type": type_, "hud": {"score": 0}, "hand": [play], "play": play}


def placed(rows):
    return [r["turn"] for r in traces.game_turns(rows)]


def test_game_turns_ignore_a_hand_change_under_a_held_dial():
    # a missed tap read as an added turn at T2: the agent ran one ahead from there; the dial did not
    rows = [dial(1, 5), dial(2, 4), dial(3, 4), dial(4, 3), dial(5, 2), dial(6, 1)]
    assert placed(rows) == [1, 2, 2, 3, 4, 5]
    assert [r["turn_agent"] for r in traces.game_turns(rows)] == [1, 2, 3, 4, 5, 6]


def test_game_turns_take_the_agents_changes_when_the_dial_agrees():
    # a stale dial at T3 (read 4 for 3): the dial then moved two turns and the agent saw two changes
    assert placed([dial(1, 5), dial(2, 4), dial(3, 4), dial(4, 2)]) == [1, 2, 3, 4]


def test_game_turns_take_a_new_turn_type_as_a_new_turn():
    rows = [dial(1, 5, "vo"), dial(2, 4, "vo"), dial(3, 4, "da"), dial(3, 4, "da"), dial(4, 3, "da")]
    assert placed(rows) == [1, 2, 3, 3, 3]


def test_game_turns_count_the_added_turns_after_the_schedule():
    rows = [dial(1, 3), dial(2, 2), dial(3, 1), dial(4, 1), dial(5, 1)]
    assert placed(rows) == [1, 2, 3, 4, 5]
    assert traces.scheduled_turns(traces.game_turns(rows)) == 3
    assert traces.total_turns(traces.game_turns(rows)) == 5


def test_game_turns_keep_a_resumed_trace_in_the_schedules_count():
    rows = [dial(1, 16), dial(2, 15), dial(3, 15, play="redraw"), dial(4, 14), dial(13, 5), dial(12, 5), dial(13, 4)]
    assert placed(rows) == [1, 2, 2, 3, 12, 12, 13]


def test_read_file_gives_the_games_turns(tmp_path):
    write(tmp_path, "t.jsonl", [dial(1, 3), dial(2, 3), dial(3, 2)])
    rows, _ = traces.read_file(tmp_path / "t.jsonl")
    assert [r["turn"] for r in rows] == [1, 1, 2]


def test_only_a_row_past_the_schedule_at_dial_one_adds_a_turn(data):
    m = traces.Mirror(ensure_compiled(CONFIG), 1)
    m.observe_turn({"turn": 2, "turns_left": 3, "type": "da"})   # a stale dial (2 left at T2)
    assert m.s.max_turns == 3 and len(m.s.mults) == 3
    m.observe_turn({"turn": 4, "turns_left": 1, "type": "vo"})   # a turn added after the schedule
    assert m.s.max_turns == 4 and len(m.s.mults) == len(m.s.turn_types) == 4
