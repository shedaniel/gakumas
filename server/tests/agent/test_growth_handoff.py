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


@pytest.mark.parametrize(("prior", "raw", "reads", "expected"), [
    (689, 1689, ["689"] * 6, {"da": 689}),
    (608, 1808, ["808"] * 4 + ["1808"] * 2, {"da": 808}),
    (90, 1903, ["190"] * 6, {"da": 190}),
    (689, 1689, ["689"] * 2, {}),
    (689, 1689, ["689"] * 3 + ["1689"] * 3, {}),
    (689, 1689, ["1689"] * 6, {}),
    (689, 1689, ["789"] * 6, {}),
    (689, 1688, ["688"] * 6, {}),
])
def test_map_prefix_recovery_needs_majority_and_matching_digits(monkeypatch, prior, raw, reads, expected):
    """20261231-000427 scene-000. The image shows 689 and all six local crops read 689."""
    from gk.agent import road

    view = View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "最終まで 5週"),
        El("icon", (0.2593, 0.4729, 0.1222, 0.0896), "625"),
        El("icon", (0.4278, 0.4583, 0.15, 0.1052), str(raw)),
        El("icon", (0.6278, 0.4583, 0.1722, 0.1052), "1326"),
        El("icon", (0.8241, 0.4844, 0.1296, 0.0896), "P手帳"),
        El("icon", (0.2574, 0.525, 0.1037, 0.0802), "23.4%"),
        El("text", (0.2537, 0.5604, 0.1037, 0.0219), "13000"),
        El("text", (0.4611, 0.5604, 0.0963, 0.0219), "73000"),
        El("text", (0.65, 0.5573, 0.113, 0.0344), "/3000"),
        El("text", (0.4648, 0.5844, 0.0852, 0.0219), "9.5%"),
        El("text", (0.6241, 0.5854, 0.1352, 0.0219), "40.9%"),
        El("text", (0.3444, 0.6656, 0.2833, 0.0208), "行動を選択してくださ"),
    ], 1798675468.6107125)
    state = produce.ProduceState("w13", idol="有村麻央【Feel Jewel Dream】", week=13,
                                 stats={"vo": 625, "da": prior, "vi": 1326}, terminal_version=1)
    idol = SimpleNamespace(id="i_card-amao-3-002", full_name=state.idol,
                           growth_rate_permil={"vo": 220, "da": 60, "vi": 180})
    monkeypatch.setattr(growth.produce_master, "idol_plan", lambda name: idol if name == state.idol else None)
    monkeypatch.setattr(growth.produce_master, "load_hajime_legend", lambda: {"scenario": {"stat_cap": 3000}})
    assert produce.parse_week_status(view).stats == dict(state.stats, da=raw)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=SimpleNamespace(ndim=3, shape=(960, 540, 3))))

    async def read_crops(run, frame, regions):
        assert len(regions) == 6 and all(k.startswith("1-") for k in regions)
        return {key: [{"text": value}] for key, value in zip(regions, reads)}

    monkeypatch.setattr(road, "ocr_regions", read_crops)
    recovered = asyncio.run(growth.missing_map_stats(run, view, state))
    assert recovered == expected
    ws = produce.parse_week_status(growth.apply_map_stats(view, recovered))
    state.update_from_week(ws)
    assert state.stats == {"vo": 625, "da": expected.get("da", prior), "vi": 1326}
    assert state.stats_suspect == ({} if expected else {"da": raw})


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


