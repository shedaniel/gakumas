"""Guarded automated friend following by 8-character Producer ID (`follow-friends`).

Every tap target is derived strictly from detected OCR/icon elements on the live scene
(zero hardcoded coordinates), every screen passes `produce_guard.classify_danger(v)`,
and any missing/ambiguous anchor, OCR mismatch, or unexpected screen fails closed.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import TYPE_CHECKING, Callable

from gk.agent import produce_guard
from gk.agent.scene import El, View, norm

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.friends")

_ID_RE = re.compile(r"^[A-Z0-9]{8}$")
_ALNUM_STRIP_RE = re.compile(r"[^A-Z0-9]")
_ID_SEARCH_LABEL_RE = re.compile(r"^[QO0○◎●🔍]?ID検索$")
_PROLONGED_DASH_RE = re.compile(r"[-−ー－―—一]")
_CONFIRM_PREFIXES = "→>＞✓✔○●・▶▷» "
_MODAL_PROMPT_CUES = ("P-ID", "IDを入力")
_MODAL_SUBMIT_LABELS = frozenset({"決定", "検索"})
_MODAL_INPUT_MIN_WIDTH = 0.40
_MODAL_EXISTING_ID_MIN_LEN = 4

_PLACEHOLDER_CUES = ("IDを入力", "プロデューサーID", "8桁", "半角英数")
_OWN_ID_CUES = ("あなたのID", "自分のID", "マイID", "コピー")
_NOT_FOUND_CUES = ("見つかりません", "該当する", "該当なし")
_LIMIT_ERROR_CUES = ("フォロー上限", "上限に達し", "これ以上フォロー")
_FORBIDDEN_MODAL_CUES = ("フォロー解除", "解除", "ブロック", "プロック", "通報", "削除")

_FOLLOW_BUTTON_LABELS = frozenset({"フォロー", "フォローする"})
_ALREADY_FOLLOWED_LABELS = frozenset({"フォロー中", "相互フォロー"})
_PROFILE_ALREADY_FOLLOWED_LABELS = frozenset({"フォロー中", "相互フォロー", "フォロー解除"})
_CANONICAL_FOLLOW_LABELS = (
    "相互フォロー",
    "フォロー解除",
    "フォロー中",
    "フォローする",
    "フォロー",
)
_FOLLOW_PREFIX_DENYLIST = frozenset("未非不無反逆被再")
_HIRAGANA_KATAKANA_RE = re.compile(r"[\u3040-\u30FF]")
_CJK_IDEOGRAPH_RE = re.compile(r"[\u4E00-\u9FFF\u3400-\u4DBF]")
_CONFIRM_BUTTON_LABELS = frozenset({"フォローする", "フォロー", "OK", "はい"})
_CANCEL_BUTTON_LABELS = frozenset({"キャンセル", "いいえ", "閉じる"})

_CLEAR_BACKSPACES = 10
_OCR_VERIFY_TIMEOUT = 5.0
_RESULT_TIMEOUT = 10.0
_NOTICES_DISMISS_MAX = 2

_HOME_MENU_CANONICAL_LABELS = frozenset({
    "プロフィール",
    "名刺",
    "持ち物",
    "P図鑑",
    "設定",
    "ヘルプ",
    "アチーブメント",
    "フォトアルバム",
    "名簿",
})
_HOME_MENU_MIN_CANONICAL = 3
_HOME_MENU_FORBIDDEN_LABELS = frozenset({
    "購入",
    "購入する",
    "キャンセル",
    "はい",
    "いいえ",
    "OK",
    "決定",
    "消費",
})


def _failed(msg: str) -> Exception:
    from gk.agent.actions import Failed
    return Failed(msg)


def parse_friend_ids(raw: str) -> list[str]:
    """Parse and strictly validate comma/whitespace-separated 8-char alphanumeric Producer IDs."""
    text = unicodedata.normalize("NFKC", str(raw or "")).strip()
    if not text:
        raise _failed("ids is empty; provide one or more 8-character alphanumeric Producer IDs")
    tokens = [tok.upper() for tok in re.split(r"[\s,、]+", text) if tok]
    if not tokens:
        raise _failed("ids is empty; provide one or more 8-character alphanumeric Producer IDs")
    bad = [tok for tok in tokens if not _ID_RE.fullmatch(tok)]
    if bad:
        raise _failed(f"invalid Producer ID(s): {', '.join(bad)} (expected 8-char [A-Z0-9])")
    seen: set[str] = set()
    unique: list[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.add(tok)
            unique.append(tok)
    return unique


def _scene_diag(v: View) -> str:
    parts = [
        f"{e.kind}({e.state or '-'}):{e.text!r}@{e.box[0]:.2f},{e.box[1]:.2f}"
        for e in v.elements[:20]
    ]
    suffix = f" (+{len(v.elements) - 20} more)" if len(v.elements) > 20 else ""
    return f"screen={v.name} elements=[{', '.join(parts)}]{suffix}"


def _is_home_menu_overlay(
    v: View,
    *,
    _report: produce_guard.DangerReport | None = None,
) -> bool:
    """Strictly verify `v` is the Home `≡` menu overlay (no dialog, no non-shop danger).

    Fail-closed: requires `v.dialog is None`, a unique non-dim `フレンド` item, at least 3
    other canonical Home menu labels, no purchase/confirm/cancel labels, and no danger
    categories other than `premium_shop` (which can fire from the `ショップ` tile or OCR
    noise like `$0$ サークル`).
    """
    if v.dialog is not None:
        return False
    if _find_friend_menu_item(v) is None:
        return False

    canonical_found: set[str] = set()
    for e in v.elements:
        if e.kind not in ("button", "icon", "text"):
            continue
        lbl = norm(e.text)
        if not lbl:
            continue
        if lbl in _HOME_MENU_FORBIDDEN_LABELS or lbl.upper() == "OK":
            return False
        if lbl in _HOME_MENU_CANONICAL_LABELS:
            canonical_found.add(lbl)

    if len(canonical_found) < _HOME_MENU_MIN_CANONICAL:
        return False

    report = _report if _report is not None else produce_guard.classify_danger(v)
    if report.dangerous:
        if not report.matches:
            return False
        if not all(m.category == "premium_shop" for m in report.matches):
            return False
        if not all(c == "premium_shop" for c in report.categories):
            return False
    return True


def _unallowed_danger(
    v: View,
    *,
    allow_home_menu_shop: bool = False,
) -> produce_guard.DangerReport | None:
    """Return `DangerReport` if `v` must abort, or `None` if safe (or allowed Home menu)."""
    report = produce_guard.classify_danger(v)
    if not report.dangerous:
        return None
    if allow_home_menu_shop and _is_home_menu_overlay(v, _report=report):
        return None
    return report


def _guard_scene(v: View, *, allow_home_menu_shop: bool = False) -> None:
    """Fail closed immediately on any danger/billing/jewel/delete/gacha screen."""
    report = _unallowed_danger(v, allow_home_menu_shop=allow_home_menu_shop)
    if report is not None:
        cats = ",".join(report.categories) or "danger"
        raise _failed(
            f"safety guard aborted follow-friends [{cats}]: {report.screen_summary}"
        )


async def _guarded_scene(
    r: Run,
    want: Callable[[View], bool],
    what: str,
    timeout: float = 12.0,
    *,
    allow_home_menu_shop: bool = False,
) -> View:
    """Wait for `want(v)` while waking immediately to abort if a dangerous screen appears."""
    v = await r.scene(
        lambda s: (
            _unallowed_danger(s, allow_home_menu_shop=allow_home_menu_shop) is not None
            or want(s)
        ),
        what,
        timeout=timeout,
    )
    _guard_scene(v, allow_home_menu_shop=allow_home_menu_shop)
    return v


def _find_menu_icon(v: View) -> El | None:
    return v.find("menu", ("icon",))


def _find_friend_menu_item(v: View) -> El | None:
    cands = [
        e for e in v.elements
        if e.kind in ("button", "icon", "text")
        and e.state != "dim"
        and e.box[1] >= 0.07
        and norm(e.text) == "フレンド"
    ]
    if len(cands) == 1:
        return cands[0]
    btns = [e for e in cands if e.kind in ("button", "icon")]
    return btns[0] if len(btns) == 1 else None


def _find_id_search_tab(v: View) -> El | None:
    if v.dialog is not None:
        return None
    cands = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and _ID_SEARCH_LABEL_RE.fullmatch(norm(e.text).upper())
    ]
    if len(cands) == 1:
        return cands[0]
    btns = [e for e in cands if e.kind == "button"]
    return btns[0] if len(btns) == 1 else None


def _find_id_search_modal_prompt(v: View) -> El | None:
    d = v.dialog
    if d is None or norm(d.text).upper() != "ID検索":
        return None
    prompts = [
        e for e in v.elements
        if e.kind == "text"
        and d.y0 <= e.y0
        and e.cy <= d.y1
        and any(cue in norm(e.text).upper() for cue in _MODAL_PROMPT_CUES)
        and not any(bad in norm(e.text) for bad in (*_OWN_ID_CUES, *_NOT_FOUND_CUES, *_FORBIDDEN_MODAL_CUES))
    ]
    return prompts[0] if len(prompts) == 1 else None


def _find_modal_search_button(v: View, *, allow_dim: bool = False) -> El | None:
    d = v.dialog
    if d is None or norm(d.text).upper() != "ID検索":
        return None
    cands = [
        b for b in v.dialog_buttons()
        if b.kind == "button"
        and norm(b.text).lstrip(_CONFIRM_PREFIXES) in _MODAL_SUBMIT_LABELS
        and (allow_dim or b.state != "dim")
    ]
    if len(cands) == 1:
        return cands[0]
    primaries = [b for b in cands if b.state == "primary"]
    return primaries[0] if len(primaries) == 1 else None


def _is_id_search_modal(v: View) -> bool:
    """Strictly verify `v` is the live `ID検索` modal (dialog + P-ID prompt + submit button)."""
    if _find_id_search_modal_prompt(v) is None:
        return False
    return _find_modal_search_button(v, allow_dim=True) is not None


def _find_modal_input_field(v: View) -> El | None:
    """Locate the unique wide secondary input button inside the `ID検索` modal."""
    prompt = _find_id_search_modal_prompt(v)
    submit_btn = _find_modal_search_button(v, allow_dim=True)
    if prompt is None or submit_btn is None:
        return None

    bottom_actions = [submit_btn]
    for b in v.dialog_buttons():
        if b.kind != "button":
            continue
        lbl = norm(b.text).lstrip(_CONFIRM_PREFIXES + "×✕Xx")
        if lbl in ("キャンセル", "閉じる"):
            bottom_actions.append(b)
    bottom_y = min(b.y0 for b in bottom_actions)

    excluded_labels = {"ID検索", "決定", "検索", "キャンセル", "閉じる"}
    cands = [
        b for b in v.dialog_buttons()
        if b.kind == "button"
        and b.state == "secondary"
        and b.w >= _MODAL_INPUT_MIN_WIDTH
        and prompt.y1 <= b.y0
        and b.y1 <= bottom_y
        and b not in bottom_actions
        and norm(b.text).lstrip(_CONFIRM_PREFIXES + "×✕Xx").upper() not in excluded_labels
        and not _is_own_id_element(v, b)
    ]
    return cands[0] if len(cands) == 1 else None


def _find_search_button(v: View, *, allow_dim: bool = False) -> El | None:
    if _is_id_search_modal(v):
        return _find_modal_search_button(v, allow_dim=allow_dim)
    cands = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and norm(e.text) == "検索"
        and (allow_dim or e.state != "dim")
    ]
    btns = [e for e in cands if e.kind == "button"]
    pool = btns or cands
    if len(pool) == 1:
        return pool[0]
    primaries = [e for e in pool if e.state == "primary"]
    return primaries[0] if len(primaries) == 1 else None


def _find_clear_button(v: View, input_el: El) -> El | None:
    named = [
        e for e in v.elements
        if e.kind in ("button", "icon", "text")
        and e.state != "dim"
        and norm(e.text) == "クリア"
    ]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        return None
    row_x = [
        e for e in v.elements
        if e.kind in ("button", "icon")
        and e.state != "dim"
        and norm(e.text) in ("×", "✕", "X", "x")
        and abs(e.cy - input_el.cy) <= max(0.04, input_el.h * 1.2)
        and e.cx >= input_el.x0
    ]
    return row_x[0] if len(row_x) == 1 else None


def _is_own_id_element(v: View, el: El) -> bool:
    t = norm(el.text)
    if any(cue in t for cue in _OWN_ID_CUES):
        return True
    for other in v.elements:
        if other is el:
            continue
        ot = norm(other.text)
        if any(cue in ot for cue in _OWN_ID_CUES) and el.near(other, 0.14):
            return True
    return False


def _find_id_input_target(v: View) -> tuple[El | None, bool]:
    """Locate the ID input field dynamically from OCR elements.

    Returns `(element, has_existing_text)` or `(None, False)` when missing or ambiguous.
    """
    if _is_id_search_modal(v):
        modal_inp = _find_modal_input_field(v)
        if modal_inp is None:
            return None, False
        alnum = _ALNUM_STRIP_RE.sub("", norm(modal_inp.text).upper())
        return modal_inp, len(alnum) >= _MODAL_EXISTING_ID_MIN_LEN

    placeholders = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and any(cue in norm(e.text) for cue in _PLACEHOLDER_CUES)
        and not any(bad in norm(e.text) for bad in (*_OWN_ID_CUES, "検索", *_NOT_FOUND_CUES))
    ]
    if len(placeholders) == 1:
        return placeholders[0], False
    if len(placeholders) > 1:
        return None, False

    search_btn = _find_search_button(v, allow_dim=True)
    existing_ids = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and _ID_RE.fullmatch(norm(e.text).upper())
        and not _is_own_id_element(v, e)
        and (search_btn is None or e.cy <= search_btn.y1 + 0.08)
    ]
    if len(existing_ids) == 1:
        return existing_ids[0], True
    if len(existing_ids) > 1:
        return None, False

    if search_btn is not None:
        id_hdr = _find_id_search_tab(v)
        clear_cands = [
            e for e in v.elements
            if e.kind in ("button", "text") and norm(e.text) == "クリア"
        ]
        clear_btn = clear_cands[0] if len(clear_cands) == 1 else None
        action_words = {"検索", "クリア", "閉じる", "キャンセル", "ID検索", "フレンド"}
        anchored = [
            e for e in v.elements
            if e.kind == "button"
            and e is not search_btn
            and e is not clear_btn
            and e is not id_hdr
            and norm(e.text) not in action_words
            and not _is_own_id_element(v, e)
            and (
                (id_hdr is not None and id_hdr.y1 <= e.cy <= search_btn.y0 + 0.02)
                or (
                    clear_btn is not None
                    and abs(e.cy - clear_btn.cy) <= max(0.05, clear_btn.h * 1.5)
                    and e.x1 <= max(clear_btn.x0, search_btn.x0) + 0.02
                )
            )
        ]
        if len(anchored) == 1:
            has_text = bool(_ALNUM_STRIP_RE.sub("", norm(anchored[0].text).upper()))
            return anchored[0], has_text

    return None, False


def _find_input_field(v: View) -> El | None:
    """Return the detected ID input field element, or None when missing/ambiguous."""
    inp, _ = _find_id_input_target(v)
    return inp


def _on_id_search_screen(v: View) -> bool:
    if _is_id_search_modal(v):
        return _find_modal_input_field(v) is not None
    if v.dialog is not None:
        return False
    if _find_search_button(v, allow_dim=True) is None:
        return False
    return _find_input_field(v) is not None


def _norm_follow_label(text: str | None) -> str:
    """Normalize katakana prolonged-sound dash lookalikes (e.g. `フォロ-` -> `フォロー`)."""
    return _PROLONGED_DASH_RE.sub("ー", norm(text))


def _is_icon_noise_prefix(prefix: str) -> bool:
    """Return True only when `prefix` is plausible 1–2 char leading icon OCR noise."""
    if not prefix:
        return True
    if len(prefix) > 2:
        return False
    if _HIRAGANA_KATAKANA_RE.search(prefix):
        return False
    if any(ch in _FOLLOW_PREFIX_DENYLIST for ch in prefix):
        return False
    if len(prefix) == 1:
        return True
    if prefix[0] == prefix[1]:
        return True
    return _CJK_IDEOGRAPH_RE.search(prefix) is None


def _canonical_follow_button_label(
    text: str | None,
    *,
    allow_truncated: bool = False,
) -> str:
    """Canonicalize follow-button OCR text (dash lookalikes + optional leading icon noise).

    Returns one of `_CANONICAL_FOLLOW_LABELS` on an exact or icon-prefixed match, or `""`
    otherwise. Strictly rejects forbidden cues (`ブロック`/`プロック`/`通報`/`削除`).
    When `allow_truncated=True`, also accepts `"フォロ"` (dropped trailing `ー`, with
    optional leading icon noise) as `"フォロー"` for `state == "primary"` Profile buttons.
    """
    s = _norm_follow_label(text)
    if not s:
        return ""
    if any(bad in s for bad in ("ブロック", "プロック", "通報", "削除")):
        return ""
    for label in _CANONICAL_FOLLOW_LABELS:
        if s == label:
            return label
    for label in _CANONICAL_FOLLOW_LABELS:
        if s.endswith(label):
            prefix = s[: -len(label)]
            if _is_icon_noise_prefix(prefix):
                return label
    if allow_truncated and s.endswith("フォロ"):
        prefix = s[: -len("フォロ")]
        if _is_icon_noise_prefix(prefix):
            return "フォロー"
    return ""


def _is_friends_screen(v: View) -> bool:
    return _on_id_search_screen(v) or _find_id_search_tab(v) is not None


def _is_profile_screen(v: View) -> bool:
    """Return True when `v` is a Producer `プロフィール` screen (no modal dialog)."""
    if v.dialog is not None:
        return False
    has_basic = False
    has_history_or_pid = False
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        t = _norm_follow_label(e.text)
        if not t:
            continue
        if e.y0 < 0.10 and "プロフィール" in t:
            return True
        if "基本情報" in t:
            has_basic = True
        if "活動履" in t or "PID" in t.upper() or "P-ID" in t.upper():
            has_history_or_pid = True
    return has_basic and has_history_or_pid


def _ocr_has_friend_id(v: View, friend_id: str) -> bool:
    target = friend_id.upper()
    for e in v.elements:
        if e.kind not in ("text", "button"):
            continue
        if _is_own_id_element(v, e):
            continue
        cleaned = _ALNUM_STRIP_RE.sub("", norm(e.text).upper())
        if cleaned == target or cleaned == f"PID{target}":
            return True
        tokens = [
            _ALNUM_STRIP_RE.sub("", tok)
            for tok in re.split(r"[\s:：/]+", unicodedata.normalize("NFKC", e.text or "").upper())
            if tok
        ]
        if target in tokens:
            return True
    return False


def _in_search_header(e: El, id_tab: El | None, search_btn: El | None) -> bool:
    if id_tab is not None and abs(e.cy - id_tab.cy) <= max(0.02, id_tab.h * 0.8):
        return True
    if search_btn is not None and search_btn.cy < 0.5 and e.cy <= search_btn.y1:
        return True
    return False


def _classify_search_result(v: View) -> tuple[str, El | None]:
    joined = " ".join(_norm_follow_label(e.text) for e in v.elements if e.text)
    if any(cue in joined for cue in _LIMIT_ERROR_CUES):
        return "limit_error", None
    if any(cue in joined for cue in _NOT_FOUND_CUES):
        return "not_found", None
    if _is_id_search_modal(v):
        return "pending", None

    id_tab = _find_id_search_tab(v)
    search_btn = _find_search_button(v, allow_dim=True)
    on_profile = _is_profile_screen(v)
    already_labels = (
        _PROFILE_ALREADY_FOLLOWED_LABELS
        if on_profile
        else _ALREADY_FOLLOWED_LABELS
    )

    already = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and _canonical_follow_button_label(e.text) in already_labels
        and not _in_search_header(e, id_tab, search_btn)
    ]
    if already:
        return "already_followed", already[0]

    follow_cands = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and e.state != "dim"
        and _canonical_follow_button_label(
            e.text,
            allow_truncated=(on_profile and e.kind == "button" and e.state == "primary"),
        ) in _FOLLOW_BUTTON_LABELS
        and not _in_search_header(e, id_tab, search_btn)
    ]
    follow_btns = [e for e in follow_cands if e.kind == "button"]
    pool = follow_btns or follow_cands
    if len(pool) == 1:
        return "followable", pool[0]
    if len(pool) > 1:
        return "ambiguous", None

    return "pending", None


def _is_follow_confirm_modal(v: View) -> bool:
    modal_els = (
        [e for e in v.elements if e is v.dialog or e.y0 >= v.dialog.y0]
        if v.dialog is not None
        else v.elements
    )
    joined = " ".join(_norm_follow_label(e.text) for e in modal_els if e.text)
    if any(bad in joined for bad in _FORBIDDEN_MODAL_CUES):
        return False
    if v.dialog is not None:
        title = _norm_follow_label(v.dialog.text)
        return "フォロー" in title and "確認" in title
    has_header = any(
        e.kind in ("text", "button") and "フォロー確認" in _norm_follow_label(e.text)
        for e in v.elements
    )
    return has_header and _find_follow_confirm_button(v) is not None


def _find_follow_confirm_button(v: View) -> El | None:
    buttons = v.dialog_buttons() if v.dialog is not None else v.all("button")
    cands: list[El] = []
    for b in buttons:
        if b.state == "dim":
            continue
        raw = _norm_follow_label(b.text)
        lbl = raw.lstrip(_CONFIRM_PREFIXES)
        if any(bad in raw for bad in (*_CANCEL_BUTTON_LABELS, *_FORBIDDEN_MODAL_CUES)):
            continue
        canon = _canonical_follow_button_label(b.text)
        if canon in _CONFIRM_BUTTON_LABELS or lbl in _CONFIRM_BUTTON_LABELS or lbl.upper() == "OK":
            cands.append(b)
    if len(cands) == 1:
        return cands[0]
    primaries = [b for b in cands if b.state == "primary"]
    return primaries[0] if len(primaries) == 1 else None


def _is_follow_done(v: View) -> bool:
    already_labels = (
        _PROFILE_ALREADY_FOLLOWED_LABELS
        if _is_profile_screen(v)
        else _ALREADY_FOLLOWED_LABELS
    )
    for e in v.elements:
        t = _norm_follow_label(e.text)
        if (
            _canonical_follow_button_label(e.text) in already_labels
            or "フォロー完了" in t
            or "フォローしました" in t
        ):
            return True
    return False


async def _close_safe_dialog(r: Run, v: View, why: str) -> bool:
    _guard_scene(v)
    buttons = v.dialog_buttons() if v.dialog is not None else v.all("button")
    active = [b for b in buttons if b.state != "dim"]
    close_btns = [b for b in active if norm(b.text).lstrip(_CONFIRM_PREFIXES + "×✕Xx") == "閉じる"]
    if len(close_btns) == 1:
        await r.tap(close_btns[0], why)
        return True
    has_cancel = any(norm(b.text) in ("キャンセル", "いいえ") for b in active)
    if not has_cancel:
        ok_btns = [b for b in active if norm(b.text).lstrip(_CONFIRM_PREFIXES).upper() == "OK"]
        if len(ok_btns) == 1:
            await r.tap(ok_btns[0], why)
            return True
    if v.dialog is not None:
        raise _failed(f"cannot safely close dialog ({why}); {_scene_diag(v)}")
    return False


def _find_notices_close_button(v: View) -> El | None:
    """Return the unique non-primary `閉じる` button on an `お知らせ` modal, or None."""
    if v.dialog is None or norm(v.dialog.text) != "お知らせ":
        return None
    close_btns = [
        b for b in v.dialog_buttons()
        if b.kind == "button"
        and b.state not in ("primary", "dim")
        and norm(b.text).lstrip(_CONFIRM_PREFIXES + "×✕Xx") == "閉じる"
    ]
    return close_btns[0] if len(close_btns) == 1 else None


async def _dismiss_notices_dialog(
    r: Run,
    v: View,
    *,
    max_attempts: int = _NOTICES_DISMISS_MAX,
) -> View:
    """Fail-closed dismissal of the daily `お知らせ` modal via its non-primary `閉じる` button."""
    for attempt in range(max_attempts):
        close_btn = _find_notices_close_button(v)
        if close_btn is None:
            return v
        await r.tap(close_btn, f"close お知らせ modal ({attempt + 1}/{max_attempts})")
        v = await r.scene(lambda _s: True, "screen after closing お知らせ")
    return v


async def _open_friend_menu(r: Run, v: View) -> View:
    """From Home (possibly overlaid by `お知らせ`), open Menu and return the scene showing `フレンド`."""
    v = await _dismiss_notices_dialog(r, v)
    _guard_scene(v, allow_home_menu_shop=True)

    for _ in range(_NOTICES_DISMISS_MAX + 1):
        if _find_friend_menu_item(v) is not None:
            return v

        menu_el = _find_menu_icon(v)
        if menu_el is None:
            raise _failed(f"menu icon not found on home; {_scene_diag(v)}")
        await r.tap(menu_el, "open menu")

        v = await r.scene(
            lambda s: (
                _find_friend_menu_item(s) is not None
                or _find_notices_close_button(s) is not None
                or produce_guard.classify_danger(s).dangerous
            ),
            "メニューの「フレンド」",
        )
        if _find_notices_close_button(v) is not None:
            v = await _dismiss_notices_dialog(r, v)
            _guard_scene(v, allow_home_menu_shop=True)
            if _find_friend_menu_item(v) is not None:
                return v
            if _find_menu_icon(v) is None:
                v = await r.scene(
                    lambda s: (
                        _find_friend_menu_item(s) is not None
                        or _find_menu_icon(s) is not None
                        or _find_notices_close_button(s) is not None
                        or produce_guard.classify_danger(s).dangerous
                    ),
                    "home or menu after closing お知らせ",
                )
                v = await _dismiss_notices_dialog(r, v)
                _guard_scene(v, allow_home_menu_shop=True)
            continue

        _guard_scene(v, allow_home_menu_shop=True)
        return v

    _guard_scene(v, allow_home_menu_shop=True)
    return v


async def _ensure_id_search_screen(r: Run, v: View, label: str = "ID検索画面") -> View:
    """From Profile, `フレンド` screen, or `ID検索` screen/modal, reach `_on_id_search_screen`."""
    if _on_id_search_screen(v):
        return v
    if _is_profile_screen(v):
        back_el = v.find("back", ("icon",))
        if back_el is None:
            raise _failed(f"back icon missing on プロフィール screen; {_scene_diag(v)}")
        await r.tap(back_el, "return from プロフィール to フレンド")
        v = await _guarded_scene(r, _is_friends_screen, "フレンド画面 (after プロフィール back)")
        if _on_id_search_screen(v):
            return v
    tab_el = _find_id_search_tab(v)
    if tab_el is None:
        raise _failed(f"ID検索 tab missing or ambiguous on フレンド screen; {_scene_diag(v)}")
    await r.tap(tab_el, "open ID検索")
    return await _guarded_scene(r, _on_id_search_screen, label)


async def follow_friends(r: Run) -> str:
    """Guarded procedure to follow one or more friends by 8-char Producer ID."""
    ids = parse_friend_ids(r.args.get("ids", ""))

    initial = await r.scene(lambda _s: True, "current screen")
    skip_first_search = False
    if _is_friends_screen(initial):
        _guard_scene(initial)
        v = await _ensure_id_search_screen(r, initial, "ID検索画面")
    elif _is_profile_screen(initial):
        _guard_scene(initial)
        if _ocr_has_friend_id(initial, ids[0]):
            v = initial
            skip_first_search = True
        else:
            v = await _ensure_id_search_screen(r, initial, "ID検索画面")
    else:
        v = await r.home()
        v = await _open_friend_menu(r, v)
        friend_el = _find_friend_menu_item(v)
        if friend_el is None:
            raise _failed(f"フレンド menu item missing or ambiguous; {_scene_diag(v)}")
        await r.tap(friend_el, "open フレンド")

        v = await _guarded_scene(
            r,
            _is_friends_screen,
            "フレンド画面",
            allow_home_menu_shop=True,
        )
        v = await _ensure_id_search_screen(r, v, "ID検索画面")

    followed: list[str] = []
    already_followed: list[str] = []
    not_found: list[str] = []
    need_next_scene = False

    for idx, friend_id in enumerate(ids):
        if idx == 0 and skip_first_search:
            if _classify_search_result(v)[0] == "pending":
                v = await _guarded_scene(
                    r,
                    lambda s: _classify_search_result(s)[0] != "pending",
                    f"search result for {friend_id}",
                    timeout=_RESULT_TIMEOUT,
                )
        else:
            if idx > 0:
                if need_next_scene or not (_is_friends_screen(v) or _is_profile_screen(v)):
                    v = await _guarded_scene(
                        r,
                        lambda s: _is_friends_screen(s) or _is_profile_screen(s),
                        f"フレンド/ID検索/プロフィール画面 (next: {friend_id})",
                    )
                need_next_scene = False
                v = await _ensure_id_search_screen(r, v, f"ID検索画面 (next: {friend_id})")

            input_el, has_existing = _find_id_input_target(v)
            if input_el is None:
                raise _failed(f"ID input field missing or ambiguous for {friend_id}; {_scene_diag(v)}")

            clear_btn = _find_clear_button(v, input_el) if has_existing else None
            if clear_btn is not None:
                await r.tap(clear_btn, f"clear previous ID before {friend_id}")
                v = await _guarded_scene(r, _on_id_search_screen, f"cleared ID input for {friend_id}")
                input_el, has_existing = _find_id_input_target(v)
                if input_el is None:
                    raise _failed(f"ID input field missing after clear for {friend_id}; {_scene_diag(v)}")

            await r.tap(input_el, f"focus ID input for {friend_id}")
            if has_existing:
                for _ in range(_CLEAR_BACKSPACES):
                    await r.key("BackSpace", f"clear previous ID before {friend_id}")

            await r.type_text(friend_id, f"enter friend ID {friend_id}")

            v = await _guarded_scene(
                r,
                lambda s, fid=friend_id: _ocr_has_friend_id(s, fid),
                f"OCR corroboration of {friend_id}",
                timeout=_OCR_VERIFY_TIMEOUT,
            )
            if not _ocr_has_friend_id(v, friend_id):
                raise _failed(f"entered ID {friend_id} not corroborated by OCR; {_scene_diag(v)}")

            search_btn = _find_search_button(v, allow_dim=False)
            if search_btn is None:
                raise _failed(f"non-dim 検索/決定 button missing or ambiguous for {friend_id}; {_scene_diag(v)}")
            await r.tap(search_btn, f"search friend ID {friend_id}")

            v = await _guarded_scene(
                r,
                lambda s: _classify_search_result(s)[0] != "pending",
                f"search result for {friend_id}",
                timeout=_RESULT_TIMEOUT,
            )

        outcome, target = _classify_search_result(v)
        if outcome == "already_followed":
            already_followed.append(friend_id)
            await r.step(f"{friend_id}: already followed")
            if v.dialog is not None:
                need_next_scene = await _close_safe_dialog(r, v, f"close result dialog for {friend_id}")
            continue
        if outcome == "not_found":
            await _close_safe_dialog(r, v, f"close not-found dialog for {friend_id}")
            need_next_scene = True
            not_found.append(friend_id)
            await r.step(f"{friend_id}: not found")
            continue
        if outcome == "followable" and target is not None:
            await r.tap(target, f"follow {friend_id}")
            v = await _guarded_scene(
                r,
                lambda s: (
                    _is_follow_confirm_modal(s)
                    or _is_follow_done(s)
                    or _classify_search_result(s)[0] == "limit_error"
                ),
                f"follow confirmation or completion for {friend_id}",
                timeout=_RESULT_TIMEOUT,
            )
            if _classify_search_result(v)[0] == "limit_error":
                raise _failed(f"friend follow limit reached for {friend_id}; {_scene_diag(v)}")
            if _is_follow_confirm_modal(v):
                confirm_btn = _find_follow_confirm_button(v)
                if confirm_btn is None:
                    raise _failed(f"confirm button missing on フォロー確認 for {friend_id}; {_scene_diag(v)}")
                await r.tap(confirm_btn, f"confirm follow {friend_id}")
                v = await _guarded_scene(
                    r,
                    lambda s: _is_follow_done(s) or _classify_search_result(s)[0] == "limit_error",
                    f"follow completion for {friend_id}",
                    timeout=_RESULT_TIMEOUT,
                )
                if _classify_search_result(v)[0] == "limit_error":
                    raise _failed(f"friend follow limit reached for {friend_id}; {_scene_diag(v)}")
            if not _is_follow_done(v):
                raise _failed(f"follow completion not confirmed for {friend_id}; {_scene_diag(v)}")
            if v.dialog is not None or any("フォロー完了" in _norm_follow_label(e.text) for e in v.elements):
                need_next_scene = await _close_safe_dialog(r, v, f"close follow-complete dialog for {friend_id}")
            followed.append(friend_id)
            await r.step(f"{friend_id}: followed")
            continue

        raise _failed(f"unexpected search result ({outcome}) for {friend_id}; {_scene_diag(v)}")

    await r.home()
    return f"followed={followed}, already={already_followed}, not_found={not_found}"


def procedures(Procedure, Param) -> list:
    return [
        Procedure(
            "follow-friends",
            "Follow friends by ID",
            follow_friends,
            (Param("ids", "Producer IDs (8-char, comma/space separated)", ""),),
        ),
    ]
