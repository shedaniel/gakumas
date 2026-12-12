import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from gk.agent import produce
from gk.agent.produce_guard import ProduceGuard


def _view(name):
    return produce._as_view(json.loads(
        (Path(__file__).parent / "fixtures" / "postmidterm" / (name + ".json")).read_text()))


def _state():
    return produce.ProduceState(run_id="test", idol="葛城リーリヤ【Agitato】", week=10,
                                campaign_origin="test", plan="センス")


def _scout(v, st):
    return asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 16, ProduceGuard()))


def test_midterm_result_with_log_and_no_button():
    v = _view("ranking")
    st = _state()
    produce.final_retry.remember_midterm(st, v)
    assert st.midterm_result == {"midterm_score": 36833, "midterm_rank": 1}
    assert produce.scout_scene(v, st)["planned_tap"] is None


def test_memory_receipt_does_not_duplicate_on_retry():
    v = _view("memory")
    st = _state()
    before = len(st.deck)
    first = _scout(v, st)
    assert first["planned_tap"]["label"] == "メモリー効果"
    st.history.append(dict(first, week=st.week))
    _scout(v, st)
    assert len(st.deck) == before + 1
    assert st.deck.count("国民的アイドル+") == 1


def test_reward_uses_detected_tile_with_best_value(monkeypatch):
    st = _state()
    v = _view("items")
    tiles = v.all("tile")
    target = tiles[1]
    monkeypatch.setattr(produce.produce_pick, "eval_deck",
                        lambda cfg, **kw: {"mean": 5 if cfg["items"][-1] == "ガラスはつみ（橙）" else 3})
    tap = _scout(v, st)["planned_tap"]
    assert tap["label"] == target.text and tap["point"] == list(target.centre)
    v.elements.remove(target)
    assert _scout(v, st)["planned_tap"] is None


def test_earned_primary_title_may_advance_without_another_control():
    v = _view("item_reward")
    st = _state()
    tap = _scout(v, st)["planned_tap"]
    assert produce._clean(tap["label"]) == "はつぼしメダル(橙)"
    title = v.find(tap["label"])
    title.text = "©" + title.text
    assert produce._reward_line(v, {"parsed":{"item":"はつぼしメダル（橙）"}}) == title
    v.elements += [e for e in _view("items").elements if e.text == "受け取る"]
    assert _scout(v, st)["planned_tap"] is None
