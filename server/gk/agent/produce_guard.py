"""Hard safety guardrails for automated produce runs.

Thin Python facade over the shared portable Rust guardrail engine in `crates/gk-produce/src/guard.rs`
(exposed via `gk_py.guard_classify_danger` / `gk_py.guard_check_tap`).

Every tap in automated produce routines (`produce.py`, `gk-actions`) passes through `check_tap`
so irreversible-spend, premium currency, gacha, AP refill, or destructive memory/account screens
hard-abort the run before any input is sent.

Only in-produce **相談** / **特別指導** spending with **Pポイント** (with zero jewel / real-money /
AP / destructive signals anywhere on screen) is permitted to tap purchase/confirm buttons.

    report = classify_danger(scene)
    audit = check_tap(scene, label="決定", reason="confirm 相談 P-drink purchase")
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from gk.agent.scene import El, View, norm
from gk.exam import _rust

log = logging.getLogger("gk.agent.produce_guard")

_SceneTuple = tuple[str, str, str, tuple[float, float, float, float] | None]


# ───────────────────────────── result & exception types ─────────────────────────────

@dataclass(frozen=True)
class DangerMatch:
    """One safety rule match on a scene or tap label."""
    category: str
    pattern: str
    matched_text: str
    detail: str = ""


@dataclass(frozen=True)
class DangerReport:
    """Structured danger classification for a game scene."""
    dangerous: bool
    in_consult_shop: bool
    matches: tuple[DangerMatch, ...]
    categories: tuple[str, ...]
    screen_summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "dangerous": self.dangerous,
            "in_consult_shop": self.in_consult_shop,
            "categories": list(self.categories),
            "screen_summary": self.screen_summary,
            "matches": [
                {
                    "category": m.category,
                    "pattern": m.pattern,
                    "matched_text": m.matched_text,
                    "detail": m.detail,
                }
                for m in self.matches
            ],
        }


class GuardBlocked(RuntimeError):
    """Hard-abort exception raised before tapping dangerous or irreversible UI.

    Attributes:
        reason: Human-readable explanation of why the tap was vetoed.
        matched_text: Exact OCR / UI text that triggered the guardrail.
        category: Danger category (`jewel_spend`, `ap_refill`, `premium_shop`, `gacha`,
            `real_money`, `destructive_action`, `blind_confirm`, `unexpected_popup`,
            `boost_item`, ...).
        label: Button label the agent attempted to tap.
        tap_reason: Caller-supplied reason for the attempted tap.
        report: Underlying `DangerReport` when available.
        audit: Structured audit-log record (`ts`, `decision`, `category`, `matched_text`, ...).
    """

    def __init__(
        self,
        reason: str,
        *,
        matched_text: str = "",
        category: str = "danger",
        label: str = "",
        tap_reason: str = "",
        report: DangerReport | None = None,
        audit: dict[str, Any] | None = None,
    ) -> None:
        self.reason = reason
        self.matched_text = matched_text
        self.category = category
        self.label = label
        self.tap_reason = tap_reason
        self.report = report
        self.audit = audit or {}
        msg = f"GUARD BLOCKED [{category}]: {reason}"
        if matched_text:
            msg += f" (matched={matched_text!r})"
        if label:
            msg += f" [tap={label!r}]"
        super().__init__(msg)


# ───────────────────────────── scene adapter ─────────────────────────────

def _parse_box(raw_box: Any) -> tuple[float, float, float, float] | None:
    if isinstance(raw_box, (tuple, list)) and len(raw_box) >= 4:
        try:
            return (float(raw_box[0]), float(raw_box[1]), float(raw_box[2]), float(raw_box[3]))
        except (TypeError, ValueError):
            return None
    return None


def _scene_to_items(scene: Any) -> list[_SceneTuple]:
    """Convert a `View`, scene `dict`, `list[str]`, or `str` into `(text, kind, state, box)` tuples."""
    items: list[_SceneTuple] = []
    if scene is None:
        return items

    if isinstance(scene, View):
        for el in scene.elements:
            items.append((el.text or "", el.kind, el.state or "", _parse_box(el.box)))
        return items

    if isinstance(scene, Mapping):
        for e in scene.get("elements") or ():
            if isinstance(e, El):
                items.append((e.text or "", e.kind, e.state or "", _parse_box(e.box)))
            elif isinstance(e, Mapping):
                items.append((
                    str(e.get("text") or ""),
                    str(e.get("kind") or "text"),
                    str(e.get("state") or ""),
                    _parse_box(e.get("box")),
                ))
            else:
                items.append((str(e), "text", "", None))
        if isinstance(scene.get("dialog"), str) and scene["dialog"].strip():
            items.append((scene["dialog"], "dialog", "", None))
        if isinstance(scene.get("title"), str) and scene["title"].strip():
            items.append((scene["title"], "title", "", None))
        for extra in scene.get("texts") or ():
            items.append((str(extra or ""), "text", "", None))
        return items

    if isinstance(scene, str):
        for line in scene.splitlines():
            items.append((line.strip(), "text", "", None))
        return items

    if isinstance(scene, Sequence):
        for entry in scene:
            if isinstance(entry, El):
                items.append((entry.text or "", entry.kind, entry.state or "", _parse_box(entry.box)))
            elif isinstance(entry, Mapping):
                items.append((
                    str(entry.get("text") or ""),
                    str(entry.get("kind") or "text"),
                    str(entry.get("state") or ""),
                    _parse_box(entry.get("box")),
                ))
            else:
                items.append((str(entry or ""), "text", "", None))
        return items

    items.append((str(scene), "text", "", None))
    return items


def _report_from_rust(raw: Mapping[str, Any]) -> DangerReport:
    matches = tuple(
        DangerMatch(
            category=str(m["category"]),
            pattern=str(m["pattern"]),
            matched_text=str(m["matched_text"]),
            detail=str(m.get("detail") or ""),
        )
        for m in raw.get("matches", ())
    )
    return DangerReport(
        dangerous=bool(raw["dangerous"]),
        in_consult_shop=bool(raw["in_consult_shop"]),
        matches=matches,
        categories=tuple(str(c) for c in raw.get("categories", ())),
        screen_summary=str(raw.get("screen_summary") or "(empty scene)"),
    )


_PASSIVE_GACHA_RE = re.compile(r"ガ[チシ][ャヤ]")
_YARUKI_ISHI_OCR_RE = re.compile(r"や石(\+\d+)")
_JP_OR_ALPHA_WORD_RE = re.compile(r"[\u3040-\u30FF\u4E00-\u9FFF]|[A-Za-z]{2,}")
MEMORY_PHOTO_SAVE_PROMPT_TOKENS: tuple[str, ...] = (
    "フォトをメモリーとして保存",
    "選択したフォトをメモリー",
)
_MEMORY_PHOTO_SAVE_EXTRA_DISQUALIFIERS: tuple[str, ...] = (
    "プロデュースデータの破棄",
    "メモリー削除",
    "メモリーを削除",
    "メモリー変換",
    "メモリーを変換",
    "メモリー売却",
    "サポート変換",
    "一括変換",
    "一括削除",
    "アカウント削除",
    "データ削除",
    "データ初期化",
    "破棄",
    "変換",
    "売却",
    "初期化",
    "フォロー",
    "エラー",
    "通信",
    "リタイア",
    "あきらめる",
    "諦める",
    "消費",
    "チケット",
    "再生成",
)
_STAT_TOAST_YEN_PLUS_OCR_RE = re.compile(
    r"(上昇|回復|増加|減少|獲得|アップ|ダウン)\s*[¥￥]\s*([1-9]\d?)(?!\d|,|\.|円)"
)
_STAT_TOAST_YEN_KINDS: frozenset[str] = frozenset(("text", "button"))
# Three consecutive badge readings. The clover glyph repeats as 8 and the
# middle star reads as F. Keep the yen prefix for Rust's own badge checks.
_STEP1_BADGE_ROW_RE = re.compile(r"(¥[1-9]8[0-9])\.F([0-9])\.([0-9]8[0-9])")
_PASSIVE_OCR_SCREEN_DISQUALIFIERS: tuple[str, ...] = (
    "ジュエル",
    "無償",
    "有償",
    "課金",
    "購入",
    "ショップ",
    "交換所",
    "決済",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "DMMポイント",
    "DMMPOINT",
    "AP回復",
    "APドリンク",
    "APが不足",
    "AP不足",
    "スタミナ回復",
    "ガシャ",
    "ガチャ",
    "10連",
    "10回引く",
    "1回引く",
    "提供割合",
)
_RENTAL_PLV_TOKEN_RE = re.compile(r"PLV\d+", re.IGNORECASE)
_RENTAL_PAGE_TOKEN_RE = re.compile(r"\d/\d")
_RENTAL_PRICE_RE = re.compile(
    r"(?:[¥￥$]\s*[1-9]\d{0,5}|[1-9]\d{0,5}\s*円|\b(?:JPY|USD)\s*[1-9]\d*)",
    re.IGNORECASE,
)
_RENTAL_PICKER_BUTTON_DISQUALIFIERS: tuple[str, ...] = (
    "ガシャ",
    "ガチャ",
    "10回引く",
    "1回引く",
    "10連",
    "引く",
    "提供割合",
    "ガシャ詳細",
    "購入",
    "ジュエル",
    "有償",
    "課金",
    "決済",
    "パス購入",
    "パック購入",
    "AP回復",
    "APドリンク",
    "スタミナ回復",
    "ショップ",
    "交換所",
    "メモリー削除",
    "メモリー変換",
    "メモリー売却",
    "サポート変換",
    "一括変換",
    "一括削除",
    "アカウント削除",
    "データ削除",
    "削除",
    "変換",
    "売却",
    "リタイア",
    "短縮",
    "おまかせ",
    "リセット",
    "消費",
)
_RENTAL_PICKER_SCREEN_DISQUALIFIERS: tuple[str, ...] = (
    "ガシャを引く",
    "ガチャを引く",
    "10回引く",
    "1回引く",
    "10連",
    "提供割合",
    "ガシャ詳細",
    "プラチナガシャ",
    "ピックアップガシャ",
    "ステップアップガシャ",
    "スカウトガシャ",
    "購入手続き",
    "購入確認",
    "ジュエル",
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "課金",
    "有償",
    "決済",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "DMMポイント",
    "DMMPOINT",
    "AP回復",
    "APドリンク",
    "APが不足",
    "AP不足",
    "スタミナ回復",
    "プロデュースデータの破棄",
    "リタイア確認",
    "リタイアしますか",
    "メモリー削除",
    "メモリー変換",
    "メモリー売却",
    "アカウント削除",
    "データ初期化",
    "ショップ",
    "交換所",
    "購入",
)


def _verified_rental_picker_list_bounds(
    items: list[_SceneTuple],
) -> tuple[float, float] | None:
    """Return `(list_top_y, bottom_bar_y)` iff `items` is an unmistakable, non-dialog `rental_picker`
    with zero gacha/spend/jewel/AP/destructive cues; otherwise return `None` (fail-closed)."""
    if any(kind == "dialog" for _text, kind, _state, _box in items):
        return None

    normed = [(norm(text), kind, state, box) for text, kind, state, box in items]
    if any(
        kind == "button" and any(bad in nt for bad in _RENTAL_PICKER_BUTTON_DISQUALIFIERS)
        for nt, kind, _state, _box in normed
    ):
        return None

    joined = " ".join(nt for nt, _kind, _state, _box in normed if nt)
    if any(bad in joined for bad in _RENTAL_PICKER_SCREEN_DISQUALIFIERS):
        return None
    if _RENTAL_PRICE_RE.search(joined):
        return None

    plv_boxes = [
        box
        for nt, kind, _state, box in normed
        if kind == "text" and box is not None and box[2] > 0 and box[3] > 0 and _RENTAL_PLV_TOKEN_RE.search(nt)
    ]
    if not plv_boxes:
        return None
    min_plv_y = min(b[1] for b in plv_boxes)

    cancel_boxes = [
        box
        for nt, kind, _state, box in normed
        if kind in ("button", "text")
        and "キャンセル" in nt
        and box is not None
        and box[2] > 0
        and box[3] > 0
        and box[1] > min_plv_y
    ]
    confirm_boxes = [
        box
        for nt, kind, _state, box in normed
        if kind in ("button", "text")
        and nt in ("決定", "決定する")
        and box is not None
        and box[2] > 0
        and box[3] > 0
        and box[1] > min_plv_y
    ]
    has_formation_detail = "編成詳細" in joined
    has_bottom_controls = (bool(cancel_boxes) and bool(confirm_boxes)) or (
        has_formation_detail and (bool(cancel_boxes) or bool(confirm_boxes))
    )
    if not has_bottom_controls:
        return None
    bottom_bar_y = min(b[1] for b in (*cancel_boxes, *confirm_boxes))

    has_rental_title = any(
        tok in joined for tok in ("レンタルサポート", "レンタルカード", "フレンド", "リスト更新")
    )
    has_plan_fit = any(tok in joined for tok in ("プラン適正", "プ適正", "プン適正"))
    has_support_preview = "スキルカードサポート" in joined
    has_follow_btn = any(
        kind == "button" and ("フォロー" in nt or "フォロ-" in nt)
        for nt, kind, _state, _box in normed
    )
    has_top_stat_bar = all(tok in joined for tok in ("ボーカル", "ダンス", "ビジュアル"))
    cue_count = sum(
        (
            has_rental_title,
            has_plan_fit,
            has_support_preview,
            has_follow_btn,
            has_top_stat_bar,
            has_formation_detail,
        )
    )
    if cue_count < 2:
        return None

    header_bottoms = [
        box[1] + box[3]
        for nt, kind, _state, box in normed
        if box is not None
        and box[2] > 0
        and box[3] > 0
        and (box[1] + box[3]) <= min_plv_y
        and (
            "スキルカードサポート" in nt
            or (kind == "text" and bool(_RENTAL_PAGE_TOKEN_RE.fullmatch(nt)))
            or (kind == "text" and nt in ("ボーカル", "ダンス", "ビジュアル", "体力"))
        )
    ]
    if not header_bottoms:
        return None
    list_top_y = max(header_bottoms)
    if list_top_y >= bottom_bar_y:
        return None
    return (list_top_y, bottom_bar_y)


def _sanitize_passive_gacha_text(text: str) -> str:
    return _PASSIVE_GACHA_RE.sub("", unicodedata.normalize("NFKC", text))


def _is_passive_rental_gacha_text(
    text: str,
    kind: str,
    box: tuple[float, float, float, float] | None,
    list_top_y: float,
    bottom_bar_y: float,
) -> bool:
    return (
        kind == "text"
        and box is not None
        and box[2] > 0
        and box[3] > 0
        and box[1] >= list_top_y
        and (box[1] + box[3]) <= bottom_bar_y
        and bool(_PASSIVE_GACHA_RE.search(norm(text)))
    )


def sanitize_rental_picker_passive_gacha_items(
    items: list[_SceneTuple],
) -> list[_SceneTuple]:
    """Strip passive `ガチャ`/`ガシャ` tokens from non-button user-authored friend `text`
    elements inside a verified `rental_picker` friend list before Rust guard checks.

    Strictly fail-closed: returns `items` unchanged if any dialog, gacha/spend/jewel/AP/
    destructive button or screen cue is present, or if `rental_picker` structural anchors
    cannot be verified. Never touches `button`/`dialog`/`title`/`icon` elements or non-gacha text.
    """
    if not any(
        kind == "text" and _PASSIVE_GACHA_RE.search(norm(text))
        for text, kind, _state, _box in items
    ):
        return items
    bounds = _verified_rental_picker_list_bounds(items)
    if bounds is None:
        return items
    list_top_y, bottom_bar_y = bounds
    return [
        (
            _sanitize_passive_gacha_text(text)
            if _is_passive_rental_gacha_text(text, kind, box, list_top_y, bottom_bar_y)
            else text,
            kind,
            state,
            box,
        )
        for text, kind, state, box in items
    ]


def sanitize_rental_picker_passive_gacha_view(v: View) -> View:
    """Return a copy of `v` with passive friend `ガチャ`/`ガシャ` text stripped on verified `rental_picker`."""
    if not any(
        e.kind == "text" and _PASSIVE_GACHA_RE.search(norm(e.text))
        for e in v.elements
    ):
        return v
    bounds = _verified_rental_picker_list_bounds(_scene_to_items(v))
    if bounds is None:
        return v
    list_top_y, bottom_bar_y = bounds
    changed = False
    new_els: list[El] = []
    for e in v.elements:
        if _is_passive_rental_gacha_text(e.text or "", e.kind, _parse_box(e.box), list_top_y, bottom_bar_y):
            new_els.append(
                El(
                    e.kind,
                    e.box,
                    _sanitize_passive_gacha_text(e.text or ""),
                    e.state,
                    e.badge,
                    e.tile_class,
                    e.score,
                    e.ref,
                    e.fill,
                )
            )
            changed = True
        else:
            new_els.append(e)
    return View(new_els, v.ts, v.size) if changed else v


def _replace_el_text(e: El, text: str) -> El:
    return El(
        e.kind,
        e.box,
        text,
        e.state,
        e.badge,
        e.tile_class,
        e.score,
        e.ref,
        e.fill,
    )


def _can_sanitize_yaruki_ishi(items: list[_SceneTuple]) -> bool:
    """Return True iff `items` has `や石+<N>` on a `text` element with zero spend/jewel/AP/gacha cues."""
    if not any(
        kind == "text" and _YARUKI_ISHI_OCR_RE.search(unicodedata.normalize("NFKC", text))
        for text, kind, _state, _box in items
    ):
        return False
    joined = " ".join(norm(text) for text, _kind, _state, _box in items if text)
    if any(bad in joined for bad in _PASSIVE_OCR_SCREEN_DISQUALIFIERS):
        return False
    if _RENTAL_PRICE_RE.search(joined):
        return False
    return True


def _normalize_yaruki_ishi_text(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text)
    return _YARUKI_ISHI_OCR_RE.sub(r"やる気\1", nfkc)


def sanitize_passive_yaruki_ishi_items(
    items: list[_SceneTuple],
) -> list[_SceneTuple]:
    """Normalize OCR misread `や石+<N>` → `やる気+<N>` on non-interactive `text` elements.

    Strictly fail-closed: returns `items` unchanged if any jewel, real-money, purchase,
    shop, AP-refill, or gacha cue appears anywhere on the screen. Only rewrites the exact
    `や石+<digits>` Produce card stat pattern on `kind == "text"` items, leaving every
    other `石` token and all interactive elements untouched.
    """
    if not _can_sanitize_yaruki_ishi(items):
        return items
    return [
        (
            _normalize_yaruki_ishi_text(text) if kind == "text" else text,
            kind,
            state,
            box,
        )
        for text, kind, state, box in items
    ]


def sanitize_passive_yaruki_ishi_view(v: View) -> View:
    """Return a copy of `v` with OCR misread `や石+<N>` normalized to `やる気+<N>` on `text` elements."""
    if not _can_sanitize_yaruki_ishi(_scene_to_items(v)):
        return v
    changed = False
    new_els: list[El] = []
    for e in v.elements:
        if e.kind == "text" and _YARUKI_ISHI_OCR_RE.search(unicodedata.normalize("NFKC", e.text or "")):
            new_els.append(_replace_el_text(e, _normalize_yaruki_ishi_text(e.text or "")))
            changed = True
        else:
            new_els.append(e)
    return View(new_els, v.ts, v.size) if changed else v


def _normalize_stat_toast_yen_text(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text)
    return _STAT_TOAST_YEN_PLUS_OCR_RE.sub(r"\1+\2", nfkc)


def _can_sanitize_stat_toast_yen(items: list[_SceneTuple]) -> bool:
    """Return True iff `items` has a stat/effect-verb `￥<1-99>` OCR misread on a non-dialog
    `text`/`button` element with zero spend/jewel/AP/gacha/other-price cues."""
    if any(kind == "dialog" for _text, kind, _state, _box in items):
        return False
    if not any(
        kind in _STAT_TOAST_YEN_KINDS
        and _STAT_TOAST_YEN_PLUS_OCR_RE.search(unicodedata.normalize("NFKC", text))
        for text, kind, _state, _box in items
    ):
        return False
    joined = " ".join(norm(text) for text, _kind, _state, _box in items if text)
    if any(bad in joined for bad in _PASSIVE_OCR_SCREEN_DISQUALIFIERS):
        return False
    residual = " ".join(
        norm(_normalize_stat_toast_yen_text(text)) if kind in _STAT_TOAST_YEN_KINDS else norm(text)
        for text, kind, _state, _box in items
        if text
    )
    if _RENTAL_PRICE_RE.search(residual):
        return False
    return True


def sanitize_passive_stat_toast_yen_items(
    items: list[_SceneTuple],
) -> list[_SceneTuple]:
    """Normalize OCR misread `<stat_verb>￥<1-99>` → `<stat_verb>+<1-99>` on non-dialog
    `text`/`button` elements (e.g., support-ability toast `ビジュア形上昇￥2` → `ビジュア形上昇+2`).

    Strictly fail-closed: returns `items` unchanged if any dialog, jewel, purchase, shop,
    AP-refill, gacha, or other real-currency price cue appears anywhere on the screen.
    Only rewrites 1–2 digit values (`1..99`) immediately following a produce stat/effect verb.
    """
    if not _can_sanitize_stat_toast_yen(items):
        return items
    return [
        (
            _normalize_stat_toast_yen_text(text) if kind in _STAT_TOAST_YEN_KINDS else text,
            kind,
            state,
            box,
        )
        for text, kind, state, box in items
    ]


def sanitize_passive_stat_toast_yen_view(v: View) -> View:
    """Return a copy of `v` with OCR misread `<stat_verb>￥<1-99>` normalized to `<stat_verb>+<1-99>`."""
    if not _can_sanitize_stat_toast_yen(_scene_to_items(v)):
        return v
    changed = False
    new_els: list[El] = []
    for e in v.elements:
        if e.kind in _STAT_TOAST_YEN_KINDS and _STAT_TOAST_YEN_PLUS_OCR_RE.search(
            unicodedata.normalize("NFKC", e.text or "")
        ):
            new_els.append(_replace_el_text(e, _normalize_stat_toast_yen_text(e.text or "")))
            changed = True
        else:
            new_els.append(e)
    return View(new_els, v.ts, v.size) if changed else v


def has_memory_photo_save_prompt(text: str) -> bool:
    """True when normalized `text` contains the end-of-produce memory photo save prompt."""
    nt = norm(text)
    return any(tok in nt for tok in MEMORY_PHOTO_SAVE_PROMPT_TOKENS)


def _is_valid_box(box: tuple[float, float, float, float] | None) -> bool:
    return box is not None and box[2] > 0.0 and box[3] > 0.0


def _horiz_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    return min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])


def _passive_yen_index(items: list[_SceneTuple], labels: list[str], source: Any) -> int | None:
    """Only consider one yen read, with explicit detector kinds and no conflicting cues."""
    if any(kind == "dialog" for _, kind, _, _ in items):
        return None
    joined = "".join(labels).upper()
    if any(cue in joined for cue in _PASSIVE_OCR_SCREEN_DISQUALIFIERS):
        return None
    if any(cue in joined for cue in (
        "価格", "料金", "販売", "確認", "キャンセル", "円", "$", "JPY", "USD",
        "PRICE", "SHOP", "PURCHASE", "JEWEL",
    )):
        return None
    if joined.count("¥") != 1:
        return None
    # The generic adapters default missing kinds to text and may omit
    # top-level metadata when a mapping also has elements. Require explicit
    # detector evidence before treating a price-like read as passive.
    if isinstance(source, Mapping):
        if any(source.get(key) for key in ("dialog", "title", "texts", "modal", "overlay")):
            return None
        source = source.get("elements")
    if isinstance(source, Sequence) and any(
        isinstance(e, Mapping) and (not e.get("kind") or not _is_valid_box(_parse_box(e.get("box"))))
        for e in source
    ):
        return None

    return next(i for i, t in enumerate(labels) if "¥" in t)


def _hud_cap_items(items: list[_SceneTuple], labels: list[str], idx: int) -> list[_SceneTuple]:
    """Prove the full three-column HUD before correcting one full-width slash misread."""
    text, kind, state, box = items[idx]
    if kind != "text" or state or not re.fullmatch(r"￥(1500|2000|2500|2800|3000)", text):
        return items
    cap = text[1:]
    joined = "".join(labels).upper()
    if any(cue in joined for cue in (
        "相談", "特別指導", "決定", "はい", "いいえ", "閉じる", "消費", "パック", "ストア",
        "OK", "STORE", "BUY", "CONFIRM", "CANCEL",
    )):
        return items

    els = []
    for raw, k, st, bounds in items:
        if k not in ("text", "icon", "button", "timer", "tile") or bounds is None:
            return items
        el = El(k, bounds, raw, st)
        if not (0 <= el.x0 < el.x1 <= 1 and 0 <= el.y0 < el.y1 <= 1):
            return items
        els.append(el)

    # Both neighboring denominators must agree. OCR also reads the slash as 1.
    row = sorted((e for e in els if e.text in (text, "/" + cap, "1" + cap)), key=lambda e: e.cx)
    if len(row) != 3 or any(e.kind != "text" or e.state for e in row):
        return items
    left, mid, right = row
    if not (left.x1 < mid.x0 and mid.x1 < right.x0
            and abs(left.cx + right.cx - 2 * mid.cx) < mid.w / 2
            and all(abs(e.cy - mid.cy) < min(e.h, mid.h) / 2
                    and 0.7 * mid.w <= e.w <= 1.4 * mid.w
                    and 0.7 * mid.h <= e.h <= 1.4 * mid.h for e in row)):
        return items

    out = list(items)
    out[idx] = ("/" + cap, kind, state, box)
    rust = _rust.load()
    info = rust.inspect_produce_screen(out)
    if info["dangerous"] or info["modal_title"]:
        return items
    hud = rust.parse_week_status(out)
    # The class-end P-item animation retains the HUD but has no week counter.
    # It has no actionable buttons below the header. A schedule has lesson tiles.
    buttons = [e for e in els if e.kind == "button"]
    if info["kind"] == "popup_reward" and info["cues"] == ["pitem_popup"]:
        if "授業終了時" not in joined or not any(e.text == "授業" for e in buttons):
            return items
        if any(e.state == "primary" or e.y1 >= left.y0 for e in buttons):
            return items
    elif info["kind"] == "week_schedule" and hud["week"] and hud["options"]:
        # The detector may box one small stat glyph as a button. Reject any
        # other control in or below the stat row, including unlabeled controls.
        if not any("行動を選択" in norm(e.text) and e.y0 > mid.y1 for e in els):
            return items
        if any(e.y1 >= min(c.y0 for c in row) and not (
            e.w < left.w and e.h <= 1.5 * left.h and e.cy < left.y0
            and any(abs(e.cx - c.cx) < c.w for c in row)
        ) for e in buttons):
            return items
    else:
        return items
    if hud["stamina"] is None or hud["p_points"] is None or not any(
        e.kind == "button" and re.fullmatch(r"審[査查]基[準准][0-9]+", norm(e.text))
        and e.y1 < mid.y0 and e.cx > right.cx for e in els
    ):
        return items
    # Rust must independently read exactly the three values sitting on this row.
    for denom, axis in zip(row, ("vo", "da", "vi")):
        value = hud["stats"][axis]
        if value is None or value > int(cap) or sum(
            e.kind in ("text", "icon") and not e.state and e.text == str(value)
            and abs(e.cx - denom.cx) < denom.w / 3 and e.cy < denom.y0
            and abs(e.y1 - denom.y0) < denom.h / 2
            for e in els
        ) != 1:
            return items
    return out


def _yen_guard_items(items: list[_SceneTuple], source: Any) -> list[_SceneTuple]:
    """Apply the same passive yen checks to scene inspection and both tap guards."""
    if not any("￥" in t or "¥" in t for t, _, _, _ in items):
        return items
    labels = [norm(t) for t, _, _, _ in items]
    idx = _passive_yen_index(items, labels, source)
    if not any("1.アイドル選択" in t for t in labels):
        return items if idx is None else _hud_cap_items(items, labels, idx)

    def anchor(label: str, kind: str, *, suffix: bool = False) -> tuple[float, float, float, float] | None:
        hits = [
            box for t, (_, k, _, box) in zip(labels, items)
            if k == kind and (t.endswith(label) if suffix else t == label)
        ]
        return hits[0] if len(hits) == 1 and _is_valid_box(hits[0]) else None

    # Rust exempts even a clean ¥380 in the badge band. Only a detected
    # single portrait icon (narrower and taller than the info button) can
    # retain that exemption. Preserve the original price in the audit.
    info = anchor("育成情報", "button", suffix=True)
    out = list(items)
    for i, (text, kind, state, box) in enumerate(items):
        if kind == "icon" and box and info and 0 < box[2] < info[2] and box[3] > info[3]:
            continue
        if re.fullmatch(r"¥[1-9][0-9]*", labels[i]):
            out[i] = (text, kind, state, None)

    if idx is None:
        return out
    text, kind, state, row = items[idx]
    match = _STEP1_BADGE_ROW_RE.fullmatch(unicodedata.normalize("NFKC", text))
    if kind != "text" or state or not match or row is None or not _is_valid_box(row):
        return out

    header = anchor("1.アイドル選択", "text")
    toolbar = anchor("特訓段階", "button")
    footer = anchor("次へ", "button")
    if not (header and toolbar and footer):
        return out
    if (
        header[1] + header[3] < toolbar[1]
        and toolbar[1] + toolbar[3] < row[1]
        and row[1] + row[3] < footer[1]
        and row[2] > footer[2]
        and _horiz_overlap(row, footer) > 0
    ):
        out[idx] = (":".join(match.groups()), kind, state, row)
        # Keep the unedited evidence if Rust rejects the screen or badge.
        if _rust.load().guard_classify_danger(out)["dangerous"]:
            return items
    return out


def yen_guard_scene(v: View, source: Any) -> View | list[tuple]:
    """Pass the same passive OCR and price evidence to Rust's independent screen guard."""
    if not any(e.text and ("￥" in e.text or "¥" in e.text) for e in v.elements):
        return v
    items = _scene_to_items(v)
    guarded = _yen_guard_items(items, source)
    if guarded == items:
        return v
    return [(*item, el.tile_class) for item, el in zip(guarded, v.elements)]


