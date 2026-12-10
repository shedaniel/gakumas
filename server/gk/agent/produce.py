"""M4 定期公演『初』 レジェンド (Legend) produce automation controller.

Targets **定期公演『初』 レジェンド (LEGEND)** exclusively (skipping Regular / Pro /
Master). Classifies live produce screens from perception `Scene` / `View` OCR, parses
weekly status (18 weeks, midterm week 10, Vo/Da/Vi cap 3000, レジェンドレッスン / 特別指導)
and card/drink/consult offers against the master rule DB (`cards.json`, `drinks.json`),
queries `gk.exam.produce_pick` for Rust-backed decisions, enforces
`gk.agent.produce_guard` on every screen and every tap, and persists structured run
logs to `$GK_DATA/produce/runs/` for the `#/produce` console view.

Registered procedures (`actions.py`):
- `produce-scout`: read-only live screen classification, guardrail audit, and
  structured `produce_pick` recommendation (zero taps).
- `produce-play`: guarded state-machine loop driving a 定期公演『初』 レジェンド run
  (`dry_run=1` default for zero-click verification; `dry_run=0` for live guarded taps).
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gk.agent import road
from gk.agent.produce_guard import DangerReport, GuardBlocked, ProduceGuard, classify_danger
from gk.agent.scene import El, View, fix_ocr, like, norm
from gk.exam import produce_master, produce_pick, rulelang

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.agent.produce")

DEFAULT_SCENARIO = "初"
DEFAULT_DIFFICULTY = "legend"

# 定期公演『初』 レジェンド (LEGEND) constants:
# 18 total weeks, 中間試験 at week 10, 最終試験 at week 18, Vo/Da/Vi stat cap 3000.
LEGEND_TOTAL_WEEKS = 18
LEGEND_MIDTERM_WEEK = 10
LEGEND_STAT_CAPS: dict[str, int] = {"vo": 3000, "da": 3000, "vi": 3000}
LEGEND_CONSULT_THRESHOLD = 180
LEGEND_STAMINA_FLOOR_RATIO = 0.32
LEGEND_OIKOMI_FLOOR_RATIO = 0.55

# Non-Legend difficulties that `produce-play` must never select (includes PP-OCR truncations).
_SKIPPED_DIFFICULTIES: tuple[str, ...] = (
    "レギュラー",
    "レギュラ",
    "REGULAR",
    "プロ",
    "PRO",
    "マスター",
    "マスタ",
    "MASTER",
)

# Calibrated 540x960 normalized/pixel coordinates from live 定期公演『初』 レジェンド captures:
# - `⇄` Legend mode toggle on 定期公演『初』 RPM lobby: px (65, 590) -> (0.1206, 0.6152)
# - `次へ` / `プロデュース開始` center button on setup wizard: px y=[790, 849] -> (0.50, 0.854)
# - First friend rental card slot fallback on support/memory rental picker: (0.25, 0.36)
# - Safe dismissal tap on reward/memory/stat-gain popups (avoids card tooltip): (0.50, 0.81)
# - 2-slot and 3-slot icon rows in real `受け取るPドリンク` / `受け取るスキルカード` pickers: y = 0.688
# - Bottom-left horizontal P-drink slots in produce lessons & exams (540x960 px): (45, 912), (110, 912), (175, 912)
LEGEND_TOGGLE_POINT: tuple[float, float] = (round(65 / 539.0, 4), round(590 / 959.0, 4))
SETUP_NEXT_POINT: tuple[float, float] = (0.50, 0.854)
RENTAL_FIRST_CARD_POINT: tuple[float, float] = (0.25, 0.36)
EXAM_RANKING_NEXT_POINT: tuple[float, float] = (0.50, 0.886)
TAP_TO_NEXT_POINT: tuple[float, float] = (0.50, 0.895)
# Live `プロデュース完了` (540x960) orange bottom-center `→ 次へ` pill button:
# px bbox x=[175, 365] y=[841, 900], center (270.0, 870.5) -> (0.500, 0.907).
PRODUCE_COMPLETE_NEXT_POINT: tuple[float, float] = (0.50, 0.907)
POPUP_DISMISS_POINT: tuple[float, float] = (0.50, 0.81)
# Safe center-lower tap point for `活動支給` / `差し入れ` gift boxes & static in-produce HUD cutscenes
# (confirmed from live `45_week13_katsudo_shikyu.jpg`: clears top HUD y<0.13 and bottom bar y>0.90).
HUD_SAFE_TAP_POINT: tuple[float, float] = (0.50, 0.72)
PICK_SLOT_2_POINTS: tuple[tuple[float, float], ...] = ((0.404, 0.688), (0.596, 0.688))
PICK_SLOT_3_POINTS: tuple[tuple[float, float], ...] = ((0.308, 0.688), (0.500, 0.688), (0.692, 0.688))
PRODUCE_DRINK_SLOTS: tuple[tuple[int, int], ...] = ((45, 912), (110, 912), (175, 912))

SCREEN_TYPES: tuple[str, ...] = (
    "danger",
    "lobby",
    "scenario_select",
    "setup_wizard",
    "setup_modal",
    "popup_reward",
    "week_schedule",
    "card_pick",
    "drink_pick",
    "consult",
    "upgrade_pick",
    "delete_pick",
    "change_pick",
    "event_choice",
    "lesson_or_exam",
    "exam_ranking",
    "result",
    "unknown",
)

# Realistic 定期公演『初』 starter decks (verified against `rules/cards.json`) used when
# scouting or starting before a full deck read has occurred.
DEFAULT_STARTER_DECKS: dict[str, tuple[str, ...]] = {
    "センス": (
        "表情の基本",
        "リアクションの基本",
        "ステージングの基本",
        "振る舞いの基本",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
    ),
    "ロジック": (
        "目線の基本",
        "意識の基本",
        "アイコンタクトの基本",
        "盛り上げの基本",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
    ),
    "アノマリー": (
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
        "表現の基本",
        "ステップの基本",
        "タイミングの基本",
        "思考の基本",
    ),
}

# UI labels / effect fragments that must never be mistaken for skill card or P-drink names.
_UI_NOISE_EXACT: frozenset[str] = frozenset(
    norm(s)
    for s in (
        "スキルカード",
        "スキルカード選択",
        "スキルカード獲得",
        "スキルカード強化",
        "スキルカード削除",
        "スキルカード交換",
        "スキルカードチェンジ",
        "スキルカード購入",
        "Pドリンク",
        "Pドリンク選択",
        "Pドリンク獲得",
        "Pドリンク交換",
        "Pドリンク購入",
        "Pドリンク所持上限",
        "受け取ったドリンク",
        "手持ちのドリンク",
        "残す",
        "Pアイテム",
        "Pポイント",
        "所持Pポイント",
        "スキップ",
        "SKIP",
        "再抽選",
        "決定",
        "決定する",
        "確定",
        "獲得",
        "獲得する",
        "受け取らない",
        "破棄",
        "交換",
        "交換する",
        "強化",
        "強化する",
        "削除",
        "削除する",
        "チェンジ",
        "チェンジする",
        "購入",
        "購入する",
        "相談",
        "終了",
        "相談を終了",
        "相談終了",
        "キャンセル",
        "戻る",
        "閉じる",
        "OK",
        "はい",
        "いいえ",
        "次へ",
        "開始する",
        "挑戦する",
        "早送り",
        "オート",
        "AUTO",
        "ログ",
        "メニュー",
        "編成",
        "詳細",
        "確認",
        "NEW",
        "所持中",
        "強化済",
        "アクティブ",
        "メンタル",
        "トラブル",
        "フリー",
        "センス",
        "ロジック",
        "アノマリー",
        "ボーカル",
        "ダンス",
        "ビジュアル",
        "ボーカルレッスン",
        "ダンスレッスン",
        "ビジュアルレッスン",
        "SPレッスン",
        "レジェンドレッスン",
        "追い込みレッスン",
        "おいこみレッスン",
        "特別指導",
        "特别指導",
        "お出かけ",
        "おでかけ",
        "授業",
        "活動支給",
        "休む",
        "中間試験",
        "最終試験",
        "レジェンド",
        "LEGEND",
    )
)

_EFFECT_LINE_MARKERS: tuple[str, ...] = (
    "パラメータ",
    "体力回復",
    "体力消費",
    "消費体力",
    "元気+",
    "好印象+",
    "集中+",
    "やる気+",
    "好調",
    "絶好調",
    "全力値",
    "ターン",
    "重複不可",
    "レッスン中",
    "試験中",
    "使用可",
    "手札",
    "山札",
    "捨札",
    "除外",
    "%",
    "％",
    "消費して",
    "選択してください",
    "を選んで",
)

_RANK_LABELED_RE = re.compile(
    r"(?:評価ランク|最終評価|総合評価|ランク)\s*[:：]?\s*(SS\+|SS|S\+|S|A\+|A|B\+|B|C\+|C|D\+|D|E\+|E|F\+|F)(?![A-Za-z])"
)
_RANK_RE = re.compile(r"(?<![A-Za-z])(SS\+|SS|S\+|S|A\+|A|B\+|B|C\+|C)(?![A-Za-z])")
_SCORE_RE = re.compile(r"(?:最終プロデュース評価|最終評価|総合評価|評価値|スコア|Pt)\D{0,6}(\d[\d,]{2,7})")
_STANDALONE_SCORE_RE = re.compile(r"^(?:\d{1,3},\d{3}|\d{3,6})$")
_PRICE_P_RE = re.compile(r"(?<!\d)(\d{1,4})\s*(?:Pポイント|Ppt|P)(?![A-Za-z])")
_PPOINT_LABEL_RE = re.compile(r"(?:所持)?Pポイント\s*[:：]?\s*(\d{1,5})")
_PPOINT_TRAILING_RE = re.compile(r"(?<!\d)(\d{1,5})\s*(?:Pポイント|Ppt)(?![A-Za-z])")
_PPOINT_SHORT_RE = re.compile(r"(?:^|[^A-Za-z0-9])P\s*[:：]?\s*(\d{1,5})(?!\d)")
_STAMINA_RE = re.compile(r"(?:体力\s*[:：]?\s*)?(\d{1,3})\s*[/／]\s*(\d{1,3})")
_MIDTERM_WEEKS_RE = re.compile(r"(?:中間(?:試験)?まで(?:あと|残り)?\s*(\d{1,2})\s*週|(\d{1,2})\s*週\s*中間(?:試験)?まで)")
_FINAL_WEEKS_RE = re.compile(r"(?:最終(?:試験)?まで(?:あと|残り)?\s*(\d{1,2})\s*週|(\d{1,2})\s*週\s*最終(?:試験)?まで)")
_REMAINING_WEEKS_RE = re.compile(r"(?:残り|あと)\s*(\d{1,2})\s*週")
_WEEK_NUM_RE = re.compile(r"(?:(\d{1,2})\s*週目|WEEK\s*(\d{1,2}))", re.IGNORECASE)
_AP_TRANSITION_RE = re.compile(r"(\d{1,3})\s*[→\-ー>]+\s*(\d{1,3})")
_CARD_PICK_PROMPT_RE = re.compile(r"受け取る.{0,12}(?:スキルカード|カード|ルド|ド).*選")
_DRINK_PICK_PROMPT_RE = re.compile(r"受け取る.{0,8}(?:Pドリンク|ドリンク).*選")
_DRINK_SKIP_PROMPT_RE = re.compile(r"(?:Pドリンク|Pドリン|ドリンク).*受け取らない")
_PITEM_PICK_PROMPT_RE = re.compile(r"受け取る.{0,8}(?:Pアイテム|アイテム|アイテ).*選")
_STAT_GAIN_POPUP_RE = re.compile(r"(?:Vo|Da|Vi)\.?が\d+上昇")
_RANK_TOKEN_EXACT: frozenset[str] = frozenset({
    "F", "F+", "E", "E+", "D", "D+", "C", "C+", "B", "B+", "A", "A+", "S", "S+", "SS", "SS+",
})
_STAT_INLINE_PATTERNS: dict[str, re.Pattern[str]] = {
    "vo": re.compile(r"(?:Vo|VO|ボーカル)\s*[:：]?\s*(\d{1,4})(?!\s*[%％])"),
    "da": re.compile(r"(?:Da|DA|ダンス)\s*[:：]?\s*(\d{1,4})(?!\s*[%％])"),
    "vi": re.compile(r"(?:Vi|VI|ビジュアル)\s*[:：]?\s*(\d{1,4})(?!\s*[%％])"),
}
_STAT_LABEL_EXACT: dict[str, tuple[str, ...]] = {
    "vo": ("VO", "ボーカル"),
    "da": ("DA", "ダンス"),
    "vi": ("VI", "ビジュアル"),
}
_PURE_INT_RE = re.compile(r"^\d{1,4}$")
_BATTLE_RANK_RE = re.compile(r"\d(st|nd|rd|th)", re.IGNORECASE)
_EVENT_DELTA_RE = re.compile(r"(?:体力|Vo|Da|Vi|ボーカル|ダンス|ビジュアル|Pポイント|やる気|好印象|集中)\s*[+\-＋－]\s*\d+")

_CARD_NAMES_CACHE: tuple[str, ...] | None = None
_DRINK_NAMES_CACHE: tuple[str, ...] | None = None
_ITEM_NAMES_CACHE: tuple[str, ...] | None = None

_PITEM_TITLE_STRIP_LEADING_RE = re.compile(r"^[\s?？!！✦★☆◆◇・•·|/\\\[\]()「」『』.,:;~～_]+")
_PITEM_TITLE_STRIP_TRAILING_RE = re.compile(r"[\s?？!！✦★☆◆◇・•·|/\\\[\]()「」『』.,:;~～_]+$")

_WEEK_NON_ACTION_MARKERS: tuple[str, ...] = (
    "まで",
    "残り",
    "週",
    "ポイント",
    "おすすめ",
    "レッスン中",
    "レッスン終了",
    "重複不可",
    "パラメータ",
    "選択時",
    "終了時",
    "開始時",
    "発生率",
    "の場合",
    "スキルカード",
)

_PITEM_POPUP_TRIGGER_PHRASES: tuple[str, ...] = (
    "ターン開始時",
    "ターン終了時",
    "レッスン開始時",
    "レッスン終了時",
    "試験開始時",
    "試験終了時",
    "オーディション開始時",
    "オーディション終了時",
    "営業終了時",
    "授業終了時",
    "お出かけ終了時",
    "選択時",
)

_TROUBLE_CARD_NAMES: tuple[str, ...] = (
    "眠気",
    "トラブル",
    "ハプニング",
    "緊張",
    "疲労",
    "困惑",
    "怠惰",
    "スランプ",
)

_TROUBLE_CARD_NAME_MAP: dict[str, str] = {
    road.name_key(name): name for name in _TROUBLE_CARD_NAMES
}


def _base_card_name(name: str | None) -> str:
    """Strip trailing upgrade `+`/`＋` markers for tile-vs-preview card matching."""
    return (name or "").strip().rstrip("+＋").strip()


def _is_trouble_card(name: str | None) -> bool:
    """Return True if `name` refers to a Trouble (`T`) card (e.g. `眠気`)."""
    base = _base_card_name(name)
    if not base:
        return False
    if base in _TROUBLE_CARD_NAMES:
        return True
    entry = rulelang.card_db().get(base) or rulelang.card_db().get(name or "")
    return isinstance(entry, dict) and entry.get("type") == "trouble"

_CARD_POPUP_EFFECT_PHRASES: tuple[str, ...] = (
    "レッスン中1回",
    "レッスン中",
    "重複不可",
    "消去",
    "パラメータ",
    "元気",
    "好調",
    "集中",
    "好印象",
    "やる気",
)


# ───────────────────────────── scene conversion & helpers ─────────────────────────────

def _clean(text: str) -> str:
    return norm(fix_ocr(text or ""))


def _as_view(scene: Any) -> View:
    """Normalise a `View`, scene `dict`, `Sequence`, or `str` into a `View`."""
    if isinstance(scene, View):
        return scene
    if scene is None:
        return View([], 0.0)
    if isinstance(scene, Mapping):
        if "elements" in scene:
            els: list[El] = []
            for idx, e in enumerate(scene.get("elements") or ()):
                if isinstance(e, El):
                    els.append(e)
                elif isinstance(e, Mapping):
                    raw_box = e.get("box") or (0.1, 0.1 + 0.04 * idx, 0.3, 0.04)
                    box = (float(raw_box[0]), float(raw_box[1]), float(raw_box[2]), float(raw_box[3]))
                    els.append(El(
                        kind=str(e.get("kind") or "text"),
                        box=box,
                        text=str(e.get("text") or ""),
                        state=str(e.get("state") or ""),
                        badge=bool(e.get("badge", False)),
                        tile_class=str(e.get("class") or (e.get("ref") or {}).get("kind") or ""),
                    ))
                else:
                    els.append(El("text", (0.1, 0.1 + 0.04 * idx, 0.3, 0.04), str(e)))
            return View(els, float(scene.get("ts") or 0.0))
        els = []
        y = 0.05
        if isinstance(scene.get("title"), str) and scene["title"].strip():
            els.append(El("text", (0.05, 0.02, 0.35, 0.04), scene["title"].strip()))
        if isinstance(scene.get("dialog"), str) and scene["dialog"].strip():
            els.append(El("dialog", (0.1, 0.25, 0.8, 0.06), scene["dialog"].strip()))
        for txt in scene.get("texts") or ():
            els.append(El("text", (0.1, y, 0.6, 0.04), str(txt)))
            y = min(0.92, y + 0.05)
        return View(els, float(scene.get("ts") or 0.0))
    if isinstance(scene, str):
        lines = [ln.strip() for ln in scene.splitlines() if ln.strip()]
        els = [El("text", (0.1, min(0.92, 0.08 + 0.05 * i), 0.7, 0.04), ln) for i, ln in enumerate(lines)]
        return View(els, 0.0)
    if isinstance(scene, Sequence):
        els = []
        for i, entry in enumerate(scene):
            if isinstance(entry, El):
                els.append(entry)
            elif isinstance(entry, Mapping):
                raw_box = entry.get("box") or (0.1, min(0.92, 0.08 + 0.05 * i), 0.5, 0.04)
                box = (float(raw_box[0]), float(raw_box[1]), float(raw_box[2]), float(raw_box[3]))
                els.append(El(
                    str(entry.get("kind") or "text"),
                    box,
                    str(entry.get("text") or ""),
                    str(entry.get("state") or ""),
                    bool(entry.get("badge", False)),
                    str(entry.get("class") or (entry.get("ref") or {}).get("kind") or ""),
                ))
            else:
                els.append(El("text", (0.1, min(0.92, 0.08 + 0.05 * i), 0.5, 0.04), str(entry)))
        return View(els, 0.0)
    return View([El("text", (0.1, 0.1, 0.5, 0.04), str(scene))], 0.0)


def _find_any(v: View, words: Sequence[str], kinds: tuple[str, ...] = ("button", "text", "icon")) -> El | None:
    """Return the first element matching any of `words` (exact normalized match preferred)."""
    targets = [_clean(w) for w in words]
    for e in v.elements:
        if e.kind not in kinds:
            continue
        ct = _clean(e.text)
        if ct in targets:
            return e
    for w in words:
        if found := v.find(w, kinds):
            return found
    return None


def _find_exact_or_contains(
    v: View,
    words: Sequence[str],
    kinds: tuple[str, ...] = ("button", "text", "icon"),
) -> El | None:
    """Find an element whose normalized text equals or contains one of `words` (no loose SequenceMatcher).

    Necessary for sibling labels sharing a long prefix like スキルカード強化 / スキルカード削除 / スキルカード交換.
    """
    targets = [_clean(w) for w in words]
    for e in v.elements:
        if e.kind not in kinds:
            continue
        ct = _clean(e.text)
        if ct in targets:
            return e
    for e in v.elements:
        if e.kind not in kinds:
            continue
        ct = _clean(e.text)
        if any(t in ct for t in targets):
            return e
    return None
_CONSULT_EXIT_CONFIRM_MARKERS: tuple[str, ...] = (
    "相談終了確認",
    "相談を終了しますか",
    "相談を終了してよろしいですか",
    "特別指導終了確認",
    "特別指導を終了しますか",
    "特別指導を終了してよろしいですか",
)


def _find_consult_exit(
    v: View,
    words: Sequence[str] = ("相談を終了", "相談終了", "終了", "戻る"),
) -> El | None:
    """Find the active consult/特別指導 exit button, never matching dimmed `…終了確認` modal headers."""
    targets = [_clean(w) for w in words]
    eligible = [
        e
        for e in v.elements
        if e.kind in ("button", "text", "icon")
        and e.state != "dim"
        and "終了確認" not in _clean(e.text)
    ]
    for e in eligible:
        if _clean(e.text) in targets:
            return e
    for e in eligible:
        ct = _clean(e.text)
        if any(t in ct for t in targets):
            return e
    return None


def _all_texts(v: View) -> list[str]:
    return [_clean(e.text) for e in v.elements if _clean(e.text)]


# ───────────────────────────── master catalogue matching ─────────────────────────────

def _card_names() -> tuple[str, ...]:
    global _CARD_NAMES_CACHE
    if _CARD_NAMES_CACHE is None:
        _CARD_NAMES_CACHE = tuple(rulelang.card_db().keys())
    return _CARD_NAMES_CACHE


def _drink_names() -> tuple[str, ...]:
    global _DRINK_NAMES_CACHE
    if _DRINK_NAMES_CACHE is None:
        raw = list(rulelang.drink_db().keys())
        # Deduplicate OCR-alias entries (`アイスコーヒ一` vs `アイスコーヒー`), preferring katakana `ー`.
        by_key: dict[str, str] = {}
        for name in raw:
            key = road.name_key(name)
            prev = by_key.get(key)
            if prev is None or ("一" in prev and "一" not in name):
                by_key[key] = name
        _DRINK_NAMES_CACHE = tuple(by_key.values())
    return _DRINK_NAMES_CACHE


def _item_names() -> tuple[str, ...]:
    global _ITEM_NAMES_CACHE
    if _ITEM_NAMES_CACHE is None:
        _ITEM_NAMES_CACHE = tuple(rulelang.item_db().keys())
    return _ITEM_NAMES_CACHE


def _extract_pitem_popup_name(v: View) -> str | None:
    """Extract a canonical P-item name from a P-item acquisition reveal banner (e.g. `?美鈴からの贈り物`)."""
    item_names = _item_names()
    best_name: str | None = None
    best_score = 0.0
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        cy = e.centre[1]
        if not (0.50 <= cy <= 0.78):
            continue
        raw = (e.text or "").strip()
        if not raw:
            continue
        stripped = _PITEM_TITLE_STRIP_LEADING_RE.sub("", raw)
        stripped = _PITEM_TITLE_STRIP_TRAILING_RE.sub("", stripped).strip()
        if len(stripped) < 2:
            continue
        matched, score = match_catalogue_name(stripped, item_names, min_score=0.75)
        if matched is not None and score > best_score:
            best_name, best_score = matched, score
    return best_name


def _extract_card_popup_name(v: View) -> str | None:
    """Extract a canonical skill-card or trouble-card name from a single-card acquisition reveal overlay."""
    card_names = _card_names()
    best_name: str | None = None
    best_score = 0.0
    fallback_trouble: str | None = None
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        cy = e.centre[1]
        if not (0.56 <= cy <= 0.82):
            continue
        raw = (e.text or "").strip()
        if not raw:
            continue
        stripped = _PITEM_TITLE_STRIP_LEADING_RE.sub("", raw)
        stripped = _PITEM_TITLE_STRIP_TRAILING_RE.sub("", stripped).strip()
        stripped = re.sub(r"\s*(?:NEW|所持中|強化済)\s*$", "", stripped).strip()
        if len(stripped) < 2:
            continue
        matched, score = match_catalogue_name(stripped, card_names, min_score=0.75)
        if matched is not None and score > best_score:
            best_name, best_score = matched, score
            continue
        key = road.name_key(fix_ocr(stripped))
        if key in _TROUBLE_CARD_NAME_MAP:
            cand = _TROUBLE_CARD_NAME_MAP[key]
            # Prefer specific trouble-card names (e.g. `眠気`, `ハプニング`, `緊張`) over the generic `トラブル` label.
            if fallback_trouble is None or (fallback_trouble == "トラブル" and cand != "トラブル"):
                fallback_trouble = cand
    return best_name if best_name is not None else fallback_trouble


def _is_ui_or_effect_text(text: str) -> bool:
    cleaned = _clean(text)
    if not cleaned or len(cleaned) < 2:
        return True
    if cleaned in _UI_NOISE_EXACT:
        return True
    if _PURE_INT_RE.fullmatch(cleaned) or _PRICE_P_RE.fullmatch(cleaned):
        return True
    if any(m in cleaned for m in _EFFECT_LINE_MARKERS):
        return True
    return False


def match_catalogue_name(
    text: str,
    names: Sequence[str],
    *,
    min_score: float = 0.68,
) -> tuple[str | None, float]:
    """Fuzzy-match OCR `text` against master `cards.json` / `drinks.json` names.

    Uses `road.name_key` normalization (fixing PP-OCR kanji/katakana confusions like
    `一` after katakana -> `ー`) and preserves `+` upgraded-card parity so base cards
    and `+` cards do not cross-match.
    """
    raw = (text or "").strip()
    if not raw or _is_ui_or_effect_text(raw):
        return None, 0.0
    stripped = raw.strip("「」『』[]() ")
    stripped = re.sub(r"\s*(?:NEW|所持中|強化済)\s*$", "", stripped)
    if not stripped or _is_ui_or_effect_text(stripped):
        return None, 0.0

    key = road.name_key(fix_ocr(stripped))
    if len(key) < 2:
        return None, 0.0
    want_plus = key.endswith("+")

    best: str | None = None
    best_score = 0.0
    for name in names:
        nkey = road.name_key(name)
        if key == nkey:
            return name, 1.0
        ratio = SequenceMatcher(None, key, nkey).ratio()
        # Penalise `+` mismatch so `国民的アイドル` prefers base over `国民的アイドル+`.
        if want_plus != nkey.endswith("+"):
            ratio -= 0.12
        # Guard against short-name false positives (e.g. `挑戦する` vs `挑戦`).
        needed = 0.85 if len(nkey) <= 3 else min_score
        if ratio >= needed and ratio > best_score:
            best, best_score = name, ratio

    return (best, round(best_score, 4)) if best is not None else (None, 0.0)


# ───────────────────────────── screen classifier ─────────────────────────────

@dataclass(frozen=True)
class ScreenInfo:
    """Structured screen classification with guardrail report and matched cues."""
    kind: str
    danger: DangerReport
    cues: tuple[str, ...] = ()
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "dangerous": self.danger.dangerous,
            "in_consult_shop": self.danger.in_consult_shop,
            "danger": self.danger.to_dict(),
            "cues": list(self.cues),
            "summary": self.summary,
        }


_SETUP_MODAL_TITLES: tuple[str, ...] = (
    "レンタル可能",
    "ボイス再生確認",
    "コミュ早送り設定",
    "演出スキップ設定",
    "サポートイベント設定",
    "獲得ガイド表示設定",
    "レジェンドスキルカード獲得確認",
    "スキルカード獲得確認",
    "スキルカード強化確認",
    "スキルカード削除確認",
    "スキルカードチェンジ確認",
    "チェンジ確認",
    "Pドリンク獲得確認",
    "Pアイテム獲得確認",
    "スキルカード詳細",
    "Pドリンク詳細",
    "Pアイテム詳細",
    "特別指導開始確認",
    "相談開始確認",
    "休み確認",
    "休む確認",
    "お出かけ確認",
    "おでかけ確認",
    "追い込みレッスン確認",
    "追い込みレッスン開始確認",
    "中間試験開始確認",
    "中間試験確認",
    "最終試験開始確認",
    "最終試験確認",
    "プロデュース再開",
    "報酬スキップ",
    "報酬スキップ確認",
    "再挑戦確認",
    "ターン終了",
    "夕ーン終了",
)

_TURN_END_MODAL_TITLES: frozenset[str] = frozenset({"ターン終了", "夕ーン終了"})
_TURN_END_CONFIRM_PHRASES: tuple[str, ...] = (
    "本当にターン終了しますか",
    "まだスキルカードを使用",
)
_RETRY_CONFIRM_MODAL_TITLE = "再挑戦確認"
_MEMORY_PHOTO_SAVE_MODAL_TITLE = "メモリーフォト保存確認"
_MEMORY_PHOTO_SAVE_PHRASES: tuple[str, ...] = (
    "フォトをメモリーとして保存",
    "選択したフォトをメモリー",
)
_TOP_HUD_LESSON_TARGET_RE = re.compile(
    r"(?:CLEAR|PERFECT)\s*.{0,2}で",
    re.IGNORECASE,
)

_SETUP_WIZARD_STEPS: tuple[tuple[str, str], ...] = (
    ("1.アイドル選択", "step1_idol"),
    ("2.サポート選択", "step2_support"),
    ("3.メモリー選択", "step3_memory"),
    ("4.開始確認", "step4_confirm"),
)

_RENTAL_PICKER_TITLES: tuple[str, ...] = (
    "レンタルサポート選択",
    "レンタルサポート",
    "レンタルメモリー選択",
    "レンタルメモリー",
    "サポートカード選択",
    "フレンド選択",
    "フレンドサポート",
)

_RENTAL_PICKER_CHROME: tuple[str, ...] = (
    "フォロー",
    "フォロワー",
    "ゲスト",
    "リスト更新",
    "絞り込み",
    "絞込",
    "サポートカード",
    "決定",
)

_RENTAL_PICKER_SKIP_EXACT: frozenset[str] = frozenset(
    _clean(w)
    for w in (
        "戻る",
        "キャンセル",
        "閉じる",
        "決定",
        "決定する",
        "リセット",
        "おまかせ",
        "絞り込み",
        "絞込",
        "ソート",
        "並び替え",
        "表示切替",
        "リスト更新",
        "更新",
        "フィルター",
        "レンタルサポート選択",
        "レンタルサポート",
        "レンタルメモリー選択",
        "レンタルメモリー",
        "サポートカード選択",
        "メモリー選択",
        "フレンド選択",
        "フレンドサポート",
        "レンタル",
        "レンタルのみ",
        "育成情報",
        "編成詳細",
        "すべて",
        "全て",
        "ボーカル",
        "ダンス",
        "ビジュアル",
        "アシスト",
        "Vo",
        "Da",
        "Vi",
        "選択中",
        "外す",
    )
)


def _detect_rental_picker_title(v: View, joined: str) -> str | None:
    """Return the matched header/cue when `v` is the support/memory friend rental picker."""
    if "レンタル可能" in joined or "スキルカード" in joined:
        return None
    for title in _RENTAL_PICKER_TITLES:
        if _clean(title) in joined:
            return title
    top_rental = next(
        (
            e for e in v.elements
            if e.centre[1] < 0.16 and "レンタル" in _clean(e.text)
        ),
        None,
    )
    if top_rental is not None:
        return top_rental.text.strip() or "レンタル"
    if "レンタル" in joined and any(_clean(w) in joined for w in _RENTAL_PICKER_CHROME):
        return "レンタル"
    return None

_POPUP_REWARD_MARKERS: tuple[str, ...] = (
    "メモリー効果",
    "を強化しました",
    "を獲得しました",
    "が強化されました",
    "獲得Pポイント",
    "タップして次",
    "タップで次",
    "合格条件",
)

_TAP_TO_NEXT_SUBSTRINGS: tuple[str, ...] = (
    "TAPで次",
    "タップで次",
    "タップして次",
    "TAPTONEXT",
)

_POST_PRODUCE_BANNER_MARKERS: tuple[str, ...] = (
    "親愛度",
    "プロデューサーLv",
    "ミッション達成",
    "獲得報酬",
)

_SUPPLY_GIFT_BANNER_MARKERS: tuple[str, ...] = (
    "Pドリンク獲得",
    "スキルカード獲得",
    "Pアイテム獲得",
    "Pポイント獲得",
    "支給品",
    "受け取る",
    "タップ",
)

_MEMORY_REVEAL_ABILITY_CUES: tuple[str, ...] = (
    "パラメータボーナス",
    "初期ボーカル",
    "初期ダンス",
    "初期ビジュアル",
    "初期Pポイント",
    "初期体力",
    "センス専用",
    "ロジック専用",
    "アノマリー専用",
    "レッスン開始",
    "試験開始",
    "の確率で",
    "メモリー",
    "MEMORY",
    "獲得スキルカード",
)

_RESULT_TERMINAL_PHRASES: tuple[str, ...] = (
    "プロデュース終了",
    "プロデュース完了",
)

_RESULT_ADVANCE_LABELS: frozenset[str] = frozenset(
    _clean(w).upper()
    for w in (
        "次へ",
        "生成",
        "生成する",
        "TAP",
        "TAPで次へ",
        "タップで次へ",
        "タップして次へ",
        "TAP TO NEXT",
        "決定",
        "OK",
        "閉じる",
    )
)


def _find_tap_to_next_el(v: View) -> El | None:
    """Return a `TAPで次へ` / `タップで次へ` / `タップして次へ` / `TAP TO NEXT` element (button or text)."""
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        ct = _clean(e.text).upper()
        if any(sub in ct for sub in _TAP_TO_NEXT_SUBSTRINGS):
            return e
    return None


def _find_supply_gift_target(v: View) -> El | None:
    """Return an explicit reward/gift banner element in the main body (`0.25 <= cy <= 0.80`).

    Never matches top-left header pills (`cy < 0.15`) or negative labels like `受け取らない`.
    """
    candidates = [
        e for e in v.elements
        if e.kind in ("button", "text", "icon", "tile")
        and e.state != "dim"
        and 0.25 <= e.centre[1] <= 0.80
        and "受け取らない" not in _clean(e.text)
    ]
    for marker in _SUPPLY_GIFT_BANNER_MARKERS:
        cm = _clean(marker)
        for e in candidates:
            if _clean(e.text) == cm:
                return e
    for marker in _SUPPLY_GIFT_BANNER_MARKERS:
        cm = _clean(marker)
        for e in candidates:
            if cm in _clean(e.text):
                return e
    return None


def _find_bottom_tap_el(v: View) -> El | None:
    """Return a centered bottom `TAP` prompt (`y >= 0.78`, `0.30 <= cx <= 0.70`)."""
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        if e.centre[1] < 0.78 or not (0.30 <= e.centre[0] <= 0.70):
            continue
        if _clean(e.text).upper() == "TAP":
            return e
    return None


_GEN_MEM_MODAL_CANCEL_LABELS: tuple[str, ...] = ("キャンセル", "いいえ")
_GEN_MEM_MODAL_CONFIRM_LABELS: tuple[str, ...] = (
    "購入",
    "購入する",
    "開始する",
    "破棄",
    "破棄する",
    "回復",
    "回復する",
    "交換",
    "交換する",
    "決定",
    "決定する",
    "はい",
    "OK",
    "実行",
    "実行する",
    "消費",
    "消費する",
    "削除",
    "削除する",
    "変換",
    "変換する",
)


def _find_bottom_next_el(v: View) -> El | None:
    """Return an enabled bottom `次へ` button (`y >= 0.82`)."""
    for e in v.elements:
        if e.kind != "button" or e.state == "dim":
            continue
        if _clean(e.text) != "次へ":
            continue
        if e.box[1] >= 0.82:
            return e
    return None


def _is_generated_memory_detail_view(v: View, joined: str) -> bool:
    """Return True for the end-of-produce Generated Memory Detail screen (`次へ` + summary cues, no modal)."""
    if any(e.kind == "dialog" for e in v.elements):
        return False
    has_cancel = any(
        any(c in _clean(e.text) for c in _GEN_MEM_MODAL_CANCEL_LABELS)
        for e in v.elements
    )
    has_confirm = any(
        any(c in _clean(e.text) for c in _GEN_MEM_MODAL_CONFIRM_LABELS)
        for e in v.elements
    )
    if has_cancel and has_confirm:
        return False
    if _find_bottom_next_el(v) is None:
        return False
    return (
        "獲得可能スキルカード" in joined
        or "プロデュース履歴" in joined
        or (
            "アビリティ" in joined
            and any(w in joined for w in ("メモリー一覧", "メモリーー覧", "再生成"))
        )
    )


def _is_produce_complete_view(v: View, joined: str) -> bool:
    """Return True for the end-of-produce `プロデュース完了` summary screen.

    RapidOCR splits the top-right header (`プロデュース` / `完了`) across two text elements
    and may drop the white-on-orange `→ 次へ` pill label at the bottom center.
    Also matches the `PLv` + `獲得アイテム` + `プロデュース履歴`/`プロデース履歴` layout.
    """
    if any(e.kind == "dialog" for e in v.elements):
        return False
    has_split_header = (
        any(
            e.centre[1] < 0.20 and e.centre[0] >= 0.40 and _clean(e.text) == "プロデュース"
            for e in v.elements
        )
        and any(
            e.centre[1] < 0.20 and e.centre[0] >= 0.40 and _clean(e.text) == "完了"
            for e in v.elements
        )
    )
    if has_split_header:
        return True
    has_history = any(w in joined for w in ("プロデュース履歴", "プロデース履歴"))
    if "PLV" in joined.upper() and "獲得アイテム" in joined and has_history:
        return True
    if "プロデュース完了" in joined and ("PLV" in joined.upper() or "獲得アイテム" in joined or has_history):
        return True
    return False


def _is_result_generate_label(label: str) -> bool:
    return _clean(label) in ("生成", "生成する")


def _is_result_advance_label(label: str) -> bool:
    """Return True when a `result` screen button advances to a follow-up screen rather than terminating."""
    ct = _clean(label).upper()
    return ct in _RESULT_ADVANCE_LABELS or any(sub in ct for sub in _TAP_TO_NEXT_SUBSTRINGS)


def _is_acquire_confirm_text(text: str) -> bool:
    """Return True for card/drink confirm buttons (`受け取る`, `獲得`, `獲得する`, `SELECT 獲得`), excluding guides/declines."""
    ct = _clean(text)
    if not ct or "ガイド" in ct or "ない" in ct:
        return False
    return any(w in ct for w in ("受け取る", "獲得する", "獲得"))


_OVERFLOW_REMAINING_RE = re.compile(r"あと\s*(\d+)\s*(?:個|つ)?\s*選択")
OVERFLOW_ROW_FALLBACK_Y: tuple[float, ...] = (0.367, 0.540, 0.660, 0.785)
# On `Pドリンク所持上限` (`44_pdrink_overflow.jpg`), each row spans x ∈ [0.076, 0.926]:
# left drink icon + `(i)` badge is x ∈ [0.08, 0.21] (opens `Pドリンク詳細` if tapped),
# effect text is x ∈ [0.22, 0.83], and the right selection checkbox is centered at x = 0.875.
OVERFLOW_ROW_TAP_X = 0.875

_OVERFLOW_EFFECT_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("スキルカード使用数追加", 140.0),
    ("使用数追加", 130.0),
    ("パラメータ上昇量増加", 85.0),
    ("パラメータ上昇量", 80.0),
    ("アイドル固有", 75.0),
    ("手札に移動", 65.0),
    ("絶好調", 60.0),
    ("集中", 55.0),
    ("好印象", 55.0),
    ("やる気", 55.0),
    ("消費体力減少", 45.0),
    ("元気", 40.0),
    ("好調", 35.0),
    ("体力回復", 30.0),
    ("スコア", 30.0),
    ("ドロー", 25.0),
    ("カードを引く", 25.0),
)


def _is_drink_overflow_screen(v: View, joined: str) -> bool:
    """Return True when the `Pドリンク所持上限` (3-slot overflow) modal is on screen."""
    if any(
        w in joined
        for w in (
            "Pドリンク所持数が上限",
            "保持しておくドリンク",
            "保持しておくドンク",
        )
    ):
        return True
    if "受け取ったドリンク" in joined and "手持ちのドリンク" in joined:
        return True
    if "保持しておく" in joined and "ドリンク" in joined and "残す" in joined:
        return True
    # On the 2-step `受け取るPドリンク` picker, selecting a drink while already holding 3
    # shows a red `Pドリンク所持上限` warning pill near the bottom `受け取る` button (y ≈ 0.86),
    # NOT the full-screen `Pドリンク所持上限` overflow modal (top header at y < 0.20, confirm `残す`).
    if "Pドリンク所持上限" in joined:
        has_receive_btn = any(
            e.kind == "button"
            and "受け取る" in _clean(e.text)
            and "受け取らない" not in _clean(e.text)
            and e.centre[1] >= 0.75
            for e in v.elements
        )
        has_top_header = any(
            "Pドリンク所持上限" in _clean(e.text) and e.centre[1] < 0.20
            for e in v.elements
        )
        if has_top_header and not has_receive_btn:
            return True
    return False


def _is_picker_modal_chrome(v: View, joined: str) -> bool:
    """Return True if the screen clearly shows a card/drink/P-item picker modal (never a battle)."""
    if _is_drink_overflow_screen(v, joined):
        return True
    if any(w in joined for w in ("再抽選", "カード除去", "力ード除去", "獲得ガイド")):
        return True
    for e in v.elements:
        ct = _clean(e.text)
        if e.kind == "button" and e.centre[1] >= 0.75 and _is_acquire_confirm_text(ct):
            return True
        if e.kind == "button" and e.centre[1] >= 0.78 and ct in ("チェンジ", "チェンジする"):
            return True
        if e.centre[1] < 0.12 and e.centre[0] < 0.45 and "チェンジ" in ct and "スキルカードが選択されていません" in joined:
            return True
        if e.centre[1] < 0.10 and e.centre[0] < 0.45 and "SELECT" in ct.upper() and "獲得" in ct:
            return True
    return False


def _has_battle_signal(v: View, joined: str) -> list[str]:
    # Card / drink / P-item picker modals (even when a selected card's description mentions
    # `ターンスキップ` / `ターン後` / `レッスン` / `パラメータ`) must NEVER trigger battle handoff.
    if _is_picker_modal_chrome(v, joined):
        return []

    cues: list[str] = []
    # Battle `SKIP` button sits on the right-middle edge (x >= 0.70, y in [0.45, 0.80]),
    # never top-right dialogue `スキップ` (y < 0.15) or card description text like `以降、ターンスキップ時、`.
    has_battle_skip = any(
        _clean(e.text).upper() in ("SKIP", "スキップ")
        and e.centre[0] >= 0.70
        and 0.45 <= e.centre[1] <= 0.80
        for e in v.elements
    )
    # Battle turn / target / rank counters live in the top HUD band (y < 0.28).
    top_hud_joined = " ".join(_clean(e.text) for e in v.elements if e.centre[1] < 0.28)
    has_turns = any(w in top_hud_joined for w in ("残りター", "残りターン", "残ター数", "残ターン"))
    has_lesson_target = (
        any(w in top_hud_joined for w in ("CLEARまで", "PERFECTまで", "クリア目標", "パーフェクト"))
        or bool(_TOP_HUD_LESSON_TARGET_RE.search(top_hud_joined))
    )
    has_rank_hud = bool(_BATTLE_RANK_RE.search(top_hud_joined))

    if has_battle_skip and road.in_battle(v):
        cues.append("road.in_battle")
    if has_lesson_target and (has_turns or has_battle_skip or "レジェンドボーナス" in joined):
        cues.append("battle_target")
    elif has_battle_skip and (has_turns or has_rank_hud or any(w in joined for w in ("ターン終了", "手札", "山札"))):
        cues.append("battle_hud+skip")
    elif has_battle_skip and has_rank_hud and any(w in joined for w in ("スコア", "ターン", "体力", "Pt")):
        cues.append("battle_rank+skip")
    elif has_turns and any(
        w in top_hud_joined
        for w in ("クリア", "CLEAR", "パーフェクト", "PERFECT", "スコア", "元気", "体力", "オーディション")
    ):
        cues.append("battle_turns+hud")
    elif has_turns and "レジェンドボーナス" in joined:
        cues.append("battle_turns+legend_bonus")
    return cues


def inspect_produce_screen(
    scene: Any,
    *,
    guard: ProduceGuard | None = None,
    post_produce: bool = False,
) -> ScreenInfo:
    """Classify a produce screen from `Scene` / `View` OCR with immediate `ProduceGuard` check."""
    danger = guard.classify(scene) if guard is not None else classify_danger(scene)
    v = _as_view(scene)
    texts = _all_texts(v)
    joined = " ".join(texts)

    # 1. Hard safety check ALWAYS runs first.
    if danger.dangerous:
        return ScreenInfo(
            kind="danger",
            danger=danger,
            cues=danger.categories,
            summary=f"DANGER ({', '.join(danger.categories)}): {danger.screen_summary}",
        )

    # 2. Setup confirmation / settings modals (rendered over a blurred wizard/card screen)
    #    and post-exam ranking result screens (`1st`..`6th` + `次へ`).
    #    Note: `ターン終了` / `夕ーン終了` must match as an actual modal title or confirm prompt
    #    (never card/drink effect descriptions like `以降、ターン終了時、集中+1`).
    modal_hits: list[str] = []
    for w in _SETUP_MODAL_TITLES:
        if w in _TURN_END_MODAL_TITLES:
            if any(
                _clean(e.text) in _TURN_END_MODAL_TITLES
                or (e.kind == "dialog" and _clean(w) in _clean(e.text))
                for e in v.elements
            ):
                if w not in modal_hits:
                    modal_hits.append(w)
        elif _clean(w) in joined:
            modal_hits.append(w)
    if not modal_hits and any(p in joined for p in _TURN_END_CONFIRM_PHRASES):
        modal_hits.append("ターン終了")
    if (
        not modal_hits
        and "再挑戦が可能ですが本当に終了しますか" in joined
        and "プロデュース終了" in joined
    ):
        modal_hits.append(_RETRY_CONFIRM_MODAL_TITLE)
    if (
        not modal_hits
        and any(p in joined for p in _MEMORY_PHOTO_SAVE_PHRASES)
        and "確認" in joined
    ):
        modal_hits.append(_MEMORY_PHOTO_SAVE_MODAL_TITLE)
    if modal_hits:
        return ScreenInfo("setup_modal", danger, tuple(modal_hits), f"setup modal ({modal_hits[0]})")

    # 3. In-battle lesson or exam screen -> hand off to battle loop.
    battle_cues = _has_battle_signal(v, joined)
    if battle_cues:
        return ScreenInfo("lesson_or_exam", danger, tuple(battle_cues), "in-battle lesson/exam")

    rank_rows = sum(
        1 for e in v.elements
        if _BATTLE_RANK_RE.search(_clean(e.text)) or re.search(r"\d[\d,]*\s*Pt", _clean(e.text), re.IGNORECASE)
    )
    has_exam_fail = "不合格" in joined
    has_exam_pass = any(_clean(e.text) == "合格" for e in v.elements)
    has_exam_ranking_chrome = (
        _find_any(v, ("次へ", "終了"), ("button",)) is not None
        or _find_any(v, ("ログ", "再挑戦"), ("button", "text")) is not None
        or "本日あと" in joined
        or has_exam_fail
        or has_exam_pass
    )
    if rank_rows >= 2 and has_exam_ranking_chrome:
        rank_cues = ["exam_ranking"]
        if has_exam_fail:
            rank_cues.append("不合格")
        elif has_exam_pass:
            rank_cues.append("合格")
        return ScreenInfo("exam_ranking", danger, tuple(rank_cues), "exam ranking result")
    if has_exam_fail and (rank_rows >= 1 or any(w in joined for w in ("再挑戦", "ログ", "Pt"))):
        return ScreenInfo("exam_ranking", danger, ("exam_ranking", "不合格"), "exam ranking result (不合格)")

    # 4. Produce result / evaluation / memory generation screen.
    #    Note: `01_hajime_rpm` / `02_hajime_legend` carry `P評価ランク実績` (`スキルカードP評価ラク`)
    #    — never misclassify scenario_select as `result`!
    result_words = (
        "プロデュース結果",
        "プロデュース完了",
        "最終プロデュース評価",
        "最終評価",
        "総合評価",
        "メモリー生成",
        "メモリー獲得",
        "メモリーにするフォト",
        "このフォトをアルバムに保存",
        "プロデュースリザルト",
        "最終試験結果",
    )
    res_hits = [w for w in result_words if _clean(w) in joined]
    if (
        not res_hits
        and "評価ランク" in joined
        and "P評価ランク" not in joined
        and "実績" not in joined
        and "定期公演" not in joined
    ):
        res_hits.append("評価ランク")
    if (
        not res_hits
        and "プロデュース終了" in joined
        and not any(w in joined for w in ("キャンセル", "再開", "戻る"))
    ):
        res_hits.append("プロデュース終了")
    joined_upper_res = joined.upper()
    has_memory_generate_btn = any(
        e.kind == "button" and _clean(e.text) in ("生成", "生成する")
        for e in v.elements
    )
    if not res_hits and has_memory_generate_btn and (
        "MEMORY" in joined_upper_res or "メモリー" in joined
    ):
        res_hits.extend(["MEMORY", "生成"])
    if (
        not res_hits
        and post_produce
        and any(e.centre[1] < 0.30 and _clean(e.text).upper() == "MEMORY" for e in v.elements)
        and not any(w in joined for w in ("メモリー選択", "メモリー編成", "定期公演"))
    ):
        res_hits.append("MEMORY")
    if not res_hits and _is_generated_memory_detail_view(v, joined):
        res_hits.extend(["generated_memory_detail", "次へ"])
    if not res_hits and _is_produce_complete_view(v, joined):
        res_hits.append("プロデュース完了")
    if not res_hits:
        bottom_tap_el = _find_bottom_tap_el(v)
        tap_to_next_res_el = _find_tap_to_next_el(v)
        has_memory_ability_cue = any(
            _clean(w).upper() in joined_upper_res for w in _MEMORY_REVEAL_ABILITY_CUES
        )
        is_non_result_context = (
            any(e.kind == "button" and _clean(e.text) in ("プロデュース", "プロデュース中") for e in v.elements)
            or "行動を選択" in joined
            or "定期公演" in joined
            or any("早送り" in _clean(e.text) for e in v.elements)
        )
        if not is_non_result_context:
            if bottom_tap_el is not None and (has_memory_ability_cue or post_produce):
                res_hits.append("TAP")
                if has_memory_ability_cue:
                    res_hits.append("memory_reveal")
            elif (
                tap_to_next_res_el is not None
                and has_memory_ability_cue
                and "判定" not in joined
                and not any(_clean(w) in joined for w in _POST_PRODUCE_BANNER_MARKERS)
            ):
                res_hits.append(tap_to_next_res_el.text.strip() or "TAPで次へ")
                res_hits.append("memory_reveal")
    if res_hits:
        return ScreenInfo("result", danger, tuple(res_hits), f"produce result ({', '.join(res_hits[:2])})")

    # 5. Produce setup wizard (`1.アイドル選択`, `2.サポート選択`, `3.メモリー選択`, `4.開始確認`)
    #    and its friend rental card picker (`レンタルサポート選択` / `サポートカード選択` / `レンタル`).
    for step_label, step_tag in _SETUP_WIZARD_STEPS:
        if _clean(step_label) in joined:
            return ScreenInfo("setup_wizard", danger, (step_label, step_tag), f"setup wizard ({step_label})")
    if rental_title := _detect_rental_picker_title(v, joined):
        return ScreenInfo("setup_wizard", danger, (rental_title, "rental_picker"), f"setup rental picker ({rental_title})")

    # 6. Pre-compute weekly schedule cues (filtering out top-left headers y < 0.15 and top-right
    #    advice bubbles y < 0.25 so `授業` header or `ダンスレッスンがおすすめです` never false-trigger).
    week_action_words = (
        "ボーカルレッスン",
        "ダンスレッスン",
        "ビジュアルレッスン",
        "Vo.レッスン",
        "Da.レッスン",
        "Vi.レッスン",
        "Vo.レッス",
        "Da.レッス",
        "Vi.レッス",
        "SPレッスン",
        "レジェンドレッスン",
        "追い込みレッスン",
        "おいこみレッスン",
        "特別指導",
        "特别指導",
        "お出かけ",
        "おでかけ",
        "相談",
        "授業",
        "活動支給",
        "休む",
        "中間試験",
        "最終試験",
    )
    week_action_els = [
        e for e in v.elements
        if e.centre[1] >= 0.25
        and not any(w in _clean(e.text) for w in _WEEK_NON_ACTION_MARKERS)
        and any(_clean(w) in _clean(e.text) for w in week_action_words)
    ]
    week_hits = []
    for e in week_action_els:
        ct = _clean(e.text)
        for w in week_action_words:
            if _clean(w) in ct and w not in week_hits:
                week_hits.append(w)
    non_consult_week_hits = [w for w in week_hits if w != "相談"]
    has_week_counter = bool(
        _MIDTERM_WEEKS_RE.search(joined)
        or _FINAL_WEEKS_RE.search(joined)
        or _REMAINING_WEEKS_RE.search(joined)
        or _WEEK_NUM_RE.search(joined)
        or "中間まで" in joined
        or "最終まで" in joined
    )
    has_schedule_prompt = "行動を選択" in joined or bool(
        has_week_counter and any(_clean(e.text) in ("SELECT", "SELEC") and e.centre[1] >= 0.75 for e in v.elements)
    )
    has_fast_forward = any("早送り" in _clean(e.text) for e in v.elements)
    looks_like_event_choices = has_fast_forward and bool(parse_event_screen(v).choices)

    # 7. Reward / memory / stat-gain / P-item acquisition / post-exam judgement / post-produce banners
    #    (dismissible with a safe tap; evaluated BEFORE `event_choice`).
    popup_hits = [w for w in _POPUP_REWARD_MARKERS if _clean(w) in joined]
    joined_upper = joined.upper()
    tap_next_el = _find_tap_to_next_el(v)
    if tap_next_el is not None:
        tap_cue = tap_next_el.text.strip() or "TAPで次へ"
        if tap_cue not in popup_hits:
            popup_hits.insert(0, tap_cue)
    elif any(sub in joined_upper for sub in _TAP_TO_NEXT_SUBSTRINGS):
        if "TAPで次へ" not in popup_hits:
            popup_hits.insert(0, "TAPで次へ")
    if (
        "判定" in joined
        and ("合格" in joined or "不合格" in joined)
        and not has_schedule_prompt
        and not week_action_els
    ):
        if "判定" not in popup_hits:
            popup_hits.append("判定")
        verdict = "不合格" if "不合格" in joined else "合格"
        if verdict not in popup_hits:
            popup_hits.append(verdict)
    has_home_produce_btn = any(
        e.kind == "button" and _clean(e.text) in ("プロデュース", "プロデュース中")
        for e in v.elements
    )
    is_post_produce_banner_context = (
        not has_schedule_prompt
        and not week_action_els
        and not has_fast_forward
        and not _is_picker_modal_chrome(v, joined)
        and not has_home_produce_btn
        and "定期公演" not in joined
        and "相談" not in joined
        and not any(w in joined for w in ("シナリオ選択", "難易度選択"))
    )
    if is_post_produce_banner_context:
        for w in _POST_PRODUCE_BANNER_MARKERS:
            if _clean(w).upper() in joined_upper and w not in popup_hits:
                popup_hits.append(w)
    if _STAT_GAIN_POPUP_RE.search(joined):
        popup_hits.append("stat_gain")
    receive_btn = next(
        (
            e for e in v.elements
            if e.kind == "button"
            and "受け取る" in _clean(e.text)
            and "受け取らない" not in _clean(e.text)
            and "一括" not in _clean(e.text)
            and e.centre[1] >= 0.75
        ),
        None,
    )
    has_produce_hud_bar = (
        any(w in joined for w in ("審査基準", "審查基準", "審査基准", "審查基准"))
        and bool(_STAMINA_RE.search(joined))
    )
    has_pitem_reveal_context = (
        not popup_hits
        and not has_schedule_prompt
        and not has_fast_forward
        and not week_action_els
        and receive_btn is None
        and not _is_picker_modal_chrome(v, joined)
        and not any(w in joined for w in ("相談を終了", "交換する", "キャンセル", "受け取らない", "定期公演"))
    )
    if has_pitem_reveal_context and (
        any(w in joined for w in _PITEM_POPUP_TRIGGER_PHRASES)
        or (has_produce_hud_bar and _extract_pitem_popup_name(v) is not None)
    ):
        popup_hits.append("pitem_popup")
    has_in_produce_hud = has_produce_hud_bar or (
        bool(_STAMINA_RE.search(joined))
        and any(
            e.centre[1] < 0.15
            and any(w in _clean(e.text) for w in ("授業", "中間まで", "最終まで", "お出かけ", "おでかけ", "相談"))
            for e in v.elements
        )
    )
    has_week_action_y20 = bool(week_action_els) or any(
        e.centre[1] >= 0.20
        and not any(w in _clean(e.text) for w in _WEEK_NON_ACTION_MARKERS)
        and any(_clean(w) in _clean(e.text) for w in week_action_words)
        for e in v.elements
    )
    _card_popup_exact_chrome = frozenset({
        "受け取る",
        "受け取らない",
        "獲得",
        "獲得する",
        "決定",
        "決定する",
        "キャンセル",
        "閉じる",
        "強化",
        "強化する",
        "削除",
        "削除する",
        "チェンジ",
        "チェンジする",
        "残す",
        "SELECT",
        "SELEC",
        "SKIP",
        "AUTO",
    })
    has_picker_or_battle_chrome = (
        any(
            w in joined
            for w in (
                "受け取る",
                "受け取らない",
                "スキルカード選択",
                "スキルカード獲得",
                "スキルカード強化",
                "スキルカード削除",
                "スキルカードチェンジ",
                "Pドリンク選択",
                "Pドリンク獲得",
                "Pアイテム選択",
                "Pアイテム獲得",
                "相談を終了",
                "交換する",
                "定期公演",
                "残りター",
                "残りターン",
                "残ター",
                "早送り",
                "スキップ",
                "オート",
                "ログ",
                "選択肢",
            )
        )
        or any(
            _clean(e.text).upper() in _card_popup_exact_chrome
            or (
                e.kind == "button"
                and e.centre[1] >= 0.78
                and any(w in _clean(e.text) for w in ("獲得", "決定", "キャンセル", "閉じる", "強化", "削除", "チェンジ"))
            )
            or ("SELECT" in _clean(e.text).upper() and (e.centre[1] < 0.20 or e.centre[1] >= 0.75))
            or (_clean(e.text) in ("手札", "山札") and (e.kind == "button" or e.centre[1] >= 0.80))
            for e in v.elements
        )
    )
    has_card_reveal_context = (
        not popup_hits
        and has_in_produce_hud
        and not has_schedule_prompt
        and not has_week_action_y20
        and not has_fast_forward
        and receive_btn is None
        and not _is_picker_modal_chrome(v, joined)
        and not _CARD_PICK_PROMPT_RE.search(joined)
        and not _DRINK_PICK_PROMPT_RE.search(joined)
        and not _PITEM_PICK_PROMPT_RE.search(joined)
        and not has_picker_or_battle_chrome
        and not _EVENT_DELTA_RE.search(joined)
        and not parse_event_screen(v).choices
    )
    if has_card_reveal_context:
        card_popup_name = _extract_card_popup_name(v)
        if card_popup_name is not None:
            has_centered_tile = any(
                e.kind == "tile" and 0.25 <= e.centre[0] <= 0.75 and 0.32 <= e.centre[1] <= 0.66
                for e in v.elements
            )
            has_new_badge = any(
                _clean(e.text).upper() == "NEW" and 0.50 <= e.centre[1] <= 0.82
                for e in v.elements
            )
            has_card_effect_cue = any(
                p in _clean(e.text)
                for e in v.elements
                if 0.56 <= e.centre[1] <= 0.85
                for p in _CARD_POPUP_EFFECT_PHRASES
            )
            if (
                (has_centered_tile or has_new_badge or has_card_effect_cue)
                and len({c.name for c in parse_card_offers(v).candidates}) <= 1
            ):
                popup_hits.append("card_popup")
    supply_header = next(
        (
            w for e in v.elements
            if e.centre[1] < 0.15 and e.centre[0] < 0.40
            for w in ("活動支給", "差し入れ")
            if w in _clean(e.text)
        ),
        None,
    )
    has_body_button_or_dialog = any(
        e.kind == "dialog" or (e.kind == "button" and 0.25 <= e.centre[1] < 0.90)
        for e in v.elements
    )
    if (
        not popup_hits
        and supply_header is not None
        and has_produce_hud_bar
        and not has_schedule_prompt
        and not has_fast_forward
        and not week_action_els
        and receive_btn is None
        and not has_body_button_or_dialog
        and not _is_picker_modal_chrome(v, joined)
        and not _CARD_PICK_PROMPT_RE.search(joined)
        and not _DRINK_PICK_PROMPT_RE.search(joined)
        and not _PITEM_PICK_PROMPT_RE.search(joined)
    ):
        popup_hits.append(supply_header)
    if popup_hits and not has_schedule_prompt:
        return ScreenInfo("popup_reward", danger, tuple(popup_hits), f"reward popup ({popup_hits[0]})")

    looks_like_week_schedule = not looks_like_event_choices and (
        has_schedule_prompt
        or (has_week_counter and bool(non_consult_week_hits))
        or (has_week_counter and "相談" in week_hits and "相談を終了" not in joined and "交換する" not in joined)
        or len(non_consult_week_hits) >= 2
        or (len(non_consult_week_hits) >= 1 and "相談" in week_hits and "相談を終了" not in joined and "交換する" not in joined)
        or any(w in non_consult_week_hits for w in ("レジェンドレッスン", "追い込みレッスン", "おいこみレッスン", "中間試験", "最終試験"))
    )

    # 8. Consult hub vs upgrade_pick / delete_pick sub-screens & confirm modals.
    is_consult_exit_confirm = any(w in joined for w in _CONSULT_EXIT_CONFIRM_MARKERS)
    is_consult_exchange_confirm = "交換確認" in joined and "Pポイント" in joined
    is_delete_confirm_modal = "スキルカードを削除しますか" in joined
    is_upgrade_confirm_modal = "スキルカードを強化しますか" in joined

    top_left_texts = [_clean(e.text) for e in v.elements if e.centre[1] < 0.09 and e.centre[0] < 0.45]
    top_left_picker_texts = [_clean(e.text) for e in v.elements if e.centre[1] < 0.12 and e.centre[0] < 0.45]
    bottom_btn_texts = [_clean(e.text) for e in v.elements if e.kind == "button" and e.centre[1] >= 0.80]
    has_cancel_bottom = any("キャンセル" in t for t in bottom_btn_texts)
    picker_title_upgrade = any("強化" in t and "相談" not in t for t in top_left_texts)
    picker_title_delete = any("削除" in t and "相談" not in t for t in top_left_texts)
    picker_title_change = any("チェンジ" in t and "相談" not in t for t in top_left_picker_texts)
    picker_btn_upgrade = any(t in ("強化", "強化する") for t in bottom_btn_texts)
    picker_btn_delete = any(t in ("削除", "削除する") for t in bottom_btn_texts)
    picker_btn_change = any(t in ("チェンジ", "チェンジする") for t in bottom_btn_texts)
    has_deck_tiles = any(e.kind == "tile" and e.centre[1] >= 0.25 for e in v.elements)
    has_change_picker_body = (
        has_deck_tiles
        or "スキルカードが選択されていません" in joined
        or "スキルカードチェンジ" in joined
        or "チェンジするスキルカード" in joined
    )

    if is_delete_confirm_modal or (has_cancel_bottom and (picker_title_delete or picker_btn_delete) and not is_consult_exchange_confirm and not is_consult_exit_confirm):
        return ScreenInfo("delete_pick", danger, ("スキルカード削除",), "card delete picker")

    if is_upgrade_confirm_modal or (has_cancel_bottom and (picker_title_upgrade or picker_btn_upgrade) and not is_consult_exchange_confirm and not is_consult_exit_confirm):
        return ScreenInfo("upgrade_pick", danger, ("スキルカード強化",), "card upgrade picker")

    if (
        (picker_title_change or picker_btn_change)
        and has_change_picker_body
        and not danger.in_consult_shop
        and not any("相談" in t for t in top_left_picker_texts)
        and not is_consult_exchange_confirm
        and not is_consult_exit_confirm
    ):
        return ScreenInfo("change_pick", danger, ("スキルカードチェンジ",), "card change picker")

    if is_consult_exit_confirm:
        cue = "特別指導終了確認" if ("特別指導終了確認" in joined or "特別指導を終了" in joined) else "相談終了確認"
        return ScreenInfo("consult", danger, (cue,), f"in-produce {cue}")

    if is_consult_exchange_confirm:
        return ScreenInfo("consult", danger, ("交換確認",), "in-produce 相談 exchange confirmation")

    has_consult_exchange = (
        "Pポイントと交換" in joined
        or "カスタマイズするスキルカード" in joined
        or ("交換する" in joined and ("強化" in joined or "削除" in joined or "リフレッシ" in joined))
        or (any("特別指導" in t for t in top_left_texts) and "カスタマイズ" in joined and "終了" in joined)
    )
    consult_menu_flags = {
        "upgrade": "スキルカード強化" in joined or (has_consult_exchange and "強化" in joined),
        "delete": "スキルカード削除" in joined or (has_consult_exchange and "削除" in joined),
        "exchange": any(w in joined for w in ("スキルカード交換", "スキルカードチェンジ", "交換する")),
        "drink_buy": "Pドリンク購入" in joined,
        "card_buy": "スキルカード購入" in joined,
        "exit": any(w in joined for w in ("相談を終了", "相談終了")) or (has_consult_exchange and "終了" in joined),
    }
    consult_menu_count = sum(1 for on in consult_menu_flags.values() if on)

    upgrade_explicit = any(w in joined for w in ("強化するスキルカード", "強化対象")) or (
        "強化確認" in joined
        and not has_consult_exchange
        and not picker_title_delete
        and not picker_btn_delete
        and not any("相談" in t for t in top_left_texts)
    )
    delete_explicit = any(w in joined for w in ("削除するスキルカード", "削除対象", "削除確認"))

    if upgrade_explicit or (consult_menu_flags["upgrade"] and consult_menu_count == 1 and not consult_menu_flags["exit"] and not has_consult_exchange):
        return ScreenInfo("upgrade_pick", danger, ("スキルカード強化",), "card upgrade picker")

    if delete_explicit or (consult_menu_flags["delete"] and consult_menu_count == 1 and not consult_menu_flags["exit"] and not has_consult_exchange):
        return ScreenInfo("delete_pick", danger, ("スキルカード削除",), "card delete picker")

    if not looks_like_week_schedule and (
        has_consult_exchange
        or (danger.in_consult_shop and (consult_menu_count >= 1 or any(w in joined for w in ("購入", "消費P", "スキルカード", "Pドリンク", "交換する"))))
        or ("相談" in joined and (consult_menu_count >= 2 or consult_menu_flags["exit"]))
        or (consult_menu_count >= 2 and ("Pポイント" in joined or "相談" in joined))
    ):
        cues = tuple(k for k, on in consult_menu_flags.items() if on) or ("相談",)
        return ScreenInfo("consult", danger, cues, "in-produce 相談 shop")

    # 8b. Generic confirmation dialog with side-by-side `キャンセル` (left) + primary/active
    #     confirm (`休む` / `決定` / `獲得` / `開始する` / `交換` / `実行` / `進む` / `はい` / `OK`)
    #     on the right (e.g. `休み確認`, `レジェンドスキルカード獲得確認` even when OCR corrupts
    #     the modal title over `SELECT 獲得`).
    active_bottom = [e for e in v.elements if e.kind == "button" and e.state != "dim" and e.centre[1] >= 0.78]
    modal_cancel_left = next(
        (e for e in active_bottom if e.centre[0] < 0.50 and "キャンセル" in _clean(e.text)),
        None,
    )
    modal_confirm_right = next(
        (
            e for e in active_bottom
            if e.centre[0] >= 0.50
            and _clean(e.text) in (
                "休む",
                "決定",
                "決定する",
                "獲得",
                "獲得する",
                "開始する",
                "挑戦する",
                "交換",
                "交換する",
                "強化",
                "強化する",
                "削除",
                "削除する",
                "チェンジ",
                "チェンジする",
                "実行",
                "実行する",
                "進む",
                "はい",
                "OK",
            )
        ),
        None,
    )
    if modal_cancel_left is not None and modal_confirm_right is not None:
        has_dialog_el = any(e.kind == "dialog" for e in v.elements)
        has_confirm_copy = any(w in joined for w in ("確認", "しますか", "次回以降表示しない"))
        if has_dialog_el or has_confirm_copy or modal_confirm_right.state == "primary":
            return ScreenInfo(
                "setup_modal",
                danger,
                ("confirm_dialog",),
                f"confirmation modal (キャンセル+{modal_confirm_right.text})",
            )

    # 9. P-drink / P-item pick / swap / overflow modal (check before card_pick when `Pドリンク`/`Pアイテム` is explicit).
    if _is_drink_overflow_screen(v, joined):
        return ScreenInfo("drink_pick", danger, ("Pドリンク所持上限",), "P-drink overflow (select 3 to keep)")

    has_card_chrome = any(w in joined for w in ("獲得ガイド", "カード除去", "力ード除去", "再抽選"))

    pitem_pick_words = ("受け取るPアイテム", "Pアイテム選択", "Pアイテム獲得")
    pitem_hits = [w for w in pitem_pick_words if _clean(w) in joined]
    if not pitem_hits and _PITEM_PICK_PROMPT_RE.search(joined):
        pitem_hits.append("受け取るPアイテム")
    if pitem_hits:
        return ScreenInfo("drink_pick", danger, tuple(pitem_hits), "P-item pick")

    drink_pick_words = (
        "Pドリンク選択", "Pドリンク獲得", "Pドリンク交換", "獲得するPドリンク", "Pドリンク入れ替え", "受け取るPドリンク",
    )
    drink_hits = [w for w in drink_pick_words if _clean(w) in joined]
    if not drink_hits and (_DRINK_PICK_PROMPT_RE.search(joined) or _DRINK_SKIP_PROMPT_RE.search(joined)):
        drink_hits.append("受け取るPドリンク")
    if drink_hits:
        return ScreenInfo("drink_pick", danger, tuple(drink_hits), "P-drink pick")

    # 10. Card pick modal (3 skill cards + optional skip / reroll / remove / 獲得ガイド,
    #     or post-midterm `SELECT 獲得` 5-card picker).
    card_pick_words = (
        "スキルカード選択", "スキルカード獲得", "獲得するスキルカード", "スキルカードチェンジ",
        "カード獲得", "獲得ガイド", "カード除去", "力ード除去",
    )
    card_hits = [w for w in card_pick_words if _clean(w) in joined]
    if not card_hits and _CARD_PICK_PROMPT_RE.search(joined):
        card_hits.append("受け取るスキルカード")
    if not card_hits and receive_btn is not None and "再抽選" in joined:
        card_hits.append("受け取る+再抽選")
    has_select_acquire_header = any(
        e.centre[1] < 0.10 and e.centre[0] < 0.45 and "SELECT" in _clean(e.text).upper() and "獲得" in _clean(e.text)
        for e in v.elements
    )
    acquire_btn = next(
        (
            e for e in v.elements
            if e.kind == "button"
            and e.centre[1] >= 0.78
            and _is_acquire_confirm_text(e.text)
            and "獲得" in _clean(e.text)
        ),
        None,
    )
    if not card_hits and has_select_acquire_header:
        card_hits.append("SELECT 獲得")
    if not card_hits and acquire_btn is not None:
        cp_check = parse_card_offers(v)
        if cp_check.candidates or cp_check.selected_name:
            card_hits.append("獲得+card")
    if card_hits:
        return ScreenInfo("card_pick", danger, tuple(card_hits), "skill card pick")

    # 10b. Headerless selected 2-step picker modals: once an item is selected, the prompt
    #      `受け取る〇〇を選んでください。` is replaced by the item's name & effect description
    #      while the bottom `受け取る` button becomes enabled (`primary`).
    if receive_btn is not None or ("受け取る" in joined and not has_card_chrome):
        if not has_card_chrome:
            dp_recv = parse_drink_offers(v)
            if dp_recv.candidates or (dp_recv.selected_name and not dp_recv.is_pitem):
                return ScreenInfo("drink_pick", danger, ("受け取る+drink",), "P-drink pick")
        cp_recv = parse_card_offers(v)
        if cp_recv.candidates or cp_recv.selected_name:
            return ScreenInfo("card_pick", danger, ("受け取る+card",), "skill card pick")
        if (
            receive_btn is not None
            and not has_card_chrome
            and not any(w in joined for w in ("プレゼント", "ミッション", "一括"))
        ):
            has_produce_hud = (
                any(
                    w in joined
                    for w in ("中間試験", "最終試験", "審査基準", "審查基準", "審査基准", "審查基准", "中間まで", "最終まで")
                )
                or _parse_stamina_from_elements(v)[0] is not None
            )
            has_modal_preview = any(
                e.kind == "text" and 0.34 <= e.centre[1] <= 0.62 and len(_clean(e.text)) >= 2
                for e in v.elements
            )
            if has_produce_hud or (receive_btn.state == "primary" and has_modal_preview):
                return ScreenInfo("drink_pick", danger, ("受け取る+pitem",), "P-item pick")

    # 11. Weekly schedule screen.
    if looks_like_week_schedule:
        cues = tuple((["remaining_weeks"] if has_week_counter else []) + week_hits[:4])
        return ScreenInfo("week_schedule", danger, cues, f"weekly schedule ({', '.join(cues[:3])})")

    # Fallback check for unlabelled card/drink pick modals (matched catalogue names + skip/reroll/confirm).
    if any(w in joined for w in ("スキップ", "再抽選", "獲得", "受け取らない", "受け取る", "決定")):
        card_matches = parse_card_offers(v).candidates
        if len(card_matches) >= 2:
            return ScreenInfo("card_pick", danger, tuple(c.name for c in card_matches[:3]), "skill card pick (by cards)")
        drink_matches = parse_drink_offers(v).candidates
        if len(drink_matches) >= 2:
            return ScreenInfo("drink_pick", danger, tuple(d.name for d in drink_matches[:3]), "P-drink pick (by drinks)")

    # 12. Scenario selection / difficulty (レジェンド) / produce setup screens.
    scenario_words = (
        "定期公演",
        "『初』",
        "HAJIME",
        "レジェンド",
        "LEGEND",
        "シナリオ選択",
        "難易度選択",
        "プロデュース開始",
        "プロデュース再開",
        "サポートカード編成",
        "メモリー編成",
        "フレンド選択",
        "プロデュース設定",
    )
    scen_hits = [w for w in scenario_words if _clean(w) in joined]
    if scen_hits:
        return ScreenInfo("scenario_select", danger, tuple(scen_hits), f"scenario/setup ({scen_hits[0]})")

    # 13. Home / produce lobby.
    if v.is_home or (
        "プロデュース" in joined
        and any(w in joined for w in ("ホーム", "アイドル", "コンテスト", "ミッション", "プレゼント", "活動費", "お仕事"))
    ):
        return ScreenInfo("lobby", danger, ("プロデュース",), "home / produce lobby")

    # 14. Produce event dialogue / choice screen.
    event_controls = [w for w in ("早送り", "スキップ", "SKIP", "オート", "AUTO", "ログ") if _clean(w) in joined]
    has_event_choices = bool(_EVENT_DELTA_RE.search(joined)) or ("選択肢" in joined) or bool(parse_event_screen(v).choices)
    if event_controls or has_event_choices:
        cues = tuple(event_controls or (["event_choice"] if has_event_choices else []))
        return ScreenInfo("event_choice", danger, cues, "produce event / dialogue")

    return ScreenInfo("unknown", danger, (), f"unclassified scene ({danger.screen_summary})")


def classify_produce_screen(
    scene: Any,
    *,
    guard: ProduceGuard | None = None,
    post_produce: bool = False,
) -> str:
    """Return the canonical produce screen label for `scene` (one of `SCREEN_TYPES`)."""
    return inspect_produce_screen(scene, guard=guard, post_produce=post_produce).kind


# ───────────────────────────── weekly schedule parser ─────────────────────────────

@dataclass
class WeekOption:
    """One actionable weekly schedule option with tap target coordinates."""
    kind: str  # lesson, oikomi, rest, consult, allowance, outing, class, exam
    stat: str | None  # vo, da, vi, or None
    sp: bool
    label: str
    box: tuple[float, float, float, float]
    point: tuple[float, float]
    el: El
    stamina_cost: int | None = None
    expected_gain: float | None = None

    def to_pick_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "kind": self.kind,
            "stat": self.stat,
            "sp": self.sp,
            "label": self.label,
            "point": [round(self.point[0], 4), round(self.point[1], 4)],
            "box": [round(x, 4) for x in self.box],
        }
        if self.stamina_cost is not None:
            d["stamina_cost"] = self.stamina_cost
        if self.expected_gain is not None:
            d["expected_gain"] = self.expected_gain
        return d


@dataclass
class WeekStatus:
    """Parsed weekly HUD status and available schedule buttons (defaults to 初 レジェンド)."""
    week: int | None = None
    total_weeks: int = LEGEND_TOTAL_WEEKS
    midterm_week: int = LEGEND_MIDTERM_WEEK
    weeks_remaining: int | None = None
    weeks_to_exam: int | None = None
    phase: str = "unknown"  # midterm | final | unknown
    stamina: int | None = None
    max_stamina: int | None = None
    p_points: int | None = None
    stats: dict[str, int | None] = field(default_factory=lambda: {"vo": None, "da": None, "vi": None})
    options: list[WeekOption] = field(default_factory=list)
    next_is_oikomi: bool = False
    next_is_exam: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "week": self.week,
            "total_weeks": self.total_weeks,
            "midterm_week": self.midterm_week,
            "weeks_remaining": self.weeks_remaining,
            "weeks_to_exam": self.weeks_to_exam,
            "phase": self.phase,
            "stamina": self.stamina,
            "max_stamina": self.max_stamina,
            "p_points": self.p_points,
            "stats": dict(self.stats),
            "next_is_oikomi": self.next_is_oikomi,
            "next_is_exam": self.next_is_exam,
            "options": [o.to_pick_dict() for o in self.options],
        }

    def to_status_dict(self, state: ProduceState | None = None) -> dict[str, Any]:
        """Build a `produce_pick.recommend_week_action` status dict for 初 レジェンド."""
        base_stats = state.stats if state is not None else {"vo": 0, "da": 0, "vi": 0}
        merged_stats = {
            k: int(self.stats[k]) if self.stats.get(k) is not None else int(base_stats.get(k, 0))
            for k in ("vo", "da", "vi")
        }
        status: dict[str, Any] = {
            "week": self.week if self.week is not None else (state.week if state is not None else 1),
            "total_weeks": self.total_weeks,
            "midterm_week": self.midterm_week,
            "stat_caps": dict(LEGEND_STAT_CAPS),
            "stamina": self.stamina if self.stamina is not None else (state.stamina if state is not None else 30),
            "max_stamina": (
                self.max_stamina
                if self.max_stamina is not None
                else (state.max_stamina if state is not None else 40)
            ),
            "p_points": self.p_points if self.p_points is not None else (state.p_points if state is not None else 0),
            "stats": merged_stats,
            "next_is_oikomi": self.next_is_oikomi,
            "next_is_exam": self.next_is_exam,
        }
        if self.weeks_to_exam is not None:
            status["weeks_to_exam"] = self.weeks_to_exam
        if state is not None:
            status["difficulty"] = state.difficulty
            if state.idol:
                status["idol"] = state.idol
            status["stat_weights"] = dict(state.stat_weights)
            status["drinks"] = list(state.drinks)
            status["deck"] = list(state.deck)
        else:
            status["difficulty"] = DEFAULT_DIFFICULTY
        return status

    def to_pick_options(self) -> list[dict[str, Any]]:
        return [o.to_pick_dict() for o in self.options if o.kind != "exam"]

    def exam_option(self) -> WeekOption | None:
        return next((o for o in self.options if o.kind == "exam"), None)


def _detect_stat_token(text: str) -> str | None:
    ct = _clean(text)
    low = ct.lower()
    if "ボーカル" in ct or re.search(r"(?<![a-z])vo(?![a-z])", low):
        return "vo"
    if "ダンス" in ct or re.search(r"(?<![a-z])da(?![a-z])", low):
        return "da"
    if "ビジュアル" in ct or re.search(r"(?<![a-z])vi(?![a-z])", low):
        return "vi"
    return None


def _parse_ppoints_from_elements(v: View) -> int | None:
    # 1. Explicit `所持Pポイント 180` / `Pポイント 180` / `180 Pポイント`.
    for e in v.elements:
        ct = _clean(e.text)
        if m := _PPOINT_LABEL_RE.search(ct):
            return int(m.group(1))
        if m := _PPOINT_TRAILING_RE.search(ct):
            return int(m.group(1))

    # 2. Separate label (`Pポイント`) + adjacent numeric box.
    for e in v.elements:
        ct = _clean(e.text)
        if ct in ("Pポイント", "所持Pポイント", "Ppt"):
            near_nums = [
                other for other in v.elements
                if other is not e and _PURE_INT_RE.fullmatch(_clean(other.text)) and e.near(other, 0.16)
            ]
            if near_nums:
                closest = min(near_nums, key=lambda o: abs(o.centre[0] - e.centre[0]) + abs(o.centre[1] - e.centre[1]))
                return int(_clean(closest.text))

    # 3. Real top-center P-coin HUD counter (pure integer directly under stamina bar, x in [0.38, 0.63], y in [0.06, 0.115]).
    for e in v.elements:
        ct = _clean(e.text)
        if _PURE_INT_RE.fullmatch(ct):
            cx, cy = e.centre
            if 0.38 <= cx <= 0.63 and 0.06 <= cy <= 0.115:
                return int(ct)

    # 4. Compact HUD `180P` or `P 180` in the top bar (y < 0.35, avoiding item prices in 相談 shop).
    for e in sorted(v.elements, key=lambda x: x.centre[1]):
        if e.centre[1] >= 0.35:
            continue
        ct = _clean(e.text)
        if "PLV" in ct.upper() or "AP" in ct.upper() or "SP" in ct.upper() or "PT" in ct.upper():
            continue
        if m := _PRICE_P_RE.search(ct):
            return int(m.group(1))
        if m := _PPOINT_SHORT_RE.search(ct):
            return int(m.group(1))
    return None


def _parse_stamina_from_elements(v: View) -> tuple[int | None, int | None]:
    # Prefer an element explicitly mentioning 体力, else top HUD cur/max with realistic bounds.
    candidates: list[tuple[int, int, int]] = []  # (priority, cur, max)
    for e in v.elements:
        ct = _clean(e.text)
        m = _STAMINA_RE.search(ct)
        if not m:
            continue
        cur, mx = int(m.group(1)), int(m.group(2))
        if not (0 <= cur <= mx <= 250 and mx >= 10):
            continue
        prio = 0
        if "体力" in ct:
            prio = 3
        elif e.centre[1] < 0.35:
            prio = 2
        else:
            prio = 1
        candidates.append((prio, cur, mx))
    if candidates:
        candidates.sort(key=lambda t: t[0], reverse=True)
        _, cur, mx = candidates[0]
        return cur, mx

    # Separate `体力` label + adjacent `cur/max` element.
    for e in v.elements:
        if "体力" in _clean(e.text):
            for other in v.elements:
                if other is e or not e.near(other, 0.18):
                    continue
                if m := _STAMINA_RE.search(_clean(other.text)):
                    cur, mx = int(m.group(1)), int(m.group(2))
                    if 0 <= cur <= mx <= 250 and mx >= 10:
                        return cur, mx
    return None, None


def _parse_stats_from_elements(v: View) -> dict[str, int | None]:
    stats: dict[str, int | None] = {"vo": None, "da": None, "vi": None}
    # Pass 1: inline `Vo 350` / `ボーカル 350` (skipping lesson action labels).
    for e in v.elements:
        ct = _clean(e.text)
        if "レッスン" in ct or "試験" in ct:
            continue
        for key, pat in _STAT_INLINE_PATTERNS.items():
            if stats[key] is None and (m := pat.search(ct)):
                val = int(m.group(1))
                if 0 <= val <= 3500:
                    stats[key] = val

    # Pass 2: label element (`Vo`/`ボーカル`, `Da`/`ダンス`, `Vi`/`ビジュアル`) + nearby numeric box.
    for key, labels in _STAT_LABEL_EXACT.items():
        if stats[key] is not None:
            continue
        for e in v.elements:
            ct = _clean(e.text).upper()
            if ct not in labels:
                continue
            # Prefer numbers directly right or slightly below the stat label.
            near_nums = []
            for other in v.elements:
                if other is e:
                    continue
                oct_ = _clean(other.text)
                if not _PURE_INT_RE.fullmatch(oct_):
                    continue
                val = int(oct_)
                if not (0 <= val <= 3500):
                    continue
                dx = other.centre[0] - e.centre[0]
                dy = other.centre[1] - e.centre[1]
                if -0.04 <= dx <= 0.22 and -0.03 <= dy <= 0.08:
                    near_nums.append((abs(dx) + abs(dy), val))
            if near_nums:
                near_nums.sort(key=lambda t: t[0])
                stats[key] = near_nums[0][1]
                break

    # Pass 3: real 3-column Vo/Da/Vi stat rings without text labels (numbers above `/3000` or `13000` cap).
    if any(stats[k] is None for k in ("vo", "da", "vi")):
        cap_els = [
            e for e in v.elements
            if 0.24 <= e.centre[1] <= 0.68
            and any(tok in _clean(e.text) for tok in ("/3000", "13000", "3000", "/1500", "/1800"))
        ]
        if cap_els:
            cap_y = sum(e.centre[1] for e in cap_els) / len(cap_els)
            col_bounds = (
                ("vo", 0.15, 0.39),
                ("da", 0.39, 0.60),
                ("vi", 0.60, 0.85),
            )
            for key, x_lo, x_hi in col_bounds:
                if stats[key] is not None:
                    continue
                cands: list[tuple[float, int]] = []
                for e in v.elements:
                    cx, cy = e.centre
                    if not (x_lo <= cx < x_hi and cap_y - 0.14 <= cy <= cap_y - 0.01):
                        continue
                    ct = _clean(e.text)
                    if "%" in ct or "％" in ct:
                        continue
                    # Extract a stat number from e.g. `205` or `/3000 205` (ignoring `3000` / `13000` / `000`).
                    for m in re.finditer(r"(?<!\d)(\d{1,4})(?!\d)", ct):
                        tok = m.group(1)
                        val = int(tok)
                        if val in (3000, 1500, 1800) or val > 3500:
                            continue
                        if len(tok) >= 2 and tok.startswith("0"):
                            continue
                        if ct.startswith("/") and m.start() == 1:
                            continue
                        cands.append((abs(cy - (cap_y - 0.05)), val))
                if cands:
                    cands.sort(key=lambda t: t[0])
                    stats[key] = cands[0][1]
    return stats


def _classify_week_button(e: El, sp_badges: Sequence[El], all_els: Sequence[El]) -> WeekOption | None:
    ct = _clean(e.text)
    if not ct:
        return None
    # Skip top HUD headers (e.g. `授業` badge at y=0.07) and top-right advice bubbles (`ダンスレッスンがおすすめです`).
    if e.centre[1] < 0.25:
        return None
    low = ct.lower()
    # Skip non-action HUD headers and card/item-effect lines like `残り8週`, `レッスン中1回`, `活動支給・差し入れ選択時`.
    if any(w in ct for w in _WEEK_NON_ACTION_MARKERS):
        return None

    kind: str | None = None
    stat = _detect_stat_token(ct)
    is_legend_lesson = "レジェンドレッスン" in ct
    sp = is_legend_lesson or ("sp" in low) or any(e.near(b, 0.14) for b in sp_badges)

    if "中間試験" in ct or "最終試験" in ct:
        kind = "exam"
        stat = None
        sp = False
    elif "追い込み" in ct or "おいこみ" in ct:
        kind = "oikomi"
        sp = False
    elif "レッスン" in ct or "レッス" in ct:
        kind = "lesson"
    elif "特別指導" in ct or "特别指導" in ct:
        # Legend-specific coaching/customisation node: behaves like 相談 (uses Pポイント, 0 stamina).
        kind = "consult"
        stat = None
        sp = False
    elif "お出かけ" in ct or "おでかけ" in ct:
        kind = "outing"
        stat = None
        sp = False
    elif ct == "相談" or "相談" == ct.strip():
        kind = "consult"
        stat = None
        sp = False
    elif "授業" in ct:
        kind = "class"
        sp = False
    elif "活動支給" in ct:
        kind = "allowance"
        stat = None
        sp = False
    elif "休む" in ct:
        kind = "rest"
        stat = None
        sp = False

    if kind is None:
        return None

    # If an SP/Legendレッスン button lacks Vo/Da/Vi in its own text, check for a nearby stat label.
    if kind in ("lesson", "oikomi") and stat is None:
        for other in all_els:
            if other is e or not e.near(other, 0.14):
                continue
            st = _detect_stat_token(other.text)
            if st is not None:
                stat = st
                break

    cost = (
        0 if kind in ("rest", "consult", "allowance", "outing", "exam", "oikomi")
        else 4 if kind == "class"
        else (10 if is_legend_lesson else 8 if sp else 7) if kind == "lesson"
        else None
    )
    expected_gain = (
        220.0 if is_legend_lesson
        else 140.0 if (kind == "lesson" and sp)
        else 80.0 if kind == "lesson"
        else 260.0 if kind == "oikomi"
        else None
    )
    return WeekOption(
        kind=kind,
        stat=stat,
        sp=sp,
        label=e.text.strip(),
        box=e.box,
        point=e.centre,
        el=e,
        stamina_cost=cost,
        expected_gain=expected_gain,
    )


def parse_week_status(
    scene: Any,
    *,
    total_weeks: int = LEGEND_TOTAL_WEEKS,
    midterm_week: int = LEGEND_MIDTERM_WEEK,
) -> WeekStatus:
    """Parse weekly HUD counters (week, stamina, P-points, Vo/Da/Vi) and schedule buttons."""
    v = _as_view(scene)
    ws = WeekStatus(total_weeks=total_weeks, midterm_week=midterm_week)

    joined = " ".join(_all_texts(v))
    if m := _MIDTERM_WEEKS_RE.search(joined):
        rem_exam = int(m.group(1) or m.group(2))
        ws.phase = "midterm"
        ws.weeks_to_exam = rem_exam
        ws.week = max(1, midterm_week - rem_exam)
        ws.weeks_remaining = max(0, total_weeks - ws.week)
    elif m := _FINAL_WEEKS_RE.search(joined):
        rem_exam = int(m.group(1) or m.group(2))
        ws.phase = "final"
        ws.weeks_to_exam = rem_exam
        ws.week = max(1, total_weeks - rem_exam)
        ws.weeks_remaining = rem_exam
    elif m := _REMAINING_WEEKS_RE.search(joined):
        rem = int(m.group(1))
        ws.weeks_remaining = rem
        ws.week = max(1, total_weeks - rem)
        ws.phase = "midterm" if ws.week <= midterm_week else "final"
        ws.weeks_to_exam = (midterm_week - ws.week) if ws.week < midterm_week else max(0, total_weeks - ws.week)
    elif m := _WEEK_NUM_RE.search(joined):
        wk = int(m.group(1) or m.group(2))
        ws.week = wk
        ws.weeks_remaining = max(0, total_weeks - wk)
        ws.phase = "midterm" if wk <= midterm_week else "final"
        ws.weeks_to_exam = (midterm_week - wk) if wk < midterm_week else max(0, total_weeks - wk)
    elif "明日は最終試験" in joined:
        ws.phase = "final"
        ws.week = max(1, total_weeks - 1)
        ws.weeks_to_exam = max(0, total_weeks - ws.week)
        ws.weeks_remaining = max(0, total_weeks - ws.week)
    elif "明日は中間試験" in joined:
        ws.phase = "midterm"
        ws.week = max(1, midterm_week - 1)
        ws.weeks_to_exam = max(0, midterm_week - ws.week)
        ws.weeks_remaining = max(0, total_weeks - ws.week)

    ws.stamina, ws.max_stamina = _parse_stamina_from_elements(v)
    ws.p_points = _parse_ppoints_from_elements(v)
    ws.stats = _parse_stats_from_elements(v)

    # Identify standalone SP badges so adjacent lesson buttons get `sp=True`.
    sp_badges = [
        e for e in v.elements
        if _clean(e.text).upper() in ("SP", "SP発生", "SPレッスン")
    ]

    raw_opts: list[WeekOption] = []
    for e in v.elements:
        if e.kind not in ("button", "text", "icon"):
            continue
        opt = _classify_week_button(e, sp_badges, v.elements)
        if opt is not None:
            raw_opts.append(opt)

    # Deduplicate overlapping detections (prefer `button` elements and entries with stat/SP).
    dedup: list[WeekOption] = []
    for opt in sorted(raw_opts, key=lambda o: (o.el.kind != "button", not o.sp, o.stat is None)):
        dup = False
        for prev in dedup:
            same_spot = abs(opt.point[0] - prev.point[0]) < 0.08 and abs(opt.point[1] - prev.point[1]) < 0.08
            same_action = opt.kind == prev.kind and opt.stat == prev.stat and opt.sp == prev.sp
            if same_spot or (same_action and opt.kind not in ("lesson", "oikomi")):
                dup = True
                break
        if not dup:
            dedup.append(opt)
    dedup.sort(key=lambda o: (round(o.point[1], 2), round(o.point[0], 2)))
    ws.options = dedup

    if ws.weeks_to_exam is not None:
        ws.next_is_exam = ws.weeks_to_exam == 1 and not any(o.kind == "exam" for o in dedup)
        # In 定期公演『初』, 追い込みレッスン occurs 1 week before 中間試験 / 最終試験.
        ws.next_is_oikomi = ws.weeks_to_exam == 2 and not any(o.kind == "oikomi" for o in dedup)
    return ws


# ───────────────────────────── card / drink / consult / event parsers ─────────────────────────────

@dataclass
class OfferCandidate:
    """One skill card or P-drink candidate detected on screen."""
    name: str
    raw_text: str
    match_score: float
    box: tuple[float, float, float, float]
    point: tuple[float, float]
    el: El
    price: int | None = None
    kind: str = "card"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "raw_text": self.raw_text,
            "match_score": self.match_score,
            "point": [round(self.point[0], 4), round(self.point[1], 4)],
            "box": [round(x, 4) for x in self.box],
            "price": self.price,
            "kind": self.kind,
        }


@dataclass
class CardPickScreen:
    candidates: list[OfferCandidate] = field(default_factory=list)
    skip_el: El | None = None
    confirm_el: El | None = None
    reroll_el: El | None = None
    recommended_el: El | None = None
    selected_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [c.to_dict() for c in self.candidates],
            "can_skip": self.skip_el is not None,
            "has_confirm": self.confirm_el is not None,
            "confirm_enabled": self.confirm_el is not None and self.confirm_el.state != "dim",
            "has_reroll": self.reroll_el is not None,
            "has_recommended": self.recommended_el is not None,
            "selected_name": self.selected_name,
        }


@dataclass
class OverflowDrinkRow:
    index: int
    section: str  # "received" | "held"
    text: str
    point: tuple[float, float]
    selected: bool = False
    drink_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "section": self.section,
            "text": self.text,
            "point": [round(self.point[0], 4), round(self.point[1], 4)],
            "selected": self.selected,
            "drink_name": self.drink_name,
        }


@dataclass
class DrinkPickScreen:
    candidates: list[OfferCandidate] = field(default_factory=list)
    skip_el: El | None = None
    confirm_el: El | None = None
    replace_els: list[El] = field(default_factory=list)
    slot_count: int = 3
    is_pitem: bool = False
    selected_name: str | None = None
    is_overflow: bool = False
    overflow_rows: list[OverflowDrinkRow] = field(default_factory=list)
    remaining_select: int | None = None
    receive_blocked_by_cap: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [c.to_dict() for c in self.candidates],
            "can_skip": self.skip_el is not None,
            "has_confirm": self.confirm_el is not None,
            "confirm_enabled": self.confirm_el is not None and self.confirm_el.state != "dim",
            "replace_slots": len(self.replace_els),
            "slot_count": self.slot_count,
            "is_pitem": self.is_pitem,
            "selected_name": self.selected_name,
            "is_overflow": self.is_overflow,
            "overflow_rows": [r.to_dict() for r in self.overflow_rows],
            "remaining_select": self.remaining_select,
            "receive_blocked_by_cap": self.receive_blocked_by_cap,
        }


@dataclass
class ConsultScreen:
    p_points: int | None = None
    cards: list[OfferCandidate] = field(default_factory=list)
    drinks: list[OfferCandidate] = field(default_factory=list)
    upgrade_el: El | None = None
    delete_el: El | None = None
    exchange_el: El | None = None
    exit_el: El | None = None
    confirm_el: El | None = None
    upgrade_cost: int | None = None
    delete_cost: int | None = None
    selected_name: str | None = None
    is_exchange_confirm: bool = False
    is_exit_confirm: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "p_points": self.p_points,
            "cards": [c.to_dict() for c in self.cards],
            "drinks": [d.to_dict() for d in self.drinks],
            "can_upgrade": self.upgrade_el is not None,
            "can_delete": self.delete_el is not None,
            "can_exchange": self.exchange_el is not None,
            "can_exit": self.exit_el is not None,
            "has_confirm": self.confirm_el is not None,
            "confirm_enabled": self.confirm_el is not None and self.confirm_el.state == "primary",
            "selected_name": self.selected_name,
            "is_exchange_confirm": self.is_exchange_confirm,
            "is_exit_confirm": self.is_exit_confirm,
            "upgrade_cost": self.upgrade_cost,
            "delete_cost": self.delete_cost,
        }


@dataclass
class EventScreen:
    choices: list[El] = field(default_factory=list)
    selected_choice: El | None = None
    skip_el: El | None = None
    fast_forward_el: El | None = None
    advance_el: El | None = None
    choice_tooltips: dict[int, str] = field(default_factory=dict)
    tooltip_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "choices": [e.text for e in self.choices],
            "selected_choice": self.selected_choice.text if self.selected_choice is not None else None,
            "choice_tooltips": {str(k): v for k, v in self.choice_tooltips.items()},
            "tooltip_text": self.tooltip_text,
            "has_skip": self.skip_el is not None,
            "has_fast_forward": self.fast_forward_el is not None,
            "has_advance": self.advance_el is not None,
        }


def _inline_price(target: El | None) -> int | None:
    """Extract an inline P-point cost from a button label like `強化 ? 100` or `削除 100`."""
    if target is None:
        return None
    ct = _clean(target.text)
    if m := _PRICE_P_RE.search(ct):
        return int(m.group(1))
    nums = [int(m.group(0)) for m in re.finditer(r"\d{2,4}", ct)]
    for n in reversed(nums):
        if 10 <= n <= 500:
            return n
    return None


def _nearby_price(v: View, target: El) -> int | None:
    """Find a P-point price (`50P`, `100P`, SALE `P 50 35`, inline `強化 100`, or numeric tag directly below/right)."""
    if (inline := _inline_price(target)) is not None:
        return inline
    best: tuple[float, float, int] | None = None  # (dist_y, -x, val) to prefer rightmost sale price on same row
    for other in v.elements:
        if other is target:
            continue
        ct = _clean(other.text)
        m = _PRICE_P_RE.search(ct)
        val: int | None = None
        if m:
            val = int(m.group(1))
        elif _PURE_INT_RE.fullmatch(ct):
            n = int(ct)
            if 10 <= n <= 500:
                val = n
        elif ct.startswith("P"):
            # Handle SALE labels like `P 50 35` -> take the rightmost sale price `35`.
            nums = [int(x) for x in re.findall(r"\d{2,4}", ct) if 10 <= int(x) <= 500]
            if nums:
                val = nums[-1]
        if val is None:
            continue
        dx = abs(other.centre[0] - target.centre[0])
        dy = other.centre[1] - target.centre[1]
        if dx <= 0.16 and -0.04 <= dy <= 0.14:
            # Group by rounded y-distance so two prices on the same row (`100` then `70`) pick the rightmost sale price.
            key = (round(abs(dy), 2), -other.centre[0] if dx <= 0.12 else dx, val)
            if best is None or key[:2] < best[:2]:
                best = key
    return best[2] if best is not None else None


def _extract_offers(
    v: View,
    names: Sequence[str],
    *,
    kind: str,
    with_prices: bool = False,
) -> list[OfferCandidate]:
    found: list[OfferCandidate] = []
    seen_spots: list[tuple[float, float]] = []
    for e in sorted(v.elements, key=lambda x: (round(x.centre[1], 2), round(x.centre[0], 2))):
        if e.kind == "dialog":
            continue
        matched, score = match_catalogue_name(e.text, names)
        if matched is None:
            continue
        pt = e.centre
        if any(abs(pt[0] - sx) < 0.05 and abs(pt[1] - sy) < 0.05 for sx, sy in seen_spots):
            continue
        seen_spots.append(pt)
        price = _nearby_price(v, e) if with_prices else None
        found.append(OfferCandidate(
            name=matched,
            raw_text=e.text.strip(),
            match_score=score,
            box=e.box,
            point=pt,
            el=e,
            price=price,
            kind=kind,
        ))
    return found


_SOLD_OUT_MARKERS: tuple[str, ...] = ("交換済", "交换済", "SOLDOUT", "SOLD", "売り切れ", "売切")


def _is_sold_out_el(v: View, target: El) -> bool:
    """Return True if `target` is dimmed or overlaid with a SOLD OUT / 交換済 marker."""
    if target.state == "dim":
        return True
    ct = _clean(target.text).upper()
    if any(m in ct for m in _SOLD_OUT_MARKERS):
        return True
    tx, ty = target.centre
    for other in v.elements:
        if other is target:
            continue
        oct_ = _clean(other.text).upper()
        if not any(m in oct_ for m in _SOLD_OUT_MARKERS):
            continue
        if abs(other.centre[0] - tx) <= 0.10 and abs(other.centre[1] - ty) <= 0.08:
            return True
    return False


def _slot_key(point: Sequence[float]) -> list[int]:
    return [round(float(point[0]) * 10), round(float(point[1]) * 10)]


_PICKER_SKIP_EXACT: tuple[str, ...] = (
    "スキップ",
    "skip",
    "受け取らない",
    "獲得しない",
)


def _find_bottom_cancel(v: View) -> El | None:
    """Find an explicit bottom-row `キャンセル` button (used only for upgrade/delete pickers)."""
    for e in v.elements:
        if e.kind not in ("button", "text") or e.centre[1] < 0.72:
            continue
        stripped = _clean(e.text).lstrip("×✕Xx ").strip()
        if stripped == "キャンセル":
            return e
    return None


def _find_picker_skip(v: View, *, extra: Sequence[str] = ()) -> El | None:
    """Find a real bottom-row skip/decline button on a card/drink picker.

    Strictly requires `y >= 0.72` and an exact standalone label (or `len <= 8` button)
    so card effect lines like `以降、ターンスキップ時、` never false-match as skip.
    """
    exact = {_clean(w).lower() for w in (*_PICKER_SKIP_EXACT, *extra)}
    matches: list[tuple[int, int, int, float, El]] = []
    for e in v.elements:
        if e.kind not in ("button", "text") or e.centre[1] < 0.72:
            continue
        raw_clean = _clean(e.text)
        stripped = raw_clean.lstrip("×✕Xx□☐☑✓✔[] ").strip()
        low = stripped.lower()
        if not low:
            continue
        is_exact = low in exact
        is_short_btn = (
            e.kind == "button"
            and len(stripped) <= 8
            and any(w in low for w in exact)
            and not any(m in raw_clean for m in ("ターン", "以降", "効果", "使用"))
        )
        is_decline_checkbox = (
            e.kind == "text"
            and 0.74 <= e.centre[1] <= 0.81
            and len(stripped) <= 8
            and "受け取らない" in low
        )
        if is_exact or is_short_btn or is_decline_checkbox:
            state_rank = 0 if e.state == "primary" else (1 if e.state != "dim" else 2)
            matches.append(
                (0 if is_exact else 1, 0 if e.kind == "button" else 1, state_rank, -round(e.centre[1], 3), e)
            )
    if not matches:
        return None
    matches.sort(key=lambda t: t[:4])
    return matches[0][4]


def parse_card_offers(scene: Any, *, card_names: Sequence[str] | None = None) -> CardPickScreen:
    """Parse candidate skill cards and action buttons on a card-pick / upgrade / delete screen."""
    v = _as_view(scene)
    names = tuple(card_names) if card_names is not None else _card_names()
    all_cands = _extract_offers(v, names, kind="card", with_prices=False)
    # On live `SELECT 獲得` / 強化 / 削除 pickers, the top preview pane (`y < 0.30`) echoes the
    # currently selected card (tapping it opens `スキルカード詳細`!). Real selectable grid cards
    # live below `y >= 0.30`.
    preview_cands = [c for c in all_cands if c.point[1] < 0.30]
    grid_cands = [c for c in all_cands if c.point[1] >= 0.30]

    # Prefer bottom-row confirm buttons (`y >= 0.78`) so the top-left `SELECT 獲得` / `強化` / `削除` / `チェンジ`
    # header pill is never mistaken for confirm.
    bottom_btns = [e for e in v.elements if e.kind == "button" and e.centre[1] >= 0.78]
    confirm_words = ("受け取る", "獲得する", "獲得", "強化する", "削除する", "チェンジする", "決定する", "決定", "強化", "削除", "チェンジ")
    confirm_el = next(
        (e for w in confirm_words for e in bottom_btns if _clean(e.text) == _clean(w)),
        None,
    )
    if confirm_el is None:
        # Handle merged OCR like `SELECT 獲得` on the bottom confirm button (excluding guides/declines).
        confirm_el = next(
            (
                e for w in ("受け取る", "獲得する", "獲得", "強化する", "削除する", "チェンジする", "チェンジ", "決定する", "決定")
                for e in bottom_btns
                if _clean(w) in _clean(e.text)
                and "ガイド" not in _clean(e.text)
                and "ない" not in _clean(e.text)
            ),
            None,
        )
    if confirm_el is None:
        non_header_btns = [
            e for e in v.elements
            if e.kind == "button" and not (e.centre[1] < 0.12 and e.centre[0] < 0.45)
        ]
        confirm_el = next(
            (
                e for w in ("受け取る", "獲得する", "獲得", "強化する", "削除する", "チェンジする", "チェンジ", "決定する", "決定")
                for e in non_header_btns
                if _clean(e.text) == _clean(w)
            ),
            None,
        )

    selected_name: str | None = None
    if preview_cands:
        selected_name = preview_cands[0].name
    elif confirm_el is not None and confirm_el.state == "primary" and len(grid_cands) == 1:
        selected_name = grid_cands[0].name

    # Never expose top-preview-box cards (`y < 0.30`) as tappable candidates when a bottom confirm
    # button is present — tapping the preview pane opens `スキルカード詳細` instead of selecting!
    if grid_cands:
        cands = grid_cands
    elif confirm_el is not None and confirm_el.centre[1] >= 0.78:
        cands = []
    else:
        cands = all_cands

    return CardPickScreen(
        candidates=cands,
        skip_el=_find_picker_skip(v),
        confirm_el=confirm_el,
        reroll_el=_find_any(v, ("再抽選", "引き直す"), ("button", "text")),
        recommended_el=_find_any(v, ("おすすめ",), ("button", "text")),
        selected_name=selected_name,
    )


def _extract_picker_selected_title(v: View) -> str | None:
    """Extract the centered preview title text (e.g. `はつぼしメダル(橙)`) from a selected 2-step picker modal."""
    cands = [
        e for e in v.elements
        if e.kind == "text" and 0.35 <= e.centre[1] <= 0.43 and 0.20 <= e.centre[0] <= 0.80
    ]
    cands.sort(key=lambda e: (e.centre[1], abs(e.centre[0] - 0.5)))
    for e in cands:
        txt = e.text.strip()
        if txt and not _is_ui_or_effect_text(txt):
            return txt
    return None


def _score_overflow_row_text(text: str) -> float:
    """Heuristic priority score for a `Pドリンク所持上限` row's effect description."""
    ct = _clean(text)
    if not ct:
        return 0.0
    score = 0.0
    matched_extra_play = False
    for kw, weight in _OVERFLOW_EFFECT_WEIGHTS:
        if kw in ct:
            if kw == "使用数追加" and matched_extra_play:
                continue
            if kw == "パラメータ上昇量" and "パラメータ上昇量増加" in ct:
                continue
            if kw == "スキルカード使用数追加":
                matched_extra_play = True
            score += weight
    return score


