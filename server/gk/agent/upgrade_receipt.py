"""Bind a shop upgrade to the named offer through tile, preview and payment."""
from __future__ import annotations

import re

from gk.agent import ocr_norm
from gk.agent.scene import norm
from gk.agent.shop_cancel import cancel_button
from gk.exam import produce_master, resolve


def debit_prompt(view):
    return [e for e in view.elements if norm(e.text) == "Pポイントを使用してスキルカードを強化しますか?"]


def _preview_prices(view, confirm_el):
    """Read coin-prefixed or confirm-aligned preview price pills without hardcoded coordinates."""
    prices: list[int] = []
    seen_boxes: set[tuple[float, float, float, float]] = set()
    coin_pills = [
        e for e in view.elements
        if norm(e.text) and not ocr_norm.strip_icon_glyphs(e.text) and e.centre[1] >= 0.50
    ]
    for e in view.elements:
        raw = "".join(norm(e.text).split())
        stripped = ocr_norm.strip_icon_glyphs(e.text)
        if stripped and stripped != raw and stripped.isdigit() and raw.endswith(stripped):
            prices.append(int(stripped))
            seen_boxes.add(tuple(e.box))
    if prices:
        return prices
    # Handle split OCR (`button 'P'` + `text '100'`) or bare price pill aligned under `強化`.
    for e in view.elements:
        if tuple(e.box) in seen_boxes:
            continue
        t = norm(e.text)
        if not re.fullmatch(r"\d{2,4}", t):
            continue
        cx, cy = e.centre
        near_coin = cy >= 0.50 and any(
            (p.box[0] - 0.03 <= cx <= p.box[0] + p.box[2] + 0.03
             or p.box[0] - 0.03 <= e.box[0] <= p.box[0] + p.box[2] + 0.04)
            and abs(cy - p.centre[1]) <= max(e.box[3], p.box[3])
            for p in coin_pills
        )
        near_confirm = bool(
            confirm_el
            and confirm_el.box[0] - 0.05 <= cx <= confirm_el.box[0] + confirm_el.box[2] + 0.05
            and confirm_el.box[1] <= cy <= confirm_el.box[1] + max(confirm_el.box[3] * 1.8, 0.10)
        )
        if near_coin or near_confirm:
            prices.append(int(t))
            seen_boxes.add(tuple(e.box))
    return prices


