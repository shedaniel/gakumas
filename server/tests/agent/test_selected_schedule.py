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
