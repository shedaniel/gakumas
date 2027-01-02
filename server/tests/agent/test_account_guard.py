"""Offline contract, dispatch and raw-input ratchet tests for Wave 75C."""
import ast
import asyncio
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gk.agent import account_guard as ag, produce
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El, View

AGENT = Path(produce.__file__).parent


@pytest.mark.parametrize("screens,actions,expected", [
    ("card_pick", "select_card pick", "select_offer"),
    ("card_pick", "confirm_card", "confirm_offer"),
    ("card_pick", "skip_card", "skip_offer"),
    ("card_pick", "confirm_reroll", "confirm_free_reroll"),
    ("card_pick", "cancel_reroll", "cancel"),
    ("drink_pick", "select_drink select_overflow_drink scroll_overflow_drinks select_pitem_slot open_drink_banner pick", "select_offer"),
    ("drink_pick", "confirm_drink confirm_overflow confirm_pitem", "confirm_offer"),
    ("drink_pick", "skip_drink confirm_skip_drink", "skip_offer"),
    ("change_pick delete_pick upgrade_pick", "select_change select_delete select_upgrade upgrade", "select_offer"),
    ("change_pick delete_pick upgrade_pick", "confirm_change confirm_delete confirm_upgrade preview_upgrade", "confirm_offer"),
    ("change_pick delete_pick upgrade_pick", "pay_upgrade", "spend_p_points"),
    ("change_pick delete_pick upgrade_pick consult", "cancel_delete cancel_upgrade cancel_change", "cancel"),
    ("consult", "buy_card buy_drink delete upgrade tap_customize select_custom_option select_custom_card tap_exchange", "select_offer"),
    ("consult", "confirm_exchange tap_customize_confirm confirm_customize", "spend_p_points"),
    ("consult", "ack_custom_receipt", "advance_reward"),
    ("consult", "exit confirm_exit", "exit_visit"),
    ("event_choice", "preview_choice", "select_offer"),
    ("event_choice", "skip fast_forward advance", "advance_dialogue"),
    ("week_schedule", "confirm_selected", "confirm_schedule"),
    ("week_schedule", "lesson class allowance consult special_guidance exam outing rest oikomi", "select_schedule"),
    ("popup_reward", "dismiss_popup", "advance_reward"),
    ("popup_reward", "start_victory_live", "advance_dialogue"),
    ("exam_ranking", "advance_exam_ranking keep_final", "advance_ranking"),
    ("exam_ranking setup_modal", "retry_final", "free_retry"),
    ("result", "advance_result finish", "advance_result"),
    ("result", "generate_memory", "finish_memory"),
    ("setup_modal", "receive_legend", "advance_reward"),
    ("setup_modal", "confirm_delete_payment", "spend_p_points"),
    ("setup_modal", "confirm_final_ticket", "free_retry"),
    ("setup_wizard scenario_select", "setup_next setup_step switch_scenario toggle_legend_mode next_idol prev_idol "
     "next_setup_preset prev_setup_preset cancel_setup_picker dismiss_another_ver_modal open_rental_picker "
     "scroll_rental_picker refresh_rental_picker filter_rental_plan select_rental_card confirm_rental "
     "scroll_support_picker scroll_memory_picker", "navigate_setup"),
    ("setup_wizard scenario_select", "write_slot20", "edit_preset20"),
    ("setup_wizard scenario_select", "start_produce", "start_produce"),
    ("lobby unknown", "enter_produce", "enter_produce"),
    ("lobby unknown", "recover_title_interruption return_to_title dismiss_login_bonus", "recover_title"),
    ("lobby unknown", "retry_comm_error", "retry_network"),
    ("lobby unknown", "reveal_landscape_mv_skip", "advance_dialogue"),
])
def test_capability_table(screens, actions, expected):
    state = produce.ProduceState(run_id="table")
    for screen in screens.split():
        for action in actions.split():
            rec = {"action": action, "reason": "verified free final retry on 再挑戦確認"}
            report = {"screen": screen, "recommendation": rec}
            assert ag.capability_for(report, state) == {"kind": expected}, (screen, action)
            if screen == "consult":
                report["recommendation"] = {"best": {"kind": action}}
            if screen == "week_schedule":
                report["recommendation"] = {"kind": action, "action": {"name": "nested"}}
            cap = ag.capability_for(report, state)
            assert cap == {"kind": expected}
            # Exercise every serde spelling through the real extension.
            assert not ag.authorize(View([], 1), control(), (0.4, 0.4), None, cap, "none")["allowed"]


