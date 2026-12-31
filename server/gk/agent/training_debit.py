"""Exact P-point confirmation for a controller-selected training enhancement."""
from __future__ import annotations

import json
import re
import unicodedata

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
_CONFIRM_BADGE_LABELS = frozenset((
    "SELECT", "SELEC", "SELECI", "SELEC1", "SELEC!", "選択中",
    "SEL", "SEI", "SELE", "ELECT",
))


_HEADER_PREFIX_FORBIDDEN_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff¥￥$+\-−*×Pp]")


def _is_header_el(el: El) -> bool:
    """True for the `カスタマイズ実行確認` modal header, allowing at most one leading
    non-Japanese, non-currency icon-glyph misread (e.g. `9 カスタマイズ実行確認`)."""
    if el.kind not in ("button", "text") or el.state == "primary":
        return False
    t = norm(el.text)
    if t == HEADER:
        return True
    return (
        len(t) == len(HEADER) + 1
        and t.endswith(HEADER)
        and not _HEADER_PREFIX_FORBIDDEN_RE.search(t[0])
    )


def _header_el(view: View) -> El | None:
    hits = [e for e in view.elements if _is_header_el(e)]
    return hits[0] if len(hits) == 1 else None


def present(view):
    return any(_is_header_el(e) for e in view.elements)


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
                event.get("screen") == "popup_reward"
                and (event.get("recommendation") or {}).get("action") == "dismiss_popup"
            )
            or (
                event.get("screen") == "event_choice"
                and (event.get("recommendation") or {}).get("action") in ("skip", "fast_forward", "advance")
            )
            or (
                event.get("screen") == "setup_modal"
                and (event.get("recommendation") or {}).get("action") == "dismiss_setup_modal"
                and (event.get("recommendation") or {}).get("modal") == "スキップ確認"
            )
            or (
                event.get("screen") in ("lobby", "reopen", "scenario_select", "setup_modal", "setup_wizard")
                and bool(re.fullmatch(
                    r"プロデュース中(?:\d+週目)?|プロデュース再開|再開する",
                    norm((event["planned_tap"] or {}).get("label", "")),
                ))
            )
        ):
            continue
        if event.get("screen") != "week_schedule":
            return False
        label = event["planned_tap"].get("label", "")
        folded_label = ocr_norm.fold_jp_ocr(label)
        is_special_label = folded_label == ocr_norm.fold_jp_ocr("特別指導")
        kind = (event.get("recommendation") or {}).get("kind")
        if kind == "special_guidance":
            return is_special_label
        if not confirming and kind == "confirm_selected" and (
            is_special_label or norm(label).upper() in _CONFIRM_BADGE_LABELS
        ):
            confirming = True
            continue
        return False
    return False


def _executed_actions(state):
    """Return history entries whose planned tap actually executed (excluding pre-tap stop events)."""
    return [
        e for e in (*state.prior_history, *state.history)
        if e.get("planned_tap") and not e.get("reason")
    ]


def automatic_preview(state):
    """Retained selection with linked receipt and matching level on the original slot."""
    name = state.tokubetsu_target_card
    if not name or not training.confirmed_copy(state, name):
        return False
    if state.tokubetsu_selected_slot != state.custom_card_slots[name]:
        return False
    actions = _executed_actions(state)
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

    lines = step["variant"]["lines"]
    if (
        not getattr(_rust.load(), "TRAINING_ZERO_TILE", False)
        or len(lines) < 2
        or not training._is_standalone_zero_cost_line(lines[0])
        or any(norm(e.text) == norm(lines[0]) for e in view.elements)
    ):
        return None
    name = state.tokubetsu_target_card
    entry = p._custom_entry_for_card(name, customs.master_customs())
    if not entry:
        return None
    if name in state.custom_cards:
        cur_picks = p._current_custom_pick_counts(entry, state.custom_cards.get(name))
        prior = next((v for v in entry.get("variants") or () if v.get("picks") == cur_picks), None)
        before_lines = prior["lines"] if prior else None
    else:
        before_lines = entry["lines"]
    if not before_lines or training._zero_cost_omission_remaining(before_lines, lines) != lines[1:]:
        return None
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if len(tiles) != 1:
        return None
    return training.zero_cost_glyph(frame, tiles[0])


def _fold_blurred_hud_digits(text: str) -> int | None:
    """Fold classic digit OCR confusables (`S→5`, `O→0`, `I/l→1`, `B→8`) via Rust."""
    return _rust.load().training_fold_blurred_hud_digits(text or "")


def _hud_balance_matches(el: El, expected: int) -> bool:
    """True when an above-header HUD balance element is acceptable.

    The dimmed/blurred top-center HUD (`kind == "text"`, `0.28 <= cx <= 0.72`) behind
    `カスタマイズ実行確認` can misread digits under Unity's backdrop blur (e.g. `133` -> `153`,
    `50` -> `SO`) just as it can drop completely in 1x OCR. Any plausible blurred numeric
    token in that band is tolerated because the unblurred foreground modal strictly proves
    `cost`, `from == expected`, and `from - to == cost`. Pure single letters (`"S"`, `"M"`),
    leading zeros (`"OO"`, `"O5"`), garbled tokens (`"3?0"`), and off-center/button tokens
    still fail.
    """
    t = norm(el.text)
    if el.kind == "text" and 0.28 <= el.centre[0] <= 0.72:
        return _fold_blurred_hud_digits(t) is not None
    return t.isdigit() and t == str(expected)


