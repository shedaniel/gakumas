"""Image evidence and transaction checks for the desktop 特別指導 screens."""
from __future__ import annotations

import copy
import json
import math
import re
import unicodedata

import cv2
import numpy as np

from gk.agent import ocr_norm
from gk.agent.scene import El, View, fix_ocr, norm
from gk.exam import _rust

_RANK_CACHE: dict[tuple, tuple[str | None, float | None, list[dict], dict | None]] = {}
_RANK_CACHE_MAX = 64
# POLICY[DESKTOP-05] Match Rust `SHOP_TRAINING_LCB_Z = 0.5` (`crates/gk-produce/src/sim.rs`)
# so live 特別指導 gates purchases on `delta - 0.5 * se > 0` and avoids low-SNR noise burns.
TRAINING_LCB_Z = 0.5
_MUTATING_CONSULT_KINDS = frozenset({
    "confirm_customize",
    "ack_custom_receipt",
    "confirm_upgrade",
    "confirm_buy",
    "confirm_delete",
    "confirm_change",
    "cancel_superseded_training",
    "cancel_unprovable_training",
})
_DECLINED_PICKER_REASONS = frozenset({
    "no further positive training effect",
    "no provable positive training option",
    "no positive affordable verified training option",
})
_TRAINING_EXIT_LABELS = frozenset({"×終了", "X終了", "メ終了", "終了"})
_EXIT_CONFIRM_HEADER_CUES = ("特別指導終了確認", "相談終了確認")
_EXIT_CONFIRM_PROMPT_CUES = (
    "特別指導を終了しますか",
    "特別指導を終了してよろしいですか",
    "相談を終了しますか",
    "相談を終了してよろしいですか",
)
_EXIT_CONFIRM_EXPLICIT_PP_CUES = ("Pポイント", "Ppt")


def clear_rank_cache() -> None:
    """Clear the lossless in-memory 特別指導 evaluation cache (primarily for tests)."""
    _RANK_CACHE.clear()


def training_lcb_score(delta: float, se: float | None = None) -> float:
    """Return `delta - TRAINING_LCB_Z * se` when `se` is finite and positive, else `delta`.

    Matches `SimState::shop_training_lcb_score` (`SHOP_TRAINING_LCB_Z = 0.5`) in
    `crates/gk-produce/src/sim.rs` so live 特別指導 and the inner simulator agree.
    """
    d = float(delta)
    if isinstance(se, (int, float)) and not isinstance(se, bool):
        s = float(se)
        if math.isfinite(s) and s > 0.0:
            return d - TRAINING_LCB_Z * s
    return d


def rank_training_candidates(
    items: list[tuple[object, float, float | None, int, bool]],
    *,
    is_final_visit: bool = False,
) -> list[tuple[object, float]]:
    """Rank `(payload, delta, se, cost, strictly_dominates_base)` training candidates.

    Applies the standard `training_lcb_score(delta, se) > 0` gate everywhere; at W17
    (`is_final_visit`), when unspent P-points have zero continuation value and no
    candidate clears the LCB gate, falls back to strictly-dominating candidates
    (from Rust `training::rule_strictly_dominates`) ordered by `(delta, -cost)`.
    """
    positive = [
        (training_lcb_score(delta, se), -int(cost), idx, payload, float(delta))
        for idx, (payload, delta, se, cost, _dom) in enumerate(items)
        if training_lcb_score(delta, se) > 0.0
    ]
    if positive:
        positive.sort(key=lambda row: (-row[0], -row[1], row[2]))
        return [(row[3], row[4]) for row in positive]
    if is_final_visit:
        dominating = [
            (float(delta), -int(cost), idx, payload)
            for idx, (payload, delta, _se, cost, dom) in enumerate(items)
            if dom
        ]
        if dominating:
            dominating.sort(key=lambda row: (-row[0], -row[1], row[2]))
            return [(row[3], row[0]) for row in dominating]
    return []


def _canon_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, default=str)


def _training_eval_key(st, name: str, affordable: list[dict], deals: int) -> tuple:
    state_cfg = None
    to_cfg = getattr(st, "to_state_cfg", None)
    if callable(to_cfg):
        try:
            state_cfg = _canon_json(to_cfg())
        except Exception:
            state_cfg = None
    challenge_items = None
    ch_fn = getattr(st, "challenge_items", None)
    if callable(ch_fn):
        try:
            challenge_items = _canon_json(ch_fn())
        except Exception:
            challenge_items = None
    term_ver = int(getattr(st, "terminal_version", 0) or 0)
    effort = ""
    if term_ver > 0:
        from gk.agent import terminal
        effort = terminal.terminal_effort(st)
    cancel_count = sum(
        1
        for ev in (*getattr(st, "prior_history", ()), *getattr(st, "history", ()))
        if isinstance(ev, dict)
        and ev.get("week") == st.week
        and ((ev.get("recommendation") or {}).get("best") or {}).get("kind")
        in ("cancel_superseded_training", "cancel_unprovable_training")
    )
    return (
        getattr(st, "run_id", None),
        st.week,
        st.p_points,
        term_ver,
        effort,
        int(deals),
        name,
        cancel_count,
        state_cfg,
        tuple(st.deck),
        _canon_json(getattr(st, "stats", None) or {}),
        _canon_json(getattr(st, "stat_weights", None) or {}),
        getattr(st, "plan", None),
        getattr(st, "idol", None),
        getattr(st, "difficulty", None),
        getattr(st, "midterm_week", None),
        _canon_json(getattr(st, "midterm_result", None)),
        _canon_json(getattr(st, "growth_reading", None)),
        _canon_json(getattr(st, "challenge_triggers", None)),
        challenge_items,
        _canon_json(getattr(st, "custom_cards", None) or {}),
        _canon_json(getattr(st, "custom_card_slots", None) or {}),
        _canon_json(getattr(st, "custom_receipts", None) or {}),
        tuple(getattr(st, "drinks", ()) or ()),
        tuple(getattr(st, "items", ()) or ()),
        getattr(st, "stamina", None),
        getattr(st, "max_stamina", None),
        tuple((s["step_label"], int(s["cost"]), tuple(s["next_picks"])) for s in affordable),
    )


def _reuse_grid_history_eval(
    st, name: str, affordable: list[dict], deals: int
) -> tuple[str | None, float | None, list[dict], dict | None] | None:
    """Losslessly reuse the grid-screen 特別指導 evaluation from `st.history` when state is unchanged."""
    if not affordable or name in (getattr(st, "custom_cards", None) or {}):
        return None
    by_label = {s["step_label"]: s for s in affordable}
    for event in reversed((*getattr(st, "prior_history", ()), *getattr(st, "history", ()))):
        if not isinstance(event, dict):
            continue
        if event.get("week") != st.week or event.get("p_points") != st.p_points:
            break
        ev_best = ((event.get("recommendation") or {}).get("best") or {})
        kind = ev_best.get("kind")
        if kind in _MUTATING_CONSULT_KINDS:
            break
        if event.get("screen") != "consult":
            continue
        if kind not in ("select_custom_card", "tap_customize", "select_custom_option") or ev_best.get("target") != name:
            continue
        ev_training = event.get("training")
        if not isinstance(ev_training, dict):
            continue
        if ev_training.get("deals") != deals or ev_training.get("budget") != st.p_points:
            continue
        if ev_training.get("deck") != list(st.deck):
            continue
        if int(getattr(st, "terminal_version", 0) or 0) > 0 and not isinstance(ev_training.get("terminal"), dict):
            continue
        ev_stats = event.get("stats")
        if isinstance(ev_stats, dict) and ev_stats != getattr(st, "stats", None):
            continue
        ranked = ev_training.get("ranked")
        if not isinstance(ranked, list):
            continue
        matched: dict[str, dict] = {}
        for row in ranked:
            if not isinstance(row, dict) or row.get("target") != name:
                continue
            cand = row.get("candidate")
            if cand not in by_label:
                continue
            step = by_label[cand]
            delta = row.get("delta_vs_base")
            if (
                row.get("cost") != step["cost"]
                or row.get("effects") != step["record"]["effects"]
                or not isinstance(delta, (int, float))
                or not math.isfinite(float(delta))
            ):
                matched.clear()
                break
            matched[cand] = copy.deepcopy(row)
        if len(matched) != len(by_label):
            continue
        rows = list(matched.values())
        from gk.agent import terminal as _terminal
        is_final = _terminal._is_final_visit_week(st)
        picked = rank_training_candidates(
            [
                (r, float(r["delta_vs_base"]), r.get("se"), int(r["cost"]), bool(r.get("strictly_dominates_base", False)))
                for r in rows
            ],
            is_final_visit=is_final,
        )
        top = picked[0][0] if picked else None
        if top is not None and kind == "select_custom_card" and ev_best.get("step_label") and ev_best.get("step_label") != top["candidate"]:
            continue
        ev_term = ev_training.get("terminal")
        if isinstance(ev_term, dict) and name in ev_term and isinstance(ev_term[name], dict):
            term_report = copy.deepcopy(ev_term[name])
        elif isinstance(ev_term, dict):
            term_report = copy.deepcopy(ev_term)
        else:
            term_report = None
        if top is not None:
            return (top["candidate"], float(top["delta_vs_base"]), rows, term_report)
        return (None, None, rows, term_report)
    return None


def _rank_training_cached(st, name: str, affordable: list[dict], audit: dict, deals: int):
    """Evaluate `affordable` training steps, reusing identical grid/menu evaluations losslessly."""
    from gk.agent import produce, terminal

    if not affordable:
        return None
    if produce._rank_training is not produce._DEFAULT_RANK_TRAINING:
        return produce._rank_training(st.to_state_cfg(), name, affordable, audit, deals, state=st)

    term_session = terminal._session.get() if getattr(st, "terminal_version", 0) else None
    if term_session is not None and term_session.get("fresh"):
        return produce._rank_training(st.to_state_cfg(), name, affordable, audit, deals, state=st)

    by_label = {s["step_label"]: s for s in affordable}
    key = _training_eval_key(st, name, affordable, deals)
    cached = _RANK_CACHE.get(key)
    if cached is not None:
        best_label, best_delta, rows, term_report = cached
        audit["ranked"].extend(copy.deepcopy(rows))
        if term_report is not None and getattr(st, "terminal_version", 0):
            audit.setdefault("terminal", {})[name] = copy.deepcopy(term_report)
        audit["reused_eval"] = "cache"
        return (by_label[best_label], best_delta) if best_label is not None else None

    from_hist = _reuse_grid_history_eval(st, name, affordable, deals)
    if from_hist is not None:
        best_label, best_delta, rows, term_report = from_hist
        if len(_RANK_CACHE) >= _RANK_CACHE_MAX:
            _RANK_CACHE.clear()
        _RANK_CACHE[key] = (best_label, best_delta, copy.deepcopy(rows), copy.deepcopy(term_report))
        audit["ranked"].extend(copy.deepcopy(rows))
        if term_report is not None and getattr(st, "terminal_version", 0):
            audit.setdefault("terminal", {})[name] = copy.deepcopy(term_report)
        audit["reused_eval"] = "grid_history"
        return (by_label[best_label], best_delta) if best_label is not None else None

    before = len(audit["ranked"])
    best = produce._rank_training(st.to_state_cfg(), name, affordable, audit, deals, state=st)
    added = copy.deepcopy(audit["ranked"][before:])
    term_map = audit.get("terminal")
    term_report = copy.deepcopy(term_map[name]) if isinstance(term_map, dict) and name in term_map else None
    if len(_RANK_CACHE) >= _RANK_CACHE_MAX:
        _RANK_CACHE.clear()
    _RANK_CACHE[key] = (
        (best[0]["step_label"], float(best[1]), added, term_report)
        if best
        else (None, None, added, term_report)
    )
    return best


def training_deals(deals: int, *, terminal_version: int = 0) -> int:
    """Return the paired deal budget for 特別指導 comparisons.

    Under `terminal_version > 0`, honor caller `deals` (default 32 matched CRN deals
    with Stage-1/Stage-2 racing in `produce_terminal`), matching every other terminal screen.
    Legacy non-terminal exam-only `rank_customs` fallback keeps the 128-deal floor.
    """
    count = max(1, int(deals))
    return count if int(terminal_version or 0) > 0 else max(128, count)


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
    """Drop the price and P-coin glyph. Keep the effect, sign and any explicit level."""
    return _rust.load().rust_tokubetsu_option_label(text or "")


