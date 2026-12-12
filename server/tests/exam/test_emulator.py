"""Exam emulator (gk.exam.stage) and its gateway routes, on a small fake P図鑑 catalogue compiled to rules."""
import json
import time

import pytest

from gk.exam import stage
from gk.exam.compiler import compile_catalogue, ensure_compiled, write_json


def entry(i, name, lines, cost=2, card_type="active"):
    return {"id": i, "name": name, "effects": lines, "tags": [], "type": "センス", "upgraded": name.endswith("+"),
            "icon": f"icons/card/{i:04d}.png",
            "card": {"card_type": card_type, "cost": {"kind": "stamina", "value": cost}, "rarity": "R"}}


CARDS = [
    entry(0, "hit", ["パラメータ+10"]),
    entry(1, "hit+", ["パラメータ+15"]),
    entry(2, "imp", ["好印象+4"], card_type="mental"),
    entry(3, "genki", ["元気+5"], cost=1),
    entry(4, "big", ["パラメータ+40"], cost=8),
]

CONFIG = {
    "idol": "テスト", "stage": 1, "saved": 0, "stamina": 30, "pass_rank": 3, "from_turn": 1,
    "turns": [{"type": "vi", "mult": 2.0}, {"type": "da", "mult": 3.0}, {"type": "vo", "mult": 4.0}],
    "events": {"2": "好印象が3以上の場合、好印象+5"},
    "items": [], "extra_draw": 0,
    "deck": ["hit", "hit+", "imp", "genki", "big", "hit", "imp", "genki"],
    "custom": {"big": ["パラメータ+60"]},
}


@pytest.fixture(autouse=True)
def zukan(tmp_path, monkeypatch):
    cards, items = compile_catalogue({"kinds": {"card": CARDS}})
    write_json(tmp_path / "rules" / "cards.json", cards)
    monkeypatch.setenv("GK_RULES", str(tmp_path / "rules"))
    stages = tmp_path / "stages"
    stages.mkdir()
    (stages / "テスト-1.json").write_text(json.dumps(CONFIG, ensure_ascii=False))   # text only: the gateway compiles
    monkeypatch.setattr(stage, "stages_dir", lambda: stages)


def cfg(**kw):
    return ensure_compiled({**CONFIG, **kw})


def test_build_and_view():
    s = stage.Session(cfg(), seed=1)
    v = s.view()
    assert v["turn"] == 1 and v["max_turns"] == 3 and v["current_type"] == "vi" and v["stamina"] == 30
    assert len(v["hand"]) == 3 and len(v["deck"]) == 5
    assert v["events_ahead"] == [{"turn": 2, "text": CONFIG["events"]["2"], "rule_text": "if impression>=3: gain impression +5",
                                   "rules": [{"do": "if", "cond": {"test": "res", "res": "impression", "value": 3},
                                              "then": [{"do": "gain", "res": "impression", "amount": 5}]}]}]
    big = [c for c in s.state.cards if c.name == "big"][0]
    assert big.lines == ("パラメータ+60",)                 # custom lines replace the P図鑑 text
    h = v["hand"][0]
    assert h["icon"].startswith("/zukan/icons/card/") and h["preview"] is not None
    assert h["rules"] and h["rule_text"].startswith("cost ")       # the logic next to the source text


def test_unknown_card_is_a_config_error():
    with pytest.raises(stage.ConfigError):
        stage.Session(cfg(deck=["nope"]))


def test_play_logs_and_undo():
    s = stage.Session(cfg(), seed=1)
    s.set_hand(["hit", "imp", "genki"])
    hit = next(c for c in s.view()["hand"] if c["name"] == "hit")
    assert hit["preview"]["score_gain"] == 20                 # 10 × 2.0
    imp = next(c for c in s.view()["hand"] if c["name"] == "imp")
    assert (imp["preview"]["score_gain"], imp["preview"]["turn_end_gain"]) == (0, 8)
    s.play(hit["inst"])
    v = s.view()
    assert v["score"] == 20 and v["turn"] == 2              # one play a turn: the turn ended by itself
    assert [e["kind"] for e in v["log"]][-4:] == ["play", "turn_end", "turn", "event"]
    s.undo()
    v = s.view()
    assert v["score"] == 0 and v["turn"] == 1 and sorted(c["name"] for c in v["hand"]) == ["genki", "hit", "imp"]
    s.undo()                                                  # the hand override too
    assert not s.history
    with pytest.raises(ValueError):
        s.undo()


