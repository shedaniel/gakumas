"""Exact P-point confirmation for a controller-selected training enhancement."""
from __future__ import annotations

import re

from gk.agent import ocr_norm, training
from gk.agent.scene import El, View, norm
from gk.exam import resolve, _rust


HEADER = "カスタマイズ実行確認"
PROMPT = "Pポイントを消費して以下のカスタマイズを実行します"
SETTINGS_NOTE = "「メニュー>設定」からいつでも変更できます。"
_MODAL_CONTROL_TOKENS = tuple(
    ocr_norm.fold_jp_ocr(tok)
    for tok in (
        "カスタマイズ", "確認", "実行", "キャンセル", "決定",
        "消費", "購入", "削除", "交換", "リタイア", "あきらめる",
    )
)


def present(view):
    return any(norm(e.text) == HEADER for e in view.elements)


def _only(view, text):
    hits = [e for e in view.elements if norm(e.text) == text]
    return hits[0] if len(hits) == 1 else None


def typed_guard():
    return hasattr(_rust.load(), "guard_check_training")


def confirmed_visit(state):
    """W9 requires the controller's explicit matching 特別指導 schedule selection."""
    if state.final_visit_confirmed:
        return state.week == state.total_weeks - 1
    if state.week != state.midterm_week - 1 or not state.campaign_origin or not typed_guard():
        return False
    confirming = False
    for event in reversed(state.prior_history + state.history):
        if event.get("week") != state.week or event.get("dry_run"):
            return False
        if not event.get("planned_tap"):
            continue
        if not confirming and (
            event.get("screen") == "consult"
            or (
                event.get("screen") in ("lobby", "reopen", "scenario_select", "setup_modal", "setup_wizard")
                and bool(re.fullmatch(
                    r"プロデュース中(?:\d+週目)?|プロデュース再開|再開する",
                    norm((event["planned_tap"] or {}).get("label", "")),
                ))
            )
        ):
            continue
        if (event.get("screen") != "week_schedule"
                or ocr_norm.fold_jp_ocr(event["planned_tap"].get("label", "")) != ocr_norm.fold_jp_ocr("特別指導")):
            return False
        kind = (event.get("recommendation") or {}).get("kind")
        if kind == "special_guidance":
            return True
        if not confirming and kind == "confirm_selected":
            confirming = True
            continue
        return False
    return False


def automatic_preview(state):
    """Retained selection with linked receipt and matching level on the original slot."""
    name = state.tokubetsu_target_card
    if not name or not training.confirmed_copy(state, name):
        return False
    if state.tokubetsu_selected_slot != state.custom_card_slots[name]:
        return False
    actions = [e for e in (*state.prior_history, *state.history) if e.get("planned_tap")]
    if len(actions) < 3:
        return False
    paid, ack, opened = actions[-3:]
    before, proof, proposed = [(row.get("recommendation") or {}).get("best") or {}
                                for row in (paid, ack, opened)]
    if any(row.get("week") != state.week or row.get("screen") != "consult" for row in (paid, ack, opened)):
        return False
    if (before.get("kind") != "confirm_customize" or proof.get("kind") != "ack_custom_receipt"
            or proposed.get("kind") != "tap_customize_confirm" or proposed.get("automatic_preview") is not True
            or any(event.get("target") != name for event in (before, proof, proposed))
            or norm(ack["planned_tap"].get("label","")) != norm(name + SUCCESS_SUFFIX)
            or any(norm(event["planned_tap"].get("label","")) != "実行する" for event in (paid, opened))
            or before.get("variant") != state.custom_cards[name] or type(before.get("cost")) is not int
            or before["cost"] <= 0 or paid.get("p_points") != state.p_points + before["cost"]
            or proof.get("cost") != before["cost"] or proof.get("balance") != state.p_points
            or opened.get("p_points") != state.p_points or proposed.get("cost") != state.tokubetsu_pending_cost
            or proposed.get("variant") != state.tokubetsu_pending_variant
            or before.get("option") != proposed.get("option")
            or proposed.get("option") != state.tokubetsu_target_option):
        return False
    step = quoted_step(state)
    idx = step["option_index"]
    levels = state.custom_cards[name].get("pick_counts") or []
    return (idx < len(levels) and levels[idx] > 0 and
            [v + int(i == idx) for i,v in enumerate(levels)] == step["record"]["pick_counts"])