def _parse_overflow_drink_rows(
    v: View,
    names: Sequence[str],
    *,
    confirm_el: El | None = None,
) -> list[OverflowDrinkRow]:
    """Parse the 4 rows (1 received + 3 held) of the `Pドリンク所持上限` modal."""
    recv_hdr = _find_any(v, ("受け取ったドリンク",), ("text", "button"))
    held_hdr = _find_any(v, ("手持ちのドリンク",), ("text", "button"))
    recv_bottom = (recv_hdr.box[1] + recv_hdr.box[3]) if recv_hdr is not None else 0.295
    held_top = held_hdr.box[1] if held_hdr is not None else 0.445
    held_bottom = (held_hdr.box[1] + held_hdr.box[3]) if held_hdr is not None else 0.473
    bottom_limit = (confirm_el.box[1] - 0.01) if confirm_el is not None else 0.855

    # Selected rows render with a warm yellow fill, which vision detects as a wide button (`w >= 0.65`).
    selected_bands: list[tuple[float, float, list[str]]] = []
    for e in v.elements:
        if (
            e.kind == "button"
            and e.box[2] >= 0.65
            and recv_bottom - 0.02 <= e.centre[1] <= bottom_limit
        ):
            y1 = e.box[1]
            y2 = e.box[1] + e.box[3]
            texts = [_clean(e.text)] if _clean(e.text) else []
            for other in v.elements:
                if other is e or other.kind not in ("text", "button"):
                    continue
                if other.box[0] < 0.15:
                    continue
                if y1 - 0.005 <= other.centre[1] <= y2 + 0.005:
                    ot = _clean(other.text)
                    if ot and ot not in texts:
                        texts.append(ot)
            selected_bands.append((y1, y2, texts))

    def _in_selected_band(cy: float) -> bool:
        return any(y1 - 0.005 <= cy <= y2 + 0.005 for y1, y2, _ in selected_bands)

    raw_rows: list[tuple[float, str, str, bool]] = []
    for y1, y2, texts in selected_bands:
        cy = (y1 + y2) / 2.0
        section = "received" if cy < held_top else "held"
        raw_rows.append((cy, section, " ".join(texts), True))

    # Unselected received drink row (between `受け取ったドリンク` and `手持ちのドリンク`).
    recv_els = [
        e for e in v.elements
        if e.kind in ("text", "button")
        and e.box[0] >= 0.15
        and recv_bottom <= e.centre[1] < held_top - 0.005
        and not _in_selected_band(e.centre[1])
        and _clean(e.text)
    ]
    if recv_els:
        recv_els.sort(key=lambda e: (e.box[1], e.box[0]))
        y1 = min(e.box[1] for e in recv_els)
        y2 = max(e.box[1] + e.box[3] for e in recv_els)
        raw_rows.append(((y1 + y2) / 2.0, "received", " ".join(_clean(e.text) for e in recv_els), False))

    # Unselected held drink rows (between `手持ちのドリンク` and `残す`).
    held_els = [
        e for e in v.elements
        if e.kind in ("text", "button")
        and e.box[0] >= 0.15
        and held_bottom <= e.centre[1] < bottom_limit
        and not _in_selected_band(e.centre[1])
        and _clean(e.text)
    ]
    held_els.sort(key=lambda e: (e.box[1], e.box[0]))
    clusters: list[list[El]] = []
    for e in held_els:
        if not clusters:
            clusters.append([e])
            continue
        prev_bottom = max(item.box[1] + item.box[3] for item in clusters[-1])
        if e.box[1] - prev_bottom > 0.030:
            clusters.append([e])
        else:
            clusters[-1].append(e)
    for cl in clusters:
        y1 = min(e.box[1] for e in cl)
        y2 = max(e.box[1] + e.box[3] for e in cl)
        raw_rows.append(((y1 + y2) / 2.0, "held", " ".join(_clean(e.text) for e in cl), False))

    # Fill any missing standard slot positions if OCR omitted a row entirely.
    for idx, fy in enumerate(OVERFLOW_ROW_FALLBACK_Y):
        if not any(abs(cy - fy) < 0.055 for cy, _, _, _ in raw_rows):
            raw_rows.append((fy, "received" if idx == 0 else "held", "", False))

    raw_rows.sort(key=lambda item: item[0])
    rows: list[OverflowDrinkRow] = []
    for i, (cy, section, text, selected) in enumerate(raw_rows):
        matched = match_catalogue_name(text, names) if text else None
        rows.append(
            OverflowDrinkRow(
                index=i,
                section=section,
                text=text,
                point=(OVERFLOW_ROW_TAP_X, round(cy, 4)),
                selected=selected,
                drink_name=matched[0] if matched is not None else None,
            )
        )
    return rows