def _payment_amounts_row(view, *, y_min: float, y_max: float):
    """Find the sole horizontal pair of before/after P-point digits between `y_min` and `y_max`."""
    digits = sorted(
        (
            e for e in view.all("text")
            if norm(e.text).isdigit() and y_min < e.centre[1] < y_max
        ),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    rows: list[list] = []
    for e in digits:
        for row in rows:
            ref = row[0]
            if abs(e.centre[1] - ref.centre[1]) <= max(e.box[3], ref.box[3]):
                row.append(e)
                break
        else:
            rows.append([e])
    pairs = [sorted(row, key=lambda e: e.centre[0]) for row in rows if len(row) == 2]
    return pairs[0] if len(pairs) == 1 else []


def _panel_card_name(text: str) -> str | None:
    parts = text.split()
    for n in range(min(len(parts), 3), 0, -1):
        name = resolve.rules_canonical("card", " ".join(parts[:n]))
        if name:
            return name
    return None


def _modal_cards(view, *, y_min: float, y_max: float) -> list[tuple[float, str]]:
    """Read before/after card titles from modal body text or merged secondary card panels."""
    body = [e for e in view.all("text") if y_min < e.centre[1] < y_max]
    cards = sorted((e.centre[1], c) for e in body if (c := resolve.rules_canonical("card", e.text)))
    if cards:
        return cards
    # On live sheets the detector often merges each card's title + description into a secondary
    # button panel containing the card tile. Require an exact 2-panel + 2-tile match.
    non_dim_buttons = [
        e for e in view.all("button")
        if y_min < e.centre[1] < y_max and e.state != "dim"
    ]
    panels = sorted(
        (e for e in non_dim_buttons if e.state == "secondary"),
        key=lambda e: e.centre[1],
    )
    icons = sorted(
        (e for e in view.all("tile") if y_min < e.centre[1] < y_max),
        key=lambda e: e.centre[1],
    )
    if len(non_dim_buttons) != 2 or len(panels) != 2 or len(icons) != 2:
        return []
    badges = view.all("badge")
    resolved_panels: list[tuple[float, str]] = []
    for panel, icon in zip(panels, icons):
        px, py, pw, ph = panel.box
        cx, cy = icon.centre
        if icon.tile_class not in ("", "card") or not (px < cx < px + pw and py < cy < py + ph):
            return []
        name = _panel_card_name(panel.text)
        if not name:
            return []
        name_key = resolve.card_key(name)
        icon_key = resolve.card_key(icon.text)
        if icon_key.removesuffix("+") != name_key.removesuffix("+"):
            return []
        ix, iy, iw, ih = icon.box
        icon_has_plus = (
            icon_key.endswith("+")
            or any(ix <= b.centre[0] <= ix + iw and iy <= b.centre[1] <= iy + ih for b in badges)
        )
        if not name_key.endswith("+") and (panel.badge or icon_has_plus):
            return []
        resolved_panels.append((panel.centre[1], name))
    return resolved_panels


def verified_payment_button(view, state, target: str, price: int):
    """Verify the paid upgrade confirmation modal against `target`, `price`, and `state.p_points`.

    Returns `("ok", button)`, `("wait", None)`, or `("mismatch", None)`.
    """
    prompts = debit_prompt(view)
    if len(prompts) != 1:
        return "wait", None
    approved = [e for e in view.all("button") if norm(e.text) == "強化" and e.state == "primary"]
    if len(approved) != 1:
        return "wait", None
    arrows = [e for e in view.all("text") if norm(e.text) == "→"]
    if len(arrows) > 1:
        return "wait", None
    if len(arrows) == 1:
        arrow = arrows[0]
        if arrow.centre[1] >= approved[0].centre[1]:
            return "mismatch", None
        cards = _modal_cards(view, y_min=prompts[0].centre[1], y_max=arrow.centre[1])
        amounts = sorted(
            [e for e in view.all("text") if norm(e.text).isdigit()
             and abs(e.centre[1] - arrow.centre[1]) <= max(e.box[3], arrow.box[3])],
            key=lambda e: e.centre[0],
        )
        if not (len(amounts) == 2 and amounts[0].centre[0] < arrow.centre[0] < amounts[1].centre[0]):
            return "mismatch", None
    else:
        cards = _modal_cards(view, y_min=prompts[0].centre[1], y_max=approved[0].centre[1])
        if len(cards) != 2 or cards[0][0] >= cards[1][0]:
            return "mismatch", None
        amounts = _payment_amounts_row(view, y_min=cards[1][0], y_max=approved[0].centre[1])
        if len(amounts) != 2:
            return "wait", None
    if not (
        [name for _, name in cards] == [target, target + "+"]
        and cards[0][0] < cards[1][0]
        and int(norm(amounts[0].text)) == state.p_points
        and int(norm(amounts[1].text)) == state.p_points - price
        and price == produce_master.consult_cost("upgrade", count=state.consult_upgrade_count)
    ):
        return "mismatch", None
    return "ok", approved[0]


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

    def cancel(*, missing_target: bool = False):
        control = cancel_button(view)
        if not control:
            return
        rec = {"action": "cancel_upgrade", "target": target, "payment_layer": bool(prompts)}
        if missing_target:
            rec["missing_target"] = True
        result["recommendation"] = rec
        result["planned_tap"] = {"label": control.text, "point": list(control.centre),
                                 "reason": "cancel unverified upgrade", "missing_upgrade_target": True}

    prompts = debit_prompt(view)
    if phase == "backout":
        if not prompts and not view.dialog and picker and picker.confirm_el:
            cancel()
        return
    if phase == "payment":
        if len(prompts) != 1:
            return
        status, button = verified_payment_button(view, state, target, req["price"])
        if status == "wait":
            return
        if status != "ok" or button is None:
            cancel()
            return
        action = "pay_upgrade"
    else:
        prices = _preview_prices(view, picker.confirm_el if picker else None) if not prompts else []
        if not prompts and prices != [req["price"]]:
            if prices:
                cancel()
                return
            # On a single frame where OCR drops or garbles the preview price pill (`☃`), do not
            # immediately abort a verified preview; wait 1 frame or proceed to open the strictly
            # verified `prompts` payment confirmation modal.
            verified_preview = bool(
                phase == "preview"
                and picker
                and picker.confirm_enabled
                and picker.confirm_el
                and norm(picker.confirm_el.text) == "強化"
                and resolve.rules_canonical("card", picker.selected_name or "") == target
                and any(resolve.rules_canonical("card", e.text) == target for e in view.all("text"))
                and req["price"] == produce_master.consult_cost("upgrade", count=state.consult_upgrade_count)
            )
            if verified_preview:
                waits = int(req.get("price_waits") or 0)
                if waits < 1:
                    req["price_waits"] = waits + 1
                    result["recommendation"] = {
                        "action": "wait_upgrade",
                        "target": target,
                        "reason": "preview price pill dropped, waiting 1 frame",
                    }
                    return
            else:
                waits = int(req.get("price_waits") or 0)
                if phase == "tile" and waits < 1 and picker and not picker.confirm_enabled:
                    req["price_waits"] = waits + 1
                    result["recommendation"] = {
                        "action": "wait_upgrade",
                        "target": target,
                        "reason": "tile price pill dropped, waiting 1 frame",
                    }
                    return
                cancel()
                return
        if prompts or view.dialog or picker is None or picker.is_confirm_modal:
            return
        if phase == "tile":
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
            if not tiles:
                missing_waits = int(req.get("missing_waits") or 0)
                if missing_waits < 1:
                    req["missing_waits"] = missing_waits + 1
                    result["recommendation"] = {
                        "action": "wait_upgrade",
                        "target": target,
                        "reason": "ranked upgrade target missing in picker, waiting 1 frame",
                    }
                    return
                cancel(missing_target=True)
                return
            if len(tiles) != 1:
                cancel()
                return
            req["missing_waits"] = 0
            button, action = tiles[0], "select_upgrade"
        else:
            if not picker.confirm_enabled:
                return
            if (not picker.confirm_el or norm(picker.confirm_el.text) != "強化"
                    or resolve.rules_canonical("card", picker.selected_name or "") != target
                    or not any(resolve.rules_canonical("card", e.text) == target for e in view.all("text"))):
                cancel()
                return
            req["price_waits"] = 0
            button, action = picker.confirm_el, "preview_upgrade"
    result["recommendation"] = {"upgrade": target, "action": action, "price": req["price"]}
    result["planned_tap"] = {"label": button.text, "point": list(button.centre),
                             "reason": f"{action} {target} ({req['price']} P)"}


def record(state, rec, ts):
    action = rec.get("action")
    if action in ("select_upgrade", "preview_upgrade"):
        state.consult_upgrade_request.update(
            ts=ts,
            phase="preview" if action == "select_upgrade" else "payment",
            price_waits=0,
            missing_waits=0,
        )
    elif action == "pay_upgrade":
        state.consult_upgrade_request = None
        if state.upgrade_card(rec["upgrade"]):
            state.consult_upgrade_count += 1
            state.p_points -= rec["price"]
    elif action == "cancel_upgrade":
        if rec.get("payment_layer"):
            state.consult_upgrade_request.update(ts=ts, phase="backout")
        else:
            target = rec.get("target") or (state.consult_upgrade_request or {}).get("target")
            state.consult_upgrade_request = None
            if target and rec.get("missing_target"):
                state.mark_consult_target_unavailable("upgrade", target)
            else:
                state.consult_skip_actions.add("upgrade")