def _measured_cost(view, state, step, frame):
    from gk.agent import produce as p
    from gk.exam import customs

    lines=step["variant"]["lines"]
    if (not getattr(_rust.load(), "TRAINING_ZERO_TILE", False) or lines[:1]!=["好調消費0ターン"]
            or any(norm(e.text)=="好調消費0ターン" for e in view.elements)):
        return None
    name=state.tokubetsu_target_card
    entry=p._custom_entry_for_card(name, customs.master_customs())
    if not entry or name in state.custom_cards or entry["lines"]!=["好調消費1ターン",*lines[1:]]:
        return None
    tiles=[e for e in view.all("tile") if e.tile_class=="card"]
    if len(tiles)!=1:
        return None
    return training.zero_cost_glyph(frame,tiles[0])


def _is_above_header_bg_chrome(el: El, header_el: El, ts: float) -> bool:
    """True for dimmed non-numeric, non-currency, non-danger secondary chrome above `header_el`."""
    from gk.agent import produce as p

    if el.kind != "button" or el.state != "secondary" or el.box[1] + el.box[3] > header_el.box[1]:
        return False
    t = norm(el.text)
    if not t or t.upper() == "P" or not ocr_norm.strip_icon_glyphs(t):
        return False
    if re.search(r"[0-9+\-−/]", t):
        return False
    folded = ocr_norm.fold_jp_ocr(t)
    if any(token in folded for token in _MODAL_CONTROL_TOKENS):
        return False
    return not p.inspect_produce_screen(View([el], ts)).danger.dangerous