def sanitize_memory_photo_save_dialog_items(
    items: list[_SceneTuple],
) -> list[_SceneTuple]:
    """Attach a detached `確認` header title to an untitled `dialog` box on a verified
    end-of-produce memory photo save confirmation modal before Rust guard checks.

    When the photo preview splits the modal visually, the `dialog` detector can box only
    the lower text/button region below the photo (`text == ""`), leaving the `確認` title
    bar detached above the photo so Rust's top-bar `resolve_dialog_header` misses it.

    Strictly fail-closed: returns `items` unchanged unless there is exactly one untitled
    `dialog` box, a horizontally aligned `確認` header bar strictly above it (with no
    other intervening aligned header button), the memory-photo-save prompt `text` inside
    the dialog, both `キャンセル` and `決定`/`決定する` buttons aligned with the dialog,
    and zero jewel/money/AP/gacha/error/follow/destructive/spend disqualifiers anywhere
    on screen. Never bypasses Rust `guard_check_tap`.
    """
    dlg_indices = [i for i, (_t, kind, _s, _b) in enumerate(items) if kind == "dialog"]
    if len(dlg_indices) != 1:
        return items
    dlg_idx = dlg_indices[0]
    dlg_text, dlg_kind, dlg_state, dlg_box = items[dlg_idx]
    if _JP_OR_ALPHA_WORD_RE.search(norm(dlg_text)) or not _is_valid_box(dlg_box):
        return items
    assert dlg_box is not None
    dx, dy, dw, dh = dlg_box

    normed = [(norm(text), kind, state, box) for text, kind, state, box in items]
    joined = " ".join(nt for nt, _k, _s, _b in normed if nt)
    if not has_memory_photo_save_prompt(joined):
        return items
    if (
        any(bad in joined for bad in _PASSIVE_OCR_SCREEN_DISQUALIFIERS)
        or any(bad in joined for bad in _MEMORY_PHOTO_SAVE_EXTRA_DISQUALIFIERS)
        or _RENTAL_PRICE_RE.search(joined)
    ):
        return items
    for nt, kind, _state, _box in normed:
        if "削除" in nt and not (
            kind == "text" and ("保存していない" in nt or "フォト" in nt)
        ):
            return items

    # Locate the detached `確認` header bar strictly above and aligned with the dialog box.
    header_y: float | None = None
    for nt, kind, _state, box in normed:
        if nt != "確認" or kind not in ("button", "text") or not _is_valid_box(box):
            continue
        assert box is not None
        hx, hy, hw, hh = box
        if hy + hh > dy:
            continue
        if _horiz_overlap(box, dlg_box) < 0.5 * min(hw, dw):
            continue
        if abs(hx - dx) > max(0.1 * dw, hh):
            continue
        if header_y is None or hy > header_y:
            header_y = hy
    if header_y is None:
        return items

    # Reject if another aligned non-`確認` header button sits between `確認` and the dialog.
    for nt, kind, _state, box in normed:
        if kind != "button" or nt == "確認" or not nt or not _is_valid_box(box):
            continue
        assert box is not None
        bx, by, bw, bh = box
        if by >= header_y and by + bh <= dy and _horiz_overlap(box, dlg_box) >= 0.5 * min(bw, dw):
            return items

    y_tol = 0.25 * dh
    has_prompt_in_dialog = any(
        kind == "text"
        and has_memory_photo_save_prompt(nt)
        and _is_valid_box(box)
        and box[1] >= dy - y_tol
        and (box[1] + box[3]) <= dy + dh + y_tol
        and _horiz_overlap(box, dlg_box) > 0.0
        for nt, kind, _state, box in normed
    )
    if not has_prompt_in_dialog:
        return items

    has_cancel = any(
        kind in ("button", "text")
        and "キャンセル" in nt
        and _is_valid_box(box)
        and box[1] >= dy
        and _horiz_overlap(box, dlg_box) > 0.0
        for nt, kind, _state, box in normed
    )
    has_confirm = any(
        kind in ("button", "text")
        and nt in ("決定", "決定する")
        and _is_valid_box(box)
        and box[1] >= dy
        and _horiz_overlap(box, dlg_box) > 0.0
        for nt, kind, _state, box in normed
    )
    if not (has_cancel and has_confirm):
        return items

    out = list(items)
    out[dlg_idx] = ("確認", dlg_kind, dlg_state, dlg_box)
    return out


