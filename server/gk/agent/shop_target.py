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
    target_key = resolve.card_key(target)
    base_key = target_key.removesuffix("+")
    options = []
    base_options = []
    for c in selectable:
        if c.el.kind != "tile" or c.el.state in ("dim", "disabled"):
            continue
        observed = resolve.rules_canonical("card", c.el.text)
        if not observed:
            continue
        x, y, w, h = c.el.box
        has_badge = any(x <= b.centre[0] <= x+w and y <= b.centre[1] <= y+h for b in view.all("badge"))
        if has_badge:
            observed = observed.removesuffix("+") + "+"
        if observed == target_key:
            options.append(c.el)
        elif target_key.endswith("+") and not has_badge and observed == base_key:
            base_options.append(c.el)
    if not options and len(base_options) == 1 and state._deck_index(base_key) is None:
        # Perception can drop a small `+` badge on a grid tile when an icon overlaps it.
        # Tapping a tile on `delete_pick` only opens the top detail preview; `confirm_delete`
        # still requires an exact `picker.selected_name == target` match before tapping `削除`.
        options = base_options
    if options and state._deck_index(target) is not None:
        request["missing_waits"] = 0
        choice = options[0]
        result["recommendation"] = {"action": "select_delete", "delete": target,
                                    "delta_vs_base": request["delta_vs_base"], "price": request["price"]}
        result["planned_tap"] = {"label": choice.text, "point": list(choice.centre),
                                 "reason": f"preview ranked shop deletion {target}"}
        return
    missing_waits = int(request.get("missing_waits") or 0)
    if missing_waits < 1:
        request["missing_waits"] = missing_waits + 1
        result["recommendation"] = {
            "action": "wait_delete",
            "target": target,
            "reason": "ranked target missing in picker, waiting 1 frame",
        }
        return
    cancel(view, result, target, missing_target=True)


def cancel(view, result, target, *, missing_target: bool = False):
    # No tap based on a partial replacement ranking. Return to the shop to
    # compare the remaining actions without this unavailable service/target.
    cancels = [
        e for e in view.all("button")
        if norm(e.text).lstrip("×xX✕✖メく") == "キャンセル"
        and e.state == "secondary"
    ]
    if len(cancels) == 1:
        rec = {"action": "cancel_delete", "target": target,
               "reason": "ranked target unavailable in picker"}
        if missing_target:
            rec["missing_target"] = True
        result["recommendation"] = rec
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
        return [], forecast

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


def _is_blocking_dialog(view, confirm_el):
    panel = view.dialog
    return bool(panel and (panel.text or not confirm_el
                or panel.box[1] <= confirm_el.box[1] + confirm_el.box[3]
                or panel.box[1] + panel.box[3] < .999))


def review_upgrade(view, state, selected, cards, slot_key, confirm_el=None):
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
    if len(observed) != 1 or _is_blocking_dialog(view, confirm_el):
        return None
    tile = observed[0]
    evidence = [e for e in view.elements if e.kind in ("text", "icon", "button")
                and e.centre[1] < tile.el.box[1] and resolve.rules_canonical("card", e.text) == selected]
    if len(evidence) != 1:
        return None
    last = pending.get("upgrade_read")
    signature = (selected, state.p_points, [(c.name, c.price, slot_key(c.point)) for c in cards])
    pending["upgrade_read"] = (view.ts, *signature)
    if not last or last[1:] != signature or not 0 < view.ts-last[0] <= 30:
        return None
    return [replace(c, name=selected) if c is tile else c for c in cards]


