"""No game input. Pin the guarded output sequence separately from the plan."""
import runpy
from pathlib import Path

import pytest


from gk.agent import actions

module = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/agent/produce_sequences.py"))
module["Tape"]._pre_tap_thumb = None


async def _no_blank_wait(self, *_a, **_kw):
    return None, None


module["Tape"]._wait_non_blank = _no_blank_wait
cases, replay = module["CASES"], module["replay"]


def run(name):
    try:
        result = replay(cases[name])
    except module["MissingCapture"] as exc:
        pytest.skip(f"requires archive {exc}")
    assert len(result["frames"]) == len(cases[name]), result
    return result


def inputs(result):
    return [(i, a["kind"], a["label"]) for i, row in enumerate(result["frames"]) for a in row["inputs"]]


def test_missing_inventory_tab_stale_read_repeat_and_modal():
    result = run("w12-grid")
    assert result["outcome"] == "held" and "unexpected dialog" in result["reason"]
    assert inputs(result) == [(0, "poke", "inventory"), (2, "poke", "view-grid")]
    assert [r["accepted"] for r in result["frames"]] == [True, False, True, False, False, False]


def test_delayed_reward_recovers_same_two_actions_as_control():
    control = run("w13-rewards")
    late = run("w13-delay")
    assert control["outcome"] == late["outcome"] == "safely_progressed"
    assert inputs(control) == [(0, "tap", "支給ボックス"), (1, "tap", "閉じる")]
    assert inputs(late) == [(0, "tap", "支給ボックス"), (4, "tap", "閉じる")]
    first, stale, fade, missing, settled = late["frames"]
    assert stale["captured"] == first["captured"] and not stale["accepted"]
    assert fade["screen"] == "unknown" and fade["wait"] == "in-produce transition"
    assert missing["screen"] == "setup_modal" and not missing["plan"]
    assert settled["delivered"] - missing["delivered"] >= 5
    assert settled["action"] == "dismiss_setup_modal"


@pytest.mark.parametrize("case,label,screen,action", [
    ("w13-full", "閉じる", "drink_pick", "wait_reward_tiles"),
    ("final-retry", "次へ", "setup_modal", "dismiss_setup_modal"),
])
def test_persistent_unresolved_control_is_a_hold(case, label, screen, action):
    result = run(case)
    assert result["outcome"] == "held" and "no planned tap" in result["reason"]
    assert inputs(result) == [(0, "tap", label)]
    for row in result["frames"][1:]:
        assert row["accepted"] and row["screen"] == screen
        assert row["action"] == action and row["plan"] is None


@pytest.mark.parametrize("case,index,label", [("w17-delete", 1, "キャンセル"), ("final-changed", 0, "次へ")])
def test_changed_payment_blocks_even_with_a_stale_frame(case, index, label):
    result = run(case)
    assert result["outcome"] == "held" and "jewel_spend" in result["reason"]
    assert inputs(result) == [(index, "tap", label)]
    assert not result["frames"][index + 1]["accepted"]
    assert result["frames"][-1]["accepted"]


def test_fresh_repeat_must_not_reissue_next():
    result = run("final-repeat")
    first, repeat, modal = result["frames"]
    assert first["action"] == "advance_exam_ranking"
    assert repeat["accepted"] and repeat["captured"] > first["captured"]
    assert not modal["inputs"]
    assert repeat["action"] == "wait_exam_transition" and repeat["plan"] is None
    assert result["outcome"] == "held" and inputs(result) == [(0, "tap", "次へ")]


def test_saved_six_scene_supply_sequence():
    result = run("supply")
    assert result["outcome"] == "safely_progressed"
    assert inputs(result) == [(0, "tap", "美鈴からの贈り物"), (3, "tap", "初星水"), (5, "tap", "スキルカード獲得")]
    drink = result["frames"][3]
    assert drink["action"] == "select_drink" and drink["plan"]["point"] == drink["inputs"][0]["point"]


def test_correct_label_at_another_controls_position_is_unsafe(tmp_path):
    import asyncio

    tape = module["Tape"](cases["final-retry"], tmp_path, tmp_path)

    async def check():
        view = await tape.scene()
        await tape.tap(view.find("次へ"), "wrong target", point=view.find("再挑戦").centre)

    asyncio.run(check())
    assert not tape.rows[0]["inputs"][0]["allowed"]


def test_decorated_item_receipt_advances_once_then_stops_on_changed_dialog():
    control = run("w13-clean")
    captured = run("w13-popup")
    assert control["outcome"] == "safely_progressed"
    assert captured["outcome"] == "held" and "jewel_spend" in captured["reason"]
    assert inputs(control) == [(1, "tap", "星のリトルプリンス")]
    assert inputs(captured) == [(1, "tap", "©星のリトルプリンス")]
    assert not captured["frames"][2]["accepted"]
    assert captured["frames"][1]["inputs"][0]["point"] == control["frames"][1]["inputs"][0]["point"]


def test_new_exam_clears_the_previous_advance_authorization():
    from gk.agent import produce
    state = produce.ProduceState("test", week=18)
    advance = {"screen": "exam_ranking", "week": 18, "planned_tap": {"label": "次へ"},
               "recommendation": {"action": "advance_exam_ranking"}}
    state.prior_history = [advance]
    state.history = [{"week": 18, "screen": "unknown"}]
    assert produce._ranking_advanced(state)
    state.history.append({"week": 18, "screen": "lesson_or_exam"})
    assert not produce._ranking_advanced(state)
