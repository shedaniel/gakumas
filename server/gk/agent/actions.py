"""gk-actions: runs named procedures on request from the console, such as collecting 活動費.

A procedure only acts on what perception recognised: it waits for a scene taken after its last tap,
finds the element it needs by text or kind, and taps it. When the element does not show up in time,
the run fails with what it saw instead.
"""
from __future__ import annotations

import asyncio
import collections
import itertools
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import websockets

from gk.agent import ap_drink, contest, day_reset, friends, inventory, memories, produce, produce_guard, road, zukan
from gk.agent.frames import Grabber, Region, region_from_status
from gk.agent.produce_evidence import Recorder, mode as evidence_mode
from gk.agent.reader import Reader
from gk.agent.scene import El, Home, View, like, nav_home_from_menu, norm
from gk.agent.timing import clock, nap
from gk.agent.vision import Element, Frame, find_selected, find_tiles, scroll_shift
from gk.config import Config
from gk.proto import envelope

log = logging.getLogger("gk.actions")

CLAIM_WORDS = ("一括受取", "受取", "受け取る")
TABS = ("デイリー", "ウィークリー", "ノーマル", "期間限定", "アイドル")
SETTLE_AFTER_TAP = 0.6  # seconds; scenes captured earlier still show the screen before the tap
MIN_SETTLE_AFTER_TAP = 0.12  # seconds; minimum post-tap delay before early local-settle check
LOCAL_POLL_S = 0.06  # seconds; local frame poll interval for blank-fade / settle / change gating
BLANK_WAIT_CAP_S = 1.5  # seconds; max local wait on pure black/white transition before returning empty View
DEFAULT_TAP_RING_DELAY_S = 0.05  # seconds; brief console tap-ring delay (override via GK_TAP_RING_DELAY)
SCENE_PREDICATE_RETRY_S = 0.15  # seconds before re-requesting a read after a fresh scene fails `want`
WAIT = 12.0  # seconds a step waits for the screen it expects
BUS_PING_INTERVAL = 30.0  # seconds between client keepalive pings on loopback /ws/bus
BUS_PING_TIMEOUT = 60.0  # tolerate heavy local CPU bursts without spurious 1011 disconnects


def is_blank_transition_frame(frame: np.ndarray | None) -> bool:
    """True only for a pure black fade or pure white flash transition with zero visible UI.

    Strictly gated on max/min channel luminance across a 2x subsampled grid so any real dark UI
    screen containing even tiny white/gray/colored text or buttons is never skipped.
    """
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return False
    sample = frame[::2, ::2]
    chan_max = sample.max(axis=2)
    if float(chan_max.mean()) <= 8.0 and float(chan_max.std()) <= 6.0 and int(chan_max.max()) <= 36:
        return True
    chan_min = sample.min(axis=2)
    if float(chan_min.mean()) >= 247.0 and float(chan_min.std()) <= 6.0 and int(chan_min.min()) >= 220:
        return True
    return False


def _frame_thumb(frame: np.ndarray) -> np.ndarray:
    return frame[::8, ::8].astype(np.int16)


def _thumb_diff(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 255.0
    return float(np.abs(a - b).mean())


def tap_ring_delay_s() -> float:
    """Return the pre-tap ring delay in seconds from `GK_TAP_RING_DELAY` (default 0.05 s)."""
    raw = os.environ.get("GK_TAP_RING_DELAY")
    if raw is None or not raw.strip():
        return DEFAULT_TAP_RING_DELAY_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_TAP_RING_DELAY_S


class Failed(Exception):
    pass


@dataclass
class Param:
    """A setting a procedure takes, chosen when it is started (the run message's `args`)."""
    name: str
    label: str
    default: str
    choices: tuple[str, ...] = ()  # empty: any value
    options: Callable[[Path], list[str]] | None = None  # suggested values from the data dir; not enforced
    many: bool = False


@dataclass
class Procedure:
    id: str
    label: str
    run: Callable[[Run], Awaitable[str]]
    params: tuple[Param, ...] = ()


def _is_waiting_screen(v: View) -> bool:
    """Whether the screen is loading or downloading data (not an interactive dialog)."""
    has_action = any(
        norm(b.text).lstrip("×✕Xx ") in ("閉じる", "OK", "キャンセル", "いいえ")
        or "タイトルへ" in norm(b.text).replace("ヘ", "へ")
        for b in v.all("button")
    )
    if has_action:
        return False
    texts = [norm(e.text).upper() for e in v.elements]
    if any(w in t for t in texts for w in ("LOADING", "CONNECTING")):
        # a loading screen between screens (its comic panel can read as a dialog): wait for the next one
        return True
    if v.dialog:
        return False
    return any(
        w in t for t in texts
        for w in ("データダウンロード中", "データダウロード中", "ダウンロード中", "セットアップ", "移動中", "通信中")
    )


def _is_completion_screen(v: View) -> bool:
    """Whether `v` is a post-produce completion summary screen (プロデュース完了 / プロデュース履歴)."""
    if v.dialog:
        return False
    labels = "".join(norm(e.text) for e in v.elements if e.kind in ("text", "button"))
    has_history_btn = any(
        e.kind in ("button", "text")
        and any(c in norm(e.text) for c in ("履", "歴", "歷"))
        and like(e.text, "プロデュース履歴")
        for e in v.elements
    )
    has_finish_btn = any(
        e.state == "primary" and norm(e.text).lstrip("→>＞ ") == "完了する"
        for e in v.all("button")
    ) and any(w in labels for w in ("最終試験", "プロデュース評価", "プロデュース完了", "メモリー"))
    return bool(
        day_reset.completed(v)
        or "プロデュース完了" in labels
        or has_history_btn
        or has_finish_btn
        or ("ファン数" in labels and "アチーブメント" in labels)
    )


_COMMU_SKIP_RE = re.compile(r"^.?SKIP$")
_COMMU_AUTO_RE = re.compile(r"^.?AUTO$")
_COMMU_FORBIDDEN_CUES = (
    "中間まで",
    "最終まで",
    "リタイア",
    "ジュエル",
    "購入",
    "消費",
    "課金",
    "ガシャ",
    "削除",
    "売却",
    "リセット",
    "初期化",
    "あきらめる",
    "諦める",
)


def _is_commu_skip_label(text: str) -> bool:
    """True for `SKIP`, 1-char icon-prefixed `dSKIP`/`>SKIP`, or `スキップ`."""
    t = norm(text)
    if not t:
        return False
    return bool(_COMMU_SKIP_RE.fullmatch(t.upper())) or t == "スキップ" or (len(t) == 5 and t.endswith("スキップ"))


def _is_commu_bar_cue(text: str) -> bool:
    """True for companion commu bottom-bar controls (`AUTO`, `早送り`, `ログ`)."""
    t = norm(text)
    if not t:
        return False
    return bool(_COMMU_AUTO_RE.fullmatch(t.upper())) or "早送り" in t or t == "早送" or t == "ログ" or (
        len(t) <= 4 and t.endswith("ログ")
    )


def _has_commu_forbidden_cue(v: View) -> bool:
    """True if any element on `v` contains billing, spend, destructive, or Produce-HUD cues."""
    joined = " ".join(norm(e.text) for e in v.elements if e.text)
    return any(cue in joined for cue in _COMMU_FORBIDDEN_CUES)


def _commu_skip_target(v: View) -> El | None:
    """Return the bottom-bar `SKIP` control on a safe commu/story screen, or None."""
    if v.dialog or _has_commu_forbidden_cue(v):
        return None
    bar_els = [e for e in v.elements if e.kind in ("button", "text") and e.centre[1] >= 0.85]
    skip_el = next((e for e in bar_els if _is_commu_skip_label(e.text)), None)
    if skip_el is None:
        return None
    if not any(e is not skip_el and _is_commu_bar_cue(e.text) for e in bar_els):
        return None
    return skip_el


_COMMU_CANCEL_CUES = ("キャンセル", "閉じる", "いいえ")
_COMMU_CONFIRM_PREFIXES = "→>＞✓✔○●・▶▷»"


def _is_commu_cancel_label(text: str) -> bool:
    t = norm(text)
    return any(w in t for w in _COMMU_CANCEL_CUES)


def _is_commu_skip_confirm_label(text: str) -> bool:
    """True for `スキップする`, `スキップ`, `OK`, or icon-prefixed variants (excluding cancel/close)."""
    t = norm(text)
    if not t or _is_commu_cancel_label(t):
        return False
    stripped = t.lstrip(_COMMU_CONFIRM_PREFIXES)
    if stripped.upper() == "OK" or (len(t) == 3 and t.upper().endswith("OK")):
        return True
    if stripped in ("スキップ", "スキップする", "はい"):
        return True
    return (len(t) == 5 and t.endswith("スキップ")) or (len(t) == 7 and t.endswith("スキップする"))


def _commu_skip_confirm_button(v: View) -> El | None:
    """Return the safe confirm button on a commu skip confirmation dialog, or None."""
    d = v.dialog
    if d is None or _has_commu_forbidden_cue(v):
        return None
    d_top, d_bottom = d.box[1], d.box[1] + d.box[3]
    has_skip_copy = "スキップ" in norm(d.text) or any(
        e.kind == "text" and d_top <= e.centre[1] <= d_bottom and "スキップ" in norm(e.text)
        for e in v.elements
    )
    if not has_skip_copy:
        return None
    buttons = [b for b in v.dialog_buttons() if b.state != "dim"]
    for b in buttons:
        if _is_commu_skip_confirm_label(b.text):
            return b
    right_primaries = [
        b
        for b in buttons
        if b.kind == "button"
        and b.state == "primary"
        and b.centre[0] > d.centre[0]
        and not _is_commu_cancel_label(b.text)
    ]
    if right_primaries:
        return max(right_primaries, key=lambda b: b.centre[0])
    return None


_EVENT_PT_PRICE_RE = re.compile(
    r"(?:[¥￥$]\s*[1-9]\d{0,5}|[1-9]\d{0,5}\s*円|\b(?:JPY|USD)\s*[1-9]\d*)",
    re.IGNORECASE,
)
_RANKING_PT_FORBIDDEN_CUES: tuple[str, ...] = (
    "確認",
    "ますか",
    "キャンセル",
    "いいえ",
    "消費",
    "購入",
    "ジュエル",
    "課金",
    "有償",
    "ガシャ",
    "ガチャ",
    "ショップ",
    "交換",
    "削除",
    "破棄",
    "変換",
    "売却",
    "初期化",
    "リセット",
    "リタイア",
    "あきらめる",
    "諦める",
    "AP回復",
    "スタミナ回復",
    "不足",
    "足り",
    "支払",
    "決済",
    "DMM",
    "エラー",
    "失敗",
)
_ACHIEVEMENT_UNLOCK_CUES: tuple[str, ...] = (
    "称号獲得",
    "称号を獲得",
    "新たな称号",
    "アチーブメント達成",
    "アチーブメント獲得",
    "最終試験に合格して",
)
_ACHIEVEMENT_DISMISS_LABELS: frozenset[str] = frozenset({"OK", "閉じる", "次へ"})
_TAP_ADVANCE_CUES: tuple[str, ...] = ("タップで次へ", "TAPで次へ", "タップして次へ", "TAPTONEXT")


_ANNOUNCEMENT_FORBIDDEN_CUES: tuple[str, ...] = (
    "引く",
    "決定",
    "実行",
    "はい",
    "OK",
    "ガシャ詳細",
    "提供割合",
    "価格",
)
_ANNOUNCEMENT_FORBIDDEN_BUTTON_CUES: tuple[str, ...] = (
    *_ANNOUNCEMENT_FORBIDDEN_CUES,
    "使用",
    "使う",
    "回復",
)
_ANNOUNCEMENT_CURRENCY_CHARS: tuple[str, ...] = ("¥", "￥", "$", "円")
_ANNOUNCEMENT_BASE_CUES: frozenset[str] = frozenset({"ガシャ"})
_ANNOUNCEMENT_TABBED_BANNER_CUES: frozenset[str] = frozenset({"ガシャ", "ジュエル", "ショップ"})
_ANNOUNCEMENT_TABBED_HEADLINE_CUES: frozenset[str] = frozenset({"ショップ", "ジュエル"})
_ANNOUNCEMENT_NON_BARE_JEWEL_CUES: tuple[str, ...] = tuple(
    cue for cue in ap_drink._JEWEL_CUES if cue != "ジュエル"
)
_ANNOUNCEMENT_BASE_DANGER: frozenset[tuple[str, str]] = frozenset({("gacha", "ガシャ")})
_ANNOUNCEMENT_TABBED_BANNER_DANGER: frozenset[tuple[str, str]] = frozenset({
    ("gacha", "ガシャ"),
    ("jewel_spend", "ジュエル"),
    ("premium_shop", "ショップ"),
})


def _has_non_bare_jewel_cue(text: str) -> bool:
    return any(cue.upper() in text for cue in _ANNOUNCEMENT_NON_BARE_JEWEL_CUES)


def _has_announcement(v: View) -> bool:
    # A missing panel must not send a news sheet through the generic overlay closer.
    return any(norm(e.text) == "お知らせ" for e in v.all("dialog")) or (
        not v.dialog and any(norm(e.text) == "お知らせ" for e in v.elements)
        and road.close_button(v) is not None
    )


def _announcement_tabs_top(v: View, d: El, close: El) -> float | None:
    """Return the top y coordinate of the authentic お知らせ tab bar (`不具合` and `PR`) inside `d` above `close`, or None."""
    tabs = [
        e for e in v.elements
        if e.kind in ("text", "button")
        and e is not close
        and d.x0 <= e.cx <= d.x1
        and d.cy < e.cy < close.y0
    ]
    bug_tabs = [e for e in tabs if norm(e.text) == "不具合"]
    pr_tabs = [e for e in tabs if norm(e.text).upper() == "PR"]
    pairs = [
        min(bug.y0, pr.y0)
        for bug in bug_tabs
        for pr in pr_tabs
        if bug.cx < pr.cx and abs(bug.cy - pr.cy) <= d.h * 0.06
    ]
    return min(pairs) if pairs else None


def _is_tabbed_announcement_headline_card(b: El, d: El, tabs_top: float, bt: str) -> bool:
    """True when `b` is a full-width non-primary passive news headline card strictly above the tab bar."""
    if b.state == "primary":
        return False
    if not (d.x0 <= b.x0 < d.cx < b.x1 <= d.x1 and b.w >= d.w * 0.75):
        return False
    if not (d.y0 < b.y0 and b.y1 < tabs_top):
        return False
    if bt in _ANNOUNCEMENT_TABBED_HEADLINE_CUES or bt.endswith(("へ", "ヘ")):
        return False
    if any(sym in b.text or sym in bt for sym in _ANNOUNCEMENT_CURRENCY_CHARS):
        return False
    return True


def _announcement_close_button(v: View) -> El | None:
    """Only the single bottom escape of an お知らせ sheet, even when news banners mention ガシャ/ジュエル/ショップ."""
    d = v.dialog
    if not d or norm(d.text) != "お知らせ" or len(v.all("dialog")) != 1:
        return None
    closes = [b for b in v.dialog_buttons() if b.kind == "button" and norm(b.text) in ("閉じる", "×閉じる")]
    if len(closes) != 1:
        return None
    close = closes[0]
    # The escape straddles the centre of the panel's lower edge. News tags can look like buttons.
    if (close.state not in ("", "secondary") or not d.x0 <= close.x0 < d.cx < close.x1 <= d.x1
            or not 0 < close.h < d.h or not close.y0 - close.h <= d.y1 <= close.y1
            or any(b is not close and b.cy >= close.y0 for b in v.dialog_buttons())):
        return None
    tabs_top = _announcement_tabs_top(v, d, close)
    has_tabs = tabs_top is not None
    allowed_danger = _ANNOUNCEMENT_TABBED_BANNER_DANGER if has_tabs else _ANNOUNCEMENT_BASE_DANGER
    report = produce_guard.classify_danger(v)
    if report.dangerous and (
        not report.matches or any((m.category, m.pattern) not in allowed_danger for m in report.matches)
    ):
        return None
    # Non-close buttons must never carry spend/confirm/price/gacha-action cues.
    # Only the exact bare 「ガシャ」 category tag pill is tolerated unconditionally;
    # on verified tabbed sheets, full-width non-primary passive news headline cards
    # strictly above the tab bar may passively mention 「ショップ」 or 「ジュエル」.
    for b in v.all("button"):
        if b is close or not b.text:
            continue
        bt = norm(b.text).upper()
        if bt == "ガシャ":
            continue
        if (ap_drink._has_currency_price(b.text) or ap_drink._has_currency_price(bt)
                or any(cue.upper() in bt for cue in _ANNOUNCEMENT_FORBIDDEN_BUTTON_CUES)):
            return None
        if tabs_top is not None and _is_tabbed_announcement_headline_card(b, d, tabs_top, bt):
            if _has_non_bare_jewel_cue(bt):
                return None
            btn_allowed_cues = _ANNOUNCEMENT_TABBED_HEADLINE_CUES
        else:
            if ap_drink._has_jewel_cue(bt):
                return None
            btn_allowed_cues = frozenset()
        if any(cue.upper() in bt for cue in _RANKING_PT_FORBIDDEN_CUES if cue not in btn_allowed_cues):
            return None
    labels = [norm(e.text).upper() for e in v.elements if e.text]
    joined = "".join(labels)
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if (ap_drink._has_currency_price(raw_joined) or ap_drink._has_currency_price(" ".join(labels))
            or ap_drink._has_currency_price(joined)):
        return None
    if has_tabs:
        if _has_non_bare_jewel_cue(joined):
            return None
        allowed_cues = _ANNOUNCEMENT_TABBED_BANNER_CUES
    else:
        if ap_drink._has_jewel_cue(joined):
            return None
        allowed_cues = _ANNOUNCEMENT_BASE_CUES
    if (any(cue.upper() in joined for cue in _RANKING_PT_FORBIDDEN_CUES if cue not in allowed_cues)
            or any(cue.upper() in joined for cue in _ANNOUNCEMENT_FORBIDDEN_CUES)):
        return None
    return close


def _has_celebration_forbidden_cues(v: View, *, allow_dialog: bool = False) -> bool:
    """True when `v` has a dialog (unless `allow_dialog`), guard danger, price, cancel/back button, or spend/confirm/error cue."""
    if v.dialog and not allow_dialog:
        return True
    if produce_guard.classify_danger(v).dangerous:
        return True
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if _EVENT_PT_PRICE_RE.search(raw_joined):
        return True
    joined_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    if any(cue.upper() in joined_up for cue in _RANKING_PT_FORBIDDEN_CUES):
        return True
    if any(norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + "×✕Xx ") in ("キャンセル", "いいえ", "戻る") for b in v.all("button")):
        return True
    return False