def _guard_items(scene: Any) -> list[_SceneTuple]:
    """Prepare scene items for Rust guard checks, applying fail-closed passive-label normalizations."""
    items = _scene_to_items(scene)
    if any(kind == "dialog" for _t, kind, _s, _b in items):
        items = sanitize_memory_photo_save_dialog_items(items)
    if any(kind in ("text", "icon") and "チケット" in text for text, kind, _state, _box in items):
        from gk.agent.day_reset import sanitize_wednesday_ticket_items
        items = sanitize_wednesday_ticket_items(items)
    if any("メモリー変" in text for text, _kind, _state, _box in items):
        from gk.agent.memory_finish import sanitize_passive_memory_convert_items
        items = sanitize_passive_memory_convert_items(items)
    if any(
        kind == "text" and _PASSIVE_GACHA_RE.search(norm(text))
        for text, kind, _state, _box in items
    ):
        items = sanitize_rental_picker_passive_gacha_items(items)
    if any(
        kind == "text" and _YARUKI_ISHI_OCR_RE.search(unicodedata.normalize("NFKC", text))
        for text, kind, _state, _box in items
    ):
        items = sanitize_passive_yaruki_ishi_items(items)
    if any(
        kind in _STAT_TOAST_YEN_KINDS
        and _STAT_TOAST_YEN_PLUS_OCR_RE.search(unicodedata.normalize("NFKC", text))
        for text, kind, _state, _box in items
    ):
        items = sanitize_passive_stat_toast_yen_items(items)
    return _yen_guard_items(items, scene)


