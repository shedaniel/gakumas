from types import SimpleNamespace as NS
from unittest.mock import patch
import json

from gk.agent import terminal
from gk.agent.produce import ProduceState


def test_shop_prices_all_cards_and_hold():
    st = ProduceState("case", deck=["眠気"], p_points=100)
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    cards = [NS(name=n, price=50, el=NS(state="", kind="tile", text=n, centre=(.2,.3)))
             for n in ["存在感", "ハイタッチ"]]
    def run(state, choices, deals):
        assert choices == [{"kind":"save"}, {"kind":"card","price":50,"name":"存在感"},
                           {"kind":"card","price":50,"name":"ハイタッチ"}]
        return dict(best_index=2, ranked=[dict(index=i,mean_grade=v) for i,v in enumerate([50,30,60])])
    with patch.object(terminal, "evaluate", run):
        ranked, _, _ = terminal.shop(st, cs, cards, [], 4, list)
    assert ranked[0]["target"] == "ハイタッチ" and ranked[0]["delta_vs_base"] == 10


def test_no_exam_healing_in_live_state():
    st = ProduceState("case", week=8, stamina=7, p_points=101, deck=["眠気"],
                      growth_reading={"growth_pct":{"vo":20,"da":21,"vi":22}})
    def run(master, rules, request, setup, model):
        req = json.loads(request)
        assert req["stamina"] == 7 and req["p_points"] == 101 and req["week"] == 8
        assert req["config"]["deals"] == len(req["seeds"]) == 32
        assert req["config"]["exam_rollouts"] == 128
        return {}
    with patch.object(terminal,"setup_for",return_value={}), patch.object(terminal._rust, "resolve_policy_model", return_value=object()), patch.object(terminal._rust,"load",
            return_value=NS(produce_terminal=run)):
        assert terminal.evaluate(st,[{"kind":"save"}],32)["horizon"] == 18


def test_verified_migration_persists_and_rejects_other_campaigns():
    state = ProduceState("resume", campaign_parent="parent", campaign_origin="start")
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "load", return_value=NS(produce_terminal=object())):
        try:
            terminal.migrate(state, "other")
        except ValueError:
            pass
        else:
            raise AssertionError("wrong origin accepted")
        assert state.terminal_version == 0
        terminal.migrate(state, "start")
        assert ProduceState.from_dict(state.to_dict()).terminal_version == 1


def test_reward_full_belt():
    state = ProduceState("case", drinks=["A", "B", "C"])
    def run(state, choices, deals):
        assert len(choices) == 4 and choices[2]["index"] == 1
        return dict(ranked=[dict(index=2,mean_grade=100,delta_vs_base=30,
                                 win_rate_vs_base=.9,paired_se_vs_base=1)])
    with patch.object(terminal,"evaluate", run):
        rows, _ = terminal.rewards(state, ["D"], 32, "drink", True)
        assert rows[0].resulting_drinks == ("A","D","C") and rows[0].replaced == "B"


def test_slow_decision_rebinds_fresh_target_and_never_recalculates_changed_balance():
    import asyncio
    import time
    from gk.agent import produce
    from gk.agent.actions import Failed
    calls = []
    def calculate(master, rules, request, setup, model):
        calls.append(request)
        return {"ranked":[]}
    async def read(want, what):
        view = NS(ts=time.time()+1, x=.7)
        assert want(view)
        return view
    async def step(text):
        pass
    async def scout(run, view, state, deals, guard):
        if view.x == .7 and run.change:
            state.p_points -= 1
        await asyncio.to_thread(terminal.evaluate, state, [{"kind":"save"}], deals)
        return {"screen":"consult", "planned_tap":{"label":"exit", "point":[view.x,.5]}}
    state = ProduceState("test", terminal_version=1, p_points=150,
                         growth_reading={"growth_pct":{"vo":20,"da":21,"vi":22}})
    guard = NS(classify=lambda v: NS(dangerous=False))
    old = NS(ts=1, x=.2)
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=NS(produce_terminal=calculate)), patch.object(
            produce, "_scout_live_scene", scout):
        run = NS(scene=read, step=step, change=False)
        fresh, report = asyncio.run(terminal.scout(run, old, state, 32, guard))
        assert fresh.ts > 1 and report["planned_tap"]["point"][0] == .7 and len(calls) == 1
        asyncio.run(terminal.scout(run, fresh, state, 32, guard))
        assert len(calls) == 1
        try:
            asyncio.run(terminal.scout(NS(scene=read,step=step,change=True), old, state, 32, guard))
        except Failed:
            pass
        else:
            raise AssertionError("changed balance accepted")
        assert state.p_points == 150 and len(calls) == 2


def test_weekly_forecast_worker_survives_activity_confirmation():
    import asyncio
    import os
    import pytest
    from pathlib import Path
    from gk.agent import produce

    data = Path(os.environ.get("GK_DATA", "../data"))
    source = next(data.glob("produce/runs/20261213-140710-*.json"), None)
    if not source:
        pytest.skip("private W11 allowance menu absent")
    state = ProduceState.from_dict(json.loads(source.read_text()))
    from gk.agent import activity_schedule
    event = state.history[-1]
    activity_schedule.sent(state, event["recommendation"], event["ts"])
    with (data/"produce/evidence"/source.stem/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view = produce._as_view(row["scene"])

    async def check():
        state._weekly_task = asyncio.current_task()
        async def scout(run, view, trial, deals, guard):
            assert not hasattr(trial, "_weekly_task")
            state.weekly_forecasts = [{"week": 11}]
            return produce.scout_scene(view, trial, guard=guard)
        with patch.object(produce, "_scout_live_scene", scout):
            _, report = await terminal.scout(NS(), view, state, 32, produce.ProduceGuard())
        assert report["planned_tap"]["label"] == "活動支給"
        assert state._weekly_task is asyncio.current_task()
        assert state.weekly_forecasts == [{"week": 11}]
    asyncio.run(check())
