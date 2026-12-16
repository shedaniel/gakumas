"""No live game access. Exercise the same frame and decision guards used by the controller."""
import asyncio
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.config import CONFIG
from gk.agent import produce as p
from gk.agent.scene import View
from test_produce import _el, _view
from test_training_grid import _training


def _hold(report):
    assert report["planned_tap"] is None
    assert report["recommendation"]["best"]["kind"] == "wait_training_grid"


def test_training_real_image_and_controller_recheck(monkeypatch):
    archive = CONFIG.data / "produce"
    scene = archive / "reviews" / "20261212-reopen-w9start.json"
    if not scene.exists():
        pytest.skip("archived W9 review unavailable")
    frame = cv2.imread(str(scene.with_suffix(".jpg")))
    v = View.parse(json.loads(scene.read_text())["payload"])
    saved = json.loads(next((archive / "runs").glob("20261212-143532*.json")).read_text())
    st = p.ProduceState.from_dict(saved)
    _hold(p.scout_scene(v, st))  # the archived controller only saw the base names
    _hold(p.scout_scene(v, st, training_frame=np.zeros_like(frame)))
    missing = View([e for e in v.elements if e.text != "大声援"], v.ts)
    _hold(p.scout_scene(missing, st, training_frame=frame))
    _hold(p.scout_scene(v, p.ProduceState(run_id="unrestored"), training_frame=frame))

    async def read():
        return frame

    report = asyncio.run(p._scout_live_scene(SimpleNamespace(frame=read), v, st, 128, p.ProduceGuard()))
    audit = report["parsed"]["training"]
    assert audit["budget"] == 410 and audit["min_cost"] == 20
    assert audit["disabled"] == ["無自覚チャーム+", "ステージングの基本"]
    assert audit["candidates"] == ["存在感+", "楽観的+", "大胆不敵+", "大声援+", "スリリング+"]
    assert audit["deck"].count("楽観的+") == 2 and audit["deck_size"] == 14
    # 11 of 12 raw master options are guard-provable (大胆不敵+ コスト値- is stamina-only and filtered out).
    assert len(audit["ranked"]) == 11 and all(r["effects"] and 0 < r["cost"] <= 410 for r in audit["ranked"])
    best = report["recommendation"]["best"]
    assert best["kind"] == "select_custom_card" and best["delta_vs_base"] > 0
    assert p._anchored_tap(v, report["planned_tap"])
    assert max(r["delta_vs_base"] for r in audit["ranked"]) == round(best["delta_vs_base"], 2)

    # Same image on a restored W17 state. Empty evaluation and a calculated no-op must diverge.
    st.week = 17
    monkeypatch.setattr(p.produce_pick, "rank_customs", lambda *a, **kw: [])
    _hold(p.scout_scene(v, st, training_frame=frame))

    def negative(cfg, name, options, **kw):
        assert cfg["exam_kind"] == "final"
        return [p.produce_pick.PickEval(label, 10, -1, .1, .25) for label, _ in options]

    monkeypatch.setattr(p.produce_pick, "rank_customs", negative)
    report = p.scout_scene(v, st, training_frame=cv2.resize(frame, None, fx=2, fy=2))
    assert report["recommendation"]["best"]["kind"] == "exit"
    assert len(report["parsed"]["training"]["ranked"]) == 11


def _picker(price="P 70", *, selected=False):
    return _view(
        _el("button", "特別指導", .04, .02, .22, .09),
        _el("text", "所持Pポイント 410", .52, .08, .35, .03),
        _el("text", "ファンサ+", .15, .18, .35, .04),
        _el("button", "好調追加", .10, .43, .55, .07, state="primary" if selected else "secondary"),
        _el("text", price, .72, .45, .16, .03),
        _el("button", "絶好調追加", .10, .53, .55, .07, state="secondary"),
        _el("text", "P 70", .72, .55, .16, .03),
        _el("button", "パラメータ+", .10, .63, .55, .07, state="secondary"),
        _el("text", "P 40", .72, .65, .16, .03),
        _el("button", "キャンセル", .126, .875, .356, .062, state="secondary"),
        _el("button", "カスタマイズする", .518, .875, .356, .062, state="primary" if selected else "dim"),
    )


def test_training_missing_conflicting_or_unobserved_options_cannot_spend_or_skip():
    st = p.ProduceState(run_id="picker", week=17, deck=["ファンサ+"])
    for view in (_picker(""), _picker("P 20"), _picker(selected=True)):
        _hold(p.scout_scene(view, st))
        assert not st.tokubetsu_tried_slots and not st.custom_cards
    st.tokubetsu_target_card = "存在感+"
    _hold(p.scout_scene(_picker(), st))
    _hold(p.scout_scene(_training("ファンサ+", "???"), st))
    _hold(p.scout_scene(_training("無自覚チャーム+"), st))


def test_training_charge_bound_to_one_guarded_selection_and_not_restored():
    st = p.ProduceState(run_id="picker", week=9, p_points=410, deck=["ファンサ+"])
    step = p._training_steps("ファンサ+", st)[0]
    st.tokubetsu_target_card = "ファンサ+"
    st.tokubetsu_target_option = step["option_label"]
    st.tokubetsu_pending_variant = step["record"]
    st.tokubetsu_pending_cost = step["cost"]

    def confirm(amount, extra=""):
        return _view(
            _el("dialog", "カスタマイズ確認", .10, .62, .80, .05),
            _el("text", f"Pポイントを{amount}消費してカスタマイズしますか？", .10, .72, .80, .04),
            _el("text", extra, .1, .79, .55, .03),
            _el("button", "決定", .518, .875, .356, .062, state="primary"),
        )

    for view in (confirm(""), confirm(40), confirm(70, "存在感+"), confirm(70, "絶好調追加")):
        st.tokubetsu_pending_confirm = ("tap_customize_confirm", 99., 410)
        _hold(p.scout_scene(view, st))
    st.tokubetsu_customize_count = 1
    st.tokubetsu_pending_confirm = ("tap_customize_confirm", 99., 410)
    restored = p.ProduceState.from_dict(st.to_dict())
    assert restored.tokubetsu_customize_count == 1
    _hold(p.scout_scene(confirm(70), restored))
    # A matching price alone cannot replace the typed result and balance receipt.
    _hold(p.scout_scene(confirm(70), st))
    assert st.tokubetsu_pending_confirm is None
    _hold(p.scout_scene(confirm(70), st))
