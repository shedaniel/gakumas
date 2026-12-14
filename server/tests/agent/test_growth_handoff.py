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