_PRODUCE_FINISH_SUMMARY_BLOCKED_BUTTONS: frozenset[str] = frozenset({
    "キャンセル",
    "いいえ",
    "はい",
    "決定",
    "決定する",
    "実行する",
    "閉じる",
    "リトライ",
    "タイトルへ",
    "再生成",
    "再抽選",
})
_PRODUCE_FINISH_SUMMARY_HISTORY_TOKENS: tuple[str, ...] = (
    "プロデュース履歴",
    "プロデース履歴",
    "プロデユース履歴",
    "プース履歴",
)
_HOME_TRANSIENT_MAX_WAITS = 5
_HOME_TRANSIENT_WAIT_S = 0.8
_HOME_TRANSITION_PLV_TOKENS: frozenset[str] = frozenset({"P", "L", "V", "PL", "LV", "PI", "PLV"})
_HOME_TRANSITION_NUMERIC_HUD_RE = re.compile(
    r"^(?:P?L?V?|PI)?[\d,./:+×xX%\-?？!！|｜()\[\]・…]+(?:P?L?V?|PI)?$",
    re.IGNORECASE,
)
_HOME_TRANSITION_FORBIDDEN_CUES: tuple[str, ...] = (
    *(c for c in _RANKING_PT_FORBIDDEN_CUES if c not in ("ショップ", "ガシャ")),
    "ガチャ",
    "ガシャ詳細",
    "メンテナンス",
    "中間まで",
    "最終まで",
)
_HOME_TRANSITION_BLOCKED_BUTTONS: frozenset[str] = frozenset({
    *_PRODUCE_FINISH_SUMMARY_BLOCKED_BUTTONS,
    "購入",
    "購入する",
    "交換",
    "交換する",
    "削除",
    "削除する",
    "戻る",
    "リタイア",
    "実行",
    "引く",
    "1回引く",
    "10回引く",
    "10連",
})
_HOME_SIDE_CHROME_LABELS: frozenset[str] = frozenset({
    "ミッション",
    "プレゼント",
    "お仕事",
    "活動費",
    "親愛度",
})
_HOME_PARTIAL_BUTTON_LABELS: frozenset[str] = frozenset({
    "プロデュース",
    "ホーム",
    "コミュ",
    "アイドル",
    "コンテスト",
    "イベント",
    "アチーブ",
    "パス",
    "TAP",
    "NEW",
    "PLV",
    *_HOME_SIDE_CHROME_LABELS,
})


def _is_transient_numeric_hud_text(text: str) -> bool:
    """True for empty, numeric, punctuation, or PLv-badge OCR fragments (e.g. `6`, `61`, `61 PI`,
    `93/100 +`, `5,970 +`, `04:58`, `4%`, `?`) seen while Idle Home fades in."""
    t = norm(text)
    if not t:
        return True
    if t.upper() in _HOME_TRANSITION_PLV_TOKENS:
        return True
    return bool(_HOME_TRANSITION_NUMERIC_HUD_RE.fullmatch(t))


def _has_only_transient_title_elements(v: View) -> bool:
    """True when `v` has no sub-screen title in the top-left pill band or only numeric/PLv HUD fragments."""
    title_els = [
        e for e in v.elements
        if e.kind in ("button", "text") and e.box[1] < 0.07 and e.box[0] < 0.45 and norm(e.text)
    ]
    return all(_is_transient_numeric_hud_text(e.text) for e in title_els)


def _has_home_transition_forbidden_cue(v: View) -> bool:
    """Fail-closed safety gate for `Run.home()` transient transition waiting.

    Rejects any open dialog, `produce_guard.classify_danger(v)` danger, real-money price,
    confirm/cancel/error/spend/maintenance/produce-progress cue, or blocked action button.
    """
    if v.dialog:
        return True
    if produce_guard.classify_danger(v).dangerous:
        return True
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if _EVENT_PT_PRICE_RE.search(raw_joined):
        return True
    joined_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    if any(cue.upper() in joined_up for cue in _HOME_TRANSITION_FORBIDDEN_CUES):
        return True
    for b in v.all("button"):
        bt = norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + "×✕Xx ")
        if bt in _HOME_TRANSITION_BLOCKED_BUTTONS or produce_guard.is_forbidden_tap_label(b.text):
            return True
    return False


def _is_partial_home_chrome(v: View) -> bool:
    """True when `v` shows safe partial Idle Home chrome (exact `プロデュース` or >=2 exact Home
    side-icon labels) without a sub-screen title, before `v.is_home` finishes settling."""
    if _has_home_transition_forbidden_cue(v) or not _has_only_transient_title_elements(v):
        return False
    exact_labels = {norm(e.text) for e in v.elements if e.kind in ("icon", "button", "text") and norm(e.text)}
    if "プロデュース" in exact_labels:
        return True
    return len(exact_labels & _HOME_SIDE_CHROME_LABELS) >= 2


