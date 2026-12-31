"""Offline farm controller tests. No daemon, display or game required."""
import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from gk.agent import actions, campaign_state, card_change, farm, final_retry, memory_finish, produce, terminal
from gk.agent.scene import El, View

POLICY = {"version": 1, "targets": ["情熱ターン"], "pass_floor": 0.75, "max_acquired": 1}


def state(**fields):
    return produce.ProduceState("test", run_mode="farm", farm_policy=dict(POLICY),
                                plan="センス", terminal_version=1, **fields)


@pytest.mark.parametrize("args", [
    {"mode": "typo"},
    {"mode": "normal", "farm_policy": json.dumps(POLICY)},
    {"mode": "farm"},
    {"mode": "farm", "farm_policy": "oops"},
    *[{"mode": "farm", "farm_policy": json.dumps(dict(POLICY, **change))} for change in
      ({"targets": []}, {"targets": ["unknown"]}, {"targets": ["ステップの基本"]},
       {"banned": ["情熱ターン+"]}, {"pass_floor": 1.01}, {"version": 2}, {"typo": 1})],
])
def test_bad_settings_refused_before_scene(tmp_path, args):
    proc = next(p for p in produce.procedures(actions.Procedure, actions.Param) if p.id == "produce-play")
    run = actions.Run(NS(game={}, cfg=NS(data=tmp_path), _grabber=None), proc, args)
    run.scene = AsyncMock(side_effect=AssertionError("unexpected scene"))
    assert "invalid produce mode or farm_policy" in asyncio.run(produce.produce_play(run))


def test_procedure_args_preserve_omission_and_invalid_mode():
    proc = next(p for p in actions.PROCEDURES if p.id == "produce-play")
    assert "mode" not in actions._resolve_args(proc, {})
    resolved = actions._resolve_args(proc, {"mode": "typo"})
    assert actions._resolve_args(proc, resolved)["mode"] == "typo"
    assert farm.memory_mode(state(), "pause") == "finish"


def test_resume_and_legacy_defaults():
    mode, policy = farm.settings({"mode": "farm", "farm_policy": json.dumps(POLICY)})
    assert mode == "farm" and policy["targets"] == POLICY["targets"]
    s = state(acquired_cards=["情熱ターン"], pass_estimate=0.875)
    s.farm_policy = policy
    saved = json.loads(json.dumps(s.to_dict()))
    assert farm.settings({}, saved) == (mode, policy)
    assert farm.settings({"mode": "farm"}, saved) == (mode, policy)
    restored = produce.ProduceState.from_dict(saved)
    target = produce.ProduceState("new")
    target._mode_args = {"mode": "normal"}
    with pytest.raises(ValueError, match="conflicts"):
        campaign_state.restore_inventory(target, restored, saved)
    target._mode_args = {}
    campaign_state.restore_inventory(target, restored, saved)
    for key in ("run_mode", "farm_policy", "pass_estimate", "acquired_cards"):
        assert key in campaign_state.DURABLE
        assert getattr(target, key) == getattr(restored, key) == saved.pop(key) == getattr(s, key)
    legacy = produce.ProduceState.from_dict(saved)
    assert (legacy.run_mode, legacy.farm_policy, legacy.pass_estimate, legacy.acquired_cards) == ("normal", None, None, [])
    with pytest.raises(ValueError, match="conflicts"):
        farm.settings({"mode": "farm"}, saved)
    with pytest.raises(ValueError, match="conflicts"):
        farm.settings({"mode": "farm", "farm_policy": json.dumps(dict(POLICY, pass_floor=0.1))}, s.to_dict())


def test_real_grants_only_and_delete_preserves_pool():
    s = state(deck=["ステップの基本", "思考の基本"])
    s.add_card("存在感")
    s.add_card("存在感")
    s.upgrade_card("存在感")
    assert s.delete_card("存在感+")
    trial = terminal._trial_state(s)
    trial.add_card("情熱ターン")
    s.note_card_acquired()  # Legacy counter replay.
    assert s.acquired_cards == ["存在感+"]


