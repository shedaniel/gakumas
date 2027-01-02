"""Translate structured Produce recommendations into Rust account guard requests."""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from itertools import chain
from typing import TYPE_CHECKING

from gk.agent.produce_guard import GuardBlocked, _guard_items
from gk.agent.scene import El, View
from gk.exam import _rust

if TYPE_CHECKING:
    from gk.agent.produce import ProduceState

log = logging.getLogger(__name__)

_SETUP = {"setup_wizard", "scenario_select"}
_PICKERS = {"change_pick", "delete_pick", "upgrade_pick"}
_IN_PRODUCE = _PICKERS | {"week_schedule", "consult", "lesson_or_exam", "exam_ranking",
                          "card_pick", "drink_pick", "event_choice", "popup_reward"}
_NAVIGATION = {
    "setup_step", "setup_next", "switch_scenario", "toggle_legend_mode", "next_idol", "prev_idol",
    "next_setup_preset", "prev_setup_preset", "cancel_setup_picker", "dismiss_another_ver_modal",
    "open_rental_picker", "scroll_rental_picker", "refresh_rental_picker", "filter_rental_plan",
    "select_rental_card", "confirm_rental", "scroll_support_picker", "scroll_memory_picker",
}
_RECOVERY = {
    "enter_produce": "enter_produce", "recover_title_interruption": "recover_title",
    "return_to_title": "recover_title", "dismiss_login_bonus": "recover_title",
    "retry_comm_error": "retry_network", "reveal_landscape_mv_skip": "advance_dialogue",
}
_ACTIONS = {
    "card_pick": {
        "select_card": "select_offer", "pick": "select_offer", "confirm_card": "confirm_offer",
        "confirm_reroll": "confirm_free_reroll", "cancel_reroll": "cancel", "skip_card": "skip_offer",
    },
    "drink_pick": {
        "select_drink": "select_offer", "select_overflow_drink": "select_offer",
        "scroll_overflow_drinks": "select_offer",
        "select_pitem_slot": "select_offer", "open_drink_banner": "select_offer", "pick": "select_offer",
        "confirm_drink": "confirm_offer", "confirm_overflow": "confirm_offer", "confirm_pitem": "confirm_offer",
        "skip_drink": "skip_offer", "confirm_skip_drink": "skip_offer",
    },
    "consult": {
        "delete": "select_offer", "upgrade": "select_offer", "tap_customize": "select_offer",
        "tap_exchange": "select_offer", "confirm_exchange": "spend_p_points",
        "tap_customize_confirm": "spend_p_points", "confirm_customize": "spend_p_points",
        "ack_custom_receipt": "advance_reward", "exit": "exit_visit", "confirm_exit": "exit_visit",
    },
    "event_choice": {
        "preview_choice": "select_offer", "skip": "advance_dialogue",
        "fast_forward": "advance_dialogue", "advance": "advance_dialogue",
    },
    "week_schedule": {
        "confirm_selected": "confirm_schedule",
        **dict.fromkeys(("lesson", "class", "allowance", "consult", "special_guidance", "exam", "outing",
                         "rest", "oikomi"), "select_schedule"),
    },
    "popup_reward": {"dismiss_popup": "advance_reward", "start_victory_live": "advance_dialogue"},
    "exam_ranking": {"advance_exam_ranking": "advance_ranking", "keep_final": "advance_ranking"},
    "result": {"advance_result": "advance_result", "finish": "advance_result", "generate_memory": "finish_memory"},
    "setup_modal": {"receive_legend": "advance_reward", "confirm_delete_payment": "spend_p_points"},
    "lobby": _RECOVERY,
    "unknown": _RECOVERY,
}