def parse_drink_offers(scene: Any, *, drink_names: Sequence[str] | None = None) -> DrinkPickScreen:
    """Parse candidate P-drinks (or P-items) and action buttons on a P-drink / P-item pick / swap / overflow screen."""
    v = _as_view(scene)
    names = tuple(drink_names) if drink_names is not None else _drink_names()
    joined = " ".join(_all_texts(v))
    is_overflow = _is_drink_overflow_screen(v, joined)
    if is_overflow:
        confirm_el = _find_any(v, ("残す", "決定する", "決定", "交換する", "交換"), ("button",))
        rem_m = _OVERFLOW_REMAINING_RE.search(joined)
        remaining_select = int(rem_m.group(1)) if rem_m else None
        overflow_rows = _parse_overflow_drink_rows(v, names, confirm_el=confirm_el)
        return DrinkPickScreen(
            candidates=_extract_offers(v, names, kind="drink", with_prices=False),
            skip_el=None,
            confirm_el=confirm_el,
            replace_els=[],
            slot_count=len(overflow_rows),
            is_pitem=False,
            selected_name=None,
            is_overflow=True,
            overflow_rows=overflow_rows,
            remaining_select=remaining_select,
        )
    replace_els = [
        e for e in v.elements
        if e.kind == "button" and any(w in _clean(e.text) for w in ("入れ替え", "交換", "破棄して獲得"))
    ]
    new_badges = [
        e for e in v.elements
        if _clean(e.text) == "NEW" and 0.58 <= e.centre[1] <= 0.66
    ]
    slot_count = 2 if len(new_badges) == 2 and all(0.32 <= b.centre[0] <= 0.68 for b in new_badges) else 3
    all_cands = _extract_offers(v, names, kind="drink", with_prices=False)
    bottom_btns = [e for e in v.elements if e.kind == "button" and e.centre[1] >= 0.78]
    confirm_words = ("受け取る", "獲得する", "獲得", "交換する", "交換", "決定する", "決定")
    confirm_el = next(
        (e for w in confirm_words for e in bottom_btns if _clean(e.text) == _clean(w)),
        None,
    )
    if confirm_el is None:
        confirm_el = next(
            (
                e for w in confirm_words
                for e in bottom_btns
                if _clean(w) in _clean(e.text)
                and "ガイド" not in _clean(e.text)
                and "ない" not in _clean(e.text)
            ),
            None,
        )
    if confirm_el is None:
        cand_confirm = _find_any(v, confirm_words, ("button",))
        if cand_confirm is not None and "ない" not in _clean(cand_confirm.text):
            confirm_el = cand_confirm
    if confirm_el is None:
        confirm_el = next(
            (
                e for e in v.elements
                if e.kind == "text"
                and e.centre[1] >= 0.78
                and "受け取る" in _clean(e.text)
                and "受け取らない" not in _clean(e.text)
            ),
            None,
        )
    has_receive_confirm = (
        confirm_el is not None
        and "受け取る" in _clean(confirm_el.text)
        and "受け取らない" not in _clean(confirm_el.text)
        and confirm_el.centre[1] >= 0.75
    )
    # On the real 2-step `受け取るPドリンク` picker, the top preview pane (`kind == "text"`,
    # `0.34 <= y <= 0.56`) echoes the currently selected drink (tapping it opens `Pドリンク詳細`!).
    # Keep it as `selected_name` and exclude it from clickable `candidates`.
    tile_cands = [c for c in all_cands if c.el.kind == "tile"]
    preview_cands = [c for c in all_cands if c.el.kind == "text" and 0.34 <= c.point[1] <= 0.56]
    if tile_cands:
        candidates = tile_cands
    elif has_receive_confirm and preview_cands:
        candidates = [c for c in all_cands if c not in preview_cands]
    else:
        candidates = all_cands

    explicit_pitem = (
        any(w in joined for w in ("受け取るPアイテム", "Pアイテム選択", "Pアイテム獲得", "Pアイテム"))
        or bool(_PITEM_PICK_PROMPT_RE.search(joined))
    )
    explicit_drink = (
        any(w in joined for w in ("Pドリンク", "Pドリン", "ドリンク"))
        or bool(_DRINK_PICK_PROMPT_RE.search(joined))
        or bool(_DRINK_SKIP_PROMPT_RE.search(joined))
    )
    confirm_receive_primary = has_receive_confirm and confirm_el is not None and confirm_el.state == "primary"
    confirm_receive_enabled = has_receive_confirm and confirm_el is not None and (
        confirm_el.state == "primary"
        or (confirm_el.state != "dim" and bool(preview_cands))
    )
    has_bottom_cap_pill = any(
        "Pドリンク所持上限" in _clean(e.text) and e.centre[1] >= 0.80
        for e in v.elements
    )
    receive_blocked_by_cap = (
        has_receive_confirm
        and confirm_el is not None
        and confirm_el.state == "dim"
        and has_bottom_cap_pill
    )
    is_pitem = explicit_pitem or (not explicit_drink and not all_cands and confirm_receive_primary)
    selected_name: str | None = preview_cands[0].name if (preview_cands and (tile_cands or has_receive_confirm)) else None
    if selected_name is None and confirm_receive_enabled:
        selected_name = (
            _extract_picker_selected_title(v)
            if is_pitem
            else (candidates[0].name if candidates else _extract_picker_selected_title(v))
        )
    return DrinkPickScreen(
        candidates=[] if explicit_pitem else candidates,
        skip_el=_find_picker_skip(v, extra=("破棄",)),
        confirm_el=confirm_el,
        replace_els=replace_els,
        slot_count=slot_count,
        is_pitem=is_pitem,
        selected_name=selected_name,
        receive_blocked_by_cap=receive_blocked_by_cap,
    )


