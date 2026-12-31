"""Exercise planner dispatch with both scratch and caller-owned Produce state."""

from unittest.mock import Mock

import pytest

from gk.agent import handlers, produce
from gk.agent.handlers.base import HandlerContext, ScreenHandler
from gk.agent.scene import El, View


def test_registry():
    assert {"event_choice", "week_schedule"} <= handlers.REGISTRY.keys()
    for screen, handler in handlers.REGISTRY.items():
        assert isinstance(handler, ScreenHandler)
        assert handler.screen == screen


@pytest.fixture(params=[False, True], ids=["scratch", "persistent"])
def persist(request):
    return request.param


@pytest.fixture
def scout(monkeypatch, persist):
    def run(screen, view, **fields):
        guard = produce.ProduceGuard()
        info = produce.ScreenInfo(screen, produce.classify_danger(view), **fields)
        monkeypatch.setattr(produce, "inspect_produce_screen", lambda *args, **kwargs: info)
        handler = handlers.REGISTRY[screen]
        plan = Mock(wraps=handler.plan)
        monkeypatch.setattr(handler, "plan", plan)
        supplied = produce.ProduceState(run_id="test") if persist else None
        report = produce.scout_scene(view, supplied, deals=7, guard=guard)
        plan.assert_called_once()
        actual_view, actual_info, state, result, ctx = plan.call_args.args
        assert actual_view is view and actual_info is info and result is report
        assert ctx == HandlerContext(deals=7, guard=guard, persist=persist)
        assert state is supplied if persist else state.run_id == "scout" and state.dry_run
        return state, report

    return run


def test_event_review_uses_current_helpers_in_both_modes(monkeypatch, scout):
    choice = El("button", (.1, .5, .8, .1), "選択肢")
    view = View([choice], ts=1)
    event = produce.EventScreen(choices=[choice])
    monkeypatch.setattr(produce, "parse_event_screen", lambda v: event)
    review = Mock()
    monkeypatch.setattr(produce, "_review_event", review)

    state, report = scout("event_choice", view)
    review.assert_called_once_with(view, event, state, report, deals=7)
    assert report["parsed"] == event.to_dict()


def test_week_tracks_hud_but_only_persists_selection_with_state(monkeypatch, scout, persist):
    tile = El("button", (.1, .7, .24, .08), "Vo.レッスン")
    option = produce.WeekOption("lesson", "vo", False, tile.text, tile.box, tile.centre, tile)
    status = produce.WeekStatus(week=3, stamina=28, max_stamina=36, options=[option])
    monkeypatch.setattr(produce, "parse_week_status", lambda view, **kwargs: status)

    state, report = scout("week_schedule", View([tile], ts=1))
    assert state.week == 3 and state.stamina == 28
    assert report["planned_tap"]["label"] == tile.text
    assert state.last_week_pick == (
        {"week": 3, "kind": "lesson", "stat": "vo", "label": tile.text,
         "point": list(tile.centre), "box": list(tile.box), "waits": 0}
        if persist else None
    )