def _strip_trailing_sign(text: str) -> str:
    """Drop a single trailing `+` or `-` (including `−`) sign, leaving double signs intact."""
    if len(text) >= 2 and text[-1] in ("+", "-", "−") and text[-2] not in ("+", "-", "−"):
        return text[:-1]
    return text


def _option_label_matches(observed: str, target: str, all_labels) -> bool:
    """Match a 特別指導 option label, allowing unique JP OCR confusable folds (e.g. `夕`↔`タ`),
    unique 1-char CJK-kanji-only OCR edits (length >= 5, preserving kana/digits/signs), and
    unambiguous sign-stripped stems when a long label's trailing `+`/`-` wraps or is dropped."""
    obs_norm = norm(observed)
    tgt_norm = norm(target)
    if not obs_norm or not tgt_norm:
        return False
    if obs_norm == tgt_norm:
        return True
    unique_labels = sorted({norm(lbl) for lbl in all_labels if lbl})
    if unique_labels:
        matched = _rust.load().rust_tokubetsu_match_option_label(obs_norm, unique_labels)
        if matched is not None:
            return norm(matched) == tgt_norm
    obs_folded = ocr_norm.fold_jp_ocr(obs_norm)
    stem = _strip_trailing_sign(tgt_norm)
    if stem != tgt_norm and len(stem) >= 4 and tgt_norm in unique_labels:
        stem_folded = ocr_norm.fold_jp_ocr(stem)
        if obs_norm == stem or (obs_folded and obs_folded == stem_folded):
            return (
                sum(
                    1
                    for lbl in unique_labels
                    if ocr_norm.fold_jp_ocr(_strip_trailing_sign(lbl)) == stem_folded
                )
                == 1
            )
    return False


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


def _entry_stamina_costs(entry: dict | None, variants=None) -> set[int]:
    """Return positive stamina / force_stamina costs declared for a card entry or variant(s)."""
    sources = list(variants) if variants is not None else (
        [entry, *(entry.get("variants") or ())] if isinstance(entry, dict) else []
    )
    costs: set[int] = set()
    for src in sources:
        if not isinstance(src, dict):
            continue
        for key in ("stamina", "force_stamina"):
            val = src.get(key)
            if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                costs.add(val)
    return costs


def _in_tile_cost_corner(el: El, tile: El, *, max_w_ratio: float = 0.32) -> bool:
    """True when `el` lies strictly inside `tile`'s bottom-right cost-heart corner."""
    tx, ty, tw, th = tile.box
    x, y, w, h = el.box
    if tw <= 0 or th <= 0 or w <= 0 or h <= 0:
        return False
    return (
        x > tx + 0.65 * tw
        and y > ty + 0.65 * th
        and x + w <= tx + tw
        and y + h <= ty + th
        and 0.04 <= w / tw <= max_w_ratio
        and 0.06 <= h / th <= 0.28
    )


def _entry_has_zero_stamina_only(entry: dict | None) -> bool:
    """True when `entry` (or a variant) has `stamina == 0` and `force_stamina == 0` with `cost is None`
    and no zero-resource-cost entry/variant."""
    if not isinstance(entry, dict):
        return False
    sources = (entry, *(entry.get("variants") or ()))
    if any(
        isinstance(src, dict)
        and isinstance(src.get("cost"), (list, tuple))
        and len(src["cost"]) == 2
        and src["cost"][1] == 0
        for src in sources
    ):
        return False
    return any(
        isinstance(src, dict)
        and isinstance(src.get("stamina"), int)
        and not isinstance(src.get("stamina"), bool)
        and src["stamina"] == 0
        and isinstance(src.get("force_stamina"), int)
        and not isinstance(src.get("force_stamina"), bool)
        and src["force_stamina"] == 0
        and src.get("cost") is None
        for src in sources
    )


def is_tile_stamina_cost_badge(el: El, tile: El, allowed_costs: set[int]) -> bool:
    """True when `el` is an unstyled negative stamina cost digit (`-4`) inside `tile`'s
    bottom-right cost heart, matching a positive stamina cost in `allowed_costs`.

    Never matches `button` elements, `P`-suffixed debits (`-4P`), zero/leading-zero
    tokens, wrong costs, or elements outside the tile's bottom-right corner.
    """
    if el.kind != "text" or el.state or not allowed_costs:
        return False
    m = re.fullmatch(r"[-−]([1-9]\d*)", norm(el.text))
    if not m or int(m[1]) not in allowed_costs:
        return False
    return _in_tile_cost_corner(el, tile, max_w_ratio=0.32)


def is_tile_zero_stamina_badge(el: El, tile: El, entry: dict | None) -> bool:
    """True when `el` is an unstyled `"0"` stamina heart digit inside `tile`'s bottom-right
    cost corner for a zero-stamina card with no zero-resource-cost variant.

    Strictly fail-closed: never matches buttons, stateful elements, non-`"0"` text, elements
    outside the bottom-right corner, cards with positive-only stamina, or `zero_tile` cards.
    """
    if el.kind != "text" or el.state or norm(el.text) != "0":
        return False
    if not _entry_has_zero_stamina_only(entry):
        return False
    return _in_tile_cost_corner(el, tile, max_w_ratio=0.25)


def _debit_projection_elements(
    v: View,
    tile_costs: list[tuple[El, set[int]]] = (),
) -> list[El]:
    """Return all `-N` / `-NP` P-point debit projection elements, excluding at most one
    verified in-tile stamina cost heart badge per card tile in `tile_costs`."""
    candidates = [e for e in v.elements if re.fullmatch(r"[-−]\d+P?", norm(e.text))]
    if not candidates or not tile_costs:
        return candidates
    ignored: set[int] = set()
    for tile, costs in tile_costs:
        if not costs:
            continue
        matches = [e for e in candidates if is_tile_stamina_cost_badge(e, tile, costs)]
        if len(matches) == 1:
            ignored.add(id(matches[0]))
    return [e for e in candidates if id(e) not in ignored]


def _is_settled_receipt_debit(v: View, st, name: str, debit_els: list[El]) -> bool:
    """True when `debit_els` is strictly the lingering HUD `-<cost>` toast from the
    immediately preceding verified `ack_custom_receipt` on this card.

    Fail-closed: requires no dialog/modal, no pending debit/variant, `confirmed_copy`,
    `メニューを選択してください`, dim `実行する`, and a single `-<cost>`/`-<cost>P`
    element whose amount matches the latest same-week `ack_custom_receipt` for `name`
    at the current post-debit balance `st.p_points`.
    """
    from gk.agent import training_debit

    if (
        len(debit_els) != 1
        or v.dialog
        or training_debit.present(v)
        or training_debit.success(v)
        or st.tokubetsu_pending_cost is not None
        or st.tokubetsu_pending_variant is not None
        or not confirmed_copy(st, name)
        or not any(norm(e.text) == "メニューを選択してください" for e in v.elements)
        or any(e.state == "primary" and norm(e.text) == "実行する" for e in v.elements)
    ):
        return False
    m = re.fullmatch(r"[-−](\d+)P?", norm(debit_els[0].text))
    if not m:
        return False
    fee = int(m[1])
    last = next(
        (ev for ev in reversed((*st.prior_history, *st.history)) if ev.get("planned_tap")),
        None,
    )
    if (
        not isinstance(last, dict)
        or last.get("dry_run")
        or last.get("screen") != "consult"
        or last.get("week") != st.week
    ):
        return False
    ack = (last.get("recommendation") or {}).get("best") or {}
    return bool(
        ack.get("kind") == "ack_custom_receipt"
        and ack.get("target") == name
        and ack.get("balance") == st.p_points
        and isinstance(ack.get("cost"), int)
        and ack["cost"] > 0
        and fee == ack["cost"]
    )


def _return_to_grid(v, st, result, name, reason, *, allow_preview: bool = False, allow_fee: bool = False):
    from gk.agent import produce
    from gk.exam import customs

    entry = produce._custom_entry_for_card(name, customs.master_customs())
    tile_costs = [
        (t, _entry_stamina_costs(entry))
        for t in v.all("tile")
        if t.tile_class == "card"
    ]
    debit_els = _debit_projection_elements(v, tile_costs)
    has_unsettled_fee = bool(debit_els) and not _is_settled_receipt_debit(v, st, name, debit_els)
    buttons = [e for e in v.all("button") if norm(e.text) == "一覧に戻る" and e.state == "secondary"]
    if (len(buttons) != 1 or not confirmed_copy(st, name) or v.dialog
            or (not allow_preview and any(e.state == "primary" and norm(e.text) == "実行する" for e in v.elements))
            or (not allow_fee and (
                st.tokubetsu_pending_cost is not None
                or st.tokubetsu_pending_variant is not None
                or has_unsettled_fee
            ))):
        return produce._training_wait(result, "await verified return to training list")
    result["recommendation"] = {"best":{"kind":"cancel_custom_picker","target":name,"reason":reason},
                                "options": result["parsed"]["training"]["ranked"]}
    result["planned_tap"] = {"label":buttons[0].text, "point":list(buttons[0].centre), "reason":reason}
    return result


_SMALL_KANA = str.maketrans("ァィゥェォャュョッ", "アイウエオヤユヨツ")


def card_title(text):
    from gk.exam import resolve, rulelang
    # OCR sometimes reads the first horizontal stroke as a minus sign.
    fixed = "一" + norm(text)[1:] if norm(text).startswith("-") else text
    canon = resolve.rules_canonical("card", fixed)
    if canon is not None:
        return canon
    cleaned = norm(fixed)
    if not cleaned:
        return None
    folded = ocr_norm.fold_jp_ocr(cleaned).translate(_SMALL_KANA)
    matches = [k for k in rulelang.card_db() if ocr_norm.fold_jp_ocr(norm(k)).translate(_SMALL_KANA) == folded]
    return matches[0] if len(matches) == 1 else None


def _has_valid_card_ref(tile: El) -> bool:
    """True when `tile` carries a positive card detector reference (`ref={'kind':'card','id':...}`)."""
    if tile.kind != "tile" or tile.tile_class != "card" or not isinstance(tile.ref, dict):
        return False
    if tile.ref.get("kind") != "card":
        return False
    ref_id = tile.ref.get("id")
    if isinstance(ref_id, bool) or ref_id is None:
        return False
    if isinstance(ref_id, int):
        return ref_id >= 0
    return isinstance(ref_id, str) and bool(ref_id.strip())


