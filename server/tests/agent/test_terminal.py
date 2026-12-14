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


def test_full_shop_drink_prices_three_slots_and_preserves_intent():
    from gk.agent import produce as p

    held = ["アイスコーヒー", "初星ホエイプロテイン", "初星ホエイプロテイン"]
    st = ProduceState("case", drinks=held, p_points=100, terminal_version=1)
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    name = "ブーストエキス"
    drink = NS(name=name, price=50, el=NS(state="", kind="tile", text=name, centre=(.2,.3)))

    def run(state, choices, deals):
        assert choices == [dict(kind="save")] + [
            dict(kind="drink", name=name, price=50, index=i) for i in range(3)]
        return dict(best_index=2, ranked=[dict(index=i, mean_grade=v) for i,v in enumerate([50,30,60,60])])

    with patch.object(terminal, "evaluate", run):
        ranked, _, options = terminal.shop(st, cs, [], [drink], 4, list)
    assert [r["replace_slot"] for r in options[1:]] == [0, 1, 2]
    best, = ranked
    assert best["resulting_drinks"] == [held[0], name, held[2]]
    p._remember_replacement(st, best)
    st = ProduceState.from_dict(st.to_dict())
    rows = [p.OverflowDrinkRow(i, "held" if i else "received", n, (.7, .1*i), i > 0, n)
            for i, n in enumerate([name, *held])]
    dp = p.DrinkPickScreen(is_overflow=True, overflow_rows=rows, confirm_el=NS(state="primary", text="残す", centre=(.5,.8)))
    with patch.object(terminal, "rewards", side_effect=AssertionError("repriced paid replacement")):
        for i in [3, 0]:
            rec = p._overflow_plan(dp, st, 4, {})["recommendation"]
            assert rec["row_index"] == i
            rows[i].selected = not rows[i].selected
        rec = p._overflow_plan(dp, st, 4, {})["recommendation"]
        assert rec["action"] == "confirm_overflow"
        assert rec["resulting_drinks"] == [name, held[0], held[1]]
    assert st.drinks == held


def test_stale_overflow_is_repriced_against_all_held():
    from gk.agent import produce as p

    st = ProduceState("case", drinks=["A", "B", "C"], terminal_version=1,
                      pending_drink_replace=dict(pick="X", replace_slot=1, replaced="B", resulting_drinks=["A","X","C"]))
    rows = [p.OverflowDrinkRow(i, "held" if i else "received", n, (.7, .1*i), i == 0, n)
            for i, n in enumerate("DABC")]
    dp = p.DrinkPickScreen(is_overflow=True, overflow_rows=rows)
    with patch.object(terminal, "rewards", return_value=([NS(resulting_drinks=list("ABC"))], {})) as rank:
        rec = p._overflow_plan(dp, st, 4, {"parsed": {}})["recommendation"]
        trial, *args = rank.call_args.args
        assert trial.drinks == list("ABC") and args == [["D"], 4, "drink", True]
        assert rec["deselect"] and rec["row_index"] == 0


def test_terminal_effort_env_and_cache_key_separation(monkeypatch):
    import pytest

    st = ProduceState("case", week=8, stamina=20, p_points=100, deck=["眠気"],
                      growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}})
    choices = [{"kind": "save"}]

    monkeypatch.delenv("GK_TERMINAL_EFFORT", raising=False)
    with patch.object(terminal, "setup_for", return_value={}):
        assert terminal.terminal_effort() == "lossless"
        _, req_default, key_default = terminal.comparison_inputs(st, choices, 16)
        assert "effort" not in req_default

        monkeypatch.setenv("GK_TERMINAL_EFFORT", "lossless")
        _, req_lossless, key_lossless = terminal.comparison_inputs(st, choices, 16)
        assert "effort" not in req_lossless
        assert key_lossless == key_default

        seen_keys = {key_default}
        for tier in ("high", "balanced", "fast"):
            monkeypatch.setenv("GK_TERMINAL_EFFORT", tier.upper())
            assert terminal.terminal_effort() == tier
            _, req_tier, key_tier = terminal.comparison_inputs(st, choices, 16)
            assert req_tier["effort"] == tier
            assert key_tier not in seen_keys
            seen_keys.add(key_tier)

        monkeypatch.setenv("GK_TERMINAL_EFFORT", "invalid_tier")
        with pytest.raises(ValueError, match="unsupported GK_TERMINAL_EFFORT"):
            terminal.comparison_inputs(st, choices, 16)


def test_setup_for_validates_prebattle_and_observed_challenge_items(tmp_path):
    import pytest

    challenge = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    origin_id = "origin-w1"

    def write_origin(*, empty_slots=0):
        origin_payload = {
            "run_id": origin_id,
            "idol": "葛城リーリヤ【Agitato】",
            "dry_run": False,
            "terminal_setup": {"challenge": challenge},
            "history": [{
                "recommendation": {"action": "start_produce", "challenge_empty_slots": empty_slots},
                "planned_tap": {"label": "プロデュース開始"},
            }],
        }
        (runs_dir / f"{origin_id}.json").write_text(json.dumps(origin_payload, ensure_ascii=False))

    write_origin(empty_slots=0)
    st = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                      items=["天性の才能"])
    st.run_data_dir = tmp_path
    assert terminal.setup_for(st)["challenge"] == challenge

    # Observed wrong Challenge items in state.items or setup_challenge_equipped must still reject.
    st_bad_items = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                                items=["天性の才能", "メイクアップミラー"])
    st_bad_items.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st_bad_items)

    st_bad_equipped = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                                   items=["天性の才能"], setup_challenge_equipped=["メイクアップミラー"])
    st_bad_equipped.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st_bad_equipped)

    # Matching equipped items pass before inventory scan.
    st_equipped = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                               items=["天性の才能"], setup_challenge_equipped=list(challenge))
    st_equipped.run_data_dir = tmp_path
    assert terminal.setup_for(st_equipped)["challenge"] == challenge

    # Empty pre-battle Challenge lists require verified challenge_empty_slots == 0 at start_produce.
    write_origin(empty_slots=1)
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st)


def test_comparison_inputs_allows_absent_growth_reading_before_map():
    st = ProduceState("case", week=1, stamina=45, max_stamina=45, p_points=110, deck=["眠気"],
                      growth_reading=None)
    with patch.object(terminal, "setup_for", return_value={}):
        _, req_none, _ = terminal.comparison_inputs(st, [{"kind": "save"}], 8)
    assert "growth_pct" not in req_none

    st.growth_reading = {"growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}}
    with patch.object(terminal, "setup_for", return_value={}):
        _, req_obs, _ = terminal.comparison_inputs(st, [{"kind": "save"}], 8)
    assert req_obs["growth_pct"] == [20.1, 28.9, 20.1]
