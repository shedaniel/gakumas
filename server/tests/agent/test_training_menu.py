"""Pre-spend evidence on the original W17 selected grid."""
import json
import cv2
import pytest

from gk.config import CONFIG
from gk.agent import produce
from gk.agent.scene import El


def archive():
    data = CONFIG.data / "produce"
    source = next((data / "runs").glob("20261212-170708-*Agitato*.json"), None)
    path = data / "reviews/20261212-w17custom.json"
    if not source or not path.exists():
        pytest.skip("requires W17 selected preview and run log")
    saved = json.loads(source.read_text())
    st = produce.ProduceState.from_dict(saved)
    chosen = next(e["recommendation"]["best"] for e in saved["history"]
                  if ((e.get("recommendation") or {}).get("best") or {}).get("kind") == "select_custom_card")
    st.tokubetsu_selected_slot = chosen["slot"]
    st.tokubetsu_target_card = chosen["target"]
    st.tokubetsu_target_option = chosen["option"]
    view = produce._as_view(json.loads(path.read_text())["payload"])
    return st, view, cv2.imread(str(path.with_suffix(".jpg")))


def test_verified_selected_grid_opens_only_the_menu():
    st, view, frame = archive()
    original = list(st.deck)
    report = produce.scout_scene(view, st, training_frame=frame)
    best = report["recommendation"]["best"]
    assert best["kind"] == "tap_customize" and best["target"] == "楽観的+"
    assert best["cost"] == 70 and best["option"] == "パラメータ追加"
    assert sorted(o["cost"] for o in report["recommendation"]["options"]) == [40, 40, 70]
    assert report["planned_tap"]["point"] == list(view.find("カスタマイズ", ("button",)).centre)
    assert st.p_points == 270 and st.deck == original and not st.custom_cards


@pytest.mark.parametrize("change", ["title", "price", "level", "target", "slot", "bracket", "duplicate", "prior", "upgraded_effect"])
def test_inconsistent_training_evidence_never_pays(change):
    st, v, frame = archive()
    if change == "title":
        v.find("楽観的+", ("text",)).text = "楽観的"
    elif change == "price":
        v.find("パラメータ追加 70", ("button",)).text = "パラメータ追加 100"
    elif change == "level":
        st.custom_cards["楽観的+"] = {"pick_counts": [1, 0, 0]}
    elif change == "target":
        st.tokubetsu_target_card = "大声援+"
    elif change == "slot":
        st.tokubetsu_selected_slot = [2, 6]
    elif change == "bracket":
        frame[:] = 0
    elif change == "duplicate":
        v.elements.append(El("button", (.23, .4, .15, .05), "P 集中+ 40", "primary"))
    elif change == "prior":
        st.tokubetsu_target_card = None
    elif change == "upgraded_effect":
        v.find("好調4ターン", ("text",)).text = "好調5ターン"
    report = produce.scout_scene(v, st, training_frame=frame)
    assert report["planned_tap"] is None
    assert st.p_points == 270 and not st.tokubetsu_customize_count


def picker():
    st, _, _ = archive()
    path = CONFIG.data / "produce/reviews/20261212-w17picker.json"
    if not path.is_file():
        pytest.skip("requires W17 horizontal option picker")
    return st, produce._as_view(json.loads(path.read_text())["payload"]), cv2.imread(str(path.with_suffix(".jpg")))


def test_option_names_and_prices_are_paired_across_separate_boxes():
    st, v, frame = picker()
    result = produce.scout_scene(v, st, training_frame=frame)
    best = result["recommendation"]["best"]
    assert best["kind"] == "select_custom_option" and best["variant"]["pick_counts"] == [0, 0, 1]
    assert best["cost"] == 70 and result["planned_tap"]["label"] == "パラメータ追加"
    assert st.p_points == 270 and not st.custom_cards


