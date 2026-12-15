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


def _strip_option_icon(text: str) -> str:
    """Strip P-coin icon glyphs (`P`, `?`, `℗`, `©`, `®`) OCR'd anywhere onto option labels."""
    return re.sub(r"[P?℗©®]+", "", norm(text))


def option_label(text: str) -> str:
    """Drop the price and P-coin glyph. Keep the effect, sign and any explicit level."""
    return re.sub(r"(?:ポイント)?\d+$", "", _strip_option_icon(text), flags=re.I)


def price_matches(v: View, control: El, cost: int, *, below: bool = False) -> bool:
    """Reject guessed master defaults and contradictory neighbouring price readings."""
    x, y, w, h = control.box
    prices = set()
    for e in v.elements:
        if e.kind not in ("text", "button") or e.badge:
            continue
        cx, cy = e.centre
        if e is control:
            m = re.search(r"(?:P(?:ポイント)?)?(\d+)$", norm(e.text))
        elif ((below and x <= cx <= x+w and y <= cy <= y+2*h)
              or (not below and y <= cy <= y+h and cx > control.centre[0])):
            m = re.fullmatch(r"(?:P(?:ポイント)?)?(\d+)", norm(e.text))
        else:
            continue
        if m:
            prices.add(int(m[1]))
    return prices == {cost}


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
            or any(re.fullmatch(r"[-−]\d+P?",norm(e.text)) for e in v.elements)):
        return produce._training_wait(result, "await verified return to training list")
    result["recommendation"] = {"best":{"kind":"cancel_custom_picker","target":name,"reason":reason},
                                "options": result["parsed"]["training"]["ranked"]}
    result["planned_tap"] = {"label":buttons[0].text, "point":list(buttons[0].centre), "reason":reason}
    return result


def card_title(text):
    from gk.exam import resolve
    # OCR sometimes reads the first horizontal stroke as a minus sign.
    return resolve.rules_canonical("card", "一" + norm(text)[1:] if norm(text).startswith("-") else text)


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
    titles = [e for e in v.all("text") if e.centre[1] < header.box[1] and card_title(e.text)]
    tiles = [e for e in v.all("tile") if e.tile_class == "card"]
    preview = [e for e in tiles if e.centre[1] < header.box[1]]
    if (len(titles) != 1 or card_title(titles[0].text) != name or len(preview) != 1
            or resolve.card_key(preview[0].text).removesuffix("+") != name[:-1]
            or tile_evidence(frame, preview[0]) != (True, False)):
        return wait("training menu preview lacks a unique upgraded title")
    entry = produce._custom_entry_for_card(name, customs.master_customs())
    # An unchanged 40P price can also describe the second level. Check the
    # displayed card text against the original effects before assuming level zero.
    if not entry or not _preview_matches(v, preview[0], name, entry["lines"], header.box[1]):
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
    menu = [e for e in v.elements if header.centre[1] < e.centre[1] < min(t.box[1] for t in grid)]
    hits = []
    for step in steps:
        expected = re.escape(norm(step["option_label"]))
        controls = [e for e in menu if e.kind=="button" and e.state in ("primary","dim")
                    and re.fullmatch(rf"{expected}{step['cost']}", _strip_option_icon(e.text))]
        if not controls:
            controls = [e for e in menu if e.kind=="text" and _strip_option_icon(e.text)==norm(step["option_label"])
                        and [norm(x.text) for x in menu if x.centre[1]>e.centre[1] and norm(x.text).isdigit()
                             and e.box[0] <= x.centre[0] <= e.box[0]+e.box[2]] == [str(step["cost"])]]
        if len(controls)!=1 or controls[0].state=="dim" and step["cost"]<=st.p_points:
            return wait("training menu effect or price differs from master")
        hits.append(controls[0])
    if (not hits or hits!=sorted(hits,key=lambda e:e.centre[0])
            or any(e.kind=="button" and e not in hits for e in menu)):
        return wait("incomplete training menu prices")
    audit = result["parsed"]["training"]
    audit.update(visible=[name], candidates=[name], min_cost=min(s["cost"] for s in steps))
    affordable = [s for s in steps if s["cost"] <= st.p_points]
    best = produce._rank_training(st.to_state_cfg(), name, affordable, audit, deals, state=st)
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


def is_stat_pictogram(el: El, peers, tile: El, *, cost_icon: bool = False) -> bool:
    """True for a tiny adjacent stat-icon glyph (e.g. '😂', 'C', or 'M') left of a Japanese effect row."""
    _ = cost_icon
    if (el.kind != "text" or el.state or el.box[0] < tile.box[0] + tile.box[2]
            or el.box[2] >= 0.38 * tile.box[2] or el.box[3] >= 0.36 * tile.box[3]):
        return False
    t = norm(el.text)
    if not (1 <= len(t) <= 2):
        return False
    if t == "M":
        return any(peer is not el and norm(peer.text).startswith("集中+")
                   and abs(peer.centre[1] - el.centre[1]) < peer.box[3] / 2
                   and 0 < peer.box[0] - el.centre[0] < el.box[2] for peer in peers)
    is_shield_glyph = len(t) == 1 and t in ("C", "O", "Q", "G", "D", "U")
    if not is_shield_glyph and re.search(r"[0-9A-Za-z+\-%\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]", t):
        return False
    return any(peer is not el and peer.kind in ("text", "button")
               and re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", norm(peer.text))
               and abs(peer.centre[1] - el.centre[1]) < peer.box[3] / 2
               and 0 <= peer.box[0] - el.centre[0] < 1.2 * el.box[2] for peer in peers)