def receipt_lines(view):
    """Build a separate guard view from adjacent fragments of a catalogued card effect."""
    from dataclasses import replace
    from gk.agent import supply
    from gk.exam import customs

    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if len(tiles) != 1:
        return view
    tile = tiles[0]
    right = tile.box[0] + tile.box[2]
    text = sorted((e for e in view.all("text") if not e.state and e.box[0] >= right),
                  key=lambda e: (e.centre[1], e.centre[0]))
    catalog = customs.master_customs()
    titles = [(e, name) for e in text if (name := training.card_title(e.text))
              and name.endswith("+") and customs.fold(name) in catalog]
    if len(titles) != 1:
        return view
    title, name = titles[0]
    base = name.removesuffix("+")
    # A leading horizontal stroke may disappear at the tile boundary. Require
    # the complete independent title and reject a different recognised card.
    edits = {}
    entry = catalog[customs.fold(name)]
    option_labels = {norm(opt["label"]) for opt in entry.get("options") or () if opt.get("label")}
    prompt_el = _only(view, PROMPT)
    after_el = _only(view, "実行後")
    if prompt_el is not None and after_el is not None:
        fee_cands = [
            e for e in view.elements
            if e.kind == "text" and norm(e.text).isdigit()
            and prompt_el.centre[1] < e.centre[1] < after_el.centre[1]
        ]
        if len(fee_cands) == 1:
            fee_el = fee_cands[0]
            for e in view.elements:
                if (e.kind == "text" and not e.state and norm(e.text) and not ocr_norm.strip_icon_glyphs(e.text)
                        and prompt_el.centre[1] < e.centre[1] < after_el.centre[1]
                        and abs(e.centre[1] - fee_el.centre[1]) < fee_el.box[3]
                        and 0 <= fee_el.box[0] - (e.box[0] + e.box[2]) <= 0.10):
                    edits[id(e)] = []
            opt_frags = sorted(
                (
                    e for e in view.elements
                    if e.kind == "text" and not e.state
                    and prompt_el.centre[1] < e.centre[1] < fee_el.box[1]
                    and abs(e.centre[0] - fee_el.centre[0]) < 0.25
                    and not norm(e.text).isdigit() and bool(ocr_norm.strip_icon_glyphs(e.text))
                ),
                key=lambda e: (e.centre[1], e.centre[0]),
            )
            if len(opt_frags) >= 2:
                joined_opt = "".join(ocr_norm.strip_icon_glyphs(f.text) for f in opt_frags)
                if joined_opt in option_labels:
                    ux0 = min(f.box[0] for f in opt_frags)
                    uy0 = min(f.box[1] for f in opt_frags)
                    ux1 = max(f.box[0] + f.box[2] for f in opt_frags)
                    uy1 = max(f.box[1] + f.box[3] for f in opt_frags)
                    edits[id(opt_frags[0])] = [
                        replace(opt_frags[0], text=joined_opt, box=(ux0, uy0, ux1 - ux0, uy1 - uy0))
                    ]
                    for part in opt_frags[1:]:
                        edits[id(part)] = []
    for e in view.elements:
        if (e.kind == "text" and not e.state and norm(e.text) != SETTINGS_NOTE
                and ocr_norm.match_canonical(e.text, (SETTINGS_NOTE,)) == SETTINGS_NOTE):
            edits[id(e)] = [replace(e, text=SETTINGS_NOTE)]
    header_el = _only(view, HEADER)
    if header_el is not None:
        for e in view.elements:
            if _is_above_header_bg_chrome(e, header_el, view.ts):
                edits[id(e)] = []
    if (base.startswith("一") and norm(tile.text) == base[1:] and not training.card_title(tile.text)
            and norm(title.text) == norm(name)):
        edits[id(tile)] = [replace(tile, text=base)]
    effects = {norm(line) for variant in entry["variants"] for line in variant["lines"]}
    fragments = text[text.index(title)+1:]
    for i, first in enumerate(fragments):
        if id(first) in edits:
            continue
        if training.is_stat_pictogram(first, fragments, tile):
            edits[id(first)] = []
            continue
        joined = norm(first.text)
        if joined == "重複不可レッスン中1回":
            edits[id(first)] = [replace(first, text=w) for w in ("重複不可", "レッスン中1回")]
            continue
        if joined in effects:
            continue
        matched = False
        prev = first
        for j, nxt in enumerate(fragments[i+1:], i+1):
            if not 0 < nxt.centre[1]-prev.centre[1] <= 1.5 * max(prev.box[3], nxt.box[3]):
                break
            joined += norm(nxt.text)
            if joined in effects:
                edits[id(first)] = [replace(first, text=joined)]
                for part in fragments[i+1:j+1]:
                    edits[id(part)] = []
                matched = True
                break
            if not any(line.startswith(joined) for line in effects):
                break
            prev = nxt
        if not matched:
            target = ocr_norm.match_canonical(first.text, effects)
            if target and supply.effect_matches(first.text, target):
                edits[id(first)] = [replace(first, text=target)]
    elements = [part for e in view.elements for part in edits.get(id(e), [e])]
    return replace(view, elements=elements)


