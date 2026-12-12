"""Image evidence and transaction checks for the desktop 特別指導 screens."""
from __future__ import annotations

import re

import cv2
import numpy as np

from gk.agent.scene import El, View, norm


def tile_evidence(frame: np.ndarray, tile: El) -> tuple[bool, bool] | None:
    """Return (upgraded, disabled) for a complete card square, or None if inconclusive."""
    height, width = frame.shape[:2]
    x, y, w, h = (round(a * b) for a, b in zip(tile.box, (width, height, width, height), strict=True))
    if not (0 <= x < x+w <= width and 0 <= y < y+h <= height and .9*h <= w <= 1.1*h):
        return None
    hsv = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2HSV)
    hue, sat, value = cv2.split(hsv)
    # Card rims and lettering are near white even on dark illustrations. Disabled
    # tiles have a half-bright overlay. Reject fades, blank frames and flat patches.
    peak = np.percentile(value, 95)
    if value.std() < 10 or not (105 <= peak <= 155 or peak >= 220):
        return None
    dim = peak <= 155
    # Red top and crossbar of the red-to-gold +, relative to the detected tile.
    # Compare to its own brightness so dimmed signatures still inform the deck.
    red = ((hue < 13) | (hue > 172)) & (sat > 95) & (value > .70 * peak)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(red.astype(np.uint8))
    gold = (hue > 12) & (hue < 36) & (sat > 80)
    plus = any(.81 < (left + bw/2)/w < .91 and .42 < (top + bh/2)/h < .53
               and .10*w <= bw <= .19*w and .08*h <= bh <= .18*h
               and .30 <= area/(bw*bh) <= .76
               and gold[top+bh:top+bh+round(.06*h), left+bw//4:left+3*bw//4].mean() > .22
               for left, top, bw, bh, area in boxes[1:])
    return plus, dim


def option_label(text: str) -> str:
    """Drop the price. Keep the effect, sign and any explicit level for exact matching."""
    return re.sub(r"P(?:ポイント)?\d+$", "", norm(text), flags=re.I)


def price_matches(v: View, control: El, cost: int, *, below: bool = False) -> bool:
    """Reject guessed master defaults and contradictory neighbouring price readings."""
    x, y, w, h = control.box
    prices = set()
    for e in v.elements:
        if e.kind not in ("text", "button") or e.badge:
            continue
        cx, cy = e.centre
        if e is control:
            m = re.search(r"P(?:ポイント)?(\d+)$", norm(e.text))
        elif ((below and x <= cx <= x+w and y <= cy <= y+2*h)
              or (not below and y <= cy <= y+h and cx > control.centre[0])):
            m = re.fullmatch(r"(?:P(?:ポイント)?)?(\d+)", norm(e.text))
        else:
            continue
        if m:
            prices.add(int(m[1]))
    return prices == {cost}


def confirm_cost(v: View) -> int | None:
    amounts = set()
    for e in v.elements:
        text = norm(e.text)
        if m := re.fullmatch(r"P(?:ポイント)?(\d+)", text):
            amounts.add(int(m[1]))
        amounts.update(int(n) for pair in re.findall(r"Pポイントを?(\d+)消費|(\d+)Pポイントを?消費", text)
                       for n in pair if n)
    return amounts.pop() if len(amounts) == 1 else None


def missing_peer(frame: np.ndarray, tiles: list[El]) -> bool:
    """An unassigned bright cross in a visible card row means a detector omission."""
    if not tiles:
        return True
    height, width = frame.shape[:2]
    side = np.median([tile.box[2] for tile in tiles]) * width
    hue, sat, value = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))
    red = ((hue < 13) | (hue > 172)) & (sat > 95) & (value > 178)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(red.astype(np.uint8))
    for x, y, w, h, area in boxes[1:]:
        if not (.10*side <= w <= .19*side and .08*side <= h <= .18*side and .30 <= area/(w*h) <= .76):
            continue
        cx, cy = (x+w/2)/width, (y+h/2)/height
        peers = [e for e in tiles if abs(cy-e.centre[1]) <= .10*e.box[3]]
        if peers and not any(e.box[0] <= cx <= e.box[0] + e.box[2] for e in peers):
            return True
    return False


def confirmed_copy(st, name):
    receipt = st.custom_receipts.get(name)
    return bool(receipt and receipt.get("variant") == st.custom_cards.get(name)
                and receipt.get("slot") and receipt["slot"] == st.custom_card_slots.get(name)
                and st.deck.count(name) == receipt.get("copies"))