def _has_only_home_or_hud_buttons(v: View) -> bool:
    """True when every non-dim button on `v` is blank, numeric/PLv HUD chrome, or a Home chrome label."""
    for b in v.all("button"):
        if b.state == "dim":
            continue
        bt = norm(b.text)
        if not bt or _is_transient_numeric_hud_text(bt) or bt.upper() in _HOME_PARTIAL_BUTTON_LABELS:
            continue
        return False
    return True


def _is_transient_home_transition(v: View, *, after_nav_tap: bool = False) -> bool:
    """True when `v` is a safe, non-dialog fade-in / transition frame that `Run.home()` should wait
    out (bounded by `_HOME_TRANSIENT_MAX_WAITS`) instead of immediately raising `no way home`.

    Handles untitled fade-ins (`「?」`), sparse buttonless frames (`<= 2` texts), numeric/PLv HUD
    fade-ins (e.g. `「6」` from the top-left `PLv` circle during Contest → Home return), partial
    Idle Home chrome before `v.is_home` settles, and post-nav-tap fade-ins without unfamiliar
    non-dim action buttons. Strictly fail-closed on dialogs, guard danger, prices, spend/confirm/
    error/maintenance cues, or non-Home screens/buttons.
    """
    if _has_home_transition_forbidden_cue(v):
        return False
    if v.name in ("「?」", "?"):
        return True
    buttons = v.all("button")
    non_empty_texts = [e for e in v.elements if e.kind == "text" and norm(e.text)]
    if not buttons and len(non_empty_texts) <= 2:
        return True
    if not _has_only_transient_title_elements(v):
        return False
    non_empty_bt = [e for e in v.elements if e.kind in ("button", "text") and norm(e.text)]
    if non_empty_bt and all(_is_transient_numeric_hud_text(e.text) for e in non_empty_bt):
        return True
    if _is_partial_home_chrome(v) and _has_only_home_or_hud_buttons(v):
        return True
    if after_nav_tap and _has_only_home_or_hud_buttons(v):
        return True
    return False


def _produce_finish_summary_button(v: View) -> El | None:
    """Return the unique bottom primary `完了する` button on a post-produce completion summary card,
    even when the scene detector misclassifies the white lower card as `kind="dialog"`, or None.

    Strictly fail-closed: rejects any guard danger, real-currency price, spend/confirm/error cue,
    cancel/close/confirm modal button, or screens lacking at least two structural post-produce
    summary cues (`プロデュース評価`/`プロデュース完了`, `最終試験`/`オーディション`, `プロデュース履歴`).
    Zero hardcoded idol names or pixel coordinates.
    """
    if _has_celebration_forbidden_cues(v, allow_dialog=True):
        return None
    for b in v.all("button"):
        bt = norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + "×✕Xx ")
        if bt in _PRODUCE_FINISH_SUMMARY_BLOCKED_BUTTONS:
            return None
    comp = "".join(norm(e.text) for e in v.elements if e.kind in ("text", "button") and e.text)
    has_eval_cue = any(
        tok in comp for tok in ("プロデュース評価", "プロデース評価", "最終プロデュース評価", "プロデュース完了")
    )
    has_exam_cue = any(tok in comp for tok in ("最終試験", "オーディション"))
    has_history_cue = any(
        e.kind in ("button", "text")
        and any(c in norm(e.text) for c in ("履", "歴", "歷"))
        and (
            like(e.text, "プロデュース履歴")
            or any(tok in norm(e.text) for tok in _PRODUCE_FINISH_SUMMARY_HISTORY_TOKENS)
        )
        for e in v.elements
    )
    if sum((has_eval_cue, has_exam_cue, has_history_cue)) < 2:
        return None
    cands = [
        b
        for b in v.all("button")
        if b.state == "primary"
        and b.centre[1] >= 0.70
        and norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + " ") == "完了する"
        and "履歴" not in norm(b.text)
    ]
    return cands[0] if len(cands) == 1 else None


def _is_ranking_pt_update_screen(v: View) -> bool:
    """True on a safe, non-transactional `プロデューサーランキングPt更新` post-produce screen
    (including mid-fade-in frames before the bottom `OK` button finishes animating in)."""
    if _has_celebration_forbidden_cues(v):
        return False
    joined_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    has_ranking_pt = (
        "プロデューサーランキングPT" in joined_up
        or "合計プロデューサーランキングPT" in joined_up
        or ("プロデューサー" in joined_up and "ランキングPT" in joined_up)
        or "ランキングPT更新" in joined_up
    )
    return has_ranking_pt and "更新" in joined_up


def _ranking_pt_update_ok_button(v: View) -> El | None:
    """Return the unique OCR-detected `OK` button on the non-transactional `プロデューサーランキングPt更新`
    post-produce celebration screen, or None if not matched or any safety guard trips.
    """
    if not _is_ranking_pt_update_screen(v):
        return None
    cands = [
        b
        for b in v.all("button")
        if b.state != "dim"
        and b.centre[1] >= 0.70
        and norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + " ").upper() == "OK"
    ]
    return cands[0] if len(cands) == 1 else None


def _is_achievement_unlock_screen(v: View) -> bool:
    """True on a safe post-produce achievement/title unlock screen or top toast banner
    (e.g. `称号獲得`, `アチーブメント達成`, `最終試験に合格して評価...を1回獲得`, or
    `最終試験にN回合格しよう`). Zero hardcoded idol or title names; strictly fail-closed."""
    if _has_celebration_forbidden_cues(v):
        return False
    joined_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    if any(cue.upper() in joined_up for cue in _ACHIEVEMENT_UNLOCK_CUES):
        return True
    return "最終試験に" in joined_up and "合格しよう" in joined_up


def _achievement_unlock_dismiss_target(v: View) -> El | None:
    """Return the unique safe dismiss button (`OK`/`閉じる`/`次へ`) or `TAP` prompt on a verified
    post-produce achievement/title unlock screen, or None."""
    if not _is_achievement_unlock_screen(v):
        return None
    btn_cands = [
        b
        for b in v.all("button")
        if b.state != "dim"
        and b.centre[1] >= 0.70
        and norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + "×✕Xx ").upper() in _ACHIEVEMENT_DISMISS_LABELS
        and not produce_guard.is_forbidden_tap_label(b.text)
    ]
    if btn_cands:
        return btn_cands[0] if len(btn_cands) == 1 else None
    tap_cands = [
        e
        for e in v.elements
        if e.kind in ("button", "text")
        and e.state != "dim"
        and (
            norm(e.text).upper() == "TAP"
            or any(cue in norm(e.text).upper() for cue in _TAP_ADVANCE_CUES)
        )
        and not produce_guard.is_forbidden_tap_label(e.text)
    ]
    return tap_cands[0] if len(tap_cands) == 1 else None


_EVENT_PT_SUMMARY_FORBIDDEN_CUES: tuple[str, ...] = (
    *_RANKING_PT_FORBIDDEN_CUES,
    "チケット",
)
_EVENT_PT_SUMMARY_BLOCKED_BUTTONS: frozenset[str] = frozenset({
    "閉じる",
    "キャンセル",
    "いいえ",
    "戻る",
    "購入",
    "交換",
    "決定",
    "決定する",
    "はい",
})
_EVENT_PT_SUMMARY_DIALOG_TITLES: tuple[str, ...] = (
    "シナリオイベントコミュ",
    "イベントPT",
    "獲得イベントPT",
    "累計イベントPT",
    "イベントポイント",
    "イベント報酬進",
)
_EVENT_PT_REWARD_JEWEL_RE = re.compile(r"^ジュエル(?:[×xX]?\d+)?$")
_EVENT_PT_REWARD_TICKET_RE = re.compile(r"^.+チケット(?:[×xX]?\d+)?$")
_EVENT_PT_REWARD_TICKET_FORBIDDEN_CUES: tuple[str, ...] = (
    *(c for c in _EVENT_PT_SUMMARY_FORBIDDEN_CUES if c != "チケット"),
    "使用",
    "使う",
    "枚",
)
_EVENT_PT_SUMMARY_MAX_TAPS = 4
_REWARD_RECEIVED_CUES: tuple[str, ...] = (
    "受取完了",
    "受け取り完了",
    "報酬獲得",
    "イベント報酬獲得",
)


def _event_pt_reward_header(v: View) -> El | None:
    """Return the unique `イベント報酬進捗` (OCR: `イベント報酬進*`) header on a Scenario Event Pt summary."""
    headers = [
        e
        for e in v.elements
        if e.kind in ("button", "text")
        and e.text
        and "イベント報酬進" in norm(e.text)
    ]
    return headers[0] if len(headers) == 1 else None


def _is_below_reward_header(e: El, reward_header: El | None) -> bool:
    """True only when `e` sits strictly below the corroborated `イベント報酬進捗` header."""
    return reward_header is not None and e.centre[1] > reward_header.centre[1]


def _is_reward_jewel_item(e: El) -> bool:
    """True only for a non-primary `button`/`text` element whose sole text is a plain `ジュエル` reward label."""
    return (
        e.kind in ("button", "text")
        and e.state != "primary"
        and bool(_EVENT_PT_REWARD_JEWEL_RE.fullmatch(norm(e.text)))
    )


def _is_reward_ticket_item(e: El) -> bool:
    """True only for a non-primary `button`/`text` passive reward label ending in `チケット[×N]`
    with zero spend/confirm/gacha/other forbidden cues (e.g. `再生成 メモリー再生成チケット 5`)."""
    if e.kind not in ("button", "text") or e.state == "primary":
        return False
    t = norm(e.text)
    if not _EVENT_PT_REWARD_TICKET_RE.fullmatch(t):
        return False
    t_up = t.upper()
    return not any(cue.upper() in t_up for cue in _EVENT_PT_REWARD_TICKET_FORBIDDEN_CUES)


def _is_event_pt_reward_jewel_el(e: El, reward_header: El | None) -> bool:
    """True only for a milestone-reward `ジュエル` label strictly below `イベント報酬進捗`."""
    return _is_below_reward_header(e, reward_header) and _is_reward_jewel_item(e)


def _is_event_pt_reward_ticket_el(e: El, reward_header: El | None) -> bool:
    """True only for a milestone-reward `...チケット[×N]` label strictly below `イベント報酬進捗`."""
    return _is_below_reward_header(e, reward_header) and _is_reward_ticket_item(e)


def _safe_ignoring_reward_items(
    v: View,
    reward_jewel_els: Sequence[El],
    reward_ticket_els: Sequence[El] = (),
) -> tuple[bool, str]:
    """Return `(safe, filtered_comp_up)` allowing ONLY:
    - bare `jewel_spend`/`ジュエル` danger caused by verified `reward_jewel_els`, and
    - passive `チケット` reward text from verified `reward_ticket_els` (which are still checked by
      `produce_guard.classify_danger` and pre-verified to contain no other forbidden cues).
    Every other danger match or cue fails closed."""
    jewel_ids = {id(e) for e in reward_jewel_els}
    non_jewel_els = [e for e in v.elements if id(e) not in jewel_ids]
    report = produce_guard.classify_danger(v)
    if report.dangerous:
        if not (
            reward_jewel_els
            and report.matches
            and all(m.category == "jewel_spend" and m.pattern == "ジュエル" for m in report.matches)
            and not produce_guard.classify_danger(View(non_jewel_els, ts=v.ts)).dangerous
        ):
            return False, ""
    excluded_ids = jewel_ids | {id(e) for e in reward_ticket_els}
    return True, "".join(norm(e.text) for e in v.elements if e.text and id(e) not in excluded_ids).upper()