def _fallback_consult_item_price(kind: str, name: str) -> int | None:
    """Fall back to `produce_master.consult_cost` using item rarity when OCR misses a shop price."""
    db = rulelang.drink_db() if kind == "drink" else rulelang.card_db()
    rarity = str((db.get(name) or {}).get("rarity") or "SR").upper()
    cost = produce_master.consult_cost(kind, rarity=rarity)
    if cost is None and rarity == "N":
        cost = produce_master.consult_cost(kind, rarity="R")
    return cost


def parse_consult_screen(
    scene: Any,
    *,
    card_names: Sequence[str] | None = None,
    drink_names: Sequence[str] | None = None,
    upgrade_count: int = 0,
    delete_count: int = 0,
) -> ConsultScreen:
    """Parse the in-produce 相談 shop (Pポイント balance, services, purchasable cards & drinks)."""
    v = _as_view(scene)
    c_names = tuple(card_names) if card_names is not None else _card_names()
    d_names = tuple(drink_names) if drink_names is not None else _drink_names()
    joined = " ".join(_all_texts(v))

    is_exit_confirm = any(w in joined for w in _CONSULT_EXIT_CONFIRM_MARKERS)
    is_exchange_confirm = "交換確認" in joined and "Pポイント" in joined

    if is_exit_confirm:
        bottom = sorted(
            (
                e
                for e in v.elements
                if e.kind == "button"
                and e.centre[1] >= 0.82
                and e.centre[0] >= 0.45
                and e.state != "dim"
                and "終了確認" not in _clean(e.text)
                and "キャンセル" not in _clean(e.text)
                and "いいえ" not in _clean(e.text)
            ),
            key=lambda e: (e.state != "primary", -e.centre[0]),
        )
        confirm_el = next(
            (
                e
                for w in ("終了する", "決定", "決定する", "はい", "終了")
                for e in bottom
                if _clean(e.text) == _clean(w)
            ),
            None,
        ) or next((e for e in bottom if e.state == "primary"), None)
        return ConsultScreen(
            p_points=_parse_ppoints_from_elements(v),
            confirm_el=confirm_el,
            is_exit_confirm=True,
        )

    if "カスタマイズするスキルカード" in joined or ("特別指導" in joined and "カスタマイズ" in joined and "終了" in joined):
        exit_el = _find_consult_exit(v, ("終了", "戻る"))
        return ConsultScreen(
            p_points=_parse_ppoints_from_elements(v),
            exit_el=exit_el,
        )

    if is_exchange_confirm:
        bottom = [e for e in v.elements if e.kind == "button" and e.centre[1] >= 0.78 and e.state != "dim"]
        confirm_el = next(
            (e for w in ("交換", "交換する", "購入", "決定", "はい") for e in bottom if _clean(e.text) == _clean(w)),
            None,
        ) or next((e for e in bottom if e.state == "primary"), None)
        return ConsultScreen(
            p_points=_parse_ppoints_from_elements(v),
            confirm_el=confirm_el,
            is_exchange_confirm=True,
        )

    upgrade_el = _find_exact_or_contains(v, ("スキルカード強化",), ("button", "text"))
    if upgrade_el is None:
        upgrade_el = next(
            (
                e for e in v.elements
                if e.kind == "button" and 0.65 <= e.centre[1] <= 0.82
                and "強化" in _clean(e.text) and "削除" not in _clean(e.text)
            ),
            None,
        )
    if upgrade_el is not None and _is_sold_out_el(v, upgrade_el):
        upgrade_el = None

    delete_el = _find_exact_or_contains(v, ("スキルカード削除",), ("button", "text"))
    if delete_el is None:
        delete_el = next(
            (
                e for e in v.elements
                if e.kind == "button" and 0.65 <= e.centre[1] <= 0.82
                and "削除" in _clean(e.text) and "強化" not in _clean(e.text)
            ),
            None,
        )
    if delete_el is not None and _is_sold_out_el(v, delete_el):
        delete_el = None

    exchange_el = _find_exact_or_contains(v, ("スキルカード交換", "スキルカードチェンジ"), ("button", "text"))
    exit_el = _find_consult_exit(v, ("相談を終了", "相談終了", "終了", "戻る"))
    confirm_el = _find_exact_or_contains(v, ("交換する", "購入する", "購入", "決定する", "決定", "はい"), ("button",))

    # Extract currently previewed item name from the top preview box (`y < 0.27`), if any.
    selected_name: str | None = None
    for e in sorted(v.elements, key=lambda x: (x.kind != "text", round(x.centre[1], 2), round(x.centre[0], 2))):
        if e.centre[1] >= 0.27 or e.kind == "dialog":
            continue
        c_match, c_score = match_catalogue_name(e.text, c_names)
        d_match, d_score = match_catalogue_name(e.text, d_names)
        if d_match is not None and d_score >= c_score:
            selected_name = d_match
            break
        if c_match is not None:
            selected_name = c_match
            break

    # Disambiguate each shop-grid element (`y >= 0.27`) between cards and drinks by higher catalogue match score
    # (ignoring the top preview pane at `y < 0.27` and already sold-out / `交換済` / `dim` items).
    cards: list[OfferCandidate] = []
    drinks: list[OfferCandidate] = []
    seen_spots: list[tuple[float, float]] = []
    for e in sorted(v.elements, key=lambda x: (round(x.centre[1], 2), round(x.centre[0], 2))):
        if e.kind == "dialog" or e.centre[1] < 0.27:
            continue
        if _is_sold_out_el(v, e):
            continue
        c_match, c_score = match_catalogue_name(e.text, c_names)
        d_match, d_score = match_catalogue_name(e.text, d_names)
        if c_match is None and d_match is None:
            continue
        pt = e.centre
        if any(abs(pt[0] - sx) < 0.05 and abs(pt[1] - sy) < 0.05 for sx, sy in seen_spots):
            continue
        seen_spots.append(pt)
        price = _nearby_price(v, e)
        if d_match is not None and d_score >= c_score:
            eff_price = price if price is not None else _fallback_consult_item_price("drink", d_match)
            drinks.append(OfferCandidate(
                name=d_match, raw_text=e.text.strip(), match_score=d_score,
                box=e.box, point=pt, el=e, price=eff_price, kind="drink",
            ))
        elif c_match is not None:
            eff_price = price if price is not None else _fallback_consult_item_price("card", c_match)
            cards.append(OfferCandidate(
                name=c_match, raw_text=e.text.strip(), match_score=c_score,
                box=e.box, point=pt, el=e, price=eff_price, kind="card",
            ))

    up_price = _nearby_price(v, upgrade_el) if upgrade_el is not None else None
    if upgrade_el is not None and up_price is None:
        up_price = produce_master.consult_cost("upgrade", count=upgrade_count)
    del_price = _nearby_price(v, delete_el) if delete_el is not None else None
    if delete_el is not None and del_price is None:
        del_price = produce_master.consult_cost("delete", count=delete_count)

    return ConsultScreen(
        p_points=_parse_ppoints_from_elements(v),
        cards=cards,
        drinks=drinks,
        upgrade_el=upgrade_el,
        delete_el=delete_el,
        exchange_el=exchange_el,
        exit_el=exit_el,
        confirm_el=confirm_el,
        upgrade_cost=up_price,
        delete_cost=del_price,
        selected_name=selected_name,
    )