def _edit_distance_at_most_one(a: str, b: str) -> bool:
    """True when `a` and `b` differ by at most one single-character edit (sub, ins, or del)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for ca, cb in zip(a, b) if ca != cb) <= 1
    short, long = (a, b) if la < lb else (b, a)
    i = j = diffs = 0
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def corroborated_card_title(text: str, tile: El, catalog) -> str | None:
    """Reconcile a 1-char OCR-corrupted upgraded card title (e.g. dropped small `ュ`)
    only when strictly corroborated by the detected card tile's `ref`, an exact single
    trailing `+` suffix, <=1-edit distance on the folded base name, and a unique match
    across the full card database."""
    from gk.exam import customs, resolve, rulelang

    if not _has_valid_card_ref(tile):
        return None
    obs = norm(text)
    if not obs.endswith("+") or obs.endswith("++") or len(obs) < 4:
        return None
    if card_title(obs) is not None:
        return None
    tile_key = resolve.card_key(tile.text)
    if not tile_key:
        return None
    tile_base = tile_key.removesuffix("+")
    tile_canon = f"{tile_base}+"
    if not tile_base or customs.fold(tile_canon) not in catalog:
        return None
    obs_folded = ocr_norm.fold_jp_ocr(obs[:-1]).translate(_SMALL_KANA)
    canon_folded = ocr_norm.fold_jp_ocr(norm(tile_base)).translate(_SMALL_KANA)
    if not obs_folded or not canon_folded or not _edit_distance_at_most_one(obs_folded, canon_folded):
        return None
    matched = ocr_norm.match_canonical(
        obs,
        rulelang.card_db().keys(),
        min_similarity=0.85,
        min_margin=0.08,
        exact_digits=True,
        preserve_plus=True,
    )
    return tile_canon if matched == tile_canon else None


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
            history = [*st.prior_history, *st.history]
            prev_idx = next(
                (i for i in range(len(history) - 1, -1, -1) if history[i].get("planned_tap")),
                None,
            )
            previous = history[prev_idx] if prev_idx is not None else {}
            ack = (previous.get("recommendation") or {}).get("best") or {}
            target = ack.get("target")
            if (ack.get("kind") == "ack_custom_receipt" and ack.get("balance") == st.p_points
                    and previous.get("week") == st.week
                    and confirmed_copy(st, target)):
                st.tokubetsu_target_card = target
                st.tokubetsu_selected_slot = list(st.custom_card_slots[target])
            elif (
                ack.get("kind") == "select_custom_option"
                and not previous.get("dry_run")
                and previous.get("screen") == "consult"
                and previous.get("week") == st.week
                and previous.get("p_points") == st.p_points
                and isinstance(target, str)
                and target in st.deck
                and isinstance(ack.get("option"), str)
                and ack.get("option")
                and isinstance(ack.get("cost"), int)
                and isinstance(ack.get("variant"), dict)
            ):
                slot = None
                if confirmed_copy(st, target) and st.custom_card_slots.get(target):
                    slot = list(st.custom_card_slots[target])
                else:
                    for ev in reversed(history[:prev_idx]):
                        if not isinstance(ev, dict) or not ev.get("planned_tap"):
                            continue
                        if ev.get("week") != st.week or ev.get("p_points") != st.p_points:
                            break
                        ev_best = (ev.get("recommendation") or {}).get("best") or {}
                        ev_kind = ev_best.get("kind")
                        if ev_kind in _MUTATING_CONSULT_KINDS or ev_kind == "cancel_custom_picker":
                            break
                        if (
                            ev_kind in ("tap_customize", "select_custom_card")
                            and ev_best.get("target") == target
                            and isinstance(ev_best.get("slot"), list)
                            and len(ev_best["slot"]) == 2
                        ):
                            slot = list(ev_best["slot"])
                            break
                if slot is not None:
                    st.tokubetsu_target_card = target
                    st.tokubetsu_selected_slot = slot
                    st.tokubetsu_target_option = ack["option"]
                    st.tokubetsu_pending_cost = ack["cost"]
                    st.tokubetsu_pending_variant = copy.deepcopy(ack["variant"])
        return _picker(v, cs, st, result, frame, deals, headers[0], execute)
    if cs.is_custom_picker:
        return None
    wait = lambda reason: produce._training_wait(result, reason)
    name, slot = st.tokubetsu_target_card, st.tokubetsu_selected_slot
    repeated = bool(
        name and slot and name in st.custom_cards and confirmed_copy(st, name)
        and st.custom_card_slots.get(name) == slot and name in visit_targets(st)
    )
    button = cs.customize_el
    if (len(headers) != 1 or frame is None or not name or not slot or not name.endswith("+")
            or name not in st.deck or st.week not in (st.midterm_week-1, st.total_weeks-1)
            or not button or button.state != "primary" or norm(button.text) != "カスタマイズ"
            or cs.p_points != st.p_points
            or (not repeated and st.tokubetsu_customize_count >= produce.TOKUBETSU_MAX_PER_VISIT)
            or cs.selected_name and resolve.card_key(cs.selected_name) != name
            or (name in st.custom_cards and not repeated)
            or any(st.deck.count(k) > 1 and not confirmed_copy(st,k) for k in st.custom_cards)):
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
    counts = produce._current_custom_pick_counts(entry, st.custom_cards.get(name)) if (entry and repeated) else None
    current = next((c for c in entry["variants"] if c["picks"] == counts), None) if (entry and repeated) else entry
    # An unchanged 40P price can also describe the second level. Check the
    # displayed card text against the current effects before assuming a level.
    if not current or not _verified_current(v, frame, preview[0], name, current["lines"], header.box[1]):
        return wait("training menu effect level unverified")
    height, width = frame.shape[:2]
    selected = []
    grid = [e for e in tiles if header.centre[1] < e.centre[1] < button.box[1]]
    for e in grid:
        box = tuple(round(a*b) for a,b in zip(e.box, (width,height,width,height)))
        if vision.tile_selected(frame, box, margin=max(1, round(box[2]*.07))):
            selected.append(e)
    selected_ev = tile_evidence(frame, selected[0]) if len(selected) == 1 else None
    selected_ok = selected_ev == (True, False) or (
        selected_ev == (False, False)
        and name.endswith("+")
        and name[:-1] not in st.deck
        and (name in st.custom_cards or has_customizing_badge(v, selected[0]))
    )
    if (len(selected) != 1 or produce._slot_key(selected[0].centre) != slot
            or resolve.card_key(selected[0].text).removesuffix("+") != name[:-1]
            or not selected_ok):
        return wait("training menu bracket does not match the selected slot")
    steps = produce._training_steps(name, st)
    all_labels = [opt["label"] for opt in entry.get("options") or () if opt.get("label")]
    menu = [e for e in v.elements if header.centre[1] < e.centre[1] < min(t.box[1] for t in grid)]
    hits = []
    for step in steps:
        cost_str = str(step["cost"])
        controls = [
            e for e in menu
            if e.kind == "button" and e.state in ("primary", "dim")
            and (cleaned := ocr_norm.strip_icon_glyphs(e.text)).endswith(cost_str)
            and _option_label_matches(cleaned[:-len(cost_str)], step["option_label"], all_labels)
        ]
        if not controls:
            split_btn = _reconstruct_split_option_button(
                menu,
                [e for e in menu if e.kind == "button"],
                step,
                all_labels,
                unaffordable=False,
                allow_column_siblings=True,
            )
            if split_btn is not None:
                controls = [split_btn]
        if not controls:
            pill_btn = _match_menu_button_dropped_price(
                menu,
                [e for e in menu if e.kind == "button"],
                frame,
                step,
                all_labels,
            )
            if pill_btn is not None:
                controls = [pill_btn]
        if not controls:
            controls = [
                e for e in menu
                if e.kind == "text"
                and _option_label_matches(ocr_norm.strip_icon_glyphs(e.text), step["option_label"], all_labels)
                and [norm(x.text) for x in menu if x.centre[1] > e.centre[1] and norm(x.text).isdigit()
                     and e.box[0] <= x.centre[0] <= e.box[0] + e.box[2]] == [cost_str]
            ]
        if not controls:
            # A long option name like パラメータ上昇回数+ can wrap across two stacked text lines.
            texts = sorted((e for e in menu if e.kind == "text" and not norm(e.text).isdigit()), key=lambda e: e.centre[1])
            controls = [
                a for a in texts for b in texts
                if a is not b and a.centre[1] < b.centre[1]
                and abs(a.centre[0] - b.centre[0]) < max(a.box[2], b.box[2]) * 0.6
                and _option_label_matches(
                    ocr_norm.strip_icon_glyphs(a.text) + ocr_norm.strip_icon_glyphs(b.text),
                    step["option_label"],
                    all_labels,
                )
                and [
                    norm(x.text) for x in menu
                    if x.centre[1] > b.centre[1] and norm(x.text).isdigit()
                    and min(a.box[0], b.box[0]) <= x.centre[0] <= max(a.box[0] + a.box[2], b.box[0] + b.box[2])
                ] == [cost_str]
            ]
        if len(controls)!=1 or controls[0].state=="dim" and step["cost"]<=st.p_points:
            return wait("training menu effect or price differs from master")
        hits.append(controls[0])
    if (not hits or hits!=sorted(hits,key=lambda e:e.centre[0])
            or any(e.kind=="button" and e not in hits for e in menu)):
        return wait("incomplete training menu prices")
    audit = result["parsed"]["training"]
    from gk.agent import training_debit
    provable = [s for s in steps if training_debit.provable_step(name, st, s)]
    audit.update(visible=[name], candidates=[name], min_cost=min(s["cost"] for s in steps))
    affordable = [s for s in provable if s["cost"] <= st.p_points]
    best = _rank_training_cached(st, name, affordable, audit, deals)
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
    """True for a tiny adjacent stat-icon glyph (e.g. '😂', 'C', 'M', or '?') left of a Japanese effect row."""
    _ = cost_icon
    return ocr_norm.is_aligned_icon_glyph(
        el,
        peers,
        min_x=tile.box[0] + tile.box[2],
        max_width=0.48 * tile.box[2],
        max_height=0.48 * tile.box[3],
    )


def trim_tall_icon_box(
    el: El,
    normal_rows: list[list[El]],
    typ_h: float,
) -> tuple[float, float, float, float]:
    """Trim a vertically-inflated `icon` box to its widest unoccupied vertical band.

    Perception can merge stacked inline stat icons above/below a short effect line
    into one tall `icon` box (e.g. `元気+9` spanning across preceding rows).
    Subtracting the vertical intervals of horizontally-overlapping normal text rows
    recovers the true visual baseline and height of the icon's text.
    """
    x, y, w, h = el.box
    if el.kind != "icon" or h <= 1.6 * typ_h or not normal_rows:
        return el.box
    ex0, ex1 = x, x + w
    occ: list[tuple[float, float]] = []
    for row in normal_rows:
        if any(
            min(p.box[0] + p.box[2], ex1) - max(p.box[0], ex0) > 0.15 * min(p.box[2], w)
            for p in row
        ):
            rtop = min(p.box[1] for p in row)
            rbot = max(p.box[1] + p.box[3] for p in row)
            if rbot > y and rtop < y + h:
                occ.append((max(y, rtop), min(y + h, rbot)))
    if not occ:
        return el.box
    occ.sort()
    gaps: list[tuple[float, float]] = []
    cur = y
    for otop, obot in occ:
        if otop > cur:
            gaps.append((cur, otop))
        cur = max(cur, obot)
    if cur < y + h:
        gaps.append((cur, y + h))
    viable = [(g0, g1) for g0, g1 in gaps if g1 - g0 >= 0.5 * typ_h]
    if not viable:
        return el.box
    g0, g1 = max(viable, key=lambda g: g[1] - g[0])
    if g1 - g0 > 1.5 * typ_h:
        if abs(g1 - (y + h)) < 1e-6:
            g0 = g1 - typ_h
        elif abs(g0 - y) < 1e-6:
            g1 = g0 + typ_h
    return (x, g0, w, g1 - g0)


def group_preview_rows(elements: list[El]) -> list[list[El]]:
    """Group preview text elements into top-to-bottom visual rows, sorted left-to-right."""
    if not elements:
        return []
    rows = [[elements[i] for i in row] for row in _rust.load().rust_group_preview_rows(elements)]
    if len(rows) <= 1:
        return rows
    def _heavy_x_overlap(a: El, b: El) -> bool:
        return (
            min(a.box[0] + a.box[2], b.box[0] + b.box[2]) - max(a.box[0], b.box[0])
            > 0.5 * min(a.box[2], b.box[2])
        )

    # Reassign tall fragments (> 1.6 * typ_h, e.g. an inline stat icon whose expanded OCR
    # box overlaps the row above) to the closest vertically overlapping non-overlapping row.
    typ_h = sorted(e.box[3] for e in elements)[(len(elements) - 1) // 2]
    if typ_h > 0:
        def _row_anchor_cy(row: list[El]) -> float:
            normals = [e for e in row if e.box[3] <= 1.6 * typ_h] or row
            ys = sorted(e.centre[1] for e in normals)
            return ys[len(ys) // 2]

        anchors = [_row_anchor_cy(r) for r in rows]
        moves: list[tuple[int, int, El]] = []
        for cur_ri, row in enumerate(rows):
            if len(row) <= 1:
                continue
            for el in row:
                if el.box[3] <= 1.6 * typ_h:
                    continue
                cur_dist = abs(el.centre[1] - anchors[cur_ri])
                best_ri = cur_ri
                best_dist = cur_dist
                for cand_ri, cand_row in enumerate(rows):
                    if cand_ri == cur_ri:
                        continue
                    dist = abs(el.centre[1] - anchors[cand_ri])
                    if dist >= best_dist or dist > 0.5 * el.box[3]:
                        continue
                    if any(_heavy_x_overlap(el, peer) for peer in cand_row):
                        continue
                    best_ri = cand_ri
                    best_dist = dist
                if best_ri != cur_ri:
                    moves.append((cur_ri, best_ri, el))
        for cur_ri, best_ri, el in moves:
            rows[cur_ri].remove(el)
            rows[best_ri].append(el)
            rows[best_ri].sort(key=lambda e: e.centre[0])
        rows = [r for r in rows if r]
        if len(rows) <= 1:
            return rows
    # Horizontally split fragments on one baseline (e.g. `時、` + `今ゃる気+1` where PP-OCR's
    # right-hand box expands left over an inline stat icon) can overlap by 15%-50% of the
    # narrower box width; merge adjacent same-baseline rows unless they heavily overlap (> 50%).
    merged: list[list[El]] = [list(rows[0])]
    for row in rows[1:]:
        prev = merged[-1]
        prev_cy = sorted(e.centre[1] for e in prev)[len(prev) // 2]
        row_cy = sorted(e.centre[1] for e in row)[len(row) // 2]
        prev_h = sorted(e.box[3] for e in prev)[(len(prev) - 1) // 2]
        row_h = sorted(e.box[3] for e in row)[(len(row) - 1) // 2]
        same_baseline = abs(row_cy - prev_cy) <= 0.5 * max(prev_h, row_h)
        heavy_x_overlap = any(_heavy_x_overlap(a, b) for a in prev for b in row)
        if same_baseline and not heavy_x_overlap:
            prev.extend(row)
            prev.sort(key=lambda e: e.centre[0])
        else:
            merged.append(list(row))
    return merged


_PREVIEW_TEXT_RE = re.compile(r"[0-9A-Za-z+\-−%\u3040-\u30ff\u4e00-\u9fff]")

_PROTECTED_STAT_PREFIXES = tuple(
    ocr_norm.fold_jp_ocr(prefix)
    for prefix in ("絶好調", "非全力", "非温存", "非強気", "非メンタル", "非アクティブ", "非トラブル")
)
_STAT_ICON_EFFECT_PREFIXES = tuple(
    ocr_norm.fold_jp_ocr(prefix)
    for prefix in (
        "やる気",
        "好印象",
        "元気",
        "固定元気",
        "好調",
        "絶好調",
        "集中",
        "パラメータ",
        "体力",
        "消費体力",
        "全力",
        "累積全力値",
        "強気",
        "温存",
        "熱意",
        "低下状態無効",
        "指針固定",
        "メンタル",
        "アクティブ",
        "トラブル",
    )
)


def strip_leading_stat_icon(text: str) -> str:
    """Strip a single merged leading non-numeric stat-icon OCR glyph before a stat effect token.

    PP-OCR can merge an inline stat icon directly left of an effect line into the same text box
    (for example, the blue `やる気` fist icon read as `"今やる気+5"` or the `(M)` card-type badge
    read as `"Mメンタルスルカド使用"`). Only strips a single leading non-digit, non-sign,
    non-currency character when the remainder begins with a known stat/card-type icon prefix
    (after JP OCR folding) and the original text does not already begin with a real stat prefix
    or semantic modifier (`絶好調`, `非全力`, `非温存`, `非強気`, `非メンタル`, `非アクティブ`,
    `非トラブル`).
    """
    s = norm(text)
    if len(s) < 2:
        return s
    folded = ocr_norm.fold_jp_ocr(s)
    if any(folded.startswith(p) for p in _PROTECTED_STAT_PREFIXES):
        return s
    if any(folded.startswith(p) for p in _STAT_ICON_EFFECT_PREFIXES):
        return s
    ch = s[0]
    if ch.isdigit() or ch in "Pp+-−%./()（）":
        return s
    rest_folded = ocr_norm.fold_jp_ocr(s[1:])
    if any(rest_folded.startswith(p) for p in _STAT_ICON_EFFECT_PREFIXES):
        return s[1:]
    return s


_MID_CLAUSE_CARD_TYPE_BADGES = (
    ("A", ocr_norm.fold_jp_ocr("アクティブ")),
    ("M", ocr_norm.fold_jp_ocr("メンタル")),
    ("T", ocr_norm.fold_jp_ocr("トラブル")),
)
_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _strip_mid_clause_card_type_badges(clause: str) -> str:
    """Strip a single mid-clause card-type badge letter (`A`/`M`/`T`) before its matching keyword.

    PP-OCR can merge an inline circular card-type badge inside a Japanese clause (for example,
    `"除外以外にあるＴトラブルカードが"` -> `"除外以外にあるTトラブルカードが"`, or
    `"次に使用するAアクティブスキルカード..."`). Only strips the exact single badge letter
    matching the following card-type keyword when immediately preceded by a Japanese character
    other than `非`, leaving doubled badges (`TT`, `MM`), mismatched letters (`Aトラブル`),
    digits, signs, currency (`P`), and semantic prefixes (`非トラブル`) untouched.
    """
    if len(clause) < 5:
        return clause
    out: list[str] = []
    i = 0
    n = len(clause)
    while i < n:
        ch = clause[i]
        if (
            i > 0
            and ch in ("A", "M", "T")
            and clause[i - 1] != "非"
            and _JP_CHAR_RE.fullmatch(clause[i - 1])
        ):
            rest_folded = ocr_norm.fold_jp_ocr(clause[i + 1:])
            if any(ch == badge and rest_folded.startswith(kw) for badge, kw in _MID_CLAUSE_CARD_TYPE_BADGES):
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def strip_inline_stat_icons(text: str) -> str:
    """Strip a single merged stat/card-type icon glyph at the start of `text`, after `、`,
    or mid-clause immediately before its matching card-type keyword (`A`/`M`/`T`)."""
    s = norm(text)
    if "、" not in s:
        return _strip_mid_clause_card_type_badges(strip_leading_stat_icon(s))
    return "、".join(
        _strip_mid_clause_card_type_badges(strip_leading_stat_icon(part)) if part else ""
        for part in s.split("、")
    )


def _preview_effect_matches(observed: str, expected: str) -> bool:
    """Match a 特別指導 preview effect line, allowing up to 3 katakana-only OCR omissions
    on long lines (>= 20 folded chars, >= 0.85 similarity) while preserving exact digits,
    signs, `%`, uppercase ASCII, kanji, hiragana, and punctuation."""
    from gk.agent.supply import effect_matches_katakana_drops

    return effect_matches_katakana_drops(
        observed, expected, min_expected_len=20, max_drops=3, min_similarity=0.85
    )


def is_preview_text_icon(el: El) -> bool:
    """True when perception emitted an unstyled `icon` carrying real effect text."""
    return el.kind == "icon" and not el.state and bool(_PREVIEW_TEXT_RE.search(norm(el.text)))


def _preview_matches(v, tile, name, expected, bottom, *, cost_icon=False):
    """Verify the exact card and ordered effect lines, joining fragments on one baseline."""
    from gk.exam import resolve

    lines = [
        e for e in v.elements
        if (e.kind in ("text", "button") or is_preview_text_icon(e))
        and e.centre[0] > tile.box[0] + tile.box[2]
        and tile.box[1] - 0.1 * tile.box[3] < e.centre[1] < bottom
        and norm(e.text) not in ("↓", "`", "重複不可", "レッスン中1回", "重複不可レッスン中1回")
    ]
    lines = [e for e in lines if not is_stat_pictogram(e, lines, tile, cost_icon=cost_icon)]
    titles = [e for e in lines if card_title(e.text)]
    if len(titles) != 1 or card_title(titles[0].text) != name:
        return False
    groups = group_preview_rows([e for e in lines if e not in titles])
    observed = ["".join(norm(e.text) for e in row) for row in groups]
    observed_clean = [
        "".join(
            strip_inline_stat_icons(ocr_norm.strip_icon_glyphs(norm(e.text), strip_p=False))
            for e in row
        )
        for row in groups
    ]

    def _line_matches_text(line: str, target: str) -> bool:
        cleaned = line.removeprefix("←")
        if _preview_effect_matches(cleaned, target):
            return True
        icon_stripped = ocr_norm.strip_icon_glyphs(cleaned, strip_p=False)
        if icon_stripped != cleaned and _preview_effect_matches(icon_stripped, target):
            return True
        stripped = strip_inline_stat_icons(icon_stripped)
        return stripped != icon_stripped and _preview_effect_matches(stripped, target)

    def _line_matches(raw_line: str, clean_line: str, target: str) -> bool:
        if _line_matches_text(raw_line, target):
            return True
        return clean_line != raw_line and _line_matches_text(clean_line, target)

    if len(observed) == len(expected) and all(
        _line_matches(raw_line, clean_line, target)
        for raw_line, clean_line, target in zip(observed, observed_clean, expected)
    ):
        return True
    if len(observed) <= len(expected):
        return False
    # A long parenthetical effect line can wrap across multiple visual lines.
    memo: dict[tuple[int, int], bool] = {}

    def _match_wrapped(i: int, j: int) -> bool:
        if i == len(observed) and j == len(expected):
            return True
        if i >= len(observed) or j >= len(expected):
            return False
        key = (i, j)
        if key in memo:
            return memo[key]
        ok = False
        for span in range(1, min(4, len(observed) - i + 1)):
            joined_raw = "".join(observed[i:i + span])
            joined_clean = "".join(observed_clean[i:i + span])
            if _line_matches(joined_raw, joined_clean, expected[j]) and _match_wrapped(i + span, j + 1):
                ok = True
                break
        memo[key] = ok
        return ok

    return _match_wrapped(0, 0)


_STANDALONE_ZERO_COST_RE = re.compile(r"^(.+消費)0(ターン)?$")
_STANDALONE_POS_COST_RE = re.compile(r"^(.+消費)([1-9]\d*)(ターン)?$")


def _is_standalone_zero_cost_line(line: str) -> bool:
    """True when `line` is a standalone resource-cost-zero line (e.g. `好印象消費0`, `好調消費0ターン`)."""
    return bool(_STANDALONE_ZERO_COST_RE.fullmatch(norm(line)))


def _zero_cost_omission_remaining(old_lines: list[str], new_lines: list[str]) -> list[str] | None:
    """Return the remaining lines when `old_lines -> new_lines` solely reduces one
    standalone resource cost (`<res>消費N[ターン]` -> `<res>消費0[ターン]`) to zero."""
    if len(old_lines) != len(new_lines) or len(new_lines) < 2:
        return None
    diffs = [i for i, (o, n) in enumerate(zip(old_lines, new_lines)) if o != n]
    if len(diffs) != 1:
        return None
    idx = diffs[0]
    old_line, new_line = norm(old_lines[idx]), norm(new_lines[idx])
    m_old = _STANDALONE_POS_COST_RE.fullmatch(old_line)
    m_new = _STANDALONE_ZERO_COST_RE.fullmatch(new_line)
    if not m_old or not m_new:
        return None
    if m_old.group(1) != m_new.group(1) or (m_old.group(3) or "") != (m_new.group(2) or ""):
        return None
    if sum(1 for line in old_lines if norm(line) == old_line) != 1:
        return None
    if sum(1 for line in new_lines if norm(line) == new_line) != 1:
        return None
    return [line for i, line in enumerate(new_lines) if i != idx]


def _changed_preview(v, tile, name, old_lines, new_lines, bottom):
    """The before/after picker may show zero on the tile. Never use this for a debit."""
    if _preview_matches(v, tile, name, new_lines, bottom):
        return True
    remaining = _zero_cost_omission_remaining(old_lines, new_lines)
    if remaining is None:
        return False
    x, y, w, h = tile.box
    costs = [
        norm(e.text)
        for e in v.all("text")
        if x + w / 2 < e.centre[0] < x + w
        and y + h / 2 < e.centre[1] < y + h
        and norm(e.text).isdigit()
    ]
    return costs == ["0"] and _preview_matches(v, tile, name, remaining, bottom)


def _picker_column_selected(
    frame: np.ndarray,
    col_box: tuple[int, int, int, int],
    *,
    ref_h: int | None = None,
) -> bool:
    """True when a visually segmented 特別指導 option column carries the orange selection bracket.

    `_detect_training_picker_columns` segments cards with `sat > 55`, so the selected column's
    box can expand outward to swallow the inner edge of its orange glow and top `あとN回` pill.
    Checking both the raw column box and an inset body box keeps the orange bracket inside the
    outer ring sampled by `vision.tile_selected`.
    """
    from gk.agent import vision

    cx, cy, cw, ch = col_box
    if vision.tile_selected(frame, (cx, cy, cw, ch), margin=max(1, round(0.09 * cw))):
        return True
    dx = max(1, round(0.03 * cw))
    dy_top = max(1, round(0.06 * ch))
    dy_bot = max(1, round(0.03 * ch))
    if ref_h is not None and ch > ref_h:
        dy_top = max(dy_top, ch - ref_h)
    iw, ih = cw - 2 * dx, ch - dy_top - dy_bot
    if iw < 8 or ih < 8:
        return False
    return vision.tile_selected(frame, (cx + dx, cy + dy_top, iw, ih), margin=max(1, round(0.09 * iw)))


def _boxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return min(ax + aw, bx + bw) > max(ax, bx) and min(ay + ah, by + bh) > max(ay, by)


def _text_contained_in_button(text_el: El, btn: El) -> bool:
    """True when `text_el` sits geometrically inside `btn`'s bounding box."""
    bx, by, bw, bh = btn.box
    tx, ty, tw, th = text_el.box
    if bw <= 0 or bh <= 0 or tw <= 0 or th <= 0:
        return False
    cx, cy = text_el.centre
    return (
        bx <= cx <= bx + bw
        and by <= cy <= by + bh
        and tx >= bx - 0.05 * bw
        and tx + tw <= bx + 1.05 * bw
        and ty >= by - 0.15 * bh
        and ty + th <= by + 1.15 * bh
    )