def _is_scenario_event_pt_summary(v: View) -> bool:
    """True on a non-dangerous post-produce Scenario Event Pt / reward progress summary screen.

    Strictly fail-closed: rejects any danger report (except a strictly-verified milestone-reward
    `ジュエル` row below `イベント報酬進捗` when event-Pt headers are corroborated and no other
    danger/spend/confirm cue exists), passive milestone-reward `...チケット` rows below
    `イベント報酬進捗` are permitted only when non-primary and free of spend/confirm/other
    forbidden cues, real-currency price, cancel/close/confirm modal button, or unrelated
    `v.dialog` title. Never matches specific event names.
    """
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if _EVENT_PT_PRICE_RE.search(raw_joined):
        return False
    if v.dialog is not None:
        dlg_up = norm(v.dialog.text).upper()
        if not any(tok in dlg_up for tok in _EVENT_PT_SUMMARY_DIALOG_TITLES):
            return False
    for b in v.all("button"):
        bt = norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + "×✕Xx ")
        if bt in _EVENT_PT_SUMMARY_BLOCKED_BUTTONS:
            return False
    comp_all_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    has_reward_progress = "イベント報酬進" in comp_all_up
    has_event_pt = "イベントPT" in comp_all_up or "イベントポイント" in comp_all_up
    has_pt_detail = any(
        tok in comp_all_up
        for tok in (
            "獲得イベントPT",
            "累計イベントPT",
            "イベントPTボーナス",
            "獲得イベントポイント",
            "累計イベントポイント",
            "イベントポイントボーナス",
            "シナリオイベントコミュ",
        )
    )
    if not (has_reward_progress or (has_event_pt and has_pt_detail)):
        return False

    reward_header = (
        _event_pt_reward_header(v)
        if (has_reward_progress and has_event_pt and has_pt_detail)
        else None
    )
    reward_jewel_els = [e for e in v.elements if _is_event_pt_reward_jewel_el(e, reward_header)]
    reward_ticket_els = [e for e in v.elements if _is_event_pt_reward_ticket_el(e, reward_header)]
    safe, comp_up = _safe_ignoring_reward_items(v, reward_jewel_els, reward_ticket_els)
    if not safe:
        return False
    if any(cue.upper() in comp_up for cue in _EVENT_PT_SUMMARY_FORBIDDEN_CUES):
        return False
    return True


def _scenario_event_pt_next_candidates(v: View) -> list[El]:
    """Return non-dim OCR `次へ` button (or lower-band text) candidates on a Scenario Event Pt summary."""
    btn_cands = [
        b
        for b in v.all("button")
        if b.state != "dim"
        and norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + " ") == "次へ"
    ]
    if btn_cands:
        return btn_cands
    return [
        e
        for e in v.elements
        if e.kind == "text"
        and e.state != "dim"
        and e.centre[1] >= 0.70
        and norm(e.text).lstrip(_COMMU_CONFIRM_PREFIXES + " ") == "次へ"
    ]


def _scenario_event_pt_next_button(v: View) -> El | None:
    """Return the unique non-dim OCR `次へ` button on a verified Scenario Event Pt summary, or None."""
    if not _is_scenario_event_pt_summary(v):
        return None
    cands = _scenario_event_pt_next_candidates(v)
    return cands[0] if len(cands) == 1 else None


async def _scenario_event_pt_target(run: Run, v: View) -> El | None:
    """Locate the `次へ` target on a verified Scenario Event Pt summary via unique OCR or orange-pill detector."""
    if not _is_scenario_event_pt_summary(v):
        return None
    cands = _scenario_event_pt_next_candidates(v)
    if len(cands) > 1:
        return None
    if len(cands) == 1:
        return cands[0]
    if hasattr(run, "frame"):
        frame = await run.frame()
        if frame is not None:
            if box := contest.orange_button(frame):
                return El("button", box, "次へ", "primary")
    return None


def _reward_received_close_button(v: View) -> El | None:
    """Return the unique non-dim `閉じる` (or non-cancel `OK`) button on a safe `受取完了` reward popup."""
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if _EVENT_PT_PRICE_RE.search(raw_joined):
        return None
    comp_all_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    if not any(tok in comp_all_up for tok in _REWARD_RECEIVED_CUES):
        return None
    if v.dialog is not None:
        dlg_up = norm(v.dialog.text).upper()
        if not any(tok in dlg_up for tok in _REWARD_RECEIVED_CUES):
            return None
    reward_jewel_els = [e for e in v.elements if _is_reward_jewel_item(e)]
    reward_ticket_els = [e for e in v.elements if _is_reward_ticket_item(e)]
    safe, comp_up = _safe_ignoring_reward_items(v, reward_jewel_els, reward_ticket_els)
    if not safe:
        return None
    if any(cue.upper() in comp_up for cue in _EVENT_PT_SUMMARY_FORBIDDEN_CUES):
        return None
    buttons = [b for b in v.all("button") if b.state != "dim"]
    if any(like(b.text, "キャンセル") or like(b.text, "いいえ") for b in buttons):
        return None
    close_btns = [b for b in buttons if like(b.text, "閉じる") and "べて" not in norm(b.text)]
    if close_btns:
        return close_btns[0] if len(close_btns) == 1 else None
    ok_btns = [
        b
        for b in buttons
        if norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + " ").upper() == "OK"
    ]
    return ok_btns[0] if len(ok_btns) == 1 else None


_FOLLOW_CONFIRM_FORBIDDEN_CUES = (
    "ジュエル",
    "購入",
    "消費",
    "課金",
    "ガシャ",
    "AP回復",
    "削除",
    "売却",
    "破棄",
    "リタイア",
    "あきらめる",
    "諦める",
    "リセット",
    "初期化",
)


def _follow_confirm_cancel_button(v: View) -> El | None:
    """Return the `キャンセル` button on a non-destructive `フォロー確認` rental-follow dialog, or None.

    Strictly fail-closed:
    - Never returns `フォローする` (never auto-follows).
    - Rejects any scene flagged by `produce_guard.classify_danger(v)`, any currency/price text,
      or any spend/shop/AP/discard/abandon/reset cue.
    - Requires positive corroboration of the rental-follow prompt (`フォロー確認` or
      `フォローしますか` + `フォローする`) and a unique non-dim `キャンセル` button.
    """
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if _EVENT_PT_PRICE_RE.search(raw_joined):
        return None
    if produce_guard.classify_danger(v).dangerous:
        return None
    comp = "".join(norm(e.text) for e in v.elements if e.text)
    comp_up = comp.upper()
    if any(cue.upper() in comp_up for cue in _FOLLOW_CONFIRM_FORBIDDEN_CUES):
        return None
    if v.dialog is not None and "フォロー確認" not in norm(v.dialog.text):
        return None
    buttons = [
        b
        for b in (v.dialog_buttons() if v.dialog is not None else v.all("button"))
        if b.state != "dim"
    ]
    cancel_btns = [
        b
        for b in buttons
        if norm(b.text).lstrip("×✕Xx ") == "キャンセル" or like(b.text, "キャンセル")
    ]
    if len(cancel_btns) != 1:
        return None
    has_title = "フォロー確認" in comp
    has_prompt = "フォローしますか" in comp
    has_follow_btn = any(
        norm(b.text).lstrip(_COMMU_CONFIRM_PREFIXES + " ") == "フォローする"
        for b in buttons
    )
    if not (has_title or (has_prompt and has_follow_btn)):
        return None
    return cancel_btns[0]


_is_stage_ranking_result_screen = road.is_stage_ranking_result_screen


async def _completion_target(run: Run, v: View) -> El | None:
    """Find 次へ / 終了 / 完了する on a completion screen via OCR or the bottom vivid-orange pill."""
    for e in v.all("button"):
        t = norm(e.text).lstrip("→>＞ ")
        if e.state != "dim" and t in ("次へ", "終了", "次", "完了する") and "履歴" not in norm(e.text):
            return e
    if hasattr(run, "frame"):
        frame = await run.frame()
        if frame is not None:
            if box := contest.orange_button(frame):
                return El("button", box, "次へ/終了")
    return None


async def _stage_ranking_target(run: Run, v: View) -> El | None:
    """Locate the bottom primary orange advance button on a verified stage ranking result screen.

    Delegates to `road.road_ranking_next_button(v)` (readable `次へ`/`終了` or unique wide bottom
    `primary` button when OCR garbles `→ 次へ` as e.g. `刁`/`7`), and falls back to
    `_completion_target` (`contest.orange_button` on the live frame) when the button element is
    absent from the scene. Zero hardcoded coordinates.
    """
    if not road.is_stage_ranking_result_screen(v):
        return None
    if btn := road.road_ranking_next_button(v):
        return btn
    target = await _completion_target(run, v)
    if target is not None and target.centre[1] >= 0.80:
        return target
    return None


_STAGE_CLEAR_CUE_RE = re.compile(r"(?<![A-Z])(?:PERFECT|CLEAR|FAIL)(?![A-Z])")
_STAGE_CLEAR_BLOCKED_BUTTONS: tuple[str, ...] = ("決定", "実行する", "はい")


def _is_stage_clear_return_label(text: str) -> bool:
    """True for `一覧に戻る` or icon-clipped `覧に戻る` (when leading `→` clips `一`)."""
    t = norm(text)
    if not t or "再挑戦" in t:
        return False
    stripped = t.lstrip(_COMMU_CONFIRM_PREFIXES + " ")
    return stripped in ("一覧に戻る", "覧に戻る") or t.endswith("一覧に戻る")


def _stage_clear_return_button(v: View) -> El | None:
    """Return the unique bottom-center primary `一覧に戻る` (or icon-clipped `覧に戻る`) button on
    an Idol Road stage-clear celebration screen (`PERFECT` / `CLEAR` / `FAIL` or bottom secondary
    `再挑戦`), or None.

    Strictly fail-closed: rejects open dialogs, `produce_guard.classify_danger()`, in-battle
    views, real-currency prices, purchase/gacha/jewel/destructive/confirm cues, and never selects
    `再挑戦`. Zero hardcoded coordinates or idol names.
    """
    if v.dialog:
        return None
    if produce_guard.classify_danger(v).dangerous:
        return None
    if road.in_battle(v):
        return None
    raw_joined = " ".join(e.text for e in v.elements if e.text)
    if _EVENT_PT_PRICE_RE.search(raw_joined):
        return None
    joined_up = "".join(norm(e.text) for e in v.elements if e.text).upper()
    if any(cue.upper() in joined_up for cue in _RANKING_PT_FORBIDDEN_CUES):
        return None
    if any(
        cue in norm(b.text)
        for b in v.all("button")
        for cue in _STAGE_CLEAR_BLOCKED_BUTTONS
    ):
        return None
    has_result_cue = any(
        e.kind in ("text", "button") and e.text and _STAGE_CLEAR_CUE_RE.search(norm(e.text).upper())
        for e in v.elements
    )
    has_retry_secondary = any(
        b.state != "primary" and b.centre[1] >= 0.80 and "再挑戦" in norm(b.text)
        for b in v.all("button")
    )
    if not (has_result_cue or has_retry_secondary):
        return None
    cands = [
        b
        for b in v.all("button")
        if b.state == "primary"
        and b.centre[1] >= 0.80
        and 0.30 <= b.centre[0] <= 0.70
        and _is_stage_clear_return_label(b.text)
        and not produce_guard.is_forbidden_tap_label(b.text)
    ]
    return cands[0] if len(cands) == 1 else None


async def _call_request_read(service, *, settled_locally: bool = False) -> bool | None:
    if settled_locally:
        try:
            return await service.request_read(settled_locally=True)
        except TypeError:
            pass
    return await service.request_read()