def test_event_fires_and_illegal_play():
    s = stage.Session(cfg(), seed=2)
    s.set_hand(["imp"])
    s.play(s.state.hand[0])
    assert s.state.impression == 4 + 5                       # newly applied 4: no tick, then the event
    assert any(e["kind"] == "event" for e in s.log)
    with pytest.raises(ValueError):
        s.play(999)
    s.play("skip")
    assert s.state.turn == 3


def test_hand_override_errors():
    s = stage.Session(cfg(), seed=1)
    with pytest.raises(ValueError):
        s.set_hand(["hit", "hit", "hit"])                    # only two in the deck
    s.set_hand(["big", "hit+"])
    assert [c.name for c in map(s.state.cards.__getitem__, s.state.hand)] == ["big", "hit+"]
    assert len(s.state.deck) + len(s.state.hand) + len(s.state.discard) == 8


def test_recommend_and_autoplay():
    s = stage.Session(cfg(), seed=3)
    r = s.recommend(0.2)
    assert r["ranked"] and r["ranked"][-1]["mean"] <= r["ranked"][0]["mean"]
    assert {"action", "name", "mean", "rollouts"} <= r["ranked"][0].keys()
    s.autoplay(0.05)
    v = s.view()
    assert v["done"] and v["score"] > 0 and v["log"][-1]["kind"] == "end" and v["log"][-1]["turn"] == 3


def test_routes():
    starlette = pytest.importorskip("starlette.testclient")
    from gk.gateway.app import app
    c = starlette.TestClient(app)
    cards = c.get("/api/exam/cards").json()
    assert {x["name"] for x in cards} >= {"hit", "big"} and cards[0]["icon"] == "/zukan/icons/card/0000.png"
    assert c.get("/api/exam/stages").json()[0]["key"] == "テスト-1"
    cfg = c.get("/api/exam/stages/テスト-1").json()
    assert cfg["mults"] == {"vo": 4.0, "da": 3.0, "vi": 2.0} and cfg["turns"] == ["vi", "da", "vo"]  # old file
    assert c.get("/api/exam/stages/nope").status_code == 404
    v = c.post("/api/exam/sessions", json={"config": cfg, "seed": 1}).json()
    sid = v["id"]
    assert c.get(f"/api/exam/sessions/{sid}").json()["turn"] == 1
    assert c.post(f"/api/exam/sessions/{sid}/play", json={"action": 999}).status_code == 400
    v = c.post(f"/api/exam/sessions/{sid}/hand", json={"names": ["hit"]}).json()
    v = c.post(f"/api/exam/sessions/{sid}/play", json={"action": v["hand"][0]["inst"]}).json()
    assert v["turn"] == 2 and v["score"] == 20
    assert c.post(f"/api/exam/sessions/{sid}/undo").json()["turn"] == 1
    v = c.post(f"/api/exam/sessions/{sid}/stage", json={"mults": {"vi": 5}, "turns": ["vi", "?", "vo"]}).json()
    assert v["mults"]["vi"] == 5 and [t["type"] for t in v["turns"]] == ["vi", "?", "vo"]
    assert c.post(f"/api/exam/sessions/{sid}/stage", json={"mults": {"vi": -1}}).status_code == 400
    r = c.post(f"/api/exam/sessions/{sid}/recommend", json={"budget": 0.1}).json()
    assert r["ranked"] and "took" in r
    r = c.post(f"/api/exam/sessions/{sid}/recommend", json={"budget": 0.1, "objective": "upside"}).json()
    assert r["objective"] == "upside" and r["ranked"][0]["value"] >= r["ranked"][-1]["value"]
    r = c.post(f"/api/exam/sessions/{sid}/recommend", json={"budget": 0.1, "target": 50}).json()
    assert r["objective"] == "target" and 0 <= r["ranked"][0]["p_reach"] <= 1
    assert c.post(f"/api/exam/sessions/{sid}/recommend", json={"objective": "best"}).status_code == 400
    assert c.post(f"/api/exam/sessions/{sid}/recommend", json={"objective": "target"}).status_code == 400
    assert c.post(f"/api/exam/sessions/{sid}/autoplay", json={"budget": 0.05}).json()["done"]
    assert c.post("/api/exam/sessions", json={"config": {**cfg, "deck": ["nope"]}}).status_code == 400
    assert c.get("/api/exam/sessions/nope").status_code == 404


