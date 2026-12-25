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


def _run13_w17_consult_receipt_scene(effect_text: str) -> dict:
    """Reproduce Run #13 W17 `相談` card-purchase receipt (`元気な挨拶+`, merged `button` effect box)."""
    return {
        "ts": 1798214823.9967303,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "相談", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基準 950", "score": 0.864, "state": "secondary"},
            {"kind": "button", "box": [0.0685, 0.2625, 0.2056, 0.0375], "text": "カスタマイズ確認", "score": 0.987, "state": "secondary"},
            {"kind": "button", "box": [0.7852, 0.5385, 0.0759, 0.0698], "text": "青汁", "score": 0.901, "state": "dim"},
            {"kind": "icon", "box": [0.1315, 0.5573, 0.087, 0.0771], "text": "SALE", "score": 0.994},
            {"kind": "button", "box": [0.1056, 0.6594, 0.7889, 0.0448], "text": "£ 元気な挨拶+", "score": 0.845, "state": "secondary"},
            {"kind": "button", "box": [0.1019, 0.7031, 0.7981, 0.1031], "text": effect_text, "score": 0.972, "state": "secondary"},
            {"kind": "button", "box": [0.0259, 0.8313, 0.2537, 0.0312], "text": "リフレッシュ", "score": 0.99, "state": "secondary"},
            {"kind": "button", "box": [0.3333, 0.8167, 0.3333, 0.0625], "text": "交換する", "score": 1.0, "state": "dim"},
            {"kind": "button", "box": [0.7852, 0.8167, 0.2148, 0.0625], "text": "終了", "score": 0.999, "state": "dim"},
            {"kind": "text", "box": [0.4537, 0.0385, 0.1463, 0.0312], "text": "27/44", "score": 0.963},
            {"kind": "text", "box": [0.5111, 0.0719, 0.0981, 0.0302], "text": "510", "score": 0.998},
            {"kind": "text", "box": [0.2815, 0.1344, 0.2333, 0.0302], "text": "元気な挨拶+", "score": 0.997},
            {"kind": "text", "box": [0.35, 0.1719, 0.1667, 0.0281], "text": "体力消費3", "score": 0.982},
            {"kind": "text", "box": [0.4111, 0.2031, 0.4759, 0.024], "text": "元気の120％分パラメータ上昇", "score": 0.988},
            {"kind": "text", "box": [0.287, 0.2313, 0.2278, 0.024], "text": "レッスン中1回", "score": 1.0},
            {"kind": "text", "box": [0.4074, 0.6094, 0.1833, 0.0271], "text": "元気な挨拶+", "score": 0.99},
            {"kind": "text", "box": [0.0907, 0.8052, 0.1296, 0.025], "text": "あと1回", "score": 0.995},
            {"kind": "tile", "box": [0.0667, 0.1385, 0.2037, 0.1146], "class": "card", "text": "元気な挨拶", "ref": {"kind": "card", "id": 56}, "score": 0.988},
            {"kind": "tile", "box": [0.3574, 0.4313, 0.287, 0.1792], "class": "card", "text": "元気な挨拶", "ref": {"kind": "card", "id": 56}, "score": 0.901},
        ],
    }


def _run13_w17_consult_state() -> produce.ProduceState:
    return produce.ProduceState(
        run_id="run13-w17-consult",
        idol="花海佑芽【The Rolling Riceball】",
        week=17,
        campaign_origin="test",
        plan="ロジック",
        p_points=510,
        deck=["元気な挨拶+"],
        history=[
            {
                "week": 17,
                "ts": 1798214698.2059073,
                "screen": "consult",
                "p_points": 610,
                "recommendation": {
                    "best": {
                        "kind": "confirm_exchange",
                        "item_kind": "buy_card",
                        "target": "元気な挨拶+",
                        "slot": [4, 4],
                        "price": 100,
                    }
                },
                "planned_tap": {
                    "label": "交換",
                    "point": [0.65, 0.65],
                    "reason": "confirm 相談 P-point exchange (元気な挨拶+)",
                },
            }
        ],
    )


def test_consult_purchase_receipt_merged_button_effect_box():
    """Run #13 W17 `相談` receipt with multi-line merged `button(secondary)` effect box advances cleanly."""
    v = produce._as_view(_run13_w17_consult_receipt_scene("体力消費3 元気の120％分パラメータ上昇 レッスン中1回"))
    st = _run13_w17_consult_state()
    guard = ProduceGuard()

    receipt = produce._consult_purchase_receipt(v, st)
    assert receipt is not None
    banner, name, item_kind = receipt
    assert banner.text == "£ 元気な挨拶+"
    assert name == "元気な挨拶+"
    assert item_kind == "buy_card"
    assert produce._card_reveal_effects_match(v, banner, name, require_below_banner=True)

    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 16, guard))
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "元気な挨拶+",
    }
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "£ 元気な挨拶+"
    assert produce._anchored_tap(v, tap)
    assert guard.check_tap(v, tap["label"], tap["reason"])["decision"] == "allow"


def test_consult_purchase_receipt_merged_button_wrong_effect_fails_closed():
    """Wrong effect lines inside a merged `button(secondary)` box must fail closed (`wait_shop`)."""
    for wrong_effect in (
        "体力消費2 やる気+4",
        "体力消費5 好調3ターン レッスン中1回",
    ):
        v = produce._as_view(_run13_w17_consult_receipt_scene(wrong_effect))
        st = _run13_w17_consult_state()
        banner = v.find("£ 元気な挨拶+")
        assert produce._card_reveal_effects_match(v, banner, "元気な挨拶+", require_below_banner=True) is False
        assert produce._consult_purchase_receipt(v, st) is None
        rep = _scout(v, st)
        assert rep["planned_tap"] is None
        assert rep["recommendation"]["action"] == "wait_shop"