def _reconstruct_split_option_button(
    column: list[El],
    all_buttons: list[El],
    step: dict,
    all_labels: list[str],
    *,
    unaffordable: bool = False,
    allow_column_siblings: bool = False,
) -> El | None:
    """Reconstruct a placeholder/icon-only option button (e.g. OCR `'?'`) strictly from
    text elements geometrically contained inside that button's box.

    Rejects overlapping buttons, ambiguous multi-button matches, conflicting/mismatched
    labels or prices, and (within a single column) stray label/price text outside the button.
    """
    cost_str = str(step["cost"])
    candidates = [
        e for e in column
        if e.kind == "button"
        and e.state not in ("dim", "disabled")
        and not norm(ocr_norm.strip_icon_glyphs(e.text))
    ]
    if not candidates:
        return None
    matched: list[El] = []
    for btn in candidates:
        others = [b for b in all_buttons if b is not btn]
        if any(_boxes_overlap(btn.box, other.box) for other in others):
            continue
        inside = [
            e for e in column
            if e.kind == "text"
            and _text_contained_in_button(e, btn)
            and not any(
                ob.box[0] <= e.centre[0] <= ob.box[0] + ob.box[2]
                and ob.box[1] <= e.centre[1] <= ob.box[1] + ob.box[3]
                for ob in others
            )
        ]
        if not inside:
            continue
        if not allow_column_siblings:
            inside_ids = {id(e) for e in inside}
            stray_text = [
                e for e in column
                if e.kind == "text"
                and id(e) not in inside_ids
                and (
                    re.fullmatch(r"(?:P(?:ポイント)?)?\d+", norm(e.text))
                    or bool(norm(ocr_norm.strip_icon_glyphs(e.text)))
                )
            ]
            if stray_text:
                continue
        price_els = [
            m[1]
            for e in inside
            if (m := re.fullmatch(r"(?:P(?:ポイント)?)?(\d+)", norm(e.text)))
        ]
        label_els = [
            e for e in inside
            if not re.fullmatch(r"(?:P(?:ポイント)?)?\d+", norm(e.text))
            and norm(ocr_norm.strip_icon_glyphs(e.text))
        ]
        if not label_els:
            continue
        if not price_els and len(label_els) == 1:
            merged_txt = norm(label_els[0].text)
            if (
                re.findall(r"\d+", merged_txt) == [cost_str]
                and _option_label_matches(
                    re.sub(r"\d+", "", ocr_norm.strip_icon_glyphs(label_els[0].text)),
                    step["option_label"],
                    all_labels,
                )
            ):
                matched.append(btn)
                continue
        price_ok = price_els == [cost_str] or (unaffordable and not price_els)
        if not price_ok:
            continue
        ordered = _order_option_parts(label_els)
        joined = "".join(norm(ocr_norm.strip_icon_glyphs(e.text)) for e in ordered)
        if _option_label_matches(joined, step["option_label"], all_labels):
            matched.append(btn)
    return matched[0] if len(matched) == 1 else None