def _preview_matches(v, tile, name, expected, bottom, *, cost_icon=False):
    """Verify the exact card and ordered effect lines, joining fragments on one baseline."""
    from gk.exam import resolve

    lines = [e for e in v.elements if e.kind in ("text", "button") and e.centre[0] > tile.box[0]+tile.box[2]
             and tile.box[1]-.1*tile.box[3] < e.centre[1] < bottom and norm(e.text) not in ("↓", "`", "重複不可", "レッスン中1回", "重複不可レッスン中1回")]
    lines = [e for e in lines if not is_stat_pictogram(e, lines, tile, cost_icon=cost_icon)]
    titles = [e for e in lines if card_title(e.text)]
    if len(titles) != 1 or card_title(titles[0].text) != name:
        return False
    groups = []
    for e in sorted((e for e in lines if e not in titles), key=lambda e: e.centre[1]):
        if not groups or e.centre[1]-groups[-1][0].centre[1] > e.box[3]/2:
            groups.append([])
        groups[-1].append(e)
    observed = ["".join(norm(e.text) for e in sorted(row, key=lambda e: e.centre[0])) for row in groups]
    from gk.agent.supply import effect_matches
    return len(observed) == len(expected) and all(
        effect_matches(line.removeprefix("←"), target) for line, target in zip(observed, expected))


def _changed_preview(v, tile, name, old_lines, new_lines, bottom):
    """The before/after picker may show zero on the tile. Never use this for a debit."""
    if _preview_matches(v, tile, name, new_lines, bottom):
        return True
    if old_lines.count("好調消費1ターン") != 1 or new_lines.count("好調消費0ターン") != 1:
        return False
    remaining = [line for line in new_lines if line!="好調消費0ターン"]
    if [line for line in old_lines if line!="好調消費1ターン"] != remaining:
        return False
    x,y,w,h = tile.box
    costs = [norm(e.text) for e in v.all("text") if x+w/2 < e.centre[0] < x+w
             and y+h/2 < e.centre[1] < y+h and norm(e.text).isdigit()]
    return costs==["0"] and _preview_matches(v,tile,name,remaining,bottom)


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
    # Long cards print their last effect below the artwork but above the restriction line.
    bottom = tile.box[1] + tile.box[3]
    limit = previews[1].box[1] if len(previews) > 1 else header.box[1]
    restrictions = [e for e in v.all("text")
                    if norm(e.text) in ("重複不可", "レッスン中1回", "重複不可レッスン中1回")
                    and bottom < e.centre[1] < min(limit, bottom + tile.box[3])]
    if restrictions:
        bottom = max(e.centre[1] for e in restrictions)
    if not current or not _verified_current(v,frame,tile,name,current["lines"],bottom):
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
        options = [e for e in column if _strip_option_icon(e.text) == norm(step["option_label"]) and e.state not in ("dim", "disabled")]
        values = [norm(e.text) for e in column if re.fullmatch(r"\d+", norm(e.text))]
        if not options and not values:
            # OCR can interleave the price with the two fragments of a wrapped label.
            merged = [e for e in column if e.kind == "button" and e.state == "primary"
                      and re.findall(r"\d+", norm(e.text)) == [str(step["cost"])]
                      and re.sub(r"\d+", "", _strip_option_icon(e.text)) == norm(step["option_label"])]
            if len(merged) == 1:
                options, values = merged, [str(step["cost"])]
        if len(options) != 1 or values != [str(step["cost"])]:
            return wait("training price or label not corroborated")
        hits[step["option_label"]] = options[0]
    audit = result["parsed"]["training"]
    audit.update(visible=[name], candidates=[name], min_cost=min(s["cost"] for s in steps))
    best = produce._rank_training(st.to_state_cfg(), name, [s for s in steps if s["cost"] <= st.p_points], audit, deals, state=st)
    if not best:
        if repeated and len(previews) == 1 and execute[0].state == "dim":
            return _return_to_grid(v, st, result, name, "no further positive training effect")
        return wait("no verified positive training option")
    step, delta = best
    if st.tokubetsu_target_option and st.tokubetsu_target_option != step["option_label"]:
        return wait("training ranking changed")
    el = hits[step["option_label"]]
    fees = [int(m[1]) for e in v.elements if (m := re.fullmatch(r"[-−](\d+)P?", norm(e.text)))]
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
                or not _changed_preview(v, previews[1], name, current["lines"], step["variant"]["lines"], header.box[1])):
            return wait("training preview does not match the requested effect and debit")
        h, w = frame.shape[:2]
        box = tuple(round(a*b) for a, b in zip(el.box, (w, h, w, h)))
        if el.kind != "button" or not vision.tile_selected(frame, box, margin=max(1, round(.09*box[2]))):
            return wait("training option bracket missing")
        from gk.agent import training_debit
        if not training_debit.typed_guard():
            return wait("training requires typed verification")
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


