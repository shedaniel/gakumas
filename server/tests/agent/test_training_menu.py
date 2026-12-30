"""Pre-spend evidence on the original W17 selected grid."""
import asyncio
import json
import re
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.config import CONFIG
from gk.agent import produce, road, vision
from gk.agent.scene import El, View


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


def _w17selected():
    st, _, _ = picker()
    path = CONFIG.data / "produce/reviews/20261212-w17selected.json"
    if not path.is_file() or not path.with_suffix(".jpg").is_file():
        pytest.skip("requires W17 selected option preview")
    v = produce._as_view(json.loads(path.read_text())["payload"])
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    steps = produce._training_steps(st.tokubetsu_target_card, st)
    st.tokubetsu_pending_cost = 70
    st.tokubetsu_pending_variant = steps[2]["record"]
    return st, v, frame


def _merge_picker_row(view: View) -> View:
    header = view.find("カスタマイズメニュー", ("text",))
    execute = view.find("実行する", ("button",))
    tile = view.all("tile")[0]
    row_els = [
        e for e in view.elements
        if header.centre[1] < e.centre[1] < execute.box[1]
        and produce._clean(e.text) not in ("×終了", "X終了", "メ終了", "終了")
        and not re.fullmatch(r"合計あと\d+回", produce._clean(e.text))
        and not re.fullmatch(r"あと\d+回", produce._clean(e.text))
    ]
    levels = sorted(
        (e for e in view.elements if re.fullmatch(r"あと\d+回", produce._clean(e.text))),
        key=lambda e: e.centre[0],
    )
    rx0 = tile.box[0]
    ry0 = min(e.box[1] for e in row_els)
    rx1 = max(e.box[0] + e.box[2] for e in row_els)
    ry1 = max(e.box[1] + e.box[3] for e in row_els)
    merged_btn = El(
        "button",
        (rx0, ry0, rx1 - rx0, ry1 - ry0),
        " ".join(e.text for e in sorted(row_els, key=lambda e: e.centre[0])),
        "primary",
    )
    drop_ids = {id(levels[1]), *(id(e) for e in row_els)}
    return View([*(e for e in view.elements if id(e) not in drop_ids), merged_btn], view.ts)


def _stub_picker_ocr(orig_view: View, frame: np.ndarray, *, text_overrides=None, seen_regions=None):
    H, W = frame.shape[:2]
    overrides = text_overrides or {}

    async def fake_ocr_regions(r, f, regions):
        if seen_regions is not None:
            seen_regions.append(dict(regions))
        out = {}
        for key, (rx, ry, rw, rh, _scale) in regions.items():
            hits = []
            for e in orig_view.elements:
                if e.kind not in ("text", "button"):
                    continue
                nt = produce._clean(e.text)
                if nt in ("カスタマイズメニュー", "実行する", "×終了", "X終了", "メ終了", "終了") or re.fullmatch(r"合計あと\d+回", nt):
                    continue
                cx, cy = e.centre[0] * W, e.centre[1] * H
                if rx <= cx <= rx + rw and ry <= cy <= ry + rh:
                    txt = overrides.get(e.text, e.text)
                    hits.append({"text": txt, "box": (e.box[0] * W, e.box[1] * H, e.box[2] * W, e.box[3] * H)})
            out[key] = hits
        return out

    return fake_ocr_regions


def test_picker_column_segmentation_and_enrichment_recovers_merged_row(monkeypatch):
    st, orig_v, frame = _w17selected()
    merged_v = _merge_picker_row(orig_v)
    pre = produce.scout_scene(merged_v, st, training_frame=frame)
    assert pre["planned_tap"] is None
    assert pre["recommendation"]["best"]["reason"] == "missing training option levels"

    detected = produce._detect_training_picker_columns(merged_v, frame)
    assert detected is not None
    col_boxes, _bounds, row_btns = detected
    assert len(col_boxes) == 3 and len(row_btns) == 1
    assert [col[4] for col in col_boxes] == ["primary", "primary", "primary"]
    selected_flags = [
        vision.tile_selected(frame, (cx, cy, cw, ch), margin=max(1, round(0.09 * cw)))
        for cx, cy, cw, ch, _ in col_boxes
    ]
    assert selected_flags == [False, False, True]

    seen_regions = []
    monkeypatch.setattr(road, "ocr_regions", _stub_picker_ocr(orig_v, frame, seen_regions=seen_regions))
    run = SimpleNamespace(service=SimpleNamespace(reader=object()))
    enriched = asyncio.run(produce._enrich_training_picker_view(run, merged_v, frame))
    assert enriched is not merged_v
    assert len(seen_regions) == 1 and sorted(seen_regions[0]) == ["col_0", "col_1", "col_2"]

    report = produce.scout_scene(enriched, st, training_frame=frame)
    assert report["recommendation"]["best"]["kind"] == "tap_customize_confirm"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "実行する"
    assert produce._anchored_tap(enriched, report["planned_tap"])
    assert st.p_points == 270 and not st.custom_cards


@pytest.mark.parametrize("failure", ["corrupt_price", "wiped_frame", "missing_bracket"])
def test_picker_enrichment_rejects_corrupted_price_or_missing_bracket(monkeypatch, failure):
    st, orig_v, frame = _w17selected()
    merged_v = _merge_picker_row(orig_v)
    overrides = {"70": "90"} if failure == "corrupt_price" else None
    monkeypatch.setattr(road, "ocr_regions", _stub_picker_ocr(orig_v, frame, text_overrides=overrides))
    run = SimpleNamespace(service=SimpleNamespace(reader=object()))
    enriched = asyncio.run(produce._enrich_training_picker_view(run, merged_v, frame))
    assert enriched is not merged_v

    test_frame = frame.copy()
    if failure == "wiped_frame":
        test_frame[:] = 0
    elif failure == "missing_bracket":
        monkeypatch.setattr(vision, "tile_selected", lambda *a, **kw: False)

    report = produce.scout_scene(enriched, st, training_frame=test_frame)
    assert report["planned_tap"] is None
    assert st.p_points == 270 and not st.custom_cards


def test_scout_live_scene_recovers_merged_picker_and_mutates_view(monkeypatch):
    st, orig_v, frame = picker()
    st.history.append({
        "week": st.week,
        "screen": "consult",
        "training": True,
        "planned_tap": {"label": "カスタマイズ"},
        "recommendation": {"best": {"kind": "tap_customize"}},
    })
    merged_v = _merge_picker_row(orig_v)
    orig_snapshot = View(list(merged_v.elements), merged_v.ts)

    pre = produce.scout_scene(merged_v, st, training_frame=frame)
    assert pre["planned_tap"] is None
    assert pre["recommendation"]["best"]["reason"] == "missing training option levels"

    seen_regions = []
    monkeypatch.setattr(road, "ocr_regions", _stub_picker_ocr(orig_v, frame, seen_regions=seen_regions))

    async def read_frame():
        return frame

    run = SimpleNamespace(frame=read_frame, service=SimpleNamespace(reader=object()))
    report = asyncio.run(produce._scout_live_scene(run, merged_v, st, 16, produce.ProduceGuard()))
    assert len(seen_regions) == 1 and sorted(seen_regions[0]) == ["col_0", "col_1", "col_2"]
    assert report["recommendation"]["best"]["kind"] == "select_custom_option"
    assert report["planned_tap"] is not None
    assert not produce._anchored_tap(orig_snapshot, report["planned_tap"])
    assert produce._anchored_tap(merged_v, report["planned_tap"])
    assert st.p_points == 270 and not st.custom_cards


@pytest.mark.parametrize("both_text", [False, True])
@pytest.mark.parametrize("mode", ["switch_text_option", "wiped_frame", "matching_preview"])
def test_switch_text_only_option_after_ack_requires_other_bracket_and_mismatched_preview(monkeypatch, both_text, mode):
    st, v, frame = _w17selected()
    st.tokubetsu_target_option = None
    st.tokubetsu_pending_variant = None
    st.tokubetsu_pending_cost = None
    st.history.append({
        "week": st.week,
        "screen": "consult",
        "training": True,
        "planned_tap": {"label": "存在感+をカスタマイズしました"},
        "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "存在感+", "balance": st.p_points}},
    })
    steps = produce._training_steps(st.tokubetsu_target_card, st)
    monkeypatch.setattr(produce, "_rank_training", lambda *a, **kw: (steps[0], 100.0))

    if both_text:
        right_btn = v.find("パラメータ追加", ("button",))
        assert right_btn is not None
        v.elements = [El("text", e.box, e.text) if e is right_btn else e for e in v.elements]
        assert [e.text for e in v.all("button") if e.text in ("集中+", "好調+", "パラメータ追加")] == ["好調+"]

    assert v.find("集中+", ("button",)) is None
    assert v.find("集中+", ("text",)) is not None

    test_frame = frame.copy()
    if mode == "wiped_frame":
        test_frame[:] = 0
    elif mode == "matching_preview":
        header = v.find("カスタマイズメニュー", ("text",))
        lower_focus = max(
            (e for e in v.all("text") if e.text == "集中+1" and e.centre[1] < header.box[1]),
            key=lambda e: e.centre[1],
        )
        lower_focus.text = "集中+2"
        v.elements = [e for e in v.elements if e.text != "パラメータ+6"]

    report = produce.scout_scene(v, st, training_frame=test_frame)
    if mode == "switch_text_option":
        best = report["recommendation"]["best"]
        assert best["kind"] == "select_custom_option" and best["option"] == "集中+"
        assert report["planned_tap"] is not None and report["planned_tap"]["label"] == "集中+"
        assert produce._anchored_tap(v, report["planned_tap"])
    else:
        assert report["planned_tap"] is None
    assert st.p_points == 270 and not st.custom_cards