def menu_button_price_from_frame(
    frame: np.ndarray | None,
    box: tuple[float, float, float, float],
) -> int | None:
    """Read the integer P-point price from the white P-coin pill inside a 特別指導 option button.

    Strictly fail-closed: locates the white pill in the lower portion of `box`, verifies the
    yellow P-coin on the left, requires every interior ink component to the right of the coin
    to pass digit geometry/alignment checks and `lesson_hud._match_digit`, and returns `None`
    on any missing, clipped, merged, or ambiguous glyph.
    """
    from gk.agent import cards, lesson_hud

    if (
        frame is None
        or not hasattr(frame, "shape")
        or len(frame.shape) < 3
        or not cards.DIGITS
    ):
        return None
    height, width = frame.shape[:2]
    bx, by, bw, bh = box
    x0, y0 = max(0, round(bx * width)), max(0, round(by * height))
    x1, y1 = min(width, round((bx + bw) * width)), min(height, round((by + bh) * height))
    pw, ph = x1 - x0, y1 - y0
    if pw < 24 or ph < 20:
        return None
    py0 = y0 + round(ph * 0.55)
    crop = frame[py0:y1, x0:x1]
    if crop.size == 0:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    peak_v = float(np.percentile(hsv[:, :, 2], 95))
    if peak_v < 110.0:
        return None
    white = ((hsv[:, :, 1] < 40) & (hsv[:, :, 2] > max(105.0, 0.85 * peak_v))).astype(np.uint8)
    n, labels, wstats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    if n <= 1:
        return None
    best_idx = max(range(1, n), key=lambda i: int(wstats[i][4]))
    wx, wy, ww, wh, warea = (int(val) for val in wstats[best_idx])
    if ww < 0.45 * pw or not (0.18 * ph <= wh <= 0.45 * ph) or warea < 0.55 * ww * wh:
        return None
    pill_comp = (labels[wy:wy + wh, wx:wx + ww] == best_idx).astype(np.uint8)
    contours, _ = cv2.findContours(pill_comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    pill_interior = np.zeros_like(pill_comp)
    cv2.drawContours(pill_interior, contours, -1, 1, cv2.FILLED)
    pill_hsv = hsv[wy:wy + wh, wx:wx + ww]
    yellow = (
        (pill_hsv[:, :, 0] >= 16)
        & (pill_hsv[:, :, 0] <= 42)
        & (pill_hsv[:, :, 1] > 90)
        & (pill_hsv[:, :, 2] > 0.55 * peak_v)
    )
    yellow[:, int(ww * 0.50):] = False
    yx = np.where(yellow.any(axis=0))[0]
    if len(yx) == 0 or int(yellow.sum()) < max(8, round(0.15 * wh * wh)):
        return None
    p_right = int(yx[-1]) + max(2, round(0.08 * wh))
    if not (0.08 * ww <= p_right <= 0.48 * ww):
        return None
    sub_hsv = pill_hsv[:, p_right:]
    sub_mask = pill_interior[:, p_right:]
    if sub_hsv.size == 0:
        return None
    ink = (
        (sub_mask > 0)
        & ((sub_hsv[:, :, 2] < 0.72 * peak_v) | (sub_hsv[:, :, 1] > 80))
    ).astype(np.uint8)
    dn, _, dstats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    sh, sw = ink.shape
    min_speck_area = max(4, round(0.03 * wh * wh))
    comps: list[tuple[int, int, int, int]] = []
    for cx, cy, cw, ch, area in (tuple(int(val) for val in s) for s in dstats[1:]):
        if area < min_speck_area or ch < 0.25 * wh:
            continue
        if cx <= 0 or cy <= 0 or cx + cw >= sw or cy + ch >= sh:
            return None
        if (
            not (0.12 * wh <= cw <= 0.85 * wh)
            or not (0.40 * wh <= ch <= 0.90 * wh)
            or area < max(6, round(0.05 * wh * wh))
        ):
            return None
        comps.append((cx, cy, cw, ch))
    if not (1 <= len(comps) <= 4):
        return None
    comps.sort(key=lambda t: t[0])
    heights = [c[3] for c in comps]
    centres = [c[1] + c[3] / 2.0 for c in comps]
    if max(heights) - min(heights) > max(2, 0.25 * wh):
        return None
    if max(centres) - min(centres) > max(2, 0.20 * wh):
        return None
    digits: list[str] = []
    for cx, cy, cw, ch in comps:
        glyph = cv2.resize(ink[cy:cy + ch, cx:cx + cw] * 255, cards.GLYPH, interpolation=cv2.INTER_AREA)
        matched_digit = lesson_hud._match_digit(glyph)
        if matched_digit is None:
            return None
        digits.append(matched_digit)
    return int("".join(digits))


def _match_menu_button_dropped_price(
    menu: list[El],
    all_buttons: list[El],
    frame: np.ndarray | None,
    step: dict,
    all_labels: list[str],
) -> El | None:
    """Match a non-overlapping 特別指導 menu button whose OCR dropped the price digits.

    Never overrides any OCR-read digit in the button or inside its box: requires zero digits
    in `btn.text`, corroborates the label (joining any contained non-digit fragments such as a
    split `+`/`-`), and verifies the exact price either from contained price text or via
    `menu_button_price_from_frame`.
    """
    cost_str = str(step["cost"])
    matched: list[El] = []
    for btn in menu:
        if btn.kind != "button" or btn.state not in ("primary", "dim"):
            continue
        others = [b for b in all_buttons if b is not btn]
        if any(_boxes_overlap(btn.box, other.box) for other in others):
            continue
        if re.search(r"\d", norm(btn.text)):
            continue
        btn_label = norm(ocr_norm.strip_icon_glyphs(btn.text))
        if not btn_label:
            continue
        inside = [
            e for e in menu
            if e.kind == "text"
            and _text_contained_in_button(e, btn)
            and not any(
                ob.box[0] <= e.centre[0] <= ob.box[0] + ob.box[2]
                and ob.box[1] <= e.centre[1] <= ob.box[1] + ob.box[3]
                for ob in others
            )
        ]
        digit_els = [e for e in inside if re.search(r"\d", norm(e.text))]
        extra_els = [
            e for e in inside
            if not re.search(r"\d", norm(e.text))
            and norm(ocr_norm.strip_icon_glyphs(e.text))
        ]
        if extra_els:
            ordered = _order_option_parts(extra_els)
            label_text = btn_label + "".join(norm(ocr_norm.strip_icon_glyphs(e.text)) for e in ordered)
        else:
            label_text = btn_label
        if not _option_label_matches(label_text, step["option_label"], all_labels):
            continue
        if digit_els:
            prices = [
                m[1]
                for e in digit_els
                if (m := re.fullmatch(r"(?:P(?:ポイント)?)?(\d+)", norm(e.text)))
            ]
            if len(prices) != len(digit_els) or prices != [cost_str]:
                continue
            matched.append(btn)
            continue
        pill_price = menu_button_price_from_frame(frame, btn.box)
        if pill_price == step["cost"]:
            matched.append(btn)
    return matched[0] if len(matched) == 1 else None


def _order_option_parts(parts: list[El]) -> list[El]:
    """Order multi-fragment option label texts top-to-bottom, left-to-right within each line.

    Horizontally split PP-OCR boxes (e.g. `パラメー` + `タ+`) can slightly overlap at the split
    boundary (~15% of the shorter box width) while sharing one visual baseline; only treat two
    fragments as vertically stacked when they either sit on different baselines or overlap
    horizontally by more than half the narrower box width.
    """
    lines: list[list[El]] = []
    for e in sorted(parts, key=lambda x: (x.centre[1], x.centre[0])):
        placed = False
        ex0, ex1 = e.box[0], e.box[0] + e.box[2]
        for line in lines:
            lcy = sum(p.centre[1] for p in line) / len(line)
            lh = max(p.box[3] for p in line)
            if abs(e.centre[1] - lcy) > max(lh, e.box[3]) / 2:
                continue
            heavy_x_overlap = any(
                min(p.box[0] + p.box[2], ex1) - max(p.box[0], ex0) > 0.5 * min(p.box[2], e.box[2])
                for p in line
            )
            if not heavy_x_overlap:
                line.append(e)
                placed = True
                break
        if not placed:
            lines.append([e])
    lines.sort(key=lambda line: sum(p.centre[1] for p in line) / len(line))
    return [e for line in lines for e in sorted(line, key=lambda x: x.centre[0])]


def _picker_option_selected(
    v: View,
    frame: np.ndarray,
    el: El,
    *,
    detected=None,
) -> bool:
    """True when picker option `el` (button or text fragment) carries the orange selection bracket.

    Buttons from `_enrich_training_picker_view` inherit the outer segmented column box from
    `_detect_training_picker_columns`, which can expand upward into the orange glow / `あとN回`
    pill and dip raw `tile_selected` just below 0.04 on dim pulse frames. Falling back to
    `_picker_column_selected` with the sibling `ref_h` inset recovers the bracket without
    false-positiving on unselected red-to-orange gradient cards.
    """
    from gk.agent import produce, vision

    h, w = frame.shape[:2]
    if el.kind == "button":
        box = tuple(round(a * b) for a, b in zip(el.box, (w, h, w, h)))
        if vision.tile_selected(frame, box, margin=max(1, round(0.09 * box[2]))):
            return True
    if detected is None:
        detected = produce._detect_training_picker_columns(v, frame)
    col_boxes = detected[0] if detected is not None else []
    if not col_boxes:
        return False
    ex, ey = el.centre[0] * w, el.centre[1] * h
    matched_cols = [
        col for col in col_boxes
        if col[0] <= ex <= col[0] + col[2] and col[1] <= ey <= col[1] + col[3]
    ]
    return (
        len(matched_cols) == 1
        and matched_cols[0][4] == "primary"
        and _picker_column_selected(
            frame,
            matched_cols[0][:4],
            ref_h=min(c[3] for c in col_boxes),
        )
    )


def _can_switch_picker_option(
    v: View,
    frame: np.ndarray,
    el: El | None,
    hits: dict[str, El],
) -> bool:
    """True when `el` is a verified unselected option target on the unpaid カスタマイズメニュー."""
    from gk.agent import produce, vision

    if el is None or el.state in ("dim", "disabled"):
        return False
    if el.kind == "button":
        return el.state == "primary" and not _picker_option_selected(v, frame, el)
    h, w = frame.shape[:2]
    detected = produce._detect_training_picker_columns(v, frame)
    col_boxes = detected[0] if detected is not None else []
    ex, ey = el.centre[0] * w, el.centre[1] * h
    matched_cols = [
        col for col in col_boxes
        if col[0] <= ex <= col[0] + col[2] and col[1] <= ey <= col[1] + col[3]
    ]
    if len(matched_cols) != 1 or matched_cols[0][4] != "primary":
        return False
    cx, cy, cw, ch, _ = matched_cols[0]
    ref_h = min(c[3] for c in col_boxes)
    self_selected = _picker_column_selected(frame, (cx, cy, cw, ch), ref_h=ref_h)
    if self_selected:
        return False
    other_selected = any(
        (ocx, ocy, ocw, och) != (cx, cy, cw, ch)
        and _picker_column_selected(frame, (ocx, ocy, ocw, och), ref_h=ref_h)
        for ocx, ocy, ocw, och, _ in col_boxes
    ) or any(
        other is not el
        and other.kind == "button"
        and vision.tile_selected(
            frame,
            (obox := tuple(round(a * b) for a, b in zip(other.box, (w, h, w, h)))),
            margin=max(1, round(0.09 * obox[2])),
        )
        for other in hits.values()
    )
    return other_selected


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
    # Long cards print their last effect below the artwork (with or without a
    # restriction line), staying above the second preview or empty-preview prompt.
    tile_bottom = tile.box[1] + tile.box[3]
    limit = (
        previews[1].box[1] - 0.1 * previews[1].box[3]
        if len(previews) > 1
        else min(
            [
                header.box[1],
                *(
                    e.box[1]
                    for e in v.all("text")
                    if norm(e.text) == "メニューを選択してください" and e.centre[1] > tile.box[1]
                ),
            ]
        )
    )
    bottom = min(limit, tile_bottom + tile.box[3])
    restrictions = [e for e in v.all("text")
                    if norm(e.text) in ("重複不可", "レッスン中1回", "重複不可レッスン中1回")
                    and tile_bottom < e.centre[1] < bottom]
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
    all_labels = [opt["label"] for opt in entry.get("options") or () if opt.get("label")]
    strip_stops = [
        e.box[1]
        for e in rows
        if norm(e.text) in _TRAINING_EXIT_LABELS or re.fullmatch(r"合計あと\d+回", norm(e.text))
    ]
    strip_bottom = min(strip_stops) if strip_stops else execute[0].box[1]
    anchors = sorted(
        [*levels, *(e for e in rows if norm(e.text) == "カスタマイズ上限")],
        key=lambda e: e.centre[0],
    )
    hits = {}
    for level, step in zip(levels, steps):
        idx = step["option_index"]
        opt = entry["options"][idx]
        if norm(level.text) != f"あと{len(opt['points'])-counts[idx]}回":
            return wait("training level discrepancy")
        pos = anchors.index(level)
        half_cap = 1.15 * level.box[2]
        x_min = level.centre[0] - half_cap
        if pos > 0:
            x_min = max(x_min, (anchors[pos - 1].centre[0] + level.centre[0]) / 2)
        x_max = level.centre[0] + half_cap
        if pos + 1 < len(anchors):
            x_max = min(x_max, (level.centre[0] + anchors[pos + 1].centre[0]) / 2)
        column = [
            e for e in rows
            if level.centre[1] < e.centre[1] < strip_bottom
            and x_min <= e.centre[0] <= x_max
            and not re.fullmatch(r"あと\d+回", norm(e.text))
            and norm(e.text) != "カスタマイズ上限"
        ]
        options = [
            e for e in column
            if _option_label_matches(ocr_norm.strip_icon_glyphs(e.text), step["option_label"], all_labels)
            and e.state not in ("dim", "disabled")
        ]
        values = [
            m[1] for e in column
            if (m := re.fullmatch(r"(?:P(?:ポイント)?)?(\d+)", norm(e.text)))
        ]
        unaffordable = st.p_points is not None and step["cost"] > st.p_points
        has_placeholder_btn = any(
            e.kind == "button"
            and e.state not in ("dim", "disabled")
            and not norm(ocr_norm.strip_icon_glyphs(e.text))
            for e in column
        )
        split_btn = _reconstruct_split_option_button(
            column,
            [e for e in rows if e.kind == "button"],
            step,
            all_labels,
            unaffordable=unaffordable,
        )
        if split_btn is not None:
            options = [split_btn]
            price_ok = True
        elif has_placeholder_btn:
            # A placeholder/icon-only button (e.g. `'?'`) is present in this column but
            # failed strict geometric containment / overlap / price corroboration; do not
            # fall back to uncontained bare text elements.
            options = []
            price_ok = False
        else:
            if not options and (not values or values == [str(step["cost"])]):
                # OCR can interleave the price with the two fragments of a wrapped label.
                merged = [
                    e for e in column if e.kind == "button" and e.state == "primary"
                    and re.findall(r"\d+", norm(e.text)) == [str(step["cost"])]
                    and _option_label_matches(
                        re.sub(r"\d+", "", ocr_norm.strip_icon_glyphs(e.text)),
                        step["option_label"],
                        all_labels,
                    )
                ]
                if len(merged) == 1:
                    options, values = merged, [str(step["cost"])]
            # Unaffordable options render their price in red and can never be purchased;
            # 1x OCR occasionally drops the red digits, so allow missing price only when
            # the label is corroborated and no conflicting price was read.
            price_ok = values == [str(step["cost"])] or (unaffordable and not values)
            if not options and price_ok:
                part_els = [
                    e for e in column
                    if e.kind == "text"
                    and not re.fullmatch(r"(?:P(?:ポイント)?)?\d+", norm(e.text))
                    and norm(ocr_norm.strip_icon_glyphs(e.text))
                ]
                parts = _order_option_parts(part_els)
                if parts and _option_label_matches(
                    "".join(norm(ocr_norm.strip_icon_glyphs(e.text)) for e in parts),
                    step["option_label"],
                    all_labels,
                ):
                    options = [parts[0]]
        if len(options) != 1 or not price_ok:
            return wait("training price or label not corroborated")
        hits[step["option_label"]] = options[0]
    audit = result["parsed"]["training"]
    audit.update(visible=[name], candidates=[name], min_cost=min(s["cost"] for s in steps))
    if getattr(st, "tokubetsu_stale_preview", False):
        back = [e for e in v.all("button") if norm(e.text) == "一覧に戻る" and e.state == "secondary"]
        if (
            not v.dialog
            and len(back) == 1
            and len(previews) == 2
            and execute[0].state == "primary"
            and st.tokubetsu_pending_variant is None
            and st.tokubetsu_pending_cost is None
            and (not repeated or confirmed_copy(st, name))
        ):
            reason = "stale training option definition; return to list to re-evaluate"
            if repeated:
                res = _return_to_grid(
                    v,
                    st,
                    result,
                    name,
                    reason,
                    allow_preview=True,
                    allow_fee=True,
                )
                if ((res.get("recommendation") or {}).get("best") or {}).get("kind") == "cancel_custom_picker":
                    res["recommendation"]["best"]["re_evaluate"] = True
                return res
            result["recommendation"] = {
                "best": {
                    "kind": "cancel_custom_picker",
                    "target": name,
                    "reason": reason,
                    "re_evaluate": True,
                },
                "options": audit["ranked"],
            }
            result["planned_tap"] = {
                "label": back[0].text,
                "point": list(back[0].centre),
                "reason": reason,
            }
            return result
        return wait("await verified return to training list after stale preview")
    from gk.agent import training_debit
    provable = [s for s in steps if training_debit.provable_step(name, st, s)]
    affordable = [s for s in provable if s["cost"] <= st.p_points]
    best = _rank_training_cached(st, name, affordable, audit, deals)
    if not best:
        picker_tile_costs = [(previews[0], _entry_stamina_costs(entry, [current]))]
        if len(previews) > 1:
            picker_tile_costs.append((previews[1], _entry_stamina_costs(entry)))
        picker_debit_els = _debit_projection_elements(v, picker_tile_costs)
        fees = [
            int(m[1])
            for e in picker_debit_els
            if (m := re.fullmatch(r"[-−](\d+)P?", norm(e.text)))
        ]
        settled_receipt_fee = _is_settled_receipt_debit(v, st, name, picker_debit_els)
        last = next((e for e in reversed([*st.prior_history, *st.history]) if e.get("planned_tap")), {})
        ack = (last.get("recommendation") or {}).get("best") or {}
        cancelled_preview_leave = bool(
            ack.get("kind") in ("cancel_unprovable_training", "cancel_superseded_training")
            and ack.get("target") == name
            and last.get("week") == st.week
            and last.get("p_points") == st.p_points
            and len(previews) == 2
            and execute[0].state == "primary"
        )
        superseded_preview_leave = bool(
            ack.get("kind") == "select_custom_option"
            and ack.get("target") == name
            and last.get("week") == st.week
            and last.get("p_points") == st.p_points
            and st.tokubetsu_pending_cost is not None
            and st.tokubetsu_pending_cost == ack.get("cost")
            and st.tokubetsu_pending_variant is not None
            and st.tokubetsu_pending_variant == ack.get("variant")
            and fees == [st.tokubetsu_pending_cost]
            and len(previews) == 2
            and execute[0].state == "primary"
        )
        can_leave = (
            not v.dialog
            and (
                (
                    st.tokubetsu_pending_variant is None
                    and st.tokubetsu_pending_cost is None
                    and (not fees or cancelled_preview_leave or settled_receipt_fee)
                )
                or superseded_preview_leave
            )
            and (not repeated or confirmed_copy(st, name))
        )
        if can_leave:
            reason = "no further positive training effect" if repeated else "no provable positive training option"
            back = [e for e in v.all("button") if norm(e.text) == "一覧に戻る" and e.state == "secondary"]
            if len(back) == 1:
                if repeated:
                    return _return_to_grid(
                        v,
                        st,
                        result,
                        name,
                        reason,
                        allow_preview=(len(previews) == 2 and execute[0].state == "primary"),
                        allow_fee=(cancelled_preview_leave or superseded_preview_leave),
                    )
                result["recommendation"] = {
                    "best": {"kind": "cancel_custom_picker", "target": name, "reason": reason},
                    "options": audit["ranked"],
                }
                result["planned_tap"] = {"label": back[0].text, "point": list(back[0].centre), "reason": reason}
                return result
            if (
                cs.exit_el is not None
                and cs.exit_el.state != "dim"
                and norm(cs.exit_el.text) in ("×終了", "X終了", "メ終了", "終了")
            ):
                result["recommendation"] = {
                    "best": {
                        "kind": "exit",
                        "target": name,
                        "reason": reason,
                        "scored": bool(audit["ranked"]),
                    },
                    "options": audit["ranked"],
                }
                result["planned_tap"] = {
                    "label": cs.exit_el.text,
                    "point": list(cs.exit_el.centre),
                    "reason": reason,
                }
                return result
        return wait("no verified positive training option")
    step, delta = best
    el = hits.get(step["option_label"])
    step_tile_costs = [(previews[0], _entry_stamina_costs(entry, [current]))]
    if len(previews) > 1:
        next_variants = (
            [step["variant"]]
            if not st.tokubetsu_target_option or st.tokubetsu_target_option == step["option_label"]
            else None
        )
        step_tile_costs.append((previews[1], _entry_stamina_costs(entry, next_variants)))
    step_debit_els = _debit_projection_elements(v, step_tile_costs)
    fees = [
        int(m[1])
        for e in step_debit_els
        if (m := re.fullmatch(r"[-−](\d+)P?", norm(e.text)))
    ]
    settled_receipt_fee = _is_settled_receipt_debit(v, st, name, step_debit_els)
    if st.tokubetsu_target_option and st.tokubetsu_target_option != step["option_label"]:
        preview_matches_new = (
            len(previews) == 2
            and _changed_preview(
                v, previews[1], name, current["lines"], step["variant"]["lines"], header.box[1]
            )
        )
        can_switch_unpaid_preview = (
            not v.dialog
            and not training_debit.present(v)
            and execute[0].state == "primary"
            and len(previews) == 2
            and st.tokubetsu_pending_variant is not None
            and st.tokubetsu_pending_cost is not None
            and fees == [st.tokubetsu_pending_cost]
            and not preview_matches_new
            and _can_switch_picker_option(v, frame, el, hits)
        )
        if not can_switch_unpaid_preview:
            return wait("training ranking changed")
        kind, verb = "select_custom_option", "preview"
        reason = f"{verb} {name} {step['option_label']} for {step['cost']}P"
        result["recommendation"] = {
            "best": dict(
                kind=kind,
                reason=reason,
                target=name,
                option=step["option_label"],
                step_label=step["step_label"],
                cost=step["cost"],
                variant=step["record"],
                delta_vs_base=round(delta, 2),
            ),
            "options": audit["ranked"],
        }
        result["planned_tap"] = {"label": el.text, "point": list(el.centre), "reason": reason}
        return result
    automatic = False
    if execute[0].state == "primary":
        last = next((e for e in reversed([*st.prior_history,*st.history]) if e.get("planned_tap")), {})
        ack = (last.get("recommendation") or {}).get("best") or {}
        preview_matches = (
            len(previews) == 2
            and _changed_preview(
                v, previews[1], name, current["lines"], step["variant"]["lines"], header.box[1]
            )
        )
        if (ack.get("kind") in ("cancel_unprovable_training", "cancel_superseded_training", "ack_custom_receipt")
                and last.get("week") == st.week
                and st.tokubetsu_target_option is None and st.tokubetsu_pending_variant is None
                and st.tokubetsu_pending_cost is None and len(previews) == 2
                and (fees != [step["cost"]] or not preview_matches)):
            can_switch = (
                _can_switch_picker_option(v, frame, el, hits)
                and (el.kind == "button" or not preview_matches)
            )
            if can_switch:
                kind, verb = "select_custom_option", "preview"
                reason = f"{verb} {name} {step['option_label']} for {step['cost']}P"
                result["recommendation"] = {
                    "best": dict(kind=kind, reason=reason, target=name,
                                 option=step["option_label"], step_label=step["step_label"],
                                 cost=step["cost"], variant=step["record"],
                                 delta_vs_base=round(delta, 2)),
                    "options": audit["ranked"],
                }
                result["planned_tap"] = {"label": el.text, "point": list(el.centre), "reason": reason}
                return result
        automatic = bool(repeated and confirmed_copy(st, name) and not fees and not st.tokubetsu_pending_cost
                         and not st.tokubetsu_pending_variant and not st.tokubetsu_target_option
                         and ack.get("kind")=="ack_custom_receipt" and ack.get("target")==name
                         and ack.get("balance")==st.p_points and last.get("week")==st.week)
        retained_after_cancel = bool(
            not st.tokubetsu_pending_cost
            and not st.tokubetsu_pending_variant
            and not st.tokubetsu_target_option
            and ack.get("kind") == "cancel_superseded_training"
            and ack.get("target") == name
            and ack.get("option") == step["option_label"]
            and last.get("week") == st.week
            and last.get("p_points") == st.p_points
        )

        if (len(previews) != 2
                or (not automatic and fees != [step["cost"]])
                or (not automatic and not retained_after_cancel and (
                    st.tokubetsu_pending_cost != step["cost"]
                    or st.tokubetsu_pending_variant != step["record"]
                    or st.tokubetsu_target_option != step["option_label"]))
                or resolve.card_key(previews[1].text).removesuffix("+") != name.removesuffix("+")
                or tile_evidence(frame, previews[1]) != (True, False)
                or not _changed_preview(v, previews[1], name, current["lines"], step["variant"]["lines"], header.box[1])):
            return wait("training preview does not match the requested effect and debit")
        if not _picker_option_selected(v, frame, el):
            return wait("training option bracket missing")
        if not training_debit.typed_guard():
            return wait("training requires typed verification")
        el, kind, verb = execute[0], "tap_customize_confirm", "review"
    elif (execute[0].state == "dim" and not st.tokubetsu_pending_variant
          and (not fees or settled_receipt_fee) and len(previews) == 1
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


def _verified_current(view, frame, tile, name, expected, bottom):
    if _preview_matches(view, tile, name, expected, bottom):
        return True
    return bool(
        len(expected) >= 2
        and _is_standalone_zero_cost_line(expected[0])
        and zero_cost_glyph(frame, tile)
        and _preview_matches(view, tile, name, expected[1:], bottom, cost_icon=True)
    )


def visit_targets(state) -> set[str]:
    """Distinct cards customized during the current week's 特別指導 visit."""
    return {
        best.get("target")
        for ev in (*getattr(state, "prior_history", ()), *getattr(state, "history", ()))
        if ev.get("week") == state.week and ev.get("planned_tap")
        and (best := (ev.get("recommendation") or {}).get("best") or {}).get("kind")
        in ("confirm_customize", "ack_custom_receipt")
        and best.get("target")
    }


def visit_count(state) -> int:
    """Distinct cards customized during the current week's 特別指導 visit."""
    return max(int(getattr(state, "tokubetsu_customize_count", 0) or 0), len(visit_targets(state)))


def declined_targets(state) -> set[str]:
    """Cards whose further customization was intentionally declined during this week's 特別指導 visit."""
    declined: set[str] = set()
    for ev in reversed((*getattr(state, "prior_history", ()), *getattr(state, "history", ()))):
        if not isinstance(ev, dict) or not ev.get("planned_tap"):
            continue
        if ev.get("week") != state.week or ev.get("screen") != "consult":
            break
        best = (ev.get("recommendation") or {}).get("best") or {}
        kind = best.get("kind")
        if kind == "confirm_exit":
            break
        if (
            kind == "cancel_custom_picker"
            and not ev.get("dry_run")
            and norm((ev.get("planned_tap") or {}).get("label") or "") == "一覧に戻る"
            and best.get("reason") in _DECLINED_PICKER_REASONS
            and best.get("target")
        ):
            declined.add(str(best["target"]))
    return declined


def declined_remaining_custom(state) -> bool:
    """True when this week's 特別指導 visit intentionally declined further card customization."""
    for ev in reversed((*getattr(state, "prior_history", ()), *getattr(state, "history", ()))):
        if not isinstance(ev, dict) or not ev.get("planned_tap"):
            continue
        if ev.get("week") != state.week or ev.get("screen") != "consult":
            break
        best = (ev.get("recommendation") or {}).get("best") or {}
        kind = best.get("kind")
        if kind == "confirm_exit":
            break
        if (
            kind == "cancel_custom_picker"
            and not ev.get("dry_run")
            and norm((ev.get("planned_tap") or {}).get("label") or "") == "一覧に戻る"
            and best.get("reason") in _DECLINED_PICKER_REASONS
        ):
            return True
    return False


def has_remaining_customizing_target(view, cs, st) -> bool:
    """True when an already-customizing card from this visit still has an open affordable slot."""
    from gk.agent import produce

    declined = declined_targets(st)
    tried_slots = list(getattr(st, "tokubetsu_tried_slots", ()) or ())
    custom_cards = getattr(st, "custom_cards", None) or {}
    custom_slots = getattr(st, "custom_card_slots", None) or {}
    active = visit_targets(st) or set(custom_cards)
    p_points = int(getattr(st, "p_points", 0) or 0)
    for name in active:
        if name not in custom_cards or name in declined:
            continue
        slot = custom_slots.get(name)
        if slot is not None and slot in tried_slots:
            continue
        steps = produce._training_steps(name, st)
        if steps and any(int(s["cost"]) <= p_points for s in steps):
            return True
    for card in getattr(cs, "cards", ()) or ():
        el = getattr(card, "el", None)
        if el is None or el.state == "dim" or not has_customizing_badge(view, el):
            continue
        slot = produce._slot_key(card.point)
        if slot in tried_slots:
            continue
        matched = next((k for k, v in custom_slots.items() if v == slot), None)
        if matched and matched in declined:
            continue
        if matched:
            steps = produce._training_steps(matched, st)
            if not steps or not any(int(s["cost"]) <= p_points for s in steps):
                continue
        return True
    return False


def verified_exit_confirm_proof(state, *, now: float | None = None) -> str | None:
    """Return 'exit_scored' or 'exit' when the latest tap is a verified same-visit 特別指導 exit."""
    prior = list(getattr(state, "prior_history", ()) or ())
    current = list(getattr(state, "history", ()) or ())
    last = None
    from_prior = False
    for ev in reversed(current):
        if isinstance(ev, dict) and ev.get("planned_tap") and not ev.get("reason"):
            last = ev
            break
    if last is None:
        for ev in reversed(prior):
            if isinstance(ev, dict) and ev.get("planned_tap") and not ev.get("reason"):
                last = ev
                from_prior = True
                break
    if last is None:
        return None
    if (
        last.get("screen") != "consult"
        or last.get("week") != state.week
        or last.get("p_points") != state.p_points
        or last.get("dry_run")
    ):
        return None
    best = (last.get("recommendation") or {}).get("best") or {}
    if best.get("kind") != "exit":
        return None
    if norm((last.get("planned_tap") or {}).get("label") or "") not in _TRAINING_EXIT_LABELS:
        return None
    if not from_prior and now is not None and isinstance(last.get("ts"), (int, float)):
        if not 0 < float(now) - float(last["ts"]) <= 30:
            return None
    return "exit_scored" if (best.get("scored") or declined_remaining_custom(state)) else "exit"


def _matches_ppoints_token(text: str, value: int) -> bool:
    """True when `text` encodes `value` as a bare, compact `P`-affixed, or merged HUD P-point token."""
    raw = unicodedata.normalize("NFKC", fix_ocr(text or "")).strip()
    t = norm(text)
    s = str(value)
    if t == s:
        return True
    if re.fullmatch(rf"(?:P{re.escape(s)}|{re.escape(s)}P)", t, re.IGNORECASE):
        return True
    return bool(re.fullmatch(rf"\d+\s*/\s*\d+\s+{re.escape(s)}", raw))


def exit_confirm_balance_ok(view: View, cs, expected_p_points: int | None) -> bool:
    """True when an exit-confirmation modal's parsed `p_points` matches `expected_p_points`,
    is absent, or comes solely from blurred background top-HUD text above the modal."""
    if not cs.is_exit_confirm or cs.is_exchange_confirm or cs.is_customize_confirm:
        return False
    if cs.p_points is None or cs.p_points == expected_p_points:
        return True
    if expected_p_points is None:
        return False
    if any(
        cue.lower() in norm(e.text).lower()
        for e in view.elements
        for cue in _EXIT_CONFIRM_EXPLICIT_PP_CUES
    ):
        return False
    anchors = [
        e for e in view.elements
        if e.kind in ("button", "text", "dialog")
        and e.state != "primary"
        and any(cue in norm(e.text) for cue in _EXIT_CONFIRM_HEADER_CUES)
    ]
    if not anchors:
        anchors = [
            e for e in view.elements
            if e.kind in ("text", "dialog")
            and not e.state
            and any(cue in norm(e.text) for cue in _EXIT_CONFIRM_PROMPT_CUES)
        ]
    if not anchors or cs.confirm_el is None:
        return False
    modal_top = min(e.y0 for e in anchors)
    if modal_top >= cs.confirm_el.y0:
        return False
    pp_els = [e for e in view.elements if _matches_ppoints_token(e.text, cs.p_points)]
    if not pp_els:
        return False
    card_tiles = [e for e in view.all("tile") if e.tile_class in ("", "card")]
    upper_bound = min(modal_top, *(t.y0 for t in card_tiles))
    return all(
        e.kind == "text"
        and not e.state
        and e.y1 < upper_bound
        and e.centre[1] < modal_top * 0.5
        for e in pp_els
    )


def verified_prior_balance(st) -> bool:
    """True when `st.p_points` was verified on this week's training flow with no unverified spend since."""
    if st.p_points is None:
        return False
    if (
        getattr(st, "tokubetsu_pending_cost", None) is not None
        or getattr(st, "tokubetsu_pending_variant", None) is not None
    ):
        return False
    for ev in reversed((*getattr(st, "prior_history", ()), *getattr(st, "history", ()))):
        if not isinstance(ev, dict) or not ev.get("planned_tap") or ev.get("dry_run"):
            continue
        if ev.get("week") != st.week or ev.get("screen") != "consult":
            return False
        best = (ev.get("recommendation") or {}).get("best") or {}
        kind = best.get("kind")
        if kind == "cancel_custom_picker" and ev.get("p_points") == st.p_points:
            return True
        if kind == "ack_custom_receipt" and best.get("balance") == st.p_points:
            return True
        return False
    return False


def corroborated_zero_balance_grid(view: View, cs, st, *, frame=None) -> bool:
    """True on a settled 特別指導 card grid when OCR dropped `0` P-points, `st.p_points == 0`
    was just verified on this visit, and every non-dim grid card carries `Pポイント不足`."""
    if (
        view.dialog
        or not cs.is_tokubetsu_shido
        or cs.is_custom_picker
        or cs.is_customize_confirm
        or cs.is_exit_confirm
        or cs.p_points is not None
        or st.p_points != 0
        or not verified_prior_balance(st)
        or getattr(st, "tokubetsu_target_card", None)
        or getattr(st, "tokubetsu_selected_slot", None)
        or (cs.upgrade_el is not None and cs.upgrade_el.state != "dim")
        or not cs.cards
        or any(norm(e.text) in ("実行する", "一覧に戻る") for e in view.all("button"))
    ):
        return False
    active_cards = 0
    for card in cs.cards:
        el = getattr(card, "el", None)
        if el is None:
            return False
        if frame is not None:
            reading = tile_evidence(frame, el)
            if reading is None:
                return False
            _, shaded = reading
            if shaded:
                continue
        elif el.state == "dim":
            continue
        active_cards += 1
        if not has_insufficient_pp_badge(view, el):
            return False
    return active_cards > 0


def exhausted_grid(view, cs, st):
    """Both slots paid and independently confirmed, no remaining customization or other service."""
    from gk.agent import produce
    p_ok = (
        cs.p_points == st.p_points
        or (cs.p_points is None and (st.p_points == 0 or verified_prior_balance(st)))
    )
    if (view.dialog or not cs.is_tokubetsu_shido or not p_ok or cs.upgrade_el or
            visit_count(st) != produce.TOKUBETSU_MAX_PER_VISIT or not cs.exit_el
            or len(st.custom_receipts) < produce.TOKUBETSU_MAX_PER_VISIT
            or any(not confirmed_copy(st, name) for name in st.custom_receipts)
            or has_remaining_customizing_target(view, cs, st)):
        return False
    remaining=[int(m[1]) for e in view.elements if (m:=re.fullmatch(r"カスタマイズ可能スキルカードあと(\d+)枚",norm(e.text)))]
    return (remaining==[0] and cs.exit_el.state!="dim" and norm(cs.exit_el.text) in ("×終了","X終了","メ終了","終了")
            and not any(e.state=="primary" and norm(e.text)=="実行する" for e in view.elements))


def has_customizing_badge(v: View, tile: El) -> bool:
    """True when the green カスタマイズ中 badge overlays `tile` (tolerating minor OCR drops)."""
    x, y, w, h = tile.box
    return any(
        e.kind in ("text", "button")
        and bool(re.fullmatch(r"カスタマ[イズス]?[ズス]?中", norm(e.text)))
        and x <= e.centre[0] <= x + w
        and y <= e.centre[1] <= y + h
        for e in v.elements
    )


_INSUFFICIENT_PP_BADGE_RE = re.compile(
    r"(?:[Pp]?ホ(?:イ?ン?ト|イ?ント?|イン?ト?)|[Pp]?イント)不足"
)


def has_insufficient_pp_badge(v: View, tile: El) -> bool:
    """True when a `Pポイント不足` badge overlays `tile` (tolerating minor OCR drops)."""
    x, y, w, h = tile.box
    return any(
        e.kind in ("text", "button")
        and bool(_INSUFFICIENT_PP_BADGE_RE.search(ocr_norm.fold_jp_ocr(norm(e.text))))
        and x - 0.05 * w <= e.centre[0] <= x + 1.05 * w
        and y - 0.15 * h <= e.centre[1] <= y + h
        for e in v.elements
    )


def occluded_customizing_card(v: View, tile: El, base_name: str, slot: list[int], st) -> str | None:
    """Recover an upgraded card name when the カスタマイズ中 badge covers its + mark."""
    upgraded = base_name.removesuffix("+") + "+"
    if not confirmed_copy(st, upgraded) or st.custom_card_slots.get(upgraded) != slot:
        return None
    return upgraded if has_customizing_badge(v, tile) else None


def _maxed_menu_verified(view: View, header: El, entry: dict, grid_top: float) -> bool:
    """Verify a maxed card's horizontal menu strip on the 特別指導 grid.

    Accepts either all `カスタマイズ上限` badges OCR'd (`cap_count == len(options)`) or,
    when OCR drops one or more badges on dimmed option pills, at least one `カスタマイズ上限`
    badge plus every master option matched by a distinct dimmed button in the menu strip.
    Always fails closed if any active/primary button or `あとN回` label appears in the strip.
    """
    options = entry.get("options") or ()
    if not options:
        return False
    menu_els = [e for e in view.elements if header.centre[1] < e.centre[1] < grid_top]
    if any(e.kind == "button" and e.state not in ("dim", "disabled") for e in menu_els):
        return False
    if any(re.fullmatch(r"あと\d+回", norm(e.text)) for e in menu_els):
        return False
    cap_count = sum(norm(e.text).count("カスタマイズ上限") for e in view.elements)
    if cap_count == len(options):
        return True
    if cap_count <= 0 or cap_count > len(options):
        return False
    all_labels = [opt["label"] for opt in options if opt.get("label")]
    if len(all_labels) != len(options):
        return False
    dim_buttons = [e for e in menu_els if e.kind == "button" and e.state in ("dim", "disabled")]
    matched_buttons: set[int] = set()
    for opt in options:
        label = opt["label"]
        hits = [
            idx
            for idx, btn in enumerate(dim_buttons)
            if idx not in matched_buttons
            and _option_label_matches(
                option_label(ocr_norm.strip_icon_glyphs(btn.text)),
                label,
                all_labels,
            )
        ]
        if len(hits) != 1:
            return False
        matched_buttons.add(hits[0])
    return len(matched_buttons) == len(options)


def completed_grid(view, cs, st, *, frame=None):
    """After returning via 一覧に戻る, the previous card's preview stays visible above other tiles."""
    from gk.agent import produce
    from gk.exam import resolve, customs
    if (view.dialog or not cs.is_tokubetsu_shido or cs.is_custom_picker
            or not cs.customize_el or not cs.exit_el
            or not (cs.p_points == st.p_points or corroborated_zero_balance_grid(view, cs, st, frame=frame))
            or not cs.selected_name or not cs.cards
            or st.tokubetsu_target_card or st.tokubetsu_selected_slot
            or any(norm(e.text) in ("実行する", "一覧に戻る") for e in view.all("button"))):
        return False
    name = resolve.card_key(cs.selected_name)
    last = {}
    for ev in reversed([*st.prior_history, *st.history]):
        if not ev.get("planned_tap"):
            continue
        ev_best = (ev.get("recommendation") or {}).get("best") or {}
        if (
            ev_best.get("kind") in ("exit", "cancel_exit_confirm")
            and ev.get("week") == st.week
            and ev.get("p_points") == st.p_points
        ):
            continue
        last = ev
        break
    best = (last.get("recommendation") or {}).get("best") or {}
    if (best.get("kind") != "cancel_custom_picker" or best.get("target") != name
            or last.get("p_points") != st.p_points
            or last.get("week") != st.week or norm(last["planned_tap"]["label"]) != "一覧に戻る"):
        return False
    entry = produce._custom_entry_for_card(name, customs.master_customs())
    headers = [e for e in view.elements if norm(e.text) == "カスタマイズメニュー"]
    if not entry or len(headers) != 1:
        return False
    grid_tiles = [
        e for e in view.all("tile")
        if e.tile_class == "card" and headers[0].centre[1] < e.centre[1] < cs.customize_el.box[1]
    ]
    grid_top = min((t.box[1] for t in grid_tiles), default=cs.customize_el.box[1])
    if name in st.custom_cards:
        if not confirmed_copy(st, name):
            return False
        record = st.custom_cards[name]
        maxed = sum(record["pick_counts"]) == entry["max"]
        if maxed and (
            cs.customize_el.state != "dim"
            or not _maxed_menu_verified(view, headers[0], entry, grid_top)
        ):
            return False
        expected = next((v["lines"] for v in entry["variants"] if v["picks"] == record["pick_counts"]), None)
    else:
        expected = entry["lines"]
    previews = [e for e in view.all("tile") if e.tile_class == "card" and e.centre[1] < headers[0].box[1]]
    remaining = [int(m[1]) for e in view.elements if (m := re.fullmatch(r"カスタマイズ可能スキルカードあと(\d+)枚", norm(e.text)))]
    return bool(expected and len(previews) == 1
                and _verified_current(view, frame, previews[0], name, expected, headers[0].box[1])
                and remaining == [produce.TOKUBETSU_MAX_PER_VISIT - visit_count(st)])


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
    # On small tiles (~108px at 540x960), a half-pixel phase shift on the 13x15px glyph
    # drops integer-grid TM_CCOEFF_NORMED below 0.90; upsampling 2x restores sub-pixel
    # alignment without relaxing the 0.90 correlation threshold.
    up = 2 if min(w, h) < 160 else 1
    match_crop = cv2.resize(crop, (w * up, h * up), interpolation=cv2.INTER_CUBIC) if up > 1 else crop
    # The reference was observed on a 110-pixel tile. Keep a small, scale-relative tolerance.
    best=None
    for scale in (.96,1,1.04):
        tw,th=(round(m*scale*min(w,h)*up/110) for m in shape.shape[::-1])
        if min(tw,th)<7*up:
            continue
        template=cv2.resize(shape,(tw,th),interpolation=cv2.INTER_CUBIC if up > 1 else cv2.INTER_LINEAR)
        scores=cv2.matchTemplate(match_crop,template,cv2.TM_CCOEFF_NORMED)
        _,score,_,(left,top)=cv2.minMaxLoc(scores)
        if score < .90 or not (.69*w*up<left+tw/2<.95*w*up and .72*h*up<top+th/2<.96*h*up):
            continue
        if best is None or score>best[0]:
            best=(score,((x+left/up)/width,(y+top/up)/height,(tw/up)/width,(th/up)/height))
    return best[1] if best else None