def test_stage_turns_from_old_files():
    """Old per-turn files: each type's multiplier is the most common of its turns, "?" turns skipped."""
    old = {"turns": [{"type": "vi", "mult": 28.52}, {"type": "?", "mult": 16.04}, {"type": "da", "mult": 6.68},
                     {"type": "da", "mult": 16.7}, {"type": "da", "mult": 6.68}, {"type": "vo", "mult": 12.92}]}
    st = stage.stage_turns(old)
    assert st == {"mults": {"vo": 12.92, "da": 6.68, "vi": 28.52}, "turns": ["vi", "?", "da", "da", "da", "vo"]}
    assert stage.turn_mults(st)[1] == pytest.approx(16.04)            # "?": the average of the three
    # a type no turn shows comes back from the "?" turns' average
    st = stage.stage_turns({"turns": [{"type": "vi", "mult": 28.52}, {"type": "?", "mult": 16.04},
                                      {"type": "vo", "mult": 12.92}]})
    assert st["mults"]["da"] == pytest.approx(6.68)
    new = {"mults": {"vo": 1, "da": 2, "vi": 3}, "turns": ["vo", "x", "vi"]}
    assert stage.stage_turns(new) == {"mults": {"vo": 1, "da": 2, "vi": 3}, "turns": ["vo", "?", "vi"]}


def test_set_stage_rescores_every_turn_of_a_type():
    s = stage.Session(cfg(mults={"vo": 4.0, "da": 3.0, "vi": 2.0}, turns=["vi", "?", "vi"]), seed=1)
    assert [t["mult"] for t in s.view()["turns"]] == [2.0, 3.0, 2.0]
    s.set_hand(["hit"])
    s.play(s.state.hand[0])                                      # 10 × 2
    s.set_stage({"vi": 10.0}, ["vi", "da", "vi"])
    v = s.view()
    assert v["mults"]["vi"] == 10.0 and [t["mult"] for t in v["turns"]] == [10.0, 3.0, 10.0]
    assert s.state.turn_types[:3] == ["vi", "da", "vi"]
    s.undo()                                                     # the undo steps are rescored too
    assert s.state.mults[:3] == [10.0, 3.0, 10.0]
    s.set_hand(["hit"])
    s.play(s.state.hand[0])
    assert s.state.score == 100
    with pytest.raises(ValueError):
        s.set_stage(turns=["vi"])


def test_plausible_rejects_a_misread_digit():
    assert stage.plausible(6.7, 6.68) and stage.plausible(28.0, None)
    assert not stage.plausible(16.7, 6.7)


def test_recommend_records_timeline_predictions():
    s = stage.Session(cfg(), seed=3)
    r = s.recommend(0.2)
    top = r["ranked"][0]
    assert top["p10"] <= top["p50"] <= top["p90"] and "se" in top
    s.play(top["action"])
    s.recommend(0.2)
    tl = s.view()["timeline"]
    assert [p["move"] for p in tl] == [0, 1]
    assert tl[0]["pred"]["mean"] == top["mean"] and tl[1]["pred"] is not None
    assert tl[0]["turn"] == 1 and tl[0]["score"] == 0
    s.undo()
    tl = s.view()["timeline"]
    assert len(tl) == 1 and tl[0]["pred"] is not None
    s.set_stage({"vo": 2.0})
    assert s.view()["timeline"][0]["pred"] is None