def test_upgrade_target_uses_real_grants_and_verified_shop_or_free_picker():
    s = state(pass_estimate=1.0, p_points=40, deck=["飛躍"])
    _, s.farm_policy = farm.settings({"mode": "farm", "farm_policy": json.dumps(
        dict(POLICY, targets=["情熱ターン+"]))})
    _, audit = terminal.rewards(s, ["情熱ターン", "情熱ターン+"], 8, "card", True)
    assert audit["best_index"] == 2
    s.add_card("情熱ターン")
    _, audit = terminal.rewards(s, ["情熱ターン"], 8, "card", True)
    assert audit["best_index"] == 0
    shop = NS(upgrade_el=NS(state="", text="強化", centre=(.2, .3)), upgrade_cost=40,
              delete_el=None, delete_cost=None)
    best, audit, _ = terminal.shop(s, shop, [], [], 8, list)
    assert best[0]["kind"] == "upgrade" and best[0]["target"] == "情熱ターン"
    assert audit["farm_rule"] == "upgrade missing target"
    s.p_points -= 1
    assert not terminal.shop(s, shop, [], [], 8, list)[0]
    target = El("tile", (.55, .57, .17, .1), "情熱ターン", tile_class="card")
    view = View([
        El("button", (.0, .02, .39, .04), "強化", "secondary"),
        El("button", (.32, .87, .36, .06), "強化", "dim"),
        El("text", (.23, .17, .54, .03), "スキルカードが選択されていません"),
        El("tile", (.22, .57, .17, .1), "飛躍", tile_class="card"),
        target,
    ], ts=1)
    report = produce.scout_scene(view, s, deals=8)
    assert report["recommendation"]["upgrade"] == target.text
    assert report["planned_tap"]["point"] == list(target.centre)
    assert report["parsed"]["terminal"]["farm_rule"] == "missing target"
    assert s.acquired_cards == ["情熱ターン"]
    assert s.upgrade_card("情熱ターン")
    assert s.acquired_cards == ["情熱ターン+"]
    assert s.delete_card("情熱ターン+")
    restored = produce.ProduceState.from_dict(s.to_dict())
    _, audit = terminal.rewards(restored, ["情熱ターン+"], 8, "card", True)
    assert audit["best_index"] == 0 and audit["farm_rule"] == "pool cap"


def test_unique_upgrade_reward_replaces_one_grant_without_inflating_pool():
    s = state(pass_estimate=1.0)
    starters = list(s.deck)
    s.add_card("存在感")
    s.add_card("存在感+")
    assert s.acquired_cards == ["存在感+"]
    assert s.deck == [*starters, "存在感+"]


def test_normal_upgrade_preserves_original_grant_history():
    s = produce.ProduceState("normal", plan="センス")
    s.add_card("存在感")
    assert s.upgrade_card("存在感")
    assert s.acquired_cards == ["存在感"]


def test_change_receipts_keep_outgoing_and_record_replacement():
    old = "ステップの基本"
    s = state(deck=[old, "アピールの基本"], acquired_cards=[old])
    card_change.remember(s, View([], ts=1), dict(action="confirm_change", change=old))
    assert card_change.receipt(s, View([El("text", (.2, .2, .6, .04), "楽観的+にチェンジしました！")], ts=3))
    v = View([
        El("tile", (.38, .25, .24, .14), "静かな意志", tile_class="card"),
        El("text", (.38, .43, .24, .04), "静かな意志"),
        El("text", (.10, .54, .80, .05), "アピールの基本を静かな意志にチェンジしました"),
    ], ts=5)
    assert card_change.passive_receipt(s, v)
    assert s.acquired_cards == [old, "楽観的+", "静かな意志"]


def test_pass_estimate_and_schedule_recheck(monkeypatch):
    s = state()
    options = [{"kind": "rest"}, {"kind": "allowance"}]
    calls = []
    def evaluate(st, choices, deals):
        calls.append(len(choices))
        return dict(ranked=[dict(index=0, mean_grade=20000, passes=3 if len(choices) == 2 else 1,
                                 seeds_evaluated=4)])
    monkeypatch.setattr(terminal, "evaluate", evaluate)
    assert terminal.activity(s, options, 4)[0].kind == "rest"
    assert s.pass_estimate == .75
    assert terminal.activity(s, options, 4)[0].kind == "rest"
    assert calls == [2, 1, 2]
    farm.refresh(s, {"passes": 0, "seeds_evaluated": 0})
    assert s.pass_estimate is None
    s.farm_policy["min_final_grade"] = 17000
    farm.refresh(s, {"passes": 4, "seeds_evaluated": 4, "mean_grade": 16999})
    assert s.pass_estimate is None


def test_budget_resets_even_on_error_and_caps_venue_override(monkeypatch):
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "high")
    monkeypatch.setattr(terminal, "setup_for", lambda s: {})
    s = state()
    with pytest.raises(RuntimeError), terminal.farm_budget(8), terminal.effort_floor("balanced"):
        assert terminal.terminal_effort(s) == "turbofast"
        assert terminal._adaptive_budget(s, schedule=True)[0] == terminal._adaptive_budget(s)[0] == 8
        _, req, _ = terminal.comparison_inputs(s, [{"kind": "save"}], 64, adaptive_max_seeds=128)
        assert "adaptive_max_seeds" not in req and len(req["seeds"]) == req["config"]["deals"] == 8
        raise RuntimeError
    assert terminal.terminal_effort(s) == "high"
    assert terminal._adaptive_budget(s)[0] > 8


def test_table_picks_and_shop_legality():
    s = state(pass_estimate=1.0, p_points=40)
    _, audit = terminal.rewards(s, ["飛躍", "情熱ターン+"], 8, "card", True, True)
    assert audit["choices"][audit["best_index"]]["name"] == "情熱ターン+"
    shop = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    cards = [NS(name="情熱ターン", price=40, el=NS(state="", kind="tile", text="情熱ターン", centre=(.2,.3)))]
    assert terminal.shop(s, shop, cards, [], 8, list)[0][0]["target"] == "情熱ターン"
    s.p_points = 39
    assert not terminal.shop(s, shop, cards, [], 8, list)[0]
    s.add_card("情熱ターン")
    _, audit = terminal.rewards(s, ["飛躍", "情熱ターン+"], 8, "card", True)
    assert audit["farm_rule"] == "pool cap" and audit["best_index"] == 0