def verify(view, state, option, frame):
    from gk.agent import produce as p

    if not typed_guard():
        return None
    view = receipt_lines(view)
    name, cost = state.tokubetsu_target_card, option["cost"]
    if (not state.campaign_origin or not confirmed_visit(state)
            or not name or name not in state.deck or not state.tokubetsu_selected_slot
            or state.tokubetsu_target_option != option["option_label"]
            or state.tokubetsu_pending_variant != option["record"] or state.tokubetsu_pending_cost != cost
            or cost <= 0 or cost > state.p_points or frame is None or view.dialog
            or p.inspect_produce_screen(view).danger.dangerous):
        return None
    header, prompt, effect, title, arrow, execute = (
        _only(view, k) for k in (HEADER, PROMPT, norm(option["option_label"]), "実行後", "→", "実行する"))
    if not all((header, prompt, effect, title, arrow, execute)):
        return None
    if (execute.kind != "button" or execute.state != "primary"
            or not ((effect.kind == "button" and effect.state == "primary")
                    or (effect.kind == "text" and not effect.state))
            or not header.centre[1] < prompt.centre[1] < effect.centre[1] < title.centre[1]
            < arrow.centre[1] < execute.centre[1]):
        return None
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    measured=_measured_cost(view,state,option,frame)
    lines=option["variant"]["lines"][1:] if measured else option["variant"]["lines"]
    if (len(tiles) != 1 or resolve.card_key(tiles[0].text) != name.removesuffix("+")
            or training.tile_evidence(frame, tiles[0]) != (True, False)
            or not title.centre[1] < tiles[0].centre[1] < arrow.centre[1]
            or not training._preview_matches(view, tiles[0], name, lines, arrow.box[1], cost_icon=bool(measured))):
        return None
    fees = [norm(e.text) for e in view.elements if e.kind == "text" and e.text.isdigit()
            and prompt.centre[1] < e.centre[1] < title.centre[1] and effect.box[0] <= e.centre[0] <= effect.box[0]+effect.box[2]]
    amounts = sorted((e for e in view.elements if norm(e.text).isdigit()
                      and abs(e.centre[1]-arrow.centre[1]) < arrow.box[3]/2), key=lambda e:e.centre[0])
    signed = [e for e in view.elements if norm(e.text).startswith(("-", "−"))]
    debit_matches = [e for e in view.elements if norm(e.text) in (f"-{cost}", f"-{cost}P")]
    debit = debit_matches[0] if len(debit_matches) == 1 else None
    retained = (not signed and automatic_preview(state))
    if (fees != [str(cost)] or not (debit or retained) or len(amounts) != 2
            or not amounts[0].centre[0] < arrow.centre[0] < amounts[1].centre[0]
            or [norm(e.text) for e in amounts] != [str(state.p_points), str(state.p_points-cost)]):
        return None
    cancel = [e for e in view.all("button") if norm(e.text) in ("メキャンセル", "キャンセル", "Xキャンセル", "×キャンセル")
              and e.state == "secondary" and e.centre[0] < execute.centre[0]
              and abs(e.centre[1] - execute.centre[1]) < execute.box[3]/2]
    return execute if len(cancel) == 1 else None


def quoted_step(state):
    from gk.agent import produce as p

    steps = p._training_steps(state.tokubetsu_target_card, state)
    hits = [s for s in steps if s["option_label"] == state.tokubetsu_target_option
            and s["record"] == state.tokubetsu_pending_variant and s["cost"] == state.tokubetsu_pending_cost]
    if len(hits) != 1:
        raise ValueError("training offer does not match the confirmed master option")
    return hits[0]


def authorize(state, first, later, frame, deals, *, first_frame=None, cache=None):
    """Bind a newly ranked training choice to two independent views of this debit."""
    from gk.agent import produce as p

    state.training_authorization = None
    if later.ts <= first.ts or (state.tokubetsu_customize_count >= p.TOKUBETSU_MAX_PER_VISIT
            and state.custom_card_slots.get(state.tokubetsu_target_card) != state.tokubetsu_selected_slot):
        raise ValueError("stale or exhausted training confirmation")
    step = quoted_step(state)
    one=verify(first,state,step,first_frame if first_frame is not None else frame)
    two=verify(later,state,step,frame)
    measured=_measured_cost(later,state,step,frame)
    if measured and (first_frame is None or first_frame is frame
                     or measured!=_measured_cost(first,state,step,first_frame)):
        raise ValueError("cost icon was not stable in two fresh captures")
    if not one or not two or any(abs(one.centre[i]-two.centre[i]) > two.box[i+2]/10 for i in (0,1)):
        raise ValueError("unverified training debit or effect")
    # POLICY[DESKTOP-05] Recheck with the same minimum sample budget as the training grid.
    affordable = [s for s in p._training_steps(state.tokubetsu_target_card, state) if s["cost"] <= state.p_points]
    if state.terminal_version:
        from gk.agent import terminal

        token = (
            terminal._session.set({"cache": cache, "keys": [], "fresh": False, "miss": False})
            if cache is not None else None
        )
        try:
            quote = p._rank_training(state.to_state_cfg(), state.tokubetsu_target_card,
                                     affordable, {"ranked": []}, max(deals, 128), state=state)
        finally:
            if token is not None:
                terminal._session.reset(token)
    else:
        quote = p._rank_training(state.to_state_cfg(), state.tokubetsu_target_card,
                                 affordable, {"ranked": []}, max(deals, 128))
    if not quote or quote[0]["record"] != step["record"]:
        raise ValueError("training choice no longer leads")
    state.training_authorization = (later.ts, two.centre, measured) if measured else (later.ts, two.centre)


