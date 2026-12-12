"""Keep an authorized shop target fixed across the grid, preview and debit dialog."""
from __future__ import annotations

from gk.agent.scene import norm
from gk.exam import resolve


def plan_delete(view, state, picker, selectable, result):
    """The grid supplies a location, never a replacement deck or a substitute card."""
    request = state.consult_delete_request
    target = request["target"]
    result["recommendation"] = {"action": "wait_delete", "target": target}
    result["planned_tap"] = None
    if view.dialog or picker.is_confirm_modal or not picker.confirm_el:
        return
    if picker.confirm_enabled:
        if (resolve.card_key(picker.selected_name or "") != resolve.card_key(target)
                or norm(picker.confirm_el.text) not in ("削除", "削除する")):
            return
        result["recommendation"] = {"action": "confirm_delete", "delete": target}
        result["planned_tap"] = {"label": picker.confirm_el.text, "point": list(picker.confirm_el.centre),
                                 "reason": f"confirm selected deletion preview {target}"}
        return
    options = []
    for c in selectable:
        if c.el.kind != "tile" or c.el.state in ("dim", "disabled"):
            continue
        observed = resolve.rules_canonical("card", c.el.text)
        if not observed:
            continue
        x, y, w, h = c.el.box
        if any(x <= b.centre[0] <= x+w and y <= b.centre[1] <= y+h for b in view.all("badge")):
            observed = observed.removesuffix("+") + "+"
        if observed == resolve.card_key(target):
            options.append(c.el)
    if options and state._deck_index(target) is not None:
        choice = options[0]
        result["recommendation"] = {"action": "select_delete", "delete": target,
                                    "delta_vs_base": request["delta_vs_base"], "price": request["price"]}
        result["planned_tap"] = {"label": choice.text, "point": list(choice.centre),
                                 "reason": f"preview ranked shop deletion {target}"}
        return
    # No tap based on a partial replacement ranking. Return to the shop to
    # compare the remaining actions without this unavailable service.
    cancels = [e for e in view.all("button") if norm(e.text) in ("キャンセル", "Xキャンセル", "×キャンセル")
               and e.state == "secondary"]
    if len(cancels) == 1:
        result["recommendation"] = {"action": "cancel_delete", "target": target,
                                    "reason": "ranked target unavailable in picker"}
        result["planned_tap"] = {"label": cancels[0].text, "point": list(cancels[0].centre),
                                 "reason": f"cancel because {target} was not verified",
                                 "missing_delete_target": True}
