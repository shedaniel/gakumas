"""Hermetic recovery drills. A replay run exposes observations only."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gk.agent import campaign_state, handlers, produce as p, recovery as rc, terminal
from gk.agent.handlers.base import HandlerContext, empty_report
from gk.agent.recovery import Rung
from gk.agent.scene import El, View
from tests.agent.pause_replay import pause


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch, no_masterdata_snapping):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    monkeypatch.delenv("GK_RECOVERY_LADDER", raising=False)


class Replay:
    def __init__(self, view):
        self.view = view
        self.reads = 0

    async def scene(self, want, what):
        self.reads += 1
        current = replace(self.view, ts=self.view.ts + self.reads)
        assert want(current)
        return current


def recover(view, screen, *, state=None, rung=Rung.FRESH_VOTE, category=None, action="wait_offer_changed",
            report=None, run=None):
    state = state or p.ProduceState("offline", dry_run=False)
    report = report or dict(screen=screen, planned_tap=None, recommendation=dict(action=action))
    ladder = rc.LadderState(rc.decision_key(state, screen), rung)
    why = rc.Uncertainty(screen, "unresolved", category=category)
    ctx = HandlerContext(4, p.ProduceGuard(), True)
    return asyncio.run(rc.recover(run or Replay(view), view, report, state, ladder, why, ctx))


def test_durability():
    state = p.ProduceState("test", degraded_choices=rc.MAX_DEGRADED_PER_RUN)
    raw = state.to_dict()
    restored = p.ProduceState.from_dict(raw)
    assert "degraded_choices" in campaign_state.DURABLE
    assert restored.degraded_choices == 6
    assert not rc._can_degrade(restored, rc.LadderState("another"))
    raw.pop("degraded_choices")
    assert p.ProduceState.from_dict(raw).degraded_choices == 0


@pytest.mark.parametrize("screen", [
    "exam_ranking", "result", "memory_generate", "memory_photo", "setup_wizard", "setup_modal",
    "lobby", "scenario_select", "danger", "lesson_or_exam", "retry_modal", "resume_verification",
])
def test_excluded(screen):
    run = Replay(pause(14))
    assert recover(run.view, screen, run=run).rung == Rung.PARK
    assert not run.reads


@pytest.mark.parametrize("category", [
    "jewel_spend", "real_money", "gacha", "ap_refill", "destructive", "premium_shop",
    "blind_confirm", "unexpected_popup",
])
def test_guard_boundaries(category, monkeypatch):
    run = Replay(pause(14))
    attempts = []

    async def denied(r, view, info, trial, rung, why, ctx):
        attempts.append(rung)
        return view, None

    monkeypatch.setattr(rc, "_candidate", denied)
    assert recover(run.view, "week_schedule", run=run, category=category).rung == Rung.PARK
    assert attempts == ([Rung.FRESH_VOTE, Rung.REREAD] if category in rc._READ_ONLY else [])


def test_missing_offer_comparator_parks_before_rereading(monkeypatch, caplog):
    run = Replay(pause(14))
    monkeypatch.delattr(terminal._rust.load(), "offer_key_compare", raising=False)
    step = recover(run.view, "week_schedule", run=run)
    assert step.rung == Rung.PARK and step.report is None
    assert not run.reads
    assert "offer_key_compare" in caplog.text


def test_disabled_and_stop(monkeypatch, tmp_path):
    run = Replay(pause(14))
    assert recover(run.view, "week_schedule", run=run, action="stop_unsafe").rung == Rung.PARK
    before = list(tmp_path.rglob("bundle.json"))
    assert recover(run.view, "week_schedule", run=run, state=p.ProduceState("dry")).report is None
    monkeypatch.setenv("GK_RECOVERY_LADDER", "0")
    assert recover(run.view, "week_schedule", run=run).report is None
    assert not run.reads and list(tmp_path.rglob("bundle.json")) == before


@pytest.mark.parametrize("winner", list(Rung))
def test_ladder_order_and_isolation(winner, monkeypatch):
    state = p.ProduceState("offline", dry_run=False, campaign_parent="original")
    original = state.deck.copy()
    visited = []

    async def candidate(r, view, info, trial, rung, why, ctx):
        visited.append(rung)
        trial.deck.append("grant")
        result = empty_report(info)
        if rung == winner:
            tile = view.find("Da.レッスン")
            result.update(planned_tap=dict(label=tile.text, point=list(tile.centre)),
                          recommendation=dict(kind="lesson"))
        return view, result

    monkeypatch.setattr(rc, "_candidate", candidate)
    step = recover(pause(14), "week_schedule", state=state)
    assert step.rung == winner
    assert sorted(set(visited)) == list(Rung)[:min(winner, 6)]
    assert state.deck == (original if winner == Rung.PARK else original + ["grant"])
    assert state.campaign_parent == "original"
    if winner == Rung.SAFE_DEFAULT:
        assert step.report["recommendation"]["degraded"] == dict(rung=4, reason="unresolved")


def test_rebuild_does_not_restore(monkeypatch):
    state = p.ProduceState("test", dry_run=False, campaign_parent="original")
    state._consult_shop_cache["old"] = {}
    async def check(r, view, trial, ctx):
        assert trial is not state and not trial._consult_shop_cache
        return view, None
    monkeypatch.setattr(rc, "_plan", check)
    monkeypatch.setattr(campaign_state, "restore", lambda *a: pytest.fail("in-process restore"))
    assert recover(pause(14), "week_schedule", state=state, rung=Rung.REBUILD).rung == Rung.PARK
    assert state._consult_shop_cache and state.campaign_parent == "original"


def test_popup_default_and_competing_control():
    view = View([El("button", (.1, .7, .2, .1), "次へ", "primary")], ts=1)
    info = p.ScreenInfo("popup_reward", p.classify_danger(view))
    handler = handlers.REGISTRY[info.kind]
    state = p.ProduceState("test")
    result = handler.fallback(Rung.SAFE_DEFAULT, view, info, state, None)
    assert result["planned_tap"]["point"] == list(view.elements[0].centre)
    view.elements.append(El("button", (.4, .7, .2, .1), "交換"))
    assert handler.fallback(Rung.SAFE_DEFAULT, view, info, state, None) is None


def test_event_evaluation_cache_refresh(monkeypatch):
    state = p.ProduceState("test")
    monkeypatch.setattr(terminal, "setup_for", lambda state: {})
    before = [{"kind": "event", "label": "before", "points": 1}]
    after = [dict(before[0], label="after")]
    key = terminal.comparison_inputs(state, before, 4)[2]
    cache = {key: {"choices": before, "ranked": []}}
    token = terminal._session.set(dict(keys=[], cache=cache, miss=False, fresh=True))
    try:
        assert terminal.evaluate(state, after, 4)["choices"] == after
        assert cache[key]["choices"] == before
        with pytest.raises(terminal._InputsChanged):
            terminal.evaluate(state, [dict(after[0], points=2)], 4)
    finally:
        terminal._session.reset(token)


def test_degraded_once_per_decision():
    state = p.ProduceState("offline", dry_run=False)
    ladder = rc.LadderState(rc.decision_key(state, "popup_reward"))
    assert rc._can_degrade(state, ladder)
    state.prior_history.append(dict(screen="popup_reward", recovery_key=ladder.decision_key,
                                    recommendation=dict(degraded=dict(rung=4))))
    assert not rc._can_degrade(state, ladder)


def test_picker_requires_unique_selected_slot():
    point = [.24, .35]
    target = "card"
    previous = ("upgrade_pick", target, point)
    row = dict(name=target, point=point)
    parsed = dict(selected_name=target, confirm_enabled=True, candidates=[row])
    report = dict(screen="upgrade_pick", parsed=parsed)
    assert rc.selected_slot(previous, report)
    assert not rc.selected_slot(None, report)
    assert not rc.selected_slot(("upgrade_pick", target, [.72, .62]), report)
    parsed["candidates"].append(dict(name=target, point=[.72, .62]))
    assert not rc.selected_slot(previous, report)


@pytest.mark.parametrize("number", [14, 17, 20, 23, 31, 32, 34, 38, 41, "73r", 45, 46,
                                    47, 48, 49, 50, 53, 58, 59, 60, 61, 62])
def test_archived_pause(number):
    view = pause(number)
    info = p.inspect_produce_screen(view)
    state = p.ProduceState("archive", dry_run=False)
    step = recover(view, info.kind, state=state)
    tap = (step.report or {}).get("planned_tap")
    expected = {
        14: "Vo.レッスン", 47: "Vo.レッスン", 49: "Vo.レッスン",
        23: "葉+にチェンジしました", 31: "タップして次へ",
        58: "čお嬢様おでかけセット", 59: "終了",
    }
    if number in expected:
        assert step.rung == (Rung.SAFE_DEFAULT if number == 59 else Rung.FRESH_VOTE)
        assert tap["label"] == expected[number]
        assert p.ProduceGuard().check_tap(step.view, tap["label"])["decision"] == "allow"
        assert any(el.text == tap["label"] and list(el.centre) == pytest.approx(tap["point"], abs=.001)
                   for el in view.elements)
    else:
        assert step.rung == Rung.PARK and tap is None


def test_controller_dispatches_one_guarded_default(tmp_path, monkeypatch):
    import json

    el = El("button", (.1, .7, .2, .1), "次へ", "primary")
    view = View([el], ts=1)
    info = p.ScreenInfo("popup_reward", p.classify_danger(view))
    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
                          args={"dry_run": "0", "max_steps": "5"}, step=AsyncMock(), tap=AsyncMock())
    run.scene = AsyncMock(side_effect=[replace(view, ts=i) for i in range(1, 20)])
    monkeypatch.setattr(p, "nap", AsyncMock())
    monkeypatch.setattr(p, "inspect_produce_screen", lambda *a, **kw: info)
    monkeypatch.setattr(p, "_scout_live_scene", AsyncMock(side_effect=lambda *a: empty_report(info)))
    monkeypatch.setattr(p, "NO_PLANNED_TAP_MAX_STREAK", 1)
    summary = asyncio.run(p.produce_play(run))
    assert "no planned tap" in summary
    run.tap.assert_awaited_once()
    assert run.tap.await_args.kwargs["point"] == el.centre
    saved = json.loads(next((tmp_path / "produce/runs").glob("*.json")).read_text())
    assert saved["degraded_choices"] == 1
    assert saved["history"][0]["recommendation"]["degraded"]["rung"] == 4
    assert saved["guard_audit"][-1]["decision"] == "allow"


def test_safe_event_uses_cheapest_resolved_effect(monkeypatch):
    # Use a tiny catalog with a better but paid effect and a free answer.
    view = pause(34)
    ev = p.parse_event_screen(view)
    rows = [dict(id=f"row{i}", phase="phase", kind="activity", text=el.text, p_point_cost=cost,
                 effects=[dict(type="stat_gain", stat="vo", max=gain)])
            for i, (el, cost, gain) in enumerate(zip(ev.choices, (80, 80, 0), (300, 200, 10)))]
    master = p.produce_master._rust_master(dict(scenario={"id": "produce-006"},
        schedule=[dict(week=1, steps=["activity"], event_phase="phase")], events=dict(suggestions=rows)))
    monkeypatch.setattr(p.produce_master, "_rust_master", lambda: master)
    state = p.ProduceState("test", dry_run=False, p_points=100)
    info = p.inspect_produce_screen(view)
    result = handlers.REGISTRY["event_choice"].fallback(Rung.SAFE_DEFAULT, view, info, state, None)
    assert result["recommendation"]["choice_index"] == 2
    assert result["planned_tap"]["label"] == ev.choices[2].text


@pytest.mark.parametrize("change", ["week", "price", "enabled", "name"])
def test_conflicting_known_offer_parks(change):
    state = p.ProduceState("offer")
    row = dict(name="a", price=10, enabled=True)
    def offer(week=1, **fields):
        return dict(screen="consult", parsed=dict(week=week, cards=[dict(row, **fields)]))
    assert not rc._changed(offer(), offer(**{change: None}), state)
    assert rc._changed(offer(), offer(**{change: dict(week=2, price=11, enabled=False, name="b")[change]}), state)


def test_repeated_plan_never_reissued(monkeypatch):
    view = pause(14)
    info = p.inspect_produce_screen(view)
    tile = view.find("Da.レッスン")
    repeated = empty_report(info)
    repeated.update(planned_tap=dict(label=tile.text, point=list(tile.centre)),
                    recommendation=dict(kind="lesson"))
    async def candidate(r, view, *args):
        return view, repeated
    monkeypatch.setattr(rc, "_candidate", candidate)
    assert recover(view, info.kind, report=repeated).rung == Rung.PARK


def test_new_danger_aborts_before_planning(monkeypatch):
    run = Replay(pause(62))
    monkeypatch.setattr(rc, "_candidate", AsyncMock(side_effect=AssertionError("danger replanned")))
    assert recover(pause(14), "week_schedule", run=run).rung == Rung.PARK
    assert run.reads == 1


def test_tracked_week_default_and_reentry(monkeypatch):
    view = pause(47)
    info = p.inspect_produce_screen(view)
    handler = handlers.REGISTRY["week_schedule"]
    state = p.ProduceState("test", week=4, dry_run=False)
    state._week_hud_incomplete_streak = p._WEEK_HUD_MULTI_OPTION_RETRY_THRESHOLD + 1
    ws = p.WeekStatus(week=4, p_points=state.p_points, stamina=state.stamina, max_stamina=state.max_stamina,
                      stats=dict(state.stats, da=None), options=p.parse_week_status(view).options)
    monkeypatch.setattr(p, "parse_week_status", lambda *a, **kw: ws)
    monkeypatch.setattr(p.produce_master, "week_schedule", lambda week: {"steps": ["lesson"]})
    assert handler.fallback(Rung.TRACKED, view, info, state, None)
    report = handler.fallback(Rung.SAFE_DEFAULT, view, info, state, None)
    assert report["recommendation"]["estimated"] == ["da"]
    assert report["planned_tap"]["label"] in {option.label for option in ws.options}
    assert state.last_week_pick
    assert handler.fallback(Rung.REENTER, view, info, state, None)
    assert not state.last_week_pick
    ws.has_merged_option = True
    assert handler.fallback(Rung.SAFE_DEFAULT, view, info, state, None) is None


def test_tracked_event_cannot_cross_an_input():
    view = pause(34)
    info = p.inspect_produce_screen(view)
    handler = handlers.REGISTRY["event_choice"]
    state = p.ProduceState("test", dry_run=False)
    state.history = [dict(screen=info.kind, week=1, recommendation=dict(review=dict(week=1))),
                     dict(screen=info.kind, week=1, planned_tap=dict(label="different"))]
    assert handler.fallback(Rung.TRACKED, view, info, state, None) is None
    state.history[-1]["planned_tap"] = None
    assert handler.fallback(Rung.TRACKED, view, info, state, None)


def test_settling_waits_do_not_include_offer_changes():
    assert "wait_offer_changed" not in p._SETTLING_WAIT_ACTIONS


@pytest.mark.parametrize("evidence", [dict(cues=["メモリー効果"]), dict(dangerous=True)])
def test_excluded_overlay_on_otherwise_recoverable_screen(evidence):
    run = Replay(pause(31))
    report = dict(screen="popup_reward", screen_info=evidence, recommendation=None, planned_tap=None)
    assert recover(run.view, "popup_reward", report=report, run=run).rung == Rung.PARK
    assert run.reads == 0