def test_only_free_retry():
    s = state()
    free = dict(currency="free", amount=0, display=final_retry.FREE)
    assert not final_retry._farm_payment_blocked(s, free)
    assert final_retry._farm_payment_blocked(s, dict(currency="ticket", amount=1))
    assert final_retry._farm_payment_blocked(s, dict(free, amount=1))


@pytest.mark.parametrize("mode,run_mode", [("reroll", "farm"), ("finish", "normal")])
def test_finish_records_memory_a_and_never_rerolls(monkeypatch, mode, run_mode):
    detail = View([
        El("text", (.2, .14, .4, .03), "獲得可能スキルカード"),
        El("text", (.2, .21, .3, .03), "好調2ターン"),
        El("text", (.2, .25, .3, .08), "情熱ターン"),
        El("text", (.2, .45, .3, .03), "アビリティ"),
        El("button", (.1, .9, .3, .06), "再生成", "secondary"),
        El("button", (.56, .9, .34, .06), "次へ", "primary"),
    ], ts=1)
    home = View([El("button", (.62, .82, .34, .08), "プロデュース", "primary"),
                 El("text", (.08, .94, .12, .03), "ホーム")], ts=2)
    async def capture(r, v, prefix, *, guard, bundle_out):
        assert prefix == "memory_a"
        bundle_out["main"] = v
        return v
    monkeypatch.setattr(memory_finish, "_capture_memory_bundle", capture)
    run = NS(scene=AsyncMock(return_value=home), step=AsyncMock(), tap=AsyncMock(), args={})
    outcome = asyncio.run(memory_finish.run_auto_memory(run, initial_view=detail, mode=mode, state=NS(run_mode=run_mode)))
    assert outcome["skipped_reroll"] == "mode=finish" and not outcome["rerolled"]
    assert outcome["produce_card"] == "情熱ターン"
    assert [c.args[0].text for c in run.tap.await_args_list] == ["次へ"]


def test_explicit_resume_conflict_precedes_observation_and_shop_restores_fields(tmp_path):
    previous = state(dry_run=False, acquired_cards=["飛躍"], pass_estimate=1.0)
    path = produce.runs_dir(tmp_path) / "test.json"
    path.write_text(json.dumps(previous.to_dict()))
    run = NS(args={"mode": "normal", "resume_campaign": "test"}, service=NS(cfg=NS(data=tmp_path)),
             scene=AsyncMock(side_effect=AssertionError("unexpected scene")))
    assert "conflicts with saved campaign" in asyncio.run(produce.produce_play(run))
    target = produce.ProduceState("shop")
    target._mode_args = {}
    campaign_state.attach_shop(tmp_path, target, ["test"])
    assert target.acquired_cards == ["飛躍"] and target.pass_estimate == 1.0
    assert target.run_mode == "farm" and target.farm_policy == previous.farm_policy


def test_scout_passes_farm_budget_to_planner_thread(monkeypatch):
    async def plan(run, view, trial, deals, guard):
        assert await asyncio.to_thread(terminal.terminal_effort, trial) == "turbofast"
        assert (await asyncio.to_thread(terminal._adaptive_budget, trial))[0] == deals
        farm.refresh(trial, {"passes": 6, "seeds_evaluated": 8})
        return {"screen": "week_schedule"}

    monkeypatch.setattr(terminal, "_grab_thumb", AsyncMock(return_value=None))
    monkeypatch.setattr(produce, "_scout_live_scene", plan)
    s = state()
    asyncio.run(terminal.scout(NS(), View([], ts=1), s, 8, produce.ProduceGuard()))
    assert s.pass_estimate == .75


def test_reward_shortcut_uses_the_matching_visible_tile_without_granting_it():
    s = state(pass_estimate=1.0)
    target = El("tile", (.54, .64, .18, .10), "情熱ターン", tile_class="card")
    view = View([
        El("text", (.25, .08, .50, .04), "スキルカード獲得"),
        El("tile", (.22, .64, .18, .10), "飛躍", tile_class="card"),
        target,
        El("button", (.32, .84, .36, .06), "受け取る", "dim"),
    ], ts=1)
    report = produce.scout_scene(view, s, deals=8)
    assert report["recommendation"]["action"] == "select_card"
    assert report["recommendation"]["pick"] == target.text
    assert report["planned_tap"]["point"] == list(target.centre)
    assert not s.acquired_cards



def test_effect_text_does_not_become_a_farm_offer():
    view = View([
        El("text", (.22, .45, .18, .10), "情熱ターン"),
        El("tile", (.22, .64, .18, .10), "情熱ターン後", tile_class="card"),
        El("tile", (.54, .64, .18, .10), "情熱ターン", tile_class="drink"),
    ], ts=1)
    assert not produce.parse_card_offers(view).candidates
