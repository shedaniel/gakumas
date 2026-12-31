"""Strictly fail-closed guarded AP drink restoration (`ap-drink`).

Restores AP on Idle Home using ONLY verified free `APドリンク` items with ZERO jewel or
real-money spend. Every tap target is derived from detected OCR/UI anchors on the live
scene (zero hardcoded coordinates).

Safety invariants:
1. `ProduceGuard` (`server/gk/agent/produce_guard.py` / `crates/gk-produce/src/guard.rs`)
   remains completely untouched and continues to hard-block `AP回復`/`APドリンク`/jewels
   for all produce and other routines.
2. On Idle Home, only taps inside the detected `XX/100` AP pill (strictly left of any
   detected jewel pill).
3. Inside the `AP回復` modal, strictly excludes any row mentioning `ジュエル`/`無償`/`有償`/
   `石`/`購入`/`課金`/`ショップ`/real-money prices and hard-aborts on any shop/billing/
   gacha/destructive cue.
4. On any confirmation modal, requires positive `APドリンク` text AND zero `ジュエル`/
   `石`/`購入`/`課金`/`ショップ`/currency-price cues anywhere in the modal.
5. On any unexpected or ambiguous screen, fails closed, saves a diagnostic snapshot when
   possible, and never taps blind.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import cv2
import numpy as np

from gk.agent import produce_guard
from gk.agent.scene import El, View, norm

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.ap_drink")

_CONFIRM_PREFIXES = "→>＞✓✔○●・▶▷» "
_CLOSE_PREFIXES = _CONFIRM_PREFIXES + "×✕Xx"

_AP_PILL_RE = re.compile(r"^(?:(\d{1,3})\s*)?/\s*(\d{2,3})\+?$")
_AP_PILL_SLASHLESS_RE = re.compile(r"^\d{2,5}\+?$")
_JEWEL_PILL_RE = re.compile(r"^\d[\d,]*\+?$")
_AP_PAIR_RE = re.compile(r"(\d{1,3})\s*/\s*(\d{2,3})")
_DRINK_NUM_RE = re.compile(r"APドリンク\s*(\d+)", re.IGNORECASE)
_OWNED_COUNT_RE = re.compile(r"(?:所持(?:数)?\s*[:：]?\s*(\d+)|[×xX]\s*(\d+)|(\d+)\s*個)")
_CURRENCY_PRICE_RE = re.compile(
    r"(?:[¥￥$]\s*\d[\d,]*|\d[\d,]*\s*円|\b(?:JPY|USD)\s*\d*)",
    re.IGNORECASE,
)

_JEWEL_CUES: tuple[str, ...] = (
    "ジュエル",
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "無償",
    "有償",
    "石",
)

_HARD_FORBIDDEN_CUES: tuple[str, ...] = (
    "購入",
    "課金",
    "ショップ",
    "ガシャ",
    "ガチャ",
    "決済",
    "特定商取引",
    "特商法",
    "資金決済",
    "DMMポイント",
    "DMMPOINT",
    "削除",
    "売却",
    "変換",
    "破棄",
    "リタイア",
    "あきらめる",
    "諦める",
    "初期化",
    "リセット",
    "引き継ぎ",
)

_ROW_ACTION_LABELS: frozenset[str] = frozenset({
    "使用する",
    "回復する",
    "使う",
    "使用",
    "選択",
    "選択する",
    "+",
})

_CONFIRM_BUTTON_LABELS: frozenset[str] = frozenset({
    "使用する",
    "回復する",
    "決定",
    "決定する",
    "はい",
})

_CANCEL_OR_CLOSE_LABELS: frozenset[str] = frozenset({
    "キャンセル",
    "閉じる",
    "いいえ",
    "戻る",
})

_ALLOWED_LIST_GUARD_CATEGORIES: frozenset[str] = frozenset({"ap_refill", "jewel_spend"})
_ALLOWED_DRINK_ONLY_GUARD_CATEGORIES: frozenset[str] = frozenset({"ap_refill"})

_MODAL_TIMEOUT = 10.0
_HOME_TIMEOUT = 12.0


def _failed(msg: str) -> Exception:
    from gk.agent.actions import Failed
    return Failed(msg)


def _parse_int_arg(raw: object, name: str, *, default: int, minimum: int, maximum: int) -> int:
    text = unicodedata.normalize("NFKC", str(raw if raw is not None else default)).strip()
    if not text:
        return default
    try:
        val = int(text)
    except ValueError as e:
        raise _failed(f"invalid {name}={raw!r}; expected integer in [{minimum}, {maximum}]") from e
    if not (minimum <= val <= maximum):
        raise _failed(f"invalid {name}={val}; expected integer in [{minimum}, {maximum}]")
    return val


def _parse_bool_arg(raw: object, *, default: bool = False) -> bool:
    text = unicodedata.normalize("NFKC", str(raw if raw is not None else "")).strip().lower()
    if not text:
        return default
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise _failed(f"invalid boolean arg {raw!r}; expected '0' or '1'")


def _scene_diag(v: View) -> str:
    parts = [
        f"{e.kind}({e.state or '-'}):{e.text!r}@{e.box[0]:.2f},{e.box[1]:.2f}"
        for e in v.elements[:24]
    ]
    suffix = f" (+{len(v.elements) - 24} more)" if len(v.elements) > 24 else ""
    return f"screen={v.name} elements=[{', '.join(parts)}]{suffix}"


async def _save_fail_snapshot(r: Run, v: View, tag: str) -> str | None:
    """Best-effort save scene JSON (+ frame JPG if available) for post-mortem diagnosis."""
    cfg = getattr(getattr(r, "service", None), "cfg", None)
    data_dir = getattr(cfg, "data", None)
    if not data_dir:
        return None
    try:
        out_dir = Path(data_dir) / "produce" / "reviews"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_tag = re.sub(r"[^a-zA-Z0-9_-]+", "-", tag).strip("-") or "fail"
        base = out_dir / f"ap-drink-{stamp}-{safe_tag}"
        payload = getattr(r.service, "scene_raw", None) or {
            "ts": v.ts,
            "size": list(v.size) if v.size else None,
            "elements": [
                {"kind": e.kind, "box": list(e.box), "text": e.text, "state": e.state}
                for e in v.elements
            ],
        }
        base.with_suffix(".json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if hasattr(r, "frame") and getattr(r.service, "_grabber", None) is not None:
            try:
                frame = await r.frame()
                if isinstance(frame, np.ndarray) and frame.ndim == 3 and frame.size > 0:
                    await asyncio.to_thread(cv2.imwrite, str(base.with_suffix(".jpg")), frame)
            except Exception:
                pass
        return str(base.with_suffix(".json"))
    except Exception:
        return None


def _modal_elements(v: View) -> list[El]:
    """Return elements belonging to the active dialog (or all elements if no dialog box)."""
    d = v.dialog
    if d is None:
        return list(v.elements)
    pad_x = 0.03
    pad_y = 0.03
    return [
        e
        for e in v.elements
        if e is d
        or (
            d.x0 - pad_x <= e.cx <= d.x1 + pad_x
            and d.y0 - pad_y <= e.cy <= d.y1 + pad_y
        )
    ]


def _has_currency_price(text: str) -> bool:
    return bool(_CURRENCY_PRICE_RE.search(unicodedata.normalize("NFKC", text or "")))


def _has_hard_forbidden_cue(text: str) -> str | None:
    raw = unicodedata.normalize("NFKC", text or "")
    if _has_currency_price(raw):
        return "currency_price"
    nt = norm(raw).upper()
    for cue in _HARD_FORBIDDEN_CUES:
        if cue.upper() in nt:
            return cue
    return None


def _has_jewel_cue(text: str) -> str | None:
    nt = norm(text or "").upper()
    for cue in _JEWEL_CUES:
        if cue.upper() in nt:
            return cue
    return None


def _check_modal_safety(v: View, *, allow_jewel_row: bool) -> str | None:
    """Return an error reason string if the modal fails safety checks, else None."""
    els = _modal_elements(v)
    for e in els:
        if bad := _has_hard_forbidden_cue(e.text):
            return f"forbidden cue {bad!r} in {e.text!r}"
        if not allow_jewel_row:
            if jewel := _has_jewel_cue(e.text):
                return f"jewel cue {jewel!r} in {e.text!r}"

    modal_view = View(els, ts=v.ts, size=v.size)
    report = produce_guard.classify_danger(modal_view)
    allowed_cats = (
        _ALLOWED_LIST_GUARD_CATEGORIES
        if allow_jewel_row
        else _ALLOWED_DRINK_ONLY_GUARD_CATEGORIES
    )
    bad_cats = [c for c in report.categories if c not in allowed_cats]
    if bad_cats:
        return f"guard categories {','.join(bad_cats)}: {report.screen_summary}"
    return None


# ───────────────────────────── Step A: Idle Home AP bar ─────────────────────────────

def find_home_ap_pill(v: View) -> El | None:
    """Locate the unique top-bar AP readout pill (`XX/100`, `/100`, or slash-dropped `100`) on Idle Home."""
    if not v.is_home:
        return None
    cands: list[El] = []
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        if e.y0 >= 0.08:
            continue
        t = norm(e.text)
        if not t or "," in t:
            continue
        if _has_jewel_cue(t) or _has_hard_forbidden_cue(t):
            continue
        if _AP_PILL_RE.fullmatch(t):
            cands.append(e)
    if len(cands) == 1:
        return cands[0]
    btns = [e for e in cands if e.kind == "button"]
    if len(btns) == 1:
        return btns[0]
    if cands:
        return None

    # Fail-closed fallback when full-frame OCR drops `/` (e.g. `36/100` -> `100`):
    # require a unique top-bar pill button strictly left of a corroborated numeric jewel pill.
    # `read_home_ap()` still verifies `XX/100` via 3x cropped OCR on this pill box.
    slashless: list[El] = []
    for e in v.elements:
        if e.kind != "button" or e.y0 >= 0.08 or e.w < 0.15 or e.h > 0.06:
            continue
        t = norm(e.text)
        if not t or "," in t or not _AP_PILL_SLASHLESS_RE.fullmatch(t):
            continue
        if _has_jewel_cue(t) or _has_hard_forbidden_cue(t):
            continue
        if find_home_jewel_pill(v, e) is not None:
            slashless.append(e)
    return slashless[0] if len(slashless) == 1 else None


def find_home_jewel_pill(v: View, ap_pill: El) -> El | None:
    """Locate the numeric top-bar jewel pill sitting to the right of `ap_pill`, if detected."""
    cands = [
        e
        for e in v.elements
        if e is not ap_pill
        and e.kind in ("button", "text")
        and e.y0 < 0.08
        and e.cx > ap_pill.cx
        and e.x0 > ap_pill.x0
        and abs(e.cy - ap_pill.cy) <= max(0.03, ap_pill.h * 1.5)
        and bool(_JEWEL_PILL_RE.fullmatch(norm(e.text)))
    ]
    if not cands:
        return None
    return min(cands, key=lambda e: e.x0)


def parse_home_ap_from_view(v: View, ap_pill: El) -> tuple[int, int] | None:
    """Parse `(current_ap, max_ap)` from the detected Home AP pill and adjacent OCR elements."""
    m = _AP_PAIR_RE.search(norm(ap_pill.text))
    if m:
        cur, mx = int(m.group(1)), int(m.group(2))
        if 0 <= cur <= 999 and 20 <= mx <= 999:
            return (cur, mx)

    # Fallback: `/100` in ap_pill with leading digits in a separate OCR element on the same band.
    m_max = _AP_PILL_RE.fullmatch(norm(ap_pill.text))
    if m_max and m_max.group(2):
        mx = int(m_max.group(2))
        if 20 <= mx <= 999:
            same_row_nums = [
                e
                for e in v.elements
                if e is not ap_pill
                and e.kind in ("text", "button")
                and abs(e.cy - ap_pill.cy) <= max(0.025, ap_pill.h * 1.2)
                and ap_pill.x0 - 0.05 <= e.cx <= ap_pill.cx + 0.02
                and re.fullmatch(r"\d{1,3}", norm(e.text))
            ]
            if len(same_row_nums) == 1:
                cur = int(norm(same_row_nums[0].text))
                if 0 <= cur <= 999:
                    return (cur, mx)
    return None


def _parse_ap_from_ocr_scene(scene_dict: dict) -> tuple[int, int] | None:
    """Parse `(current_ap, max_ap)` from a cropped OCR `Reader` response."""
    els = scene_dict.get("elements") or ()
    texts = [norm(str(e.get("text") or "")) for e in els if isinstance(e, dict)]
    joined = "".join(texts)
    for candidate in (*texts, joined):
        m = _AP_PAIR_RE.search(candidate)
        if m:
            cur, mx = int(m.group(1)), int(m.group(2))
            if 0 <= cur <= 999 and 20 <= mx <= 999:
                return (cur, mx)
    return None


async def read_home_ap(r: Run, v: View, ap_pill: El) -> tuple[int, int] | None:
    """Read `(current_ap, max_ap)` from `v`, falling back to upscaled OCR on the detected `ap_pill` box."""
    parsed = parse_home_ap_from_view(v, ap_pill)
    if parsed is not None:
        return parsed

    reader = getattr(getattr(r, "service", None), "reader", None)
    if reader is None or not hasattr(r, "frame"):
        return None
    try:
        frame = await r.frame()
    except Exception:
        return None
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return None

    h, w = frame.shape[:2]
    x0 = max(0, int(round(ap_pill.x0 * w)) - 2)
    y0 = max(0, int(round(ap_pill.y0 * h)) - 2)
    x1 = min(w, int(round(ap_pill.x1 * w)) + 2)
    y1 = min(h, int(round(ap_pill.y1 * h)) + 2)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = frame[y0:y1, x0:x1]
    upscaled = cv2.resize(crop, (crop.shape[1] * 3, crop.shape[0] * 3), interpolation=cv2.INTER_CUBIC)
    try:
        ocr_scene = await asyncio.to_thread(reader, upscaled, ocr_only=True)
    except Exception as e:
        log.warning("ap-drink cropped AP OCR failed: %s", e)
        return None
    return _parse_ap_from_ocr_scene(ocr_scene)


def home_ap_plus_target(v: View, ap_pill: El) -> tuple[El, tuple[float, float]] | None:
    """Derive the safe `+` tap target strictly anchored to `ap_pill` and strictly left of any jewel pill."""
    jewel_pill = find_home_jewel_pill(v, ap_pill)
    safe_max_x = (jewel_pill.x0 - 0.01) if jewel_pill is not None else ap_pill.x1

    # Prefer an explicit OCR `+` element anchored to the right edge of the AP pill.
    plus_cands = [
        e
        for e in v.elements
        if e is not ap_pill
        and e.kind in ("button", "icon", "text")
        and norm(e.text) == "+"
        and abs(e.cy - ap_pill.cy) <= max(0.025, ap_pill.h * 1.2)
        and ap_pill.cx <= e.cx <= min(ap_pill.x1 + 0.03, safe_max_x)
    ]
    if len(plus_cands) == 1:
        el = plus_cands[0]
        return el, el.centre

    # Otherwise derive the `+` position inside the right end of the detected AP pill box.
    tap_x = ap_pill.x0 + ap_pill.w * 0.88
    tap_y = ap_pill.cy
    if not (ap_pill.x0 < tap_x < ap_pill.x1):
        return None
    if jewel_pill is not None and tap_x >= jewel_pill.x0 - 0.01:
        return None
    return ap_pill, (tap_x, tap_y)


# ───────────────────────────── Step B: AP回復 list modal ─────────────────────────────

def is_ap_refill_modal(v: View) -> bool:
    """True when `v` is the `AP回復` modal (and passes hard safety checks)."""
    if v.is_home:
        return False
    if _check_modal_safety(v, allow_jewel_row=True) is not None:
        return False
    els = _modal_elements(v)
    if v.dialog is not None and "AP回復" in norm(v.dialog.text).upper():
        return True
    has_header = any(
        e.kind in ("text", "button") and "AP回復" in norm(e.text).upper()
        for e in els
    )
    has_drink = any(
        e.kind in ("text", "button") and "APドリンク" in norm(e.text).upper()
        for e in els
    )
    return has_header and (v.dialog is not None or has_drink)


def _drink_priority(label: str) -> tuple[int, int, str]:
    """Prefer smaller drinks first (10 < 30 < other numeric < plain < MAX)."""
    nt = norm(label).upper()
    if "MAX" in nt:
        return (2, 9999, nt)
    m = _DRINK_NUM_RE.search(nt)
    if m:
        return (0, int(m.group(1)), nt)
    return (1, 0, nt)


def _parse_owned_count(texts: list[str]) -> int | None:
    """Return parsed owned count from row texts, or None if not readable."""
    for raw in texts:
        nt = norm(raw)
        if "APドリンク" in nt.upper():
            # Strip the drink's own numeric suffix (e.g. `APドリンク10`) before checking owned count.
            nt = _DRINK_NUM_RE.sub("APドリンク", nt)
        m = _OWNED_COUNT_RE.search(nt)
        if m:
            for g in m.groups():
                if g is not None:
                    return int(g)
    return None


def select_ap_drink_action(v: View) -> tuple[str, El, El] | None:
    """Select the safest, preferred `APドリンク` row and its action button inside `AP回復`.

    Returns `(drink_label, drink_el, action_btn)` or `None` (fail-closed) if:
    - modal fails hard safety checks,
    - no `APドリンク` row with `所持 >= 1` (or non-zero) and a non-dim action button exists,
    - any candidate button overlaps or sits closer to a `ジュエル`/`石` row.
    """
    if not is_ap_refill_modal(v):
        return None
    els = _modal_elements(v)
    jewel_els = [e for e in els if _has_jewel_cue(e.text) is not None]

    def _overlaps_jewel_row(el: El) -> bool:
        for j in jewel_els:
            band = max(0.05, j.h * 2.0, el.h * 1.5)
            if abs(el.cy - j.cy) <= band:
                return True
        return False

    drink_els = [
        e
        for e in els
        if e.kind in ("text", "button")
        and "APドリンク" in norm(e.text).upper()
        and _has_jewel_cue(e.text) is None
        and _has_hard_forbidden_cue(e.text) is None
        and not _overlaps_jewel_row(e)
    ]
    if not drink_els:
        return None

    candidates: list[tuple[tuple[int, int, str], str, El, El]] = []
    for d_el in drink_els:
        row_tol = max(0.055, d_el.h * 2.5)
        row_els = [e for e in els if abs(e.cy - d_el.cy) <= row_tol]

        # Reject the entire row if any element in the same Y-band mentions jewels or forbidden cues.
        if any(_has_jewel_cue(e.text) is not None or _has_hard_forbidden_cue(e.text) is not None for e in row_els):
            continue

        # Skip drinks with explicitly 0 owned.
        owned = _parse_owned_count([e.text for e in row_els])
        if owned is not None and owned <= 0:
            continue

        # Locate non-dim action button aligned to this APドリンク row.
        row_btns: list[El] = []
        for b in row_els:
            if b.kind != "button" or b.state == "dim":
                continue
            if _overlaps_jewel_row(b):
                continue
            if jewel_els and min(abs(b.cy - j.cy) for j in jewel_els) <= abs(b.cy - d_el.cy):
                continue
            lbl = norm(b.text).lstrip(_CONFIRM_PREFIXES)
            if not lbl or lbl in _CANCEL_OR_CLOSE_LABELS:
                continue
            if _has_jewel_cue(b.text) is not None or _has_hard_forbidden_cue(b.text) is not None:
                continue
            if lbl in _ROW_ACTION_LABELS:
                row_btns.append(b)

        target_btn: El | None = None
        if len(row_btns) == 1:
            target_btn = row_btns[0]
        elif len(row_btns) > 1:
            # Prefer explicit 使用する/回復する over generic `+`
            explicit = [b for b in row_btns if norm(b.text).lstrip(_CONFIRM_PREFIXES) in ("使用する", "回復する", "使う")]
            if len(explicit) == 1:
                target_btn = explicit[0]
        elif d_el.kind == "button" and d_el.state != "dim":
            target_btn = d_el

        if target_btn is None:
            continue

        label = norm(d_el.text)
        candidates.append((_drink_priority(label), label, d_el, target_btn))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    _, label, d_el, target_btn = candidates[0]
    return label, d_el, target_btn


# ───────────────────────────── Step C: APドリンク confirmation modal ─────────────────────────────

def is_ap_drink_confirm_modal(v: View) -> bool:
    """Strictly verify `v` is an `APドリンク` confirmation/quantity modal with ZERO jewel cues."""
    if v.is_home:
        return False
    if _check_modal_safety(v, allow_jewel_row=False) is not None:
        return False
    els = _modal_elements(v)
    joined = " ".join(norm(e.text) for e in els if e.text)
    if "APドリンク" not in joined.upper():
        return False
    has_confirm_cue = any(
        cue in joined
        for cue in ("確認", "使用しますか", "回復しますか", "使用する個数", "使用個数", "アイテム使用")
    )
    if not has_confirm_cue:
        return False
    return _find_confirm_button_raw(els) is not None


def _find_confirm_button_raw(els: list[El]) -> El | None:
    cands: list[El] = []
    for b in els:
        if b.kind != "button" or b.state == "dim":
            continue
        if _has_jewel_cue(b.text) is not None or _has_hard_forbidden_cue(b.text) is not None:
            continue
        lbl = norm(b.text).lstrip(_CONFIRM_PREFIXES)
        if lbl in _CANCEL_OR_CLOSE_LABELS:
            continue
        if lbl in _CONFIRM_BUTTON_LABELS:
            cands.append(b)
    if len(cands) == 1:
        return cands[0]
    primaries = [b for b in cands if b.state == "primary"]
    return primaries[0] if len(primaries) == 1 else None


def find_ap_drink_confirm_button(v: View) -> El | None:
    """Return the unique safe confirm button on a verified `APドリンク` confirmation modal."""
    if not is_ap_drink_confirm_modal(v):
        return None
    return _find_confirm_button_raw(_modal_elements(v))


# ───────────────────────────── Step D: Completion & modal close ─────────────────────────────

def is_ap_refill_complete_modal(v: View) -> bool:
    """Strictly verify `v` is an `AP回復完了` completion modal with ZERO jewel/forbidden cues."""
    if v.is_home:
        return False
    if _check_modal_safety(v, allow_jewel_row=False) is not None:
        return False
    els = _modal_elements(v)
    joined = " ".join(norm(e.text) for e in els if e.text).upper()
    return (
        "AP回復完了" in joined
        or "APを回復しました" in joined
        or ("AP回復" in joined and "完了" in joined)
    )


def find_modal_close_button(v: View) -> El | None:
    """Return the unique safe `閉じる` or `OK` (only when no `キャンセル`/`いいえ`) button inside a modal."""
    els = _modal_elements(v)
    active = [b for b in els if b.kind in ("button", "icon") and b.state != "dim"]
    close_btns = [
        b
        for b in active
        if norm(b.text).lstrip(_CLOSE_PREFIXES) == "閉じる"
        or (b.kind == "icon" and norm(b.text) in ("close", "×", "✕"))
    ]
    if len(close_btns) == 1:
        return close_btns[0]
    has_cancel = any(norm(b.text).lstrip(_CLOSE_PREFIXES) in ("キャンセル", "いいえ") for b in active)
    if not has_cancel:
        ok_btns = [
            b
            for b in active
            if b.kind == "button" and norm(b.text).lstrip(_CONFIRM_PREFIXES).upper() == "OK"
        ]
        if len(ok_btns) == 1:
            return ok_btns[0]
    return None


# ───────────────────────────── Main procedure ─────────────────────────────

async def _abort_with_snapshot(r: Run, v: View, tag: str, msg: str) -> None:
    snap = await _save_fail_snapshot(r, v, tag)
    suffix = f" (snapshot={snap})" if snap else ""
    raise _failed(f"{msg}; {_scene_diag(v)}{suffix}")


async def _wait_modal_scene(
    r: Run,
    want: Callable[[View], bool],
    what: str,
    *,
    allow_jewel_row: bool,
    timeout: float = _MODAL_TIMEOUT,
) -> View:
    """Wait for `want(v)` while waking immediately on any hard-forbidden screen."""
    v = await r.scene(
        lambda s: (
            (not s.is_home and _check_modal_safety(s, allow_jewel_row=allow_jewel_row) is not None)
            or want(s)
        ),
        what,
        timeout=timeout,
    )
    if not v.is_home:
        if err := _check_modal_safety(v, allow_jewel_row=allow_jewel_row):
            await _abort_with_snapshot(r, v, "safety-abort", f"safety guard aborted ap-drink ({err})")
    return v


async def _return_to_idle_home(r: Run, v: View) -> View:
    """Close any remaining safe `AP回復` / completion modal and verify Idle Home."""
    for _ in range(4):
        if v.is_home:
            return v
        if err := _check_modal_safety(v, allow_jewel_row=True):
            await _abort_with_snapshot(r, v, "close-safety-abort", f"safety guard aborted ap-drink close ({err})")
        close_btn = find_modal_close_button(v)
        if close_btn is None:
            break
        await r.tap(close_btn, "close AP回復 modal")
        v = await r.scene(
            lambda s: s.is_home or find_modal_close_button(s) is not None,
            "Idle Home after closing AP回復",
            timeout=_HOME_TIMEOUT,
        )
    if not v.is_home:
        await _abort_with_snapshot(r, v, "not-home", "failed to settle back on Idle Home after AP回復")
    return v


async def restore_ap_with_drinks(r: Run) -> str:
    """Restore AP on Idle Home to at least `target_ap` using free `APドリンク` only."""
    target_ap = _parse_int_arg(r.args.get("target_ap"), "target_ap", default=20, minimum=1, maximum=100)
    max_drinks = _parse_int_arg(r.args.get("max_drinks"), "max_drinks", default=2, minimum=1, maximum=10)
    dry_run = _parse_bool_arg(r.args.get("dry_run"), default=False)

    v = await r.scene(lambda _s: True, "initial screen")
    if not v.is_home:
        v = await r.home()
    if not v.is_home:
        await _abort_with_snapshot(r, v, "not-home-start", "ap-drink requires Idle Home")

    ap_pill = find_home_ap_pill(v)
    if ap_pill is None:
        await _abort_with_snapshot(r, v, "no-ap-pill", "AP readout pill (XX/100) not found on Idle Home")

    ap_pair = await read_home_ap(r, v, ap_pill)
    if ap_pair is None:
        await _abort_with_snapshot(r, v, "unreadable-ap", "could not parse current AP from Idle Home AP pill")

    cur_ap, max_ap = ap_pair
    if cur_ap >= target_ap:
        return f"AP already {cur_ap}/{max_ap} (>= {target_ap}), no drink needed"

    plus_target = home_ap_plus_target(v, ap_pill)
    if plus_target is None:
        await _abort_with_snapshot(r, v, "no-ap-plus", "could not safely anchor AP '+' button left of jewel pill")

    plus_el, plus_pt = plus_target
    if dry_run:
        return (
            f"dry_run: AP {cur_ap}/{max_ap} < {target_ap}; "
            f"would tap AP '+' at ({plus_pt[0]:.3f}, {plus_pt[1]:.3f}) to open AP回復"
        )

    used_drinks: list[str] = []
    start_ap = cur_ap

    for attempt in range(max_drinks):
        prev_ap = cur_ap

        # Step A: Open AP回復 modal from Idle Home.
        await r.tap(plus_el, f"open AP回復 (AP {cur_ap}/{max_ap} < {target_ap})", plus_pt)
        v = await _wait_modal_scene(
            r,
            is_ap_refill_modal,
            "AP回復 modal",
            allow_jewel_row=True,
        )

        # Step B: Select a verified APドリンク row (strictly excluding ジュエル rows).
        selection = select_ap_drink_action(v)
        if selection is None:
            await _abort_with_snapshot(
                r,
                v,
                "no-safe-drink",
                "no safe APドリンク row with non-dim action button found in AP回復 modal",
            )
        drink_label, _drink_el, action_btn = selection
        await r.tap(action_btn, f"use {drink_label} ({attempt + 1}/{max_drinks})")

        # Step C: Handle confirmation modal (strictly APドリンク only, ZERO ジュエル) or direct completion.
        v = await _wait_modal_scene(
            r,
            lambda s: (
                is_ap_drink_confirm_modal(s)
                or is_ap_refill_complete_modal(s)
                or s.is_home
            ),
            "APドリンク confirmation or completion",
            allow_jewel_row=False,
        )

        if is_ap_drink_confirm_modal(v):
            confirm_btn = find_ap_drink_confirm_button(v)
            if confirm_btn is None:
                await _abort_with_snapshot(
                    r,
                    v,
                    "no-confirm-btn",
                    f"confirm button missing or ambiguous for {drink_label}",
                )
            await r.tap(confirm_btn, f"confirm {drink_label}")
            v = await _wait_modal_scene(
                r,
                lambda s: (
                    is_ap_refill_complete_modal(s)
                    or is_ap_refill_modal(s)
                    or s.is_home
                ),
                "AP回復 completion after confirm",
                allow_jewel_row=True,
            )

        used_drinks.append(drink_label)

        # Step D: Dismiss completion / AP回復 modal and verify Idle Home AP increased.
        v = await _return_to_idle_home(r, v)
        ap_pill = find_home_ap_pill(v)
        if ap_pill is None:
            await _abort_with_snapshot(r, v, "no-ap-pill-after", "AP pill not found on Idle Home after drink")
        ap_pair = await read_home_ap(r, v, ap_pill)
        if ap_pair is None:
            await _abort_with_snapshot(r, v, "unreadable-ap-after", "could not parse AP on Idle Home after drink")
        cur_ap, max_ap = ap_pair

        if cur_ap <= prev_ap:
            await _abort_with_snapshot(
                r,
                v,
                "ap-not-increased",
                f"AP did not increase after using {drink_label} (was {prev_ap}, now {cur_ap}/{max_ap})",
            )
        await r.step(f"AP restored {prev_ap} -> {cur_ap}/{max_ap} via {drink_label}")

        if cur_ap >= target_ap:
            break

        plus_target = home_ap_plus_target(v, ap_pill)
        if plus_target is None:
            await _abort_with_snapshot(r, v, "no-ap-plus-loop", "could not re-anchor AP '+' button on Idle Home")
        plus_el, plus_pt = plus_target

    if cur_ap < target_ap:
        await _abort_with_snapshot(
            r,
            v,
            "target-not-reached",
            f"used {len(used_drinks)}/{max_drinks} drinks ({', '.join(used_drinks)}), "
            f"AP {start_ap} -> {cur_ap}/{max_ap} still < {target_ap}",
        )
    return f"AP {start_ap} -> {cur_ap}/{max_ap} (used {', '.join(used_drinks)})"


def procedures(Procedure, Param) -> list:
    return [
        Procedure(
            "ap-drink",
            "Restore AP with AP drinks",
            restore_ap_with_drinks,
            (
                Param("target_ap", "Target minimum AP", "20"),
                Param("max_drinks", "Max drinks to use", "2"),
                Param("dry_run", "Dry run (no AP drink spend)", "0", ("0", "1")),
            ),
        ),
    ]