def checkbox_state(f: np.ndarray, label: El) -> bool | None:
    """Read orange (on) or a gray checkbox (off) inside the pill or left of its OCR label."""
    fh, fw = f.shape[:2]
    x, y, w, h = label.box
    x0, x1 = int((x - 2 * h * fh / fw) * fw), int((x + w) * fw)
    crop = f[max(0, int(y * fh)):int((y + h) * fh), max(0, x0):x1]
    if not crop.size:
        return None
    area = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    orange = (area[:, :, 0] >= 8) & (area[:, :, 0] <= 22) & (area[:, :, 1] > 120) & (area[:, :, 2] > 180)
    if orange.mean() > 0.04:
        return True
    # A missing orange fill alone is ambiguous. Require a single solid gray square
    # near the label's leading edge, excluding gray text and the white background.
    height = area.shape[0]
    gray = cv2.inRange(area, (0, 0, 155), (180, 35, 220))
    squares = sum(
        left < 3 * height and size >= 0.55 * height
        and 0.8 * size <= width <= 1.2 * size and pixels >= 0.65 * width * size
        for left, _, width, size, pixels in cv2.connectedComponentsWithStats(gray)[2][1:]
    )
    return False if squares == 1 else None


class Run:
    """One running procedure: waits for scenes, taps elements, and reports each step."""

    ids = itertools.count(1)

    def __init__(self, service: Actions, proc: Procedure, args: dict | None = None):
        self.service = service
        self.proc = proc
        self.produce_evidence: Recorder | None = None
        self.args = _resolve_args(proc, args) if proc.params else {}
        self.id = next(self.ids)
        self.state = "running"
        self.steps: list[dict] = []
        self.point: tuple[float, float] | None = None
        self.started = time.time()
        self.pid = service.game.get("pid")  # a different pid later means the game restarted mid-run
        self.abort: str | None = None
        self.tapped_at = self.started - SETTLE_AFTER_TAP  # the first scene must be read after the start
        self._pre_tap_thumb: np.ndarray | None = None
        if service._grabber:
            if service.region is not None:
                service._grabber.set_region(service.region)
            else:
                service._grabber.region = None

    def report(self) -> dict:
        d = {"id": self.id, "proc": self.proc.id, "label": self.proc.label, "state": self.state,
             "started": self.started, "steps": self.steps[-40:], "args": self.args}
        if self.point and self.state == "running":
            d["point"] = list(self.point)
        return d

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append({"ts": time.time(), "text": text, "kind": kind})
        log.info("run %d %s: %s", self.id, self.proc.id, text)
        await self.service.publish_run(self)

    async def scene(self, want: Callable[[View], bool] = lambda v: True, what: str = "the screen",
                    timeout: float = WAIT) -> View:
        """The first scene taken after the last tap that satisfies `want`."""
        with clock(self).span("scene"):
            return await self._scene(want, what, timeout)

    async def _try_local_frame(self) -> np.ndarray | None:
        """Grab a local frame when the grabber/region is ready; return None in frame-less unit tests."""
        if getattr(self.service, "_grabber", None) is None and getattr(self.service, "region", None) is None:
            return None
        try:
            f = await self.frame()
        except (Failed, OSError, RuntimeError, AttributeError):
            return None
        return f if isinstance(f, np.ndarray) and f.ndim == 3 and f.size > 0 else None

    async def _wait_non_blank(self, deadline: float, want: Callable[[View], bool]) -> tuple[View | None, np.ndarray | None]:
        """Wait out pure black/white fade transitions locally without burning remote OCR round-trips."""
        cur = await self._try_local_frame()
        if cur is None or not is_blank_transition_frame(cur):
            return None, cur
        cap = min(deadline, time.time() + BLANK_WAIT_CAP_S)
        while time.time() < cap:
            await nap(self, min(LOCAL_POLL_S, max(0.0, cap - time.time())))
            cur = await self._try_local_frame()
            if cur is None or not is_blank_transition_frame(cur):
                return None, cur
        empty = View([], time.time())
        if want(empty):
            return empty, None
        return None, cur

    async def _scene(self, want: Callable[[View], bool], what: str, timeout: float) -> View:
        deadline = time.time() + timeout
        ready_at = self.tapped_at + SETTLE_AFTER_TAP
        if (early := ready_at - time.time()) > 0:
            pre = self._pre_tap_thumb
            self._pre_tap_thumb = None
            if pre is not None and early > MIN_SETTLE_AFTER_TAP:
                await nap(self, MIN_SETTLE_AFTER_TAP)
                prev_t: np.ndarray | None = None
                changed = False
                while (rem := ready_at - time.time()) > 0:
                    cur = await self._try_local_frame()
                    if cur is None:
                        await nap(self, rem)
                        break
                    if is_blank_transition_frame(cur):
                        prev_t = None
                        changed = True
                    else:
                        cur_t = _frame_thumb(cur)
                        if not changed and _thumb_diff(cur_t, pre) > 1.5:
                            changed = True
                            prev_t = cur_t
                        elif changed and prev_t is not None and _thumb_diff(cur_t, prev_t) <= 1.0:
                            ready_at = min(ready_at, time.time())
                            break
                        else:
                            prev_t = cur_t
                    await nap(self, min(LOCAL_POLL_S, max(0.0, ready_at - time.time())))
            else:
                await nap(self, early)  # a read requested sooner would show the screen before the tap
        else:
            self._pre_tap_thumb = None
        blank, local_f = await self._wait_non_blank(deadline, want)
        if blank is not None:
            return blank
        last_req_thumb = _frame_thumb(local_f) if local_f is not None else None
        self.service.scene_event.clear()
        await _call_request_read(self.service, settled_locally=local_f is not None)
        while True:
            v = self.service.view
            if v and v.ts >= ready_at and want(v):
                if recorder := getattr(self, "produce_evidence", None):
                    recorder.scene(v, getattr(self.service, "scene_raw", {}))
                return v
            stale = bool(v and v.ts < ready_at)
            if recorder := getattr(self, "produce_evidence", None):
                recorder.skipped(v, "absent" if not v else "stale" if stale else "predicate")
            left = deadline - time.time()
            if left <= 0:
                seen = v.name if v else "nothing"
                raise Failed(f"waited {timeout:.0f} s for {what}, saw {seen}")
            self.service.scene_event.clear()
            if self.service.view is not v:
                continue
            try:
                await asyncio.wait_for(self.service.scene_event.wait(), min(left, 1.5))
            except TimeoutError:
                blank, local_f = await self._wait_non_blank(deadline, want)
                if blank is not None:
                    return blank
                last_req_thumb = _frame_thumb(local_f) if local_f is not None else None
                self.service.scene_event.clear()
                await _call_request_read(self.service, settled_locally=local_f is not None)
                continue
            nv = self.service.view
            if nv is v or (nv and nv.ts >= ready_at and want(nv)):
                continue
            # A newly delivered frame was still stale (e.g. an in-flight pre-tap read consumed `force`)
            # or failed `want`: perception is now idle in passive mode, so re-request promptly instead
            # of stalling 1.5 s until the fallback timeout fires.
            if isinstance(self.service.scene_event, asyncio.Event):
                if nv and nv.ts < ready_at:
                    if (rem := ready_at - time.time()) > 0:
                        await nap(self, min(rem, max(0.0, deadline - time.time())))
                elif (rem := deadline - time.time()) > 0:
                    await nap(self, min(rem, SCENE_PREDICATE_RETRY_S))
                    # If the local frame is still pixel-identical to the one that just failed `want`,
                    # wait locally for a visible frame change instead of spamming remote OCR.
                    if last_req_thumb is not None:
                        wait_until = min(deadline, time.time() + 1.5)
                        while time.time() < wait_until:
                            cur = await self._try_local_frame()
                            if cur is None:
                                break
                            if is_blank_transition_frame(cur):
                                await nap(self, min(LOCAL_POLL_S, max(0.0, wait_until - time.time())))
                                continue
                            if _thumb_diff(_frame_thumb(cur), last_req_thumb) > 0.5:
                                break
                            await nap(self, min(LOCAL_POLL_S, max(0.0, wait_until - time.time())))
                if time.time() >= deadline:
                    continue
                blank, local_f = await self._wait_non_blank(deadline, want)
                if blank is not None:
                    return blank
                last_req_thumb = _frame_thumb(local_f) if local_f is not None else None
                self.service.scene_event.clear()
                await _call_request_read(self.service, settled_locally=local_f is not None)

    async def tap(
        self,
        el: El,
        why: str,
        point: tuple[float, float] | None = None,
        *,
        hold: float | None = None,
    ) -> None:
        self.point = point or el.centre
        await self.step(f"tap 「{el.text}」 · {why}", "tap")
        pre = await self._try_local_frame()
        self._pre_tap_thumb = _frame_thumb(pre) if pre is not None else None
        with clock(self).span("tap"):
            if (ring_delay := tap_ring_delay_s()) > 0:
                await asyncio.sleep(ring_delay)  # let the console show the ring before the screen changes
        self.tapped_at = time.time()
        x, y = self.point
        ev: dict[str, object] = {"kind": "tap", "x": x, "y": y, "source": "action"}
        if hold is not None:
            ev["hold"] = float(hold)
        delivered = await self.service.send(envelope("input", ev))
        self._sent("tap", delivered, el)

    async def key(self, key: str, why: str) -> None:
        await self.step(f"key 「{key}」 · {why}", "tap")
        pre = await self._try_local_frame()
        self._pre_tap_thumb = _frame_thumb(pre) if pre is not None else None
        self.tapped_at = time.time()
        delivered = await self.service.send(envelope("input", {"kind": "key", "key": str(key), "source": "action"}))
        self._sent("key", delivered)

    async def type_text(self, text: str, why: str) -> None:
        await self.step(f"type 「{text}」 · {why}", "tap")
        pre = await self._try_local_frame()
        self._pre_tap_thumb = _frame_thumb(pre) if pre is not None else None
        self.tapped_at = time.time()
        delivered = await self.service.send(envelope("input", {"kind": "text", "text": str(text), "source": "action"}))
        self._sent("text", delivered)

    def _sent(self, kind, delivered, el=None):
        if recorder := getattr(self, "produce_evidence", None):
            if delivered is True:
                recorder.sent(kind, self.tapped_at, el)
            else:
                recorder.dropped += 1
        if delivered is False:
            raise Failed(f"{kind} input was not delivered (gateway disconnected)")

    async def drag(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        why: str,
        *,
        label: str = "",
        steps: int = 12,
        duration: float = 0.22,
        hold: float = 0.04,
    ) -> None:
        """Drag from normalised `start` (x, y) to `end` (x, y) via interpolated `down`/`move`/`up` events."""
        x0, y0 = float(start[0]), float(start[1])
        x1, y1 = float(end[0]), float(end[1])
        self.point = (x0, y0)
        tag = f"「{label}」 " if label else ""
        await self.step(f"drag {tag}({x0:.2f},{y0:.2f})→({x1:.2f},{y1:.2f}) · {why}", "tap")
        with clock(self).span("drag"):
            await asyncio.sleep(0.15)
            self.tapped_at = time.time()
            delivered = await self.service.send(envelope("input", {"kind": "down", "x": x0, "y": y0, "source": "action"}))
            n_steps = max(2, int(steps))
            step_delay = max(0.008, float(duration) / n_steps)
            for i in range(1, n_steps + 1):
                frac = i / n_steps
                mx = x0 + (x1 - x0) * frac
                my = y0 + (y1 - y0) * frac
                self.point = (mx, my)
                await asyncio.sleep(step_delay)
                sent = await self.service.send(envelope("input", {"kind": "move", "x": mx, "y": my, "source": "action"}))
                delivered = delivered and sent
            if hold > 0:
                await asyncio.sleep(hold)
            sent = await self.service.send(envelope("input", {"kind": "up", "x": x1, "y": y1, "source": "action"}))
            self.tapped_at = time.time()
            self._sent("drag", delivered and sent)

    # --- fast path, for bulk work such as scraping: raw frames and taps, no perception round trip ---

    async def frame(self, part: tuple[int, int, int, int] | None = None) -> np.ndarray:
        """The game window, or `part` (x, y, w, h) of it, now: lossless BGR, a few ms."""
        try:  # a grab takes milliseconds; a stuck one must fail the run, not freeze it
            f = await asyncio.wait_for(asyncio.to_thread(self.service.grabber.grab, part), 5)
        except TimeoutError:
            raise Failed("grabbing the screen hung for 5 s") from None
        if f is None:
            raise Failed("no game window")
        return f

    async def poke(self, x: float, y: float, kind: str = "tap", **extra) -> None:
        """Send one input at frame pixel x, y straight away: no step logged, no ring delay."""
        r = self.service.grabber.region
        if r is None:
            raise Failed("no game window")
        self.point = (x / (r.w - 1), y / (r.h - 1))
        self.tapped_at = time.time()
        delivered = await self.service.send(envelope("input", {"kind": kind, "x": self.point[0], "y": self.point[1],
                                                               "source": "action", **extra}))
        self._sent(kind if kind in ("wheel", "move") else "poke", delivered)

    async def wheel(self, x: float, y: float, notches: int) -> None:
        """Scroll at x, y; positive notches scroll the content up (towards later items)."""
        await self.poke(x, y, "move")
        for _ in range(abs(notches)):
            await self.poke(x, y, "wheel", dy=1 if notches > 0 else -1)
            await asyncio.sleep(0.012 if abs(notches) < 50 else 0.004)

    async def still(self, region: tuple[int, int, int, int], hold: float = 0.12, timeout: float = 3.0,
                    moved_from: np.ndarray | None = None) -> np.ndarray:
        """`region` (x, y, w, h) once it has not changed for `hold` seconds, as grabbed. With `moved_from` (an
        earlier grab of the region), it must first differ from that: the game draws an input a frame later."""
        changed = lambda a, b: np.abs(a.astype(np.int16) - b.astype(np.int16)).mean() > 0.05
        moved = moved_from is None or changed(await self.frame(region), moved_from)
        prev = await self.frame(region)
        since, end = time.time(), time.time() + timeout
        while time.time() < end:
            cur = await self.frame(region)
            if not moved:
                moved = changed(cur, moved_from)
                since = time.time()
            elif changed(cur, prev):
                since = time.time()
            elif time.time() - since >= hold:
                return cur
            prev = cur
        return prev

    async def sweep_grid(self, visit: Callable[[Element], Awaitable[None]], max_rows: int = 600,
                         on_selected: Callable[[Element], Awaitable[None]] | None = None) -> int:
        """Call `visit` for every tile of the scrolling grid on screen, top to bottom; returns how many.
        The tile already selected when the sweep reaches it is not tapped (that can open something else):
        it goes to `on_selected` instead, in its place in the order.

        Tiles come from the recogniser's grid finder on raw frames (milliseconds, no OCR). After the
        visible tiles it scrolls the last visited tile up to the top row. That tile is the selected one, and
        its selection bracket is unique on screen, so where the bracket went is exactly how far the grid
        moved: look-alike tiles cannot fool it. Without a bracket to follow it falls back to matching
        (`scroll_shift`), and if that fails too it re-anchors on what is on screen and visits it again. It
        stops when a scroll no longer moves the grid."""
        f = await self.frame()
        tiles = find_tiles(Frame(f))
        if not tiles:
            raise Failed("no grid of tiles on screen")
        gx, gy = min(t.box[0] for t in tiles), min(t.box[1] for t in tiles)
        gw = max(t.box[0] + t.box[2] for t in tiles) - gx
        gh = max(t.box[1] + t.box[3] for t in tiles) - gy
        grid, at = (gx, gy, gw, gh), (gx + gw / 2, gy + gh / 2)
        cols = sorted({t.box[0] + t.box[2] / 2 for t in tiles})
        tiles_at = lambda frame: find_tiles(Frame(frame), cols)
        await self.wheel(*at, -max_rows)
        await self.still(grid, hold=0.08)
        f = await self.frame()
        done: list[tuple[float, float]] = []
        trace: list[list] = []  # every visit at its position down the list, written out for checking gaps
        offset, px_per_notch, visits = 0.0, 40.0, 0
        final = False  # the list's end is reached: the bottom row is clear of overlays now, visit it too
        while True:
            tiles = sorted(tiles_at(f), key=lambda t: (t.box[1], t.box[0]))
            size = tiles[0].box[2] if tiles else gw / 4
            bottom = max((t.box[1] for t in tiles), default=0)
            for t in tiles:
                cx, cy = t.box[0] + t.box[2] / 2, t.box[1] + t.box[3] / 2 + offset
                if any(abs(cx - x) < size / 3 and abs(cy - y) < size / 3 for x, y in done):
                    continue
                if t.box[1] == bottom and not final:
                    # Overlays (filter and sort pills, toggles) cover parts of the bottom row, and a tap there
                    # can land on the wrong thing; the row comes up with the next scroll, or at the end.
                    continue
                if t.state == "selected":
                    done.append((cx, cy))
                    if on_selected:
                        await on_selected(t)
                    continue
                await visit(t)
                visits += 1
                done.append((cx, cy))
                trace.append([round(cx), round(cy), t.state])
            await self.still(grid, hold=0.05, timeout=0.5)  # the last tap's selection may still be moving
            before = await self.frame()
            now = tiles_at(before)
            mark = next((t for t in now if t.state == "selected"), None)
            # Bring the selected tile up to the top row that is wholly in view (where the grid began), so
            # its bracket stays whole; a row cut off at the top edge would clip it.
            target = min((t.box[1] for t in now if t.box[1] >= gy - 3), default=gy)
            span = (mark.box[1] - target) if mark and mark.box[1] > target else 1.5 * size
            notches = max(1, round(span / px_per_notch))
            await self.wheel(*at, notches)
            await self.still(grid, hold=0.05, moved_from=before[gy:gy + gh, gx:gx + gw], timeout=1.0)
            f = await self.frame()
            dy = None
            if mark:
                moved = find_selected(f, mark.box[0], mark.box[2], (gy - mark.box[3], mark.box[1] + 4))
                if moved is not None:
                    # The bracket is only good to ~10 px (the tile may still be bouncing); the wheel moves an
                    # exact amount per notch, so a reading near it confirms it, and a short one is the end.
                    seen = mark.box[1] - moved
                    k = round(seen / px_per_notch)  # notches the game took (it can drop some)
                    if 0 <= k <= notches and abs(seen - k * px_per_notch) < 15:
                        dy = round(k * px_per_notch)
                    elif 0 < seen < notches * px_per_notch:
                        dy = seen  # the list's end stopped the scroll part way: the bracket is the only measure
            if dy is None:
                if mark:
                    miss = self.service.cfg.logs / f"sweep-miss-{len(trace)}"
                    miss.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(miss / "before.png"), before)
                    cv2.imwrite(str(miss / "after.png"), f)
                dy = scroll_shift(before, f, grid, expect=notches * px_per_notch)
            if dy == 0 and not final:
                final = True
                continue
            if dy == 0:
                logs = self.service.cfg.logs
                (logs / "sweep-trace.json").write_text(json.dumps(trace))
                cv2.imwrite(str(logs / "sweep-end-before.png"), before)  # the scroll that did not move
                cv2.imwrite(str(logs / "sweep-end-after.png"), f)
                return visits
            if dy is None:
                trace.append(["re-anchor", round(offset)])
                offset, done = 0.0, []
                continue
            offset += dy

    async def checked(self, label: El) -> bool:
        """Whether the checkbox next to `label` is ticked: the game fills a ticked box orange. The box sits
        inside the label's pill, or just left of a bare label."""
        return checkbox_state(await self.frame(), label) is True

    async def set_toggle(self, word: str, on: bool) -> None:
        """Make the checkbox labelled `word` ticked (`on`) or not, tapping only if it is wrong, and confirm."""
        for _ in range(3):
            v = await self.scene(lambda v: bool(v.find(word)), f"「{word}」")
            label = v.find(word)
            if await self.checked(label) == on:
                return
            await self.tap(label, f"{'tick' if on else 'untick'} {word}")
            await asyncio.sleep(0.4)
        raise Failed(f"could not {'tick' if on else 'untick'} 「{word}」")

    # --- building blocks ---

    async def close_dialog(self, v: View) -> bool:
        """Close a dialog with 閉じる, or OK when there is nothing to cancel. False if there is no dialog."""
        d = v.dialog
        if _has_announcement(v):
            close = _announcement_close_button(v)
            if close is None:
                raise Failed("refusing to dismiss unverified お知らせ dialog")
            await self.tap(close, "close 「お知らせ」")
            return True
        if (interrupt_btn := day_reset.interruption(v)) is not None:
            if produce_guard.classify_danger(v).dangerous:
                raise Failed(f"refusing to dismiss dangerous dialog 「{d.text if d else v.name}」")
            await self.tap(interrupt_btn, "return to title (guarded interruption)")
            await asyncio.sleep(4)  # the popup lingers a moment; a re-read would find it again
            return True
        interrupt_kinds = ("dialog", "icon", "button", "text")
        title = v.find("タイトルへ", ("button", "text")) or next(
            (e for e in v.elements if e.kind in ("button", "text")
             and "タイトルへ" in norm(e.text).replace("ヘ", "へ")),
            None,
        )
        if (
            v.find("日付変更", interrupt_kinds)
            or v.find("日付が変わりました", interrupt_kinds)
            or v.find("通信エラー", interrupt_kinds)
            or v.find("データ更新", interrupt_kinds)
            or v.find("デタ更新", interrupt_kinds)
        ):
            if produce_guard.classify_danger(v).dangerous or any(
                "メンテナンス" in norm(e.text) for e in v.elements if e.text
            ):
                raise Failed(f"refusing to dismiss dangerous dialog 「{d.text if d else v.name}」")
            if title:
                # 通信エラー: a login on another device (the user playing elsewhere) or an expired token.
                # データ更新: a server data push requiring a return to the title screen.
                # The daily reset (05:00) interrupts whatever is on screen; the only way on is the title.
                await self.tap(title, "return to title (reset/network/data update)")
                await asyncio.sleep(4)  # the popup lingers a moment; a re-read would find it again
                return True
            if v.find("通信エラー", interrupt_kinds) and (
                retry := v.find("リトライ", ("button", "text")) or v.find("再試行", ("button", "text"))
            ):
                await self.tap(retry, "retry after network error")
                await asyncio.sleep(2)
                return True
        if not d:
            # Overlays without a recognised dialog frame (a card's art, a detail sheet) still close with 閉じる.
            close = road.close_button(v)
            if close:
                await self.tap(close, "close the overlay")
            return bool(close)
        buttons = v.dialog_buttons()
        close = next((b for b in buttons if like(b.text, "閉じる")), None)
        if not close and not any(like(b.text, "キャンセル") for b in buttons):
            close = next((b for b in buttons if norm(b.text).upper() == "OK"), None)
        if not close and like(d.text, "ダウンロード") and not any(like(b.text, "キャンセル") for b in buttons):
            close = next((b for b in buttons if like(b.text, "ダウンロード")), None)
        if not close:  # a confirm left open (リセット確認…): backing out with キャンセル changes nothing
            close = next((b for b in buttons if like(b.text, "キャンセル") or like(b.text, "いいえ")), None)
        if not close:
            raise Failed(f"dialog 「{d.text}」 has no 閉じる, OK or キャンセル")
        if produce_guard.classify_danger(v).dangerous and _reward_received_close_button(v) is None:
            raise Failed(f"refusing to dismiss dangerous dialog 「{d.text}」")
        await self.tap(close, f"close 「{d.text}」")
        return True

    async def round_close(self) -> bool:
        """Whether a round white × button sits at the bottom centre: mostly white, with dark strokes."""
        f = await self.frame()
        h, w = f.shape[:2]
        cx, cy, r = int(0.5 * w), int(0.93 * h), int(0.045 * w)
        g = cv2.cvtColor(f[cy - r:cy + r, cx - r:cx + r], cv2.COLOR_BGR2GRAY)
        inside = np.zeros_like(g)
        cv2.circle(inside, (r, r), int(r * 0.85), 1, -1)
        vals = g[inside > 0]
        return bool((vals > 235).mean() > 0.6 and (vals < 120).mean() > 0.08)

    async def home(self) -> View:
        steps = 0
        waits = 0
        bare = 0
        dialog_waits = 0
        transient_waits = 0
        after_nav_tap = False
        event_pt_taps = 0
        event_pt_waits = 0
        last_name = "?"
        while steps < 24 and waits < 90:  # a fresh launch: title, download check, login bonus, news can take 15+
            v = await self.scene()
            last_name = v.name
            if v.is_home:
                return v
            if _is_waiting_screen(v):
                waits += 1
                dialog_waits = 0
                self.tapped_at = v.ts
                if any("ダウンロード" in norm(e.text) or "セットアップ" in norm(e.text) for e in v.elements):
                    await asyncio.sleep(1.5)
                continue
            if _has_announcement(v):
                await self.close_dialog(v)
                steps += 1
                continue
            if road.main_only(v):
                steps += 1
                dialog_waits = 0
                await road.close_main_only(self, v)
                continue
            if v.dialog and not v.dialog_buttons() and dialog_waits < 4:
                # A dialog fading in/out may briefly lack readable buttons; re-read before failing.
                dialog_waits += 1
                waits += 1
                self.tapped_at = v.ts
                await asyncio.sleep(0.6)
                continue
            dialog_waits = 0
            if skip_confirm := _commu_skip_confirm_button(v):
                steps += 1
                await self.tap(skip_confirm, f"confirm skip on {v.name}")
                continue
            if day_reset.is_title_redirect(v):
                recovered = await day_reset.recover_to_home(self, v)
                if recovered.is_home:
                    return recovered
                steps += 1
                continue
            if _is_scenario_event_pt_summary(v):
                target = await _scenario_event_pt_target(self, v)
                if target:
                    if event_pt_taps >= _EVENT_PT_SUMMARY_MAX_TAPS:
                        raise Failed(
                            f"scenario event Pt summary did not dismiss after {event_pt_taps} taps on {v.name}"
                        )
                    transient_waits = 0
                    event_pt_waits = 0
                    event_pt_taps += 1
                    steps += 1
                    await self.tap(target, f"dismiss scenario event Pt summary on {v.name}")
                else:
                    event_pt_waits += 1
                    if event_pt_waits > _EVENT_PT_SUMMARY_MAX_TAPS:
                        raise Failed(
                            f"scenario event Pt summary has no 次へ button after {event_pt_waits} reads on {v.name}"
                        )
                    waits += 1
                    self.tapped_at = v.ts
                continue
            if finish_btn := _produce_finish_summary_button(v):
                transient_waits = 0
                steps += 1
                await self.tap(finish_btn, f"finish produce summary on {v.name}")
                continue
            if cancel_btn := _follow_confirm_cancel_button(v):
                transient_waits = 0
                steps += 1
                await self.tap(cancel_btn, f"decline rental follow on {v.name}")
                continue
            if await self.close_dialog(v):
                steps += 1
                continue
            if _is_completion_screen(v):
                target = await _completion_target(self, v)
                if target:
                    steps += 1
                    await self.tap(target, f"leave {v.name}")
                else:
                    waits += 1
                    self.tapped_at = v.ts
                continue
            if _is_stage_ranking_result_screen(v):
                target = await _stage_ranking_target(self, v)
                if target:
                    transient_waits = 0
                    steps += 1
                    await self.tap(target, f"leave stage ranking result {v.name}")
                else:
                    waits += 1
                    self.tapped_at = v.ts
                continue
            if return_btn := _stage_clear_return_button(v):
                transient_waits = 0
                steps += 1
                await self.tap(return_btn, f"return to stage list from {v.name}")
                continue
            if _is_ranking_pt_update_screen(v):
                if ok_btn := _ranking_pt_update_ok_button(v):
                    transient_waits = 0
                    steps += 1
                    await self.tap(ok_btn, f"dismiss プロデューサーランキングPt更新 on {v.name}")
                else:
                    waits += 1
                    self.tapped_at = v.ts
                continue
            if _is_achievement_unlock_screen(v):
                if dismiss_el := _achievement_unlock_dismiss_target(v):
                    transient_waits = 0
                    steps += 1
                    await self.tap(dismiss_el, f"dismiss achievement/title screen on {v.name}")
                    continue
                if not v.all("button") and transient_waits < 6:
                    # Top achievement/mission toast banner (y < 0.07) while the underlying
                    # post-produce celebration screen (e.g. ランキングPt更新) is still fading in.
                    transient_waits += 1
                    waits += 1
                    self.tapped_at = v.ts
                    await asyncio.sleep(0.8)
                    continue
            if start := next(
                (e for e in v.elements
                 if any(w in norm(e.text).upper() for w in ("タップしてスタート", "TAPTOSTART", "タップでスタート"))),
                None,
            ):
                steps += 1
                await self.tap(start, f"start from {v.name}")
                continue
            if prompt := next(
                (e for e in v.elements
                 if any(w in norm(e.text).upper() for w in ("タップで次へ", "TAPで次へ", "タップして次へ", "TAPTONEXT"))),
                None,
            ):
                steps += 1
                await self.tap(prompt, f"move on from {v.name}")
                continue
            if skip_el := _commu_skip_target(v):
                steps += 1
                await self.tap(skip_el, f"skip commu {v.name}")
                continue
            nav_tab = next((e for e in v.elements if norm(e.text) == norm("ホーム") and e.centre[1] > 0.85), None)
            nav_target = v.find("home", ("icon",)) or nav_tab or v.find("back", ("icon",)) or v.find("close", ("icon",))
            has_login_bonus = any(w in norm(e.text).upper() for e in v.elements for w in ("ログインボーナス", "LOGINBONUS"))
            has_campaign_period = any("開催期間" in norm(e.text) for e in v.elements) and nav_target is None
            if has_login_bonus or has_campaign_period:
                # Login bonus or campaign bonus (e.g. 学マス水曜日): tap safe empty header space above banner.
                steps += 1
                await self.tap(El("icon", (0.4, 0.17, 0.2, 0.04), "empty space"), f"move on from {v.name}")
                continue
            if not any(e.kind != "badge" for e in v.elements):
                # Nothing readable: mid-transition, or home with its UI hidden. Wait once, then tap
                # empty space above the character, which brings the UI back.
                bare += 1
                if bare == 1:
                    waits += 1
                    self.tapped_at = v.ts
                    continue
                steps += 1
                await self.tap(El("icon", (0.45, 0.12, 0.1, 0.06), "empty space"), "show the hidden UI")
                continue
            # A notice sheet the dialog read misses (「使用期限確認」: an item about to expire): キャンセル leaves it
            if (
                not produce_guard.classify_danger(v).dangerous
                and (c := v.find("キャンセル", ("button",)))
                and any("確認" in norm(e.text) for e in v.elements)
            ):
                steps += 1
                await self.tap(c, f"close {v.name}")
                continue
            # The bottom-bar tabs (コミュ, アイドル, コンテスト, ガシャ) have no home icon: tap the ホーム tab.
            target = nav_target
            if not target and await self.round_close():
                # An overlay (the event list) closed by a round × at the bottom centre.
                target = El("icon", (0.455, 0.905, 0.09, 0.05), "×")
            elif not target and (menu := v.find("menu", ("icon",))) and not _is_partial_home_chrome(v):
                # Event screens restyle the nav pill (white on colour) and the home icon goes unmatched;
                # derive the home button anchor-relatively from the detected menu icon.
                target = El("icon", nav_home_from_menu(menu).box, "home (by position)")
            if not target:
                if transient_waits < _HOME_TRANSIENT_MAX_WAITS and _is_transient_home_transition(
                    v, after_nav_tap=after_nav_tap
                ):
                    transient_waits += 1
                    waits += 1
                    self.tapped_at = v.ts
                    await asyncio.sleep(_HOME_TRANSIENT_WAIT_S)
                    continue
                raise Failed(f"no way home from {v.name}")
            transient_waits = 0
            after_nav_tap = True
            steps += 1
            await self.tap(target, f"leave {v.name}")
        raise Failed(f"could not reach home ({steps} steps, {waits} waits; saw {last_name})")

    async def open_from_home(self, key: str, word: str, title: str) -> View:
        v = await self.home()
        h = Home.read(v)
        label = h.labels.get(key)
        if not label:
            raise Failed(f"no 「{word}」 on home")
        await self.tap(label, f"open {word}")
        return await self.scene(lambda v: like(v.title, title) or bool(v.dialog), f"the {title} screen")

    async def claim_all(self, where: str) -> int:
        """Claim everything on the current sub-screen: primary claim buttons, then tabs with badges."""
        claims = 0
        tried: set[str] = set()
        for _ in range(12):
            v = await self.scene()
            if await self.close_dialog(v):
                continue
            button = next((e for e in sorted(v.all("button"), key=lambda e: not like(e.text, "一括"))
                           if e.state == "primary" and any(like(e.text, w) for w in CLAIM_WORDS)
                           and f"b:{e.text}" not in tried), None)
            if button:
                tried.add(f"b:{button.text}")
                await self.tap(button, f"claim on {where}")
                claims += 1
                continue
            tab = next((b for b in v.all("badge") if f"t:{b.box[0]:.2f}" not in tried and any(
                e.near(b, 0.12) and any(like(e.text, t) for t in TABS) for e in v.elements)), None)
            if tab:
                tried.add(f"t:{tab.box[0]:.2f}")
                bx, by = tab.centre
                # The dot sits on the tab's top-right corner: tap just below and left of it.
                await self.tap(El("badge", tab.box, "tab"), "tab with a badge", (bx - 0.02, by + 0.015))
                tried = {t for t in tried if t.startswith("t:")}  # a new tab has its own claim button
                continue
            break
        return claims


