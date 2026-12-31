"""Exercise planner dispatch with both scratch and caller-owned Produce state."""

from unittest.mock import Mock

import pytest

from gk.agent import handlers, produce
from gk.agent.handlers.base import HandlerContext, ScreenHandler
from gk.agent.scene import El, View


def test_registry():
    assert {"event_choice", "week_schedule", "popup_reward"} <= handlers.REGISTRY.keys()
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


def test_popup_one_use_card_grant_requires_caller_state(monkeypatch, scout, persist):
    name = "ハプニング"
    prompt = El("text", (.35, .8, .3, .04), "TAPで次へ")
    view = View([
        El("text", (.4, .6, .2, .04), name),
        El("text", (.3, .7, .4, .04), "使用時、消去"),
        prompt,
    ], ts=1)
    find_prompt = Mock(return_value=prompt)
    monkeypatch.setattr(produce, "_find_tap_to_next_el", find_prompt)
    monkeypatch.setattr(produce.resolve, "rules_canonical", lambda kind, text: None)

    state, report = scout("popup_reward", view, cues=("card_popup",), acquired_card=name)
    find_prompt.assert_called_once_with(view)
    assert report["parsed"]["acquired_card"] == name
    assert report["planned_tap"]["point"] == list(prompt.centre)
    assert state.deck.count(name) == int(persist)
    assert state.acquired_cards == ([name] if persist else [])
    assert state._last_passive_acquire == (
        (state.week, produce.resolve.card_key(name), view.ts) if persist else None
    )