def selected_stock(view, frame, state, previous):
    """Rebuild the shelf only from the selected card, aligned price pills and current balance."""
    from dataclasses import replace
    from gk.agent import produce as p, shop_resume, training
    from gk.agent.scene import View

    cs = p.parse_consult_screen(view)
    info = p.inspect_produce_screen(view)
    confirm = cs.confirm_el
    if (not state.terminal_version
            or info.kind != "consult" or info.danger.dangerous or not info.danger.in_consult_shop
            or cs.is_exchange_confirm or cs.is_exit_confirm or cs.is_tokubetsu_shido
            or not confirm or confirm.state != "primary" or norm(confirm.text) != "交換する"
            or cs.p_points != state.p_points or not cs.selected_name
            or not previous.get("terminal") or previous.get("kind") != "buy_card"):
        raise ValueError("unverified selected shop")
    # The bottom inventory bar can be detected as an empty panel below every shop control.
    if _is_blocking_dialog(view, confirm):
        raise ValueError("overlapping shop dialog")
    tiles = sorted((t for t in view.all("tile") if t.tile_class == "card"), key=lambda t:t.centre[1])
    if len(tiles) < 2 or not tiles[0].box[1]+tiles[0].box[3] < min(t.box[1] for t in tiles[1:]):
        raise ValueError("missing preview or shelf")
    if resolve.card_key(tiles[0].text).removesuffix("+") != cs.selected_name.removesuffix("+"):
        raise ValueError("unmatched preview art")
    stock, _ = shop_resume._offers(View([e for e in view.elements if e.kind != "tile" or e in tiles[1:]],view.ts))
    if len(stock) != len(tiles) - 1:
        raise ValueError("incomplete shelf")
    cards = []
    for c in stock:
        read = training.tile_evidence(frame, c.el)
        if not read or read[1]:
            raise ValueError("ambiguous card badge")
        name = resolve.rules_canonical("card", c.name.removesuffix("+") + ("+" if read[0] else ""))
        if not name or (c.name.endswith("+") and name != c.name):
            raise ValueError("ambiguous card level")
        cards.append(replace(c, name=name))
    pick = [c for c in cards if p._slot_key(c.point) == previous["slot"]]
    if (len(pick) != 1 or cs.selected_name != pick[0].name or pick[0].price != previous["price"]
            or pick[0].name not in (previous["target"], previous["target"]+"+")
            or pick[0].price > state.p_points):
        raise ValueError("selected offer changed")
    return cards


async def resume_preview(run, first, state):
    from gk.agent import produce as p

    actions = [e for e in state.prior_history if e.get("planned_tap") and e.get("week") == state.week]
    idx = len(actions) - 1
    while idx >= 0:
        row = actions[idx]
        if row.get("p_points") != state.p_points:
            break
        rec = row.get("recommendation") or {}
        action = rec.get("action")
        if row.get("screen") == "delete_pick" and action == "cancel_delete":
            idx -= 1
            while idx >= 0 and actions[idx].get("screen") == "delete_pick" and actions[idx].get("p_points") == state.p_points:
                if (actions[idx].get("recommendation") or {}).get("action") in ("select_delete", "confirm_delete"):
                    idx -= 1
                    continue
                break
            if (idx >= 0 and actions[idx].get("screen") == "consult"
                    and actions[idx].get("p_points") == state.p_points
                    and ((actions[idx].get("recommendation") or {}).get("best") or {}).get("kind") == "delete"):
                idx -= 1
                continue
            raise ValueError("no recorded selection")
        if row.get("screen") == "upgrade_pick" and action == "cancel_upgrade":
            idx -= 1
            while idx >= 0 and actions[idx].get("screen") == "upgrade_pick" and actions[idx].get("p_points") == state.p_points:
                if (actions[idx].get("recommendation") or {}).get("action") in ("select_upgrade", "preview_upgrade"):
                    idx -= 1
                    continue
                break
            if (idx >= 0 and actions[idx].get("screen") == "consult"
                    and actions[idx].get("p_points") == state.p_points
                    and ((actions[idx].get("recommendation") or {}).get("best") or {}).get("kind") == "upgrade"):
                idx -= 1
                continue
            raise ValueError("no recorded selection")
        best = rec.get("best") or {}
        if (row.get("screen") == "consult"
                and best.get("kind") in ("buy_card", "buy_drink")
                and best.get("slot")
                and tuple(int(v) for v in best["slot"]) in p.consult_confirmed_bought_slots(actions[:idx], state.week)):
            idx -= 1
            continue
        break
    if idx < 0 or actions[idx].get("screen") != "consult" or actions[idx].get("p_points") != state.p_points:
        raise ValueError("no recorded selection")
    pick = (actions[idx].get("recommendation") or {}).get("best") or {}
    if not pick.get("terminal") or pick.get("slot") != p._slot_key(actions[idx]["planned_tap"]["point"]):
        raise ValueError("unmatched selection slot")
    first_cards = selected_stock(first, await run.frame(), state, pick)
    second = await run.scene(lambda v:v.ts > first.ts, "verify selected consultation shelf")
    later_cards = selected_stock(second, await run.frame(), state, pick)
    def signature(cards):
        return [(c.name,c.price,p._slot_key(c.point)) for c in cards]
    if signature(first_cards) != signature(later_cards):
        raise ValueError("changed shop stock")
    p._replay_consult_bookkeeping(state)
    state.consult_selected_target = dict(pick, review_stock=signature(later_cards))
    return second