# --- procedures ---

async def go_home(r: Run) -> str:
    await r.home()
    return "home"


async def collect_fee(r: Run) -> str:
    if Home.read(await r.home()).fee == 0:
        return "活動費 is empty"  # the game ignores the tap at 0%
    v = await r.open_from_home("fee", "活動費", "活動費")
    d = v.dialog
    if not d or not like(d.text, "活動費"):
        raise Failed(f"expected the 活動費 dialog, saw {v.name}")
    amount = None
    if unit := v.find("マニー", ("text", "button")):
        # OCR often splits "419 マニー" into two lines: take the number just left of the unit.
        same_row = [e for e in v.elements if abs(e.centre[1] - unit.centre[1]) < 0.02 and e.box[0] < unit.box[0]]
        digits = [m.group(0) for e in sorted(same_row, key=lambda e: -e.box[0])
                  if (m := re.fullmatch(r"[\d,]+", norm(e.text)))]
        inline = re.search(r"([\d,]+)マニー", norm(unit.text))
        amount = inline.group(1) if inline else (digits[0] if digits else None)
    await r.close_dialog(v)
    await r.home()
    return f"collected {amount} マニー" if amount else "collected"


async def claim_missions(r: Run) -> str:
    await r.open_from_home("missions", "ミッション", "ミッション")
    n = await r.claim_all("ミッション")
    await r.home()
    return f"{n} claim taps" if n else "nothing to claim"