async def authorize_async(run, state, first, later, frame, deals, *, first_frame=None):
    """Run training debit authorization off the asyncio event loop with heartbeat logs."""
    import asyncio
    import time

    cache = getattr(run, "campaign_estimates", None)
    if cache is None and state.terminal_version:
        cache = {}
        run.campaign_estimates = cache
    task = asyncio.create_task(
        asyncio.to_thread(
            authorize,
            state,
            first,
            later,
            frame,
            deals,
            first_frame=first_frame,
            cache=cache,
        )
    )
    started = time.monotonic()
    step_fn = getattr(run, "step", None)
    try:
        while not (await asyncio.wait([task], timeout=10))[0]:
            if callable(step_fn):
                await step_fn(
                    f"training debit verification W{state.week} to W{state.total_weeks} "
                    f"({time.monotonic() - started:.0f}s)"
                )
        return task.result()
    finally:
        if not task.done():
            task.cancel()


def last_training_action(state):
    """The last actual control input. Ignore polling frames, never look past an unrelated action."""
    for rows in (state.history, state.prior_history):
        for event in reversed(rows):
            if not event.get("planned_tap"):
                continue
            if event.get("week") != state.week or event.get("screen") != "consult":
                return None
            decision = (event.get("recommendation") or {}).get("best") or {}
            if event.get("training") or decision.get("kind") == "ack_custom_receipt":
                return decision
            return None
    return None


def transition_wait(state, view):
    """Never spend twice or progress past a missing completion overlay."""
    from gk.agent import produce as p

    if p._campaign_reopen(view) or p.inspect_produce_screen(view).kind in (
        "lobby", "scenario_select", "setup_modal", "setup_wizard",
    ):
        return None
    previous = last_training_action(state)
    if not previous:
        return None
    in_consult_ui = (
        p.parse_consult_screen(view).is_tokubetsu_shido
        or any(norm(e.text) in ("カスタマイズメニュー", "実行する") for e in view.elements)
    )
    if not any(e.get("planned_tap") for e in state.history) and not in_consult_ui:
        return None
    if previous.get("kind") == "select_custom_card" and _only(view, "実行する"):
        # A picker cannot establish which copy the grid actually selected.
        # Require the earlier bracket-checked Customize action for that slot.
        return "await verified training slot before opening picker"
    if (previous.get("kind") == "confirm_customize" and confirmed_visit(state)):
        return "await matching training completion after payment"
    if previous.get("kind") == "tap_customize_confirm" and state.tokubetsu_pending_confirm:
        # A delayed menu or blank transition is not a confirmation. Keep only
        # the unspent choice, subject to the original time and balance checks.
        if not view.elements or (not view.dialog and _only(view, "カスタマイズメニュー")):
            return "await training debit after selection"
    return None


def _incomplete_debit(view):
    """Missing fixed layout labels require a completely new pair of observations."""
    labels = {norm(e.text) for e in view.elements}
    return not view.dialog and HEADER in labels and not {PROMPT, "実行後", "→"} <= labels


