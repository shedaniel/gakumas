"""Growth percentages are complete HUD totals, independent of exam priorities."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gk.agent import growth, produce
from gk.agent.scene import El, View
from gk.exam import produce_pick


IDOL = "葛城リーリヤ【Agitato】"
FIX = Path(__file__).parent / "fixtures/setup"


def setup(name="step4-confirm"):
    return produce._as_view(json.loads((FIX / f"{name}.json").read_text()))


def verify(state, first, second):
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=second),
                          service=SimpleNamespace(reader=lambda v: v))
    asyncio.run(produce._verify_growth(run, first, state))


def week_view():
    v = View([El("text", (.1, .05, .1, .03), "最終まで2週"),
              El("text", (.6, .06, .2, .04), "審査基準"), El("button", (.75, .32, .12, .1), "P手帳")], 5)
    for x, stat, pct in zip((.12, .32, .52), (1226, 774, 1718), ("18.0%", "28.9%", "18.0%")):
        v.elements.append(El("text", (x, .34, .14, .04), str(stat)))
        v.elements.append(El("text", (x, .42, .14, .03), pct))
    return v


def test_complete_confirmed_totals_survive_resume_without_stacking():
    state = produce.ProduceState(run_id="r", idol=IDOL)
    verify(state, setup(), setup())
    assert state.growth_reading["source"] == "step4_confirm"
    restored = produce.ProduceState.from_dict(state.to_dict())
    out = produce.WeekStatus().to_status_dict(restored)
    assert out["growth_pct"] == {"vo": 25, "da": 28.5, "vi": 18}
    assert out["stat_weights"] == {"vo": .7497, "da": .9603, "vi": 1.29}
    assert growth.validated(state.growth_reading, "葛城リーリヤ【白線】") is None
    assert growth.observation(setup(), "葛城リーリヤ【白線】") is None
    assert growth.observation(setup(), "葛城リーリヤ") is None
    # Sparse later frames preserve the verified current-run totals.
    verify(restored, View([], 1), View([], 2))
    assert restored.growth_reading == state.growth_reading


@pytest.mark.parametrize("name", ["step2-support-20", "step3-memory-5", "memory-picker", "rental-picker"])
def test_incomplete_or_provisional_read_never_overrides_rust(name):
    state = produce.ProduceState(run_id="r", idol=IDOL)
    assert growth.observation(setup(name), IDOL) is None
    verify(state, setup(), setup(name))
    assert "growth_pct" not in produce.WeekStatus().to_status_dict(state)
    for bad in ({}, {"vi": 18}, {"vo": 1, "da": 28.5, "vi": 18}, {"vo": 18, "da": "28.5", "vi": 18}):
        reading = dict(source="step4_confirm", idol_id="i_card-kllj-3-022", growth_pct=bad)
        restored = produce.ProduceState.from_dict(dict(state.to_dict(), growth_reading=reading))
        assert restored.growth_reading is None


def test_reject_disagreement_and_misaligned_percentages():
    state = produce.ProduceState(run_id="r", idol=IDOL)
    changed = week_view()
    changed.elements[-1].text = "27.0%"
    verify(state, week_view(), changed)
    assert state.growth_reading is None
    changed.elements[-1].box = (.52, .6, .14, .03)
    assert growth.observation(changed, IDOL) is None
    changed = week_view()
    changed.elements.pop(-2)
    assert growth.observation(changed, IDOL) is None


def test_w16_rust_planner_uses_verified_growth_once():
    state = produce.ProduceState(run_id="w16", week=16, idol=IDOL, stats=dict(vo=1226, da=774, vi=1718),
                                 stamina=44, max_stamina=45, p_points=365,
                                 setup_challenge_equipped=["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"])
    ws = produce.WeekStatus(week=16)
    options = [dict(kind="lesson", stat=k, sp=(k == "vi"), stamina_cost=8 if k=="vi" else 7)
               for k in ("vo", "da", "vi")]
    fallback = ws.to_status_dict(state)
    assert "growth_pct" not in fallback
    assert produce_pick.recommend_week_action(fallback, options).stat == "vi"
    verify(state, week_view(), week_view())
    fresh = ws.to_status_dict(state)
    assert fresh["growth_pct"] == dict(vo=18., da=28.9, vi=18.)
    assert produce_pick.recommend_week_action(fresh, options).stat == "da"
    assert ws.to_status_dict(state) == fresh


def test_step4_confirm_accepts_bracketed_name_and_single_arrow_glyph():
    view = View([
        El("button", (.16, .02, .27, .03), "4.開始確認", "dim"),
        El("text", (.82, .02, .15, .03), "[Agitato]"),
        El("text", (.54, .05, .43, .05), "葛城リーリヤ"),
        El("text", (.35, .83, .32, .03), "プロデュース開始"),
        El("text", (.58, .229, .09, .027), "130"),
        El("text", (.68, .228, .14, .029), "197"),
        El("text", (.87, .229, .10, .026), "301"),
        El("text", (.53, .254, .13, .021), "20.1%"),
        El("text", (.69, .255, .13, .018), "公28.9%"),
        El("text", (.83, .255, .13, .018), "A20.1%"),
    ], 1.0)
    obs = growth.observation(view, IDOL)
    assert obs == {"source": "step4_confirm", "idol_id": "i_card-kllj-3-022",
                   "growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}}

    bad_multi = View(list(view.elements), 2.0)
    bad_multi.elements[-2] = El("text", (.69, .255, .13, .018), "AB28.9%")
    assert growth.observation(bad_multi, IDOL) is None

    bad_misaligned = View(list(view.elements), 3.0)
    bad_misaligned.elements[-1] = El("text", (.83, .60, .13, .018), "A20.1%")
    assert growth.observation(bad_misaligned, IDOL) is None


def _run14_w2_scene_view() -> View:
    """Exact W2 week_schedule OCR elements from Run #14 (`Da=275` dropped over bright whiteboard)."""
    return View([
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 300", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "70", "secondary"),
        El("icon", (0.2296, 0.4583, 0.1444, 0.101), "115"),
        El("icon", (0.6037, 0.4729, 0.1889, 0.0927), "340"),
        El("icon", (0.8296, 0.4885, 0.1111, 0.0854), "P手帳"),
        El("text", (0.0944, 0.0281, 0.1222, 0.0219), "中間まで"),
        El("text", (0.4056, 0.0385, 0.1944, 0.0312), "40/45"),
        El("text", (0.1019, 0.0594, 0.113, 0.0448), "8週"),
        El("text", (0.2611, 0.5573, 0.1, 0.026), "73000"),
        El("text", (0.4593, 0.5604, 0.0963, 0.0229), "13000"),
        El("text", (0.6093, 0.5583, 0.15, 0.0281), "石3000"),
        El("text", (0.2315, 0.5854, 0.1278, 0.0208), "20.1%"),
        El("text", (0.4259, 0.5833, 0.137, 0.024), "22.8%"),
        El("text", (0.6259, 0.5854, 0.1333, 0.0208), "28.0%"),
        El("text", (0.3426, 0.6625, 0.2759, 0.024), "行動を選択してくだ"),
        El("text", (0.4556, 0.8271, 0.087, 0.0312), "授業"),
    ], 1798269889.35)