def test_detect_training_picker_columns_full_width_when_right_option_text_only():
    _st, orig_v, frame = _w17selected()
    left_label = orig_v.find("集中+", ("text",))
    right_btn = orig_v.find("パラメータ追加", ("button",))
    assert left_label is not None and right_btn is not None
    # Convert left option to a button and right option to text-only so 2 of 3 cards are buttons.
    view_two_btns = View(
        [
            El("button", left_label.box, left_label.text, "primary")
            if e is left_label
            else (El("text", e.box, e.text) if e is right_btn else e)
            for e in orig_v.elements
        ],
        orig_v.ts,
    )
    detected = produce._detect_training_picker_columns(view_two_btns, frame)
    assert detected is not None
    col_boxes, (x0, _y_top, x1, _y_bot), row_btns = detected
    assert len(col_boxes) == 3 and len(row_btns) == 2
    assert (x0, x1) == (0, frame.shape[1])
    assert [col[4] for col in col_boxes] == ["primary", "primary", "primary"]
    assert [
        vision.tile_selected(frame, (cx, cy, cw, ch), margin=max(1, round(0.09 * cw)))
        for cx, cy, cw, ch, _ in col_boxes
    ] == [False, False, True]


def test_wrapped_two_line_custom_option_anchors_tap_in_live_scout(tmp_path, monkeypatch):
    """Live regression (`20261218-120128` steps 32–35 / `frame_step35_tokubetsu.jpg`):
    `好印象分パラメータ+` wraps onto two OCR lines (`好印象分パラメー` + `タ+`) inside the
    tile. `training.plan_menu` must anchor `planned_tap` to the actual first text element
    (`好印象分パラメー`) so `_anchored_tap` and `_scout_live_scene` accept it instead of
    nulling `planned_tap`."""
    import asyncio
    import numpy as np
    from gk.agent import training
    from gk.agent.produce_guard import ProduceGuard

    v = View(
        [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特别指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "140", "dim"),
            El("text", (0.0759, 0.6333, 0.2185, 0.024), "好印象分パラメー"),
            El("text", (0.1019, 0.6792, 0.0389, 0.0219), "?"),
            El("text", (0.1704, 0.6521, 0.0556, 0.0187), "タ+"),
            El("text", (0.187, 0.6781, 0.0574, 0.024), "70"),
            El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
            El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと1回", "dim"),
            El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
            El("button", (0.513, 0.8167, 0.3537, 0.0625), "実行する", "dim"),
            El("text", (0.45, 0.0396, 0.15, 0.0292), "45/45"),
            El("text", (0.2611, 0.1292, 0.2722, 0.0281), "みんな大好き+"),
            El("text", (0.3241, 0.1667, 0.2074, 0.0302), "やる気消費2"),
            El("text", (0.387, 0.1969, 0.5167, 0.0271), "好印象の120％分パラメータ上昇"),
            El("text", (0.3407, 0.2271, 0.4759, 0.024), "スキルカード使用数追加+1"),
            El("text", (0.263, 0.2542, 0.1407, 0.025), "重複不可"),
            El("text", (0.2815, 0.4562, 0.4352, 0.0208), "メニューを選択してください"),
            El("text", (0.35, 0.5917, 0.3, 0.0208), "カスタマイズメニュー"),
            El("text", (0.1333, 0.6115, 0.1278, 0.0208), "あと1回"),
            El("text", (0.4352, 0.6094, 0.1315, 0.024), "あと1回"),
            El("text", (0.3667, 0.6375, 0.2611, 0.0312), "やる気コスト値-"),
            El("text", (0.4889, 0.6781, 0.0593, 0.025), "40"),
            El("tile", (0.05, 0.1354, 0.2037, 0.1146), "みんな大好き", tile_class="card"),
        ],
        35.0,
    )
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "tile_evidence", lambda _f, _t: (True, False))

    def _fake_rank(_cfg, _name, steps, audit, _deals, state=None):
        chosen = next(s for s in steps if s["option_label"] == "好印象分パラメータ+")
        audit["ranked"] = [{"target": _name, "candidate": chosen["option_label"], "delta_vs_base": 254.31}]
        return chosen, 254.31

    monkeypatch.setattr(produce, "_rank_training", _fake_rank)
    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="t-wrapped-custom-opt",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=140,
        deck=["笑顔の基本", "みんな大好き+"],
        tokubetsu_target_card="みんな大好き+",
        tokubetsu_selected_slot=(4, 6),
        history=[{
            "ts": 31.0,
            "step": 31,
            "week": 9,
            "screen": "consult",
            "recommendation": {"best": {"kind": "tap_customize", "target": "みんな大好き+"}},
            "planned_tap": {"label": "カスタマイズ", "point": [0.5009, 0.84785]},
        }],
    )

    rep = produce.scout_scene(v, st, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "select_custom_option"
    assert rep["recommendation"]["best"]["option"] == "好印象分パラメータ+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "好印象分パラメー"
    assert rep["planned_tap"]["point"] == pytest.approx([0.0759 + 0.2185 / 2, 0.6333 + 0.024 / 2])
    assert produce._anchored_tap(v, rep["planned_tap"]) is True
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    class _Run:
        async def frame(self):
            return frame

    rep_live = asyncio.run(produce._scout_live_scene(_Run(), v, st, 0, guard))
    assert rep_live["recommendation"]["best"]["kind"] == "select_custom_option"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "好印象分パラメー"
    assert rep_live["planned_tap"]["point"] == pytest.approx([0.0759 + 0.2185 / 2, 0.6333 + 0.024 / 2])


def test_wrapped_training_completion_toast_with_matching_bottom_price_collects_and_resumes(tmp_path):
    """Live regression (`20261218-121845` steps 14–19): `止められない想い+をカスタマイズしま` + `した`
    wraps onto 2 lines AND the top-HUD pre-debit balance `70` equals the bottom option price `70`.
    `training_debit.collect`, `_scout_live_scene`, and `produce_play(resume_campaign=...)` must
    verify the top-HUD balance `70`, record `止められない想い+`, set `p_points = 0`, and tap
    the first toast line cleanly."""
    from gk.agent import training_debit
    from gk.agent.produce_guard import ProduceGuard

    def _step16_view(ts: float = 16.0) -> View:
        return View(
            [
                El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
                El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
                El("button", (0.363, 0.6542, 0.2759, 0.0458), "70", "dim"),
                El("text", (0.45, 0.0396, 0.15, 0.0292), "45/45"),
                El("text", (0.2611, 0.0729, 0.0889, 0.0312), "-70"),
                El("text", (0.537, 0.0729, 0.0722, 0.0292), "70"),
                El("text", (0.2648, 0.1302, 0.3463, 0.0271), "止められない想い+"),
                El("text", (0.1778, 0.6792, 0.0648, 0.0229), "70"),
                El("text", (0.1593, 0.7573, 0.663, 0.0281), "止められない想い+をカスタマイズしま"),
                El("text", (0.1593, 0.7885, 0.0926, 0.0302), "した"),
                El("tile", (0.05, 0.1354, 0.2037, 0.1146), "止められない想い", tile_class="card"),
            ],
            ts,
        )

    variant = {
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+8"}],
        "source": "master",
        "picks": ["好印象+"],
        "pick_counts": [0, 1],
    }
    origin_id = "20261218-121845-toast-origin"
    history = [
        {
            "ts": 10.0,
            "step": 10,
            "week": 9,
            "p_points": 70,
            "screen": "week_schedule",
            "dry_run": False,
            "recommendation": {"kind": "special_guidance"},
            "planned_tap": {"label": "特別指導", "point": [0.5, 0.8]},
        },
        {
            "ts": 13.0,
            "step": 13,
            "week": 9,
            "p_points": 70,
            "screen": "consult",
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "tap_customize_confirm",
                    "target": "止められない想い+",
                    "option": "好印象+",
                    "cost": 70,
                    "variant": variant,
                }
            },
            "planned_tap": {"label": "実行する", "point": [0.68985, 0.8469]},
        },
        {
            "ts": 14.0,
            "step": 14,
            "week": 9,
            "p_points": 70,
            "screen": "consult",
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "confirm_customize",
                    "target": "止められない想い+",
                    "option": "好印象+",
                    "cost": 70,
                    "variant": variant,
                }
            },
            "planned_tap": {"label": "実行する", "point": [0.6972, 0.90625]},
        },
    ]

    v16 = _step16_view(16.0)
    assert training_debit.success(v16) is True

    st = produce.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=9,
        stamina=45,
        max_stamina=45,
        p_points=70,
        stats={"vo": 343, "da": 329, "vi": 1249},
        deck=["笑顔の基本", "止められない想い+"],
        custom_cards={"止められない想い+": variant},
        custom_card_slots={"止められない想い+": [3, 6]},
        campaign_origin=origin_id,
        history=history,
    )
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v16, st, 0, ProduceGuard()))
    assert rep["recommendation"]["best"]["kind"] == "ack_custom_receipt"
    assert rep["recommendation"]["best"]["target"] == "止められない想い+"
    assert rep["recommendation"]["best"]["balance"] == 0
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "止められない想い+をカスタマイズしました"
    assert rep["planned_tap"]["point"] == pytest.approx([0.1593 + 0.663 / 2, 0.7573 + 0.0281 / 2])
    assert st.p_points == 0
    assert "止められない想い+" in st.custom_receipts

    # End-to-end `resume_campaign` from step 14 directly onto the wrapped completion toast.
    from test_produce import FakeProduceRun
    parent_state = produce.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=9,
        stamina=45,
        max_stamina=45,
        p_points=70,
        stats={"vo": 343, "da": 329, "vi": 1249},
        deck=["笑顔の基本", "止められない想い+"],
        custom_cards={"止められない想い+": variant},
        custom_card_slots={"止められない想い+": [3, 6]},
        campaign_origin=origin_id,
        history=history,
    )
    produce.save_run(tmp_path, parent_state)
    v_done = View(
        [
            El("text", (0.28, 0.08, 0.44, 0.05), "プロデュース完了"),
            El("text", (0.35, 0.28, 0.30, 0.06), "評価 S"),
            El("text", (0.25, 0.38, 0.50, 0.05), "最終評価 12000"),
        ],
        20.0,
    )
    r = FakeProduceRun(
        [_step16_view(16.0), _step16_view(17.0), v_done],
        args={"dry_run": "0", "idol": "葛城リーリヤ【白線】", "resume_campaign": origin_id, "max_steps": "5"},
        data_dir=tmp_path,
    )
    summary = asyncio.run(produce.produce_play(r))
    assert "produce complete" in summary
    assert [lbl for lbl, _, _ in r.taps] == ["止められない想い+をカスタマイズしました"]

    # Safety negative: when the top-bar HUD balance is missing or mismatched (`140` vs `before=70`),
    # a bottom option price pill reading `70` must NEVER attest the HUD balance.
    for hud_balance in (None, "140"):
        bad_els = [
            e for e in _step16_view(18.0).elements
            if not (e.kind == "text" and e.text == "70" and e.centre[1] < 0.15)
            and not (e.kind == "button" and e.text == "70")
        ]
        if hud_balance is not None:
            bad_els.append(El("text", (0.537, 0.0729, 0.0722, 0.0292), hud_balance))
        v_bad = View(bad_els, 18.0)
        st_bad = produce.ProduceState(
            run_id=origin_id,
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=9,
            p_points=70,
            deck=["笑顔の基本", "止められない想い+"],
            custom_cards={"止められない想い+": variant},
            custom_card_slots={"止められない想い+": [3, 6]},
            campaign_origin=origin_id,
            history=history,
        )
        rep_bad = training_debit.collect(v_bad, st_bad)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert st_bad.p_points == 70
        assert "止められない想い+" not in st_bad.custom_receipts


