"""Wave 9C regression tests: week lock, class/lesson terminal wiring, upgrade pill & unavailable targets."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import cv2
import pytest

from gk.agent import produce, shop_target, terminal, upgrade_receipt
from gk.agent.produce import ProduceState
from gk.agent.produce_guard import ProduceGuard
from gk.agent.scene import El, View


def _evidence_dir(prefix: str) -> Path | None:
    data = Path(os.environ.get("GK_DATA", "../data"))
    return next((data / "produce" / "evidence").glob(f"{prefix}*"), None)


def _load_scene_and_img(ev_dir: Path, seq: int):
    recs = [json.loads(line) for line in (ev_dir / "events.jsonl").read_text().splitlines()]
    row = next(r for r in recs if r.get("seq") == seq)
    view = produce._as_view(row["scene"])
    img_file = (row.get("image") or {}).get("file")
    img = cv2.imread(str(ev_dir / img_file)) if img_file else None
    return view, img


# ───────────────────────────── Task 1: last_week_pick occlusion lock ─────────────────────────────

def test_replay_w8_20261214_225554_occluded_consult_never_switches_to_rest():
    ev_dir = _evidence_dir("20261214-225554")
    if ev_dir is None:
        pytest.skip("private W8 20261214-225554 evidence absent")
    v414, _ = _load_scene_and_img(ev_dir, 414)
    v419, _ = _load_scene_and_img(ev_dir, 419)
    v422, img422 = _load_scene_and_img(ev_dir, 422)
    v427, img427 = _load_scene_and_img(ev_dir, 427)

    st = ProduceState(
        run_id="replay-w8",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        specialty="ダンス",
        week=8,
        stamina=33,
        max_stamina=45,
        p_points=370,
        stats={"vo": 353, "da": 655, "vi": 784},
        growth_reading={"source": "week_schedule", "idol_id": "i_card-kllj-3-022",
                        "growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}},
        terminal_version=1,
    )
    # Tap 1 chooses 相談 on seq 414.
    def fake_activity(state, options, deals):
        consult = next(o for o in options if o["kind"] == "consult")
        ranked = (produce.produce_pick.WeekActionScore(consult, "consult", None, False, 13808.9, "mean final evaluation"),)
        return produce.produce_pick.WeekRecommendation(consult, "consult", None, 13808.9, "mean final evaluation", ranked), {}

    with patch.object(terminal, "activity", fake_activity):
        r1 = produce.scout_scene(v414, st, deals=8, guard=ProduceGuard())
    assert r1["planned_tap"]["label"] == "相談"
    assert st.last_week_pick is not None and st.last_week_pick["kind"] == "consult"

    # seq 419: tooltip appeared, 相談 label disappeared, SELECT not OCR'd yet -> wait_week_confirm, never 休む.
    with patch.object(terminal, "activity", side_effect=AssertionError("must not rerank while occluded")):
        r2 = produce.scout_scene(v419, st, deals=8, guard=ProduceGuard())
    assert r2["screen"] == "week_schedule"
    assert r2["recommendation"]["kind"] == "wait_week_confirm"
    assert r2["planned_tap"] is None
    assert st.last_week_pick is not None and st.last_week_pick["kind"] == "consult"

    # seq 422: partial 'SEI' badge under 相談 -> live scout locates the white tile above 'SEI' and confirms 相談.
    st_422 = ProduceState.from_dict(st.to_dict())
    st_422.last_week_pick = dict(st.last_week_pick)
    r_422 = asyncio.run(produce._scout_live_scene(
        NS(frame=lambda: asyncio.sleep(0, result=img422)), v422, st_422, 8, ProduceGuard()
    ))
    assert r_422["recommendation"]["kind"] == "confirm_selected"
    assert r_422["planned_tap"] is not None
    assert r_422["planned_tap"]["label"] == "SEI"
    assert r_422["planned_tap"]["point"] == pytest.approx([0.501, 0.769], abs=0.01)
    assert st_422.rest_weeks == []

    # seq 427: 'SELECI' badge -> live scout confirms 相談 tile center directly.
    st_427 = ProduceState.from_dict(st.to_dict())
    st_427.last_week_pick = dict(st.last_week_pick)
    r_427 = asyncio.run(produce._scout_live_scene(
        NS(frame=lambda: asyncio.sleep(0, result=img427)), v427, st_427, 8, ProduceGuard()
    ))
    assert r_427["recommendation"]["kind"] == "confirm_selected"
    assert r_427["planned_tap"] is not None
    assert r_427["planned_tap"]["label"] == "SELECI"
    assert r_427["planned_tap"]["point"] == pytest.approx([0.501, 0.769], abs=0.01)
    assert st_427.rest_weeks == []


def test_replay_w16_20261215_060651_occluded_da_lesson_confirms_without_switching_to_vo():
    ev_dir = _evidence_dir("20261215-060651")
    if ev_dir is None:
        pytest.skip("private W16 20261215-060651 evidence absent")
    v95, _ = _load_scene_and_img(ev_dir, 95)

    st = ProduceState(
        run_id="replay-w16",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        specialty="ダンス",
        week=16,
        stamina=45,
        max_stamina=45,
        p_points=240,
        stats={"vo": 738, "da": 1355, "vi": 1083},
        terminal_version=1,
    )
    st.last_week_pick = {
        "week": 16,
        "kind": "lesson",
        "stat": "da",
        "label": "Da.レッスン",
        "point": [0.5, 0.8443],
        "box": [0.3981, 0.8302, 0.2037, 0.0281],
        "waits": 0,
    }
    rep = asyncio.run(produce._scout_live_scene(NS(), v95, st, 8, ProduceGuard()))
    assert rep["screen"] == "week_schedule"
    assert rep["recommendation"]["kind"] == "confirm_selected"
    assert rep["recommendation"]["stat"] == "da"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "区"
    assert rep["planned_tap"]["point"] == pytest.approx([0.500, 0.768], abs=0.01)
    assert st.last_week_pick is None


def test_last_week_pick_waits_three_frames_then_safely_falls_back():
    st = ProduceState(run_id="wait-fallback", week=8, stamina=33, max_stamina=45, p_points=370)
    st.last_week_pick = {
        "week": 8,
        "kind": "consult",
        "stat": None,
        "label": "相談",
        "point": [0.501, 0.8443],
        "box": [0.4593, 0.8302, 0.0833, 0.0281],
        "waits": 0,
    }
    view = View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "中間まで 2週", "secondary"),
        El("text", (0.4519, 0.0365, 0.15, 0.0354), "33/45"),
        El("text", (0.5111, 0.0729, 0.1, 0.0312), "370"),
        El("text", (0.34, 0.665, 0.31, 0.022), "行動を選択してください"),
        El("icon", (0.8556, 0.6281, 0.0778, 0.0771), "休む"),
    ], 10.0)
    for expected_wait in (1, 2, 3):
        rep = produce.scout_scene(view, st)
        assert rep["recommendation"]["kind"] == "wait_week_confirm"
        assert rep["recommendation"]["waits"] == expected_wait
        assert rep["planned_tap"] is None
        assert st.last_week_pick is not None
    # 4th frame safely clears stale lock and falls back to normal ranking.
    rep4 = produce.scout_scene(view, st)
    assert rep4["recommendation"]["kind"] == "rest"
    assert rep4["planned_tap"]["label"] == "休む"


# ───────────────────────────── Task 2: terminal.activity class/lesson wiring ─────────────────────────────

def test_terminal_activity_maps_class_and_lesson_choices():
    st = ProduceState("cls-les", week=4, terminal_version=1)
    options = [
        {"kind": "class", "stat": None, "sp": False, "label": "授業", "point": [0.5, 0.8]},
        {"kind": "lesson", "stat": "da", "sp": True, "label": "Da.レッスン", "point": [0.5, 0.8]},
        {"kind": "lesson", "stat": "vo", "sp": False, "label": "Vo.レッスン", "point": [0.27, 0.8]},
        {"kind": "rest", "stat": None, "sp": False, "label": "休む", "point": [0.89, 0.66]},
    ]
    seen = []

    def fake_eval(state, choices, deals):
        seen.append(choices)
        return {
            "ranked": [
                {"index": 1, "mean_grade": 15200.0},
                {"index": 0, "mean_grade": 14900.0},
                {"index": 2, "mean_grade": 14800.0},
                {"index": 3, "mean_grade": 14100.0},
            ]
        }

    with patch.object(terminal, "evaluate", fake_eval):
        rec, _ = terminal.activity(st, options, 16)
    assert seen == [[
        {"kind": "activity", "name": "class"},
        {"kind": "lesson", "stat": "da", "sp": True},
        {"kind": "lesson", "stat": "vo", "sp": False},
        {"kind": "activity", "name": "rest"},
    ]]
    assert rec.kind == "lesson" and rec.stat == "da" and rec.score == 15200.0


def test_week_schedule_routes_class_and_lesson_to_terminal_with_narrow_fallback():
    lesson_view = View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "最終まで 2週", "secondary"),
        El("text", (0.4519, 0.0406, 0.1481, 0.0281), "45/45"),
        El("text", (0.5111, 0.074, 0.0963, 0.0271), "240"),
        El("text", (0.34, 0.665, 0.31, 0.022), "行動を選択してください"),
        El("text", (0.1778, 0.8313, 0.1889, 0.025), "Vo.レッスン"),
        El("text", (0.4037, 0.8313, 0.1889, 0.025), "Da.レッスン"),
    ], 100.0)
    st = ProduceState("w16-term", week=16, stamina=45, max_stamina=45, p_points=240, terminal_version=1)

    # 1. When terminal.activity supports lesson choices, scout_scene uses its ranking.
    def fake_eval(state, choices, deals):
        assert {"kind": "lesson", "stat": "da", "sp": False} in choices
        return {"ranked": [{"index": 1, "mean_grade": 16000.0}, {"index": 0, "mean_grade": 15000.0}]}

    with patch.object(terminal, "evaluate", fake_eval):
        rep = produce.scout_scene(lesson_view, st, deals=8)
    assert rep["recommendation"]["kind"] == "lesson"
    assert rep["recommendation"]["stat"] == "da"
    assert rep["recommendation"]["reason"] == "mean final evaluation"
    assert "terminal" in rep["parsed"]

    # 2. When an older Rust binary raises unsupported-choice ValueError, fail closed to wait_activity (no heuristic fallback).
    st_fb = ProduceState("w16-fb", week=16, stamina=45, max_stamina=45, p_points=240, terminal_version=1)
    with patch.object(terminal, "evaluate", side_effect=ValueError("unknown variant `lesson`, expected one of `save`")):
        rep_fb = produce.scout_scene(lesson_view, st_fb, deals=8)
    assert rep_fb["recommendation"]["kind"] == "wait_activity"
    assert rep_fb["planned_tap"] is None
    assert "terminal" not in rep_fb["parsed"]

    # 3. Non-unsupported errors (e.g. missing campaign origin) must NOT silently fall back.
    st_err = ProduceState("w16-err", week=16, stamina=45, max_stamina=45, p_points=240, terminal_version=1)
    with patch.object(terminal, "evaluate", side_effect=ValueError("missing campaign origin")):
        rep_err = produce.scout_scene(lesson_view, st_err, deals=8)
    assert rep_err["recommendation"]["kind"] == "wait_activity"
    assert rep_err["planned_tap"] is None


def test_terminal_evaluate_rolls_back_session_miss_on_unsupported_choice_fallback():
    """Fallback on an older binary must not leave a stale `session['miss']` in `terminal.scout`."""
    lesson_view = View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "最終まで 2週", "secondary"),
        El("text", (0.4519, 0.0406, 0.1481, 0.0281), "45/45"),
        El("text", (0.5111, 0.074, 0.0963, 0.0271), "240"),
        El("text", (0.34, 0.665, 0.31, 0.022), "行動を選択してください"),
        El("text", (0.1778, 0.8313, 0.1889, 0.025), "Vo.レッスン"),
        El("text", (0.4037, 0.8313, 0.1889, 0.025), "Da.レッスン"),
    ], 100.0)
    st = ProduceState("w16-scout-fb", week=16, stamina=45, max_stamina=45, p_points=240, terminal_version=1)
    real_rust = terminal._rust.load()
    fake_rust = type("FakeRust", (), {
        "__getattr__": lambda self, name: getattr(real_rust, name),
        "produce_terminal": staticmethod(lambda *a: (_ for _ in ()).throw(ValueError("unknown variant `lesson`"))),
    })()

    async def fail_if_rechecked(*_a, **_kw):
        raise AssertionError("fallback must not trigger post-sim fresh recheck")

    run = NS(scene=fail_if_rechecked, step=lambda *a: asyncio.sleep(0))
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=fake_rust):
        out_v, rep = asyncio.run(terminal.scout(run, lesson_view, st, 8, ProduceGuard()))
    assert out_v is lesson_view
    assert rep["recommendation"]["kind"] == "wait_activity"
    assert rep["planned_tap"] is None


# ───────────────────────────── Task 3: upgrade_receipt preview price pill ─────────────────────────────

def test_replay_w17_20261215_065826_seq89_upgrade_preview_does_not_cancel():
    ev_dir = _evidence_dir("20261215-065826")
    if ev_dir is None:
        pytest.skip("private W17 20261215-065826 evidence absent")
    v82, _ = _load_scene_and_img(ev_dir, 82)
    v89, _ = _load_scene_and_img(ev_dir, 89)

    st = ProduceState(
        run_id="replay-seq89",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=120,
        deck=["覚醒", "テレビ出演", "魅惑のパフォーマンス"],
        consult_upgrade_count=0,
    )
    st.consult_upgrade_request = {"target": "覚醒", "price": 100, "ts": v82.ts - 1.0, "phase": "tile"}
    r82 = produce.scout_scene(v82, st)
    assert r82["recommendation"] == {"upgrade": "覚醒", "action": "select_upgrade", "price": 100}
    assert r82["planned_tap"]["label"] == "覚醒"
    upgrade_receipt.record(st, r82["recommendation"], v82.ts)
    assert st.consult_upgrade_request["phase"] == "preview"

    # seq 89 has `button '☃' 'primary'`, `button '強化' 'primary'`, `button 'P' 'dim'`, and `text '100'`.
    r89 = produce.scout_scene(v89, st)
    assert r89["recommendation"] == {"upgrade": "覚醒", "action": "preview_upgrade", "price": 100}
    assert r89["planned_tap"]["label"] == "強化"
    assert "upgrade" not in st.consult_skip_actions

    # Even if `text '100'` is completely dropped on a single frame, wait 1 frame then proceed to strict payment modal.
    v89_dropped = View([e for e in v89.elements if e.text != "100"], v89.ts + 1.0)
    r_wait = produce.scout_scene(v89_dropped, st)
    assert r_wait["recommendation"]["action"] == "wait_upgrade"
    assert r_wait["planned_tap"] is None
    v89_dropped2 = View(list(v89_dropped.elements), v89.ts + 2.0)
    r_open = produce.scout_scene(v89_dropped2, st)
    assert r_open["recommendation"] == {"upgrade": "覚醒", "action": "preview_upgrade", "price": 100}
    assert r_open["planned_tap"]["label"] == "強化"

    # A conflicting visible price (`P 150` != 100) still cancels immediately.
    v89_wrong = View(
        [El(e.kind, e.box, "150" if e.text == "100" else e.text, e.state, e.badge, e.tile_class)
         for e in v89.elements],
        v89.ts + 3.0,
    )
    r_wrong = produce.scout_scene(v89_wrong, st)
    assert r_wrong["recommendation"]["action"] == "cancel_upgrade"
    assert r_wrong["planned_tap"]["label"] == "キャンセル"


# ───────────────────────────── Task 4: non-deletable trouble cards & per-target skip ─────────────────────────────

def test_terminal_shop_excludes_trouble_cards_and_respects_per_target_skips():
    st = ProduceState(
        "trouble-shop",
        deck=["眠気", "ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "存在感+", "覚醒"],
        p_points=200,
        terminal_version=1,
    )
    cs = NS(
        upgrade_el=El("button", (0.07, 0.73, 0.41, 0.06), "強化 100", "secondary"),
        upgrade_cost=100,
        delete_el=El("button", (0.51, 0.73, 0.41, 0.06), "削除 100", "secondary"),
        delete_cost=100,
    )
    seen = []

    def fake_eval(state, choices, deals):
        seen.append(choices)
        return dict(best_index=0, ranked=[dict(index=i, mean_grade=100.0 - i) for i in range(len(choices))])

    with patch.object(terminal, "evaluate", fake_eval):
        _, _, options = terminal.shop(st, cs, [], [], 4, list)
    del_targets = [o["target"] for o in options if o["kind"] == "delete"]
    up_targets = [o["target"] for o in options if o["kind"] == "upgrade"]
    assert "眠気" not in del_targets
    assert "ステップの基本" in del_targets and "視線の基本" in del_targets
    assert "覚醒" in up_targets

    # Marking one delete/upgrade target unavailable skips only that card, leaving other cards eligible.
    st.mark_consult_target_unavailable("delete", "ステップの基本")
    st.mark_consult_target_unavailable("upgrade", "覚醒")
    with patch.object(terminal, "evaluate", fake_eval):
        _, _, options2 = terminal.shop(st, cs, [], [], 4, list)
    del_targets2 = [o["target"] for o in options2 if o["kind"] == "delete"]
    up_targets2 = [o["target"] for o in options2 if o["kind"] == "upgrade"]
    assert "ステップの基本" not in del_targets2 and "視線の基本" in del_targets2
    assert "覚醒" not in up_targets2 and "ステップの基本" in up_targets2
    assert "delete" not in st.consult_skip_actions and "upgrade" not in st.consult_skip_actions

    st.clear_consult_visit()
    assert not st.consult_skip_targets


def test_replay_w17_20261215_065826_seq105_delete_and_upgrade_missing_target_skips_per_target():
    ev_dir = _evidence_dir("20261215-065826")
    if ev_dir is None:
        pytest.skip("private W17 20261215-065826 evidence absent")
    v105, _ = _load_scene_and_img(ev_dir, 105)
    v82, _ = _load_scene_and_img(ev_dir, 82)

    # 1. delete_pick seq 105 missing `眠気`: waits 1 frame, then cancels with missing_target=True.
    st = ProduceState(
        run_id="replay-seq105",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        p_points=120,
        deck=["眠気", "ステップの基本", "視線の基本", "タイミングの基本", "思考の基本+", "存在感+", "覚醒"],
    )
    st.consult_delete_request = {"kind": "delete", "target": "眠気", "price": 100, "delta_vs_base": 1642.4}
    r1 = produce.scout_scene(v105, st)
    assert r1["screen"] == "delete_pick"
    assert r1["recommendation"]["action"] == "wait_delete"
    assert r1["planned_tap"] is None
    r2 = produce.scout_scene(v105, st)
    assert r2["recommendation"]["action"] == "cancel_delete"
    assert r2["recommendation"]["missing_target"] is True
    assert r2["planned_tap"]["label"] == "キャンセル"
    # Recording per-target unavailability keeps "delete" available for other cards.
    st.mark_consult_target_unavailable("delete", r2["recommendation"]["target"])
    assert st.consult_skip_targets == {"delete": {"眠気"}}
    assert "delete" not in st.consult_skip_actions

    # 2. upgrade_pick seq 82 missing a target card: waits 1 frame, then cancels with missing_target=True.
    st.deck.append("ハイタッチ")
    st.consult_upgrade_request = {"target": "ハイタッチ", "price": 100, "ts": v82.ts - 1.0, "phase": "tile"}
    u1 = produce.scout_scene(v82, st)
    assert u1["recommendation"]["action"] == "wait_upgrade"
    assert u1["planned_tap"] is None
    u2 = produce.scout_scene(v82, st)
    assert u2["recommendation"]["action"] == "cancel_upgrade"
    assert u2["recommendation"]["missing_target"] is True
    upgrade_receipt.record(st, u2["recommendation"], v82.ts)
    assert st.consult_upgrade_request is None
    assert "ハイタッチ" in st.consult_skip_targets.get("upgrade", set())
    assert "upgrade" not in st.consult_skip_actions


# ───────────────────────────── Task 6: anchor-derived _popup_tiles ─────────────────────────────

def test_popup_tiles_excludes_bottom_strip_and_tiny_edge_artifacts():
    main_card = El("tile", (0.355, 0.429, 0.293, 0.185), "国民的アイドル", "", False, "card")
    tiny_noise = El("tile", (0.81, 0.968, 0.033, 0.023), "", "", False, "card")
    bottom_drink = El("tile", (0.059, 0.910, 0.076, 0.049), "フレッシュビネガー", "", False, "drink")
    plus_btn = El("button", (0.037, 0.920, 0.10, 0.057), "+", "secondary")
    content_text = El("text", (0.18, 0.72, 0.50, 0.03), "スキルカードを強化しました")

    v_with_card = View([content_text, main_card, tiny_noise, bottom_drink, plus_btn], 1.0)
    assert produce._popup_tiles(v_with_card) == [main_card]

    v_drink_only = View([content_text, bottom_drink, plus_btn], 1.0)
    assert produce._popup_tiles(v_drink_only) == []

    # Multi-card offer rows keep all equal-sized offer tiles.
    offers = [
        El("tile", (0.218, 0.640, 0.178, 0.100), "意地", "", False, "card"),
        El("tile", (0.411, 0.640, 0.178, 0.100), "ひと呼吸", "", False, "card"),
        El("tile", (0.605, 0.640, 0.178, 0.100), "軽い足取り", "", False, "card"),
    ]
    assert produce._popup_tiles(View([content_text, *offers, plus_btn], 1.0)) == offers


def test_partial_badge_branch_honors_3_frame_wait_cap():
    from dataclasses import replace

    st = ProduceState(run_id="partial-cap", idol="葛城リーリヤ【Agitato】", plan="センス", week=8, p_points=370)
    st.last_week_pick = {"week": 8, "kind": "consult", "stat": None, "label": "相談", "point": [0.50, 0.84], "waits": 0}
    partial = View(
        [
            El("button", (0.38, 0.06, 0.18, 0.04), "中間まで 2週", "secondary"),
            El("text", (0.46, 0.08, 0.08, 0.02), "33/45"),
            El("text", (0.48, 0.11, 0.05, 0.02), "370"),
            El("text", (0.45, 0.89, 0.08, 0.02), "SEL"),
            El("text", (0.86, 0.66, 0.08, 0.04), "休む"),
        ],
        ts=10.0,
    )
    for i in range(3):
        r = produce.scout_scene(replace(partial, ts=10.0 + i), st)
        assert r["recommendation"]["kind"] == "locate_selected"
        assert st.last_week_pick["waits"] == i + 1
    r4 = produce.scout_scene(replace(partial, ts=14.0), st)
    assert r4["recommendation"]["kind"] != "locate_selected"
    assert st.last_week_pick is None or st.last_week_pick.get("kind") != "consult" or st.last_week_pick.get("waits") is None
