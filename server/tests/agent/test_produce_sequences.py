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


def test_wave73h_ranking_advanced_clears_on_interruption_and_resume():
    """Title interruption (e.g. 05:00 JST daily reset) or lobby/resume screens clear stale exam_ranking advance."""
    from gk.agent import produce

    advance = {
        "screen": "exam_ranking",
        "week": 10,
        "planned_tap": {"label": "次へ", "point": [0.5, 0.8854]},
        "recommendation": {"action": "advance_exam_ranking", "failed": False},
    }

    # 1. Intervening `recover_title_interruption` (screen == "unknown") clears advance.
    st_title = produce.ProduceState("wave73h-title", week=10)
    st_title.history = [
        advance,
        {"screen": "exam_ranking", "week": 10, "planned_tap": None,
         "recommendation": {"action": "wait_exam_transition"}},
        {"screen": "unknown", "week": 10, "planned_tap": {"label": "×タイトルへ"},
         "recommendation": {"action": "recover_title_interruption"}},
        {"screen": "unknown", "week": 10, "planned_tap": None},
    ]
    assert not produce._ranking_advanced(st_title)

    # 2. Intervening `lobby` or `setup_modal` (プロデュース再開) clears advance in both history and prior_history.
    for screen, extra in (
        ("lobby", {"recommendation": {"action": "enter_produce"}, "planned_tap": {"label": "プロデュース中"}}),
        ("setup_modal", {"recommendation": {"action": "dismiss_setup_modal", "modal": "プロデュース再開"},
                         "planned_tap": {"label": "再開する"}}),
    ):
        st_hist = produce.ProduceState("wave73h-hist", week=10)
        st_hist.history = [advance, {"screen": screen, "week": 10, **extra}, {"screen": "unknown", "week": 10}]
        assert not produce._ranking_advanced(st_hist)

        st_prior = produce.ProduceState("wave73h-prior", week=10)
        st_prior.prior_history = [advance, {"screen": screen, "week": 10, **extra},
                                  {"screen": "exam_ranking", "week": 10, "planned_tap": None}]
        assert not produce._ranking_advanced(st_prior)


def test_wave73h_ranking_advanced_fail_closed_on_lingering_frames():
    """Lingering exam_ranking or plain unknown loading frames still block a duplicate Next tap."""
    from gk.agent import produce

    for action in ("advance_exam_ranking", "keep_final"):
        st = produce.ProduceState("wave73h-linger", week=10)
        st.prior_history = [{
            "screen": "exam_ranking",
            "week": 10,
            "planned_tap": {"label": "次へ", "point": [0.5, 0.8854]},
            "recommendation": {"action": action},
        }]
        st.history = [
            {"screen": "exam_ranking", "week": 10, "planned_tap": None,
             "recommendation": {"action": "wait_exam_transition"}},
            {"screen": "unknown", "week": 10, "planned_tap": None, "wait_kind": "loading/transition"},
        ]
        assert produce._ranking_advanced(st)

    # Unrelated exam_ranking tap (not advance_exam_ranking / keep_final) does not mark advanced.
    st_other = produce.ProduceState("wave73h-other", week=10)
    st_other.history = [{
        "screen": "exam_ranking",
        "week": 10,
        "planned_tap": {"label": "再挑戦"},
        "recommendation": {"action": "retry_final"},
    }]
    assert not produce._ranking_advanced(st_other)

    # Different week does not carry over.
    st_week = produce.ProduceState("wave73h-week", week=18)
    st_week.prior_history = [{
        "screen": "exam_ranking",
        "week": 10,
        "planned_tap": {"label": "次へ"},
        "recommendation": {"action": "advance_exam_ranking"},
    }]
    assert not produce._ranking_advanced(st_week)