def test_exhausted_training_grid_exits_when_p_points_zero_dropped_by_ocr(tmp_path):
    """Live regression (`20261218-123905` steps 4–7): both customizations acknowledged (`あと0枚`),
    `st.p_points == 0`, and full-frame OCR dropped single-digit `P 0` (so `cs.p_points is None`).
    Both `scout_scene` and `_scout_live_scene` must tap `終了` cleanly instead of stalling on
    `unknown training balance`."""
    from gk.agent.produce_guard import ProduceGuard

    v_step7 = View(
        [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", "secondary"),
            El("button", (0.0593, 0.3865, 0.2741, 0.0708), "やる気+ P 70", "dim"),
            El("button", (0.363, 0.3865, 0.2741, 0.0708), "好印象+ P 70", "dim"),
            El("button", (0.3222, 0.8167, 0.3556, 0.0625), "カスタマイズ", "dim"),
            El("button", (0.7889, 0.8177, 0.2111, 0.0604), "終了", "secondary"),
            El("text", (0.2667, 0.1385, 0.3426, 0.024), "止められない想い+"),
            El("text", (0.3519, 0.3573, 0.2963, 0.0177), "カスタマイズメニュー"),
            El("text", (0.0722, 0.4573, 0.25, 0.0177), "カスタマイズ上限"),
            El("text", (0.3685, 0.4542, 0.2611, 0.0229), "カスタマイズ上限"),
            El("text", (0.0833, 0.4979, 0.1667, 0.0177), "Pポイント不足"),
            El("text", (0.2463, 0.7854, 0.5111, 0.0177), "カスタマイズ可能スキルカード あと0枚"),
            El("tile", (0.05, 0.1417, 0.2037, 0.1146), "止められない想い", tile_class="card"),
        ],
        7.0,
    )
    v1 = {"effects": [{"kind": "value", "line": "好印象の120%分パラメータ上昇", "to": "好印象の200%分パラメータ上昇"}],
          "source": "master", "picks": ["好印象分パラメータ+"], "pick_counts": [1, 0]}
    v2 = {"effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+8"}],
          "source": "master", "picks": ["好印象+"], "pick_counts": [0, 1]}
    st = produce.ProduceState(
        run_id="t-exhausted-p0",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        p_points=0,
        deck=["笑顔の基本", "みんな大好き+", "止められない想い+"],
        custom_cards={"みんな大好き+": v1, "止められない想い+": v2},
        custom_card_slots={"みんな大好き+": [4, 6], "止められない想い+": [3, 6]},
        custom_receipts={
            "みんな大好き+": {"variant": v1, "slot": [4, 6], "copies": 1},
            "止められない想い+": {"variant": v2, "slot": [3, 6], "copies": 1},
        },
        tokubetsu_customize_count=2,
        history=[
            {"ts": 1.0, "week": 9, "screen": "consult",
             "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "みんな大好き+", "cost": 70, "balance": 70}},
             "planned_tap": {"label": "みんな大好き+をカスタマイズしました", "point": [0.49, 0.77]}},
            {"ts": 2.0, "week": 9, "screen": "consult",
             "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "止められない想い+", "cost": 70, "balance": 0}},
             "planned_tap": {"label": "止められない想い+をカスタマイズしました", "point": [0.49, 0.77]}},
        ],
    )
    guard = ProduceGuard()
    rep = produce.scout_scene(v_step7, st, guard=guard)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "exit"
    assert rep["planned_tap"]["label"] == "終了"
    assert rep["planned_tap"]["point"] == pytest.approx([0.7889 + 0.2111 / 2, 0.8177 + 0.0604 / 2])
    assert guard.check_tap(v_step7, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    rep_live = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_step7, st, 0, guard))
    assert rep_live["recommendation"]["best"]["kind"] == "exit"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "終了"