# ───────────────────────────── public API ─────────────────────────────

def classify_danger(scene: Any) -> DangerReport:
    """Classify irreversible-spend or destructive danger on `scene`.

    Never mutates state or throws. Returns a `DangerReport` with every matched rule,
    categories, whether the screen is verified in-produce 相談 (Pポイント), and a short summary.
    """
    raw = _rust.load().guard_classify_danger(_guard_items(scene))
    return _report_from_rust(raw)


def check_tap(
    scene: Any,
    label: str,
    reason: str = "",
    *,
    allow_cancel: bool = False,
    allow_unknown_dialog: bool = False,
    audit_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify a planned tap against hard produce safety guardrails.

    Raises `GuardBlocked` (hard-aborting the produce run) if:
    1. `classify_danger(scene)` flags any dangerous screen/popup (jewels, AP refill, premium shop,
       gacha, real money, memory deletion/conversion, etc.) — unless `allow_cancel=True` AND
       `label` is strictly an escape button (`キャンセル`/`いいえ`/`戻る`/`閉じる`).
    2. `label` itself matches a forbidden action (`ガシャ`, `AP回復`, `購入` outside 相談,
       `メモリー削除`/`変換`, `短縮`, `おまかせ編成`, `獲得量上昇アイテム`, etc.).
    3. `label` is a blind confirm (`はい`/`決定`/`購入`/`OK`/...) when ANY caution/danger keyword
       is on screen outside verified in-produce 相談 (Pポイント), OR when an unexpected dialog is
       open (unless `allow_unknown_dialog=True`).

    Returns a structured audit dict (`ts`, `decision`, `label`, `reason`, `in_consult_shop`,
    `screen_summary`, ...) and appends it to `audit_log` when supplied.
    """
    ts = time.time()
    label_raw = str(label or "")
    reason_str = str(reason or "")
    if (
        label_raw.strip() == "再挑戦"
        and reason_str.startswith("verified free final retry on 再挑戦確認")
    ):
        from gk.agent import final_retry
        from gk.agent.scene import View

        view = scene if isinstance(scene, View) else View.parse(scene)
        report = classify_danger(scene)
        if (
            not report.dangerous
            and final_retry.failed_exit_free_modal(view) is not None
            and final_retry._payment(view) == {"currency": "free", "amount": 0, "display": final_retry.FREE}
        ):
            entry: dict[str, Any] = {
                "ts": ts,
                "decision": "allow",
                "label": label_raw,
                "reason": reason_str,
                "category": None,
                "matched_text": None,
                "block_reason": None,
                "in_consult_shop": report.in_consult_shop,
                "screen_summary": report.screen_summary,
                "categories": list(report.categories),
            }
            if audit_log is not None:
                audit_log.append(entry)
            return entry
    raw = _rust.load().guard_check_tap(
        _guard_items(scene),
        label_raw,
        reason_str,
        bool(allow_cancel),
        bool(allow_unknown_dialog),
    )
    # Rental follow is an account change. Only the separate, ID-verified
    # follow-friends flow may follow someone. Preserve any stronger Rust veto.
    if raw["allowed"] and _is_follow_tap(label_raw):
        raw.update(allowed=False, decision="block", category="rental_follow",
                   matched_text=label_raw, block_reason="Produce cannot follow another producer")
    return _audit_decision(raw, label_raw, reason_str, ts, audit_log)


def _is_follow_tap(label: str) -> bool:
    from gk.agent.friends import _norm_follow_label

    return "フォロー" in _norm_follow_label(label)


def is_forbidden_tap_label(label: str) -> bool:
    """Return True when the label alone violates a Produce tap guard."""
    raw = _rust.load().guard_check_tap([], str(label or ""), "label_check", False, False)
    return not bool(raw["allowed"]) or _is_follow_tap(label)


def _audit_decision(raw, label_raw, reason_str, ts, audit_log):
    report = _report_from_rust(raw["report"])
    decision = str(raw["decision"])
    category = raw.get("category") or None
    matched_text = raw.get("matched_text") or None
    block_reason = raw.get("block_reason") or None

    entry: dict[str, Any] = {
        "ts": ts,
        "decision": decision,
        "label": label_raw,
        "reason": reason_str,
        "category": category,
        "matched_text": matched_text,
        "block_reason": block_reason,
        "in_consult_shop": report.in_consult_shop,
        "screen_summary": report.screen_summary,
        "categories": list(report.categories),
    }
    if audit_log is not None:
        audit_log.append(entry)

    if not raw["allowed"]:
        log.error(
            "GUARD BLOCKED [%s] tap=%r (%s) matched=%r reason=%s scene=%s",
            category or "",
            label_raw,
            reason_str,
            matched_text or "",
            block_reason or "",
            report.screen_summary,
        )
        raise GuardBlocked(
            str(block_reason or "blocked by produce guard"),
            matched_text=str(matched_text or ""),
            category=str(category or "danger"),
            label=label_raw,
            tap_reason=reason_str,
            report=report,
            audit=entry,
        )

    log.debug("guard allow tap=%r (%s) consult=%s", label_raw, reason_str, report.in_consult_shop)
    return entry


def _reroll_gate(scene: Any, reason: str, prior_count: int | None = None) -> dict[str, Any]:
    gate = _rust.load().guard_check_card_reroll
    if prior_count is None:
        return gate(_scene_to_items(scene), reason)
    return gate(_scene_to_items(scene), reason, prior_count)


def card_reroll_allowed(scene: Any, *, prior_count: int | None = None) -> tuple[bool, str]:
    """Non-raising pre-check of the free-reroll gate: `(allowed, reason_if_blocked)`."""
    raw = _reroll_gate(scene, "pre-check", prior_count)
    return bool(raw["allowed"]), str(raw.get("block_reason") or "")


def check_card_reroll(
    scene: Any,
    reason: str = "",
    *,
    prior_count: int | None = None,
    audit_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Strict gate for the skill-card `再抽選` tap (Rust `check_card_reroll_tap`).

    With a real prior count, requires the exact free-count confirmation modal.
    Otherwise allows only on the verified skill-card offer screen with no danger, dialog, currency or
    purchase cue and a bare `再抽選` (optionally `あとN回`) button, so the reroll is provably free
    (it only spends the limited per-run count). Raises `GuardBlocked` otherwise.
    """
    ts = time.time()
    reason_str = str(reason or "")
    raw = _reroll_gate(scene, reason_str, prior_count)
    label = "再抽選" if prior_count is None else "再抽選する"
    report = _report_from_rust(raw["report"])
    category = raw.get("category") or None
    matched_text = raw.get("matched_text") or None
    block_reason = raw.get("block_reason") or None
    entry: dict[str, Any] = {
        "ts": ts,
        "decision": str(raw["decision"]),
        "label": label,
        "reason": reason_str,
        "category": category,
        "matched_text": matched_text,
        "block_reason": block_reason,
        "in_consult_shop": report.in_consult_shop,
        "screen_summary": report.screen_summary,
        "categories": list(report.categories),
    }
    if audit_log is not None:
        audit_log.append(entry)
    if not raw["allowed"]:
        log.error("GUARD BLOCKED reroll [%s] %s matched=%r", category or "", block_reason or "", matched_text or "")
        raise GuardBlocked(
            str(block_reason or "blocked by produce guard"),
            matched_text=str(matched_text or ""),
            category=str(category or "danger"),
            label=label,
            tap_reason=reason_str,
            report=report,
            audit=entry,
        )
    return entry


class ProduceGuard:
    """Stateful wrapper carrying an audit log for a produce run's taps."""

    def __init__(self, *, allow_cancel: bool = False) -> None:
        self.allow_cancel = allow_cancel
        self.audit_log: list[dict[str, Any]] = []

    @property
    def blocked_count(self) -> int:
        return sum(1 for e in self.audit_log if e.get("decision") == "block")

    @property
    def block_events(self) -> list[dict[str, Any]]:
        return [e for e in self.audit_log if e.get("decision") == "block"]

    def classify(self, scene: Any) -> DangerReport:
        return classify_danger(scene)

    def check_card_reroll(self, scene: Any, reason: str = "", *, prior_count: int | None = None) -> dict[str, Any]:
        return check_card_reroll(scene, reason, prior_count=prior_count, audit_log=self.audit_log)

    def check_training(self, view, label, reason, point, state, data_dir):
        """Consume an authorization bound to the latest independently checked dialog."""
        from gk.agent import training, training_debit
        from gk.exam import customs

        def block(message):
            raise GuardBlocked(message, label=label, category="training", tap_reason=reason)

        token, state.training_execution = state.training_execution, None
        name = state.tokubetsu_target_card
        if (not token or len(token) not in (3, 4) or token[:3] != (view.ts, point, reason)
                or not state.campaign_origin or not training_debit.confirmed_visit(state)
                or not state.tokubetsu_selected_slot
                or not name or name not in state.deck or not training_debit.present(view) or view.dialog):
            block("unverified training execution")
        controls = [e for e in view.all("button") if e.text == label and e.state == "primary"]
        if len(controls) != 1 or controls[0].centre != point:
            block("training control changed")
        try:
            step = training_debit.quoted_step(state)
            customs_master = customs.master_customs(data_dir)
            master = customs_master[customs.fold(name)]
            previous = [0] * len(master["options"])
            if name in state.custom_cards:
                if (not training.confirmed_copy(state, name)
                        or state.custom_card_slots[name] != state.tokubetsu_selected_slot):
                    block("training slot changed")
                previous = state.custom_receipts[name]["variant"]["pick_counts"]
            else:
                def _slot_still_occupied(card_name: str) -> bool:
                    # A card customized to its master `max` with a confirmed receipt
                    # leaves the customizable top section of the 特別指導 grid when
                    # returning via `一覧に戻る`, allowing the next card to shift into
                    # its former grid cell within the same visit.
                    if not training.confirmed_copy(state, card_name):
                        return True
                    entry_k = customs_master.get(customs.fold(card_name))
                    max_picks = entry_k.get("max") if isinstance(entry_k, dict) else None
                    if type(max_picks) is not int or max_picks < 1:
                        return True
                    picks_k = (state.custom_cards.get(card_name) or {}).get("pick_counts")
                    if not isinstance(picks_k, list) or any(type(v) is not int or v < 0 for v in picks_k):
                        return True
                    return sum(picks_k) < max_picks

                targets = training.visit_targets(state)
                if len(targets) >= int(getattr(state, "tokubetsu_customize_count", 0) or 0):
                    occupied_slots = {
                        tuple(state.custom_card_slots[k])
                        for k in targets
                        if k in state.custom_card_slots and _slot_still_occupied(k)
                    }
                else:
                    occupied_slots = {
                        tuple(v)
                        for k, v in state.custom_card_slots.items()
                        if _slot_still_occupied(k)
                    }
                if (
                    name in state.custom_receipts
                    or name in state.custom_card_slots
                    or tuple(state.tokubetsu_selected_slot) in occupied_slots
                ):
                    block("training receipt conflicts with slot")
            quote = dict(name=name, card_id=master["id"], previous=previous, option=step["option_label"],
                         next=step["record"]["pick_counts"], cost=step["cost"], balance=state.p_points,
                         automatic_preview=training_debit.automatic_preview(state))
            if len(token) == 4:
                if not getattr(_rust.load(), "TRAINING_ZERO_TILE", False) or not token[3]:
                    block("training cost glyph unavailable")
                quote["zero_tile"] = list(token[3])
            path = data_dir / "master" / "customs.json"
            raw = _rust.load().guard_check_training(training_debit.receipt_lines(view), label, reason, str(path),
                                                     json.dumps(quote, ensure_ascii=False))
        except (AttributeError, KeyError, IndexError, OSError, TypeError, ValueError) as exc:
            block(f"cannot verify training transition: {exc}")
        return _audit_decision(raw, label, reason, time.time(), self.audit_log)

    def check_tap(
        self,
        scene: Any,
        label: str,
        reason: str = "",
        *,
        allow_cancel: bool | None = None,
        allow_unknown_dialog: bool = False,
    ) -> dict[str, Any]:
        return check_tap(
            scene,
            label,
            reason,
            allow_cancel=self.allow_cancel if allow_cancel is None else allow_cancel,
            allow_unknown_dialog=allow_unknown_dialog,
            audit_log=self.audit_log,
        )