def test_missing_map_stats_recovers_da_without_growth_reading_and_plans_class(monkeypatch, tmp_path):
    """Run #14 W2 regression: `growth_reading=None` + dropped `Da=275` over bright whiteboard."""
    import numpy as np
    from gk.agent import road, terminal

    view = _run14_w2_scene_view()
    state = produce.ProduceState(
        run_id="run14-w2-regression",
        scenario="初",
        difficulty="legend",
        idol=IDOL,
        plan="センス",
        week=2,
        total_weeks=18,
        midterm_week=10,
        stamina=40,
        max_stamina=45,
        p_points=70,
        stats={"vo": 115, "da": 243, "vi": 340},
        growth_reading=None,
        terminal_version=1,
    )
    frame = np.full((960, 540, 3), 245, dtype=np.uint8)
    seen_regions: dict[str, tuple[int, ...]] = {}

    async def fake_ocr_regions(run, img, regions):
        seen_regions.update(regions)
        return {key: [{"text": "275"}] for key in regions}

    def fake_terminal_activity(st, options, deals):
        assert st.stats == {"vo": 115, "da": 275, "vi": 340}
        opt = options[0]
        rec = produce_pick.WeekRecommendation(
            kind=opt["kind"],
            stat=opt.get("stat"),
            score=18809.0,
            reason="mean final evaluation",
            action=opt,
            ranked=(produce_pick.WeekActionScore(
                option=opt, kind=opt["kind"], stat=opt.get("stat"), sp=False, score=18809.0, reason="mean final evaluation",
            ),),
        )
        return rec, {"source": "test"}

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(terminal, "activity", fake_terminal_activity)
    run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        service=SimpleNamespace(reader=lambda img, **kw: {"elements": []}, cfg=SimpleNamespace(data=tmp_path)),
    )

    guard = produce.ProduceGuard()
    report = asyncio.run(produce._scout_live_scene(run, view, state, deals=4, guard=guard))
    assert seen_regions and all(k.startswith("1-") for k in seen_regions)
    assert state.stats == {"vo": 115, "da": 275, "vi": 340}
    assert report["screen"] == "week_schedule"
    assert report["recommendation"]["kind"] == "class"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "授業"
    decision = guard.check_tap(view, report["planned_tap"]["label"], report["planned_tap"]["reason"])
    assert decision["decision"] == "allow"