def _run15_w11_scene_view() -> View:
    """Exact Run #15 W11 `week_schedule` scene: split stamina `22`+`/44` and `Vo 887 / Da 540 / Vi 612`."""
    return View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "最終まで 7 週", "secondary", True),
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基准 950", "secondary"),
        El("button", (0.4796, 0.0729, 0.1315, 0.0333), "470", "dim"),
        El("icon", (0.2315, 0.4573, 0.1426, 0.1073), "887"),
        El("icon", (0.6296, 0.4583, 0.1426, 0.1031), "612"),
        El("icon", (0.8222, 0.4844, 0.1296, 0.0896), "P手帳"),
        El("icon", (0.8556, 0.6271, 0.0759, 0.0771), "休む"),
        El("text", (0.4574, 0.0406, 0.0704, 0.026), "22"),
        El("text", (0.5093, 0.0448, 0.0889, 0.0219), "/44"),
        El("text", (0.4759, 0.5354, 0.0963, 0.0229), "540"),
        El("text", (0.2556, 0.5604, 0.1019, 0.0229), "/3000"),
        El("text", (0.4481, 0.5594, 0.1093, 0.025), "/3000"),
        El("text", (0.6537, 0.5594, 0.1056, 0.025), "/3000"),
        El("text", (0.2278, 0.5875, 0.1296, 0.0177), "六36.1%"),
        El("text", (0.4259, 0.5865, 0.1315, 0.0208), "31.9%"),
        El("text", (0.6278, 0.5875, 0.1296, 0.0177), "六19.9%"),
        El("text", (0.8426, 0.6021, 0.1111, 0.0219), "あと3回"),
        El("text", (0.8185, 0.6198, 0.0556, 0.024), "22"),
        El("text", (0.3444, 0.6656, 0.2278, 0.0208), "行動を選択してく"),
        El("text", (0.313, 0.8292, 0.1481, 0.0281), "おでかけ"),
        El("text", (0.537, 0.8292, 0.1481, 0.0292), "活動支給"),
    ], 1798286904.69)


def test_run15_w11_split_stamina_and_corroborated_da_drop_plans_activity(monkeypatch, tmp_path):
    """Wave 55B regression: split stamina (`22`+`/44`) + stale `da=640` vs corroborated `540` plans W11 activity."""
    import numpy as np
    from gk.agent import road, terminal

    view = _run15_w11_scene_view()
    ume_idol = "花海佑芽【The Rolling Riceball】"
    state = produce.ProduceState(
        run_id="run15-w11-regression",
        scenario="初",
        difficulty="legend",
        idol=ume_idol,
        plan="ロジック",
        week=11,
        total_weeks=18,
        midterm_week=10,
        stamina=22,
        max_stamina=44,
        p_points=470,
        stats={"vo": 887, "da": 640, "vi": 612},
        growth_reading={
            "source": "week_schedule",
            "idol_id": "i_card-hume-3-000",
            "growth_pct": {"vo": 36.1, "da": 31.9, "vi": 19.9},
        },
        midterm_result={"passed": True, "rank": 1, "score": 30000},
        terminal_version=1,
    )
    state._stat_filter.seed_all(state.stats)
    frame = np.full((960, 540, 3), 245, dtype=np.uint8)

    async def fake_ocr_regions(run, img, regions):
        # Mirror live OCR on `/tmp/run15_ume_w9_end.jpg`: unmasked scales read `540`, masked scales read `3540`/`35401`.
        return {
            key: [{"text": "540" if key.endswith("-0") else "35401"}]
            for key in regions
        }

    def fake_terminal_activity(st, options, deals):
        assert st.stats == {"vo": 887, "da": 540, "vi": 612}
        assert (st.stamina, st.max_stamina, st.p_points) == (22, 44, 470)
        opt = next(o for o in options if o["kind"] == "outing")
        rec = produce_pick.WeekRecommendation(
            kind=opt["kind"],
            stat=None,
            score=17000.0,
            reason="mean final evaluation",
            action=opt,
            ranked=(produce_pick.WeekActionScore(
                option=opt, kind=opt["kind"], stat=None, sp=False, score=17000.0, reason="mean final evaluation",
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
    assert state.stats == {"vo": 887, "da": 540, "vi": 612}
    assert not state.stats_suspect
    assert report["screen"] == "week_schedule"
    assert report["recommendation"]["kind"] == "outing"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "おでかけ"
    decision = guard.check_tap(view, report["planned_tap"]["label"], report["planned_tap"]["reason"])
    assert decision["decision"] == "allow"


def test_missing_map_stats_downward_correction_fails_closed_on_truncation_or_disagreement(monkeypatch):
    """Downward stat correction rejects prefix/suffix digit truncations, <3 crops, and stale-value disagreement."""
    import numpy as np
    from gk.agent import road

    frame = np.full((960, 540, 3), 245, dtype=np.uint8)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))
    ume_idol = "花海佑芽【The Rolling Riceball】"

    def make_state(da_cur: int):
        return produce.ProduceState(
            run_id="r",
            idol=ume_idol,
            week=11,
            stats={"vo": 887, "da": da_cur, "vi": 612},
            growth_reading={
                "source": "week_schedule",
                "idol_id": "i_card-hume-3-000",
                "growth_pct": {"vo": 36.1, "da": 31.9, "vi": 19.9},
            },
            terminal_version=1,
        )

    def view_with_da(da_text: str) -> View:
        v = _run15_w11_scene_view()
        for e in v.elements:
            if e.text == "540":
                e.text = da_text
        return v

    # 1. Leading-digit truncation (`cur=1540`, `parsed=540`, crops=`540`) is rejected.
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(0, result={k: [{"text": "540"}] for k in regions}),
    )
    assert asyncio.run(growth.missing_map_stats(run, view_with_da("540"), make_state(1540))) == {}

    # 2. Trailing-digit truncation (`cur=540`, `parsed=54`, crops=`54`) is rejected.
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(0, result={k: [{"text": "54"}] for k in regions}),
    )
    assert asyncio.run(growth.missing_map_stats(run, view_with_da("54"), make_state(540))) == {}

    # 3. Fewer than 3 agreeing crops (`2` of `6`) is rejected.
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(
            0,
            result={k: [{"text": "540" if i < 2 else "35401"}] for i, k in enumerate(regions)},
        ),
    )
    assert asyncio.run(growth.missing_map_stats(run, view_with_da("540"), make_state(640))) == {}

    # 4. Crop still reads stale `cur=640` alongside `540` -> rejected (no downward overwrite).
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(
            0,
            result={k: [{"text": "640" if i == 0 else "540"}] for i, k in enumerate(regions)},
        ),
    )
    assert asyncio.run(growth.missing_map_stats(run, view_with_da("540"), make_state(640))) == {}