def test_wave73h_paused33_daily_reset_resume_replay(tmp_path):
    """Saved-frame replay of Speedrun Idol #5 W10 exam_ranking after 05:00 JST daily-reset recovery."""
    import asyncio
    from types import SimpleNamespace
    from gk.agent import produce
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import View

    # Exact daily-reset recovery history from 20261230-200747-初-legend-十王星南_赤裸々_.jsonl (steps 1..15)
    prior_history = [
        {"step": 1, "screen": "exam_ranking", "week": 10,
         "recommendation": {"action": "advance_exam_ranking", "failed": False},
         "planned_tap": {"label": "次へ", "point": [0.5, 0.8854]}},
        {"step": 2, "screen": "exam_ranking", "week": 10,
         "recommendation": {"action": "wait_exam_transition", "reason": "already advanced this exam ranking"},
         "planned_tap": None},
        {"step": 3, "screen": "unknown", "week": 10, "recommendation": None, "planned_tap": None},
        {"step": 4, "screen": "unknown", "week": 10,
         "recommendation": {"action": "recover_title_interruption", "reason": "return to Home after interruption"},
         "planned_tap": {"label": "×タイトルへ", "point": [0.5, 0.90625]}},
        {"step": 5, "screen": "lobby", "week": 10,
         "recommendation": {"action": "enter_produce"},
         "planned_tap": {"label": "プロデュース中", "point": [0.4491, 0.7677]}},
        {"step": 6, "screen": "lobby", "week": 10,
         "recommendation": {"action": "wait_start"}, "planned_tap": None},
        {"step": 7, "screen": "setup_modal", "week": 10,
         "recommendation": {"action": "dismiss_setup_modal", "modal": "プロデュース再開"},
         "planned_tap": {"label": "再開する", "point": [0.69815, 0.90625]}},
        {"step": 8, "screen": "unknown", "week": 10, "recommendation": None, "planned_tap": None,
         "wait_kind": "loading/transition"},
        {"step": 15, "screen": "exam_ranking", "week": 10,
         "recommendation": {"action": "wait_exam_transition", "reason": "already advanced this exam ranking"},
         "planned_tap": None},
    ]

    # Exact layout from /tmp/speedrun_paused33_scene.json (W10 Midterm 2nd place, primary 次へ OCR'd as "7",
    # daily-reset free retry badge on left).
    payload = {
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.037, 0.2052, 0.2037, 0.1104], "text": "1st", "state": "dim"},
            {"kind": "button", "box": [0.2407, 0.2052, 0.7222, 0.1104], "text": "23,842pt 有村麻央", "state": "dim"},
            {"kind": "button", "box": [0.037, 0.3177, 0.9259, 0.1052], "text": "2nd 十王星南 19,264pt ログ", "state": "dim"},
            {"kind": "button", "box": [0.037, 0.425, 0.9259, 0.1094], "text": "3rd 姫崎 莉波 15,506Pt", "state": "dim"},
            {"kind": "button", "box": [0.037, 0.5427, 0.9259, 0.1042], "text": "赤羽カオリ 4th 8,356Pt", "state": "dim"},
            {"kind": "button", "box": [0.037, 0.6469, 0.2056, 0.1125], "text": "5th", "state": "dim"},
            {"kind": "button", "box": [0.2426, 0.6469, 0.7204, 0.1125], "text": "前原まりな 6,483Pt", "state": "dim"},
            {"kind": "button", "box": [0.0278, 0.8625, 0.2556, 0.0437], "text": "再挑戦", "state": "secondary"},
            {"kind": "text", "box": [0.0278, 0.8375, 0.2296, 0.025], "text": "本日あと1回無料"},
            {"kind": "button", "box": [0.3222, 0.8542, 0.3556, 0.0625], "text": "7", "state": "primary"},
        ],
    }

    view = View.parse(payload)
    guard = ProduceGuard()
    state = produce.ProduceState("wave73h-replay", week=10, stamina=22, max_stamina=31, p_points=150)
    state.prior_history = prior_history
    dummy_run = SimpleNamespace(data_dir=tmp_path)

    report = asyncio.run(produce._scout_live_scene(dummy_run, view, state, None, guard))
    assert report["screen"] == "exam_ranking"
    assert report["recommendation"]["action"] == "advance_exam_ranking"
    assert report["planned_tap"] is not None
    tap = report["planned_tap"]
    assert tap["point"] == [0.5, 0.88545]
    assert guard.check_tap(view, tap["label"], tap["reason"])["decision"] == "allow"

    # Negative check: once the resumed exam_ranking DOES advance, an immediate lingering frame still waits.
    state.history.append({
        "step": 16,
        "screen": "exam_ranking",
        "week": 10,
        "recommendation": report["recommendation"],
        "planned_tap": tap,
    })
    lingering = asyncio.run(produce._scout_live_scene(dummy_run, view, state, None, guard))
    assert lingering["screen"] == "exam_ranking"
    assert lingering["planned_tap"] is None
    assert lingering["recommendation"]["action"] == "wait_exam_transition"
