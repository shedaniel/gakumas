"""160414 retains chosen actions and alternatives, not full screens. Reconstruct only those controls."""
from copy import deepcopy
import json

import pytest

from gk.agent import activity_schedule as activity, produce as p
from gk.config import CONFIG
from test_produce import _view, _el


@pytest.fixture
def recorded():
    path = next((CONFIG.data / "produce/runs").glob("20261212-160414-*Agitato*.json"), None)
    if not path:
        pytest.skip("requires the local Agitato midterm journal")
    run = json.loads(path.read_text())
    one, two = run["history"][10:12]
    assert [r["kind"] for r in one["recommendation"]["ranked"]] == ["outing", "rest", "allowance"]
    assert [r["kind"] for r in two["recommendation"]["ranked"]] == ["rest", "allowance"]
    assert one["week"] == two["week"] == 10 and "+40% HP" in one["recommendation"]["reason"]
    st = p.ProduceState("offline", idol=run["idol"], week=one["week"], midterm_result=run["midterm_result"],
                        stamina=one["stamina"], max_stamina=one["max_stamina"], p_points=one["p_points"],
                        stats=one["stats"], deck=run["history"][2]["offer_deck"]+["天下無双"], rest_weeks=[8])
    def tile(row):
        a = row["recommendation"]["action"]
        return _el("button", a["label"], *a["box"])
    view = _view(_el("text","10週目"), _el("text","19/36"), tile(one), tile(two),
                 _el("button","活動支給",.56,.83,.17,.03), ts=one["ts"])
    return st, view


def choose(st, view):
    r = p.scout_scene(view, st)
    assert r["planned_tap"]["label"] == "おでかけ" and "+60% HP" in r["recommendation"]["reason"]
    assert st.week == 11 and st.weeks_to_exam == st.weeks_remaining == 7
    activity.sent(st, r["recommendation"], view.ts)
    return r["recommendation"]["ranked"]


def test_flicker_restores_only_the_chosen_control(recorded):
    st, view = recorded
    ranks = choose(st, view)
    partial = deepcopy(view)
    partial.elements.remove(partial.find("おでかけ"))
    partial.ts += 1
    held = p.scout_scene(partial, st)
    assert not held["planned_tap"] and held["recommendation"]["ranked"] == ranks
    view.ts += 2
    tile = view.find("おでかけ")
    tile.box = (.22,.79,.17,.03)
    fresh = p.scout_scene(view, st)
    assert fresh["recommendation"]["kind"] == "confirm_selected"
    assert fresh["recommendation"]["ranked"] == ranks
    assert fresh["planned_tap"]["point"] == list(tile.centre)
    activity.sent(st, fresh["recommendation"], view.ts)
    view.ts += 1
    assert not p.scout_scene(view, st)["planned_tap"] and st.rest_weeks == [8]


@pytest.mark.parametrize("fault",["stale", "other", "dim", "partial", "modal", "different"])
def test_does_not_replace_or_repeat_a_missing_selection(recorded, fault):
    st, view = recorded
    if fault != "partial":
        choose(st, view)
    if fault != "stale":
        view.ts += 1
    if fault == "other":
        view.find("休む").state = "selected"
    if fault == "dim":
        view.find("おでかけ").state = "dim"
    if fault == "partial":
        view.elements.remove(view.find("おでかけ"))
    if fault == "modal":
        view = _view(_el("dialog", "休み確認"), _el("button", "休む", state="primary"), ts=view.ts)
    if fault == "different":
        view.elements.append(_el("button", "授業", .12, .77, .12, .03))
    assert not p.scout_scene(view, st)["planned_tap"]
    assert st.rest_weeks == [8]


def test_failed_midterm_does_not_correct_week(recorded):
    st, view = recorded
    st.midterm_result["midterm_rank"] = 4
    assert not activity.recognize(st, p.parse_week_status(view))