async def claim_presents(r: Run) -> str:
    await r.open_from_home("presents", "プレゼント", "プレゼント")
    n = await r.claim_all("プレゼント")
    await r.home()
    return f"{n} claim taps" if n else "nothing to claim"


async def tap_button(r: Run, word: str, why: str) -> None:
    v = await r.scene(lambda v: bool(v.find(word, ("button",))), f"「{word}」")
    await r.tap(v.find(word, ("button",)), why)


async def collect_work(r: Run) -> str:
    """Collect finished お仕事 and send every free slot out again (docs/architecture.md, お仕事).

    Opening the screen shows one お仕事完了 dialog per finished job, each closed with 完了 and followed
    by a short idol scene. Then each empty slot (お仕事を選択 over a +) is filled with what the game
    preselects: the idol used last and the shortest duration. 中止 and 短縮 are never tapped."""
    await r.open_from_home("work", "お仕事", "お仕事")
    collected = started = 0
    exact = lambda v, word, kinds=("button", "text"): next(
        (e for e in v.elements if e.kind in kinds and norm(e.text) == norm(word)), None)
    for _ in range(10):
        # Exact readings: the お仕事 header alone would pass for お仕事中 under OCR tolerance.
        v = await r.scene(lambda v: any(exact(v, w) for w in ("完了", "お仕事を選択", "お仕事中")),
                          "the お仕事 slots")
        if (done := exact(v, "完了", ("button",))) and done.state == "primary":
            await r.tap(done, "collect the finished お仕事")
            collected += 1
            continue
        if v.dialog and like(v.dialog.text, "お仕事完了"):
            r.tapped_at = v.ts  # its 完了 button is still fading in: read again
            continue
        if await r.close_dialog(v):
            continue
        slot = exact(v, "お仕事を選択")
        if not slot:
            break
        x, y = slot.centre
        await r.tap(slot, "fill the empty slot", (x, y + 0.052))  # the + under the words
        await tap_button(r, "選択する", "keep the preselected idol")
        await tap_button(r, "決定する", "keep the preselected duration")
        await tap_button(r, "開始する", "start the お仕事")
        started += 1
    await r.home()
    if not collected and not started:
        return "nothing finished, no free slot"
    return f"{collected} collected, {started} started"