@pytest.mark.parametrize("change", ["remaining", "fee", "wrong_column", "already_selected", "unmatched"])
def test_picker_missing_or_changed_evidence_waits(change):
    st, v, frame = picker()
    amounts = [e for e in v.elements if e.text in ("40", "70")]
    if change == "remaining":
        v.find("あと1回").text = "あと2回"
    elif change == "fee":
        v.find("70").text = "一回"
    elif change == "wrong_column":
        a, b = next(e for e in amounts if e.text=="40"), next(e for e in amounts if e.text=="70")
        a.box, b.box = b.box, a.box
    elif change == "already_selected":
        v.find("実行する").state = "primary"
    elif change == "unmatched":
        st.tokubetsu_target_option = "好調+"
    report = produce.scout_scene(v, st, training_frame=frame)
    assert report["planned_tap"] is None and st.p_points == 270


@pytest.mark.parametrize("change", [None, "debit", "effect", "variant", "slot", "wrong_card", "prior", "title"])
def test_selected_preview_matches_one_effect_and_debit_before_review(change):
    st, _, _ = picker()
    path = CONFIG.data / "produce/reviews/20261212-w17selected.json"
    if not path.is_file():
        pytest.skip("requires W17 selected option preview")
    v = produce._as_view(json.loads(path.read_text())["payload"])
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    steps = produce._training_steps(st.tokubetsu_target_card, st)
    st.tokubetsu_pending_cost = 70
    st.tokubetsu_pending_variant = steps[2]["record"]
    if change == "debit":
        v.find("-70").text = "-40"
    elif change == "effect":
        v.find("パラメータ+6").text = "パラメータ+5"
    elif change == "variant":
        st.tokubetsu_pending_variant = steps[1]["record"]
    elif change == "slot":
        st.tokubetsu_selected_slot = None
    elif change == "wrong_card":
        v.all("tile")[-1].text = "大声援"
    elif change == "prior":
        st.tokubetsu_pending_cost = None
    elif change == "title":
        v.find("楽観的+", ("text",)).text = "楽観的"
    report = produce.scout_scene(v, st, training_frame=frame)
    if change:
        assert report["planned_tap"] is None
    else:
        assert report["recommendation"]["best"]["kind"] == "tap_customize_confirm"
        assert report["planned_tap"]["label"] == "実行する" and produce._anchored_tap(v, report["planned_tap"])
    assert not st.custom_cards and st.p_points == 270


def test_training_option_label_and_stat_pictogram_via_ocr_norm():
    from gk.agent import training

    assert training.option_label("? 元気追加 70") == "元気追加"
    assert training.option_label("スキルカード強化 P 追加 70") == "スキルカード強化追加"
    assert training.option_label("☃ 集中+ 40") == "集中+"
    assert training.option_label("℗ パラメータ+ 40") == "パラメータ+"

    tile = El("tile", (0.078, 0.403, 0.200, 0.113), "ひと呼吸", tile_class="card")
    genki = El("text", (0.413, 0.485, 0.133, 0.026), "元気+9")
    shield = El("text", (0.376, 0.488, 0.054, 0.020), "C")
    focus = El("text", (0.420, 0.456, 0.128, 0.026), "集中+5")
    icon_m = El("text", (0.363, 0.451, 0.067, 0.037), "M")
    currency_p = El("text", (0.376, 0.488, 0.054, 0.020), "P")
    assert training.is_stat_pictogram(shield, [shield, genki], tile)
    assert training.is_stat_pictogram(icon_m, [icon_m, focus], tile)
    assert not training.is_stat_pictogram(currency_p, [currency_p, genki], tile)


def test_training_deals_honors_caller_under_terminal_version():
    from gk.agent import training

    assert training.training_deals(32, terminal_version=1) == 32
    assert training.training_deals(16, terminal_version=1) == 16
    assert training.training_deals(0, terminal_version=1) == 1
    assert training.training_deals(32, terminal_version=0) == 128
    assert training.training_deals(32) == 128
    assert training.training_deals(256, terminal_version=0) == 256
