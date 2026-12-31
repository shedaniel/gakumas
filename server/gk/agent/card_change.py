"""Match change previews and observed receipts without deleting a card speculatively."""
from __future__ import annotations

import re

from gk.agent import ocr_norm, slot20
from gk.agent.scene import norm
from gk.exam import produce_pick, resolve, rulelang

MODALS = ("スキルカードチェンジ確認", "チェンジ確認")
_PASSIVE_SELECT_DESC_RE = re.compile(
    r"(?:[0-9０-９一二三四五]?枚|まで)?選択(?:時|して(?!くだ)|て獲得|し(?!てくだ)|肢を追加)"
)
_CHANGE_BLOCKED_WORDS = ("選択", "決定", "キャンセル", "受け取", "交換", "購入", "捨てる", "ますか")
_CHANGE_RECEIPT_RE = re.compile(r"(.*?)(?:にチェ[ン]?ジ|にチエンジ)(?:しました|した)?[!。]?")
_WRAPPED_CHANGE_SUFFIX_RE = re.compile(r"(?:し?ました|した)[!。]?")
_FOLDED_CARD_CACHE: tuple[int, dict[str, set[str]]] | None = None


def _receipt_candidates(view, *, min_y: float | None = None) -> list[tuple[str, object]]:
    """Build single-line and vertically wrapped dialogue candidates for change-receipt matching.

    Supports both two-line `text`/`button` wraps and wrapped verb-tail continuations
    (e.g. `...にチェンジしま` + `icon("した")` or `text("した")` extending strictly below it).
    """
    dialogue = sorted(
        (
            e for e in view.elements
            if e.kind in ("text", "button")
            and (min_y is None or e.centre[1] > min_y)
            and norm(e.text)
        ),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    candidates: list[tuple[str, object]] = [(norm(e.text), e) for e in dialogue]
    for a, b in zip(dialogue, dialogue[1:]):
        if (
            a.state not in ("dim", "disabled")
            and b.state not in ("dim", "disabled")
            and abs(b.centre[1] - a.centre[1]) <= 0.06
            and abs(b.box[0] - a.box[0]) <= 0.12
        ):
            candidates.append((norm(a.text) + norm(b.text), b))
    suffix_els = [
        e for e in view.elements
        if e.kind in ("text", "button", "icon")
        and (min_y is None or e.centre[1] > min_y)
        and _WRAPPED_CHANGE_SUFFIX_RE.fullmatch(norm(e.text))
    ]
    for a in dialogue:
        a_bottom = a.box[1] + a.box[3]
        a_text = norm(a.text)
        for b in suffix_els:
            if b is a:
                continue
            b_bottom = b.box[1] + b.box[3]
            if (
                0 < b_bottom - a_bottom <= 0.06
                and abs(b.centre[1] - a.centre[1]) <= 0.06
                and abs(b.box[0] - a.box[0]) <= 0.12
            ):
                candidates.append((a_text + norm(b.text), a))
    return candidates


def _folded_card_index() -> dict[str, set[str]]:
    """Map `ocr_norm.fold_jp_ocr(key)` → set of canonical card names, cached per `card_db` object."""
    global _FOLDED_CARD_CACHE
    db = rulelang.card_db()
    if _FOLDED_CARD_CACHE is not None and _FOLDED_CARD_CACHE[0] == id(db):
        return _FOLDED_CARD_CACHE[1]
    index: dict[str, set[str]] = {}
    for key, entry in db.items():
        canon = str(entry.get("alias_of") or key)
        folded = ocr_norm.fold_jp_ocr(key)
        if folded:
            index.setdefault(folded, set()).add(canon)
    _FOLDED_CARD_CACHE = (id(db), index)
    return index


def _canonical_card(text: str) -> str | None:
    """Resolve a card name via exact/width-folded rule-DB lookup, falling back to a unique
    `ocr_norm.fold_jp_ocr` match (e.g. `願いのカ` → `願いの力`). Fail-closed on ambiguity."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if exact := resolve.rules_canonical("card", cleaned):
        return exact
    if "++" in cleaned:
        return None
    folded = ocr_norm.fold_jp_ocr(cleaned)
    if not folded:
        return None
    matches = _folded_card_index().get(folded)
    if matches and len(matches) == 1:
        return next(iter(matches))
    return None


def _strip_old_prefix(prefix: str, old_variants: tuple[str, ...]) -> str:
    """Strip `<old>(」)?[がを]` from a change announcement prefix, allowing JP OCR lookalikes."""
    for particle in ("が", "を"):
        for variant in old_variants:
            for old_cand in (variant, f"{variant}」"):
                if prefix.startswith(old_cand + particle):
                    return prefix[len(old_cand + particle):]
    folded_variants = {ocr_norm.fold_jp_ocr(v) for v in old_variants}
    for sep in re.finditer(r"[をが]", prefix):
        head = prefix[:sep.start()].strip("「」")
        if head and "++" not in head and ocr_norm.fold_jp_ocr(head) in folded_variants:
            return prefix[sep.end():]
    return prefix


def _matching_custom_keys(state, card_name: str) -> list[str]:
    base = resolve.card_key(card_name).removesuffix("+")
    return [k for k in state.custom_cards if resolve.card_key(k).removesuffix("+") == base]


def custom_change_blocked(state, card_name: str) -> bool:
    """True when changing `card_name` cannot uniquely retire its `custom_cards` entry
    (base/+ mismatch with `custom_cards` or multiple copies of the card family in `state.deck`)."""
    key = resolve.card_key(card_name)
    matching = _matching_custom_keys(state, key)
    if not matching:
        return False
    if any(resolve.card_key(k) != key for k in matching):
        return True
    base = key.removesuffix("+")
    return sum(1 for c in state.deck if resolve.card_key(c).removesuffix("+") == base) != 1


def _clear_replaced_custom_card(state, old: str) -> None:
    """Retire customization metadata when the sole tracked copy of a customized card is replaced."""
    old_key = resolve.card_key(old)
    for store_name in ("custom_cards", "custom_card_slots", "custom_receipts"):
        store = getattr(state, store_name, None)
        if isinstance(store, dict):
            for k in [k for k in store if resolve.card_key(k) == old_key]:
                store.pop(k, None)


def _preview_matches_old(state, old: str, candidate: str) -> bool:
    """Match `old` exactly, or `old+` when the grid tile emitted the base name and `old+` is not separately in `state.deck`."""
    cand = resolve.card_key(candidate)
    if cand == old:
        return True
    if _matching_custom_keys(state, old):
        return False
    return (
        not old.endswith("+")
        and cand == f"{old}+"
        and state._deck_index(cand) is None
    )


def remember(state, view, rec, *, ts: float | None = None):
    """Only called after a guarded input. Never persist authority to submit a replacement."""
    name = rec.get("change")
    state.pending_change = None
    if name:
        key = resolve.card_key(name)
        if state._deck_index(key) is None and key.endswith("+") and state._deck_index(key[:-1]) is not None:
            key = key[:-1]
        phase = "receipt" if rec.get("action") == "confirm_change" else "preview"
        anchor_ts = float(view.ts) if ts is None else float(ts)
        state.pending_change = (key, phase, anchor_ts, tuple(state.deck))


def _source(state, view, phase):
    pending = state.pending_change
    if not pending or pending[1] != phase or not 0 < view.ts-pending[2] <= 60 or tuple(state.deck) != pending[3]:
        return None
    old = pending[0]
    if state._deck_index(old) is None or old not in rulelang.card_db():
        return None
    if custom_change_blocked(state, old):
        return None
    return old


def pending_receipt_source(state, view) -> str | None:
    """Return the verified outgoing card name when an active `confirm_change` receipt is pending."""
    return _source(state, view, "receipt")


def _is_change_confirm_label(text: str) -> bool:
    """Match `チェンジ` / `チェンジする` allowing at most one leading OCR icon glyph via shared Rust `ocr_norm`."""
    cleaned = norm(ocr_norm.strip_icon_glyphs(text, strip_p=False))
    return any(
        ocr_norm.strip_picker_icon_prefix(cleaned, verb) == verb
        for verb in ("チェンジ", "チェンジする", "チエンジ", "チエンジする")
    )


def _preview_titles(view) -> set[str]:
    """Canonical card titles read by OCR in `view`, excluding `tile` icon-matcher guesses.

    Accepts `text` elements anywhere (including confirmation modals) and non-dim `icon`
    OCR elements in the top preview band (`centre[1] < 0.30`), where the scene classifier
    occasionally tags a preview card title box as `icon` instead of `text`.
    """
    titles: set[str] = set()
    for e in view.elements:
        if e.state in ("dim", "disabled"):
            continue
        if e.kind == "text" or (e.kind == "icon" and e.centre[1] < 0.30):
            if name := resolve.rules_canonical("card", e.text):
                titles.add(name)
    return titles


def confirmation(state, view, report):
    """Accept a canonical preview of the just-tapped tile, or its own continuation modal."""
    rec = report.get("recommendation") or {}
    modal = rec.get("modal") in MODALS
    if not modal and rec.get("action") != "confirm_change":
        return True
    old = _source(state, view, "receipt" if modal else "preview")
    tap = report.get("planned_tap") or {}
    buttons = [e for e in view.all("button") if e.state == "primary" and e.text == tap.get("label")
               and list(e.centre) == tap.get("point")]
    if not old or len(buttons) != 1:
        return False
    titles = _preview_titles(view)
    if modal:
        return (view.dialog is not None and norm(view.dialog.text) in MODALS
                and (norm(buttons[0].text) in ("決定", "はい", "OK")
                     or _is_change_confirm_label(buttons[0].text))
                and all(_preview_matches_old(state, old, t) for t in titles)
                and any("スキルカードをチェンジしますか" in norm(e.text) for e in view.elements))
    selected = report["parsed"].get("selected_name")
    if not selected:
        return False
    sel_key = resolve.card_key(selected)
    return (not view.dialog and _preview_matches_old(state, old, sel_key)
            and sel_key in titles and _is_change_confirm_label(buttons[0].text))


def reselect_for_resume(state, view, report):
    """When resuming onto a `change_pick` screen with a card already selected (`pending_change is None`),
    return `(deck_key, tile_el)` to tap in the grid so a guarded tap establishes `pending_change`."""
    if state.pending_change is not None or view.dialog or report.get("screen") != "change_pick":
        return None
    rec = report.get("recommendation") or {}
    if rec.get("action") != "confirm_change":
        return None
    selected = (report.get("parsed") or {}).get("selected_name") or rec.get("change")
    if not selected:
        return None
    sel_key = resolve.card_key(selected)
    if state._deck_index(sel_key) is not None:
        deck_key = sel_key
    elif sel_key.endswith("+") and state._deck_index(sel_key[:-1]) is not None:
        deck_key = sel_key[:-1]
    else:
        return None
    if deck_key not in rulelang.card_db():
        return None
    if custom_change_blocked(state, deck_key):
        return None
    if sel_key != deck_key and _matching_custom_keys(state, deck_key):
        return None
    if sel_key not in _preview_titles(view):
        return None
    from gk.agent import produce as p
    dp = p.parse_change_pick(view)
    if dp.is_confirm_modal or not dp.confirm_enabled:
        return None
    base = deck_key.removesuffix("+")
    plus = f"{base}+"
    both_in_deck = state._deck_index(base) is not None and state._deck_index(plus) is not None
    badges = view.all("badge")
    for c in dp.selectable_candidates:
        if c.el.kind != "tile" or c.el.state in ("dim", "disabled"):
            continue
        c_key = resolve.card_key(c.name)
        if c_key.removesuffix("+") != base:
            continue
        if both_in_deck:
            has_badge = any(
                c.el.box[0] < b.centre[0] <= c.el.box[0] + c.el.box[2] * 1.15
                and c.el.box[1] <= b.centre[1] <= c.el.box[1] + c.el.box[3]
                for b in badges
            )
            if (c_key.endswith("+") or has_badge) != sel_key.endswith("+"):
                continue
        return deck_key, c.el
    return None


def _has_conflicting_outgoing(body: str, old_variants: tuple[str, ...]) -> bool:
    """True when `body` explicitly names a different canonical outgoing card before `を`/`が`."""
    folded_old = {ocr_norm.fold_jp_ocr(v) for v in old_variants}
    for sep in re.finditer(r"[をが]", body):
        head = body[:sep.start()].strip("「」")
        if not head or "++" in head:
            continue
        if ocr_norm.fold_jp_ocr(head) in folded_old:
            return False
        if _canonical_card(head):
            return True
    return False


def _match_active_receipt(
    candidates: list[tuple[str, object]],
    old_variants: tuple[str, ...],
) -> tuple[object, str | None] | None:
    """Select the best fail-closed receipt line for an active `pending_change`.

    Evaluates all single-line and vertically wrapped candidates so a wrapped
    replacement name (e.g. `Xをありがとうの言` + `葉+にチェンジしました`) is not
    rejected prematurely by its single-line fragment `葉+にチェンジしました`.
    """
    matched_by_el: list[tuple[str, object]] = []
    for text, el in candidates:
        m = _CHANGE_RECEIPT_RE.fullmatch(text)
        if not m or el.state in ("dim", "disabled"):
            continue
        matched_by_el.append((m[1], el))
    if not matched_by_el:
        return None
    conflicting_els = {
        id(el) for body, el in matched_by_el
        if body and _has_conflicting_outgoing(body, old_variants)
    }
    non_empty_els = {id(el) for body, el in matched_by_el if body}
    bare_match: tuple[object, str | None] | None = None
    empty_match: tuple[object, None] | None = None
    for body, el in matched_by_el:
        if id(el) in conflicting_els:
            continue
        raw = body.lstrip("「")
        prefix = _strip_old_prefix(raw, old_variants)
        if prefix:
            name = _canonical_card(prefix.strip("「」"))
            if not name:
                continue
            if prefix != raw:
                return el, name
            if bare_match is None:
                bare_match = (el, name)
        elif id(el) not in non_empty_els and empty_match is None:
            empty_match = (el, None)
    return bare_match or empty_match


def _apply_replacement(state, old, new, db) -> bool:
    """Apply a verified one-for-one grant without firing deck-growth triggers."""
    idx = state._deck_index(old)
    if idx is None:
        return False
    other = state.deck[:idx] + state.deck[idx + 1:]
    if len(produce_pick._add_card_to_deck(other, new, db)) != len(state.deck):
        return False
    state.deck[idx] = new
    state.acquired_cards.append(new)
    _clear_replaced_custom_card(state, old)
    return True


def receipt(state, view):
    """An observed replacement is one for one. Preserve duplicate multiplicity and exact upgrades."""
    old = _source(state, view, "receipt")
    if not old or view.dialog:
        return None
    replacement = set()
    candidates = _receipt_candidates(view)
    old_variants = (
        (old, f"{old}+")
        if not old.endswith("+") and state._deck_index(f"{old}+") is None and not _matching_custom_keys(state, old)
        else (old,)
    )
    matched = _match_active_receipt(candidates, old_variants)
    if matched is None:
        return None
    tap_el, matched_name = matched
    if matched_name:
        replacement.add(matched_name)
    for e in view.elements:
        if e.kind in ("text", "button") and (name := _canonical_card(e.text)) and name not in old_variants:
            replacement.add(name)
    if len(replacement) != 1:
        return None
    new = replacement.pop()
    db = rulelang.card_db()
    if (new in old_variants or new not in db or not slot20.plan_allows(state.plan, db[new].get("plan"))
            or any(e.state == "primary" and e != tap_el and resolve.card_key(e.text) != new
                   for e in view.all("button"))):
        return None
    if not _apply_replacement(state, old, new, db):
        return None
    state.pending_change = None
    return tap_el, {"action": "dismiss_popup", "cues": ["にチェンジ"], "outgoing": old,
                      "replacement": new, "deck_count": len(state.deck)}


def _has_blocked_control_text(view) -> bool:
    for e in view.elements:
        if not e.text:
            continue
        txt = norm(e.text)
        if e.kind == "text":
            txt = _PASSIVE_SELECT_DESC_RE.sub("", txt)
        if any(w in txt for w in _CHANGE_BLOCKED_WORDS):
            return True
    text_els = sorted(
        (e for e in view.elements if e.kind == "text" and norm(e.text)),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    for i, a in enumerate(text_els):
        for b in text_els[i + 1:]:
            dy = b.centre[1] - a.centre[1]
            if dy > 0.06 and abs(dy) >= 2 * max(a.box[3], b.box[3], 0.015):
                break
            same_col_next = 0 <= dy <= 0.06 and (
                abs(b.box[0] - a.box[0]) <= 0.12
                or abs(b.centre[0] - a.centre[0]) <= 0.12
                or min(a.box[0] + a.box[2], b.box[0] + b.box[2]) > max(a.box[0], b.box[0])
            )
            left, right = (a, b) if a.box[0] <= b.box[0] else (b, a)
            same_row_next = (
                abs(dy) < 2 * max(a.box[3], b.box[3], 0.015)
                and -0.02 <= right.box[0] - (left.box[0] + left.box[2]) <= 0.15
            )
            if same_col_next:
                joined = _PASSIVE_SELECT_DESC_RE.sub("", norm(a.text) + norm(b.text))
                if any(w in joined for w in _CHANGE_BLOCKED_WORDS):
                    return True
            if same_row_next:
                joined = _PASSIVE_SELECT_DESC_RE.sub("", norm(left.text) + norm(right.text))
                if any(w in joined for w in _CHANGE_BLOCKED_WORDS):
                    return True
    return False


def passive_receipt(state, view):
    """Handle an unprompted support-event card change (`XをYにチェンジしました`) and sync `state.deck`."""
    if view.dialog or state.pending_change or any(e.state == "primary" for e in view.all("button")):
        return None
    if _has_blocked_control_text(view):
        return None

    tiles = [e for e in view.elements if e.kind == "tile" and e.tile_class == "card"]
    if len(tiles) != 1:
        return None
    tile = tiles[0]
    tile_bottom = tile.box[1] + tile.box[3]

    candidates = _receipt_candidates(view, min_y=tile_bottom)
    if not candidates:
        return None

    matched = None
    for text, tap_el in candidates:
        m = _CHANGE_RECEIPT_RE.fullmatch(text)
        if not m or not m[1]:
            continue
        if tap_el.state in ("dim", "disabled"):
            continue
        body = m[1]
        for sep in re.finditer(r"[をが]", body):
            old = _canonical_card(body[:sep.start()].strip("「」"))
            new = _canonical_card(body[sep.end():].strip("「」"))
            if old and new:
                matched = (old, new, tap_el)
                break
        if matched:
            break
    if not matched:
        return None

    old, new, tap_el = matched
    db = rulelang.card_db()
    if (old == new or new not in db or not slot20.plan_allows(state.plan, db[new].get("plan"))
            or custom_change_blocked(state, old)):
        return None

    has_card_label = any(
        e.kind in ("text", "button")
        and tile.centre[1] < e.centre[1] < tap_el.centre[1]
        and abs(e.centre[0] - tile.centre[0]) <= max(tile.box[2], 0.15)
        and _canonical_card(e.text) == new
        for e in view.elements
    )
    if not has_card_label:
        return None

    old_key = resolve.card_key(old)
    new_key = resolve.card_key(new)
    has_replacement_in_deck = any(resolve.card_key(c) == new_key for c in state.deck)
    last_passive = getattr(state, "_last_passive_change", None)
    if (
        has_replacement_in_deck
        and last_passive is not None
        and last_passive[:3] == (state.week, old_key, new_key)
        and float(view.ts) >= float(last_passive[3])
    ):
        return None, {"action": "wait_reward_transition", "cues": ["にチェンジ"]}

    if has_replacement_in_deck:
        for row in reversed([*state.prior_history, *state.history]):
            if row.get("week") != state.week or row.get("dry_run"):
                break
            rec = row.get("recommendation") or {}
            if (
                row.get("screen") == "popup_reward"
                and rec.get("action") == "dismiss_popup"
                and resolve.card_key(str(rec.get("outgoing") or "")) == old_key
                and resolve.card_key(str(rec.get("replacement") or "")) == new_key
                and float(view.ts) >= float(row.get("ts") or 0)
            ):
                return None, {"action": "wait_reward_transition", "cues": ["にチェンジ"]}
            if row.get("planned_tap"):
                break

    if not _apply_replacement(state, old, new, db):
        return None
    state._last_passive_change = (state.week, old_key, new_key, float(view.ts))
    return tap_el, {"action": "dismiss_popup", "cues": ["にチェンジ"], "outgoing": old,
                      "replacement": new, "deck_count": len(state.deck)}