async def enrich_view(run, view, frame):
    """Recover a 1x-dropped transaction arrow `→` via 2x OCR on the aligned balance row."""
    import asyncio
    from dataclasses import replace
    import cv2

    if (not present(view) or view.dialog or _only(view, "→") or frame is None
            or not hasattr(frame, "shape")):
        return view
    reader = getattr(getattr(run, "service", None), "reader", None)
    if reader is None:
        return view
    nums = sorted(
        (e for e in view.elements if norm(e.text).isdigit() and 0.55 <= e.centre[1] <= 0.78),
        key=lambda e: e.centre[0],
    )
    if len(nums) != 2:
        return view
    left, right = nums
    row_h = max(left.box[3], right.box[3])
    if left.box[0] >= right.box[0] or abs(left.centre[1] - right.centre[1]) >= row_h / 2:
        return view
    H, W = frame.shape[:2]
    rx0 = max(0, int(min(left.box[0], right.box[0]) * W))
    rx1 = min(W, int(max(left.box[0] + left.box[2], right.box[0] + right.box[2]) * W))
    ry0 = max(0, int(min(left.box[1], right.box[1]) * H))
    ry1 = min(H, int(max(left.box[1] + left.box[3], right.box[1] + right.box[3]) * H))
    if rx1 - rx0 < 10 or ry1 - ry0 < 4:
        return view
    scale = 2.0
    pad = 16
    up = cv2.resize(frame[ry0:ry1, rx0:rx1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    padded = cv2.copyMakeBorder(up, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    out = await asyncio.to_thread(reader, padded)
    els = out.get("elements") or []
    left_hits = [e for e in els if norm(e.get("text") or "") == norm(left.text)]
    right_hits = [e for e in els if norm(e.get("text") or "") == norm(right.text)]
    arrows = [e for e in els if norm(e.get("text") or "") == "→"]
    if len(left_hits) != 1 or len(right_hits) != 1 or len(arrows) != 1:
        return view
    lbox, rbox, abox = left_hits[0]["box"], right_hits[0]["box"], arrows[0]["box"]
    lcx = lbox[0] + lbox[2] / 2
    rcx = rbox[0] + rbox[2] / 2
    acx = abox[0] + abox[2] / 2
    if not (lcx < acx < rcx):
        return view
    ph, pw = padded.shape[:2]
    fx = (rx0 + (abox[0] * pw - pad) / scale) / W
    fw = (abox[2] * pw / scale) / W
    fcy = (ry0 + ((abox[1] + abox[3] / 2) * ph - pad) / scale) / H
    fh = max((abox[3] * ph / scale) / H, row_h)
    fx = max(0.0, min(1.0 - max(fw, 0.01), fx))
    fy = max(0.0, min(1.0 - fh, fcy - fh / 2))
    if not (left.centre[0] < fx + fw / 2 < right.centre[0]):
        return view
    arrow_el = El("button", (fx, fy, fw, fh), "→", state="secondary")
    return replace(view, elements=[*view.elements, arrow_el])


async def continue_review(run, state, first, deals):
    """A pending selection can open a debit review once, never repeat a payment."""
    proof, state.tokubetsu_pending_confirm = state.tokubetsu_pending_confirm, None
    if (not proof or proof[0] != "tap_customize_confirm" or not 0 < first.ts - proof[1] <= 30
            or state.p_points != proof[2]):
        return first
    first_frame = await run.frame()
    first = await enrich_view(run, first, first_frame)
    if _incomplete_debit(first):
        state.tokubetsu_pending_confirm = proof
        return first
    later = await run.scene(lambda v: v.ts > first.ts, "verify selected training debit")
    if not first.ts < later.ts <= proof[1] + 30:
        return first
    later_frame = await run.frame()
    later = await enrich_view(run, later, later_frame)
    try:
        if _incomplete_debit(later):
            if verify(first, state, quoted_step(state), first_frame):
                state.tokubetsu_pending_confirm = proof
            return later
        await authorize_async(run, state, first, later, later_frame, deals, first_frame=first_frame)
    except (KeyError, ValueError, TypeError):
        return first
    return later


async def plan(run, view, state, report):
    from gk.agent import produce as p

    authorization, state.training_authorization = state.training_authorization, None
    report.update(screen="consult", screen_info={"cues":[HEADER], "summary":HEADER}, planned_tap=None)
    if not authorization or authorization[0] != view.ts or not present(view):
        return p._training_wait(report, "fresh training receipt required")
    step = quoted_step(state)
    frame = await run.frame()
    measured = _measured_cost(view,state,step,frame)
    if measured!=(authorization[2] if len(authorization)==3 else None):
        return p._training_wait(report, "cost icon changed")
    execute = verify(view,state,step,frame)
    if not execute or execute.centre != authorization[1]:
        return p._training_wait(report, "training debit changed before submission")
    report["parsed"]["training"] = {"budget": state.p_points, "deck_size": len(state.deck)}
    report["recommendation"] = {"best": dict(kind="confirm_customize", target=state.tokubetsu_target_card,
        option=step["option_label"], variant=step["record"], cost=step["cost"],
        reason="verified training card, price, effect and balance"), "options":[]}
    reason = f"confirm verified training at {step['cost']}P"
    levels = ",".join(map(str, step["record"]["pick_counts"]))
    reason += f" {state.tokubetsu_target_card} {step['option_label']} {levels}"
    report["planned_tap"] = {"label": execute.text, "point":list(execute.centre), "reason":reason}
    state.training_execution = (view.ts, execute.centre, reason, measured) if measured else (view.ts, execute.centre, reason)
    if automatic_preview(state):
        report["recommendation"]["best"]["automatic_preview"] = True
    return report


SUCCESS_SUFFIX = "をカスタマイズしました"


def success(view):
    return any(norm(e.text).endswith(SUCCESS_SUFFIX) for e in view.elements)


def collect(view, state):
    """The completion popup still shows the previous preview's P balance underneath."""
    from gk.agent import produce as p

    report = {"screen":"consult", "screen_info":{"cues":[SUCCESS_SUFFIX], "summary":SUCCESS_SUFFIX},
              "parsed":{}, "planned_tap":None}
    wait = lambda: p._training_wait(report, "await exact training completion")
    actions = [e for e in (*state.prior_history, *state.history) if e.get("planned_tap")]
    if (not actions or not confirmed_visit(state) or view.dialog or not state.campaign_origin
            or present(view) or p.inspect_produce_screen(view).danger.dangerous):
        return wait()
    event = actions[-1]
    decision = (event.get("recommendation") or {}).get("best") or {}
    name, cost, before = decision.get("target"), decision.get("cost"), event.get("p_points")
    if (decision.get("kind") != "confirm_customize" or event.get("week") != state.week
            or event["planned_tap"].get("label") != "実行する"
            or name not in state.deck or not state.custom_card_slots.get(name)
            or not decision.get("variant") or decision["variant"] != state.custom_cards.get(name)
            or type(cost) is not int or type(before) is not int or not 0 < cost <= before
            or state.p_points not in (before, before-cost)):
        return wait()
    line = _only(view, norm(name + SUCCESS_SUFFIX))
    signed = [norm(e.text) for e in view.elements if norm(e.text).startswith(("-", "−"))]
    retained = (not signed and decision.get("automatic_preview") and len(actions) >= 2
                and actions[-2]["recommendation"]["best"].get("automatic_preview")
                and actions[-2]["recommendation"]["best"].get("variant") == decision["variant"]
                and actions[-2]["recommendation"]["best"].get("target") == name)
    if (not line or line.kind != "text" or not (retained or signed in ([f"-{cost}"], [f"-{cost}P"]))
            or not (_only(view, str(before)) or (retained and _only(view, str(before-cost))))
            or not decision.get("option")
            or any(e.kind=="button" and e.state=="primary" and norm(e.text)=="実行する" for e in view.elements)):
        return wait()
    state.custom_receipts[name] = {"variant":dict(decision["variant"]), "slot":list(state.custom_card_slots[name]),
                                   "copies":state.deck.count(name)}
    state.p_points = before-cost
    state.tokubetsu_customize_count = len({tuple(s) for s in state.custom_card_slots.values()})
    report.update(recommendation={"best":{"kind":"ack_custom_receipt","target":name,
                  "cost":cost,"balance":state.p_points,"reason":"training completed"}, "options":[]},
                  planned_tap={"label":line.text, "point":list(line.centre), "reason":"advance verified training result"})
    return report