def test_missing_map_stats_fails_closed_on_nonmonotonic_or_invalid_growth(monkeypatch):
    """Anchor-derived stat rescue rejects decreasing W2+ values, out-of-cap reads, and bad growth rates."""
    import numpy as np
    from gk.agent import road

    frame = np.full((960, 540, 3), 245, dtype=np.uint8)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))

    def make_state(**overrides):
        base = dict(
            run_id="r",
            idol=IDOL,
            week=2,
            stats={"vo": 115, "da": 243, "vi": 340},
            growth_reading=None,
            terminal_version=1,
        )
        base.update(overrides)
        return produce.ProduceState(**base)

    # 1. Decreasing read on W2 (`75 < 243`) is rejected fail-closed.
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(0, result={k: [{"text": "75"}] for k in regions}),
    )
    assert asyncio.run(growth.missing_map_stats(run, _run14_w2_scene_view(), make_state())) == {}

    # 2. Out-of-cap read (`3501 > 3000`) is rejected fail-closed.
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(0, result={k: [{"text": "3501"}] for k in regions}),
    )
    assert asyncio.run(growth.missing_map_stats(run, _run14_w2_scene_view(), make_state())) == {}

    # 3. Growth rate below idol base (`5.0%` < Agitato base Vo `14.0%`) is rejected before OCR.
    called = False

    async def should_not_run(r, img, regions):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(road, "ocr_regions", should_not_run)
    bad_rate_view = _run14_w2_scene_view()
    for el in bad_rate_view.elements:
        if el.text == "20.1%":
            el.text = "5.0%"
    assert asyncio.run(growth.missing_map_stats(run, bad_rate_view, make_state())) == {}
    assert not called

    # 4. Disagreement with a verified `growth_reading` is rejected before OCR.
    st_verified = make_state(growth_reading={
        "source": "week_schedule",
        "idol_id": "i_card-kllj-3-022",
        "growth_pct": {"vo": 20.1, "da": 25.0, "vi": 28.0},
    })
    assert asyncio.run(growth.missing_map_stats(run, _run14_w2_scene_view(), st_verified)) == {}
    assert not called