async def daily(r: Run) -> str:
    out = []
    for proc in (collect_fee, claim_presents, claim_missions, collect_work):
        await r.step(f"— {proc.__name__.replace('_', ' ')}")
        out.append(await proc(r))
    return "; ".join(out)


PROCEDURES = [
    Procedure("daily", "All daily chores", daily),
    Procedure("fee", "Collect 活動費", collect_fee),
    Procedure("presents", "Claim プレゼント", claim_presents),
    Procedure("missions", "Claim ミッション", claim_missions),
    Procedure("work", "Collect お仕事", collect_work),
    Procedure("home", "Go home", go_home),
    *zukan.procedures(Procedure),
    *contest.procedures(Procedure, Param),
    *road.procedures(Procedure, Param),
    *memories.procedures(Procedure, Param),
    *produce.procedures(Procedure, Param),
    *inventory.procedures(Procedure, Param),
    *friends.procedures(Procedure, Param),
    *ap_drink.procedures(Procedure, Param),
]


def _resolve_args(proc: Procedure, args: dict | None) -> dict[str, str]:
    given = args or {}
    if not proc.params:
        return {str(k): str(v) for k, v in given.items()}
    out: dict[str, str] = {}
    for prm in proc.params:
        # Preserve absence for resume and invalid values for the controller's
        # fail-closed preflight, including when a queued run is resolved twice.
        if proc.id == "produce-play" and prm.name == "mode":
            if prm.name in given:
                out[prm.name] = str(given[prm.name])
            continue
        value = str(given.get(prm.name, prm.default))
        out[prm.name] = value if not prm.choices or value in prm.choices else prm.default
    return out


class Actions:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ws: websockets.ClientConnection | None = None
        self.view: View | None = None
        self.scene_raw: dict = {}  # the latest scene as sent (tile names, scores), for procedures that need it
        self.scene_event = asyncio.Event()
        self._read_pending = False
        self.hints: dict[str, str] = {}
        self.current: Run | None = None
        self.game: dict = {}  # the game host's latest game status: state, pid
        self.task: asyncio.Task | None = None
        self.queue: collections.deque[dict] = collections.deque()
        self._queue_ids = itertools.count(1)
        self._grabber: Grabber | None = None
        self.region: Region | None = None
        self.reader = Reader()  # OCR for procedures that read their own frames

    @property
    def grabber(self) -> Grabber:
        if self._grabber is None:
            self._grabber = Grabber(self.cfg)
            if self.region is not None:
                self._grabber.set_region(self.region)
        if self._grabber.region is None:
            if self.region is not None:
                self._grabber.set_region(self.region)
            else:
                self._grabber.refresh_region()
        return self._grabber

    async def run(self) -> None:
        while True:
            try:
                async with websockets.connect(
                    f"{self.cfg.bus_url}?role=actions",
                    compression=None,
                    max_size=None,
                    ping_interval=BUS_PING_INTERVAL,
                    ping_timeout=BUS_PING_TIMEOUT,
                ) as ws:
                    self.ws = ws
                    log.info("connected to gateway")
                    await self.publish_catalogue()
                    await self.publish_queue()
                    if self.current is not None and self._is_busy():
                        await self.publish_run(self.current)
                        if self._read_pending:
                            await self.request_read()
                    async for raw in ws:
                        if isinstance(raw, str):
                            await self._on(json.loads(raw))
            except (OSError, websockets.WebSocketException) as e:
                log.warning("bus: %s", e)
            self.ws = None
            await asyncio.sleep(1)

    async def send(self, text: str) -> bool:
        ws = self.ws
        if ws is None:
            return False
        try:
            await ws.send(text)
            return True
        except (OSError, websockets.WebSocketException) as e:
            log.warning("bus send failed: %s", e)
            if self.ws is ws:
                self.ws = None
            return False

    async def request_read(self, *, settled_locally: bool = False) -> bool:
        recorder = getattr(self.current, "produce_evidence", None)
        request = recorder.request() if recorder else None
        payload: dict[str, object] = {}
        if request:
            payload["produce_evidence"] = request
        if settled_locally:
            payload["settled_locally"] = True
        sent = await self.send(envelope("perceive", payload))
        self._read_pending = not sent
        return sent

    def catalogue(self) -> list[dict]:
        """The procedures as the console lists them. Each param's `options` are read from the data dir now,
        so the list follows the latest scrape (road-scout rewrites the idol list)."""
        cache: dict = {}

        def options(a: Param) -> list[str]:
            if a.options is None:
                return []
            if a.options not in cache:
                try:
                    cache[a.options] = list(a.options(self.cfg.data))
                except Exception:
                    log.exception("options for %s", a.name)
                    cache[a.options] = []
            return cache[a.options]

        return [{"id": p.id, "label": p.label, "hint": self.hints.get(p.id),
                 "params": [{"name": a.name, "label": a.label, "default": a.default, "choices": list(a.choices),
                             "options": options(a), "many": a.many} for a in p.params]} for p in PROCEDURES]

    def queue_snapshot(self) -> dict:
        return {"items": list(self.queue)}

    async def publish_catalogue(self) -> None:
        await self.send(envelope("actions", {"procedures": self.catalogue()}))

    async def publish_run(self, r: Run) -> None:
        await self.send(envelope("action-run", r.report()))

    async def publish_queue(self) -> None:
        await self.send(envelope("action-queue", self.queue_snapshot()))

    def _is_busy(self) -> bool:
        return self.task is not None and not self.task.done()

    async def _start_proc(self, proc: Procedure, args: dict | None = None) -> Run:
        self.current = Run(self, proc, args)
        if self.game.get("state") != "running":
            self.current.state = "failed"
            await self.current.step(f"the game is {self.game.get('state', 'not running')}", "error")
            return self.current
        self.task = asyncio.create_task(self._execute(self.current))
        return self.current

    async def queue_add(self, proc_id: str, args: dict | None = None) -> dict | None:
        """Enqueue a procedure if a run is active, or start it immediately when idle."""
        proc = next((x for x in PROCEDURES if x.id == proc_id), None)
        if proc is None:
            log.warning("queue_add: unknown procedure %r", proc_id)
            return None
        if self._is_busy():
            item = {
                "id": f"q{next(self._queue_ids)}",
                "proc": proc.id,
                "label": proc.label,
                "args": _resolve_args(proc, args),
                "queued_at": time.time(),
            }
            self.queue.append(item)
            await self.publish_queue()
            return item
        await self._start_proc(proc, args)
        await self.publish_queue()
        return None

    async def queue_remove(self, item_id: str) -> bool:
        """Remove a pending item from the queue by id without affecting any active run."""
        target = str(item_id)
        for item in list(self.queue):
            if str(item["id"]) == target:
                self.queue.remove(item)
                await self.publish_queue()
                return True
        return False

    async def queue_clear(self) -> int:
        """Clear all pending queued items without killing the active run."""
        n = len(self.queue)
        if n:
            self.queue.clear()
            await self.publish_queue()
        return n

    async def _on(self, env: dict) -> None:
        topic, p = env.get("topic"), env.get("payload") or {}
        if topic == "status":
            self.game = p.get("game") or {}
            if "capture" in p:
                self.region = region_from_status(p)
                if self._grabber is not None:
                    self._grabber.apply_status(p)
            r = self.current
            if r and self._is_busy() and (
                    self.game.get("state") != "running" or self.game.get("pid") != r.pid):
                r.abort = f"the game {self.game.get('state', 'stopped')} during the run"
                self.task.cancel()
        elif topic == "scene":
            self._read_pending = False
            self.view = View.parse(p)
            self.scene_raw = p
            self.scene_event.set()
            if self.view.is_home:
                hints = Home.read(self.view).hints()
                if hints != self.hints:
                    self.hints = hints
                    await self.publish_catalogue()
        elif topic == "action":
            if p.get("cancel"):
                if p.get("clear_queue"):
                    await self.queue_clear()
                if self._is_busy():
                    self.task.cancel()
            elif "queue_add" in p:
                qa = p.get("queue_add")
                if isinstance(qa, dict):
                    proc_id = qa.get("proc") or qa.get("run")
                    args = qa.get("args")
                elif isinstance(qa, str):
                    proc_id = qa
                    args = p.get("args")
                else:
                    proc_id = p.get("proc") or p.get("run")
                    args = p.get("args")
                if isinstance(proc_id, str):
                    await self.queue_add(proc_id, args if isinstance(args, dict) else None)
            elif "queue_remove" in p:
                item_id = p.get("queue_remove")
                if item_id is not None:
                    await self.queue_remove(str(item_id))
            elif p.get("queue_clear"):
                await self.queue_clear()
            elif proc := next((x for x in PROCEDURES if x.id == p.get("run")), None):
                if self._is_busy():
                    return
                await self._start_proc(proc, p.get("args"))

    async def _execute(self, r: Run) -> None:
        await r.step(f"start {r.proc.label}" + "".join(f", {k}={v}" for k, v in r.args.items()))
        try:
            result = await r.proc.run(r)
            r.state = "done"
            await r.step(result, "done")
        except (Failed, produce_guard.GuardBlocked) as e:
            r.state = "failed"
            await r.step(str(e), "error")
        except asyncio.CancelledError:
            r.state = "failed" if r.abort else "cancelled"
            await r.step(r.abort or "cancelled", "error")
        except Exception as e:
            log.exception("run %d crashed", r.id)
            r.state = "failed"
            await r.step(f"crashed: {e}", "error")
        finally:
            if recorder := getattr(r, "produce_evidence", None):
                r.produce_evidence = None
                await asyncio.to_thread(recorder.close)
        feed = getattr(r, "road_feed", None)
        if feed is not None and feed.active:  # a battle cut off mid-way: the console's live view ends too
            await feed.emit(feed.end, None, result=r.state)
        await self.publish_catalogue()
        if self.queue and not r.abort and self.game.get("state") == "running":
            while self.queue:
                nxt = self.queue.popleft()
                proc = next((x for x in PROCEDURES if x.id == nxt["proc"]), None)
                await self.publish_queue()
                if proc is not None:
                    await self._start_proc(proc, nxt["args"])
                    break


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("Produce evidence mode=%s schema=1", evidence_mode())
    asyncio.run(Actions(Config()).run())