def action_for(report: Mapping) -> str | None:
    """Use the same structured action for capability lookup and offline audit groups."""
    screen = report.get("screen")
    rec = report.get("recommendation")
    if not isinstance(rec, Mapping):
        return None
    if screen == "week_schedule":
        action = rec.get("kind", rec.get("action"))
    elif screen == "consult":
        action = (rec.get("best") or {}).get("kind", rec.get("action", rec.get("kind")))
    else:
        action = rec.get("action", "pick" if rec.get("pick") else "")
    return action if isinstance(action, str) else None


def capability_for(report: Mapping, state: ProduceState) -> dict | None:
    """Translate controller output only. A wait, unknown action or untagged modal has no authority."""
    action = action_for(report)
    if action is None:
        return None
    screen = report.get("screen")
    rec = report["recommendation"]
    if screen == "setup_modal" and action == "dismiss_setup_modal":
        return rec.get("capability")
    if screen == "event_choice" and action == "confirm_choice":
        index = rec.get("choice_index")
        if type(index) is int and index >= 0:
            return {"kind": "confirm_choice", "choice_index": index}
        return None
    if screen == "card_pick" and action == "reroll_offer":
        count = (report.get("parsed") or {}).get("rerolls_left", rec.get("prior_count"))
        return {"kind": "free_reroll", "prior_count": count}
    if (screen == "exam_ranking" and action == "retry_final") or (
        screen == "setup_modal" and action in ("retry_final", "confirm_final_ticket")
    ):
        payment = rec.get("payment")
        if payment is None:
            return {"kind": "free_retry"}
        if not isinstance(payment, Mapping):
            return None
        cur, amount = payment.get("currency"), payment.get("amount")
        if type(amount) is not int:
            return None
        if cur == "free" and amount == 0:
            return {"kind": "free_retry"}
        if cur in ("retry_allowance", "item-produce_continue-1") and amount == 1:
            return {"kind": "ticket_retry"}
        return None
    if screen in _PICKERS:
        if not action and rec.get(screen.removesuffix("_pick")):
            return {"kind": "select_offer"}
        if action.startswith("select_") or action == "upgrade" or (screen == "change_pick" and not action):
            return {"kind": "select_offer"}
        if action.startswith("confirm_") or action == "preview_upgrade":
            return {"kind": "confirm_offer"}
        if action == "pay_upgrade":
            return {"kind": "spend_p_points"}
    if screen == "consult" and action.startswith(("buy_", "select_custom_")):
        return {"kind": "select_offer"}
    if (screen in _PICKERS or screen == "consult") and action.startswith("cancel_"):
        return {"kind": "cancel"}
    if screen in _SETUP:
        if action in _NAVIGATION:
            return {"kind": "navigate_setup"}
        kind = {"write_slot20": "edit_preset20", "start_produce": "start_produce"}.get(action)
    else:
        kind = _ACTIONS.get(screen, {}).get(action)
    return {"kind": kind} if kind else None


def lease_for(state: ProduceState | None, screen: str) -> str:
    """Transient screens inherit the most recent substantive scene across campaign segments."""
    if screen in ("unknown", "setup_modal") and state is not None:
        screen = next((s for row in chain(reversed(state.history), reversed(state.prior_history))
                       if (s := row.get("screen")) and s not in ("unknown", "setup_modal")), "")
    if screen == "lobby":
        return "none"
    if screen in _SETUP:
        return "setup"
    if screen == "result" or (state is not None and state.post_produce):
        return "post_produce"
    return "in_produce" if screen in _IN_PRODUCE else "none"