def test_structured_recommendations_and_no_authority_from_prose():
    state = produce.ProduceState(run_id="table")

    def cap(screen, **rec):
        return ag.capability_for({"screen": screen, "recommendation": rec, "parsed": {"rerolls_left": 3}}, state)

    assert cap("event_choice", action="confirm_choice") is None
    assert cap("event_choice", action="confirm_choice", choice_index=0) == {"kind": "confirm_choice", "choice_index": 0}
    assert cap("change_pick", action="") == {"kind": "select_offer"}
    assert cap("upgrade_pick", upgrade="chosen") == {"kind": "select_offer"}
    assert cap("delete_pick", delete="chosen") == {"kind": "select_offer"}
    assert cap("card_pick", pick="chosen") == {"kind": "select_offer"}
    assert cap("card_pick", action="reroll_offer") == {"kind": "free_reroll", "prior_count": 3}
    assert cap("card_pick", action="wait", reason="confirm_card") is None
    assert cap("lobby", action="confirm_card", capability={"kind": "enter_produce"}) is None
    assert cap("setup_modal", action="dismiss_setup_modal", modal="レンタル可能", reason="navigate_setup") is None
    assert cap("setup_modal", action="dismiss_setup_modal", capability={"kind": "cancel"}) == {"kind": "cancel"}
    # Final retry capability strictly separates free_retry from ticket_retry and denies jewel/invalid payments.
    assert cap("exam_ranking", action="retry_final", payment={"currency": "free", "amount": 0}) == {"kind": "free_retry"}
    assert cap("exam_ranking", action="retry_final", payment={"currency": "retry_allowance", "amount": 1, "display": "あと3回"}) == {"kind": "ticket_retry"}
    assert cap("setup_modal", action="confirm_final_ticket", payment={"currency": "item-produce_continue-1", "amount": 1}) == {"kind": "ticket_retry"}
    assert cap("setup_modal", action="confirm_final_ticket", payment={"currency": "free", "amount": 0}) == {"kind": "free_retry"}
    assert cap("exam_ranking", action="retry_final", payment={"currency": "jewel", "amount": 50}) is None
    assert cap("setup_modal", action="confirm_final_ticket", payment={"currency": "item-produce_continue-1", "amount": 2}) is None
    # Python bool (`False == 0`, `True == 1`) MUST NOT pass `amount` validation.
    assert cap("exam_ranking", action="retry_final", payment={"currency": "free", "amount": False}) is None
    assert cap("exam_ranking", action="retry_final", payment={"currency": "retry_allowance", "amount": True}) is None
    assert cap("setup_modal", action="confirm_final_ticket", payment={"currency": "item-produce_continue-1", "amount": True}) is None
    assert "retry_final" not in ag._ACTIONS["exam_ranking"]
    assert "retry_final" not in ag._ACTIONS["setup_modal"]
    assert "confirm_final_ticket" not in ag._ACTIONS["setup_modal"]


def test_transient_lease_across_campaign_segments():
    st = produce.ProduceState(run_id="history")
    assert ag.lease_for(None, "unknown") == "none"
    assert ag.lease_for(st, "setup_modal") == "none"
    st.prior_history = [{"screen": "setup_wizard"}, {"screen": "unknown"}]
    st.history = [{"screen": "setup_modal"}]
    assert ag.lease_for(st, "unknown") == "setup"
    st.history += [{"screen": "consult"}, {"screen": "setup_modal"}, {"screen": "unknown"}]
    assert ag.lease_for(st, "setup_modal") == "in_produce"
    assert ag.lease_for(st, "exam_ranking") == "in_produce"
    st.history += [{"screen": "exam_ranking"}]
    assert ag.lease_for(st, "setup_modal") == "in_produce"
    assert ag.lease_for(st, "result") == "post_produce"
    st.post_produce = True
    assert ag.lease_for(st, "exam_ranking") == "post_produce"
    assert ag.lease_for(st, "popup_reward") == "post_produce"
    assert ag.lease_for(st, "lobby") == "none"


def control(label="受け取る"):
    return El("button", (0.2, 0.6, 0.4, 0.1), label, "primary")


