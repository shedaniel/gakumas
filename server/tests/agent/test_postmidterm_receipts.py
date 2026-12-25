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


def _run13_memory_effect_scene(
    *,
    title_texts: list[str],
    tile_text: str = "番高い星",
    tile_score: float | None = 0.514,
) -> dict:
    elements: list[dict] = [
        {"kind": "button", "box": [0.4222, 0.3312, 0.3185, 0.0375], "text": "メモリー効果", "score": 0.999, "state": "primary"},
    ]
    title_boxes = [
        [0.3667, 0.5958, 0.2685, 0.0406],
        [0.1056, 0.6594, 0.7889, 0.0448],
    ]
    for box, txt in zip(title_boxes, title_texts):
        elements.append({"kind": "button", "box": box, "text": txt, "score": 0.90, "state": "secondary"})
    elements.extend([
        {"kind": "text", "box": [0.1778, 0.7104, 0.2056, 0.0302], "text": "好印象消費2", "score": 0.967},
        {"kind": "text", "box": [0.1889, 0.7396, 0.2778, 0.0271], "text": "ターン追加+1", "score": 0.991},
        {"kind": "text", "box": [0.1889, 0.7698, 0.4796, 0.025], "text": "スキルカード使用数追加+1", "score": 0.988},
        {"kind": "text", "box": [0.1167, 0.799, 0.4704, 0.024], "text": "重複不可 試験・ステージ中1回", "score": 0.979},
    ])
    tile: dict = {
        "kind": "tile",
        "box": [0.3611, 0.4333, 0.2778, 0.175],
        "class": "card",
        "text": tile_text,
        "ref": {"kind": "card", "id": 368},
    }
    if tile_score is not None:
        tile["score"] = tile_score
    elements.append(tile)
    return {"ts": 1798212204.654023, "size": [540, 960], "elements": elements}


def test_memory_effect_resolves_prolonged_dash_and_low_conf_tile_mismatch():
    """Run #13 W10: `私がスタ-` x 2 + low-conf tile `番高い星` (0.514) -> `私がスター`, guard allow."""
    v = produce._as_view(_run13_memory_effect_scene(title_texts=["私がスタ-", "私がスタ-"], tile_text="番高い星", tile_score=0.514))
    st = _state()
    guard = ProduceGuard()
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 16, guard))
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"]["acquired_card"] == "私がスター"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["memory_card"] == "私がスター"
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "メモリー効果"
    assert produce._anchored_tap(v, tap)
    assert guard.check_tap(v, tap["label"], tap["reason"])["decision"] == "allow"
    assert "私がスター" in st.deck


def test_memory_effect_conflicting_ocr_titles_fail_closed():
    """Conflicting canonical OCR titles in the card band must fail closed."""
    v = produce._as_view(_run13_memory_effect_scene(title_texts=["私がスタ-", "本番前夜"], tile_text="番高い星", tile_score=0.514))
    st = _state()
    rep = _scout(v, st)
    assert rep["planned_tap"] is None
    assert "acquired_card" not in rep["parsed"]


def test_memory_effect_single_title_contradicted_by_high_conf_tile_fails_closed():
    """A single OCR title contradicted by a high-confidence tile (0.95) must fail closed."""
    v = produce._as_view(_run13_memory_effect_scene(title_texts=["私がスタ-"], tile_text="一番高い星", tile_score=0.95))
    st = _state()
    rep = _scout(v, st)
    assert rep["planned_tap"] is None
    assert "acquired_card" not in rep["parsed"]