def _wave77b_w11_scene_view(*, single_text_cap: bool = False) -> View:
    """Exact W11 `week_schedule` scene from `/tmp/live_paused20_scene.json` (and Step 53 single-cap variant)."""
    elements = [
        El("button", (0.7333, 0.0187, 0.2222, 0.0917), "審查基準 950", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "20", "secondary"),
        El("icon", (0.6093, 0.4583, 0.1815, 0.1062), "985"),
        El("icon", (0.6056, 0.4677, 0.1574, 0.1219), "3000"),
        El("icon", (0.8241, 0.4865, 0.1148, 0.0875), "P手帳"),
        El("icon", (0.8537, 0.6271, 0.0778, 0.0771), "休む"),
        El("text", (0.0944, 0.0281, 0.1222, 0.0219), "最終まで"),
        El("text", (0.4074, 0.0365, 0.1944, 0.0354), "19/33"),
        El("text", (0.1074, 0.0667, 0.0593, 0.0312), "7"),
        El("text", (0.1426, 0.0667, 0.0685, 0.0354), "週"),
        El("text", (0.4593, 0.5604, 0.0963, 0.0219), "13000"),
        El("text", (0.263, 0.5844, 0.0889, 0.0229), "9.4%"),
        El("text", (0.4278, 0.5833, 0.1333, 0.024), "28.0%"),
        El("text", (0.6259, 0.5854, 0.1333, 0.0208), "41.1%"),
        El("text", (0.837, 0.601, 0.1241, 0.025), "あと4回"),
        El("text", (0.3407, 0.6604, 0.2759, 0.0292), "行動を選択してくだ"),
        El("text", (0.313, 0.8302, 0.1444, 0.025), "おでかけ"),
        El("text", (0.537, 0.8281, 0.1481, 0.0292), "活動支給"),
    ]
    if single_text_cap:
        elements.append(El("icon", (0.2389, 0.5031, 0.1185, 0.0792), "13000"))
    else:
        elements.append(El("text", (0.263, 0.5604, 0.0944, 0.0219), "3000"))
    return View(elements, 1798787458.6287305)