def _above_header_balance_cands(view, header_el):
    """Elements strictly above `header_el` representing the blurred HUD balance."""
    cands = []
    for e in view.elements:
        if e.kind not in ("text", "button") or e.box[1] + e.box[3] > header_el.box[1]:
            continue
        if _is_above_header_bg_chrome(e, header_el, view.ts):
            continue
        t = norm(e.text)
        if not t or t.upper() == "P" or t.startswith(("-", "−")) or re.fullmatch(r"\d+/\d+", t):
            continue
        if e.centre[0] >= 0.35:
            cands.append(e)
    return cands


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
    if not titles:
        preview_band = [
            e for e in text
            if tile.box[1] - 0.1 * tile.box[3] <= e.centre[1] <= tile.box[1] + tile.box[3]
        ]
        if not any(training.card_title(e.text) for e in preview_band):
            titles = [
                (e, name)
                for e in preview_band
                if (name := training.corroborated_card_title(e.text, tile, catalog)) is not None
            ]
    if len(titles) != 1:
        return view
    title, name = titles[0]
    base = name.removesuffix("+")
    # A leading horizontal stroke may disappear at the tile boundary. Require
    # the complete independent title and reject a different recognised card.
    edits = {}
    if norm(title.text) != norm(name):
        edits[id(title)] = [replace(title, text=name)]
    entry = catalog[customs.fold(name)]
    option_labels = {norm(opt["label"]) for opt in entry.get("options") or () if opt.get("label")}
    prompt_el = _only(view, PROMPT)
    after_el = _only(view, "実行後")
    arrow_el = _only(view, "→")
    execute_el = _only(view, "実行する")
    preview_bottom = _preview_row_top(view)
    if preview_bottom is None and execute_el is not None:
        preview_bottom = execute_el.box[1]
    if after_el is not None and execute_el is not None:
        for e in view.elements:
            t = norm(e.text)
            if (e.kind == "icon" and not e.state and e.box[0] >= right
                    and e.box[2] < 0.65 * tile.box[2]
                    and title.box[1] <= e.centre[1] < preview_bottom
                    and not re.search(r"[0-9A-Za-z+\-−%\u3040-\u30ff\u4e00-\u9fff]", t)):
                edits[id(e)] = []
                continue
            if (e.kind == "button" and t.isdigit() and t != "0" and len(t) <= 3
                    and after_el.centre[1] < e.centre[1] < execute_el.box[1]):
                ix = max(e.box[0], tile.box[0])
                iy = max(e.box[1], tile.box[1])
                ix2 = min(e.box[0] + e.box[2], tile.box[0] + tile.box[2])
                iy2 = min(e.box[1] + e.box[3], tile.box[1] + tile.box[3])
                inter = max(0.0, ix2 - ix) * max(0.0, iy2 - iy)
                union = e.box[2] * e.box[3] + tile.box[2] * tile.box[3] - inter
                if union > 0 and inter / union >= 0.85:
                    edits[id(e)] = []
    if prompt_el is not None and after_el is not None:
        sorted_option_labels = sorted(option_labels)

        def _match_option_label(candidate: str) -> str | None:
            return _rust.load().rust_tokubetsu_match_option_label(candidate, sorted_option_labels)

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
            if len(opt_frags) == 1:
                single_opt = ocr_norm.strip_icon_glyphs(opt_frags[0].text)
                canonical_opt = _match_option_label(single_opt)
                if canonical_opt is not None and norm(opt_frags[0].text) != canonical_opt:
                    edits[id(opt_frags[0])] = [replace(opt_frags[0], text=canonical_opt)]
            elif 2 <= len(opt_frags) <= 3 and all(
                0.0 <= opt_frags[i + 1].centre[1] - opt_frags[i].centre[1]
                <= 2.2 * max(opt_frags[i].box[3], opt_frags[i + 1].box[3])
                for i in range(len(opt_frags) - 1)
            ):
                joined_opt = "".join(ocr_norm.strip_icon_glyphs(f.text) for f in opt_frags)
                canonical_opt = _match_option_label(joined_opt)
                if canonical_opt is not None:
                    ux0 = min(f.box[0] for f in opt_frags)
                    uy0 = min(f.box[1] for f in opt_frags)
                    ux1 = max(f.box[0] + f.box[2] for f in opt_frags)
                    uy1 = max(f.box[1] + f.box[3] for f in opt_frags)
                    edits[id(opt_frags[0])] = [
                        replace(opt_frags[0], text=canonical_opt, box=(ux0, uy0, ux1 - ux0, uy1 - uy0))
                    ]
                    for part in opt_frags[1:]:
                        edits[id(part)] = []
        elif not fee_cands:
            pill_cands = [
                e for e in view.elements
                if e.kind == "button" and e.state in ("primary", "secondary")
                and prompt_el.centre[1] < e.centre[1] < after_el.centre[1]
            ]
            if len(pill_cands) == 1:
                pill = pill_cands[0]
                bx, by, bw, bh = pill.box
                pill_text = unicodedata.normalize("NFKC", pill.text).strip()
                m = re.fullmatch(r"(.+?)\s*(\d+)", pill_text)
                if m is not None and bw > 0 and bh > 0:
                    canonical_opt = _match_option_label(ocr_norm.strip_icon_glyphs(m.group(1)))
                    cost_text = norm(m.group(2))
                    half_h = bh / 2
                    if (
                        canonical_opt is not None
                        and cost_text.isdigit()
                        and int(cost_text) > 0
                        and prompt_el.centre[1] < by + half_h * 0.5 < by + bh * 0.75 < after_el.centre[1]
                    ):
                        edits[id(pill)] = [
                            replace(pill, text=canonical_opt, box=(bx, by, bw, half_h)),
                            El("text", (bx, by + half_h, bw, half_h), cost_text),
                        ]
    for e in view.elements:
        if (e.kind == "text" and not e.state and norm(e.text) != SETTINGS_NOTE
                and ocr_norm.match_canonical(e.text, (SETTINGS_NOTE,)) == SETTINGS_NOTE):
            edits[id(e)] = [replace(e, text=SETTINGS_NOTE)]
    header_el = _header_el(view)
    if header_el is not None:
        if norm(header_el.text) != HEADER:
            edits[id(header_el)] = [replace(header_el, text=HEADER)]
        hx, hy, _, hh = header_el.box
        for e in view.elements:
            if _is_above_header_bg_chrome(e, header_el, view.ts):
                edits[id(e)] = []
            elif (
                e.kind == "text" and not e.state
                and hy <= e.centre[1] <= hy + hh
                and e.box[0] <= hx + 0.05 and e.box[2] < 0.06 and e.box[3] < 0.04
                and norm(e.text) and not re.search(r"[0-9A-Za-z\u3040-\u30ff\u4e00-\u9fff]", norm(e.text))
            ):
                edits[id(e)] = []
        # Under Unity's modal backdrop blur, the top-left `特別指導` card, `-NN` pill, and
        # `P` coin can segment into one tall/wide secondary button whose OCR drops the
        # blurred `-NN` digits and leaves only `"P"`. Because its tall merged box shifts
        # `cy` above the top-center HUD balance, Rust `guard_check_training`'s `aligned(hud, p)`
        # rejects it even though `currency == None` is valid. Drop only that sole above-header
        # merged top-left `"P"` secondary button when no above-header debit projection exists.
        above_p = [
            e for e in view.elements
            if id(e) not in edits
            and e.box[1] + e.box[3] < hy
            and norm(e.text) == "P"
        ]
        above_proj = [
            e for e in view.elements
            if id(e) not in edits
            and e.box[1] + e.box[3] < hy
            and (
                norm(e.text).startswith(("-", "−"))
                or bool(re.fullmatch(r"\*\d+P?", norm(e.text)))
            )
        ]
        if len(above_p) == 1 and not above_proj:
            p_el = above_p[0]
            px, py, pw, ph = p_el.box
            if p_el.kind == "button" and p_el.state == "secondary":
                hud_cands = _above_header_balance_cands(view, header_el)
                if (
                    len(hud_cands) == 1
                    and hud_cands[0].kind == "text"
                    and 0.28 <= hud_cands[0].centre[0] <= 0.72
                ):
                    hud_el = hud_cands[0]
                    if (
                        px + pw < hud_el.box[0]
                        and 0.0 <= hud_el.box[0] - (px + pw) <= 0.15
                        and py <= hud_el.centre[1] <= py + ph
                        and ph > hud_el.box[3]
                        and abs(hud_el.centre[1] - p_el.centre[1]) >= hud_el.box[3] / 2
                    ):
                        edits[id(p_el)] = []
                elif (
                    not hud_cands
                    and prompt_el is not None
                    and px + pw < prompt_el.centre[0]
                    and pw >= 0.10
                    and ph >= 0.08
                ):
                    edits[id(p_el)] = []
    if (base.startswith("一") and norm(tile.text) == base[1:]
            and training.card_title(tile.text) in (None, base)
            and norm(title.text) == norm(name)):
        edits[id(tile)] = [replace(tile, text=base)]
    for e in text:
        if e is not title and id(e) not in edits and training.is_stat_pictogram(e, [title], tile):
            edits[id(e)] = []
    stamina_costs = training._entry_stamina_costs(entry)
    tile_stamina = [
        e for e in view.elements
        if id(e) not in edits and training.is_tile_stamina_cost_badge(e, tile, stamina_costs)
    ]
    if len(tile_stamina) == 1:
        badge = tile_stamina[0]
        raw_badge = norm(badge.text)
        digits = raw_badge.lstrip("-−")
        bx, by, bw, bh = badge.box
        tw = tile.box[2]
        if len(raw_badge) > len(digits) > 0 and tw > 0:
            # Stripping the leading `-` leaves the right-aligned digit(s) narrower than
            # the combined `-N` OCR box (which can exceed 0.25*tw on small tiles).
            nw = max(bw * (len(digits) / len(raw_badge)), min(bw, 0.05 * tw))
            badge_box = (bx + (bw - nw), by, nw, bh)
        else:
            badge_box = badge.box
        edits[id(badge)] = [replace(badge, text=digits, box=badge_box)]
    tile_zero_stamina = [
        e for e in view.elements
        if id(e) not in edits and training.is_tile_zero_stamina_badge(e, tile, entry)
    ]
    if len(tile_zero_stamina) == 1:
        edits[id(tile_zero_stamina[0])] = []
    effects = {norm(line) for variant in entry["variants"] for line in variant["lines"]}

    def _match_effect(candidate: str) -> str | None:
        if candidate in effects:
            return candidate
        cand = ocr_norm.match_canonical(candidate, effects)
        return cand if cand and supply.effect_matches(candidate, cand) else None

    icon_fragments = [
        e for e in view.elements
        if id(e) not in edits
        and training.is_preview_text_icon(e)
        and e.box[0] >= right
        and preview_bottom is not None
        and title.box[1] < e.centre[1] < preview_bottom
    ]
    raw_fragments = sorted(
        [*(e for e in text[text.index(title)+1:] if id(e) not in edits), *icon_fragments],
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    rows = training.group_preview_rows(raw_fragments)
    typ_h = (
        sorted(e.box[3] for e in raw_fragments)[(len(raw_fragments) - 1) // 2]
        if raw_fragments
        else 0.0
    )
    normal_rows = [
        [e for e in row if e.box[3] <= 1.6 * typ_h]
        for row in rows
        if any(e.box[3] <= 1.6 * typ_h for e in row)
    ]
    row_idx = {id(e): ri for ri, row in enumerate(rows) for e in row}
    row_span = [
        (
            sorted(p.centre[1] for p in row)[len(row) // 2],
            sorted(p.box[3] for p in row)[(len(row) - 1) // 2],
        )
        for row in rows
    ]
    fragments = [e for row in rows for e in row]
    for i, first in enumerate(fragments):
        if id(first) in edits:
            continue
        if first.kind == "text" and training.is_stat_pictogram(first, fragments, tile):
            edits[id(first)] = []
            continue
        joined = norm(first.text)
        if joined == "重複不可レッスン中1回":
            trimmed_box = (
                training.trim_tall_icon_box(first, normal_rows, typ_h)
                if first.kind == "icon"
                else first.box
            )
            edits[id(first)] = [
                replace(first, kind="text", text=w, box=trimmed_box)
                for w in ("重複不可", "レッスン中1回")
            ]
            continue
        if joined in ("重複不可", "レッスン中1回"):
            if first.kind == "icon":
                trimmed_box = training.trim_tall_icon_box(first, normal_rows, typ_h)
                edits[id(first)] = [replace(first, kind="text", text=joined, box=trimmed_box)]
            continue
        if joined in effects:
            if first.kind == "icon":
                trimmed_box = training.trim_tall_icon_box(first, normal_rows, typ_h)
                edits[id(first)] = [replace(first, kind="text", text=joined, box=trimmed_box)]
            continue
        if (target := ocr_norm.match_canonical(first.text, effects)) and supply.effect_matches(first.text, target):
            trimmed_box = (
                training.trim_tall_icon_box(first, normal_rows, typ_h)
                if first.kind == "icon"
                else first.box
            )
            edits[id(first)] = [replace(first, kind="text", text=target, box=trimmed_box)]
            continue
        if (stripped := training.strip_inline_stat_icons(joined)) != joined:
            target = _match_effect(stripped)
            if target is not None:
                trimmed_box = (
                    training.trim_tall_icon_box(first, normal_rows, typ_h)
                    if first.kind == "icon"
                    else first.box
                )
                edits[id(first)] = [replace(first, kind="text", text=target, box=trimmed_box)]
                continue
        # Drop a tiny 1-char OCR misread of an inline stat pictogram
        # (e.g. 'の' or '6' from the thumbs-up diamond) sitting directly left of a
        # catalogued effect line (or the start of a wrapped catalogued effect line)
        # on the same visual baseline.
        if (first.kind == "text" and len(joined) == 1 and joined not in ("+", "-", "−", "0")
                and first.box[2] < 0.48 * tile.box[2] and first.box[3] < 0.48 * tile.box[3]
                and (preview_bottom is None or first.centre[1] < preview_bottom)):
            def _starts_catalog_effect(peer_text: str) -> bool:
                if peer_text in effects:
                    return True
                cand = ocr_norm.match_canonical(peer_text, effects)
                if cand and supply.effect_matches(peer_text, cand):
                    return True
                return len(peer_text) >= 2 and any(eff.startswith(peer_text) for eff in effects)

            if any(
                id(peer) not in edits
                and peer is not first
                and abs(peer.centre[1] - first.centre[1]) <= max(first.box[3], peer.box[3]) / 2
                and first.centre[0] < peer.centre[0]
                and -0.35 * first.box[2] <= peer.box[0] - (first.box[0] + first.box[2]) <= 1.2 * first.box[2]
                and _starts_catalog_effect(pn := norm(peer.text))
                and not any(eff.startswith(joined + pn) for eff in effects)
                for peer in fragments
            ):
                edits[id(first)] = []
                continue
        prev = first
        best_match: tuple[int, str] | None = None
        joined_clean = training.strip_inline_stat_icons(
            ocr_norm.strip_icon_glyphs(joined, strip_p=False)
        )
        for j, nxt in enumerate(fragments[i+1:i+6], i+1):
            if id(nxt) in edits or (nxt.kind == "text" and training.is_stat_pictogram(nxt, fragments, tile)):
                break
            nxt_norm = norm(nxt.text)
            if nxt_norm in effects or nxt_norm in ("重複不可", "レッスン中1回", "重複不可レッスン中1回"):
                break
            pr, nr = row_idx[id(prev)], row_idx[id(nxt)]
            if nr < pr or nr > pr + 1:
                break
            if nr == pr + 1 and row_span[nr][0] - row_span[pr][0] > 1.8 * max(row_span[pr][1], row_span[nr][1]):
                break
            joined += nxt_norm
            joined_clean += training.strip_inline_stat_icons(
                ocr_norm.strip_icon_glyphs(nxt_norm, strip_p=False)
            )
            target = _match_effect(joined)
            if target is None and joined_clean != joined:
                target = _match_effect(joined_clean)
            if target is None:
                joined_stripped = training.strip_inline_stat_icons(joined_clean)
                if joined_stripped != joined_clean:
                    target = _match_effect(joined_stripped)
            if target is not None:
                best_match = (j, target)
            prev = nxt
        if best_match is not None:
            end_j, target = best_match
            merged_box = first.box
            leading_icon_glyph = (
                first.kind == "text"
                and len(norm(first.text)) == 1
                and not target.startswith(norm(first.text))
            )
            if first.kind == "icon" or leading_icon_glyph:
                text_parts = [p for p in fragments[i+1:end_j+1] if p.kind == "text"]
                anchor_row = (
                    row_idx[id(text_parts[0])]
                    if (leading_icon_glyph and text_parts)
                    else row_idx[id(first)]
                )
                same_row_texts = [p for p in text_parts if row_idx[id(p)] == anchor_row]
                if same_row_texts:
                    ry0 = min(p.box[1] for p in same_row_texts)
                    ry1 = max(p.box[1] + p.box[3] for p in same_row_texts)
                    rx0 = (
                        min(p.box[0] for p in same_row_texts)
                        if leading_icon_glyph
                        else min(first.box[0], *(p.box[0] for p in same_row_texts))
                    )
                    rx1 = (
                        max(p.box[0] + p.box[2] for p in same_row_texts)
                        if leading_icon_glyph
                        else max(first.box[0] + first.box[2], *(p.box[0] + p.box[2] for p in same_row_texts))
                    )
                    merged_box = (rx0, ry0, rx1 - rx0, ry1 - ry0)
                elif first.kind == "icon":
                    merged_box = training.trim_tall_icon_box(first, normal_rows, typ_h)
            edits[id(first)] = [replace(first, kind="text", text=target, box=merged_box)]
            for part in fragments[i+1:end_j+1]:
                edits[id(part)] = []
            # When an inline stat icon + single wrap-tail kana (e.g. `[やる気icon] や` in
            # `好印象が3以上の場合、やる気+4`) is misclassified by perception as a tiny 1-char
            # `button` at the right edge of the pre-wrap row (and OCR may misread `や` as a
            # single CJK glyph such as `书`), drop that orphan wrap-tail button once the
            # wrapped line has merged into the exact catalogued effect.
            first_row = row_idx[id(first)]
            pre_parts = [p for p in fragments[i:end_j+1] if row_idx[id(p)] == first_row]
            post_parts = [p for p in fragments[i:end_j+1] if row_idx[id(p)] > first_row]
            if pre_parts and post_parts:
                pre_text = "".join(norm(p.text) for p in pre_parts)
                post_text = "".join(norm(p.text) for p in post_parts)
                if (
                    len(target) == len(pre_text) + len(post_text) + 1
                    and target.startswith(pre_text)
                    and target.endswith(post_text)
                    and "\u3040" <= target[len(pre_text)] <= "\u30ff"
                ):
                    last_pre = max(pre_parts, key=lambda p: p.box[0] + p.box[2])
                    wrap_btns = [
                        btn for btn in view.elements
                        if id(btn) not in edits
                        and btn.kind == "button"
                        and len(bt := norm(btn.text)) == 1
                        and not re.search(r"[0-9A-Za-z+\-−%→←↑↓×]", bt)
                        and btn.box[0] > right
                        and title.centre[1] < btn.centre[1]
                        and (preview_bottom is None or (btn.centre[1] < preview_bottom and btn.box[1] + btn.box[3] <= preview_bottom))
                        and btn.box[2] < 0.50 * tile.box[2]
                        and btn.box[3] < 0.45 * tile.box[3]
                        and (execute_el is None or (btn.box[2] < 0.40 * execute_el.box[2] and btn.box[3] < 0.65 * execute_el.box[3]))
                        and abs(btn.centre[1] - last_pre.centre[1]) < last_pre.box[3] / 2
                        and last_pre.centre[0] < btn.centre[0]
                        and -0.02 <= btn.box[0] - (last_pre.box[0] + last_pre.box[2]) <= 0.60 * tile.box[2]
                    ]
                    if len(wrap_btns) == 1:
                        edits[id(wrap_btns[0])] = []
    elements = [part for e in view.elements for part in edits.get(id(e), [e])]
    return replace(view, elements=elements)


def provable_option(entry, prev_counts, step_or_next):
    """True when a 1-step training transition satisfies Rust guard_check_training."""
    if not isinstance(entry, dict) or not entry:
        return False
    next_picks = list(step_or_next["next_picks"]) if isinstance(step_or_next, dict) else list(step_or_next)
    prev_list = list(prev_counts)
    if any(type(v) is not int or v < 0 for v in (*prev_list, *next_picks)):
        return False
    mod = _rust.load()
    return mod.training_provable_option(
        json.dumps(entry, ensure_ascii=False),
        prev_list,
        next_picks,
        bool(getattr(mod, "TRAINING_ZERO_TILE", False)),
    )


def provable_step(name, state, step):
    """True when `step` on `name` can pass Rust `guard_check_training`."""
    from gk.agent import produce as p
    from gk.exam import customs

    if not typed_guard():
        return True
    if not name or not step:
        return False
    entry = p._custom_entry_for_card(name, customs.master_customs())
    if not entry:
        return False
    cur_picks = p._current_custom_pick_counts(entry, (state.custom_cards or {}).get(name))
    return provable_option(entry, cur_picks, step)


def cancel_control(view, state, option, frame=None):
    """Return the verified secondary cancel button on an unprovable training modal."""
    from gk.agent import produce as p

    view = receipt_lines(view)
    name = state.tokubetsu_target_card
    cost = option.get("cost") if isinstance(option, dict) else None
    if (not name or not confirmed_visit(state) or not state.campaign_origin
            or not state.tokubetsu_selected_slot or not isinstance(cost, int) or cost <= 0
            or view.dialog or p.inspect_produce_screen(view).danger.dangerous):
        return None
    header, prompt, effect, title, execute = (
        _only(view, k) for k in (HEADER, PROMPT, norm(option["option_label"]), "実行後", "実行する")
    )
    if not all((header, prompt, effect, title, execute)):
        return None
    if (execute.kind != "button" or execute.state != "primary"
            or not header.centre[1] < prompt.centre[1] < effect.centre[1] < title.centre[1] < execute.centre[1]):
        return None
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if (len(tiles) != 1 or resolve.card_key(tiles[0].text) not in (name, name.removesuffix("+"))
            or not title.centre[1] < tiles[0].centre[1] < execute.centre[1]):
        return None
    if frame is not None and training.tile_evidence(frame, tiles[0]) != (True, False):
        return None
    cancel = [
        e for e in view.all("button")
        if norm(e.text) in ("メキャンセル", "キャンセル", "Xキャンセル", "×キャンセル")
        and e.state == "secondary"
        and e.centre[0] < execute.centre[0]
        and abs(e.centre[1] - execute.centre[1]) < execute.box[3] / 2
    ]
    return cancel[0] if len(cancel) == 1 else None


def _balance_row(view, title, execute):
    """Locate the `(from_el, to_el, row_top, row_cy)` balance transition row via Rust."""
    hit = _rust.load().training_find_balance_row(view, title.centre[1], execute.centre[1])
    if hit is None:
        return None
    from_idx, to_idx, row_top, row_cy = hit
    return view.elements[from_idx], view.elements[to_idx], row_top, row_cy


def verify(view, state, option, frame):
    from gk.agent import produce as p

    if not typed_guard():
        return None
    view = receipt_lines(view)
    name, cost = state.tokubetsu_target_card, option["cost"]
    if (not state.campaign_origin or not confirmed_visit(state)
            or not name or name not in state.deck or not state.tokubetsu_selected_slot
            or not provable_step(name, state, option)
            or state.tokubetsu_target_option != option["option_label"]
            or state.tokubetsu_pending_variant != option["record"] or state.tokubetsu_pending_cost != cost
            or cost <= 0 or cost > state.p_points or frame is None or view.dialog
            or p.inspect_produce_screen(view).danger.dangerous):
        return None
    header, prompt, effect, title, execute = (
        _only(view, k) for k in (HEADER, PROMPT, norm(option["option_label"]), "実行後", "実行する"))
    if not all((header, prompt, effect, title, execute)):
        return None
    row = _balance_row(view, title, execute)
    if row is None:
        return None
    from_el, to_el, row_top, row_cy = row
    if (execute.kind != "button" or execute.state != "primary"
            or not ((effect.kind == "button" and effect.state in ("primary", "secondary"))
                    or (effect.kind == "text" and not effect.state))
            or not header.centre[1] < prompt.centre[1] < effect.centre[1] < title.centre[1]
            < row_cy < execute.centre[1]):
        return None
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    measured=_measured_cost(view,state,option,frame)
    lines=option["variant"]["lines"][1:] if measured else option["variant"]["lines"]
    if (len(tiles) != 1 or resolve.card_key(tiles[0].text) not in (name, name.removesuffix("+"))
            or training.tile_evidence(frame, tiles[0]) != (True, False)
            or not title.centre[1] < tiles[0].centre[1] < row_cy
            or not training._preview_matches(view, tiles[0], name, lines, row_top, cost_icon=bool(measured))):
        return None
    fees = [norm(e.text) for e in view.elements if e.kind == "text" and e.text.isdigit()
            and prompt.centre[1] < e.centre[1] < title.centre[1] and effect.box[0] <= e.centre[0] <= effect.box[0]+effect.box[2]]
    signed = [e for e in view.elements if norm(e.text).startswith(("-", "−"))]
    blurred_debits = [e for e in view.elements if re.fullmatch(r"\*\d+P?", norm(e.text))]
    projections = signed + blurred_debits
    valid_projection = (
        len(projections) == 0
        or (
            len(projections) == 1
            and projections[0].centre[1] < header.centre[1]
            and norm(projections[0].text).replace("−", "-")
            in (f"-{cost}", f"-{cost}P", f"*{cost}", f"*{cost}P")
        )
    )
    hud_cands = _above_header_balance_cands(view, header)
    hud_ok = not hud_cands or (
        len(hud_cands) == 1 and _hud_balance_matches(hud_cands[0], state.p_points)
    )
    if (fees != [str(cost)] or not valid_projection
            or not hud_ok
            or [norm(from_el.text), norm(to_el.text)] != [str(state.p_points), str(state.p_points-cost)]):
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


class SupersededTrainingChoiceError(ValueError):
    """Raised when a verified training debit modal is no longer the leading option."""


def authorize(state, first, later, frame, deals, *, first_frame=None, cache=None):
    """Bind a newly ranked training choice to two independent views of this debit."""
    from gk.agent import produce as p

    state.training_authorization = None
    state.training_cancel_authorization = None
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
    budget_deals = training.training_deals(deals, terminal_version=getattr(state, "terminal_version", 0))
    affordable = [
        s for s in p._training_steps(state.tokubetsu_target_card, state)
        if s["cost"] <= state.p_points and provable_step(state.tokubetsu_target_card, state, s)
    ]
    if state.terminal_version:
        from gk.agent import terminal

        token = (
            terminal._session.set({"cache": cache, "keys": [], "fresh": False, "miss": False})
            if cache is not None else None
        )
        try:
            quote = p._rank_training(state.to_state_cfg(), state.tokubetsu_target_card,
                                     affordable, {"ranked": []}, budget_deals, state=state)
        finally:
            if token is not None:
                terminal._session.reset(token)
    else:
        quote = p._rank_training(state.to_state_cfg(), state.tokubetsu_target_card,
                                 affordable, {"ranked": []}, budget_deals)
    if not quote or quote[0]["record"] != step["record"]:
        raise SupersededTrainingChoiceError("training choice no longer leads")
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
    """The last actual control input. Ignore polling frames and unexecuted stop events, never look past an unrelated action."""
    for rows in (state.history, state.prior_history):
        for event in reversed(rows):
            if not event.get("planned_tap") or event.get("reason"):
                continue
            if event.get("week") != state.week or event.get("screen") != "consult":
                return None
            decision = (event.get("recommendation") or {}).get("best") or {}
            if event.get("training") or decision.get("kind") == "ack_custom_receipt":
                return decision
            return None
    return None


def _opening_debit(view: View, option: str | None) -> bool:
    """Recognize the sliding panel for waiting only, never as a receipt."""
    # The outgoing picker can merge into the header before the footer enters
    # the frame. Keep this separate from present() and its strict header check.
    if not option or any(norm(e.text) == "実行する" for e in view.elements):
        return False
    headers = [e for e in view.elements if e.kind in ("button", "text") and norm(e.text).endswith(HEADER)]
    prompt = _only(view, PROMPT)
    choice = _only(view, norm(option))
    after = _only(view, "実行後")
    return bool(
        len(headers) == 1 and prompt and choice and after
        and headers[0].cy < prompt.cy < choice.cy < after.cy
    )


def transition_wait(state, view):
    """Never spend twice or progress past a missing completion overlay."""
    from gk.agent import day_reset, produce as p

    if (
        p._campaign_reopen(view)
        or p._has_system_interrupt_text(view)
        or day_reset.interruption(view) is not None
        or p.inspect_produce_screen(view).kind in (
            "lobby", "scenario_select", "setup_modal", "setup_wizard",
        )
    ):
        return None
    previous = last_training_action(state)
    if not previous:
        return None
    consult = p.parse_consult_screen(view)
    in_consult_ui = (
        consult.is_tokubetsu_shido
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
        # A delayed picker or opening panel cannot confirm anything. Keep only
        # the unspent choice, subject to the original time and balance checks.
        proof = state.tokubetsu_pending_confirm
        if (
            proof[0] == "tap_customize_confirm"
            and 0 <= view.ts - proof[1] <= 30
            and state.p_points == proof[2]
            and (
                not view.elements
                or (
                    not view.dialog
                    and (
                        _only(view, "カスタマイズメニュー")
                        or consult.is_custom_picker
                        or _opening_debit(view, state.tokubetsu_target_option)
                    )
                )
            )
        ):
            return "await training debit after selection"
    return None


def _incomplete_debit(view, state=None):
    """Missing fixed layout labels or blurred HUD balance require fresh/2x OCR."""
    header_el = _header_el(view)
    labels = {norm(e.text) for e in view.elements}
    if view.dialog or header_el is None:
        return False
    if not {PROMPT, "実行後", "実行する"} <= labels:
        return True
    if "→" not in labels:
        title_el = _only(view, "実行後")
        execute_el = _only(view, "実行する")
        if title_el is None or execute_el is None or _balance_row(view, title_el, execute_el) is None:
            return True
    cands = _above_header_balance_cands(view, header_el)
    if cands:
        if len(cands) != 1:
            return True
        if state is not None:
            if not _hud_balance_matches(cands[0], state.p_points):
                return True
        elif not (
            norm(cands[0].text).isdigit()
            or (
                cands[0].kind == "text"
                and 0.28 <= cands[0].centre[0] <= 0.72
                and _fold_blurred_hud_digits(norm(cands[0].text)) is not None
            )
        ):
            return True
    return False


def _preview_row_top(view):
    arrow = _only(view, "→")
    if arrow is not None:
        return arrow.box[1]
    title_el = _only(view, "実行後")
    execute_el = _only(view, "実行する")
    if title_el is None or execute_el is None:
        return None
    row = _balance_row(view, title_el, execute_el)
    return row[2] if row is not None else None


def _preview_needs_2x(view, state=None, frame=None) -> bool:
    """True only when 1x OCR preview text fails to verify or match a known card variant."""
    if state is not None and frame is not None:
        try:
            step = quoted_step(state)
        except (KeyError, ValueError, TypeError, AttributeError):
            step = None
        if step is not None and verify(view, state, step, frame):
            return False
    cleaned = receipt_lines(view)
    row_top = _preview_row_top(cleaned)
    tiles = [e for e in cleaned.all("tile") if e.tile_class == "card"]
    if row_top is None or len(tiles) != 1 or tiles[0].centre[1] >= row_top:
        return False
    tile = tiles[0]
    from gk.exam import customs

    catalog = customs.master_customs()
    right_texts = [
        e for e in cleaned.elements
        if e.kind == "text" and e.centre[0] > tile.box[0] + tile.box[2]
        and tile.box[1] - 0.1 * tile.box[3] < e.centre[1] < row_top
    ]
    titles = [e for e in right_texts if (n := training.card_title(e.text)) and customs.fold(n) in catalog]
    if len(titles) != 1:
        return True
    name = training.card_title(titles[0].text)
    entry = catalog[customs.fold(name)]
    return not any(
        training._preview_matches(cleaned, tile, name, variant["lines"], row_top)
        for variant in entry.get("variants") or ()
        if variant.get("lines")
    )


async def enrich_view(run, view, frame, state=None):
    """Recover 1x-misread blurred HUD balance, 1x-dropped `→`, or unreadable preview lines via 2x cropped OCR."""
    import asyncio
    from dataclasses import replace
    import cv2

    if not present(view) or view.dialog or frame is None or not hasattr(frame, "shape"):
        return view
    reader = getattr(getattr(run, "service", None), "reader", None)
    if reader is None:
        return view
    H, W = frame.shape[:2]
    header_el = _header_el(view)
    if header_el is not None:
        cands = _above_header_balance_cands(view, header_el)
        if (len(cands) == 1 and cands[0].kind == "text" and not norm(cands[0].text).isdigit()
                and not (state is not None and _hud_balance_matches(cands[0], state.p_points))
                and (re.search(r"\d", norm(cands[0].text)) or _fold_blurred_hud_digits(norm(cands[0].text)) is not None)
                and 1 <= len(norm(cands[0].text)) <= 6):
            target = cands[0]
            x, y, w, h = target.box
            rx0 = max(0, int((x - w * 0.30) * W))
            rx1 = min(W, int((x + w * 1.30) * W))
            ry0 = max(0, int((y - h * 0.40) * H))
            ry1 = min(H, int((y + h * 1.40) * H))
            if rx1 - rx0 >= 8 and ry1 - ry0 >= 4:
                import numpy as np

                crop = frame[ry0:ry1, rx0:rx1]

                def _deconv_rl(img, sigma: float, iters: int = 15):
                    f = img.astype(np.float32) / 255.0 + 1e-4
                    est = f.copy()
                    k = max(3, int(round(sigma * 3)) | 1)
                    for _ in range(iters):
                        conv = cv2.GaussianBlur(est, (k, k), sigma) + 1e-4
                        est = np.clip(est * cv2.GaussianBlur(f / conv, (k, k), sigma), 1e-4, 1.0)
                    return (est * 255.0).astype(np.uint8)

                for cand_crop in (crop, _deconv_rl(crop, 3.0), _deconv_rl(crop, 2.0)):
                    up = cv2.resize(cand_crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
                    padded = cv2.copyMakeBorder(up, 24, 24, 24, 24, cv2.BORDER_REPLICATE)
                    out = await asyncio.to_thread(reader, padded)
                    hits = [
                        norm(e.get("text") or "")
                        for e in (out.get("elements") or [])
                        if norm(e.get("text") or "").isdigit()
                    ]
                    if len(hits) == 1 and (state is None or hits[0] == str(state.p_points)):
                        view = replace(
                            view,
                            elements=[replace(e, text=hits[0]) if e is target else e for e in view.elements],
                        )
                        break
    if not _only(view, "→"):
        nums = sorted(
            (e for e in view.elements if norm(e.text).isdigit() and 0.55 <= e.centre[1] <= 0.78),
            key=lambda e: e.centre[0],
        )
        if len(nums) == 2:
            left, right = nums
            row_h = max(left.box[3], right.box[3])
            if left.box[0] < right.box[0] and abs(left.centre[1] - right.centre[1]) < row_h / 2:
                rx0 = max(0, int(min(left.box[0], right.box[0]) * W))
                rx1 = min(W, int(max(left.box[0] + left.box[2], right.box[0] + right.box[2]) * W))
                ry0 = max(0, int(min(left.box[1], right.box[1]) * H))
                ry1 = min(H, int(max(left.box[1] + left.box[3], right.box[1] + right.box[3]) * H))
                if rx1 - rx0 >= 10 and ry1 - ry0 >= 4:
                    scale = 2.0
                    pad = 16
                    up = cv2.resize(frame[ry0:ry1, rx0:rx1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
                    padded = cv2.copyMakeBorder(up, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
                    out = await asyncio.to_thread(reader, padded)
                    els = out.get("elements") or []
                    left_hits = [e for e in els if norm(e.get("text") or "") == norm(left.text)]
                    right_hits = [e for e in els if norm(e.get("text") or "") == norm(right.text)]
                    arrows = [e for e in els if norm(e.get("text") or "") == "→"]
                    if len(left_hits) == 1 and len(right_hits) == 1 and len(arrows) == 1:
                        lbox, rbox, abox = left_hits[0]["box"], right_hits[0]["box"], arrows[0]["box"]
                        lcx = lbox[0] + lbox[2] / 2
                        rcx = rbox[0] + rbox[2] / 2
                        acx = abox[0] + abox[2] / 2
                        if lcx < acx < rcx:
                            ph, pw = padded.shape[:2]
                            fx = (rx0 + (abox[0] * pw - pad) / scale) / W
                            fw = (abox[2] * pw / scale) / W
                            fcy = (ry0 + ((abox[1] + abox[3] / 2) * ph - pad) / scale) / H
                            fh = max((abox[3] * ph / scale) / H, row_h)
                            fx = max(0.0, min(1.0 - max(fw, 0.01), fx))
                            fy = max(0.0, min(1.0 - fh, fcy - fh / 2))
                            if left.centre[0] < fx + fw / 2 < right.centre[0]:
                                arrow_el = El("button", (fx, fy, fw, fh), "→", state="secondary")
                                view = replace(view, elements=[*view.elements, arrow_el])
    row_top = _preview_row_top(view)
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if (row_top is not None and len(tiles) == 1 and tiles[0].centre[1] < row_top
            and _preview_needs_2x(view, state, frame)):
        from gk.agent import road
        tile = tiles[0]
        tile_right = tile.box[0] + tile.box[2]
        preview_top = max(0.0, tile.box[1] - 0.1 * tile.box[3])
        rx = max(0, int(tile_right * W))
        ry = max(0, int(preview_top * H))
        rw = W - rx
        rh = min(H, int(row_top * H)) - ry
        if rw >= 16 and rh >= 16:
            ocr_out = await road.ocr_regions(run, frame, {"preview": (rx, ry, rw, rh, 2)})
            preview_texts = [
                El("text", (bx / W, by / H, bw / W, bh / H), item["text"])
                for item in ocr_out.get("preview") or ()
                for bx, by, bw, bh in [item["box"]]
                if item.get("text") and bw > 0 and bh > 0
            ]
            if preview_texts:
                kept = [
                    e for e in view.elements
                    if not (e.kind in ("text", "icon") and e.centre[0] > tile_right and preview_top < e.centre[1] < row_top)
                ]
                candidate = replace(view, elements=[*kept, *preview_texts])
                if not _preview_needs_2x(candidate, state, frame):
                    view = candidate
    return view


async def continue_review(run, state, first, deals):
    """A pending selection can open a debit review once, never repeat a payment."""
    proof, state.tokubetsu_pending_confirm = state.tokubetsu_pending_confirm, None
    if (not proof or proof[0] != "tap_customize_confirm" or not 0 < first.ts - proof[1] <= 30
            or state.p_points != proof[2]):
        return first
    first_frame = await run.frame()
    first = await enrich_view(run, first, first_frame, state=state)
    if _incomplete_debit(first, state):
        state.tokubetsu_pending_confirm = proof
        return first
    later = await run.scene(lambda v: v.ts > first.ts, "verify selected training debit")
    if not first.ts < later.ts <= proof[1] + 30:
        return first
    later_frame = await run.frame()
    later = await enrich_view(run, later, later_frame, state=state)
    try:
        if _incomplete_debit(later, state):
            if verify(first, state, quoted_step(state), first_frame):
                state.tokubetsu_pending_confirm = proof
            return later
        try:
            await authorize_async(run, state, first, later, later_frame, deals, first_frame=first_frame)
            return later
        except SupersededTrainingChoiceError:
            raise
        except ValueError:
            # If `first` was captured mid-animation or with a transient OCR drop while
            # `later` is already a verified modal, settle once with a fresh third capture
            # rather than permanently burning `proof` on the animating first frame.
            step = quoted_step(state)
            if verify(later, state, step, later_frame) is None:
                return first
            third = await run.scene(lambda v: v.ts > later.ts, "verify settled training debit")
            if not later.ts < third.ts <= proof[1] + 30:
                return first
            third_frame = await run.frame()
            third = await enrich_view(run, third, third_frame, state=state)
            if _incomplete_debit(third, state):
                state.tokubetsu_pending_confirm = proof
                return third
            first, first_frame, later, later_frame = later, later_frame, third, third_frame
            await authorize_async(run, state, first, later, later_frame, deals, first_frame=first_frame)
            return later
    except SupersededTrainingChoiceError:
        step = quoted_step(state)
        cancel_first = cancel_control(first, state, step, first_frame)
        cancel_later = cancel_control(later, state, step, later_frame)
        if (
            cancel_first is None
            or cancel_later is None
            or any(
                abs(cancel_first.centre[i] - cancel_later.centre[i]) > cancel_later.box[i + 2] / 10
                for i in (0, 1)
            )
        ):
            return first
        state.training_cancel_authorization = (later.ts, cancel_later.centre)
        return later
    except (KeyError, ValueError, TypeError):
        return first


async def plan(run, view, state, report):
    from gk.agent import produce as p

    authorization, state.training_authorization = state.training_authorization, None
    cancel_auth = getattr(state, "training_cancel_authorization", None)
    state.training_cancel_authorization = None
    report.update(screen="consult", screen_info={"cues":[HEADER], "summary":HEADER}, planned_tap=None)
    if not authorization or authorization[0] != view.ts or not present(view):
        if (not authorization and present(view) and state.tokubetsu_target_card
                and state.tokubetsu_pending_variant):
            try:
                step = quoted_step(state)
            except (KeyError, ValueError, TypeError, AttributeError):
                step = None
            if step is not None and cancel_auth and cancel_auth[0] == view.ts:
                frame = await run.frame() if hasattr(run, "frame") else None
                cancel = cancel_control(view, state, step, frame)
                if cancel is not None and cancel.centre == cancel_auth[1]:
                    reason = f"cancel superseded training {state.tokubetsu_target_card} {step['option_label']}"
                    report["parsed"]["training"] = {"budget": state.p_points, "deck_size": len(state.deck)}
                    report["recommendation"] = {
                        "best": {
                            "kind": "cancel_superseded_training",
                            "target": state.tokubetsu_target_card,
                            "option": step["option_label"],
                            "reason": reason,
                        },
                        "options": [],
                    }
                    report["planned_tap"] = {
                        "label": cancel.text,
                        "point": list(cancel.centre),
                        "reason": reason,
                        "allow_cancel": True,
                    }
                    return report
            if step is not None and not provable_step(state.tokubetsu_target_card, state, step):
                frame = await run.frame() if hasattr(run, "frame") else None
                cancel = cancel_control(view, state, step, frame)
                if cancel is not None:
                    reason = f"cancel unprovable training {state.tokubetsu_target_card} {step['option_label']}"
                    report["parsed"]["training"] = {"budget": state.p_points, "deck_size": len(state.deck)}
                    report["recommendation"] = {
                        "best": {
                            "kind": "cancel_unprovable_training",
                            "target": state.tokubetsu_target_card,
                            "option": step["option_label"],
                            "reason": reason,
                        },
                        "options": [],
                    }
                    report["planned_tap"] = {
                        "label": cancel.text,
                        "point": list(cancel.centre),
                        "reason": reason,
                        "allow_cancel": True,
                    }
                    return report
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


def _success_lines(view):
    from dataclasses import replace

    return [
        replace(view.elements[idx], text=joined) if joined is not None else view.elements[idx]
        for idx, joined in _rust.load().training_success_matches(view)
    ]


def success(view):
    return bool(_success_lines(view))


def _only_hud_balance(view, amount: int):
    """Return the sole top-center HUD P-point balance matching `amount` (never bottom option prices)."""
    target = str(amount)
    hud_hits = [
        e for e in view.elements
        if e.kind in ("text", "button")
        and e.centre[1] < 0.15
        and 0.28 <= e.centre[0] <= 0.72
        and norm(e.text) == target
    ]
    return hud_hits[0] if len(hud_hits) == 1 else None


def collect(view, state):
    """The completion popup still shows the previous preview's P balance underneath."""
    from gk.agent import produce as p

    report = {"screen":"consult", "screen_info":{"cues":[SUCCESS_SUFFIX], "summary":SUCCESS_SUFFIX},
              "parsed":{}, "planned_tap":None}
    wait = lambda: p._training_wait(report, "await exact training completion")
    actions = _executed_actions(state)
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
    from gk.exam import customs

    entry = p._custom_entry_for_card(name, customs.master_customs())
    stamina_costs = training._entry_stamina_costs(entry)
    ignored_stamina: set[int] = set()
    for tile in view.all("tile"):
        if tile.tile_class != "card":
            continue
        tile_matches = [
            e for e in view.elements
            if training.is_tile_stamina_cost_badge(e, tile, stamina_costs)
        ]
        if len(tile_matches) == 1:
            ignored_stamina.add(id(tile_matches[0]))
    matches = [e for e in _success_lines(view) if norm(e.text) == norm(name + SUCCESS_SUFFIX)]
    line = matches[0] if len(matches) == 1 else None
    signed = [
        norm(e.text)
        for e in view.elements
        if id(e) not in ignored_stamina and norm(e.text).startswith(("-", "−"))
    ]
    retained = (not signed and decision.get("automatic_preview") and len(actions) >= 2
                and actions[-2]["recommendation"]["best"].get("automatic_preview")
                and actions[-2]["recommendation"]["best"].get("variant") == decision["variant"]
                and actions[-2]["recommendation"]["best"].get("target") == name)
    if (not line or line.kind != "text" or not (retained or signed in ([f"-{cost}"], [f"-{cost}P"]))
            or not (_only_hud_balance(view, before) or (retained and _only_hud_balance(view, before-cost)))
            or not decision.get("option")
            or any(e.kind=="button" and e.state=="primary" and norm(e.text)=="実行する" for e in view.elements)):
        return wait()
    state.custom_receipts[name] = {"variant":dict(decision["variant"]), "slot":list(state.custom_card_slots[name]),
                                   "copies":state.deck.count(name)}
    state.p_points = before-cost
    state.tokubetsu_customize_count = training.visit_count(state)
    report.update(recommendation={"best":{"kind":"ack_custom_receipt","target":name,
                  "cost":cost,"balance":state.p_points,"reason":"training completed"}, "options":[]},
                  planned_tap={"label":line.text, "point":list(line.centre), "reason":"advance verified training result"})
    return report