def _verified_current(view,frame,tile,name,expected,bottom):
    if _preview_matches(view,tile,name,expected,bottom):
        return True
    return bool(expected[:1]==["好調消費0ターン"] and zero_cost_glyph(frame,tile)
                and _preview_matches(view,tile,name,expected[1:],bottom,cost_icon=True))


def exhausted_grid(view, cs, st):
    """Both slots paid and independently confirmed, no remaining customization or other service."""
    from gk.agent import produce
    if (view.dialog or not cs.is_tokubetsu_shido or cs.p_points!=st.p_points or cs.upgrade_el or
            len(st.custom_receipts)!=produce.TOKUBETSU_MAX_PER_VISIT or not cs.exit_el
            or any(not confirmed_copy(st,name) for name in st.custom_receipts)
            or len({tuple(row["slot"]) for row in st.custom_receipts.values()})!=produce.TOKUBETSU_MAX_PER_VISIT):
        return False
    remaining=[int(m[1]) for e in view.elements if (m:=re.fullmatch(r"カスタマイズ可能スキルカードあと(\d+)枚",norm(e.text)))]
    return (remaining==[0] and cs.exit_el.state!="dim" and norm(cs.exit_el.text) in ("×終了","X終了","メ終了","終了")
            and not any(e.state=="primary" and norm(e.text)=="実行する" for e in view.elements))


def completed_grid(view, cs, st):
    """After the last level the completed preview stays visible above other available tiles."""
    from gk.agent import produce
    from gk.exam import resolve, customs
    if (view.dialog or not cs.is_tokubetsu_shido or not cs.customize_el or cs.customize_el.state!="dim"
            or cs.p_points!=st.p_points or not cs.selected_name or not cs.cards):
        return False
    name=resolve.card_key(cs.selected_name)
    if not confirmed_copy(st,name):
        return False
    last=next((e for e in reversed([*st.prior_history,*st.history]) if e.get("planned_tap")),{})
    best=(last.get("recommendation") or {}).get("best") or {}
    if (best.get("kind")!="cancel_custom_picker" or best.get("target")!=name or last.get("p_points")!=st.p_points
            or last.get("week")!=st.week or norm(last["planned_tap"]["label"])!="一覧に戻る"):
        return False
    record=st.custom_cards[name]
    entry=produce._custom_entry_for_card(name,customs.master_customs())
    headers=[e for e in view.elements if norm(e.text)=="カスタマイズメニュー"]
    if not entry or len(headers)!=1 or sum(record["pick_counts"])!=entry["max"]:
        return False
    expected=next((v["lines"] for v in entry["variants"] if v["picks"]==record["pick_counts"]),None)
    previews=[e for e in view.all("tile") if e.tile_class=="card" and e.centre[1]<headers[0].box[1]]
    remaining=[int(m[1]) for e in view.elements if (m:=re.fullmatch(r"カスタマイズ可能スキルカードあと(\d+)枚",norm(e.text)))]
    return bool(expected and len(previews)==1 and _preview_matches(view,previews[0],name,expected,headers[0].box[1])
                and remaining==[produce.TOKUBETSU_MAX_PER_VISIT-len(st.custom_card_slots)]
                and sum(norm(e.text).count("カスタマイズ上限") for e in view.elements)==len(entry["options"]))


def zero_cost_glyph(frame, tile):
    """Match the cost digit inside this upgraded tile, independent of the screen layout."""
    from pathlib import Path
    if frame is None or tile_evidence(frame,tile)!=(True,False):
        return None
    shape = cv2.imread(str(Path(__file__).parent/"refs/training/free-cost.png"),cv2.IMREAD_GRAYSCALE)
    if shape is None:
        return None
    height,width=frame.shape[:2]
    x,y,w,h=(round(a*b) for a,b in zip(tile.box,(width,height,width,height)))
    crop=cv2.cvtColor(frame[y:y+h,x:x+w],cv2.COLOR_BGR2GRAY)
    # The reference was observed on a 110-pixel tile. Keep a small, scale-relative tolerance.
    best=None
    for scale in (.96,1,1.04):
        tw,th=(round(m*scale*min(w,h)/110) for m in shape.shape[::-1])
        if min(tw,th)<7:
            continue
        template=cv2.resize(shape,(tw,th))
        scores=cv2.matchTemplate(crop,template,cv2.TM_CCOEFF_NORMED)
        _,score,_,(left,top)=cv2.minMaxLoc(scores)
        if score < .90 or not (.69*w<left+tw/2<.95*w and .72*h<top+th/2<.96*h):
            continue
        if best is None or score>best[0]:
            best=(score,((x+left)/width,(y+top)/height,tw/width,th/height))
    return best[1] if best else None