def _return_to_grid(v, st, result, name, reason):
    from gk.agent import produce

    buttons = [e for e in v.all("button") if norm(e.text) == "一覧に戻る" and e.state == "secondary"]
    if (len(buttons) != 1 or not confirmed_copy(st, name) or v.dialog
            or any(e.state == "primary" and norm(e.text) == "実行する" for e in v.elements)
            or any(re.fullmatch(r"[-−]\d+",norm(e.text)) for e in v.elements)):
        return produce._training_wait(result, "await verified return to training list")
    result["recommendation"] = {"best":{"kind":"cancel_custom_picker","target":name,"reason":reason},
                                "options": result["parsed"]["training"]["ranked"]}
    result["planned_tap"] = {"label":buttons[0].text, "point":list(buttons[0].centre), "reason":reason}
    return result


def plan_menu(v, cs, st, result, frame, deals):
    """Verify the chosen card and its horizontal price menu before opening the actual picker."""
    from gk.agent import produce, vision
    from gk.exam import customs, resolve

    headers = [e for e in v.elements if norm(e.text) == "カスタマイズメニュー"]
    if not headers or v.dialog:
        return None
    execute = [e for e in v.all("button") if norm(e.text) == "実行する"]
    if len(headers) == 1 and execute and any(norm(e.text) == "一覧に戻る" for e in v.all("button")):
        if not st.tokubetsu_target_card:
            previous = next((e for e in reversed(st.history) if e.get("planned_tap")), {})
            ack = (previous.get("recommendation") or {}).get("best") or {}
            target = ack.get("target")
            if (ack.get("kind") == "ack_custom_receipt" and ack.get("balance") == st.p_points
                    and confirmed_copy(st, target)):
                st.tokubetsu_target_card = target
                st.tokubetsu_selected_slot = list(st.custom_card_slots[target])
        return _picker(v, cs, st, result, frame, deals, headers[0], execute)
    if cs.is_custom_picker:
        return None
    wait = lambda reason: produce._training_wait(result, reason)
    name, slot = st.tokubetsu_target_card, st.tokubetsu_selected_slot
    button = cs.customize_el
    if (len(headers) != 1 or frame is None or not name or not slot or not name.endswith("+")
            or name not in st.deck or st.week not in (st.midterm_week-1, st.total_weeks-1)
            or not button or button.state != "primary" or norm(button.text) != "カスタマイズ"
            or cs.p_points != st.p_points or st.tokubetsu_customize_count >= produce.TOKUBETSU_MAX_PER_VISIT
            or cs.selected_name and resolve.card_key(cs.selected_name) != name
            or name in st.custom_cards or any(st.deck.count(k) > 1 and not confirmed_copy(st,k) for k in st.custom_cards)):
        return wait("unverified training menu context")
    header = headers[0]
    remaining = [int(m[1]) for e in v.elements
                 if (m := re.fullmatch(r"カスタマイズ可能スキルカードあと(\d+)枚", norm(e.text)))]
    if remaining != [produce.TOKUBETSU_MAX_PER_VISIT - st.tokubetsu_customize_count]:
        return wait("training menu count disagrees")
    titles = [e for e in v.all("text") if e.centre[1] < header.box[1] and resolve.rules_canonical("card", e.text)]
    tiles = [e for e in v.all("tile") if e.tile_class == "card"]
    preview = [e for e in tiles if e.centre[1] < header.box[1]]
    if (len(titles) != 1 or resolve.card_key(titles[0].text) != name or len(preview) != 1
            or resolve.card_key(preview[0].text).removesuffix("+") != name[:-1]
            or tile_evidence(frame, preview[0]) != (True, False)):
        return wait("training menu preview lacks a unique upgraded title")
    entry = produce._custom_entry_for_card(name, customs.master_customs())
    lines = sorted((e for e in v.all("text") if titles[0].centre[1] < e.centre[1] < header.box[1]),
                   key=lambda e: (e.box[1], e.box[0]))
    # An unchanged 40P price can also describe the second level. Check the
    # displayed card text against the original effects before assuming level zero.
    if not entry or not lines or "".join(norm(e.text) for e in lines) != "".join(norm(t) for t in entry["lines"]):
        return wait("training menu effect level unverified")
    height, width = frame.shape[:2]
    selected = []
    grid = [e for e in tiles if header.centre[1] < e.centre[1] < button.box[1]]
    for e in grid:
        box = tuple(round(a*b) for a,b in zip(e.box, (width,height,width,height)))
        if vision.tile_selected(frame, box, margin=max(1, round(box[2]*.07))):
            selected.append(e)
    if (len(selected) != 1 or produce._slot_key(selected[0].centre) != slot
            or resolve.card_key(selected[0].text).removesuffix("+") != name[:-1]
            or tile_evidence(frame, selected[0]) != (True, False)):
        return wait("training menu bracket does not match the selected slot")
    steps = produce._training_steps(name, st)
    controls = [e for e in v.all("button") if header.centre[1] < e.centre[1] < min(t.box[1] for t in grid)]
    if len(controls) != len(steps) or not controls:
        return wait("incomplete training menu prices")
    for el, step in zip(sorted(controls, key=lambda e: e.centre[0]), steps):
        # OCR joins a leading P icon, effect and fee into one button.
        expected = re.escape(norm(step["option_label"]))
        if (el.state not in ("primary", "dim") or not re.fullmatch(rf"P?{expected}P?{step['cost']}", norm(el.text))
                or el.state == "dim" and step["cost"] <= st.p_points):
            return wait("training menu effect or price differs from master")
    audit = result["parsed"]["training"]
    audit.update(visible=[name], candidates=[name], min_cost=min(s["cost"] for s in steps))
    affordable = [s for s in steps if s["cost"] <= st.p_points]
    best = produce._rank_training(st.to_state_cfg(), name, affordable, audit, deals)
    if not best:
        return wait("no verified positive training option")
    step, delta = best
    if st.tokubetsu_target_option and st.tokubetsu_target_option != step["option_label"]:
        return wait("training menu evaluation changed")
    reason = f"open verified training options for {name}"
    result["recommendation"] = {"best": dict(kind="tap_customize", reason=reason, target=name, slot=slot,
        option=step["option_label"], step_label=step["step_label"], cost=step["cost"], delta_vs_base=round(delta, 2)),
        "options": audit["ranked"]}
    result["planned_tap"] = {"label": button.text, "point": list(button.centre), "reason": reason}
    return result