def _synthetic_stat_icon_frame(*, four_digit_da: bool = False):
    """Draw colored circular Vo/Da/Vi stat icons at anchor-derived positions on a 960x540 BGR canvas."""
    import cv2
    import numpy as np

    img = np.full((960, 540, 3), 235, dtype=np.uint8)
    # BGR colors matching Vo pink, Da blue, Vi yellow-orange stat circles
    circles = [
        ((129, 522), (120, 40, 245)),
        ((228 if four_digit_da else 237, 522), (245, 130, 30)),
        ((336 if four_digit_da else 345, 522), (40, 185, 250)),
    ]
    for centre, bgr in circles:
        cv2.circle(img, centre, 13, bgr, -1)
    return img


def test_wave77b_icon_trimmed_stat_crops_recover_w11_and_plan_activity(monkeypatch, tmp_path):
    """Wave 77B regression: colored stat icons are excluded from crops so `Vo=646, Da=503` recover cleanly."""
    from gk.agent import account_guard, road, terminal

    view = _wave77b_w11_scene_view(single_text_cap=False)
    kotone_idol = "藤田ことね【ガラクタロード】"
    state = produce.ProduceState(
        run_id="wave77b-w11",
        scenario="初",
        difficulty="legend",
        idol=kotone_idol,
        plan="ロジック",
        week=11,
        total_weeks=18,
        midterm_week=10,
        stamina=19,
        max_stamina=33,
        p_points=20,
        stats={"vo": 566, "da": 503, "vi": 985},
        growth_reading={
            "source": "week_schedule",
            "idol_id": "i_card-fktn-3-018",
            "growth_pct": {"vo": 9.4, "da": 28.0, "vi": 41.1},
        },
        midterm_result={"passed": True, "rank": 1, "score": 30000},
        terminal_version=1,
    )
    frame = _synthetic_stat_icon_frame(four_digit_da=False)
    seen_regions: dict[str, tuple[int, ...]] = {}

    async def fake_ocr_regions(run, img, regions):
        seen_regions.update(regions)
        # Only return clean digits when the crop excludes the circular icon on the left
        # and does not intrude into the next column's icon on the right.
        out = {}
        for key, (x0, y0, cw, ch, *_rest) in regions.items():
            if key.startswith("0-"):
                assert x0 >= 143 and x0 + cw <= 223, f"Vo crop overlaps stat icon: {(x0, y0, cw, ch)}"
                out[key] = [{"text": "646"}]
            elif key.startswith("1-"):
                assert x0 >= 251 and x0 + cw <= 331, f"Da crop overlaps stat icon: {(x0, y0, cw, ch)}"
                out[key] = [{"text": "503"}]
            else:
                raise AssertionError(f"unexpected reread column {key}")
        return out

    def fake_terminal_activity(st, options, deals):
        assert st.stats == {"vo": 646, "da": 503, "vi": 985}
        assert not st.stats_suspect
        opt = next(o for o in options if o["kind"] == "outing")
        rec = produce_pick.WeekRecommendation(
            kind=opt["kind"],
            stat=None,
            score=12214.5,
            reason="mean final evaluation",
            action=opt,
            ranked=(produce_pick.WeekActionScore(
                option=opt, kind=opt["kind"], stat=None, sp=False, score=12214.5, reason="mean final evaluation",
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
    assert seen_regions and any(k.startswith("0-") for k in seen_regions) and any(k.startswith("1-") for k in seen_regions)
    assert state.stats == {"vo": 646, "da": 503, "vi": 985}
    assert not state.stats_suspect
    assert report["screen"] == "week_schedule"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "おでかけ"
    assert guard.check_tap(view, report["planned_tap"]["label"], report["planned_tap"]["reason"])["decision"] == "allow"
    el = view.find(report["planned_tap"]["label"])
    ag = account_guard.authorize(
        view,
        el,
        tuple(report["planned_tap"]["point"]),
        None,
        account_guard.capability_for(report, state),
        account_guard.lease_for(state, report["screen"]),
    )
    assert ag["allowed"] is True

    # 4-digit neighbor icon shifts left (`x=215..241`): Vo crop right bound clamps strictly before Da's icon.
    frame_4d = _synthetic_stat_icon_frame(four_digit_da=True)
    rates, _, caps = growth._stat_row_anchors(view)
    xs = [e.centre[0] * 540 for e in rates]
    gap = (xs[2] - xs[0]) / 2
    top = min(e.box[1] * 960 for e in caps)
    icons_4d = [growth._detect_stat_icon(frame_4d, idx, cx=xs[idx], top=top, gap=gap) for idx in range(3)]
    assert all(ic is not None for ic in icons_4d)
    vo_x0, _, vo_cw, _ = growth._stat_crop_box(frame_4d, 0, xs=xs, top=top, gap=gap, icons=icons_4d)
    da_x0, _, da_cw, _ = growth._stat_crop_box(frame_4d, 1, xs=xs, top=top, gap=gap, icons=icons_4d)
    assert vo_x0 >= icons_4d[0][1] + 1 and vo_x0 + vo_cw <= icons_4d[1][0] - 2
    assert da_x0 >= icons_4d[1][1] + 1 and da_x0 + da_cw <= icons_4d[2][0] - 2


def test_wave77b_single_aligned_cap_recovers_and_misaligned_or_jump_crop_fails_closed(monkeypatch):
    """Step 53 single text cap (`13000`) recovers when aligned; misaligned cap and extreme-jump crop fail closed."""
    from gk.agent import road

    kotone_idol = "藤田ことね【ガラクタロード】"
    frame = _synthetic_stat_icon_frame()
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))

    def make_state():
        return produce.ProduceState(
            run_id="wave77b-step53",
            idol=kotone_idol,
            week=11,
            stats={"vo": 566, "da": 503, "vi": 985},
            growth_reading={
                "source": "week_schedule",
                "idol_id": "i_card-fktn-3-018",
                "growth_pct": {"vo": 9.4, "da": 28.0, "vi": 41.1},
            },
            terminal_version=1,
        )

    # 1. Single aligned text cap (`13000` at y=0.5604) with 2 icon-absorbed caps recovers cleanly.
    v_single = _wave77b_w11_scene_view(single_text_cap=True)
    _, _, caps_single = growth._stat_row_anchors(v_single)
    assert len(caps_single) == 1
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(
            0,
            result={k: [{"text": "646" if k.startswith("0-") else "503"}] for k in regions},
        ),
    )
    recovered = asyncio.run(growth.missing_map_stats(run, v_single, make_state()))
    assert recovered == {"vo": 646, "da": 503}
    patched = growth.apply_map_stats(v_single, recovered)
    assert produce.parse_week_status(patched).stats == {"vo": 646, "da": 503, "vi": 985}

    # 2. Extreme-jump consensus (`1646` vs prior `566`, delta `+1080 > 950`) on a missing column fails closed.
    monkeypatch.setattr(
        road,
        "ocr_regions",
        lambda r, img, regions: asyncio.sleep(
            0,
            result={k: [{"text": "1646" if k.startswith("0-") else "503"}] for k in regions},
        ),
    )
    assert asyncio.run(growth.missing_map_stats(run, _wave77b_w11_scene_view(), make_state())) == {"da": 503}

    # 3. Single text cap far from the growth-rate row is rejected fail-closed without calling OCR.
    called = False

    async def should_not_call(r, img, regions):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(road, "ocr_regions", should_not_call)
    v_bad_cap = _wave77b_w11_scene_view(single_text_cap=True)
    for el in v_bad_cap.elements:
        if el.kind == "text" and el.text == "13000":
            el.box = (0.4593, 0.25, 0.0963, 0.0219)
    assert asyncio.run(growth.missing_map_stats(run, v_bad_cap, make_state())) == {}
    assert not called