@pytest.mark.parametrize("mutation", [None, "wrong_debit", "wrong_effect_delta", "wrong_effect_digit"])
def test_w9_preview_accepts_small_kana_ocr_and_rejects_mismatches(monkeypatch, mutation):
    """Exact W9 特別指導 本番前夜+ 好印象+ (-40P) preview with `ゃる気+4` small-kana OCR quirk."""
    from gk.agent import training

    raw_elements = [
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 300", "secondary"),
        El("button", (0.2352, 0.075, 0.1519, 0.0292), "-40", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "120", "dim"),
        El("icon", (0.2704, 0.4167, 0.2259, 0.0938), "レッスン中1回"),
        El("text", (0.1037, 0.6781, 0.037, 0.0229), "?"),
        El("text", (0.1167, 0.6396, 0.1593, 0.0281), "コスト値-"),
        El("text", (0.1852, 0.6781, 0.0574, 0.024), "20"),
        El("button", (0.363, 0.6281, 0.2741, 0.0708), "やる気+ ?", "primary"),
        El("button", (0.6667, 0.6281, 0.2741, 0.0708), "好印象+ ?", "primary"),
        El("button", (0.7852, 0.7323, 0.2148, 0.0625), "×終了", "secondary"),
        El("button", (0.5833, 0.7844, 0.213, 0.0396), "合計あと2回", "dim"),
        El("button", (0.1204, 0.8167, 0.3537, 0.0625), "一覧に戻る", "secondary"),
        El("button", (0.513, 0.8167, 0.3537, 0.0604), "実行する", "primary"),
        El("button", (0.7185, 0.9167, 0.1111, 0.0625), "+", "dim"),
        El("text", (0.45, 0.0396, 0.15, 0.0292), "45/45"),
        El("text", (0.263, 0.1302, 0.1926, 0.0292), "本番前夜+"),
        El("text", (0.2667, 0.1698, 0.4037, 0.024), "レッスン開始時手札に入る", badge=True),
        El("text", (0.387, 0.1969, 0.1667, 0.0281), "好印象+5"),
        El("text", (0.3852, 0.2229, 0.1685, 0.0302), "やる気+4"),
        El("text", (0.2704, 0.2552, 0.2241, 0.024), "レッスン中1回"),
        El("text", (0.263, 0.3615, 0.1907, 0.0281), "本番前夜+"),
        El("text", (0.2667, 0.399, 0.4037, 0.0271), "レッスン開始時手札に入る", badge=True),
        El("text", (0.3907, 0.4271, 0.163, 0.0292), "好印象+6"),
        El("text", (0.3352, 0.4542, 0.2185, 0.0302), "ゃる気+4"),
        El("text", (0.3519, 0.5917, 0.2963, 0.0208), "カスタマイズメニュー"),
        El("text", (0.1278, 0.6115, 0.1333, 0.0219), "あと1回"),
        El("text", (0.437, 0.6125, 0.1315, 0.0208), "あと2回"),
        El("text", (0.737, 0.6115, 0.137, 0.0219), "あと2回"),
        El("text", (0.4889, 0.6781, 0.0593, 0.024), "40"),
        El("text", (0.7963, 0.6802, 0.0519, 0.0208), "40"),
        El("badge", (0.213, 0.1833, 0.0204, 0.0115), ""),
        El("badge", (0.213, 0.4146, 0.0204, 0.0115), ""),
        El("tile", (0.05, 0.1354, 0.2037, 0.1146), "本番前夜", tile_class="card"),
        El("tile", (0.05, 0.3667, 0.2037, 0.1146), "本番前夜", tile_class="card"),
    ]
    v = View(raw_elements, 1797807254.3486445)
    if mutation == "wrong_debit":
        v.find("-40", ("button",)).text = "-70"
    elif mutation == "wrong_effect_delta":
        v.find("好印象+6", ("text",)).text = "好印象+5"
    elif mutation == "wrong_effect_digit":
        v.find("ゃる気+4", ("text",)).text = "ゃる気+5"

    st = produce.ProduceState(
        run_id="t-w9-small-kana-preview",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=9,
        midterm_week=10,
        total_weeks=18,
        stamina=45,
        max_stamina=45,
        p_points=120,
        stats={"vo": 241, "da": 626, "vi": 1027},
        deck=["本番前夜+"],
        tokubetsu_target_card="本番前夜+",
        tokubetsu_selected_slot=[6, 7],
        tokubetsu_target_option="好印象+",
        tokubetsu_pending_cost=40,
    )
    steps = produce._training_steps("本番前夜+", st)
    target_step = next(s for s in steps if s["option_label"] == "好印象+")
    st.tokubetsu_pending_variant = target_step["record"]

    monkeypatch.setattr(training, "tile_evidence", lambda frame, tile: (True, False))
    monkeypatch.setattr(vision, "tile_selected", lambda frame, box, margin=1: True)
    monkeypatch.setattr(
        produce,
        "_rank_training",
        lambda cfg, name, affordable, audit, deals, state=None: (target_step, 281.81),
    )

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    rep = produce.scout_scene(v, st, training_frame=frame)
    best = rep["recommendation"]["best"]
    if mutation is None:
        assert best["kind"] == "tap_customize_confirm"
        assert best["target"] == "本番前夜+"
        assert best["option"] == "好印象+"
        assert best["cost"] == 40
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "実行する"
    else:
        assert best["kind"] == "wait_training_grid"
        assert best["reason"] == "training preview does not match the requested effect and debit"
        assert rep["planned_tap"] is None