def _preview_matches(v, tile, name, expected, bottom):
    """Verify the exact card and ordered effect lines, joining fragments on one baseline."""
    from gk.exam import resolve

    lines = [e for e in v.elements if e.kind in ("text", "button") and e.centre[0] > tile.box[0]+tile.box[2]
             and tile.box[1]-.1*tile.box[3] < e.centre[1] < bottom and norm(e.text) not in ("↓", "`")]
    titles = [e for e in lines if resolve.rules_canonical("card", e.text)]
    if len(titles) != 1 or resolve.card_key(titles[0].text) != name:
        return False
    groups = []
    for e in sorted((e for e in lines if e not in titles), key=lambda e: e.centre[1]):
        if not groups or e.centre[1]-groups[-1][0].centre[1] > e.box[3]/2:
            groups.append([])
        groups[-1].append(e)
    observed = ["".join(norm(e.text) for e in sorted(row, key=lambda e: e.centre[0])) for row in groups]
    return [line.removeprefix("←") for line in observed] == [norm(t) for t in expected]


def _picker(v, cs, st, result, frame, deals, header, execute):
    """The horizontal option picker after Customize. Clicking an effect only previews it."""
    from gk.agent import produce
    from gk.exam import customs, resolve

    wait = lambda reason: produce._training_wait(result, reason)
    name = st.tokubetsu_target_card
    repeated = bool(name and name in st.custom_cards and st.custom_card_slots.get(name) == st.tokubetsu_selected_slot)
    if (not name or name not in st.deck or (name in st.custom_cards and not repeated) or not st.tokubetsu_selected_slot
            or frame is None or len(execute) != 1 or cs.p_points != st.p_points
            or st.week not in (st.midterm_week-1, st.total_weeks-1)
            or (not repeated and st.tokubetsu_customize_count >= produce.TOKUBETSU_MAX_PER_VISIT)
            or cs.selected_name and resolve.card_key(cs.selected_name) != name
            or any(st.deck.count(k) > 1 and not confirmed_copy(st,k) for k in st.custom_cards)):
        return wait("training picker lacks a matching prior selection")
    previews = sorted((e for e in v.all("tile") if e.tile_class == "card" and e.centre[1] < header.box[1]),
                      key=lambda e: e.centre[1])
    if not previews:
        return wait("training card preview missing")
    tile = previews[0]
    if resolve.card_key(tile.text).removesuffix("+") != name.removesuffix("+") or tile_evidence(frame, tile) != (True, False):
        return wait("training card artwork changed")
    entry = produce._custom_entry_for_card(name, customs.master_customs())
    if not entry:
        return wait("missing customization table")
    counts = produce._current_custom_pick_counts(entry, st.custom_cards.get(name))
    current = next((c for c in entry["variants"] if c["picks"] == counts), None) if repeated else entry
    if not current or not _preview_matches(v, tile, name, current["lines"], tile.box[1]+tile.box[3]):
        return wait("training original level changed")
    rows = [e for e in v.elements if e.kind in ("text", "button") and header.centre[1] < e.centre[1] < execute[0].box[1]]
    levels = sorted((e for e in rows if re.fullmatch(r"あと\d+回", norm(e.text))), key=lambda e: e.centre[0])
    if repeated and sum(counts) == entry["max"]:
        if len(previews)!=1 or execute[0].state!="dim":
            return wait("await completed training menu")
        return _return_to_grid(v, st, result, name, "verified maximum levels on this card")
    steps = produce._training_steps(name, st)
    exhausted = sum(norm(e.text) == "カスタマイズ上限" for e in rows)
    if len(levels) != len(steps) or len(steps)+exhausted != len(entry["options"]) or not levels:
        return wait("missing training option levels")
    if sum(norm(e.text) == f"合計あと{entry['max']-sum(counts)}回" for e in rows) != 1:
        return wait("training total level not verified")
    hits = {}
    for level, step in zip(levels, steps):
        idx = step["option_index"]
        opt = entry["options"][idx]
        if norm(level.text) != f"あと{len(opt['points'])-counts[idx]}回":
            return wait("training level discrepancy")
        column = [e for e in rows if e.centre[1] > level.centre[1]
                  and abs(e.centre[0]-level.centre[0]) < .5*level.box[2]]
        options = [e for e in column if norm(e.text) == norm(step["option_label"]) and e.state not in ("dim", "disabled")]
        values = [norm(e.text) for e in column if re.fullmatch(r"\d+", norm(e.text))]
        if len(options) != 1 or values != [str(step["cost"])]:
            return wait("training price or label not corroborated")
        hits[step["option_label"]] = options[0]
    audit = result["parsed"]["training"]
    audit.update(visible=[name], candidates=[name], min_cost=min(s["cost"] for s in steps))
    best = produce._rank_training(st.to_state_cfg(), name, [s for s in steps if s["cost"] <= st.p_points], audit, deals)
    if not best:
        if repeated and len(previews) == 1 and execute[0].state == "dim":
            return _return_to_grid(v, st, result, name, "no further positive training effect")
        return wait("no verified positive training option")
    step, delta = best
    if st.tokubetsu_target_option and st.tokubetsu_target_option != step["option_label"]:
        return wait("training ranking changed")
    el = hits[step["option_label"]]
    fees = [int(m[1]) for e in v.elements if (m := re.fullmatch(r"[-−](\d+)", norm(e.text)))]
    automatic = False
    if execute[0].state == "primary":
        from gk.agent import vision
        last = next((e for e in reversed([*st.prior_history,*st.history]) if e.get("planned_tap")), {})
        ack = (last.get("recommendation") or {}).get("best") or {}
        automatic = bool(repeated and confirmed_copy(st, name) and not fees and not st.tokubetsu_pending_cost
                         and not st.tokubetsu_pending_variant and not st.tokubetsu_target_option
                         and ack.get("kind")=="ack_custom_receipt" and ack.get("target")==name
                         and ack.get("balance")==st.p_points and last.get("week")==st.week)


        if (len(previews) != 2 or (not automatic and (
                fees != [step["cost"]] or st.tokubetsu_pending_cost != step["cost"]
                or st.tokubetsu_pending_variant != step["record"] or st.tokubetsu_target_option != step["option_label"]))
                or resolve.card_key(previews[1].text).removesuffix("+") != name.removesuffix("+")
                or tile_evidence(frame, previews[1]) != (True, False)
                or not _preview_matches(v, previews[1], name, step["variant"]["lines"], header.box[1])):
            return wait("training preview does not match the requested effect and debit")
        h, w = frame.shape[:2]
        box = tuple(round(a*b) for a, b in zip(el.box, (w, h, w, h)))
        if el.kind != "button" or not vision.tile_selected(frame, box, margin=max(1, round(.09*box[2]))):
            return wait("training option bracket missing")
        from gk.agent import training_debit
        if st.custom_cards and not repeated and not training_debit.typed_guard():
            return wait("second card receipt needs independent verification")
        el, kind, verb = execute[0], "tap_customize_confirm", "review"
    elif (execute[0].state == "dim" and not st.tokubetsu_pending_variant and not fees and len(previews) == 1
          and any(norm(e.text) == "メニューを選択してください" for e in v.elements)):
        kind, verb = "select_custom_option", "preview"
    else:
        return wait("await verified training effect preview")
    reason = f"{verb} {name} {step['option_label']} for {step['cost']}P"
    result["recommendation"] = {"best": dict(kind=kind, reason=reason, target=name,
        option=step["option_label"], step_label=step["step_label"], cost=step["cost"], variant=step["record"],
        delta_vs_base=round(delta, 2)), "options": audit["ranked"]}
    if automatic:
        result["recommendation"]["best"]["automatic_preview"] = True
    result["planned_tap"] = {"label": el.text, "point": list(el.centre), "reason": reason}
    return result
