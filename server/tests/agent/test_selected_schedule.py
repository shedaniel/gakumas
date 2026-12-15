"""A selected schedule card must have a positive visual target, even when its title flickers."""
import asyncio

import cv2
import numpy as np
import pytest

from gk.agent import produce
from gk.agent.produce_guard import ProduceGuard

from test_produce import _el, _view


def _class_preview(*extra):
    return _view(
        _el("button", "中間まで 8週", 0.044, 0.019, 0.224, 0.093),
        _el("button", "主に体カを消費しパラメータを獲得します。 選択肢により様々な効果が発生します。",
            0.2, 0.626, 0.602, 0.056),
        _el("text", "36/36", 0.409, 0.038, 0.194, 0.032),
        *extra,
    )


def test_class_preview_without_select_waits_for_a_control():
    report = produce.scout_scene(_class_preview())
    assert report["screen"] == "week_schedule" and report["planned_tap"] is None


@pytest.mark.parametrize("scale,shift", [(1, 0), (2, 120)])
def test_selected_tile_uses_visible_picture_even_without_title(scale, shift):
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    cv2.rectangle(frame, (213 + shift, 686), (326 + shift, 816), (255, 255, 255), -1)
    cv2.rectangle(frame, (218 + shift, 691), (321 + shift, 782), (255, 180, 100), -1)
    badge = _el("text", "SELECT", 0.4315 + shift / 540, 0.8427, 0.1241, 0.0312)
    view = _class_preview(badge)
    assert produce.scout_scene(view)["planned_tap"] is None

    class Frames:
        async def frame(self):
            return cv2.resize(frame, None, fx=scale, fy=scale)

    guard = ProduceGuard()
    state = produce.ProduceState(run_id="selected")
    rep = asyncio.run(produce._scout_live_scene(Frames(), view, state, 4, guard))
    tap = rep["planned_tap"]
    assert tap["point"] == pytest.approx([(270 + shift) / 540, 737 / 960], abs=0.002)
    assert guard.check_tap(view, tap["label"], tap["reason"])["decision"] == "allow"
    assert produce._schedule_tile_centre(np.zeros_like(frame), badge) is None


def test_live_plan_discards_unanchored_targets_and_stale_offsets(monkeypatch):
    control = _el("button", "次へ", .7, .7, .2, .08, state="primary")
    v = _view(control)
    state = produce.ProduceState(run_id="anchor", dry_run=False)
    guard = ProduceGuard()
    for label, point, allow in [("次へ", list(control.centre), True), ("次へ", [.4, .7], False),
                                ("戻る", list(control.centre), False)]:
        plan = {"screen": "result", "recommendation": {}, "planned_tap": {"label": label, "point": point}}
        monkeypatch.setattr(produce, "scout_scene", lambda *a, **kw: plan)
        report = asyncio.run(produce._scout_live_scene(object(), v, state, 8, guard))
        assert bool(report["planned_tap"]) is allow


def test_unknown_shop_button_never_receives_a_tap(tmp_path, monkeypatch):
    from test_produce import FakeProduceRun

    async def fast(_seconds):
        pass

    monkeypatch.setattr(produce.asyncio, "sleep", fast)
    view = _view(_el("button", "相談", .044, .022, .22, .09),
                 _el("text", "所持Pポイント 330", .41, .051, .21, .03),
                 _el("button", "判読不能", .56, .82, .36, .06, state="primary"))
    run = FakeProduceRun([view], args={"dry_run": "0", "max_steps": "15"}, data_dir=tmp_path)
    summary = asyncio.run(produce.produce_play(run))
    assert "stopped safely" in summary
    assert not run.taps and not run.drags


def test_last_week_pick_never_falls_through_when_tile_label_is_occluded():
    """Occluded W8 `相談` / W16 `Da.レッスン` labels must preserve `last_week_pick` or confirm via anchor."""
    # 1. W8: tap 1 selected `相談`, tooltip appeared and `相談` label disappeared leaving only `休む`.
    st8 = produce.ProduceState(run_id="w8-occluded", week=8, stamina=33, max_stamina=45, p_points=370)
    st8.last_week_pick = {
        "week": 8,
        "kind": "consult",
        "stat": None,
        "label": "相談",
        "point": [0.501, 0.8443],
        "box": [0.4593, 0.8302, 0.0833, 0.0281],
        "waits": 0,
    }
    w8_occluded = _view(
        _el("button", "中間まで 2週", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("text", "33/45", 0.4519, 0.0365, 0.15, 0.0354),
        _el("text", "370", 0.5111, 0.0729, 0.1, 0.0312),
        _el("button", "様々なメリット効果を得られます。 Pポイントを消費し、", 0.1926, 0.624, 0.6167, 0.0625, state="secondary"),
        _el("icon", "休む", 0.8556, 0.6281, 0.0778, 0.0771),
    )
    rep8 = produce.scout_scene(w8_occluded, st8)
    assert rep8["screen"] == "week_schedule"
    assert rep8["recommendation"]["kind"] == "wait_week_confirm"
    assert rep8["planned_tap"] is None
    assert st8.last_week_pick is not None and st8.last_week_pick["kind"] == "consult"
    assert st8.last_week_pick["waits"] == 1

    # 2. W16: tap 1 selected `Da.レッスン`, tooltip appeared and active `primary` slot covers `Da.レッスン`.
    st16 = produce.ProduceState(run_id="w16-occluded", week=16, stamina=45, max_stamina=45, p_points=240)
    st16.last_week_pick = {
        "week": 16,
        "kind": "lesson",
        "stat": "da",
        "label": "Da.レッスン",
        "point": [0.5, 0.8443],
        "box": [0.3981, 0.8302, 0.2037, 0.0281],
        "waits": 0,
    }
    w16_occluded = _view(
        _el("button", "最終まで 2週", 0.0444, 0.0187, 0.2222, 0.0917, state="secondary"),
        _el("text", "45/45", 0.4519, 0.0406, 0.1481, 0.0281),
        _el("text", "240", 0.5111, 0.074, 0.0963, 0.0271),
        _el("button", "難易度は高いですが、よりダンスが上昇します。 クリア後はすベてのパラメータが上昇します。", 0.1926, 0.6062, 0.6148, 0.0792, state="secondary"),
        _el("button", "区", 0.4056, 0.7208, 0.1889, 0.0938, state="primary"),
        _el("text", "Vo.レッスン", 0.1778, 0.8313, 0.1889, 0.025),
        _el("text", "Da.", 0.4037, 0.824, 0.0593, 0.0156),
        _el("text", "Vi.レッスン", 0.6296, 0.8302, 0.1852, 0.025),
    )
    rep16 = produce.scout_scene(w16_occluded, st16)
    assert rep16["screen"] == "week_schedule"
    assert rep16["recommendation"]["kind"] == "confirm_selected"
    assert rep16["recommendation"]["stat"] == "da"
    assert rep16["planned_tap"] is not None
    assert rep16["planned_tap"]["label"] == "区"
    assert rep16["planned_tap"]["point"] == pytest.approx([0.50005, 0.7677], abs=0.002)
    assert produce._anchored_tap(w16_occluded, rep16["planned_tap"])
    assert ProduceGuard().check_tap(w16_occluded, rep16["planned_tap"]["label"], rep16["planned_tap"]["reason"])["decision"] == "allow"