@pytest.mark.parametrize("cue", ["ジュエルを消費", "¥1,200", "AP回復"])
def test_account_danger_precedes_lease_and_target(cue):
    d = ag.authorize(View([control(cue)], 1), control(), (0.1, 0.1), None, None, "none")
    assert d["deny"] == "account_danger" and d["danger"]["dangerous"]


def test_home_ignores_claimed_lease_and_target_must_bind():
    el = control("プロデュース")
    view = View([el, *(El("text", (0, 0, 0.1, 0.1), t) for t in ("ホーム", "コミュ", "アイドル"))], 1)
    assert ag.authorize(view, el, el.centre, None, {"kind": "select_offer"}, "in_produce")["deny"] == "lease"
    assert ag.authorize(view, el, el.centre, None, {"kind": "enter_produce"}, "in_produce")["allowed"]
    assert ag.authorize(view, el, (0.9, 0.9), None, {"kind": "enter_produce"}, "none")["deny"] == "target"
    assert ag.authorize(view, control(), el.centre, None, {"kind": "enter_produce"}, "none")["deny"] == "target"


@pytest.mark.parametrize("mode,blocked", [(None, False), ("shadow", False), ("enforce", True)])
def test_wrong_confirm_label_audited_before_dispatch(monkeypatch, mode, blocked):
    if mode:
        monkeypatch.setenv("GK_ACCOUNT_GUARD", mode)
    else:
        monkeypatch.delenv("GK_ACCOUNT_GUARD", raising=False)
    r = SimpleNamespace(step=AsyncMock(), tap=AsyncMock())
    guard = ProduceGuard()
    el = control("Pドリンク獲得時、ダンス上昇")
    call = produce.guarded_tap(r, guard, View([el], 1), el, "confirm_card",
                               capability={"kind": "confirm_offer"}, lease="in_produce")
    if blocked:
        with pytest.raises(GuardBlocked, match="capability"):
            asyncio.run(call)
    else:
        asyncio.run(call)
    assert r.tap.await_count == int(not blocked)
    assert guard.blocked_count == int(blocked)
    assert guard.audit_log[-1]["account_guard"]["deny"] == "capability"


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_both_guards_and_missing_symbol(monkeypatch, mode, caplog):
    monkeypatch.setenv("GK_ACCOUNT_GUARD", mode)
    r = SimpleNamespace(step=AsyncMock(), tap=AsyncMock())
    guard = ProduceGuard()
    el = control()
    view = View([el], 1)
    def run():
        return asyncio.run(produce.guarded_tap(r, guard, view, el, "irrelevant",
                           capability={"kind": "confirm_offer"}, lease="in_produce"))
    assert run()["account_guard"]["allowed"]
    view.elements.append(control("ジュエルを消費"))
    with pytest.raises(GuardBlocked):
        run()
    assert "account_guard" not in guard.audit_log[-1]  # Legacy guard stops first.
    view.elements.pop()
    monkeypatch.delattr(ag._rust.load(), "guard_authorize_tap")
    if mode == "shadow":
        assert run()["account_guard"]["deny"] == "unavailable"
    else:
        with pytest.raises(GuardBlocked, match="unavailable"):
            run()
    assert "AccountGuard unavailable" in caplog.text
    assert r.tap.await_count == (2 if mode == "shadow" else 1)


def test_shadow_blocks_account_danger_even_after_legacy_approval(monkeypatch):
    monkeypatch.setenv("GK_ACCOUNT_GUARD", "shadow")
    r = SimpleNamespace(step=AsyncMock(), tap=AsyncMock())
    guard = ProduceGuard()
    el = control("キャンセル")
    view = View([el, El("text", (0, 0, 0.1, 0.1), "ジュエルを消費")], 1)
    with pytest.raises(GuardBlocked, match="account_danger"):
        asyncio.run(produce.guarded_tap(r, guard, view, el, "cancel", allow_cancel=True,
                                       capability={"kind": "cancel"}, lease="in_produce", point=(0.1, 0.1)))
    r.tap.assert_not_awaited()
    asyncio.run(produce.guarded_tap(r, guard, view, el, "cancel", allow_cancel=True,
                                   capability={"kind": "cancel"}, lease="in_produce"))
    r.tap.assert_awaited_once()


