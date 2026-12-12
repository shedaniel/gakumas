"""Keep an authorized shop target fixed across the grid, preview and debit dialog."""
from __future__ import annotations

import re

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
    costs = [int(m[1]) for e in view.elements if (m := re.fullmatch(r"P(\d+)", norm(e.text)))]
    if (costs and costs != [request["price"]]) or request["price"] > state.p_points:
        cancel(view, result, target)
        return
    if picker.confirm_enabled:
        if (resolve.card_key(picker.selected_name or "") != resolve.card_key(target)
                or norm(picker.confirm_el.text) not in ("削除", "削除する")):
            cancel(view, result, target)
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
    cancel(view, result, target)


def cancel(view, result, target):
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


def with_badges(view, candidates):
    """Use an upgrade badge belonging to this exact offer tile, never a neighbouring icon."""
    from dataclasses import replace

    tagged = []
    for c in candidates:
        x, y, w, h = c.el.box
        if c.el.kind == "tile" and not c.name.endswith("+") and any(
                x <= b.centre[0] <= x+w and y <= b.centre[1] <= y+h for b in view.all("badge")):
            upgraded = resolve.rules_canonical("card", c.name+"+")
            if upgraded and upgraded.endswith("+"):
                c = replace(c, name=upgraded)
        tagged.append(c)
    return tagged


def price(state, ranked, cards, deletes, deals, slot_key):
    """Keep only observed actions. A projected second purchase grants no authorization."""
    from gk.exam import produce_pick

    if not state.midterm_result or state.week < state.midterm_week:
        return ranked, None
    observed = [r for r in ranked if r["kind"] != "buy_card" and r.get("price")]
    for cand in cards:
        if (not cand.price or cand.price > state.p_points or cand.el.kind != "tile"
                or cand.el.state in ("disabled", "dim") or resolve.rules_canonical("card", cand.el.text)
                not in (cand.name, cand.name.removesuffix("+"))):
            continue
        observed.append(dict(kind="buy_card", target=cand.name, price=cand.price, label=cand.el.text,
                             point=list(cand.el.centre), slot=slot_key(cand.el.centre)))
    deletion = next((r for r in observed if r["kind"] == "delete"), None)
    if deletion:
        observed.extend(dict(deletion, target=d.candidate, delta_vs_base=d.delta_vs_base)
                        for d in deletes if d.candidate and d.candidate != deletion["target"]
                        and d.delta_vs_base > 0)
    if not observed:
        return ranked, None
    try:
        forecast = produce_pick.shop_forecast(state.to_state_cfg(), state.p_points, observed, deals=deals)
    except (RuntimeError, ValueError, TypeError) as exc:
        return [], {"unavailable": str(exc)}
    if not forecast or not forecast.get("plans"):
        return ranked, forecast

    def match(action):
        return next((r for r in observed if all(r[k] == action[k] for k in ("kind", "target", "price"))), None)

    # The advice includes holding. Compare all net counts before initiating
    # one new transaction. Preserve immediate raw effects separately.
    proposed = forecast["recommended"]
    if not proposed or not match(proposed) or forecast["advantage_over_hold"] <= 0:
        return [], forecast
    plan = forecast["plans"][0]
    if not plan["actions"] or plan["actions"][0] != proposed:
        return [], forecast
    chosen = dict(match(proposed), delta_vs_base=round(forecast["advantage_over_hold"], 2),
                  plan_now_delta=round(plan["paths"][0]["delta"], 2),
                  plan_cost=plan["price"], forecast=True)
    return [chosen], forecast


def review_upgrade(view, state, selected, cards, slot_key):
    """An upgrade first seen in the preview requires a second matching read and a new price comparison."""
    from dataclasses import replace

    pending = state.consult_selected_target or {}
    old = pending.get("target") or ""
    if (pending.get("kind") != "buy_card" or not selected or old.endswith("+")
            or selected != old + "+" or resolve.rules_canonical("card", selected) != selected):
        return None
    observed = [c for c in cards if slot_key(c.point) == pending.get("slot") and c.el.kind == "tile"
                and c.name in (old, selected) and c.price and c.price == pending.get("price")
                and c.price <= state.p_points]
    if len(observed) != 1 or view.dialog:
        return None
    tile = observed[0]
    evidence = [e for e in view.elements if e.kind in ("text", "icon", "button")
                and e.centre[1] < tile.el.box[1] and resolve.rules_canonical("card", e.text) == selected]
    if not evidence:
        return None
    last = pending.get("upgrade_read")
    pending["upgrade_read"] = (view.ts, selected, state.p_points)
    if not last or last[1:] != (selected, state.p_points) or not 0 < view.ts-last[0] <= 30:
        return None
    return [replace(c, name=selected) if c is tile else c for c in cards]