def test_w17_training_grid_rereads_dropped_p_points_and_exits_after_declined_picker(tmp_path):
    """Live Run #9 Week 17 step 2–5 regression (`20261223-235637-初-legend-葛城リーリヤ_Agitato_`):
    1x OCR dropped top-center P-points (`43`) on the `特別指導` card list after tapping `一覧に戻る`
    with `no further positive training effect` and `カスタマイズ可能スキルカードあと0枚`.
    1) `_reread_week_p_points` must derive a compact stamina-anchored crop wide/tall enough to avoid
       clipping right-aligned digits (`43`) and recover `cs.p_points == 43`.
    2) Even if `cs.p_points` remains `None`, `exhausted_grid` + `verified_prior_balance` must tap `終了`
       when `st.p_points == 43` was just verified by `cancel_custom_picker` (`一覧に戻る`), while still
       blocking with `unknown training balance` when an unverified spend is pending."""
    from types import SimpleNamespace
    from gk.agent import training
    from gk.agent.produce_guard import ProduceGuard

    v_w17 = View(
        [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 950", "secondary"),
            El("button", (0.0593, 0.3865, 0.2741, 0.0708), "コスト値- P 20", "primary"),
            El("button", (0.363, 0.3865, 0.2741, 0.0708), "元気追加 P 70", "primary"),
            El("button", (0.6667, 0.3865, 0.2741, 0.0708), "集中+ 40", "primary"),
            El("button", (0.237, 0.7844, 0.5241, 0.0198), "カスタマイズ可能スキルカードあと0枚", "dim"),
            El("button", (0.3259, 0.8187, 0.35, 0.0583), "カスタマイズ", "primary"),
            El("button", (0.7852, 0.8167, 0.2148, 0.0625), "終了", "secondary"),
            El("text", (0.4593, 0.0437, 0.1352, 0.0219), "45/45"),
            El("text", (0.2648, 0.1375, 0.1907, 0.0281), "ひと呼吸+"),
            El("text", (0.3907, 0.175, 0.2019, 0.0281), "好調4ターン"),
            El("text", (0.3944, 0.2042, 0.1241, 0.026), "集中+6"),
            El("text", (0.3537, 0.3573, 0.2926, 0.0177), "カスタマイズメニュー"),
            El("text", (0.5315, 0.5437, 0.1611, 0.0177), "カスタマイズ中"),
            El("tile", (0.05, 0.1417, 0.2037, 0.1146), "ひと呼吸", tile_class="card"),
            El("tile", (0.5111, 0.4958, 0.2019, 0.1125), "ひと呼吸", tile_class="card"),
        ],
        1798070205.84,
    )

    # 1. `_reread_week_p_points` derives a wider/taller stamina-anchored crop (no right/bottom clip)
    #    and recovers `p_points == 43` on both `parse_week_status` and `parse_consult_screen`.
    captured_shapes: list[tuple[int, int]] = []

    class _FakeRun:
        def __init__(self):
            self._frame = np.zeros((960, 540, 3), dtype=np.uint8)
            self.service = SimpleNamespace(reader=self._reader)

        def _reader(self, img):
            captured_shapes.append(img.shape[:2])
            return {"elements": [{"kind": "text", "text": "43", "box": [0.2, 0.2, 0.6, 0.6]}]}

        async def frame(self):
            return self._frame

    v_reread = asyncio.run(produce._reread_week_p_points(_FakeRun(), v_w17))
    assert captured_shapes
    # At scale=2 with 24px border on each side, the crop width/height must exceed the old
    # clipped 73x30 px box (194x108 with 2x+border) so right-aligned digits like `43` are intact.
    h_img, w_img = captured_shapes[0]
    assert w_img > 220 and h_img > 125
    assert produce.parse_week_status(v_reread).p_points == 43
    assert produce.parse_consult_screen(v_reread).p_points == 43

    # 2. `exhausted_grid` + `verified_prior_balance` cleanly taps `終了` even when 1x OCR drops `43`.
    v_tachi = {
        "effects": [
            {"kind": "value", "line": "元気+15", "to": "元気+19"},
            {"kind": "change", "line": "パラメータ+40（好調効果を2倍適用）", "to": "パラメータ+40（好調効果を2倍適用）(2回)"},
        ],
        "source": "master",
        "picks": ["パラメータ上昇回数+ + 元気+ Lv1"],
        "pick_counts": [0, 1, 1],
    }
    v_hito = {
        "effects": [{"kind": "value", "line": "集中+5", "to": "集中+6"}],
        "source": "master",
        "picks": ["集中+ Lv1"],
        "pick_counts": [0, 0, 1],
    }

    def _make_state(history, *, pending_cost=None):
        return produce.ProduceState(
            run_id="t-w17-pp43",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            week=17,
            p_points=43,
            deck=["立ち位置チェック+", "立ち位置チェック+", "ひと呼吸+"],
            custom_cards={"立ち位置チェック+": v_tachi, "ひと呼吸+": v_hito},
            custom_card_slots={"立ち位置チェック+": [8, 6], "ひと呼吸+": [6, 6]},
            custom_receipts={
                "立ち位置チェック+": {"variant": v_tachi, "slot": [8, 6], "copies": 2},
                "ひと呼吸+": {"variant": v_hito, "slot": [6, 6], "copies": 1},
            },
            tokubetsu_customize_count=2,
            tokubetsu_pending_cost=pending_cost,
            history=history,
        )

    verified_hist = [
        {
            "ts": 1798070100.0,
            "week": 17,
            "screen": "consult",
            "p_points": 83,
            "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "立ち位置チェック+", "cost": 70, "balance": 83}},
            "planned_tap": {"label": "立ち位置チェック+をカスタマイズしました", "point": [0.49, 0.77]},
        },
        {
            "ts": 1798070150.0,
            "week": 17,
            "screen": "consult",
            "p_points": 43,
            "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "ひと呼吸+", "cost": 40, "balance": 43}},
            "planned_tap": {"label": "ひと呼吸+をカスタマイズしました", "point": [0.49, 0.77]},
        },
        {
            "ts": 1798070202.6,
            "week": 17,
            "screen": "consult",
            "p_points": 43,
            "recommendation": {"best": {"kind": "cancel_custom_picker", "target": "ひと呼吸+", "reason": "no further positive training effect"}},
            "planned_tap": {"label": "一覧に戻る", "point": [0.297, 0.848]},
        },
    ]
    st_ok = _make_state(verified_hist)
    assert training.verified_prior_balance(st_ok) is True
    guard = ProduceGuard()
    rep = produce.scout_scene(v_w17, st_ok, guard=guard)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "exit"
    assert rep["recommendation"]["best"]["scored"] is True
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "終了"
    assert guard.check_tap(v_w17, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Safety guard: unverified spend (`confirm_customize` or pending cost) must NOT bypass `unknown training balance`.
    st_pending = _make_state(verified_hist, pending_cost=40)
    assert training.verified_prior_balance(st_pending) is False
    rep_pending = produce.scout_scene(v_w17, st_pending, guard=guard)
    assert rep_pending["planned_tap"] is None
    assert rep_pending["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_pending["recommendation"]["best"]["reason"] == "unknown training balance"

    unverified_hist = [
        *verified_hist,
        {
            "ts": 1798070204.0,
            "week": 17,
            "screen": "consult",
            "p_points": 43,
            "recommendation": {"best": {"kind": "confirm_customize", "target": "ひと呼吸+", "cost": 40}},
            "planned_tap": {"label": "実行する", "point": [0.69, 0.84]},
        },
    ]
    st_unverified = _make_state(unverified_hist)
    assert training.verified_prior_balance(st_unverified) is False
    rep_unverified = produce.scout_scene(v_w17, st_unverified, guard=guard)
    assert rep_unverified["planned_tap"] is None
    assert rep_unverified["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert rep_unverified["recommendation"]["best"]["reason"] == "unknown training balance"


def test_wave70g_training_zero_balance_grid_exits_and_rereads_truncated_stamina():
    """Live Run #28 W9 step 83-86 regression (`20261229-193123-初-legend-氷渡香名江_メタモルフォーゼ_`):
    After spending the last 70P on `鳴り止まない拍手+` (`balance=0`) and returning via `一覧に戻る`
    with `カスタマイズ可能スキルカードあと1枚`, PP-OCR dropped both `29` from `29/30` (leaving `/30`)
    and the single-digit `0` P-point badge (`cs.p_points is None`).
    1) `_reread_week_stamina` recovers `29/30` from a truncated `/30` anchor without crossing left
       controls, unblocking `_reread_week_p_points` to recover `0` P-points.
    2) Even when `cs.p_points` remains `None`, `corroborated_zero_balance_grid` + `completed_grid`
       recognize the verified `0` balance on a settled grid where every non-dim card has `Pポイント不足`,
       and `scout_scene` plans the anchored `終了` tap with `ProduceGuard.check_tap == 'allow'`.
    3) Non-zero balances, uncorroborated history, pending spends, missing `Pポイント不足` badges,
       open dialogs/confirm modals, and active `tokubetsu_target_card` all stay strictly fail-closed."""
    from types import SimpleNamespace
    from gk.agent import training
    from gk.agent.produce_guard import ProduceGuard

    def _grid_view(*, include_badges=True, dialog=None, p_points_el=None):
        els = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", "secondary"),
            El("button", (0.0593, 0.3865, 0.2741, 0.0708), "集中+ P 70", "dim"),
            El("button", (0.363, 0.3865, 0.2741, 0.0708), "好調+ P 70", "dim"),
            El("button", (0.3222, 0.8167, 0.3556, 0.0625), "カスタマイズ", "dim"),
            El("button", (0.7926, 0.8177, 0.2074, 0.0604), "終了", "secondary"),
            El("text", (0.5167, 0.0437, 0.0796, 0.0229), "/30"),
            El("text", (0.263, 0.1375, 0.3481, 0.0271), "鳴り止まない拍手+"),
            El("text", (0.3944, 0.176, 0.1241, 0.026), "集中+5"),
            El("text", (0.3944, 0.2042, 0.1963, 0.025), "好調5ターン"),
            El("text", (0.3944, 0.2313, 0.3315, 0.0271), "消費体力減少3ターン"),
            El("text", (0.2667, 0.2625, 0.3667, 0.0208), "重複不可レッスン中1回"),
            El("text", (0.3519, 0.3573, 0.2963, 0.0177), "カスタマイズメニュー"),
            El("text", (0.0685, 0.4542, 0.2593, 0.0229), "カスタマイズ上限"),
            El("text", (0.3685, 0.4542, 0.2611, 0.0229), "カスタマイズ上限"),
            El("text", (0.2463, 0.7854, 0.5111, 0.0177), "カスタマイズ可能スキルカードあと1枚"),
            El("tile", (0.05, 0.1417, 0.2037, 0.1146), "鳴り止まない拍手", tile_class="card"),
            El("tile", (0.0667, 0.4958, 0.2, 0.1125), "軽い足取り+", tile_class="card"),
            El("tile", (0.2889, 0.4969, 0.2, 0.1125), "軌道修正+", tile_class="card"),
            El("tile", (0.7333, 0.6208, 0.2, 0.1125), "柔らかな光の中で", "dim", tile_class="card"),
        ]
        if include_badges:
            els.extend([
                El("text", (0.0852, 0.4979, 0.1648, 0.0177), "Pポイント不足"),
                El("text", (0.2981, 0.4979, 0.1741, 0.0177), "Pポイント不足"),
            ])
        if p_points_el is not None:
            els.append(p_points_el)
        if dialog is not None:
            els.append(dialog)
        return View(els, 1798573041.97)

    v_nari = {
        "effects": [{"kind": "value", "line": "好調3ターン", "to": "好調5ターン"}],
        "source": "master",
        "picks": ["好調+"],
        "pick_counts": [0, 1],
    }

    def _make_state(history, *, p_points=0, pending_cost=None, target_card=None, selected_slot=None):
        return produce.ProduceState(
            run_id="t-w9-pp0",
            idol="氷渡香名江【メタモルフォーゼ】",
            plan="センス",
            week=9,
            p_points=p_points,
            deck=["軽い足取り+", "軌道修正+", "鳴り止まない拍手+"],
            custom_cards={"鳴り止まない拍手+": v_nari},
            custom_card_slots={"鳴り止まない拍手+": [6, 7]},
            custom_receipts={"鳴り止まない拍手+": {"variant": v_nari, "slot": [6, 7], "copies": 1}},
            tokubetsu_customize_count=1,
            tokubetsu_pending_cost=pending_cost,
            tokubetsu_target_card=target_card,
            tokubetsu_selected_slot=selected_slot,
            history=history,
        )

    verified_hist = [
        {
            "ts": 1798573000.0,
            "week": 9,
            "screen": "consult",
            "p_points": 0,
            "recommendation": {
                "best": {"kind": "ack_custom_receipt", "target": "鳴り止まない拍手+", "cost": 70, "balance": 0}
            },
            "planned_tap": {"label": "鳴り止まない拍手+をカスタマイズしました", "point": [0.4917, 0.7714]},
        },
        {
            "ts": 1798573005.0,
            "week": 9,
            "screen": "consult",
            "p_points": 0,
            "recommendation": {
                "best": {
                    "kind": "cancel_custom_picker",
                    "target": "鳴り止まない拍手+",
                    "reason": "verified maximum levels on this card",
                }
            },
            "planned_tap": {"label": "一覧に戻る", "point": [0.29725, 0.84795]},
        },
    ]

    # 1. `_reread_week_stamina` recovers truncated `/30` -> `29/30`, unblocking `_reread_week_p_points` -> `0`.
    v_grid = _grid_view()
    calls: list[tuple[int, int]] = []

    class _FakeRun:
        def __init__(self):
            self._frame = np.zeros((960, 540, 3), dtype=np.uint8)
            self.service = SimpleNamespace(reader=self._reader)

        def _reader(self, img):
            calls.append(img.shape[:2])
            if len(calls) == 1:
                return {"elements": [{"kind": "text", "text": "29/30", "box": [0.1, 0.1, 0.8, 0.8]}]}
            return {"elements": [{"kind": "text", "text": "0", "box": [0.2, 0.2, 0.6, 0.6]}]}

        async def frame(self):
            return self._frame

    async def _run_reread():
        r = _FakeRun()
        v_stam = await produce._reread_week_stamina(r, v_grid)
        v_pp = await produce._reread_week_p_points(r, v_stam, state=_make_state(verified_hist))
        return v_stam, v_pp

    v_stam, v_pp = asyncio.run(_run_reread())
    assert (produce.parse_week_status(v_stam).stamina, produce.parse_week_status(v_stam).max_stamina) == (29, 30)
    assert produce.parse_week_status(v_pp).p_points == 0
    assert produce.parse_consult_screen(v_pp).p_points == 0

    # 2. Positive: direct `scout_scene` with dropped `0` (`cs.p_points is None`) exits via anchored `終了`.
    st_ok = _make_state(verified_hist)
    cs_grid = produce.parse_consult_screen(v_grid)
    assert cs_grid.p_points is None
    assert training.corroborated_zero_balance_grid(v_grid, cs_grid, st_ok) is True
    assert training.completed_grid(v_grid, cs_grid, st_ok) is True
    guard = ProduceGuard()
    rep = produce.scout_scene(v_grid, st_ok, guard=guard)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "exit"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "終了"
    assert guard.check_tap(v_grid, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Fail-closed negatives:
    # 3a. Non-zero balance (`st.p_points == 40`) must NOT bypass `unknown training balance`.
    st_nonzero = _make_state(
        [{**verified_hist[1], "p_points": 40}],
        p_points=40,
    )
    assert training.corroborated_zero_balance_grid(v_grid, cs_grid, st_nonzero) is False
    rep_nz = produce.scout_scene(v_grid, st_nonzero, guard=guard)
    assert rep_nz["planned_tap"] is None
    assert rep_nz["recommendation"]["best"] == {"kind": "wait_training_grid", "reason": "unknown training balance"}

    # 3b. Uncorroborated history (empty or unverified `confirm_customize` / pending cost) fails closed.
    for st_bad in (
        _make_state([]),
        _make_state(verified_hist, pending_cost=70),
        _make_state([
            *verified_hist,
            {
                "ts": 1798573010.0,
                "week": 9,
                "screen": "consult",
                "p_points": 0,
                "recommendation": {"best": {"kind": "confirm_customize", "target": "軽い足取り+", "cost": 40}},
                "planned_tap": {"label": "実行する", "point": [0.69, 0.90]},
            },
        ]),
        _make_state(verified_hist, target_card="軽い足取り+", selected_slot=[2, 6]),
    ):
        assert training.corroborated_zero_balance_grid(v_grid, cs_grid, st_bad) is False
        rep_bad = produce.scout_scene(v_grid, st_bad, guard=guard)
        assert rep_bad["planned_tap"] is None
        assert rep_bad["recommendation"]["best"]["kind"] == "wait_training_grid"
        assert rep_bad["recommendation"]["best"]["reason"] == "unknown training balance"

    # 3c. Missing `Pポイント不足` badge on any non-dim grid card fails closed.
    v_no_badges = _grid_view(include_badges=False)
    cs_no_badges = produce.parse_consult_screen(v_no_badges)
    assert training.corroborated_zero_balance_grid(v_no_badges, cs_no_badges, _make_state(verified_hist)) is False
    rep_nb = produce.scout_scene(v_no_badges, _make_state(verified_hist), guard=guard)
    assert rep_nb["planned_tap"] is None
    assert rep_nb["recommendation"]["best"] == {"kind": "wait_training_grid", "reason": "unknown training balance"}

    # 3d. Open dialog / confirm modal fails closed.
    v_dialog = _grid_view(dialog=El("dialog", (0.1, 0.2, 0.8, 0.6), "カスタマイズ実行確認"))
    cs_dialog = produce.parse_consult_screen(v_dialog)
    assert training.corroborated_zero_balance_grid(v_dialog, cs_dialog, _make_state(verified_hist)) is False
    rep_dlg = produce.scout_scene(v_dialog, _make_state(verified_hist), guard=guard)
    assert rep_dlg["planned_tap"] is None


def test_wave70q_maxed_grid_with_dropped_cap_badge_verifies_and_fails_closed(monkeypatch, tmp_path):
    """Wave 70Q (Live Run #29 W9 step 23): After returning via 一覧に戻る from a maxed 3-option
    card (深呼吸+ 好調+ Lv3, 510P, あと1枚), PP-OCR dropped 1 of 3 `カスタマイズ上限` badges on the
    rightmost dimmed pill (`好調+`). `completed_grid` must corroborate the dropped badge via the
    3 dimmed option buttons and plan an anchored next-card tap (or 終了), while failing closed
    on active buttons, `あとN回`, zero cap badges, missing/mismatched dimmed buttons, dialogs,
    or missing `cancel_custom_picker` history."""
    from gk.agent import training
    from gk.agent.produce_guard import ProduceGuard

    def _make_view(
        *,
        cap_count: int = 2,
        customize_state: str = "dim",
        third_btn_state: str = "dim",
        third_btn_text: str = "好調+",
        include_third_btn: bool = True,
        extra_els: list[El] | None = None,
    ) -> View:
        els = [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "特別指導", "secondary"),
            El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", "secondary"),
            El("button", (0.3889, 0.0729, 0.2222, 0.0333), "510", "dim"),
            El("button", (0.0593, 0.3865, 0.2741, 0.0708), "パラメータ追加 P 70", "dim"),
            El("button", (0.363, 0.3865, 0.2741, 0.0708), "集中+ P 40", "dim"),
            El("button", (0.3222, 0.8167, 0.3556, 0.0625), "カスタマイズ", customize_state),
            El("button", (0.7852, 0.8167, 0.2148, 0.0625), "終了", "secondary"),
            El("text", (0.4537, 0.0406, 0.1481, 0.0281), "24/30"),
            El("text", (0.263, 0.1365, 0.1537, 0.0292), "深呼吸+"),
            El("text", (0.3963, 0.176, 0.1222, 0.026), "集中+3"),
            El("text", (0.3944, 0.2021, 0.313, 0.0292), "集中が3以上の場合、"),
            El("text", (0.7759, 0.201, 0.0889, 0.0302), "好調"),
            El("text", (0.2685, 0.2333, 0.1185, 0.0219), "7ターン"),
            El("text", (0.3519, 0.3573, 0.2944, 0.0177), "カスタマイズメニュー"),
            El("text", (0.2463, 0.7854, 0.5111, 0.0177), "カスタマイズ可能スキルカードあと1枚"),
            El("tile", (0.05, 0.1417, 0.2037, 0.1146), "深呼吸", tile_class="card"),
            El("tile", (0.0667, 0.4958, 0.2, 0.1125), "奥義、受け流し!", tile_class="card"),
            El("tile", (0.2889, 0.4958, 0.2, 0.1125), "トークタイム", tile_class="card"),
            El("tile", (0.5111, 0.4958, 0.2, 0.1125), "勢い任せ", tile_class="card"),
            El("tile", (0.7333, 0.4958, 0.2, 0.1125), "エキサイト", tile_class="card"),
            El("tile", (0.0667, 0.6208, 0.2, 0.1125), "ひと呼吸", tile_class="card"),
            El("tile", (0.2889, 0.6208, 0.2, 0.1125), "深呼吸", tile_class="card"),
            El("tile", (0.5111, 0.6208, 0.2, 0.1125), "スリリング", tile_class="card"),
            El("tile", (0.7333, 0.6208, 0.2, 0.1125), "柔らかな光の中で", tile_class="card"),
        ]
        if include_third_btn:
            els.append(El("button", (0.6667, 0.3865, 0.2741, 0.0708), third_btn_text, third_btn_state))
        cap_boxes = [
            (0.0704, 0.4573, 0.2537, 0.0177),
            (0.3741, 0.4573, 0.2519, 0.0177),
            (0.6778, 0.4573, 0.2519, 0.0177),
        ]
        for box in cap_boxes[:cap_count]:
            els.append(El("text", box, "カスタマイズ上限"))
        if extra_els:
            els.extend(extra_els)
        return View(els, 1798585290.5, size=(540, 960))

    variant = {
        "effects": [{"kind": "value", "line": "集中が3以上の場合、好調3ターン", "to": "集中が3以上の場合、好調7ターン"}],
        "source": "master",
        "picks": ["好調+ Lv3"],
        "pick_counts": [0, 0, 3],
    }

    def _make_state(*, with_cancel: bool = True) -> produce.ProduceState:
        history = [
            {
                "ts": 1798585207.2,
                "week": 9,
                "screen": "consult",
                "p_points": 510,
                "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "深呼吸+", "cost": 70, "balance": 510}},
                "planned_tap": {"label": "深呼吸+をカスタマイズしました", "point": [0.437, 0.772]},
            },
        ]
        if with_cancel:
            history.append({
                "ts": 1798585209.7,
                "week": 9,
                "screen": "consult",
                "p_points": 510,
                "recommendation": {"best": {"kind": "cancel_custom_picker", "target": "深呼吸+", "reason": "verified maximum levels on this card"}},
                "planned_tap": {"label": "一覧に戻る", "point": [0.297, 0.848]},
            })
        return produce.ProduceState(
            run_id="t-wave70q",
            idol="氷渡香名江【メタモルフォーゼ】",
            plan="センス",
            week=9,
            p_points=510,
            deck=[
                "パフォーマンスの基本+",
                "奥義、受け流し！+",
                "トークタイム+",
                "勢い任せ+",
                "エキサイト+",
                "ひと呼吸+",
                "深呼吸+",
                "スリリング+",
                "柔らかな光の中で",
            ],
            custom_cards={"深呼吸+": variant},
            custom_card_slots={"深呼吸+": [4, 6]},
            custom_receipts={"深呼吸+": {"variant": variant, "slot": [4, 6], "copies": 1}},
            tokubetsu_customize_count=1,
            history=history,
        )

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(training, "missing_peer", lambda _f, _t: False)
    monkeypatch.setattr(
        training,
        "tile_evidence",
        lambda _f, tile: (False, True) if tile.text == "柔らかな光の中で" else (True, False),
    )

    def _fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        if card_name == "エキサイト+" and steps:
            s = steps[0]
            audit["ranked"].append({
                "target": card_name,
                "candidate": s["step_label"],
                "mean_score": 16200.0,
                "delta_vs_base": 350.0,
                "win_rate_vs_base": 0.75,
                "se": 80.0,
                "cost": s["cost"],
                "effects": s["record"]["effects"],
            })
            return (s, 350.0)
        return None

    monkeypatch.setattr(produce, "_rank_training", _fake_rank)

    # 1. Positive: 2 of 3 `カスタマイズ上限` badges + all 3 dimmed option buttons -> selects next card.
    v_ok = _make_view(cap_count=2)
    st_ok = _make_state()
    cs_ok = produce.parse_consult_screen(v_ok)
    assert training.completed_grid(v_ok, cs_ok, st_ok, frame=frame) is True
    guard = ProduceGuard()
    rep = produce.scout_scene(v_ok, st_ok, deals=16, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "select_custom_card"
    assert rep["recommendation"]["best"]["target"] == "エキサイト+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "エキサイト"
    assert guard.check_tap(v_ok, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Fail-closed negatives:
    neg_views = [
        _make_view(cap_count=2, customize_state="primary"),
        _make_view(cap_count=2, third_btn_state="primary"),
        _make_view(cap_count=2, extra_els=[El("text", (0.7, 0.4573, 0.15, 0.018), "あと1回")]),
        _make_view(cap_count=0),
        _make_view(cap_count=2, include_third_btn=False),
        _make_view(cap_count=2, third_btn_text="元気+"),
        _make_view(cap_count=2, extra_els=[El("dialog", (0.1, 0.2, 0.8, 0.6), "カスタマイズ実行確認")]),
    ]
    for v_bad in neg_views:
        cs_bad = produce.parse_consult_screen(v_bad)
        assert training.completed_grid(v_bad, cs_bad, _make_state(), frame=frame) is False
        rep_bad = produce.scout_scene(v_bad, _make_state(), deals=16, guard=guard, training_frame=frame)
        assert rep_bad["planned_tap"] is None

    # Missing prior cancel_custom_picker history also fails closed.
    assert training.completed_grid(v_ok, cs_ok, _make_state(with_cancel=False), frame=frame) is False
    rep_no_cancel = produce.scout_scene(v_ok, _make_state(with_cancel=False), deals=16, guard=guard, training_frame=frame)
    assert rep_no_cancel["planned_tap"] is None
    assert rep_no_cancel["recommendation"]["best"] == {
        "kind": "wait_training_grid",
        "reason": "unverified training menu context",
    }

    # 3. Isolated saved-frame replay of Live Run #29 paused3 (read-only inputs, tmp_path isolation).
    from pathlib import Path

    scene_path = Path("/tmp/run29_meta_paused3_scene.json")
    frame_path = Path("/tmp/run29_meta_paused3.jpg")
    state_path = Path("/media/gakumas/data/produce/runs/20261229-225840-初-legend-氷渡香名江_メタモルフォーゼ_.json")
    if scene_path.is_file() and frame_path.is_file() and state_path.is_file():
        import cv2
        import json

        iso_state = tmp_path / state_path.name
        iso_state.write_text(state_path.read_text(encoding="utf-8"), encoding="utf-8")
        v_live = View.parse(json.loads(scene_path.read_text(encoding="utf-8"))["payload"])
        f_live = cv2.imread(str(frame_path))
        st_live = produce.ProduceState.from_dict(json.loads(iso_state.read_text(encoding="utf-8")))
        cs_live = produce.parse_consult_screen(v_live)
        assert training.completed_grid(v_live, cs_live, st_live, frame=f_live) is True
        rep_live = produce.scout_scene(v_live, st_live, deals=16, guard=guard, training_frame=f_live)
        assert rep_live["screen"] == "consult"
        assert rep_live["recommendation"]["best"]["kind"] in ("select_custom_card", "exit")
        assert rep_live["planned_tap"] is not None
        assert guard.check_tap(v_live, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"


def _render_price_pill_frame(
    digits_str: str,
    *,
    with_p_coin: bool = True,
    touch_right_edge: bool = False,
    corrupt_blob: bool = False,
    width: int = 540,
    height: int = 960,
    btn_box: tuple[float, float, float, float] = (0.0593, 0.3865, 0.2741, 0.0708),
) -> np.ndarray:
    """Render a synthetic 特別指導 option button with a white price pill, yellow P-coin, and digits."""
    import cv2
    from gk.agent import cards

    frame = np.full((height, width, 3), 230, dtype=np.uint8)
    bx, by, bw, bh = btn_box
    x0, y0 = round(bx * width), round(by * height)
    x1, y1 = round((bx + bw) * width), round((by + bh) * height)
    # Pink-orange card body
    frame[y0:y1, x0:x1] = (119, 60, 255)
    # White price pill in the lower portion of the button
    pw, ph = x1 - x0, y1 - y0
    px0, px1 = x0 + round(0.15 * pw), x0 + round(0.85 * pw)
    py0, py1 = y0 + round(0.71 * ph), y0 + round(0.99 * ph)
    frame[py0:py1, px0:px1] = (255, 255, 255)
    pill_h = py1 - py0
    if with_p_coin:
        cy = py0 + pill_h // 2
        cx = px0 + round(0.55 * pill_h)
        cv2.circle(frame, (cx, cy), max(4, round(0.38 * pill_h)), (0, 220, 240), -1)
    dh = max(10, round(0.62 * pill_h))
    dw = max(7, round(0.45 * pill_h))
    gap = max(2, round(0.12 * pill_h))
    if touch_right_edge:
        cur_x = px1 - dw
    else:
        total_w = len(digits_str) * dw + max(0, len(digits_str) - 1) * gap
        cur_x = px0 + round(0.58 * (px1 - px0)) - total_w // 2
    dy = py0 + (pill_h - dh) // 2
    for ch in digits_str:
        ref = cards.DIGITS[ch]
        glyph = cv2.resize(ref, (dw, dh), interpolation=cv2.INTER_AREA)
        mask = glyph > 127
        roi = frame[dy:dy + dh, cur_x:cur_x + dw]
        roi[mask] = (45, 45, 45)
        cur_x += dw + gap
    if corrupt_blob:
        frame[dy:dy + dh, px0 + round(0.32 * (px1 - px0)):px0 + round(0.78 * (px1 - px0))] = (45, 45, 45)
    return frame


def test_wave71l_menu_button_price_from_frame_and_dropped_price_match():
    """Wave 71L: synthetic unit tests for pixel price pill reading & strict fail-closed guards."""
    from gk.agent import training

    btn_box = (0.0593, 0.3865, 0.2741, 0.0708)
    for expected in (20, 40, 70, 120):
        frame = _render_price_pill_frame(str(expected), btn_box=btn_box)
        assert training.menu_button_price_from_frame(frame, btn_box) == expected

    # Fail-closed negatives for menu_button_price_from_frame
    assert training.menu_button_price_from_frame(None, btn_box) is None
    assert training.menu_button_price_from_frame(np.zeros((960, 540, 3), dtype=np.uint8), btn_box) is None
    assert training.menu_button_price_from_frame(_render_price_pill_frame("40", with_p_coin=False), btn_box) is None
    assert training.menu_button_price_from_frame(_render_price_pill_frame("40", touch_right_edge=True), btn_box) is None
    assert training.menu_button_price_from_frame(_render_price_pill_frame("40", corrupt_blob=True), btn_box) is None

    # _match_menu_button_dropped_price positive & fail-closed negatives
    step = {"option_label": "元気分パラメータ+", "cost": 40}
    all_labels = ["元気分パラメータ+", "やる気分パラメータ追加", "体力消費コスト値-"]
    frame_40 = _render_price_pill_frame("40", btn_box=btn_box)
    frame_70 = _render_price_pill_frame("70", btn_box=btn_box)

    btn_dropped = El("button", btn_box, "元気分パラメータ", "primary")
    plus_inside = El("text", (0.1852, 0.4167, 0.0204, 0.0094), "+")
    other_btn = El("button", (0.363, 0.3865, 0.2741, 0.0708), "やる気分パラメー 夕追加 70", "primary")
    menu_ok = [btn_dropped, plus_inside, other_btn]
    assert training._match_menu_button_dropped_price(menu_ok, [btn_dropped, other_btn], frame_40, step, all_labels) is btn_dropped

    # Wrong price in frame -> fail closed
    assert training._match_menu_button_dropped_price(menu_ok, [btn_dropped, other_btn], frame_70, step, all_labels) is None
    # Conflicting OCR price on button -> never override OCR with frame pill
    btn_wrong_ocr = El("button", btn_box, "元気分パラメータ 50", "primary")
    assert training._match_menu_button_dropped_price([btn_wrong_ocr, other_btn], [btn_wrong_ocr, other_btn], frame_40, step, all_labels) is None
    # Conflicting contained OCR price -> fail closed
    wrong_price_inside = El("text", (0.1852, 0.435, 0.04, 0.015), "50")
    assert training._match_menu_button_dropped_price([btn_dropped, plus_inside, wrong_price_inside, other_btn], [btn_dropped, other_btn], frame_40, step, all_labels) is None
    # Wrong contained sign ('-' instead of '+') -> fail closed
    minus_inside = El("text", (0.1852, 0.4167, 0.0204, 0.0094), "-")
    assert training._match_menu_button_dropped_price([btn_dropped, minus_inside, other_btn], [btn_dropped, other_btn], frame_40, step, all_labels) is None
    # Wrong effect label -> fail closed
    btn_wrong_lbl = El("button", btn_box, "好調+", "primary")
    assert training._match_menu_button_dropped_price([btn_wrong_lbl, other_btn], [btn_wrong_lbl, other_btn], frame_40, step, all_labels) is None
    # Overlapping button -> fail closed
    overlap_btn = El("button", (0.10, 0.39, 0.20, 0.06), "元気分パラメータ", "primary")
    assert training._match_menu_button_dropped_price([btn_dropped, overlap_btn], [btn_dropped, overlap_btn], frame_40, step, all_labels) is None


def test_wave71l_run30_paused10_dropped_price_replay_and_fail_closed(monkeypatch, tmp_path):
    """Wave 71L: saved-frame replay of Run #30 W9 特別指導 paused10 (元気な挨拶+) + fail-closed checks."""
    import json
    from pathlib import Path
    import cv2
    from gk.agent import training
    from gk.agent.produce_guard import ProduceGuard

    scene_path = Path("/tmp/run30_kotone_paused10_scene.json")
    frame_path = Path("/tmp/run30_kotone_paused10.jpg")
    live_runs_dir = Path("/media/gakumas/data/produce/runs")
    cid = "20261230-043041-初-legend-藤田ことね_ガラクタロード_"
    saved_json = live_runs_dir / f"{cid}.json"
    if not (scene_path.is_file() and frame_path.is_file() and saved_json.is_file()):
        pytest.skip("Run #30 paused10 fixtures not present")

    # Isolate the Run #30 campaign lineage up to `cid` in tmp_path so newer live segments never break restore.
    iso_data_dir = tmp_path / "data"
    iso_runs_dir = iso_data_dir / "produce" / "runs"
    iso_runs_dir.mkdir(parents=True, exist_ok=True)
    queue = [cid]
    copied: set[str] = set()
    while queue:
        seg_id = queue.pop()
        if not seg_id or seg_id in copied:
            continue
        seg_json = live_runs_dir / f"{seg_id}.json"
        if not seg_json.is_file():
            continue
        copied.add(seg_id)
        seg_text = seg_json.read_text(encoding="utf-8")
        (iso_runs_dir / f"{seg_id}.json").write_text(seg_text, encoding="utf-8")
        seg_jsonl = live_runs_dir / f"{seg_id}.jsonl"
        if seg_jsonl.is_file():
            (iso_runs_dir / f"{seg_id}.jsonl").write_text(seg_jsonl.read_text(encoding="utf-8"), encoding="utf-8")
        seg_data = json.loads(seg_text)
        for key in ("campaign_parent", "campaign_origin"):
            parent = seg_data.get(key)
            if isinstance(parent, str) and parent:
                queue.append(parent)
        for src in seg_data.get("campaign_sources") or ():
            if isinstance(src, str) and src:
                queue.append(src)

    # Verify exact pixel pill reading on all 3 live menu buttons
    frame = cv2.imread(str(frame_path))
    v_live = View.parse(json.loads(scene_path.read_text(encoding="utf-8"))["payload"])
    menu_btns = sorted(
        (e for e in v_live.all("button") if 0.36 < e.centre[1] < 0.48),
        key=lambda e: e.centre[0],
    )
    assert [training.menu_button_price_from_frame(frame, b.box) for b in menu_btns] == [40, 70, 20]

    def _fake_rank(_cfg, card_name, steps, audit, _deals, **_kwargs):
        target = next((s for s in steps if s["option_label"] == "やる気分パラメータ追加"), steps[0])
        audit["ranked"].append({
            "target": card_name,
            "candidate": target["step_label"],
            "mean_score": 17000.0,
            "delta_vs_base": 444.31,
            "win_rate_vs_base": 0.78,
            "se": 75.0,
            "cost": target["cost"],
            "effects": target["record"]["effects"],
        })
        return (target, 444.31)

    monkeypatch.setattr(produce, "_rank_training", _fake_rank)
    training.clear_rank_cache()

    def _restore_state(view: View, fr: np.ndarray) -> produce.ProduceState:
        saved = json.loads((iso_runs_dir / f"{cid}.json").read_text(encoding="utf-8"))
        st = produce.ProduceState(
            run_id="wave71l-replay",
            scenario=saved["scenario"],
            difficulty=saved["difficulty"],
            idol=saved["idol"],
            plan=saved["plan"],
            dry_run=True,
        )
        st.run_data_dir = iso_data_dir
        v2 = View(view.elements, view.ts + 1.0)
        produce._restore_training_menu(iso_data_dir, st, cid, (view, v2), frames=(fr, fr))
        return st

    # 1. Positive replay: produces tap_customize on カスタマイズ passing ProduceGuard
    st_ok = _restore_state(v_live, frame)
    guard = ProduceGuard()
    rep = produce.scout_scene(v_live, st_ok, deals=32, guard=guard, training_frame=frame)
    assert rep["screen"] == "consult"
    assert rep["recommendation"]["best"]["kind"] == "tap_customize"
    assert rep["recommendation"]["best"]["target"] == "元気な挨拶+"
    assert rep["recommendation"]["best"]["option"] == "やる気分パラメータ追加"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "カスタマイズ"
    assert guard.check_tap(v_live, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Fail-closed negative: conflicting OCR price on button 0 ('元気分パラメータ 50')
    els_wrong_ocr = [
        El(e.kind, e.box, "元気分パラメータ 50", e.state, e.badge, e.tile_class, e.ref)
        if e is menu_btns[0] else e
        for e in v_live.elements
    ]
    v_wrong_ocr = View(els_wrong_ocr, v_live.ts)
    rep_wrong_ocr = produce.scout_scene(v_wrong_ocr, _restore_state(v_live, frame), deals=32, guard=guard, training_frame=frame)
    assert rep_wrong_ocr["planned_tap"] is None
    assert rep_wrong_ocr["recommendation"]["best"]["reason"] == "training menu effect or price differs from master"

    # 3. Fail-closed negative: wrong effect sign inside button 0 ('+' -> '-')
    els_wrong_sign = [
        El(e.kind, e.box, "-", e.state, e.badge, e.tile_class, e.ref)
        if e.kind == "text" and e.text == "+" else e
        for e in v_live.elements
    ]
    v_wrong_sign = View(els_wrong_sign, v_live.ts)
    rep_wrong_sign = produce.scout_scene(v_wrong_sign, _restore_state(v_live, frame), deals=32, guard=guard, training_frame=frame)
    assert rep_wrong_sign["planned_tap"] is None
    assert rep_wrong_sign["recommendation"]["best"]["reason"] == "training menu effect or price differs from master"

    # 4. Fail-closed negative: genuinely wrong price in the frame (copy button 1's 70 pill onto button 0)
    H, W = frame.shape[:2]
    frame_wrong_pill = frame.copy()
    b0x, b0y, b0w, b0h = (round(a * b) for a, b in zip(menu_btns[0].box, (W, H, W, H)))
    b1x, b1y, b1w, b1h = (round(a * b) for a, b in zip(menu_btns[1].box, (W, H, W, H)))
    py_off = round(b0h * 0.55)
    frame_wrong_pill[b0y + py_off:b0y + b0h, b0x:b0x + b0w] = frame[b1y + py_off:b1y + b0h, b1x:b1x + b0w]
    assert training.menu_button_price_from_frame(frame_wrong_pill, menu_btns[0].box) == 70
    rep_wrong_pill = produce.scout_scene(v_live, _restore_state(v_live, frame), deals=32, guard=guard, training_frame=frame_wrong_pill)
    assert rep_wrong_pill["planned_tap"] is None
    assert rep_wrong_pill["recommendation"]["best"]["reason"] == "training menu effect or price differs from master"

    # 5. Fail-closed negative: erased / unreadable price pill on button 0
    frame_blank_pill = frame.copy()
    frame_blank_pill[b0y + py_off:b0y + b0h, b0x:b0x + b0w] = 255
    assert training.menu_button_price_from_frame(frame_blank_pill, menu_btns[0].box) is None
    rep_blank_pill = produce.scout_scene(v_live, _restore_state(v_live, frame), deals=32, guard=guard, training_frame=frame_blank_pill)
    assert rep_blank_pill["planned_tap"] is None
    assert rep_blank_pill["recommendation"]["best"]["reason"] == "training menu effect or price differs from master"