def test_receipt_is_immutable():
    el = control()
    original = {"decision": "allow"}
    log = [original]
    ag.check(View([el], 1), el, el.centre, None, {"kind": "confirm_offer"}, "in_produce", log, original)
    assert original == {"decision": "allow"}
    assert len(log) == 1 and log[0]["account_guard"]["allowed"]


# Existing controller and out-of-scope procedures, by function. No whole-file exemptions.
_RAW_TAPS = {
    "memory_finish.py": {"_guarded_tap": 2, "_run_reroll": 3, "run_auto_memory": 2},
    "slot20.py": {"tap": 1, "_cancel_picker": 1},
    "ap_drink.py": {"_return_to_idle_home": 1, "restore_ap_with_drinks": 3},
    "road.py": {"tap_battle_skip": 1, "pick_choice": 4, "use_drink": 4, "read_piles": 4,
                "_confirm_selection": 1, "start_stage": 1, "open_idol": 16, "form_deck": 3,
                "confirm_retry": 2, "road_top": 4, "retire_battle": 2, "_try_page": 1,
                "play_battle": 1, "close_main_only": 1, "close_events_popup": 1, "select_stage": 1,
                "road_clear": 10, "road_scout": 6, "_wait_ready": 3, "read_setup_events": 1},
    "produce.py": {"guarded_tap": 2, "produce_abandon": 8},
    "actions.py": {"tap_button": 1, "collect_work": 2},
    "contest.py": {"fight": 2, "_dismiss_contest_overlay": 4, "open_contest": 3, "battle": 6},
    "friends.py": {"_ensure_id_search_screen": 2, "_close_safe_dialog": 2, "_dismiss_notices_dialog": 1,
                   "_open_friend_menu": 1, "follow_friends": 6},
    "inventory.py": {"tap": 1},
    "memories.py": {"commit": 1, "start_battle": 4, "reset_setup": 2, "open_all": 1, "open_setup": 3},
    "zukan.py": {"open_zukan": 2, "read_more": 1, "tap_text": 1},
}


def test_raw_tap_ratchet_and_explicit_modal_tags():
    sites = {}
    tags = 0
    for path in AGENT.rglob("*.py"):
        source = path.read_text()
        if "tap" not in source and "dismiss_setup_modal" not in source:
            continue
        tree = ast.parse(source)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        counts = Counter()
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                fields = {getattr(k, "value", None): v for k, v in zip(node.keys, node.values)}
                if (getattr(fields.get("action"), "value", None) == "dismiss_setup_modal"
                        and isinstance(parents[node], ast.Assign)
                        and isinstance(parents[node].targets[0], ast.Subscript)):
                    assert "capability" in fields, (path, node.lineno)
                    tags += 1
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "tap":
                continue
            receiver = node.func.value
            if not ((isinstance(receiver, ast.Name) and receiver.id == "r")
                    or (isinstance(receiver, ast.Attribute) and receiver.attr == "r")):
                continue
            while node in parents and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node = parents[node]
            counts[getattr(node, "name", "<module>")] += 1
        if counts:
            sites[str(path.relative_to(AGENT))] = dict(counts)
    assert tags >= 5
    assert sites == _RAW_TAPS


def test_identical_sanitized_input_for_both_gates(monkeypatch):
    """Capture the actual binding arguments, including the normalization of a challenge badge."""
    monkeypatch.setenv("GK_ACCOUNT_GUARD", "enforce")
    el = control("次へ")
    raw = View([el, control("¥30")], 1)
    cleaned = View([el, El("text", (0, 0, 0.1, 0.1), "↑30")], 1)
    seen = {}
    native = ag._rust.load()
    monkeypatch.setattr(produce.slot20, "sanitize_challenge_badge_view", lambda v: cleaned if v is raw else v)

    def capture(name):
        gate = getattr(native, name)

        def record(items, *args):
            seen[name] = items
            return gate(items, *args)

        monkeypatch.setattr(native, name, record)

    capture("guard_check_tap")
    capture("guard_authorize_tap")
    r = SimpleNamespace(step=AsyncMock(), tap=AsyncMock())
    asyncio.run(produce.guarded_tap(r, ProduceGuard(), raw, el, "advance",
                                   capability={"kind": "navigate_setup"}, lease="setup", dry_run=True))
    assert seen["guard_check_tap"] == seen["guard_authorize_tap"]
    assert seen["guard_check_tap"][1][0] == "↑30"
    r.tap.assert_not_awaited()