_EVENT_TOOLTIP_MARKERS: tuple[str, ...] = (
    "を選択して獲得",
    "トラブル追加",
    "トラプル追加",
)


def parse_event_screen(scene: Any) -> EventScreen:
    """Parse produce dialogue / event options, two-tap preview state, and skip controls."""
    v = _as_view(scene)
    skip_el = _find_any(v, ("スキップ", "SKIP"), ("button", "text", "icon"))
    fast_el = next((e for e in v.elements if "早送り" in _clean(e.text)), None)
    advance_el = _find_any(v, ("次へ", "OK", "閉じる"), ("button",))

    control_ids = {id(x) for x in (skip_el, fast_el, advance_el) if x is not None}
    control_words = {"スキップ", "SKIP", "早送り", "オート", "AUTO", "ログ", "メニュー", "非表示", "次へ", "OK", "閉じる"}

    # Detect `>>` confirmation chevron buttons (paired with an already-previewed choice pill).
    arrow_els = [
        e for e in v.elements
        if _clean(e.text) in (">>", ">", "»", "》") and 0.46 <= e.centre[1] <= 0.78
    ]

    raw_choices: list[El] = []
    tooltip_els: list[El] = []
    for e in v.elements:
        if id(e) in control_ids or e.kind != "button":
            continue
        ct = _clean(e.text)
        if not ct or ct in control_words:
            continue
        # Filter out single-letter stat ranks (`D`, `E`, `C`), chevron glyphs (`>>`), and pure numbers.
        if len(ct) <= 1 or ct.upper() in _RANK_TOKEN_EXACT or ct in (">>", ">", "»", "》") or _PURE_INT_RE.fullmatch(ct):
            continue
        # Capture explicit effect preview tooltip bubbles (e.g. `特定のPドリンクを選択して獲得`).
        if any(m in ct for m in _EVENT_TOOLTIP_MARKERS):
            if 0.35 <= e.centre[1] <= 0.78:
                tooltip_els.append(e)
            continue
        # Restrict strictly to the real event choice pill band (y in [0.46, 0.78]), never top stat rings!
        if 0.46 <= e.centre[1] <= 0.78:
            raw_choices.append(e)

    # Filter out right-shifted floating tooltip bubbles sitting directly above a full-width choice pill,
    # and filter out commu dialogue speaker-name tags (narrow left-aligned pill around y ≈ 0.72,
    # e.g. `リーリヤ`, sitting directly above dialogue lines without effect text or a `>>` chevron).
    has_left_aligned_pill = any(e.box[0] < 0.18 for e in raw_choices)
    _choice_effect_keywords = ("体力", "回復", "上昇", "獲得", "Pドリンク", "スキルカード", "Pポイント", "チェンジ")
    choices: list[El] = []
    for e in raw_choices:
        if has_left_aligned_pill and e.box[0] >= 0.25:
            tooltip_els.append(e)
            continue
        ct = _clean(e.text)
        has_arrow = any(abs(a.centre[1] - e.centre[1]) < 0.04 for a in arrow_els)
        is_speaker_zone = (
            0.68 <= e.centre[1] <= 0.78
            and e.box[0] < 0.25
            and e.box[2] < 0.55
            and e.state != "primary"
            and not has_arrow
            and not _EVENT_DELTA_RE.search(ct)
            and not any(k in ct for k in _choice_effect_keywords)
        )
        if is_speaker_zone:
            has_dialogue_below = any(
                t is not e
                and t.kind == "text"
                and e.centre[1] + 0.01 <= t.centre[1] <= 0.90
                and len(_clean(t.text)) >= 2
                for t in v.elements
            )
            if has_dialogue_below or (len(raw_choices) == 1 and len(ct) <= 10):
                continue
        choices.append(e)
    choices.sort(key=lambda e: e.centre[1])

    # Identify an already-previewed (1st-tapped) choice pill: orange `primary` fill or adjacent `>>` chevron.
    selected_choice: El | None = None
    selected_idx: int | None = None
    for idx, e in enumerate(choices):
        has_arrow = any(abs(a.centre[1] - e.centre[1]) < 0.04 for a in arrow_els)
        if e.state == "primary" or has_arrow:
            selected_choice = e
            selected_idx = idx
            break

    # Associate visible preview tooltips with their corresponding choice pill.
    choice_tooltips: dict[int, str] = {}
    for tip in tooltip_els:
        tip_txt = tip.text.strip()
        if not tip_txt:
            continue
        target_idx: int | None = selected_idx
        if target_idx is None and choices:
            below = [
                (c.centre[1] - tip.centre[1], idx)
                for idx, c in enumerate(choices)
                if 0.0 <= c.centre[1] - tip.centre[1] <= 0.14
            ]
            if below:
                below.sort(key=lambda pair: pair[0])
                target_idx = below[0][1]
        if target_idx is not None:
            prev = choice_tooltips.get(target_idx, "")
            choice_tooltips[target_idx] = f"{prev} / {tip_txt}".strip(" /") if prev else tip_txt
    tooltip_text = " / ".join(t.text.strip() for t in tooltip_els if t.text.strip()) or None

    return EventScreen(
        choices=choices,
        selected_choice=selected_choice,
        skip_el=skip_el,
        fast_forward_el=fast_el,
        advance_el=advance_el,
        choice_tooltips=choice_tooltips,
        tooltip_text=tooltip_text,
    )


def parse_result_screen(scene: Any) -> dict[str, Any]:
    """Extract final rank, score, memory generation flag, and exit/next button from a result screen."""
    v = _as_view(scene)
    joined = " ".join(_all_texts(v))
    rank = None
    if m := _RANK_LABELED_RE.search(joined):
        rank = m.group(1)
    if rank is None:
        for e in v.elements:
            ct = _clean(e.text).upper()
            if ct in _RANK_TOKEN_EXACT:
                rank = ct
                break
    if rank is None:
        for e in v.elements:
            ct = _clean(e.text)
            if m := _RANK_RE.search(ct):
                rank = m.group(1)
                break
    is_memory_photo = any(
        w in joined
        for w in ("メモリーにするフォト", "このフォトをアルバムに保存")
    )
    joined_upper = joined.upper()
    is_memory_generate = (
        ("メモリー生成" in joined)
        or (
            any(e.kind == "button" and _clean(e.text) in ("生成", "生成する") for e in v.elements)
            and ("MEMORY" in joined_upper or "メモリー" in joined)
        )
    )
    tap_to_next_el = _find_tap_to_next_el(v)
    bottom_tap_el = _find_bottom_tap_el(v)
    has_memory_ability_cue = any(
        _clean(w).upper() in joined_upper for w in _MEMORY_REVEAL_ABILITY_CUES
    )
    is_memory_reveal = (bottom_tap_el is not None or tap_to_next_el is not None) and has_memory_ability_cue
    is_generated_memory_detail = _is_generated_memory_detail_view(v, joined)
    is_produce_complete = _is_produce_complete_view(v, joined)
    is_terminal_text = any(_clean(w) in joined for w in _RESULT_TERMINAL_PHRASES)
    score = None
    if m := _SCORE_RE.search(joined):
        score = int(m.group(1).replace(",", ""))
    elif m := re.search(r"(\d[\d,]{2,7})\s*Pt", joined, re.IGNORECASE):
        score = int(m.group(1).replace(",", ""))
    elif not (
        is_memory_photo
        or is_memory_generate
        or is_memory_reveal
        or is_generated_memory_detail
        or is_produce_complete
    ):
        numeric_scores: list[int] = []
        for e in v.elements:
            if e.kind == "button":
                continue
            ct = _clean(e.text)
            if _STANDALONE_SCORE_RE.fullmatch(ct):
                numeric_scores.append(int(ct.replace(",", "")))
        if numeric_scores:
            score = max(numeric_scores)
    if is_generated_memory_detail:
        # Strictly target the bottom `次へ` button (y >= 0.82); never tap メモリー変換 / 再生成 / tabs.
        done_el = _find_bottom_next_el(v)
    else:
        result_btn_words = (
            "生成",
            "生成する",
            "完了",
            "終了",
            "プロデュース終了",
            "次へ",
            "ホームへ",
            "プロデュースへ",
            "決定",
            "OK",
            "閉じる",
        )
        result_btn_clean = tuple(_clean(w) for w in result_btn_words)
        bottom_btns = [
            e for e in v.elements
            if e.kind == "button" and e.state != "dim" and e.centre[1] >= 0.65
        ]
        done_el = next(
            (e for w in result_btn_clean for e in bottom_btns if _clean(e.text) == w),
            None,
        )
        if done_el is None:
            active_btns = [e for e in v.elements if e.kind == "button" and e.state != "dim"]
            done_el = next(
                (e for w in result_btn_clean for e in active_btns if _clean(e.text) == w),
                None,
            )
        if done_el is None and is_produce_complete:
            complete_text_words = tuple(
                _clean(w) for w in ("終了", "完了", "次へ", "ホームへ", "プロデュースへ", "OK")
            )
            bottom_texts = [
                e for e in v.elements
                if e.kind == "text" and e.centre[1] >= 0.78
            ]
            done_el = next(
                (e for w in complete_text_words for e in bottom_texts if _clean(e.text) == w),
                None,
            )
        if done_el is None:
            done_el = tap_to_next_el
        if done_el is None:
            done_el = bottom_tap_el
    return {
        "rank": rank,
        "score": score,
        "memory_generated": (
            is_memory_photo
            or is_memory_generate
            or is_memory_reveal
            or is_generated_memory_detail
            or ("メモリー獲得" in joined)
        ),
        "is_produce_complete": is_produce_complete,
        "is_terminal_text": is_terminal_text,
        "done_el": done_el,
    }


def extract_bottom_bar_drinks(scene: Any) -> list[str]:
    """Extract held P-drink names from bottom-bar `/api/scene` `tile` elements (up to 3 slots)."""
    v = _as_view(scene)
    drink_names = _drink_names()
    found: list[tuple[float, str]] = []
    for e in v.elements:
        if e.kind != "tile":
            continue
        if e.tile_class and e.tile_class != "drink":
            continue
        cx, cy = e.centre
        # Held P-drink bar sits in the bottom-left corner (540x960 centers: x≈0.08/0.20/0.32, y≈0.95).
        if cy < 0.88 or cx > 0.42:
            continue
        matched, _score = match_catalogue_name(e.text, drink_names, min_score=0.72)
        if matched is not None:
            found.append((cx, matched))
    found.sort(key=lambda item: item[0])
    return [name for _cx, name in found[:produce_pick.DEFAULT_MAX_DRINK_SLOTS]]


def sync_bottom_bar_drinks(state: ProduceState, scene: Any) -> list[str]:
    """Sync held P-drinks from visible bottom-bar `tile` elements into `state.drinks`.

    Populates `state.drinks` on mid-run resumes (when `state.drinks` is empty) and refreshes
    whenever the scene sees at least as many drinks as `state.drinks` currently tracks.
    """
    detected = extract_bottom_bar_drinks(scene)
    if detected and len(detected) >= len(state.drinks):
        state.drinks = detected[:produce_pick.DEFAULT_MAX_DRINK_SLOTS]
    return list(state.drinks)


# ───────────────────────────── produce state & persistence ─────────────────────────────

@dataclass
class ProduceState:
    """Running state for a 定期公演『初』 レジェンド produce run, persisted under `$GK_DATA/produce/runs/`."""
    run_id: str
    scenario: str = DEFAULT_SCENARIO
    difficulty: str = DEFAULT_DIFFICULTY
    idol: str = ""
    plan: str = ""
    specialty: str = ""
    family: str = ""
    dry_run: bool = True
    status: str = "running"
    started_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    week: int = 1
    total_weeks: int = LEGEND_TOTAL_WEEKS
    midterm_week: int = LEGEND_MIDTERM_WEEK
    weeks_remaining: int | None = None
    weeks_to_exam: int | None = None
    stamina: int = 30
    max_stamina: int = 40
    p_points: int = 0
    stats: dict[str, int] = field(default_factory=lambda: {"vo": 100, "da": 100, "vi": 100})
    stat_weights: dict[str, float] = field(default_factory=lambda: {"vo": 1.0, "da": 1.0, "vi": 1.0})
    deck: list[str] = field(default_factory=list)
    items: list[str] = field(default_factory=list)
    drinks: list[str] = field(default_factory=list)
    consult_upgrade_count: int = 0
    consult_delete_count: int = 0
    consult_bought_slots: list[list[int]] = field(default_factory=list)
    consult_selected_target: dict[str, Any] | None = None
    consult_pending_confirm: dict[str, Any] | None = None
    consult_unupgradeable_slots: list[list[int]] = field(default_factory=list)
    consult_last_upgrade_slot: list[int] | None = None
    consult_skip_actions: set[str] = field(default_factory=set)
    drink_cap_skip_pending: bool = False
    last_battle_spec: dict[str, Any] | None = None
    final_rank: str | None = None
    final_score: int | None = None
    memory_generated: bool = False
    post_produce: bool = False
    history: list[dict[str, Any]] = field(default_factory=list)
    guard_audit: list[dict[str, Any]] = field(default_factory=list)
    guard_block: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.idol:
            self.apply_idol(self.idol, override_plan=not bool(self.plan))
        if not self.plan:
            self.plan = "センス"
        if not self.deck:
            starter = DEFAULT_STARTER_DECKS.get(self.plan, DEFAULT_STARTER_DECKS["センス"])
            db = rulelang.card_db()
            self.deck = [c for c in starter if c in db]

    def apply_idol(
        self,
        idol_or_info: str | produce_master.IdolPlanInfo,
        *,
        override_plan: bool = False,
    ) -> bool:
        """Populate `plan`, `specialty`, `family`, and Vo/Da/Vi target weights from `produce_master`."""
        info = (
            idol_or_info
            if isinstance(idol_or_info, produce_master.IdolPlanInfo)
            else produce_master.idol_plan(str(idol_or_info))
        )
        if info is None:
            return False
        if not self.idol:
            self.idol = info.character_name or info.full_name
        if override_plan or not self.plan:
            self.plan = info.plan
        if not self.specialty:
            self.specialty = info.specialty
        if not self.family:
            self.family = info.family
        # Only replace uniform default weights so explicit caller overrides are respected.
        if all(abs(float(self.stat_weights.get(k, 1.0)) - 1.0) < 1e-6 for k in ("vo", "da", "vi")):
            w = produce_pick.idol_stat_weights(info)
            if w is not None:
                self.stat_weights = dict(w)
        if info.signature_item_name:
            base_sig = _base_card_name(info.signature_item_name)
            if not any(_base_card_name(it) == base_sig for it in self.items):
                self.add_item(info.signature_item_name)
        return True

    def clear_consult_visit(self) -> None:
        self.consult_bought_slots.clear()
        self.consult_selected_target = None
        self.consult_pending_confirm = None
        self.consult_unupgradeable_slots.clear()
        self.consult_last_upgrade_slot = None
        self.consult_skip_actions.clear()

    def mark_consult_slot_bought(self, slot: Sequence[int] | None) -> None:
        if slot is None or len(slot) < 2:
            return
        key = [int(slot[0]), int(slot[1])]
        if key not in self.consult_bought_slots:
            self.consult_bought_slots.append(key)

    def update_from_week(self, ws: WeekStatus) -> None:
        if ws.week is not None:
            self.week = ws.week
        if ws.weeks_remaining is not None:
            self.weeks_remaining = ws.weeks_remaining
        if ws.weeks_to_exam is not None:
            self.weeks_to_exam = ws.weeks_to_exam
        if ws.stamina is not None:
            self.stamina = ws.stamina
        if ws.max_stamina is not None:
            self.max_stamina = max(ws.max_stamina, self.stamina)
        if ws.p_points is not None:
            self.p_points = ws.p_points
        for k in ("vo", "da", "vi"):
            if ws.stats.get(k) is not None:
                self.stats[k] = int(ws.stats[k])
        self.updated_at = time.time()

    def infer_plan(self) -> str:
        db = rulelang.card_db()
        counts: dict[str, int] = {}
        for c in self.deck:
            p = (db.get(c) or {}).get("plan") or ""
            if p and p != "フリー":
                counts[p] = counts.get(p, 0) + 1
        if counts:
            self.plan = max(counts, key=lambda k: counts[k])
        return self.plan

    def add_card(self, name: str) -> None:
        db = rulelang.card_db()
        if name in db:
            self.deck = produce_pick._add_card_to_deck(self.deck, name, db)
            self.infer_plan()

    def add_item(self, name: str) -> None:
        cleaned = (name or "").strip()
        if cleaned and cleaned not in self.items:
            self.items.append(cleaned)

    def upgrade_card(self, base_name: str) -> bool:
        base = base_name[:-1] if base_name.endswith("+") else base_name
        up = f"{base}+"
        db = rulelang.card_db()
        if up not in db:
            return False
        if base in self.deck:
            self.deck[self.deck.index(base)] = up
            return True
        return False

    def delete_card(self, name: str) -> bool:
        if name in self.deck and len(self.deck) > 1:
            self.deck.remove(name)
            return True
        return False

    def to_state_cfg(self) -> dict[str, Any]:
        """Build a `produce_pick` exam evaluation config mirroring this 初 レジェンド produce state."""
        exam_kind = "midterm" if self.week <= self.midterm_week else "final"
        espec = produce_master.exam_spec(exam_kind, idol=self.idol or None)
        turn_count = espec.turns if espec is not None else (10 if exam_kind == "midterm" else 12)
        cfg: dict[str, Any] = {
            "plan": self.plan,
            "idol": self.idol,
            "week": self.week,
            "midterm_week": self.midterm_week,
            "exam_kind": exam_kind,
            "deck": list(self.deck),
            "stats": dict(self.stats),
            "stamina": max(1, int(self.stamina)),
            "max_stamina": max(1, int(self.max_stamina)),
            "drinks": list(self.drinks),
            "items": list(self.items),
            "turn_count": turn_count,
            "events": {},
        }
        if espec is not None and espec.curve:
            cfg["mults"] = espec.score_mults(
                float(self.stats.get("vo", 0)),
                float(self.stats.get("da", 0)),
                float(self.stats.get("vi", 0)),
            )
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "scenario": self.scenario,
            "difficulty": self.difficulty,
            "idol": self.idol,
            "plan": self.plan,
            "specialty": self.specialty,
            "family": self.family,
            "dry_run": self.dry_run,
            "status": self.status,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "week": self.week,
            "total_weeks": self.total_weeks,
            "midterm_week": self.midterm_week,
            "weeks_remaining": self.weeks_remaining,
            "weeks_to_exam": self.weeks_to_exam,
            "stamina": self.stamina,
            "max_stamina": self.max_stamina,
            "p_points": self.p_points,
            "stats": dict(self.stats),
            "stat_weights": dict(self.stat_weights),
            "deck": list(self.deck),
            "items": list(self.items),
            "drinks": list(self.drinks),
            "consult_upgrade_count": self.consult_upgrade_count,
            "consult_delete_count": self.consult_delete_count,
            "last_battle_spec": self.last_battle_spec,
            "final_rank": self.final_rank,
            "final_score": self.final_score,
            "memory_generated": self.memory_generated,
            "post_produce": self.post_produce,
            "history": list(self.history),
            "guard_audit": list(self.guard_audit),
            "guard_block": self.guard_block,
        }


def make_run_id(scenario: str = DEFAULT_SCENARIO, idol: str = "", difficulty: str = DEFAULT_DIFFICULTY) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safe_idol = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff-]+", "_", idol.strip()) if idol else "auto"
    safe_scen = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff-]+", "_", scenario.strip()) or DEFAULT_SCENARIO
    safe_diff = re.sub(r"[^\w-]+", "_", difficulty.strip().lower()) or DEFAULT_DIFFICULTY
    return f"{stamp}-{safe_scen}-{safe_diff}-{safe_idol}"


def runs_dir(data_dir: Path) -> Path:
    d = data_dir / "produce" / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_run(data_dir: Path, state: ProduceState, event: dict[str, Any] | None = None) -> Path:
    """Persist structured produce run JSON (and optional JSONL event row) under `$GK_DATA/produce/runs/`."""
    state.updated_at = time.time()
    out_dir = runs_dir(data_dir)
    json_path = out_dir / f"{state.run_id}.json"
    tmp_path = out_dir / f".{state.run_id}.json.tmp"
    tmp_path.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(json_path)
    if event is not None:
        jsonl_path = out_dir / f"{state.run_id}.jsonl"
        with jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return json_path


def _data_dir_for(r: Any) -> Path:
    svc = getattr(r, "service", None)
    cfg = getattr(svc, "cfg", None)
    if cfg is not None and getattr(cfg, "data", None) is not None:
        return Path(cfg.data)
    return Path(os.environ.get("GK_DATA", "data"))


# ───────────────────────────── recommendation engine glue ─────────────────────────────

def _pick_eval_dict(ev: produce_pick.PickEval) -> dict[str, Any]:
    return {
        "candidate": ev.candidate,
        "mean_score": round(ev.mean_score, 2),
        "delta_vs_base": round(ev.delta_vs_base, 2),
        "win_rate_vs_base": round(ev.win_rate_vs_base, 4),
        "se": round(ev.se, 2),
    }


def _drink_eval_dict(ev: produce_pick.DrinkPickEval) -> dict[str, Any]:
    return {
        "candidate": ev.candidate,
        "mean_score": round(ev.mean_score, 2),
        "delta_vs_base": round(ev.delta_vs_base, 2),
        "win_rate_vs_base": round(ev.win_rate_vs_base, 4),
        "se": round(ev.se, 2),
        "replace_slot": ev.replace_slot,
        "replaced": ev.replaced,
        "resulting_drinks": list(ev.resulting_drinks),
    }


_TROUBLE_ADD_MARKERS: tuple[str, ...] = (
    "トラブル追加",
    "トラプル追加",
    "トラブルカードを獲得",
    "トラブルカードを追加",
    "トラブル獲得",
)


def _match_event_effect(
    text: str,
    *,
    phase: str | None,
    plan: str | None,
) -> produce_master.EventChoiceEffect | None:
    """Look up `text` in `produce_master.event_choice_effects` with graceful filter relaxation."""
    for ph, pl in ((phase, plan), (None, plan), (None, None)):
        hits = produce_master.event_choice_effects(text, phase=ph, plan=pl, limit=1)
        if hits:
            return hits[0]
    return None