def _settled(s, key, budget, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        sp = s.specs.get(key)
        if sp is not None and sp.ready and sp.searched >= budget - 1e-6:
            return True
        time.sleep(0.05)
    return False


def test_speculation_serves_the_next_decision():
    from gk.exam.speculate import SPECULATOR, decision_key, next_decision
    s = stage.Session(cfg(deck=["hit", "imp", "genki"]), seed=1)   # the whole deck is drawn every turn
    r = s.recommend(0.1)
    assert r["precomputed"] is None
    top = r["ranked"][0]["action"]
    nxt = next_decision(s.state, stage.REST if top == "skip" else top)
    assert nxt is not None and _settled(s, decision_key(nxt), 0.1)
    s.play(top)   # speculation for any other state stops
    assert all(sp.key == decision_key(s.state) for sp in SPECULATOR.queue if sp.owner is s)
    r = s.recommend(0.1)
    assert r["precomputed"] is not None and r["precomputed"]["searched"] >= 0.1
    assert s.view()["timeline"][-1]["pred"]["mean"] == r["ranked"][0]["mean"]
    s.undo()   # finished searches stay cached: back at the first decision, it is served again
    assert s.recommend(0.1)["precomputed"] is not None
    s.set_stage({"vo": 9.0})   # a stage edit drops the cache
    assert not s.specs and s.recommend(0.1)["precomputed"] is None


def test_speculation_misses_on_a_bigger_budget_or_another_hand():
    s = stage.Session(cfg(deck=["hit", "imp", "genki"]), seed=1)
    s.recommend(0.1)
    pre = s.recommend(0.5)["precomputed"]   # never a hit searched for less than asked
    assert pre is None or pre["searched"] >= 0.5
    r = s.recommend(0.1)
    assert r["precomputed"] is not None
    s.set_hand(["hit", "imp"])
    assert s.recommend(0.1)["precomputed"] is None


def test_view_carries_the_projection_of_the_current_move():
    s = stage.Session(cfg(), seed=3)
    assert s.view()["projection"] is None
    r = s.recommend(0.1, speculate=False)
    p = s.view()["projection"]
    assert p == r["projection"] and p["action"] == r["ranked"][0]["action"]
    assert p["turns"][-1]["turn"] == s.state.max_turns
    s.play(r["ranked"][0]["action"])
    assert s.view()["projection"] is None   # a new move: not searched yet
    s.undo()
    assert s.view()["projection"] == p


def test_play_with_a_choice_and_recommend_rows_carry_it():
    copy = "アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製(試験・ステージ内5回)"
    s = stage.Session(cfg(items=[copy]), seed=1)
    st = s.state
    act = next(i for i in st.hand if st.cards[i].card_type == "active")
    other = next(st.cards[i].name for i in st.hand if i != act and st.cards[i].card_type != "trouble")
    r = s.recommend(0.2, speculate=False)
    row = next(x for x in r["ranked"] if x["action"] == act)
    assert len(row["choice"]) == 1 and (row["choice"][0] is None or isinstance(row["choice"][0], str))
    n = len(st.cards)
    s.play(act, [other])
    assert s.state.cards[-1].name == other and len(s.state.cards) == n + 1 and s.state.forced == ()


def test_turn_type_reconciles_conflicting_t11_colour_only_with_matching_schedule():
    known = {"vo": 11.3, "da": 9.24, "vi": 19.85}
    assert stage.observed_turn_type("da", "vi", 924, known) == "da"
    assert stage.observed_turn_type("da", "vi", 1985, known) == "vi"
    assert stage.observed_turn_type("da", "vi", None, known) == "vi"
    assert stage.observed_turn_type("da", "vi", 924, dict(known, vi=9.24)) == "vi"
    assert stage.observed_turn_type("vi", "vi", 985, known) == "vi"