def _layout_target(view: View, kind: str | None, label: str, point, drag_to) -> dict | None:
    """Re-run the same detectors on the guarded frame. Never use a plan as geometry."""
    if view.dialog:
        return None
    end = None
    if kind == "navigate_setup":
        from gk.agent import produce

        if label == "フレンドリスト" and drag_to:
            swipe = produce._rental_list_swipe(view, up=drag_to[1] > point[1])
            if not swipe:
                return None
            start, end = swipe
        elif label in ("前のアイドル", "次のアイドル"):
            start = produce._step1_idol_carousel_point(view, prev=label == "前のアイドル")
        elif label == "リスト更新":
            start = produce._rental_refresh_point(view)
        elif label.endswith("適正") and (control := produce._find_rental_plan_filter_el(view)):
            label, start = control.text, control.centre
        else:
            return None
    elif kind == "select_offer":
        from gk.agent import produce

        if label == "手持ちのドリンク" and drag_to:
            swipe = produce._overflow_list_swipe(view, up=drag_to[1] > point[1])
            if not swipe:
                return None
            start, end = swipe
        elif not drag_to and any(
            tok in produce._clean(e.text)
            for e in view.elements
            for tok in ("Pドリンク所持上限", "保持しておくドリンク", "手持ちのドリンク")
        ):
            dp = produce.parse_drink_offers(view)
            if not dp.is_overflow:
                return None
            produce._bind_overflow_rows(view, dp)
            produce._resolve_overflow_names(dp.overflow_rows)
            want = produce._clean(label)
            matches = [
                r for r in dp.overflow_rows
                if r.text
                and r.drink_name
                and produce._clean(r.drink_name) == want
                and abs(r.point[0] - point[0]) <= 1e-4
                and abs(r.point[1] - point[1]) <= 1e-4
            ]
            if len(matches) != 1:
                return None
            start = matches[0].point
        else:
            return None
    elif kind == "finish_memory" and label == "自動撮影":
        from gk.agent import memory_finish

        cells = [(e, pt) for e, pt in memory_finish.find_photo_cells(view)
                 if e.text == label and e.state not in ("disabled", "dim") and pt == tuple(point)]
        if len(cells) != 1:
            return None
        start = cells[0][1]
    elif kind == "finish_memory" and label in ("<", ">") and not drag_to:
        from gk.agent import memory_finish

        if not memory_finish.has_reroll_comparison(view):
            return None
        anchor = memory_finish._reroll_carousel_anchor(view)
        if anchor is None:
            return None
        arrow = memory_finish._carousel_arrow_target(view, anchor, "before" if label == "<" else "after")
        start = arrow.centre
    else:
        return None
    return {"label": label, "point": start, "drag_to": end} if start else None


def authorize(view: View, el: El, point, drag_to, capability, lease) -> dict:
    """Both gates receive the same Challenge-sanitized view and standard OCR sanitizers."""
    gate = getattr(_rust.load(), "guard_authorize_tap", None)
    if gate is None:
        log.warning("AccountGuard unavailable in loaded gk-py")
        return {"allowed": False, "deny": "unavailable", "reason": "missing guard_authorize_tap"}
    request = {"capability": capability, "lease": lease,
               "target": {"label": el.text, "point": point, "drag_to": drag_to}}
    kind = (capability or {}).get("kind")
    layout = _layout_target(view, kind, el.text, point, drag_to)
    catalog = _rust.library() if kind == "advance_reward" else None
    return gate(_guard_items(view), json.dumps(request, ensure_ascii=False, allow_nan=False),
                catalog, json.dumps(layout, allow_nan=False) if layout else None)


def check(view: View, el: El, point, drag_to, capability, lease, audit_log: list, audit: dict) -> dict:
    """Attach the decision to a copy. Retry reservations rely on the original immutable receipt."""
    mode = os.getenv("GK_ACCOUNT_GUARD", "shadow")
    decision = authorize(view, el, point, drag_to, capability, lease)
    entry = dict(audit, account_guard=dict(decision, mode=mode, capability=capability, lease=lease))
    if audit_log and audit_log[-1] is audit:
        audit_log[-1] = entry
    else:
        audit_log.append(entry)
    if not decision["allowed"] and (mode != "shadow" or decision["deny"] == "account_danger"):
        category = decision["deny"]
        entry.update(decision="block", category=category, block_reason=decision["reason"])
        raise GuardBlocked(decision["reason"], category=category, label=el.text, audit=entry)
    return entry