def _score_event_effect(eff: produce_master.EventChoiceEffect, state: ProduceState) -> float:
    """Score a structured `EventChoiceEffect` from `produce_master` for the current `ProduceState`."""
    max_hp = max(1, int(state.max_stamina))
    hp_ratio = state.stamina / max_hp
    low_hp = state.stamina < max(10, int(max_hp * 0.40))
    drink_slots_open = len(state.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS
    stat_cap = float(LEGEND_STAT_CAPS["vo"])

    gains = 0.0
    for item in eff.effects:
        etype = str(item.get("type") or "")
        if etype == "stamina_recover_pct":
            pct = float(item.get("pct") or 0.0)
            if low_hp:
                gains += pct * 2.2
            elif hp_ratio < 0.75:
                gains += pct * 0.55
            else:
                gains += pct * 0.15
        elif etype == "stat_gain":
            st_key = str(item.get("stat") or "").lower()
            amt = float(item.get("max") or item.get("min") or 0.0)
            cur = float(state.stats.get(st_key, 0))
            headroom = max(0.0, stat_cap - cur)
            eff_amt = min(amt, headroom)
            w = float(state.stat_weights.get(st_key, 1.0))
            gains += eff_amt * 0.35 * w
        elif etype == "drink_select":
            min_r = str(item.get("min_rarity") or "").upper()
            if drink_slots_open:
                gains += 28.0 + (6.0 if min_r in ("SR", "SSR") else 0.0)
            else:
                gains += 8.0
        elif etype == "card_select":
            fam = str(item.get("family") or "")
            gains += 20.0 + (8.0 if state.family and fam == state.family else 0.0)
        elif etype == "card_change":
            fam = str(item.get("family") or "")
            gains += 14.0 + (6.0 if state.family and fam == state.family else 0.0)

    if not eff.always_successful:
        gains *= max(0.0, min(1.0, float(eff.success_rate)))

    penalties = 0.0
    if eff.stamina_cost > 0:
        if eff.stamina_cost >= state.stamina:
            penalties += 120.0
        elif low_hp:
            penalties += eff.stamina_cost * 8.0
        else:
            penalties += eff.stamina_cost * 1.5
    if eff.p_point_cost > 0:
        if state.p_points < eff.p_point_cost:
            penalties += 200.0
        else:
            penalties += eff.p_point_cost * 0.15

    return gains - penalties


def choose_event_option(
    choices: Sequence[El],
    state: ProduceState,
    *,
    tooltips: Mapping[int, str] | None = None,
) -> El:
    """Rank produce event choices using `produce_master.event_choice_effects` + inline tooltips.

    Prefers free stat gains aligned with the idol's Vo/Da/Vi bias (respecting the 3000 stat cap),
    P-drink / card gains when slots are open, and stamina recovery when HP is low; penalises heavy
    HP loss when HP is low, unaffordable P-point costs, and trouble cards. Falls back cleanly to
    inline text heuristics when a choice is not in masterdata.
    """
    max_hp = max(1, int(state.max_stamina))
    low_hp = state.stamina < max(10, int(max_hp * 0.40))
    drink_slots_open = len(state.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS
    sched = produce_master.week_schedule(state.week)
    event_phase = str(sched["event_phase"]) if sched and sched.get("event_phase") else None
    tip_map = tooltips or {}

    def score_idx(idx: int) -> float:
        el = choices[idx]
        raw_text = (el.text or "").strip()
        tip_text = (tip_map.get(idx) or "").strip()
        combined = f"{raw_text} / {tip_text}" if tip_text else raw_text
        ct = _clean(combined)

        eff = _match_event_effect(combined, phase=event_phase, plan=state.plan or None)
        if eff is None and tip_text:
            eff = _match_event_effect(tip_text, phase=event_phase, plan=state.plan or None)

        if eff is not None:
            s = _score_event_effect(eff, state)
        else:
            s = 0.0
            if "体力+" in ct or "体力回復" in ct or "回復" in ct:
                s += 55.0 if low_hp else 12.0
            if "体力-" in ct or "体力消費" in ct:
                s -= 50.0 if low_hp else 6.0
            if "Pポイント+" in ct:
                s += 18.0
            if "Pドリンク" in ct:
                s += 28.0 if drink_slots_open else 8.0
            if "スキルカード" in ct:
                s += 18.0
            for st_key, markers in (
                ("vo", ("Vo+", "ボーカル+", "ボーカル上昇")),
                ("da", ("Da+", "ダンス+", "ダンス上昇")),
                ("vi", ("Vi+", "ビジュアル+", "ビジュアル上昇")),
            ):
                if any(m in ct for m in markers):
                    head = max(0.0, float(LEGEND_STAT_CAPS[st_key] - state.stats.get(st_key, 0)))
                    if head > 0:
                        s += 24.0 * float(state.stat_weights.get(st_key, 1.0))

        # Always penalise explicit trouble-card additions (e.g. visible in preview tooltip).
        if any(m in ct for m in _TROUBLE_ADD_MARKERS):
            s -= 50.0
        return s

    best_idx = max(range(len(choices)), key=score_idx)
    return choices[best_idx]


_choose_event_option = choose_event_option


def _picker_eval_state_cfg(
    st: ProduceState,
    visible_cands: Sequence[OfferCandidate],
    *,
    sync_threshold: int = 6,
) -> dict[str, Any]:
    """Build a `produce_pick` state_cfg for `delete_pick` / `upgrade_pick` from the real visible deck.

    When the picker shows a full deck grid (`>= sync_threshold` visible cards), sync `st.deck`
    to those visible cards so mid-run resumes drop stale synthetic starter cards. For smaller
    or partial grids, keep `st.deck` intact and ensure every visible candidate is included in
    the evaluation deck passed to Rust ranking.
    """
    visible_names = [c.name for c in visible_cands if c.name]
    if len(visible_names) >= sync_threshold:
        st.deck = list(visible_names)
    cfg = st.to_state_cfg()
    eval_deck = list(cfg.get("deck") or ())
    present = set(eval_deck)
    for name in visible_names:
        if name not in present:
            eval_deck.append(name)
            present.add(name)
    cfg["deck"] = eval_deck
    return cfg


def _plan_deck_removal_pick(
    v: View,
    st: ProduceState,
    result: dict[str, Any],
    *,
    mode: str,
    deals: int,
) -> None:
    """Shared 2-step grid selection helper for `delete_pick` (`削除`) and `change_pick` (`チェンジ`).

    Ranks candidate deck cards using `produce_pick.rank_deletions` (removing or swapping away the
    weakest card in the deck), syncs visible deck tiles into `st.deck`, taps the top-ranked tile
    when unselected (or when a different card is previewed on `change_pick`), and taps the bottom
    confirm button once active.
    """
    is_change = mode == "change"
    rec_key = "change" if is_change else "delete"
    confirm_action = "confirm_change" if is_change else "confirm_delete"
    cancel_action = "cancel_change" if is_change else "cancel_delete"

    dp = parse_card_offers(v)
    cancel_el = dp.skip_el or _find_bottom_cancel(v)
    result["parsed"] = dp.to_dict()
    joined_pick = " ".join(_all_texts(v))
    eval_cfg = _picker_eval_state_cfg(st, dp.candidates)
    cand_names = list(dict.fromkeys(c.name for c in dp.candidates))
    if is_change:
        # Trouble cards (`眠気`, etc.) are dimmed and unselectable on the `チェンジ` grid.
        cand_names = [n for n in cand_names if not _is_trouble_card(n)]
    confirm_ready = (
        dp.confirm_el is not None
        and dp.confirm_el.state != "dim"
        and "スキルカードが選択されていません" not in joined_pick
    )

    ranked: list[produce_pick.PickEval] | None = None
    if confirm_ready and dp.confirm_el is not None:
        wrong_selected = False
        if is_change and dp.selected_name is not None and cand_names:
            ranked = produce_pick.rank_deletions(
                eval_cfg,
                cand_names,
                allow_skip=cancel_el is not None,
                deals=deals,
            )
            if (
                ranked
                and ranked[0].candidate is not None
                and _base_card_name(dp.selected_name) != _base_card_name(ranked[0].candidate)
            ):
                wrong_selected = True
        if not wrong_selected:
            picked_name = dp.selected_name or (dp.candidates[0].name if dp.candidates else None)
            result["recommendation"] = {"action": confirm_action, rec_key: picked_name}
            result["planned_tap"] = {
                "label": dp.confirm_el.text,
                "point": list(dp.confirm_el.centre),
                "reason": f"confirm skill card {mode} ({dp.confirm_el.text})",
            }
            return

    if cand_names:
        if ranked is None:
            ranked = produce_pick.rank_deletions(
                eval_cfg,
                cand_names,
                allow_skip=cancel_el is not None,
                deals=deals,
            )
        best = ranked[0]
        result["recommendation"] = {
            rec_key: best.candidate,
            "delta_vs_base": round(best.delta_vs_base, 2),
            "ranked": [_pick_eval_dict(ev) for ev in ranked],
        }
        if best.candidate is None and cancel_el is not None:
            if not is_change:
                st.consult_skip_actions.add("delete")
            result["recommendation"]["action"] = cancel_action
            result["planned_tap"] = {
                "label": cancel_el.text,
                "point": list(cancel_el.centre),
                "reason": "skip card change" if is_change else "skip card deletion",
            }
        else:
            chosen = next((c for c in dp.candidates if c.name == best.candidate), None)
            if chosen is not None:
                result["planned_tap"] = {
                    "label": chosen.el.text,
                    "point": list(chosen.point),
                    "reason": f"{mode} {chosen.name} (delta={best.delta_vs_base:+.1f})",
                }
    elif cancel_el is not None:
        if not is_change:
            st.consult_skip_actions.add("delete")
        result["recommendation"] = {"action": cancel_action, rec_key: None}
        result["planned_tap"] = {
            "label": cancel_el.text,
            "point": list(cancel_el.centre),
            "reason": f"cancel {mode} picker (no visible deck candidate)",
        }


def scout_scene(
    scene: Any,
    state: ProduceState | None = None,
    *,
    deals: int = 16,
    guard: ProduceGuard | None = None,
) -> dict[str, Any]:
    """Read-only screen classification, guardrail audit, parsing, and `produce_pick` recommendation."""
    v = _as_view(scene)
    st = state if state is not None else ProduceState(run_id="scout", dry_run=True)
    info = inspect_produce_screen(v, guard=guard, post_produce=st.post_produce)
    if state is not None:
        sync_bottom_bar_drinks(st, v)
        joined_hud = " ".join(_all_texts(v))
        if "明日は最終試験" in joined_hud:
            st.week = max(st.week, st.total_weeks - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            st.weeks_to_exam = max(0, st.total_weeks - st.week)
        elif "明日は中間試験" in joined_hud:
            st.week = max(st.week, st.midterm_week - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            if st.week <= st.midterm_week:
                st.weeks_to_exam = max(0, st.midterm_week - st.week)

    result: dict[str, Any] = {
        "screen": info.kind,
        "screen_info": info.to_dict(),
        "parsed": {},
        "recommendation": None,
        "planned_tap": None,
    }

    if info.kind == "danger":
        result["recommendation"] = {
            "action": "abort",
            "categories": list(info.danger.categories),
            "matches": [m.matched_text for m in info.danger.matches],
        }
        return result

    if info.kind == "week_schedule":
        prev_week = st.week
        ws = parse_week_status(v, total_weeks=st.total_weeks, midterm_week=st.midterm_week)
        st.update_from_week(ws)
        joined_ws = " ".join(_all_texts(v))
        if "明日は最終試験" in joined_ws:
            st.week = max(prev_week, st.week, st.total_weeks - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            st.weeks_to_exam = max(0, st.total_weeks - st.week)
        elif "明日は中間試験" in joined_ws:
            st.week = max(prev_week, st.week, st.midterm_week - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            if st.week <= st.midterm_week:
                st.weeks_to_exam = max(0, st.midterm_week - st.week)
        result["parsed"] = ws.to_dict()
        exam_opt = ws.exam_option()
        if exam_opt is not None:
            result["recommendation"] = {
                "kind": "exam",
                "label": exam_opt.label,
                "reason": f"mandatory exam ({exam_opt.label})",
            }
            result["planned_tap"] = {"label": exam_opt.label, "point": list(exam_opt.point), "reason": "enter exam"}
            return result
        # If a schedule tile is already highlighted (`SELECT`/`SELEC` badge below it), confirm with 2nd tap.
        selec_el = next((e for e in v.elements if _clean(e.text) in ("SELECT", "SELEC") and e.centre[1] >= 0.75), None)
        if selec_el is not None:
            pt = [round(selec_el.centre[0], 4), round(max(0.60, selec_el.centre[1] - 0.08), 4)]
            result["recommendation"] = {"kind": "confirm_selected", "reason": "confirm already-selected schedule tile"}
            result["planned_tap"] = {"label": "SELECT", "point": pt, "reason": "confirm schedule action (2nd tap)"}
            return result
        pick_opts = ws.to_pick_options()
        if pick_opts:
            rec = produce_pick.recommend_week_action(
                ws.to_status_dict(st),
                pick_opts,
                consult_threshold=LEGEND_CONSULT_THRESHOLD,
                stamina_floor_ratio=LEGEND_STAMINA_FLOOR_RATIO,
                oikomi_floor_ratio=LEGEND_OIKOMI_FLOOR_RATIO,
            )
            result["recommendation"] = {
                "kind": rec.kind,
                "stat": rec.stat,
                "score": rec.score,
                "reason": rec.reason,
                "action": rec.action,
                "ranked": [
                    {"kind": s.kind, "stat": s.stat, "sp": s.sp, "score": s.score, "reason": s.reason}
                    for s in rec.ranked
                ],
            }
            if isinstance(rec.action, Mapping) and rec.action.get("point"):
                result["planned_tap"] = {
                    "label": str(rec.action.get("label") or rec.kind),
                    "point": list(rec.action["point"]),
                    "reason": rec.reason,
                }
        return result

    if info.kind == "card_pick":
        cp = parse_card_offers(v)
        result["parsed"] = cp.to_dict()
        cand_names = [c.name for c in cp.candidates]
        confirm_is_acquire = cp.confirm_el is not None and _is_acquire_confirm_text(cp.confirm_el.text)
        # Real 2-step card picker: once a card is selected, `受け取る` or `獲得` turns `primary` (orange),
        # or is an enabled bottom confirm button (`state != "dim"`, `y >= 0.78`) with a previewed card
        # (never re-tap the top preview pane, which opens `スキルカード詳細`!).
        if confirm_is_acquire and cp.confirm_el is not None and (
            cp.confirm_el.state == "primary"
            or (
                cp.confirm_el.state != "dim"
                and cp.confirm_el.centre[1] >= 0.78
                and not cand_names
                and (cp.selected_name is not None or cp.skip_el is None)
            )
        ):
            picked_name = cp.selected_name or (cand_names[0] if cand_names else None)
            result["recommendation"] = {"pick": picked_name, "action": "confirm_card"}
            result["planned_tap"] = {
                "label": cp.confirm_el.text,
                "point": list(cp.confirm_el.centre),
                "reason": f"confirm selected skill card ({picked_name or 'selected'})",
            }
            return result
        if cand_names:
            ranked = produce_pick.rank_card_picks(
                st.to_state_cfg(),
                cand_names,
                allow_skip=cp.skip_el is not None,
                deals=deals,
            )
            best = ranked[0]
            result["recommendation"] = {
                "pick": best.candidate,
                "delta_vs_base": round(best.delta_vs_base, 2),
                "mean_score": round(best.mean_score, 2),
                "win_rate_vs_base": round(best.win_rate_vs_base, 4),
                "ranked": [_pick_eval_dict(ev) for ev in ranked],
            }
            if best.candidate is None and cp.skip_el is not None:
                result["planned_tap"] = {
                    "label": cp.skip_el.text,
                    "point": list(cp.skip_el.centre),
                    "reason": f"skip card pick (best delta={best.delta_vs_base:+.1f})",
                }
            else:
                chosen = next((c for c in cp.candidates if c.name == best.candidate), None)
                if chosen is not None:
                    # If the best card is ALREADY selected in the top preview and confirm is enabled,
                    # tap confirm directly instead of re-tapping the card.
                    if (
                        confirm_is_acquire
                        and cp.confirm_el is not None
                        and cp.confirm_el.state != "dim"
                        and cp.confirm_el.centre[1] >= 0.78
                        and cp.selected_name is not None
                        and road.name_key(chosen.name) == road.name_key(cp.selected_name)
                    ):
                        result["recommendation"]["action"] = "confirm_card"
                        result["planned_tap"] = {
                            "label": cp.confirm_el.text,
                            "point": list(cp.confirm_el.centre),
                            "reason": f"confirm selected skill card ({chosen.name})",
                        }
                    else:
                        result["planned_tap"] = {
                            "label": chosen.el.text,
                            "point": list(chosen.point),
                            "reason": f"pick card {chosen.name} (delta={best.delta_vs_base:+.1f})",
                        }
        elif confirm_is_acquire and cp.confirm_el is not None:
            # Unselected real 2-step card picker: tap recommended slot (above `おすすめ`) or slot 1 to preview.
            if cp.recommended_el is not None:
                slot_pt = [round(cp.recommended_el.centre[0], 4), PICK_SLOT_3_POINTS[0][1]]
                reason = "select recommended skill card slot (1st tap)"
            elif "獲得" in _clean(cp.confirm_el.text):
                slot_pt = [0.165, 0.375]
                reason = "select skill card grid slot 1 (1st tap)"
            else:
                slot_pt = list(PICK_SLOT_3_POINTS[0])
                reason = "select skill card slot 1 (1st tap)"
            result["recommendation"] = {"pick": None, "action": "select_card_slot"}
            result["planned_tap"] = {"label": "スキルカード選択", "point": slot_pt, "reason": reason}
        return result

    if info.kind == "drink_pick":
        dp = parse_drink_offers(v)
        result["parsed"] = dp.to_dict()
        if dp.is_overflow:
            selected_rows = [row for row in dp.overflow_rows if row.selected]
            unselected_rows = [row for row in dp.overflow_rows if not row.selected]
            can_confirm = (
                dp.confirm_el is not None
                and dp.confirm_el.state != "dim"
                and (dp.remaining_select is None or dp.remaining_select == 0)
            )
            if can_confirm and dp.confirm_el is not None:
                kept_names = [r.drink_name for r in selected_rows if r.drink_name]
                rec_ov: dict[str, Any] = {
                    "action": "confirm_overflow",
                    "pick": None,
                    "selected_count": len(selected_rows),
                }
                if len(kept_names) == produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                    rec_ov["resulting_drinks"] = kept_names
                result["recommendation"] = rec_ov
                result["planned_tap"] = {
                    "label": dp.confirm_el.text,
                    "point": list(dp.confirm_el.centre),
                    "reason": "confirm P-drink overflow (残す)",
                }
                return result
            if unselected_rows:
                # If all unselected rows have recognized catalogue names, rank via Rust `produce_pick`.
                named_unselected = [r for r in unselected_rows if r.drink_name]
                best_row: OverflowDrinkRow
                if len(named_unselected) == len(unselected_rows):
                    ranked_ov = produce_pick.rank_drink_picks(
                        st.to_state_cfg(),
                        [r.drink_name for r in named_unselected if r.drink_name],
                        max_slots=produce_pick.DEFAULT_MAX_DRINK_SLOTS,
                        allow_skip=False,
                        deals=deals,
                    )
                    top_name = ranked_ov[0].candidate if ranked_ov else None
                    best_row = next(
                        (r for r in named_unselected if r.drink_name == top_name),
                        unselected_rows[0],
                    )
                else:
                    best_row = max(
                        unselected_rows,
                        key=lambda r: (
                            _score_overflow_row_text(r.text),
                            1.0 if r.section == "held" else 0.0,
                            -r.index,
                        ),
                    )
                lbl = best_row.drink_name or best_row.text or f"Pドリンク{best_row.index + 1}"
                rem_str = f", {dp.remaining_select} left" if dp.remaining_select is not None else ""
                result["recommendation"] = {
                    "action": "select_overflow_drink",
                    "pick": best_row.drink_name or best_row.text,
                    "row_index": best_row.index,
                    "remaining_select": dp.remaining_select,
                }
                result["planned_tap"] = {
                    "label": lbl,
                    "point": list(best_row.point),
                    "reason": f"select P-drink to keep ({best_row.section} #{best_row.index + 1}{rem_str})",
                }
                return result
            if dp.confirm_el is not None:
                result["recommendation"] = {
                    "action": "confirm_overflow",
                    "pick": None,
                    "selected_count": len(selected_rows),
                }
                result["planned_tap"] = {
                    "label": dp.confirm_el.text,
                    "point": list(dp.confirm_el.centre),
                    "reason": "confirm P-drink overflow (残す)",
                }
            return result
        cand_names = [d.name for d in dp.candidates]
        confirm_is_receive = (
            dp.confirm_el is not None
            and "受け取る" in _clean(dp.confirm_el.text)
            and "受け取らない" not in _clean(dp.confirm_el.text)
        )
        confirm_enabled = confirm_is_receive and dp.confirm_el is not None and (
            dp.confirm_el.state == "primary"
            or (
                dp.confirm_el.state != "dim"
                and dp.confirm_el.centre[1] >= 0.78
                and dp.selected_name is not None
            )
        )
        # Real 2-step P-drink / P-item picker: once an icon is tapped (preview visible +
        # `受け取る` enabled, or `受け取る` is `primary`), confirm via `受け取る` directly — even
        # when already holding 3 P-drinks (tapping `受け取る` leads to `Pドリンク所持上限` so we
        # can keep the best 3). NEVER re-tap the preview title into `Pドリンク詳細`!
        if confirm_enabled and dp.confirm_el is not None:
            if dp.is_pitem:
                picked_name = dp.selected_name
                result["recommendation"] = {
                    "pick": picked_name,
                    "action": "confirm_pitem",
                }
                result["planned_tap"] = {
                    "label": dp.confirm_el.text,
                    "point": list(dp.confirm_el.centre),
                    "reason": f"confirm selected P-item ({picked_name or 'selected'})",
                }
                return result
            picked_name = dp.selected_name or (cand_names[0] if cand_names else None)
            resulting = list(st.drinks)
            if picked_name and len(resulting) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                resulting.append(picked_name)
            result["recommendation"] = {
                "pick": picked_name,
                "action": "confirm_drink",
                "resulting_drinks": resulting,
            }
            result["planned_tap"] = {
                "label": dp.confirm_el.text,
                "point": list(dp.confirm_el.centre),
                "reason": f"confirm selected P-drink ({picked_name or 'selected'})",
            }
            return result
        # On 2-step `受け取るPドリンク` pickers when all 3 P-drink slots are full, selecting a
        # drink leaves `受け取る` disabled (`dim`) with a red `Pドリンク所持上限` warning pill
        # beneath it (`y >= 0.80`). Tapping drink tiles cannot enable `受け取る`; decline via the
        # 2-step `受け取らない` checkbox -> primary `受け取らない` confirm flow instead.
        if dp.receive_blocked_by_cap:
            if dp.skip_el is not None:
                is_confirm_skip = dp.skip_el.state == "primary" and dp.skip_el.centre[1] >= 0.80
                skip_label = dp.skip_el.text
                skip_point = list(dp.skip_el.centre)
            else:
                is_confirm_skip = False
                skip_label = "受け取らない"
                skip_point = [0.503, 0.788]
            result["recommendation"] = {
                "pick": None,
                "action": "confirm_skip_drink" if is_confirm_skip else "skip_drink",
                "reason": "receive_blocked_by_cap",
            }
            result["planned_tap"] = {
                "label": skip_label,
                "point": skip_point,
                "reason": (
                    "confirm skip P-drink pick (受け取らない, Pドリンク所持上限)"
                    if is_confirm_skip
                    else "skip P-drink pick (受け取らない checkbox, Pドリンク所持上限)"
                ),
            }
            return result
        if (
            st.drink_cap_skip_pending
            and dp.skip_el is not None
            and dp.skip_el.state == "primary"
            and dp.skip_el.centre[1] >= 0.80
        ):
            result["recommendation"] = {
                "pick": None,
                "action": "confirm_skip_drink",
                "reason": "receive_blocked_by_cap",
            }
            result["planned_tap"] = {
                "label": dp.skip_el.text,
                "point": list(dp.skip_el.centre),
                "reason": "confirm skip P-drink pick (受け取らない, Pドリンク所持上限)",
            }
            return result
        is_two_step = confirm_is_receive or (
            dp.skip_el is not None and "受け取らない" in _clean(dp.skip_el.text)
        )
        if cand_names and not dp.is_pitem:
            ranked = produce_pick.rank_drink_picks(
                st.to_state_cfg(),
                cand_names,
                max_slots=produce_pick.DEFAULT_MAX_DRINK_SLOTS,
                allow_skip=dp.skip_el is not None,
                deals=deals,
            )
            best = ranked[0]
            rec_drink: dict[str, Any] = {
                "pick": best.candidate,
                "replace_slot": best.replace_slot,
                "replaced": best.replaced,
                "resulting_drinks": list(best.resulting_drinks),
                "delta_vs_base": round(best.delta_vs_base, 2),
                "mean_score": round(best.mean_score, 2),
                "ranked": [_drink_eval_dict(ev) for ev in ranked],
            }
            if best.candidate is None and dp.skip_el is not None:
                is_confirm_skip = dp.skip_el.state == "primary" and dp.skip_el.centre[1] >= 0.80
                rec_drink["action"] = "confirm_skip_drink" if is_confirm_skip else "skip_drink"
                result["recommendation"] = rec_drink
                result["planned_tap"] = {
                    "label": dp.skip_el.text,
                    "point": list(dp.skip_el.centre),
                    "reason": (
                        "confirm skip P-drink pick (受け取らない)"
                        if is_confirm_skip
                        else "skip P-drink pick"
                    ),
                }
            else:
                if is_two_step:
                    rec_drink["action"] = "select_drink"
                result["recommendation"] = rec_drink
                chosen = next((d for d in dp.candidates if d.name == best.candidate), None)
                if chosen is not None:
                    result["planned_tap"] = {
                        "label": chosen.el.text,
                        "point": list(chosen.point),
                        "reason": (
                            f"select P-drink {chosen.name} (delta={best.delta_vs_base:+.1f})"
                            if is_two_step
                            else f"pick P-drink {chosen.name} (delta={best.delta_vs_base:+.1f})"
                        ),
                    }
        elif confirm_is_receive:
            slots = PICK_SLOT_2_POINTS if dp.slot_count == 2 else PICK_SLOT_3_POINTS
            slot_pt = list(slots[0])
            if dp.is_pitem:
                result["recommendation"] = {"pick": None, "action": "select_pitem_slot"}
                result["planned_tap"] = {
                    "label": "Pアイテム選択",
                    "point": slot_pt,
                    "reason": f"select P-item slot 1/{dp.slot_count} (1st tap)",
                }
            else:
                result["recommendation"] = {"pick": None, "action": "select_drink_slot"}
                result["planned_tap"] = {
                    "label": "Pドリンク選択",
                    "point": slot_pt,
                    "reason": f"select P-drink slot 1/{dp.slot_count} (1st tap)",
                }
        elif dp.skip_el is not None and dp.skip_el.state == "primary" and dp.skip_el.centre[1] >= 0.80:
            # Local OCR on `47_pdrink_3pick_full.jpg` (`[✓] 受け取らない` checked, no `tile` elements):
            # if holding < 3 drinks, select slot 1 instead of skipping; if full, confirm `受け取らない`.
            if len(st.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                slots = PICK_SLOT_2_POINTS if dp.slot_count == 2 else PICK_SLOT_3_POINTS
                result["recommendation"] = {"pick": None, "action": "select_drink_slot"}
                result["planned_tap"] = {
                    "label": "Pドリンク選択",
                    "point": list(slots[0]),
                    "reason": f"select P-drink slot 1/{dp.slot_count} (1st tap)",
                }
            else:
                result["recommendation"] = {"pick": None, "action": "confirm_skip_drink"}
                result["planned_tap"] = {
                    "label": dp.skip_el.text,
                    "point": list(dp.skip_el.centre),
                    "reason": "confirm skip P-drink pick (受け取らない)",
                }
        return result

    if info.kind == "consult":
        cs = parse_consult_screen(
            v,
            upgrade_count=st.consult_upgrade_count,
            delete_count=st.consult_delete_count,
        )
        if cs.p_points is not None:
            st.p_points = cs.p_points
        result["parsed"] = cs.to_dict()

        # 1. Confirmation modals (`相談終了確認` / `特別指導終了確認` -> `決定` / `終了する`, `交換確認` -> `交換`).
        if cs.is_exit_confirm and cs.confirm_el is not None:
            result["recommendation"] = {"best": {"kind": "confirm_exit", "reason": "confirm exiting 相談/特別指導"}, "options": []}
            result["planned_tap"] = {
                "label": cs.confirm_el.text,
                "point": list(cs.confirm_el.centre),
                "reason": f"confirm exit ({cs.confirm_el.text})",
            }
            return result
        if cs.is_exchange_confirm and cs.confirm_el is not None:
            pending = st.consult_pending_confirm or st.consult_selected_target or {}
            result["recommendation"] = {
                "best": {
                    "kind": "confirm_exchange",
                    "item_kind": pending.get("kind"),
                    "target": pending.get("target") or cs.selected_name,
                    "slot": pending.get("slot"),
                    "price": pending.get("price"),
                },
                "options": [],
            }
            result["planned_tap"] = {
                "label": cs.confirm_el.text,
                "point": list(cs.confirm_el.centre),
                "reason": f"confirm 相談 P-point exchange ({pending.get('target') or cs.selected_name or 'item'})",
            }
            return result

        # 2. If we previously tapped a shop tile to select it, and `交換する` is STILL not primary,
        #    that tile was already sold out (`交換済`) or unselectable — mark it bought so we never loop!
        confirm_primary = cs.confirm_el is not None and cs.confirm_el.state == "primary"
        if not confirm_primary and st.consult_selected_target is not None:
            st.mark_consult_slot_bought(st.consult_selected_target.get("slot"))
            st.consult_selected_target = None

        budget = st.p_points
        bought_set = {tuple(s) for s in st.consult_bought_slots}
        avail_drinks = [d for d in cs.drinks if tuple(_slot_key(d.point)) not in bought_set]
        avail_cards = [c for c in cs.cards if tuple(_slot_key(c.point)) not in bought_set]
        actions_ranked: list[dict[str, Any]] = []

        affordable_drinks = [d for d in avail_drinks if d.price is None or d.price <= budget]
        if affordable_drinks:
            dr = produce_pick.rank_drink_picks(
                st.to_state_cfg(),
                [d.name for d in affordable_drinks],
                allow_skip=True,
                deals=deals,
            )
            top_d = next((x for x in dr if x.candidate is not None), None)
            if top_d is not None and top_d.delta_vs_base > 0:
                cand = next(d for d in affordable_drinks if d.name == top_d.candidate)
                actions_ranked.append({
                    "kind": "buy_drink",
                    "target": cand.name,
                    "delta_vs_base": round(top_d.delta_vs_base, 2),
                    "price": cand.price,
                    "label": cand.el.text,
                    "point": list(cand.point),
                    "slot": _slot_key(cand.point),
                })

        affordable_cards = [c for c in avail_cards if c.price is None or c.price <= budget]
        if affordable_cards:
            cr = produce_pick.rank_card_picks(
                st.to_state_cfg(),
                [c.name for c in affordable_cards],
                allow_skip=True,
                deals=deals,
            )
            top_c = next((x for x in cr if x.candidate is not None), None)
            if top_c is not None and top_c.delta_vs_base > 0:
                cand = next(c for c in affordable_cards if c.name == top_c.candidate)
                actions_ranked.append({
                    "kind": "buy_card",
                    "target": cand.name,
                    "delta_vs_base": round(top_c.delta_vs_base, 2),
                    "price": cand.price,
                    "label": cand.el.text,
                    "point": list(cand.point),
                    "slot": _slot_key(cand.point),
                })

        up_cost = (
            cs.upgrade_cost
            if cs.upgrade_cost is not None
            else (produce_master.consult_cost("upgrade", count=st.consult_upgrade_count) or 100)
        )
        if "upgrade" not in st.consult_skip_actions and cs.upgrade_el is not None and budget >= up_cost:
            ur = produce_pick.rank_upgrades(st.to_state_cfg(), deals=deals)
            if ur and ur[0].delta_vs_base > 0:
                actions_ranked.append({
                    "kind": "upgrade",
                    "target": ur[0].candidate,
                    "delta_vs_base": round(ur[0].delta_vs_base, 2),
                    "price": up_cost,
                    "label": cs.upgrade_el.text,
                    "point": list(cs.upgrade_el.centre),
                })

        del_cost = (
            cs.delete_cost
            if cs.delete_cost is not None
            else (produce_master.consult_cost("delete", count=st.consult_delete_count) or 100)
        )
        if "delete" not in st.consult_skip_actions and cs.delete_el is not None and budget >= del_cost and len(st.deck) > 6:
            dlr = produce_pick.rank_deletions(st.to_state_cfg(), allow_skip=True, deals=deals)
            top_del = next((x for x in dlr if x.candidate is not None), None)
            if top_del is not None and top_del.delta_vs_base > 0:
                actions_ranked.append({
                    "kind": "delete",
                    "target": top_del.candidate,
                    "delta_vs_base": round(top_del.delta_vs_base, 2),
                    "price": del_cost,
                    "label": cs.delete_el.text,
                    "point": list(cs.delete_el.centre),
                })

        actions_ranked.sort(key=lambda a: a["delta_vs_base"], reverse=True)

        # 3. If an item is ALREADY selected (`交換する` is `primary`), tap `交換する` instead of
        #    re-tapping the same card (which would open `スキルカード詳細`!).
        if confirm_primary and cs.confirm_el is not None:
            sel_norm = road.name_key(cs.selected_name or "").rstrip("+")
            wanted_selected = None
            if st.consult_selected_target is not None:
                wanted_selected = st.consult_selected_target
            elif actions_ranked and actions_ranked[0]["kind"] in ("buy_card", "buy_drink"):
                top_norm = road.name_key(str(actions_ranked[0]["target"])).rstrip("+")
                if not sel_norm or sel_norm == top_norm:
                    wanted_selected = actions_ranked[0]
            if wanted_selected is not None:
                result["recommendation"] = {
                    "best": {
                        "kind": "tap_exchange",
                        "item_kind": wanted_selected.get("kind"),
                        "target": cs.selected_name or wanted_selected.get("target"),
                        "slot": wanted_selected.get("slot"),
                        "price": wanted_selected.get("price"),
                    },
                    "options": actions_ranked,
                }
                result["planned_tap"] = {
                    "label": cs.confirm_el.text,
                    "point": list(cs.confirm_el.centre),
                    "reason": f"tap 交換する for selected {cs.selected_name or wanted_selected.get('target')}",
                }
                return result

        if actions_ranked:
            best_a = actions_ranked[0]
            result["recommendation"] = {"best": best_a, "options": actions_ranked}
            result["planned_tap"] = {
                "label": best_a["label"],
                "point": best_a["point"],
                "reason": f"相談 {best_a['kind']} {best_a['target']} (delta={best_a['delta_vs_base']:+.1f})",
            }
        elif cs.exit_el is not None:
            result["recommendation"] = {"best": {"kind": "exit", "reason": "no positive affordable 相談 option"}, "options": []}
            result["planned_tap"] = {
                "label": cs.exit_el.text,
                "point": list(cs.exit_el.centre),
                "reason": "exit 相談",
            }
        return result

    if info.kind == "upgrade_pick":
        up = parse_card_offers(v)
        result["parsed"] = up.to_dict()
        joined_up = " ".join(_all_texts(v))
        if "強化できません" in joined_up and st.consult_last_upgrade_slot is not None:
            if st.consult_last_upgrade_slot not in st.consult_unupgradeable_slots:
                st.consult_unupgradeable_slots.append(list(st.consult_last_upgrade_slot))
            st.consult_last_upgrade_slot = None
        eval_cfg = _picker_eval_state_cfg(st, up.candidates)
        confirm_ready = (
            up.confirm_el is not None
            and up.confirm_el.state != "dim"
            and "スキルカードが選択されていません" not in joined_up
            and "強化できません" not in joined_up
        )
        if confirm_ready and up.confirm_el is not None:
            picked_name = up.selected_name or (up.candidates[0].name if up.candidates else None)
            result["recommendation"] = {"action": "confirm_upgrade", "upgrade": picked_name}
            result["planned_tap"] = {
                "label": up.confirm_el.text,
                "point": list(up.confirm_el.centre),
                "reason": f"confirm skill card upgrade ({up.confirm_el.text})",
            }
            return result
        unup_set = {tuple(s) for s in st.consult_unupgradeable_slots}
        avail_cands = [c for c in up.candidates if tuple(_slot_key(c.point)) not in unup_set]
        db = rulelang.card_db()
        upgradeable = list(dict.fromkeys(
            c.name for c in avail_cands
            if not c.name.endswith("+") and f"{c.name}+" in db
        ))
        if upgradeable:
            ranked = produce_pick.rank_upgrades(eval_cfg, upgradeable, deals=deals)
            best = ranked[0]
            chosen = next((c for c in avail_cands if c.name == best.candidate), None)
            result["recommendation"] = {
                "upgrade": best.candidate,
                "delta_vs_base": round(best.delta_vs_base, 2),
                "ranked": [_pick_eval_dict(ev) for ev in ranked],
                "slot": _slot_key(chosen.point) if chosen is not None else None,
            }
            if chosen is not None:
                result["planned_tap"] = {
                    "label": chosen.el.text,
                    "point": list(chosen.point),
                    "reason": f"upgrade {chosen.name} (delta={best.delta_vs_base:+.1f})",
                }
        elif avail_cands:
            first = avail_cands[0]
            result["recommendation"] = {"upgrade": first.name, "delta_vs_base": 0.0, "ranked": [], "slot": _slot_key(first.point)}
            result["planned_tap"] = {
                "label": first.el.text,
                "point": list(first.point),
                "reason": f"upgrade {first.name}",
            }
        elif (cancel_el := up.skip_el or _find_bottom_cancel(v)) is not None:
            st.consult_skip_actions.add("upgrade")
            result["recommendation"] = {"action": "cancel_upgrade", "upgrade": None}
            result["planned_tap"] = {
                "label": cancel_el.text,
                "point": list(cancel_el.centre),
                "reason": "cancel upgrade picker (no upgradeable card left)",
            }
        return result

    if info.kind in ("delete_pick", "change_pick"):
        _plan_deck_removal_pick(
            v,
            st,
            result,
            mode="change" if info.kind == "change_pick" else "delete",
            deals=deals,
        )
        return result

    if info.kind == "event_choice":
        ev = parse_event_screen(v)
        result["parsed"] = ev.to_dict()
        if ev.selected_choice is not None:
            # Two-tap confirmation: choice is already previewed (orange `primary` / `>>`), tap again to confirm.
            pick = ev.selected_choice
            result["recommendation"] = {"action": "confirm_choice", "choice": pick.text}
            result["planned_tap"] = {
                "label": pick.text,
                "point": list(pick.centre),
                "reason": "confirm event choice (2nd tap)",
            }
        elif ev.choices:
            pick = choose_event_option(ev.choices, st, tooltips=ev.choice_tooltips)
            result["recommendation"] = {"action": "choose", "choice": pick.text}
            result["planned_tap"] = {
                "label": pick.text,
                "point": list(pick.centre),
                "reason": "preview event choice (1st tap)",
            }
        elif ev.skip_el is not None:
            result["recommendation"] = {"action": "skip"}
            result["planned_tap"] = {"label": ev.skip_el.text, "point": list(ev.skip_el.centre), "reason": "skip dialogue"}
        elif ev.fast_forward_el is not None:
            result["recommendation"] = {"action": "fast_forward"}
            result["planned_tap"] = {"label": ev.fast_forward_el.text, "point": list(ev.fast_forward_el.centre), "reason": "fast-forward dialogue"}
        elif ev.advance_el is not None:
            result["recommendation"] = {"action": "advance"}
            result["planned_tap"] = {"label": ev.advance_el.text, "point": list(ev.advance_el.centre), "reason": "advance event"}
        return result

    if info.kind == "popup_reward":
        cue = info.cues[0] if info.cues else "popup"
        is_supply_gift = cue in ("活動支給", "差し入れ")
        pitem_name = _extract_pitem_popup_name(v) if "pitem_popup" in info.cues else None
        if pitem_name:
            if state is not None:
                st.add_item(pitem_name)
            result["parsed"]["item"] = pitem_name
        card_popup_name = _extract_card_popup_name(v) if "card_popup" in info.cues else None
        if card_popup_name:
            if state is not None:
                st.deck.append(card_popup_name)
            result["parsed"]["acquired_card"] = card_popup_name
        tap_next_el = None if is_supply_gift else _find_tap_to_next_el(v)
        is_post_produce_or_judgement = (
            "判定" in info.cues
            or any(c in _POST_PRODUCE_BANNER_MARKERS for c in info.cues)
            or any(sub in _clean(c).upper() for c in info.cues for sub in _TAP_TO_NEXT_SUBSTRINGS)
        )
        rec_popup: dict[str, Any] = {"action": "dismiss_popup", "cues": list(info.cues)}
        if pitem_name:
            rec_popup["item"] = pitem_name
        if card_popup_name:
            rec_popup["acquired_card"] = card_popup_name
        result["recommendation"] = rec_popup
        if is_supply_gift:
            gift_el = _find_supply_gift_target(v)
            if gift_el is not None and gift_el.centre[1] >= 0.15:
                result["planned_tap"] = {
                    "label": gift_el.text.strip() or cue,
                    "point": list(gift_el.centre),
                    "reason": f"open {cue} gift/reward",
                }
                return result
            result["planned_tap"] = {
                "label": cue,
                "point": list(HUD_SAFE_TAP_POINT),
                "reason": f"open {cue} gift/reward",
            }
            return result
        if tap_next_el is not None:
            result["planned_tap"] = {
                "label": tap_next_el.text.strip() or "TAPで次へ",
                "point": list(tap_next_el.centre),
                "reason": f"advance popup ({cue})",
            }
            return result
        if is_post_produce_or_judgement:
            banner_btn_words = ("次へ", "閉じる", "OK", "完了", "終了")
            bottom_btns = [
                e for e in v.elements
                if e.kind == "button" and e.state != "dim" and e.centre[1] >= 0.70
            ]
            banner_btn = next(
                (e for w in banner_btn_words for e in bottom_btns if _clean(e.text) == _clean(w)),
                None,
            )
            if banner_btn is None:
                banner_btn = _find_any(v, banner_btn_words, ("button",))
            if banner_btn is not None:
                result["planned_tap"] = {
                    "label": banner_btn.text,
                    "point": list(banner_btn.centre),
                    "reason": f"advance post-produce banner ({cue})",
                }
                return result
            result["planned_tap"] = {
                "label": "TAPで次へ",
                "point": list(TAP_TO_NEXT_POINT),
                "reason": f"advance post-produce banner ({cue})",
            }
            return result
        result["planned_tap"] = {
            "label": "次へ",
            "point": list(POPUP_DISMISS_POINT),
            "reason": f"dismiss reward popup ({cue})",
        }
        return result

    if info.kind == "setup_modal":
        modal_title = info.cues[0] if info.cues else ""
        is_detail_modal = modal_title in ("スキルカード詳細", "Pドリンク詳細", "Pアイテム詳細")
        is_turn_end_modal = modal_title in _TURN_END_MODAL_TITLES
        is_retry_confirm_modal = modal_title == _RETRY_CONFIRM_MODAL_TITLE
        is_memory_photo_save_modal = modal_title == _MEMORY_PHOTO_SAVE_MODAL_TITLE
        if is_memory_photo_save_modal or is_retry_confirm_modal:
            st.post_produce = True
        modal_words = (
            ("プロデュース終了", "プロデュース 終了")
            if is_retry_confirm_modal
            else ("決定", "決定する")
            if is_memory_photo_save_modal
            else ("閉じる", "OK", "次へ", "決定", "決定する")
            if is_detail_modal
            else ("はい", "OK", "決定", "決定する")
            if is_turn_end_modal
            else (
                "再開する",
                "次へ",
                "休む",
                "開始する",
                "挑戦する",
                "決定",
                "決定する",
                "獲得",
                "獲得する",
                "交換",
                "交換する",
                "強化",
                "強化する",
                "削除",
                "削除する",
                "チェンジ",
                "チェンジする",
                "実行",
                "実行する",
                "進む",
                "はい",
                "OK",
                "閉じる",
            )
        )
        # Prefer active (`state != "dim"`) modal buttons in the lower half (`y >= 0.45`), prioritizing
        # modal footer buttons (`y >= 0.75`) and `primary` buttons so background buttons peeking out
        # above the modal are never tapped.
        min_btn_y = 0.75 if (is_turn_end_modal or is_retry_confirm_modal) else 0.45
        active_bottom_btns = sorted(
            (
                e for e in v.elements
                if e.kind == "button"
                and e.state != "dim"
                and e.centre[1] >= min_btn_y
                and (
                    not is_retry_confirm_modal
                    or ("再挑戦" not in _clean(e.text) and "無料" not in _clean(e.text))
                )
            ),
            key=lambda e: (e.centre[1] < 0.75, e.state != "primary"),
        )
        confirm_btn = next(
            (e for w in modal_words for e in active_bottom_btns if _clean(e.text) == _clean(w)),
            None,
        )
        if confirm_btn is None:
            if is_retry_confirm_modal:
                confirm_btn = _find_exact_or_contains(v, ("プロデュース終了",), ("button",))
                if confirm_btn is not None and (
                    "再挑戦" in _clean(confirm_btn.text) or "無料" in _clean(confirm_btn.text)
                ):
                    confirm_btn = None
            else:
                confirm_btn = _find_any(v, modal_words, ("button",))
        if confirm_btn is not None:
            result["recommendation"] = {"action": "dismiss_setup_modal", "modal": modal_title}
            result["planned_tap"] = {
                "label": confirm_btn.text,
                "point": list(confirm_btn.centre),
                "reason": (
                    "end failed produce run without retry (再挑戦確認 -> プロデュース終了)"
                    if is_retry_confirm_modal
                    else f"close detail modal ({modal_title})"
                    if is_detail_modal
                    else f"confirm setup modal ({modal_title or 'modal'})"
                ),
            }
            return result

        # Symmetric right-button fallback on verified allowlisted confirm modals when RapidOCR
        # misses the bright white-on-orange right confirm button (e.g. `レンタル可能` after
        # `step3_memory`) but detects the symmetric left `キャンセル` / `いいえ` button.
        is_allowlisted_confirm_modal = (
            (modal_title in _SETUP_MODAL_TITLES or is_memory_photo_save_modal)
            and not is_detail_modal
            and not is_retry_confirm_modal
        )
        if is_allowlisted_confirm_modal:
            cancel_btn = next(
                (
                    e
                    for e in v.elements
                    if e.kind == "button"
                    and e.state != "dim"
                    and e.centre[0] < 0.45
                    and e.centre[1] >= 0.80
                    and any(tok in _clean(e.text) for tok in ("キャンセル", "いいえ"))
                ),
                None,
            )
            if cancel_btn is not None:
                fallback_label = "次へ" if modal_title == "レンタル可能" else "決定"
                mirrored_pt = [
                    round(1.0 - cancel_btn.centre[0], 4),
                    round(cancel_btn.centre[1], 4),
                ]
                result["recommendation"] = {
                    "action": "dismiss_setup_modal",
                    "modal": modal_title,
                    "fallback": "symmetric_right_button",
                }
                result["planned_tap"] = {
                    "label": fallback_label,
                    "point": mirrored_pt,
                    "reason": f"confirm setup modal via symmetric right button ({modal_title})",
                }
        return result

    if info.kind == "setup_wizard":
        step_tag = info.cues[1] if len(info.cues) > 1 else ""
        joined_wizard = " ".join(_all_texts(v))
        result["parsed"] = {"step": step_tag, "label": info.cues[0] if info.cues else ""}
        if step_tag == "step4_confirm":
            # NEVER tap `獲得量上昇アイテム` / `使う` checkboxes; only tap `プロデュース開始` when AP is sufficient.
            ap_ok = "不足" not in joined_wizard
            ap_before: int | None = None
            ap_after: int | None = None
            if m := _AP_TRANSITION_RE.search(joined_wizard):
                ap_before, ap_after = int(m.group(1)), int(m.group(2))
                ap_ok = ap_ok and (ap_before >= ap_after >= 0)
            result["parsed"]["ap_before"] = ap_before
            result["parsed"]["ap_after"] = ap_after
            result["parsed"]["ap_sufficient"] = ap_ok
            if ap_ok:
                start_el = _find_any(v, ("プロデュース開始",), ("button", "text"))
                pt = list(start_el.centre) if start_el is not None else list(SETUP_NEXT_POINT)
                result["recommendation"] = {"action": "start_produce", "step": step_tag}
                result["planned_tap"] = {
                    "label": "プロデュース開始",
                    "point": pt,
                    "reason": "start 定期公演『初』 レジェンド produce (boost items untouched)",
                }
            else:
                result["recommendation"] = {"action": "stop_insufficient_ap", "step": step_tag}
            return result

        if step_tag == "rental_picker":
            # Friend rental support / memory picker: select the top eligible rental card,
            # then confirm `決定` once active/selected (never tap `リセット` or `おまかせ`).
            confirm_btn = next(
                (
                    e for e in v.elements
                    if e.kind in ("button", "text")
                    and e.centre[1] >= 0.78
                    and _clean(e.text) in (_clean("決定"), _clean("決定する"))
                ),
                None,
            )
            card_candidates = sorted(
                (
                    e for e in v.elements
                    if e.kind in ("tile", "button", "text")
                    and e.state != "dim"
                    and 0.20 <= e.centre[1] <= 0.77
                    and _clean(e.text)
                    and _clean(e.text) not in _RENTAL_PICKER_SKIP_EXACT
                    and not any(bad in _clean(e.text) for bad in ("リセット", "おまかせ", "絞り込", "リスト更新"))
                ),
                key=lambda e: (round(e.centre[1], 2), round(e.centre[0], 2)),
            )
            has_selected_card = any(e.state == "selected" for e in card_candidates) or "選択中" in joined_wizard
            confirm_ready = (
                confirm_btn is not None
                and confirm_btn.state != "dim"
                and (confirm_btn.state == "primary" or has_selected_card)
            )
            result["parsed"]["confirm_ready"] = confirm_ready
            result["parsed"]["candidates"] = [c.text for c in card_candidates[:6]]
            if confirm_ready and confirm_btn is not None:
                result["recommendation"] = {"action": "confirm_rental", "step": step_tag}
                result["planned_tap"] = {
                    "label": confirm_btn.text,
                    "point": list(confirm_btn.centre),
                    "reason": "confirm selected friend rental card (決定)",
                }
            elif card_candidates:
                pick = card_candidates[0]
                result["recommendation"] = {
                    "action": "select_rental_card",
                    "step": step_tag,
                    "pick": pick.text,
                }
                result["planned_tap"] = {
                    "label": pick.text,
                    "point": list(pick.centre),
                    "reason": f"select top friend rental card ({pick.text})",
                }
            else:
                result["recommendation"] = {
                    "action": "select_rental_card",
                    "step": step_tag,
                    "pick": "top_rental_card",
                }
                result["planned_tap"] = {
                    "label": "レンタルカード",
                    "point": list(RENTAL_FIRST_CARD_POINT),
                    "reason": "select top friend rental card (grid fallback)",
                }
            return result

        # Steps 1-3: fill empty `レンタルのみ` slot on step2/step3 before advancing via `次へ`
        # (never tap `おまかせ` or `リセット`).
        if step_tag in ("step2_support", "step3_memory"):
            rental_slot = next(
                (
                    e for e in v.elements
                    if e.kind in ("button", "text")
                    and "レンタルのみ" in _clean(e.text)
                    and e.centre[1] < 0.85
                ),
                None,
            )
            if rental_slot is not None:
                result["parsed"]["empty_rental_slot"] = True
                result["recommendation"] = {
                    "action": "open_rental_picker",
                    "step": step_tag,
                }
                result["planned_tap"] = {
                    "label": rental_slot.text,
                    "point": list(rental_slot.centre),
                    "reason": f"open empty friend rental slot ({step_tag})",
                }
                return result
        if step_tag == "step1_idol" and not st.idol:
            # Auto-detect the currently selected idol from step-1 header OCR when `idol` wasn't passed.
            for e in v.elements:
                if e.centre[1] < 0.22 and len(_clean(e.text)) >= 2:
                    info_idol = produce_master.idol_plan(e.text)
                    if info_idol is not None:
                        st.apply_idol(info_idol, override_plan=True)
                        result["parsed"]["detected_idol"] = info_idol.character_name
                        result["parsed"]["detected_plan"] = info_idol.plan
                        break
        if step_tag == "step1_idol" and st.idol:
            already = any(like(e.text, st.idol) and e.centre[1] < 0.20 for e in v.elements)
            if not already:
                idol_el = next(
                    (e for e in v.elements if e.kind in ("button", "text") and like(e.text, st.idol) and e.state != "selected"),
                    None,
                )
                if idol_el is not None:
                    result["recommendation"] = {"action": "select_idol", "idol": st.idol}
                    result["planned_tap"] = {
                        "label": idol_el.text,
                        "point": list(idol_el.centre),
                        "reason": f"select idol {st.idol}",
                    }
                    return result
        next_el = _find_any(v, ("次へ",), ("button", "text"))
        pt = list(next_el.centre) if next_el is not None else list(SETUP_NEXT_POINT)
        result["recommendation"] = {"action": "setup_next", "step": step_tag}
        result["planned_tap"] = {
            "label": next_el.text if next_el is not None else "次へ",
            "point": pt,
            "reason": f"advance setup wizard ({step_tag})",
        }
        return result

    if info.kind == "lesson_or_exam":
        result["recommendation"] = {"action": "handoff_battle", "reason": "delegate to battle solver loop"}
        return result

    if info.kind == "exam_ranking":
        failed = "不合格" in info.cues
        # Tap bottom `次へ` / `終了` (never bottom-left `再挑戦`, never `ログ`, never a rank row).
        next_btn = next(
            (
                e for e in v.elements
                if e.kind == "button"
                and e.centre[1] >= 0.80
                and e.centre[0] >= 0.30
                and _clean(e.text) in (_clean("次へ"), _clean("終了"), _clean("完了"))
                and "再挑戦" not in _clean(e.text)
            ),
            None,
        )
        if next_btn is None:
            next_btn = next(
                (
                    e for e in v.elements
                    if e.kind == "button"
                    and _clean(e.text) in (_clean("次へ"), _clean("終了"), _clean("完了"))
                    and "再挑戦" not in _clean(e.text)
                ),
                None,
            )
        label = next_btn.text if next_btn is not None else "次へ"
        pt = list(next_btn.centre) if next_btn is not None else list(EXAM_RANKING_NEXT_POINT)
        result["parsed"] = {"failed": failed}
        result["recommendation"] = {
            "action": "advance_exam_ranking",
            "failed": failed,
        }
        result["planned_tap"] = {
            "label": label,
            "point": pt,
            "reason": (
                "advance exam ranking (不合格 -> 次へ, skipping 再挑戦)"
                if failed
                else "advance exam ranking (次へ)"
            ),
        }
        return result

    if info.kind == "result":
        st.post_produce = True
        res = parse_result_screen(v)
        result["parsed"] = {k: val for k, val in res.items() if k != "done_el"}
        done_el = res["done_el"]
        if done_el is not None:
            done_label = done_el.text.strip() or "TAP"
            if _is_result_generate_label(done_label):
                action = "generate_memory"
                reason = "generate produce memory"
            elif _is_result_advance_label(done_label):
                action = "advance_result"
                reason = "advance produce result"
            else:
                action = "finish"
                reason = "complete produce result"
            result["recommendation"] = {
                "action": action,
                "rank": res["rank"],
                "score": res["score"],
                "memory_generated": res["memory_generated"],
            }
            result["planned_tap"] = {
                "label": done_label,
                "point": list(done_el.centre),
                "reason": reason,
            }
        elif res.get("is_produce_complete"):
            result["recommendation"] = {
                "action": "advance_result",
                "rank": res["rank"],
                "score": res["score"],
                "memory_generated": res["memory_generated"],
            }
            result["planned_tap"] = {
                "label": "次へ",
                "point": list(PRODUCE_COMPLETE_NEXT_POINT),
                "reason": "advance プロデュース完了 (次へ fallback)",
            }
        elif res.get("is_terminal_text"):
            result["recommendation"] = {
                "action": "finish",
                "rank": res["rank"],
                "score": res["score"],
                "memory_generated": res["memory_generated"],
            }
        else:
            result["recommendation"] = {
                "action": "wait_result",
                "rank": res["rank"],
                "score": res["score"],
                "memory_generated": res["memory_generated"],
            }
        return result

    if info.kind == "lobby":
        if st.post_produce:
            result["recommendation"] = {
                "action": "finish",
                "rank": st.final_rank,
                "score": st.final_score,
                "memory_generated": st.memory_generated,
            }
            return result
        btn = _find_exact_or_contains(v, ("プロデュース中", "プロデュース"), ("button", "text"))
        if btn is not None:
            is_resume = "プロデュース中" in _clean(btn.text)
            result["recommendation"] = {"action": "enter_produce"}
            result["planned_tap"] = {
                "label": btn.text,
                "point": list(btn.centre),
                "reason": "resume プロデュース中" if is_resume else "open プロデュース",
            }
        return result

    if info.kind == "scenario_select":
        if st.post_produce:
            result["recommendation"] = {
                "action": "finish",
                "rank": st.final_rank,
                "score": st.final_score,
                "memory_generated": st.memory_generated,
            }
            return result
        target = None
        reason = ""
        # Always target 初 レジェンド (LEGEND) exclusively — never select Regular / Pro / Master.
        legend_btn = _find_any(v, ("レジェンド", "LEGEND"), ("button",))
        legend_any = legend_btn or _find_any(v, ("レジェンド", "LEGEND"), ("text",))
        other_diff_visible = any(
            _clean(w).upper() in _clean(e.text).upper()
            for e in v.elements
            for w in _SKIPPED_DIFFICULTIES
        )
        skipped_norm = {_clean(w).upper() for w in _SKIPPED_DIFFICULTIES}

        if other_diff_visible:
            # On the difficulty selector: pick レジェンド if unselected, else advance once selected.
            if legend_any is not None and legend_any.state != "selected":
                target, reason = legend_any, "select 初 レジェンド (Legend) difficulty"
            elif legend_any is not None:
                cand = _find_any(v, ("次へ", "決定する", "決定", "開始する", "プロデュース開始"), ("button",))
                if cand is not None and _clean(cand.text).upper() not in skipped_norm:
                    target, reason = cand, f"confirm 初 レジェンド ({cand.text})"
            else:
                # Real 定期公演『初』 RPM lobby (`01_hajime_rpm`): switch to Legend via the `⇄` toggle at (65, 590).
                joined_scen = " ".join(_all_texts(v))
                if any(w in joined_scen for w in ("定期公演", "『初』", "HAJIME")):
                    result["recommendation"] = {
                        "action": "toggle_legend_mode",
                        "scenario": st.scenario,
                        "difficulty": st.difficulty,
                        "label": "初 レジェンド切替",
                    }
                    result["planned_tap"] = {
                        "label": "初 レジェンド切替",
                        "point": list(LEGEND_TOGGLE_POINT),
                        "reason": "toggle 定期公演『初』 from RPM to レジェンド mode (⇄)",
                    }
                    return result
        else:
            if st.idol:
                idol_el = next(
                    (e for e in v.elements if e.kind in ("button", "text") and like(e.text, st.idol) and e.state != "selected"),
                    None,
                )
                if idol_el is not None:
                    target, reason = idol_el, f"select idol {st.idol}"
            if target is None and legend_btn is not None and legend_btn.state != "selected":
                target, reason = legend_btn, "select 初 レジェンド (Legend) difficulty"
            if target is None:
                cand = _find_any(
                    v,
                    ("プロデュース再開", "再開する", "定期公演『初』", "定期公演", "プロデュース開始", "開始する", "次へ", "決定する"),
                    ("button", "text"),
                )
                if cand is not None and _clean(cand.text).upper() not in skipped_norm:
                    target = cand
                    reason = f"advance 初 レジェンド setup ({cand.text})"

        if target is not None:
            result["recommendation"] = {
                "action": "setup_step",
                "scenario": st.scenario,
                "difficulty": st.difficulty,
                "label": target.text,
            }
            result["planned_tap"] = {"label": target.text, "point": list(target.centre), "reason": reason}
        return result

    return result


# ───────────────────────────── guarded tap & procedures ─────────────────────────────

async def guarded_tap(
    r: Run,
    guard: ProduceGuard,
    view: View,
    el: El,
    reason: str,
    *,
    dry_run: bool = False,
    point: tuple[float, float] | None = None,
    allow_cancel: bool = False,
    allow_unknown_dialog: bool = False,
    state: ProduceState | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Run `ProduceGuard.check_tap` before any tap; abort with error step on `GuardBlocked`."""
    try:
        audit = guard.check_tap(
            view,
            el.text,
            reason,
            allow_cancel=allow_cancel,
            allow_unknown_dialog=allow_unknown_dialog,
        )
    except GuardBlocked as err:
        await r.step(
            f"GUARD BLOCKED [{err.category}]: {err.reason} (matched={err.matched_text!r})",
            "error",
        )
        if state is not None:
            state.status = "guard_blocked"
            state.guard_audit = list(guard.audit_log)
            state.guard_block = {
                "category": err.category,
                "matched_text": err.matched_text,
                "reason": err.reason,
                "label": err.label,
                "tap_reason": err.tap_reason,
            }
            if data_dir is not None:
                save_run(data_dir, state, {"ts": time.time(), "event": "guard_blocked", **state.guard_block})
        raise

    pt = point or el.centre
    if dry_run:
        await r.step(f"[dry_run] would tap 「{el.text}」 @ ({pt[0]:.3f},{pt[1]:.3f}) · {reason}")
        return audit

    await r.tap(el, reason, point=pt)
    return audit


_CLEAR_SCORE_RE = re.compile(
    r"(?:クリア(?:目標)?|CLEAR.{0,2}で)\s*[:：]?\s*(\d[\d,]*)",
    re.IGNORECASE,
)
_CLEAR_SCORE_PREFIX_RE = re.compile(
    r"(\d[\d,]*)\s*CLEAR.{0,2}で",
    re.IGNORECASE,
)
_PERFECT_SCORE_RE = re.compile(
    r"(?:パーフェクト(?:目標)?|PERFECT(?:目標|.{0,2}で)?)\s*[:：]?\s*(\d[\d,]*)",
    re.IGNORECASE,
)
_PERFECT_SCORE_PREFIX_RE = re.compile(
    r"(\d[\d,]*)\s*PERFECT.{0,2}で",
    re.IGNORECASE,
)


def _parse_battle_mode(scene: Any, state: ProduceState) -> tuple[bool, float | None, float | None]:
    """Infer `(is_lesson, clear_score, perfect_score)` from the battle screen OCR and `ProduceState`."""
    v = _as_view(scene) if scene is not None else View([], 0.0)
    texts = _all_texts(v)
    joined = " ".join(texts)
    top_hud_joined = " ".join(_clean(e.text) for e in v.elements if e.centre[1] < 0.28)
    clear_score: float | None = None
    perfect_score: float | None = None
    if m := _CLEAR_SCORE_RE.search(joined):
        clear_score = float(m.group(1).replace(",", ""))
    else:
        for t in texts:
            if m := _CLEAR_SCORE_PREFIX_RE.search(t):
                clear_score = float(m.group(1).replace(",", ""))
                break
    if m := _PERFECT_SCORE_RE.search(joined):
        perfect_score = float(m.group(1).replace(",", ""))
    else:
        for t in texts:
            if m := _PERFECT_SCORE_PREFIX_RE.search(t):
                perfect_score = float(m.group(1).replace(",", ""))
                break

    has_lesson_cue = (
        clear_score is not None
        or perfect_score is not None
        or any(w in joined for w in ("クリア目標", "CLEARまで", "PERFECTまで", "パーフェクト", "レッスン", "レジェンドボーナス"))
        or bool(_TOP_HUD_LESSON_TARGET_RE.search(top_hud_joined))
    )
    has_exam_cue = any(w in joined for w in ("中間試験", "最終試験")) or bool(_BATTLE_RANK_RE.search(joined))

    if has_lesson_cue and not any(w in joined for w in ("中間試験", "最終試験")):
        return True, clear_score, perfect_score
    if has_exam_cue:
        return False, clear_score, perfect_score
    # Fall back to last weekly schedule action or midterm/final week number.
    for ev in reversed(state.history):
        if ev.get("screen") == "week_schedule":
            kind = (ev.get("recommendation") or {}).get("kind")
            if kind == "exam":
                return False, clear_score, perfect_score
            if kind in ("lesson", "oikomi"):
                return True, clear_score, perfect_score
            break
    if state.week in (state.midterm_week, state.total_weeks):
        return False, clear_score, perfect_score
    return True, clear_score, perfect_score


def _infer_lesson_sp(view: View | None, state: ProduceState) -> bool:
    """Infer whether the active lesson is an SP lesson from HUD text or the latest week-schedule choice."""
    if view is not None:
        joined = " ".join(_all_texts(view)).upper()
        if "SPレッスン" in joined or re.search(r"(?<![A-Z])SP(?![A-Z])", joined):
            return True
    for ev in reversed(state.history):
        if ev.get("screen") == "week_schedule":
            rec = ev.get("recommendation") or {}
            act = rec.get("action")
            if isinstance(act, Mapping) and act.get("sp") is not None:
                return bool(act["sp"])
            ranked = rec.get("ranked")
            if isinstance(ranked, Sequence) and ranked and isinstance(ranked[0], Mapping):
                if ranked[0].get("sp") is not None:
                    return bool(ranked[0]["sp"])
            break
    return False


_BATTLE_TURNS_LEFT_RE = re.compile(
    r"(?:残り?\s*(\d{1,2})\s*ターン|残り?ター(?:ン|数)?\s*[:：]?\s*(\d{1,2}))"
)
_HUD_RIVAL_SCORE_RE = re.compile(r"(\d[\d,]{4,7})(?:\s*Pt)?", re.IGNORECASE)


def _parse_battle_turns_left(view: View) -> int | None:
    """Extract remaining turn count from battle HUD OCR (e.g. `残り12ターン` or top-right turn dial)."""
    joined = " ".join(_all_texts(view))
    if m := _BATTLE_TURNS_LEFT_RE.search(joined):
        return int(m.group(1) or m.group(2))
    has_turn_label = any(
        e.centre[1] < 0.25 and any(w in _clean(e.text) for w in ("残りター", "残りターン", "残ター"))
        for e in view.elements
    )
    if has_turn_label:
        cands: list[int] = []
        for e in view.elements:
            if e.centre[1] >= 0.22 or e.centre[0] < 0.70:
                continue
            ct = _clean(e.text)
            if re.fullmatch(r"\d{1,2}", ct):
                val = int(ct)
                if 1 <= val <= 25:
                    cands.append(val)
        if cands:
            return max(cands)
    return None


def _parse_battle_hud_rival_score(view: View) -> int | None:
    """Extract the highest top-HUD rival/target score (`y < 0.28`), excluding lesson/stamina counters."""
    scores: list[int] = []
    for e in view.elements:
        if e.centre[1] >= 0.28:
            continue
        ct = _clean(e.text)
        if not ct or "/" in ct:
            continue
        up = ct.upper()
        if any(w in up for w in ("CLEAR", "PERFECT")) or any(w in ct for w in ("クリア", "パーフェクト")):
            continue
        for m in _HUD_RIVAL_SCORE_RE.finditer(ct):
            try:
                scores.append(int(m.group(1).replace(",", "")))
            except ValueError:
                pass
    return max(scores) if scores else None


def _infer_exam_kind(view: View | None, state: ProduceState) -> str:
    """Infer `'midterm'` or `'final'` from battle HUD, `produce_master.week_schedule`, or `state.week`."""
    if view is not None:
        joined = " ".join(_all_texts(view))
        if "最終試験" in joined:
            return "final"
        if "中間試験" in joined:
            return "midterm"
        turns_left = _parse_battle_turns_left(view)
        if turns_left is not None and turns_left >= 12:
            return "final"
        rival_score = _parse_battle_hud_rival_score(view)
        if rival_score is not None and rival_score >= 30_000:
            return "final"
    last_spec = getattr(state, "last_battle_spec", None)
    if isinstance(last_spec, Mapping):
        if last_spec.get("kind") == "final":
            return "final"
        try:
            if int(last_spec.get("target_score") or 0) >= 30_000:
                return "final"
        except (TypeError, ValueError):
            pass
        rivals = last_spec.get("rivals")
        if isinstance(rivals, Sequence) and not isinstance(rivals, (str, bytes)):
            for rv in rivals:
                if isinstance(rv, Mapping):
                    try:
                        if int(rv.get("score") or rv.get("target_score") or 0) >= 30_000:
                            return "final"
                    except (TypeError, ValueError):
                        pass
    sched = produce_master.week_schedule(state.week)
    if sched and sched.get("exam_kind") in ("midterm", "final"):
        return str(sched["exam_kind"])
    return "midterm" if state.week <= state.midterm_week else "final"


def _play_battle_accepts_spec(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for p in sig.parameters.values():
        if p.name == "battle_spec" or p.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


async def _run_battle_handoff(
    r: Run,
    state: ProduceState,
    *,
    think: float = 1.0,
    guard: ProduceGuard | None = None,
    view: View | None = None,
    is_lesson: bool | None = None,
    clear_score: float | None = None,
    perfect_score: float | None = None,
    drink_coords: list[tuple[int, int]] | None = None,
) -> str:
    """Delegate an active produce lesson or exam battle to `road.play_battle` and sync drinks/stamina back.

    Consults `produce_master.lesson_spec` (for lessons) and `produce_master.exam_spec` (for W10 midterm
    and W18 final exams) so HUD gaps fall back to exact masterdata thresholds, turn counts, score
    curves, criteria weights, and rival rank targets.
    """
    if view is not None:
        sync_bottom_bar_drinks(state, view)
    inferred_lesson, parsed_clear, parsed_perfect = _parse_battle_mode(view, state)
    eff_lesson = inferred_lesson if is_lesson is None else bool(is_lesson)
    eff_clear = parsed_clear if clear_score is None else clear_score
    eff_perfect = parsed_perfect if perfect_score is None else perfect_score

    battle_spec: dict[str, Any] | None = None
    if eff_lesson:
        is_sp = _infer_lesson_sp(view, state)
        lspec = produce_master.lesson_spec(
            state.week,
            sp=is_sp,
            family=state.family or state.specialty or None,
        )
        if lspec is not None:
            # Prefer clearly read HUD `CLEARまで`/`PERFECTまで`; fall back to exact masterdata.
            if eff_clear is None:
                eff_clear = float(lspec.clear_score)
            if eff_perfect is None:
                eff_perfect = float(lspec.perfect_score)
            battle_spec = {
                "kind": "lesson",
                "week": lspec.week if lspec.week is not None else state.week,
                "tier": lspec.tier,
                "sp": lspec.kind == "sp",
                "turns": lspec.turns,
                "clear_score": int(eff_clear),
                "perfect_score": int(eff_perfect),
                "stamina_cost": lspec.stamina_cost,
                "stat_gain_clear": lspec.stat_gain_clear,
                "stat_gain_perfect": lspec.stat_gain_perfect,
                "gimmicks": [dict(g) for g in lspec.gimmicks],
            }
    else:
        exam_kind = _infer_exam_kind(view, state)
        espec = produce_master.exam_spec(exam_kind, idol=state.idol or None)
        if espec is not None:
            mults = espec.score_mults(
                float(state.stats.get("vo", 0)),
                float(state.stats.get("da", 0)),
                float(state.stats.get("vi", 0)),
            )
            battle_spec = {
                "kind": espec.kind,
                "week": espec.week,
                "turns": espec.turns,
                "rank_threshold": espec.rank_threshold,
                "parameter_baseline": espec.parameter_baseline,
                "base_score": espec.base_score,
                "criteria": dict(espec.criteria),
                "weights": dict(espec.weights),
                "curve": [list(pt) for pt in espec.curve],
                "mults": mults,
                "rivals": [dict(rv) for rv in espec.rivals],
                "target_score": espec.target_score(1),
                "pass_target_score": espec.target_score(espec.rank_threshold),
                "gimmicks": [dict(g) for g in espec.gimmicks],
                "battle_config_id": espec.battle_config_id,
                "audition_difficulty_id": espec.audition_difficulty_id,
            }

    state.last_battle_spec = battle_spec
    objective = "lesson" if eff_lesson else "mean"
    mode_tag = "lesson" if eff_lesson else (battle_spec["kind"] if battle_spec else "exam")
    await r.step(
        f"handing off {mode_tag} battle (week {state.week}, plan {state.plan}, "
        f"objective={objective}, clear={eff_clear}, perfect={eff_perfect}, "
        f"drinks={list(state.drinks)}, think={think}s)"
    )
    eff_drink_coords = list(drink_coords) if drink_coords is not None else list(PRODUCE_DRINK_SLOTS)
    call_kwargs: dict[str, Any] = {
        "drinks": list(state.drinks),
        "is_lesson": eff_lesson,
        "clear_score": eff_clear,
        "perfect_score": eff_perfect,
        "objective": objective,
        "guard": guard,
        "drink_coords": eff_drink_coords,
    }
    if battle_spec is not None and _play_battle_accepts_spec(road.play_battle):
        call_kwargs["battle_spec"] = battle_spec
    outcome = await road.play_battle(r, think, **call_kwargs)
    battle_res = getattr(r, "battle_result", None)
    mirror = getattr(r, "road_mirror", None)
    if isinstance(battle_res, Mapping):
        if battle_res.get("drinks") is not None:
            state.drinks = [str(d) for d in battle_res["drinks"]]
        if battle_res.get("stamina") is not None:
            state.stamina = max(0, int(battle_res["stamina"]))
        if battle_res.get("max_stamina") is not None:
            state.max_stamina = max(state.max_stamina, int(battle_res["max_stamina"]))
        if battle_res.get("deck"):
            state.deck = [str(c) for c in battle_res["deck"]]
        if battle_res.get("items"):
            state.items = [str(it) for it in battle_res["items"]]
    elif mirror is not None and getattr(mirror, "s", None) is not None:
        state.drinks = mirror.remaining_drinks()
        state.stamina = max(0, int(mirror.s.stamina))
        state.max_stamina = max(state.max_stamina, int(mirror.s.max_stamina))
    state.updated_at = time.time()
    return outcome


UNKNOWN_LOADING_MAX_RETRIES = 45
UNKNOWN_HUD_MAX_RETRIES = 10
UNKNOWN_HUD_STATIC_TAP_STREAK = 4
UNKNOWN_STRICT_MAX_RETRIES = 4
UNKNOWN_RETRY_SLEEP_S = 1.0
NO_PLANNED_TAP_MAX_STREAK = 4
_NO_TAP_INTENTIONAL_ACTIONS: frozenset[str] = frozenset({
    "wait_result",
    "loading",
    "finish",
    "handoff_battle",
})

_PRODUCE_HUD_TRANSITION_MARKERS: tuple[str, ...] = (
    "審査基準",
    "審查基準",
    "中間まで",
    "最終まで",
    "休む",
    "UP!",
    "/3000",
    "PERFECT",
    "CLEAR",
)


def _is_produce_hud_transition(v: View) -> bool:
    """Return True when an `unknown` frame still shows in-produce HUD markers (heal/week/stat animation)."""
    joined = " ".join(_all_texts(v))
    if not joined:
        return False
    joined_upper = joined.upper()
    if any(tok in joined or tok in joined_upper for tok in _PRODUCE_HUD_TRANSITION_MARKERS):
        return True
    return bool(
        _STAMINA_RE.search(joined)
        or _MIDTERM_WEEKS_RE.search(joined)
        or _FINAL_WEEKS_RE.search(joined)
        or _REMAINING_WEEKS_RE.search(joined)
        or _WEEK_NUM_RE.search(joined)
    )


def _scene_signature(v: View) -> tuple[float, tuple[tuple[str, str], ...]]:
    return (
        float(getattr(v, "ts", 0.0)),
        tuple((e.kind, _clean(e.text)) for e in v.elements),
    )


def _detect_action_loop(
    recent_strict: Sequence[tuple[str, tuple[str, ...], str, tuple[int, int]]],
    recent_coarse: Sequence[tuple[str, str, tuple[int, int]]],
) -> str | None:
    """Detect repeating 1-, 2-, or 3-step non-battle action loops despite OCR noise.

    - 1-step (`A, A, A, A` strict or `A*6` coarse)
    - 2-step (`A, B, A, B, A, B` on strict or coarse)
    - 3-step (`A, B, C, A, B, C, A, B, C` on strict or coarse)
    """
    if len(recent_strict) >= 4 and len(set(recent_strict[-4:])) == 1:
        return "1-step"
    if len(recent_coarse) >= 6 and len(set(recent_coarse[-6:])) == 1:
        return "1-step"
    for seq in (recent_strict, recent_coarse):
        if (
            len(seq) >= 6
            and seq[-6] == seq[-4] == seq[-2]
            and seq[-5] == seq[-3] == seq[-1]
            and seq[-6] != seq[-5]
        ):
            return "2-step"
        if (
            len(seq) >= 9
            and list(seq[-9:-6]) == list(seq[-6:-3]) == list(seq[-3:])
            and len(set(seq[-3:])) >= 2
        ):
            return "3-step"
    return None


def _el_for_planned_tap(v: View, planned: Mapping[str, Any]) -> El:
    label = str(planned.get("label") or "")
    pt = planned.get("point") or [0.5, 0.5]
    px, py = float(pt[0]), float(pt[1])
    for e in v.elements:
        if e.text == label and abs(e.centre[0] - px) < 0.02 and abs(e.centre[1] - py) < 0.02:
            return e
    for e in v.elements:
        if _clean(e.text) == _clean(label) and abs(e.centre[0] - px) < 0.10 and abs(e.centre[1] - py) < 0.10:
            return e
    return El("button", (max(0.0, px - 0.05), max(0.0, py - 0.025), 0.1, 0.05), label)


async def produce_scout(r: Run) -> str:
    """Read-only live produce inspection: classify screen, check guardrails, and log recommendations."""
    deals = max(4, int(r.args.get("deals", "16") or "16"))
    idol = str(r.args.get("idol", "") or "").strip()
    plan = (r.args.get("plan") or "").strip()
    guard = ProduceGuard()
    state = ProduceState(run_id="scout", idol=idol, plan=plan, dry_run=True)

    v = await r.scene(what="current screen for produce-scout")
    report = scout_scene(v, state, deals=deals, guard=guard)
    screen = report["screen"]
    danger = report["screen_info"]["danger"]

    await r.step(
        f"screen={screen} dangerous={danger['dangerous']} consult={danger['in_consult_shop']} "
        f"cues={report['screen_info']['cues']}"
    )
    if danger["dangerous"]:
        await r.step(
            f"DANGER detected: categories={danger['categories']} matches={danger['matches']}",
            "error",
        )
        return f"scout: danger ({', '.join(danger['categories'])})"

    if report["parsed"]:
        await r.step("parsed: " + json.dumps(report["parsed"], ensure_ascii=False))
    if report["recommendation"] is not None:
        await r.step("recommendation: " + json.dumps(report["recommendation"], ensure_ascii=False))
    if report["planned_tap"] is not None:
        pt = report["planned_tap"]
        await r.step(f"recommended tap (read-only): 「{pt['label']}」 @ {pt['point']} · {pt['reason']}")

    rec = report["recommendation"] or {}
    detail = (
        rec.get("kind")
        or rec.get("pick")
        or rec.get("upgrade")
        or rec.get("delete")
        or (rec.get("best") or {}).get("kind")
        or rec.get("action")
        or "none"
    )
    return f"scout: {screen} -> {detail}"


async def produce_play(r: Run) -> str:
    """Guarded state-machine loop driving a 定期公演『初』 produce run.

    Defaults to `dry_run=1` (zero taps, logs planned decisions and persists run history).
    Every tap and every screen passes through `ProduceGuard`; any danger or forbidden
    button triggers `GuardBlocked` and aborts immediately without tapping.
    """
    dry_run = str(r.args.get("dry_run", "1")).strip() != "0"
    scenario = str(r.args.get("scenario", DEFAULT_SCENARIO) or DEFAULT_SCENARIO).strip()
    difficulty = str(r.args.get("difficulty", DEFAULT_DIFFICULTY) or DEFAULT_DIFFICULTY).strip().lower()
    idol = str(r.args.get("idol", "") or "").strip()
    max_steps = max(1, int(r.args.get("max_steps", "200") or "200"))
    deals = max(4, int(r.args.get("deals", "16") or "16"))
    think = max(0.25, float(r.args.get("think", "1") or "1"))
    plan = str(r.args.get("plan", "") or "").strip()

    guard = ProduceGuard()
    state = ProduceState(
        run_id=make_run_id(scenario, idol, difficulty),
        scenario=scenario,
        difficulty=difficulty,
        idol=idol,
        plan=plan,
        dry_run=dry_run,
    )
    data_dir = _data_dir_for(r)
    run_file = save_run(data_dir, state)
    await r.step(
        f"produce-play start: scenario={scenario} difficulty={difficulty} idol={idol or 'auto'} "
        f"plan={state.plan} dry_run={int(dry_run)} max_steps={max_steps} log={run_file.name}"
    )

    prev_sig: tuple[float, tuple[tuple[str, str], ...]] | None = None
    recent_strict_actions: list[tuple[str, tuple[str, ...], str, tuple[int, int]]] = []
    recent_coarse_actions: list[tuple[str, str, tuple[int, int]]] = []
    unknown_streak = 0
    hud_transition_streak = 0
    hud_static_sig: tuple[tuple[str, str], ...] | None = None
    hud_static_streak = 0
    loading_streak = 0
    result_wait_streak = 0
    no_tap_streak = 0
    seen_result = False
    steps_taken = 0

    try:
        for step_idx in range(1, max_steps + 1):
            v = await r.scene(what="produce screen")
            sig = _scene_signature(v)
            if dry_run and prev_sig is not None and sig == prev_sig:
                state.status = "dry_run_done"
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state)
                await r.step("dry_run: screen unchanged after recommendation; stopping cleanly")
                return f"dry_run complete after {steps_taken} step(s) (log: {run_file.name})"
            prev_sig = sig

            # Immediate scene-level guardrail gate before any decision.
            danger = guard.classify(v)
            if danger.dangerous:
                first = danger.matches[0]
                await guarded_tap(
                    r,
                    guard,
                    v,
                    El("button", (0.5, 0.5, 0.1, 0.05), first.matched_text or "danger"),
                    f"scene danger gate ({', '.join(danger.categories)})",
                    dry_run=dry_run,
                    state=state,
                    data_dir=data_dir,
                )

            report = scout_scene(v, state, deals=deals, guard=guard)
            screen = report["screen"]
            steps_taken += 1

            event: dict[str, Any] = {
                "ts": time.time(),
                "step": step_idx,
                "screen": screen,
                "week": state.week,
                "stamina": state.stamina,
                "max_stamina": state.max_stamina,
                "p_points": state.p_points,
                "stats": dict(state.stats),
                "dry_run": dry_run,
                "recommendation": report["recommendation"],
                "planned_tap": report["planned_tap"],
            }

            if screen == "unknown":
                result_wait_streak = 0
                no_tap_streak = 0
                state.history.append(event)
                save_run(data_dir, state, event)
                is_blank = not v.elements
                is_loading_text = (not is_blank) and any(
                    any(tok in _clean(e.text).upper() for tok in ("LOADING", "ダウンロード中", "移動中", "通信中"))
                    for e in v.elements
                )
                is_post_produce_reveal = state.post_produce and not dry_run
                is_blank_or_loading = is_blank or (is_loading_text and hasattr(r, "tapped_at"))
                is_hud_transition = (
                    not is_post_produce_reveal
                    and not is_blank_or_loading
                    and _is_produce_hud_transition(v)
                )
                if (is_post_produce_reveal or is_blank_or_loading) and not dry_run:
                    unknown_streak = 0
                    hud_static_sig = None
                    hud_static_streak = 0
                    loading_streak += 1
                    wait_kind = (
                        "post-produce reveal/transition"
                        if is_post_produce_reveal and not is_blank_or_loading
                        else "loading/transition"
                    )
                    await r.step(
                        f"step {step_idx}: {wait_kind} ({loading_streak}/{UNKNOWN_LOADING_MAX_RETRIES}): "
                        f"{report['screen_info']['summary']}"
                    )
                    if loading_streak >= UNKNOWN_LOADING_MAX_RETRIES:
                        state.status = "stopped"
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state)
                        return f"stopped safely on unknown screen after {steps_taken} step(s)"
                elif is_hud_transition:
                    hud_transition_streak += 1
                    content_sig = sig[1]
                    if content_sig == hud_static_sig:
                        hud_static_streak += 1
                    else:
                        hud_static_sig = content_sig
                        hud_static_streak = 1
                    await r.step(
                        f"step {step_idx}: in-produce transition ({hud_transition_streak}/{UNKNOWN_HUD_MAX_RETRIES}): "
                        f"{report['screen_info']['summary']}"
                    )
                    if hud_transition_streak >= UNKNOWN_HUD_MAX_RETRIES:
                        state.status = "stopped"
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state)
                        return f"stopped safely on unknown screen after {steps_taken} step(s)"
                    has_dialog = any(e.kind == "dialog" for e in v.elements)
                    if (
                        not dry_run
                        and not danger.dangerous
                        and not danger.matches
                        and not has_dialog
                        and hud_static_streak >= UNKNOWN_HUD_STATIC_TAP_STREAK
                    ):
                        px, py = HUD_SAFE_TAP_POINT
                        coarse_pt = (round(px * 20), round(py * 20))
                        recent_strict_actions.append(("unknown_hud", (), "次へ", coarse_pt))
                        recent_coarse_actions.append(("unknown_hud", "次へ", coarse_pt))
                        if len(recent_strict_actions) > 12:
                            recent_strict_actions.pop(0)
                        if len(recent_coarse_actions) > 12:
                            recent_coarse_actions.pop(0)
                        loop_kind = _detect_action_loop(recent_strict_actions, recent_coarse_actions)
                        if loop_kind is not None:
                            state.status = "stopped"
                            state.guard_audit = list(guard.audit_log)
                            save_run(data_dir, state, event)
                            await r.step(
                                f"step {step_idx}: detected repeated screen/tap loop ({loop_kind}) on static HUD "
                                f"(「次へ」); stopping safely",
                                "error",
                            )
                            return f"stopped safely on repeated screen loop after {steps_taken} step(s)"
                        await guarded_tap(
                            r,
                            guard,
                            v,
                            El("button", (px - 0.05, py - 0.025, 0.10, 0.05), "次へ"),
                            "advance static in-produce HUD screen",
                            dry_run=dry_run,
                            point=HUD_SAFE_TAP_POINT,
                            state=state,
                            data_dir=data_dir,
                        )
                        hud_static_streak = 0
                else:
                    hud_static_sig = None
                    hud_static_streak = 0
                    unknown_streak += 1
                    await r.step(
                        f"step {step_idx}: unknown screen ({unknown_streak}/{UNKNOWN_STRICT_MAX_RETRIES}): "
                        f"{report['screen_info']['summary']}"
                    )
                    if unknown_streak >= UNKNOWN_STRICT_MAX_RETRIES:
                        state.status = "stopped"
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state)
                        return f"stopped safely on unknown screen after {steps_taken} step(s)"
                if not dry_run:
                    if hasattr(r, "tapped_at"):
                        r.tapped_at = max(float(getattr(r, "tapped_at", 0.0)), float(getattr(v, "ts", 0.0)))
                    await asyncio.sleep(UNKNOWN_RETRY_SLEEP_S)
                continue

            unknown_streak = 0
            hud_transition_streak = 0
            hud_static_sig = None
            hud_static_streak = 0
            loading_streak = 0

            if screen == "lesson_or_exam":
                no_tap_streak = 0
                recent_strict_actions.clear()
                recent_coarse_actions.clear()
                state.history.append(event)
                save_run(data_dir, state, event)
                if dry_run:
                    await r.step(f"[dry_run] step {step_idx}: lesson_or_exam detected -> would hand off to battle loop")
                else:
                    outcome = await _run_battle_handoff(r, state, think=think, guard=guard, view=v)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state)
                    await r.step(f"step {step_idx}: battle finished ({outcome})")
                continue

            if screen == "result":
                no_tap_streak = 0
                state.clear_consult_visit()
                state.post_produce = True
                parsed = report["parsed"]
                if parsed.get("rank") is not None:
                    state.final_rank = parsed["rank"]
                if parsed.get("score") is not None:
                    state.final_score = parsed["score"]
                if parsed.get("memory_generated"):
                    state.memory_generated = True
                seen_result = True
                rec = report["recommendation"] or {}
                rec_action = str(rec.get("action") or "")
                planned = report["planned_tap"]
                if planned is None and rec_action == "wait_result":
                    state.history.append(event)
                    save_run(data_dir, state, event)
                    if not dry_run:
                        result_wait_streak += 1
                        await r.step(
                            f"step {step_idx}: waiting for post-produce result transition "
                            f"({result_wait_streak}/{UNKNOWN_LOADING_MAX_RETRIES}): "
                            f"{report['screen_info']['summary']}"
                        )
                        if result_wait_streak >= UNKNOWN_LOADING_MAX_RETRIES:
                            state.status = "stopped"
                            state.guard_audit = list(guard.audit_log)
                            save_run(data_dir, state)
                            return f"stopped safely on unknown screen after {steps_taken} step(s)"
                        if hasattr(r, "tapped_at"):
                            r.tapped_at = max(float(getattr(r, "tapped_at", 0.0)), float(getattr(v, "ts", 0.0)))
                        await asyncio.sleep(UNKNOWN_RETRY_SLEEP_S)
                    else:
                        await r.step(f"[dry_run] step {step_idx}: waiting for post-produce result transition")
                    continue
                result_wait_streak = 0
                is_intermediate_advance = (
                    not dry_run
                    and planned is not None
                    and (
                        rec_action in ("generate_memory", "advance_result")
                        or _is_result_advance_label(str(planned.get("label") or ""))
                    )
                )
                if planned is not None:
                    if is_intermediate_advance:
                        pt = planned.get("point") or [0.5, 0.5]
                        label_raw = str(planned.get("label") or "")
                        label_clean = _clean(label_raw)
                        coarse_pt = (round(float(pt[0]) * 20), round(float(pt[1]) * 20))
                        cues = tuple(str(c) for c in (report["screen_info"].get("cues") or ()))
                        recent_strict_actions.append((screen, cues, label_clean, coarse_pt))
                        recent_coarse_actions.append((screen, label_clean, coarse_pt))
                        if len(recent_strict_actions) > 12:
                            recent_strict_actions.pop(0)
                        if len(recent_coarse_actions) > 12:
                            recent_coarse_actions.pop(0)
                        loop_kind = _detect_action_loop(recent_strict_actions, recent_coarse_actions)
                        if loop_kind is not None:
                            state.status = "done" if state.final_rank else "stopped"
                            state.history.append(event)
                            state.guard_audit = list(guard.audit_log)
                            save_run(data_dir, state, event)
                            await r.step(
                                f"step {step_idx}: detected repeated result advance loop ({loop_kind}) "
                                f"(「{label_raw}」); finishing cleanly",
                                "info" if state.status == "done" else "error",
                            )
                            if state.status == "done":
                                rank_str = state.final_rank or "?"
                                score_str = f"{state.final_score:,}" if state.final_score is not None else "?"
                                return f"produce complete: rank {rank_str}, score {score_str} ({steps_taken} steps)"
                            return f"stopped safely on repeated screen loop after {steps_taken} step(s)"
                    el = _el_for_planned_tap(v, planned)
                    await guarded_tap(
                        r,
                        guard,
                        v,
                        el,
                        str(planned.get("reason") or "finish produce result"),
                        dry_run=dry_run,
                        point=tuple(planned["point"]),
                        state=state,
                        data_dir=data_dir,
                    )
                if is_intermediate_advance:
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    continue
                state.status = "done"
                state.history.append(event)
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state, event)
                rank_str = state.final_rank or "?"
                score_str = f"{state.final_score:,}" if state.final_score is not None else "?"
                mode = "dry_run " if dry_run else ""
                return f"{mode}produce complete: rank {rank_str}, score {score_str} ({steps_taken} steps)"

            result_wait_streak = 0
            if (seen_result or state.post_produce) and screen in ("lobby", "scenario_select"):
                state.status = "done"
                state.history.append(event)
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state, event)
                rank_str = state.final_rank or "?"
                score_str = f"{state.final_score:,}" if state.final_score is not None else "?"
                mode = "dry_run " if dry_run else ""
                return f"{mode}produce complete: rank {rank_str}, score {score_str} ({steps_taken} steps)"

            if screen in ("week_schedule", "lesson_or_exam", "result"):
                state.clear_consult_visit()

            # Execute the planned guarded tap (or log it in dry_run mode).
            planned = report["planned_tap"]
            if planned is not None:
                no_tap_streak = 0
                if not dry_run:
                    pt = planned.get("point") or [0.5, 0.5]
                    label_raw = str(planned.get("label") or "")
                    label_clean = _clean(label_raw)
                    coarse_pt = (round(float(pt[0]) * 20), round(float(pt[1]) * 20))
                    cues = tuple(str(c) for c in (report["screen_info"].get("cues") or ()))
                    recent_strict_actions.append((screen, cues, label_clean, coarse_pt))
                    recent_coarse_actions.append((screen, label_clean, coarse_pt))
                    if len(recent_strict_actions) > 12:
                        recent_strict_actions.pop(0)
                    if len(recent_coarse_actions) > 12:
                        recent_coarse_actions.pop(0)
                    loop_kind = _detect_action_loop(recent_strict_actions, recent_coarse_actions)
                    if loop_kind is not None:
                        state.status = "stopped"
                        state.history.append(event)
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state, event)
                        await r.step(
                            f"step {step_idx}: detected repeated screen/tap loop ({loop_kind}) on {screen} "
                            f"(「{label_raw}」); stopping safely",
                            "error",
                        )
                        return f"stopped safely on repeated screen loop after {steps_taken} step(s)"
                el = _el_for_planned_tap(v, planned)
                await guarded_tap(
                    r,
                    guard,
                    v,
                    el,
                    str(planned.get("reason") or f"handle {screen}"),
                    dry_run=dry_run,
                    point=tuple(planned["point"]),
                    state=state,
                    data_dir=data_dir,
                )
                # Update running deck/drink/consult state after live picks.
                if not dry_run:
                    rec = report["recommendation"] or {}
                    if screen != "drink_pick":
                        state.drink_cap_skip_pending = False
                    if screen == "card_pick" and rec.get("pick"):
                        state.add_card(str(rec["pick"]))
                    elif screen == "drink_pick":
                        act = rec.get("action")
                        if act == "skip_drink" and rec.get("reason") == "receive_blocked_by_cap":
                            state.drink_cap_skip_pending = True
                        elif act in ("confirm_skip_drink", "confirm_drink", "confirm_pitem", "confirm_overflow"):
                            state.drink_cap_skip_pending = False
                        if (
                            rec.get("resulting_drinks") is not None
                            and act not in (
                                "select_drink",
                                "select_drink_slot",
                                "select_overflow_drink",
                                "skip_drink",
                                "confirm_skip_drink",
                            )
                        ):
                            state.drinks = [str(d) for d in rec["resulting_drinks"]]
                    elif screen == "consult":
                        best_c = rec.get("best") or {}
                        bkind = best_c.get("kind")
                        if bkind in ("buy_card", "buy_drink"):
                            state.consult_selected_target = dict(best_c)
                        elif bkind == "tap_exchange":
                            state.consult_pending_confirm = dict(best_c)
                            state.consult_selected_target = None
                        elif bkind == "confirm_exchange":
                            state.mark_consult_slot_bought(best_c.get("slot"))
                            if best_c.get("item_kind") == "buy_card" and best_c.get("target"):
                                state.add_card(str(best_c["target"]))
                            elif best_c.get("item_kind") == "buy_drink" and best_c.get("target"):
                                if len(state.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                                    state.drinks.append(str(best_c["target"]))
                            if isinstance(best_c.get("price"), int):
                                state.p_points = max(0, state.p_points - int(best_c["price"]))
                            state.consult_pending_confirm = None
                            state.consult_selected_target = None
                        elif bkind == "confirm_exit":
                            state.clear_consult_visit()
                        elif bkind in ("upgrade", "delete", "exit"):
                            state.consult_selected_target = None
                    elif screen == "upgrade_pick":
                        if rec.get("action") == "confirm_upgrade" and rec.get("upgrade"):
                            if state.upgrade_card(str(rec["upgrade"])):
                                state.consult_upgrade_count += 1
                            state.consult_last_upgrade_slot = None
                        elif rec.get("slot") is not None:
                            state.consult_last_upgrade_slot = list(rec["slot"])
                        elif rec.get("action") == "cancel_upgrade":
                            state.consult_last_upgrade_slot = None
                            state.consult_skip_actions.add("upgrade")
                    elif screen == "delete_pick":
                        if rec.get("action") == "confirm_delete" and rec.get("delete"):
                            if state.delete_card(str(rec["delete"])):
                                state.consult_delete_count += 1
                        elif rec.get("action") == "cancel_delete":
                            state.consult_skip_actions.add("delete")
                    elif screen == "change_pick":
                        if rec.get("action") == "confirm_change" and rec.get("change"):
                            state.delete_card(str(rec["change"]))
            else:
                rec = report["recommendation"] or {}
                rec_action = str(rec.get("action") or "")
                if rec_action in _NO_TAP_INTENTIONAL_ACTIONS:
                    no_tap_streak = 0
                    await r.step(f"step {step_idx}: screen={screen} has no planned tap ({rec_action})")
                else:
                    no_tap_streak += 1
                    await r.step(
                        f"step {step_idx}: screen={screen} has no planned tap "
                        f"({no_tap_streak}/{NO_PLANNED_TAP_MAX_STREAK})"
                    )
                    if no_tap_streak >= NO_PLANNED_TAP_MAX_STREAK:
                        state.status = "stopped"
                        state.history.append(event)
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state, event)
                        await r.step(
                            f"step {step_idx}: stopped safely: screen={screen} had no planned tap "
                            f"{NO_PLANNED_TAP_MAX_STREAK} times",
                            "error",
                        )
                        return (
                            f"stopped safely: screen={screen} had no planned tap "
                            f"{NO_PLANNED_TAP_MAX_STREAK} times"
                        )
                if not dry_run:
                    if hasattr(r, "tapped_at"):
                        r.tapped_at = max(float(getattr(r, "tapped_at", 0.0)), float(getattr(v, "ts", 0.0)))
                    await asyncio.sleep(0.5)

            state.history.append(event)
            state.guard_audit = list(guard.audit_log)
            save_run(data_dir, state, event)

        state.status = "max_steps"
        state.guard_audit = list(guard.audit_log)
        save_run(data_dir, state)
        return f"reached max_steps={max_steps} (week {state.week}, log: {run_file.name})"
    except asyncio.CancelledError:
        if state.status == "running":
            state.status = "stopped"
            state.guard_audit = list(guard.audit_log)
            save_run(data_dir, state, {"ts": time.time(), "event": "stopped", "reason": "cancelled"})
        raise
    except GuardBlocked:
        if state.status == "running":
            state.status = "guard_blocked"
            state.guard_audit = list(guard.audit_log)
            save_run(data_dir, state, {"ts": time.time(), "event": "guard_blocked"})
        raise
    except Exception as exc:
        if state.status == "running":
            state.status = "failed"
            state.guard_audit = list(guard.audit_log)
            save_run(
                data_dir,
                state,
                {"ts": time.time(), "event": "failed", "error": f"{type(exc).__name__}: {exc}"},
            )
        raise
    finally:
        if state.status == "running":
            state.status = "stopped"
            state.guard_audit = list(guard.audit_log)
            save_run(data_dir, state)


def procedures(make, param) -> list:
    """Register `produce-scout` and `produce-play` with `gk-actions`."""
    return [
        make(
            "produce-scout",
            "Scout current produce screen (read-only)",
            produce_scout,
            (
                param("deals", "Coupled deals for card/drink ranking", "16", ("8", "16", "32")),
                param("idol", "Idol (auto-detects plan & stat bias)", "", options=road.known_idols),
                param("plan", "Plan override (blank: auto from idol or センス)", "", ("", "センス", "ロジック", "アノマリー")),
            ),
        ),
        make(
            "produce-play",
            "Play 定期公演『初』 レジェンド produce (guarded)",
            produce_play,
            (
                param("dry_run", "1: log planned taps only (zero clicks); 0: execute guarded taps", "1", ("1", "0")),
                param("scenario", "Produce scenario", DEFAULT_SCENARIO, (DEFAULT_SCENARIO,)),
                param("difficulty", "Produce difficulty (初 レジェンド only)", DEFAULT_DIFFICULTY, (DEFAULT_DIFFICULTY,)),
                param("idol", "Idol (blank: current / preselected)", "", options=road.known_idols),
                param("plan", "Plan override (blank: auto from idol or センス)", "", ("", "センス", "ロジック", "アノマリー")),
                param("max_steps", "Maximum state-machine steps", "200"),
                param("deals", "Coupled deals for card/drink ranking", "16", ("8", "16", "32")),
                param("think", "Battle search seconds per play", "1", ("0.5", "1", "2")),
            ),
        ),
    ]
