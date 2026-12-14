"""Bind a shop upgrade to the named offer through tile, preview and payment."""
from __future__ import annotations

import re

from gk.agent.scene import norm
from gk.agent.shop_cancel import cancel_button
from gk.exam import produce_master, resolve


def debit_prompt(view):
    return [e for e in view.elements if norm(e.text) == "Pポイントを使用してスキルカードを強化しますか?"]


def plan(view, state, picker, result):
    req = state.consult_upgrade_request
    target = req["target"] if req else None
    result["planned_tap"] = None
    result["recommendation"] = {"action": "wait_upgrade", "target": target}
    if not target or target not in state.deck or "upgrade" in state.consult_skip_actions:
        return
    phase = req.get("phase", "tile")
    if not 0 < view.ts - req["ts"] <= 30:
        return

    def cancel():
        control = cancel_button(view)
        if not control:
            return
        result["recommendation"] = {"action": "cancel_upgrade", "target": target,
                                    "payment_layer": bool(prompts)}
        result["planned_tap"] = {"label": control.text, "point": list(control.centre),
                                 "reason": "cancel unverified upgrade", "missing_upgrade_target": True}

    prompts = debit_prompt(view)
    if phase == "backout":
        if not prompts and not view.dialog and picker and picker.confirm_el:
            cancel()
        return
    prices = [int(m[1]) for e in view.elements if (m := re.fullmatch(r"P(\d+)", norm(e.text)))]
    if not prompts and prices != [req["price"]]:
        cancel()
        return
    if prompts:
        if len(prompts) != 1 or phase != "payment":
            return
        approved = [e for e in view.all("button") if norm(e.text) == "強化" and e.state == "primary"]
        arrows = [e for e in view.all("text") if norm(e.text) == "→"]
        if len(approved) != 1 or len(arrows) != 1:
            return
        arrow = arrows[0]
        body = [e for e in view.all("text") if prompts[0].centre[1] < e.centre[1] < arrow.centre[1]]
        cards = sorted((e.centre[1], c) for e in body if (c := resolve.rules_canonical("card", e.text)))
        amounts = sorted([e for e in view.all("text") if norm(e.text).isdigit()
                          and abs(e.centre[1] - arrow.centre[1]) <= max(e.box[3], arrow.box[3])],
                         key=lambda e: e.centre[0])
        if not ([name for _, name in cards] == [target, target + "+"] and cards[0][0] < cards[1][0]
                and len(amounts) == 2
                and amounts[0].centre[0] < arrow.centre[0] < amounts[1].centre[0]
                and arrow.centre[1] < approved[0].centre[1]
                and int(norm(amounts[0].text)) == state.p_points
                and int(norm(amounts[1].text)) == state.p_points - req["price"]
                and req["price"] == produce_master.consult_cost("upgrade", count=state.consult_upgrade_count)):
            cancel()
            return
        button = approved[0]
        action = "pay_upgrade"
    elif view.dialog or picker.is_confirm_modal or phase == "payment":
        return
    elif phase == "tile":
        if picker.confirm_enabled:
            cancel()
            return
        tiles = []
        for c in picker.candidates:
            e = c.el
            if (e.kind != "tile" or e.state in ("dim", "disabled")
                    or resolve.rules_canonical("card", e.text) != target):
                continue
            x, y, w, h = e.box
            if not any(x <= b.centre[0] <= x+w and y <= b.centre[1] <= y+h for b in view.all("badge")):
                tiles.append(e)
        if len(tiles) != 1:
            cancel()
            return
        button, action = tiles[0], "select_upgrade"
    else:
        if not picker.confirm_enabled:
            return
        if (not picker.confirm_el or norm(picker.confirm_el.text) != "強化"
                or resolve.rules_canonical("card", picker.selected_name or "") != target
                or not any(resolve.rules_canonical("card", e.text) == target for e in view.all("text"))):
            cancel()
            return
        button, action = picker.confirm_el, "preview_upgrade"
    result["recommendation"] = {"upgrade": target, "action": action, "price": req["price"]}
    result["planned_tap"] = {"label": button.text, "point": list(button.centre),
                             "reason": f"{action} {target} ({req['price']} P)"}


def record(state, rec, ts):
    action = rec.get("action")
    if action in ("select_upgrade", "preview_upgrade"):
        state.consult_upgrade_request.update(ts=ts, phase="preview" if action == "select_upgrade" else "payment")
    elif action == "pay_upgrade":
        state.consult_upgrade_request = None
        if state.upgrade_card(rec["upgrade"]):
            state.consult_upgrade_count += 1
            state.p_points -= rec["price"]
    elif action == "cancel_upgrade":
        if rec.get("payment_layer"):
            state.consult_upgrade_request.update(ts=ts, phase="backout")
        else:
            state.consult_upgrade_request = None
            state.consult_skip_actions.add("upgrade")
