"""M4 定期公演『初』 レジェンド (Legend) produce automation controller.

Thin desktop tap-planning & state-machine loop targeting **定期公演『初』 レジェンド (LEGEND)**
exclusively (skipping Regular / Pro / Master). Delegates pure OCR-box screen classification
and structured parsing (`inspect_produce_screen`, `parse_week_status`, `parse_card_offers`,
`parse_drink_offers`, `parse_deck_picker`, `parse_consult_screen`, `parse_event_choices`,
`parse_result_screen`, `extract_bottom_bar_drinks`, `parse_battle_hud`) to the shared Rust
`gk-produce::screen` engine (`gk_py`), queries `gk.exam.produce_pick` & `gk.exam.produce_master`
for Rust-backed decisions and static tables, enforces `gk.agent.produce_guard` on every screen
and tap, and persists structured run logs to `$GK_DATA/produce/runs/` for the `#/produce` view.

Registered procedures (`actions.py`):
- `produce-scout`: read-only live screen classification, guardrail audit, and
  structured `produce_pick` recommendation (zero taps).
- `produce-play`: guarded state-machine loop driving a 定期公演『初』 レジェンド run
  (`dry_run=1` default for zero-click verification; `dry_run=0` for live guarded taps).
- `produce-abandon`: opt-in (`confirm=1`) guarded procedure to abandon an active produce
  campaign from Home, a resume modal, or an in-produce screen and return to Home.
"""
from __future__ import annotations

import asyncio
from functools import lru_cache
import inspect
import json
import logging
import math
import os
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gk.agent import activity_schedule, campaign_state, final_retry, growth, ocr_norm, road, slot20
from gk.gateway import produceweb
from gk.agent.produce_guard import (
    DangerReport,
    GuardBlocked,
    ProduceGuard,
    _report_from_rust,
    card_reroll_allowed,
    classify_danger,
    is_forbidden_tap_label,
)
from gk.agent.scene import El, View, fix_ocr, like, norm
from gk.agent.stat_filter import StatFilter
from gk.agent.timing import clock, nap
from gk.agent import final_visit, legend_reward, training
from gk.config import PLANS, runs_dir as _runs_dir
from gk.exam import _rust, customs, master, produce_master, produce_pick, resolve, rulelang
from gk.proto import envelope

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.agent.produce")

PRODUCE_LIVE_TOPIC = "produce"
DEFAULT_SCENARIO = "初"
DEFAULT_DIFFICULTY = "legend"

# 定期公演『初』 レジェンド (LEGEND) constants:
# 18 total weeks, 中間試験 at week 10, 最終試験 at week 18, Vo/Da/Vi stat cap 3000.
LEGEND_TOTAL_WEEKS = 18
LEGEND_MIDTERM_WEEK = 10
LEGEND_STAT_CAPS: dict[str, int] = {"vo": 3000, "da": 3000, "vi": 3000}
TOKUBETSU_MAX_PER_VISIT = 2
# 休む uses per produce (`scenario.max_refresh_count` in masterdata) when the master file is missing.
LEGEND_DEFAULT_MAX_REFRESH = 4

def _legend_max_refresh() -> int:
    data = produce_master.load_hajime_legend()
    scen = (data or {}).get("scenario") or {}
    try:
        return int(scen.get("max_refresh_count") or LEGEND_DEFAULT_MAX_REFRESH)
    except (TypeError, ValueError):
        return LEGEND_DEFAULT_MAX_REFRESH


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
# - `<` previous-scenario carousel arrow on Produce scenario selector (H.I.F / N.I.A -> 定期公演『初』):
#   px bbox x=[15, 39] y=[454, 488], center (27.0, 471.0) on 540x960 -> (0.0500, 0.4906)
# - `次へ` / `プロデュース開始` center button on setup wizard: px y=[790, 849] -> (0.50, 0.854)
# - First friend rental card slot fallback on support/memory rental picker: (0.25, 0.36)
# - Safe dismissal tap on reward/memory/stat-gain popups (avoids card tooltip): (0.50, 0.81)
# - Bottom-left horizontal P-drink slots in produce lessons & exams (540x960 px): (45, 912), (110, 912), (175, 912)
LEGEND_TOGGLE_POINT: tuple[float, float] = (round(65 / 539.0, 4), round(590 / 959.0, 4))
SCENARIO_PREV_ARROW_POINT: tuple[float, float] = (round(27.0 / 540.0, 4), round(471.0 / 960.0, 4))
SETUP_NEXT_POINT: tuple[float, float] = (0.50, 0.854)
# Preset carousel on `2.サポート選択` / `3.メモリー選択` (540x960 px):
# Tapping the right-edge `›` chevron at x=0.946 falls inside Android's right-edge back-gesture
# zone (e.g. ColorOS `[1144..1216]` on `1216px` width => x>=0.9408), so switching presets uses an
# interior leftward swipe across the middle of the 2x3 card grid (well clear of both edge gesture
# zones and well above `リセット`/`おまかせ` at y~0.785).
SETUP_PRESET_NEXT_POINT: tuple[float, float] = (0.946, 0.670)
SETUP_PRESET_SWIPE_START: tuple[float, float] = (0.82, 0.670)
SETUP_PRESET_SWIPE_END: tuple[float, float] = (0.18, 0.670)
SETUP_PRESET_PREV_SWIPE_START: tuple[float, float] = (0.18, 0.670)
SETUP_PRESET_PREV_SWIPE_END: tuple[float, float] = (0.82, 0.670)
SETUP_PRESET_MAX_CYCLES: int = 20
# Calibrated from live 540x960 `step2_support` (`20/20`) OCR boxes:
# row 1 y=[0.5771..0.6656] (cy=0.621), row 2 y=[0.6760..0.7645] (cy=0.720);
# cols x=[0.0593..0.3426], [0.3593..0.6408], [0.6574..0.9426] (slot 6 is rental).
STEP2_SUPPORT_SLOT_POINTS: tuple[tuple[float, float], ...] = (
    (0.201, 0.621),
    (0.500, 0.621),
    (0.800, 0.622),
    (0.202, 0.720),
    (0.500, 0.720),
)
STEP3_MEMORY_SLOT_POINTS: tuple[tuple[float, float], ...] = (
    (0.28, 0.58),
    (0.72, 0.58),
    (0.28, 0.69),
    (0.72, 0.69),
)
STEP1_IDOL_MAX_STEPS: int = 180
_IDOL_RARITY_RANK: dict[str, int] = {"R": 1, "SR": 2, "SSR": 3}
STEP1_IDOL_SETTLE_WAITS: int = 2
_STEP1_TOOLBAR_TOKENS: tuple[str, ...] = (
    "プラン",
    "フラン",
    "一覧",
    "特訓段階",
    "レアリティ",
    "お気に入り",
    "フィルタ",
    "獲得順",
    "名前順",
    "親愛度順",
)
_STEP1_ACTION_TOKENS: tuple[str, ...] = (
    "育成情報",
    "次へ",
    "編成詳細",
)
_PLAN_MISMATCH_MARKERS: tuple[str, ...] = (
    "プラン不一致",
    "プラ不一致",
    "フラン不一致",
    "ラン不一致",
    "プラン不",
    "ラン不",
    "プラ不",
    "フラン不",
    "ラ不",
    "不一",
    "不一致",
)
_PLAN_MISMATCH_SINGLE_CHAR_NOISE: frozenset[str] = frozenset({"致", "不"})


def _norm_plan_mismatch_text(text: str) -> str:
    """Normalize OCR dash/katakana-prolonged-mark variants of `プラン不一致`."""
    ct = _clean(text)
    for dash in ("ー", "-", "−", "―", "‐"):
        ct = ct.replace(dash, "一")
    return re.sub(r"\s+", "", ct)


def _has_plan_mismatch(text: str, *, allow_single_char: bool = True) -> bool:
    """Return True when `text` is a `プラン不一致` badge or its OCR-garbled fragment."""
    compact = _norm_plan_mismatch_text(text)
    if not compact:
        return False
    if allow_single_char and compact in _PLAN_MISMATCH_SINGLE_CHAR_NOISE:
        return True
    return any(m in compact for m in _PLAN_MISMATCH_MARKERS)
# Hold duration (s) for the animated circular `生成` button on the end-of-produce `MEMORY` screen:
# on Android ADB (30fps), the default 60ms `TAP_HOLD` (~1.8 frames) was delivered dead-center 6x
# without triggering; both `adb.py` and `inputs.py` honor `"hold"` up to 0.5s.
MEMORY_GENERATE_TAP_HOLD_S: float = 0.35
MEMORY_GENERATE_RETRY_HOLD_S: float = 0.50
# ColorOS `InputDispatcherExtImpl` `homegesture_displayid_0` touch dead band under `wm size 1080x1920`
# on 1216x2640 phones: physical y in [1855, 1920] maps to canonical y_norm in [0.7475, 0.7775]
# (540x960 y in [718, 747]). The circular `生成` button spans y_norm ~ [0.697, 0.827] with its
# center (~0.762) smack inside that dead band; aiming at its upper/lower interior clears the band
# while staying comfortably inside the button on both DMM PC and Android.
COLOROS_HOMEGESTURE_DEAD_BAND_Y: tuple[float, float] = (0.744, 0.782)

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

# Realistic 定期公演『初』 レジェンド starter decks (matching `crates/gk-produce/src/sim.rs`,
# verified against `rules/cards.json`).
LEGEND_STARTER_DECKS: dict[str, tuple[str, ...]] = {
    "センス": (
        "ステップの基本",
        "ステップの基本",
        "視線の基本",
        "思考の基本",
        "タイミングの基本",
        "ステージングの基本",
        "眠気",
    ),
    "ロジック": (
        "笑顔の基本",
        "笑顔の基本",
        "盛り上げの基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "眠気",
    ),
    "アノマリー": (
        "挨拶の基本",
        "挨拶の基本",
        "魅せ方の基本",
        "スピーチの基本",
        "ブランディングの基本",
        "メントレの基本",
        "眠気",
    ),
}

_LEGEND_SPECIALTY_TO_FAMILY: dict[str, str] = {
    "集中": "lesson_buff",
    "好調": "parameter_buff",
    "好印象": "review",
    "やる気": "card_play_aggressive",
    "強気": "concentration",
    "全力": "full_power",
}

LEGEND_STARTER_DECKS_BY_FAMILY: dict[tuple[str, str], tuple[str, ...]] = {
    ("センス", "lesson_buff"): (
        "パフォーマンスの基本",
        "パフォーマンスの基本",
        "落ち着きの基本",
        "思考の基本",
        "タイミングの基本",
        "リアクションの基本",
        "眠気",
    ),
    ("ロジック", "card_play_aggressive"): (
        "距離感の基本",
        "距離感の基本",
        "意識の基本",
        "セルフケアの基本",
        "アイコンタクトの基本",
        "仕草の基本",
        "眠気",
    ),
    ("アノマリー", "full_power"): (
        "イメージの基本",
        "立ち回りの基本",
        "ウォームアップの基本",
        "自己管理の基本",
        "レスポンスの基本",
        "アドリブの基本",
        "眠気",
    ),
}


def _starter_deck_for(
    plan: str,
    difficulty: str = DEFAULT_DIFFICULTY,
    *,
    signature_card: str = "",
    family: str = "",
) -> list[str]:
    """Return initial deck cards for `plan` and `difficulty`, seeding `signature_card` when in DB."""
    if difficulty == "legend" and plan in LEGEND_STARTER_DECKS:
        fam = _LEGEND_SPECIALTY_TO_FAMILY.get((family or "").strip(), (family or "").strip())
        starter = LEGEND_STARTER_DECKS_BY_FAMILY.get((plan, fam), LEGEND_STARTER_DECKS[plan])
    else:
        starter = DEFAULT_STARTER_DECKS.get(plan, DEFAULT_STARTER_DECKS["センス"])
    db = rulelang.card_db()
    deck = [c for c in starter if c in db]
    sig = (signature_card or "").strip()
    if sig and sig in db and not any(_base_card_name(c) == _base_card_name(sig) for c in deck):
        deck.append(sig)
    return deck

# AP transition regex for `setup_wizard` step 4 (`100 → 80`) tap gating.
_AP_TRANSITION_RE = re.compile(r"(\d{1,3})\s*[→\-ー>]+\s*(\d{1,3})")
# Saved preset counter regex for `setup_wizard` `step2_support` / `step3_memory` (`三3/20` -> `3/20`).
_SETUP_PRESET_INDEX_RE = re.compile(r"(\d{1,2})/(\d{1,2})")
_BRACKETED_CARD_RE = re.compile(r"[\[［【]([^\]］】]{2,})[\]］】]")
_OUTER_BRACKET_NOISE_RE = re.compile(r"^[\s\[\]［］【】()（）「」『』|｜]+|[\s\[\]［］【】()（）「」『』|｜]+$")
_STEP1_HEADER_MAX_Y: float = 0.25
_STEP1_HEADER_NOISE_RE = re.compile(r"^[\d/+＋\-ー・✦↑→\s%]+$")
_MEMORY_RANK_RE = re.compile(r"^(?:SSS|SS\+?|S\+?|A\+?|B\+?|C\+?|D|E|F)$", re.IGNORECASE)
_STEP3_EMPTY_SLOT_TOKENS: frozenset[str] = frozenset({"+", "＋", "×", "✕", "未編成", "空き", "空", "空き枠", "未設定", "未装備"})
_CHALLENGE_TOTAL_RE = re.compile(r"合計\s*[+＋]\s*(\d+)")
_CHALLENGE_CAP_DELTA_RE = re.compile(r"[+＋]\s*(\d+)")
_SETUP_CARD_LV_RE = re.compile(r"LV\s*\.?\s*(\d+)", re.IGNORECASE)
_SETUP_MEMORY_RANK_RE = re.compile(r"\b(SSS|SS\+?|S\+?|A\+?|B\+?|C\+?)\b", re.IGNORECASE)
_MEMORY_RANK_SCORES: dict[str, float] = {
    "SSS": 45.0,
    "SS+": 40.0,
    "SS": 36.0,
    "S+": 32.0,
    "S": 28.0,
    "A+": 22.0,
    "A": 18.0,
    "B+": 12.0,
    "B": 8.0,
    "C+": 4.0,
    "C": 2.0,
}


def _norm_idol_text(text: str) -> str:
    """Normalize idol/card names for comparison (strip whitespace, slashes, middots, and brackets)."""
    return re.sub(r"[\s/／・\u3000\[\]［］【】]+", "", fix_ocr(text or ""))


def exact_idol(query: str) -> produce_master.IdolPlanInfo | None:
    """Only a complete card identity is safe to carry between sessions."""
    info = produce_master.idol_plan(query) if query else None
    return info if info and query in (info.id, info.full_name) else None


def _is_bare_character_query(query: str, info: produce_master.IdolPlanInfo) -> bool:
    """Return True when `query` specifies only a character (not a specific card ID/card/full name)."""
    q = (query or "").strip()
    if not q or q == info.id:
        return False
    qn = _norm_idol_text(q)
    if not qn:
        return False
    return qn == _norm_idol_text(info.character_name) or q == info.character_id


@lru_cache(maxsize=1)
def _idol_signature_index() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(by_card_name, by_item_name)` maps from normalized signature card/item name -> idol ID."""
    data = produce_master.load_hajime_legend()
    idols = data.get("idols") if isinstance(data, Mapping) else None
    by_card: dict[str, str] = {}
    by_item: dict[str, str] = {}
    if isinstance(idols, Mapping):
        for idol_id, entry in idols.items():
            if not isinstance(entry, Mapping):
                continue
            sc = _norm_idol_text(str(entry.get("signature_card_name") or ""))
            if sc and sc not in by_card:
                by_card[sc] = str(idol_id)
            for key in ("signature_item_name", "signature_item_upgraded_name"):
                si = _norm_idol_text(str(entry.get(key) or ""))
                if si and si not in by_item:
                    by_item[si] = str(idol_id)
    return by_card, by_item


def _resolve_step1_idol_from_signature_tiles(
    v: View,
    known_char_norms: set[str],
) -> produce_master.IdolPlanInfo | None:
    """Identify the highlighted `step1_idol` card from its signature skill card / P-item tiles.

    The info panel displays the idol's unique signature skill card and signature P-item icons in
    `0.36 <= cy <= 0.52`, `0.50 <= cx <= 0.92`. Every idol card in masterdata has a unique
    signature card and signature item, so this recovers the exact card when PP-OCR drops or
    garbles small English `[CardName]` headers (e.g. `[Agitato]`).
    """
    by_card, by_item = _idol_signature_index()
    if not by_card and not by_item:
        return None
    matches = {}
    for e in v.elements:
        if e.kind != "tile":
            continue
        cx, cy = e.centre
        if not (0.36 <= cy <= 0.52 and 0.50 <= cx <= 0.92):
            continue
        tn = _norm_idol_text(e.text)
        if not tn:
            continue
        idol_id: str | None = None
        if e.tile_class in ("card", ""):
            idol_id = by_card.get(tn)
        if idol_id is None and e.tile_class in ("item", ""):
            idol_id = by_item.get(tn)
        if not idol_id:
            continue
        info = produce_master.idol_plan(idol_id)
        if info is None:
            continue
        if known_char_norms and _norm_idol_text(info.character_name) not in known_char_norms:
            continue
        matches[info.id] = info
    return next(iter(matches.values())) if len(matches) == 1 else None


@dataclass(frozen=True)
class _Step1IdolHeader:
    """Extracted top-right header candidates on `1.アイドル選択` (`y < 0.25`, `x >= 0.35`)."""

    card_candidates: tuple[tuple[str, float, bool], ...]
    char_candidates: tuple[tuple[str, produce_master.IdolPlanInfo, float], ...]
    raw_texts: tuple[str, ...]
    known_chars: frozenset[str]
    bracketed_cards: tuple[str, ...]


def _extract_step1_idol_header(v: View) -> _Step1IdolHeader:
    """Extract candidate card titles and character names from the `step1_idol` top-right header."""
    header_els: list[El] = []
    for e in v.elements:
        cx, cy = e.centre
        if cy >= _STEP1_HEADER_MAX_Y or cx < 0.35:
            continue
        raw = (e.text or "").strip()
        cleaned = _clean(raw)
        if len(cleaned) < 2:
            continue
        if any(
            tok in cleaned
            for tok in ("アイドル選択", "親愛度", "親爱度", "サポート選択", "メモリー選択", "開始確認")
        ):
            continue
        if _STEP1_HEADER_NOISE_RE.match(cleaned):
            continue
        header_els.append(e)
    header_els.sort(key=lambda el: (el.centre[1], el.centre[0]))

    card_candidates: list[tuple[str, float, bool]] = []
    char_candidates: list[tuple[str, produce_master.IdolPlanInfo, float]] = []
    raw_texts: list[str] = []
    for e in header_els:
        raw = (e.text or "").strip()
        raw_texts.append(raw)
        m = _BRACKETED_CARD_RE.search(raw)
        if m:
            inner = m.group(1).strip()
            if inner:
                card_candidates.append((inner, e.centre[1], True))
            continue
        info = produce_master.idol_plan(raw)
        if info is not None and _is_bare_character_query(raw, info):
            char_candidates.append((raw, info, e.centre[1]))
            continue
        # Half-bracketed or unbracketed card name (e.g. `Agitato`, `[Agitato`, `Agitato]`, `IAgitato]`).
        stripped = _OUTER_BRACKET_NOISE_RE.sub("", raw).strip()
        if len(stripped) >= 2:
            card_candidates.append((stripped, e.centre[1], False))
            if len(stripped) >= 4 and stripped[0] in ("I", "l", "1") and stripped[1].isupper():
                card_candidates.append((stripped[1:], e.centre[1], False))
            if len(stripped) >= 4 and stripped[-1] in ("I", "l", "1") and stripped[-2].islower():
                card_candidates.append((stripped[:-1], e.centre[1], False))

    known_chars = frozenset(_norm_idol_text(ci.character_name) for _, ci, _ in char_candidates)
    bracketed_cards = tuple(
        c for c, _, is_br in card_candidates if is_br and len(_norm_idol_text(c)) >= 2
    )
    return _Step1IdolHeader(
        card_candidates=tuple(card_candidates),
        char_candidates=tuple(char_candidates),
        raw_texts=tuple(raw_texts),
        known_chars=known_chars,
        bracketed_cards=bracketed_cards,
    )


def _step1_idol_text_hints_target(text: str, target: str) -> bool:
    """Return True if normalized `text` equals, overlaps, or resembles `target` (fail-closed)."""
    tn = _norm_idol_text(text).casefold()
    tgt = _norm_idol_text(target).casefold()
    if not tn or not tgt:
        return False
    if tn == tgt:
        return True
    if len(tn) >= 2 and (tn in tgt or tgt in tn):
        return True
    return SequenceMatcher(None, tn, tgt).ratio() >= 0.5


def _step1_idol_uncatalogued_contradicts(
    st: ProduceState, hdr: _Step1IdolHeader
) -> str | None:
    """Return a stable `ocr:...` key if an unresolved `step1_idol` header clearly contradicts `st.idol`.

    Strictly fail-closed: returns `None` (caller stays in `wait_idol`) whenever the header is blank,
    ambiguous (multiple characters), lacks clear character/bracketed-title evidence, or contains any
    token that matches or partially resembles the requested target's character or card title.
    """
    if not st.idol or len(hdr.known_chars) > 1:
        return None
    req_info = produce_master.idol_plan(st.idol)
    if req_info is None:
        return None
    target_char = _norm_idol_text(req_info.character_name)
    is_specific_card = (
        not _is_bare_character_query(st.idol, req_info)
        and exact_idol(st.idol) is not None
    )
    target_card = _norm_idol_text(req_info.card_name) if is_specific_card else ""
    if target_card and any(
        _step1_idol_text_hints_target(raw, target_card) for raw in hdr.raw_texts
    ):
        return None
    if len(hdr.known_chars) == 1:
        obs_char = next(iter(hdr.known_chars))
        if obs_char != target_char:
            if any(_step1_idol_text_hints_target(raw, target_char) for raw in hdr.raw_texts):
                return None
            if hdr.bracketed_cards:
                return f"ocr:{obs_char}【{_norm_idol_text(hdr.bracketed_cards[0])}】"
            return f"ocr:{obs_char}"
        if not is_specific_card or not hdr.bracketed_cards:
            return None
        return f"ocr:{obs_char}【{_norm_idol_text(hdr.bracketed_cards[0])}】"
    if not is_specific_card or not hdr.bracketed_cards:
        return None
    if any(_step1_idol_text_hints_target(raw, target_char) for raw in hdr.raw_texts):
        return None
    return f"ocr:【{_norm_idol_text(hdr.bracketed_cards[0])}】"


def _parse_step1_idol_header(
    v: View, *, _header: _Step1IdolHeader | None = None
) -> produce_master.IdolPlanInfo | None:
    """Resolve the highlighted idol card from the `step1_idol` top-right header (`y < 0.25`).

    Combines separate `[CardName]` (including half-/un-bracketed OCR reads) + character name OCR
    boxes (e.g. `[Agitato]` + `葛城 リーリヤ`) into `f"{char}【{card}】"`, falls back to the
    unique signature card/item tiles (`y ∈ [0.36, 0.52]`) when `[CardName]` OCR is missing or
    garbled, and prefers an exact card match over a bare character match.
    """
    hdr = _header if _header is not None else _extract_step1_idol_header(v)

    # A title such as Agitato is shared by multiple characters. Require the
    # full pair, a full card ID/name, or a corroborating unique signature.
    matches = {}
    if len(hdr.known_chars) > 1:
        return None
    for char_txt, char_info, char_y in hdr.char_candidates:
        for card_txt, card_y, is_bracketed in hdr.card_candidates:
            if not is_bracketed and card_y > char_y + 0.005:
                continue
            combined = produce_master.idol_plan(f"{char_txt}【{card_txt}】")
            if (combined and combined.character_id == char_info.character_id
                    and _norm_idol_text(combined.card_name).casefold() == _norm_idol_text(card_txt).casefold()):
                matches[combined.id] = combined
    for raw in hdr.raw_texts:
        info = produce_master.idol_plan(raw)
        if info and (raw == info.id or _norm_idol_text(raw) == _norm_idol_text(info.full_name)):
            matches[info.id] = info
    tile_info = _resolve_step1_idol_from_signature_tiles(v, set())
    if tile_info:
        matches[tile_info.id] = tile_info
    if len(matches) != 1:
        return None
    match = next(iter(matches.values()))
    return match if not hdr.known_chars or _norm_idol_text(match.character_name) in hdr.known_chars else None


IDOL_CAROUSEL_ORDER_REL = Path("produce") / "idol_carousel_order.json"


def _load_idol_carousel_order(data_dir: Path | None) -> dict[str, int]:
    """Read cached `(idol_id -> carousel_index)` map from `$GK_DATA/produce/idol_carousel_order.json`.

    Never raises: returns `{}` if `data_dir` is unset or the file is absent, unreadable, or malformed.
    """
    if data_dir is None:
        return {}
    path = data_dir / IDOL_CAROUSEL_ORDER_REL
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    order_raw = raw.get("order") if isinstance(raw, dict) and "order" in raw else raw
    out: dict[str, int] = {}
    if isinstance(order_raw, dict):
        for k, v in order_raw.items():
            if isinstance(k, str) and k.strip() and isinstance(v, int) and not isinstance(v, bool):
                out[k.strip()] = v
    elif isinstance(order_raw, list):
        for idx, k in enumerate(order_raw):
            if isinstance(k, str) and k.strip() and k.strip() not in out:
                out[k.strip()] = idx
    return out


def _save_idol_carousel_order(data_dir: Path | None, trail: Mapping[str, int]) -> bool:
    """Merge observed `(idol_id -> relative_index)` positions into `$GK_DATA/produce/idol_carousel_order.json`.

    Read-only / unwritable fallback: silently returns `False` on any filesystem error.
    """
    if data_dir is None or len(trail) < 2:
        return False
    clean_trail = {
        str(k).strip(): int(v)
        for k, v in trail.items()
        if isinstance(k, str) and k.strip() and isinstance(v, int) and not isinstance(v, bool)
    }
    if len(clean_trail) < 2:
        return False
    cached = _load_idol_carousel_order(data_dir)
    overlap = [k for k in clean_trail if k in cached]
    if overlap:
        anchor = overlap[0]
        offset = cached[anchor] - clean_trail[anchor]
        merged = dict(cached)
        for k, pos in clean_trail.items():
            merged[k] = pos + offset
    elif not cached or len(clean_trail) > len(cached):
        merged = dict(clean_trail)
    else:
        return False
    min_pos = min(merged.values())
    normalized = {
        k: int(v - min_pos)
        for k, v in sorted(merged.items(), key=lambda kv: (kv[1], kv[0]))
    }
    path = data_dir / IDOL_CAROUSEL_ORDER_REL
    payload = json.dumps({"version": 1, "order": normalized}, ensure_ascii=False, indent=2) + "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp.{os.getpid()}")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _step1_idol_initial_dir(
    st: ProduceState, header_info: produce_master.IdolPlanInfo | None
) -> str:
    """Choose the initial carousel scan direction on `step1_idol`.

    First consults the dynamically persisted `$GK_DATA/produce/idol_carousel_order.json` cache:
    when both the current card and the requested exact card are present, steps in the shorter
    direction (`"prev"` if `target_pos < cur_pos`, else `"next"`). Otherwise falls back to rarity
    rank (default sort places high-training SSRs on the left and SR/R cards on the right, so
    parked on a lower-rarity card while targeting an SSR starts scanning `"prev"`).
    """
    if header_info is None or not st.idol:
        return "next"
    req_info = produce_master.idol_plan(st.idol)
    if req_info is None:
        return "next"
    if header_info.id and exact_idol(st.idol) is not None:
        cached = _load_idol_carousel_order(st.run_data_dir)
        cur_pos = cached.get(header_info.id)
        req_pos = cached.get(req_info.id)
        if cur_pos is not None and req_pos is not None and cur_pos != req_pos:
            return "prev" if req_pos < cur_pos else "next"
    cur_rank = _IDOL_RARITY_RANK.get(str(header_info.rarity).upper(), 0)
    req_rank = _IDOL_RARITY_RANK.get(str(req_info.rarity).upper(), 0)
    if cur_rank and req_rank and cur_rank < req_rank:
        return "prev"
    return "next"


def _step1_idol_matches(st: ProduceState, header_info: produce_master.IdolPlanInfo | None) -> bool:
    """Return True when the `step1_idol` header matches the requested `st.idol` (and explicit plan)."""
    if header_info is None or (st.plan_explicit and st.plan != header_info.plan):
        return False
    if not st.idol:
        return True
    req_info = produce_master.idol_plan(st.idol)
    if req_info is not None and not _is_bare_character_query(st.idol, req_info):
        # Caller requested a specific card (card ID / full name / card name): require exact card ID.
        return exact_idol(st.idol) is not None and header_info.id == req_info.id
    target_char = _norm_idol_text(req_info.character_name if req_info is not None else st.idol)
    if _norm_idol_text(header_info.character_name) != target_char:
        return False
    if st.plan_explicit and st.plan:
        return header_info.plan == st.plan
    return True


def _is_step3_memory_preset_empty(v: View) -> bool:
    """Return True when a `step3_memory` preset clearly has 0 memories equipped.

    Checks the 2x2 memory slot band (`0.54 <= cy <= 0.75`) for any populated memory cards/ranks.
    When none are present, confirms emptiness via either a dimmed `リセット` button or explicit
    empty-slot `+`/`未編成` markers so minimal synthetic test fixtures without slot elements
    are not falsely treated as empty.
    """
    has_empty_marker = False
    for e in v.elements:
        cx, cy = e.centre
        if not (0.54 <= cy <= 0.75 and 0.04 <= cx <= 0.96):
            continue
        ct = _clean(e.text)
        # Skip the `N/20` saved-preset counter pill in the upper-left corner of the band.
        if cx <= 0.25 and cy <= 0.56 and _SETUP_PRESET_INDEX_RE.search(ct):
            continue
        if _has_plan_mismatch(ct):
            continue
        if e.kind == "tile":
            return False
        if ct in _STEP3_EMPTY_SLOT_TOKENS:
            has_empty_marker = True
            continue
        if _MEMORY_RANK_RE.match(ct) or any(tok in ct for tok in ("開", "レンタル")):
            return False
        if len(ct) >= 2:
            return False

    reset_el = _find_exact_or_contains(v, ("リセット",), ("button", "text"))
    reset_dim = reset_el is not None and reset_el.state == "dim"
    return reset_dim or has_empty_marker


_SLOT_CARD_INDICATORS: tuple[str, ...] = ("lv", "ssr", "sr", "vo", "da", "vi", "開", "レンタル")


def _slot_has_filled_card(v: View, sx: float, sy: float) -> bool:
    """Return True when the setup slot centered near `(sx, sy)` contains a filled card/memory."""
    slot_x0, slot_x1 = sx - 0.145, sx + 0.145
    slot_y0, slot_y1 = sy - 0.048, sy + 0.048
    for e in v.elements:
        cx, cy = e.centre
        ex, ey, ew, eh = e.box
        in_centre = slot_x0 <= cx <= slot_x1 and slot_y0 <= cy <= slot_y1
        in_box = (
            ew <= 0.32
            and eh <= 0.11
            and ex < slot_x1
            and (ex + ew) > slot_x0
            and ey < slot_y1
            and (ey + eh) > slot_y0
        )
        if not (in_centre or in_box):
            continue
        ct = _clean(e.text)
        if not ct or ct in _STEP3_EMPTY_SLOT_TOKENS:
            continue
        if _SETUP_PRESET_INDEX_RE.search(ct) or _has_plan_mismatch(ct):
            continue
        if ct in ("リセット", "おまかせ"):
            continue
        if e.kind == "tile" or _SETUP_CARD_LV_RE.search(ct) or _MEMORY_RANK_RE.match(ct):
            return True
        lower_ct = ct.lower()
        if lower_ct == "r" or any(tok in lower_ct for tok in _SLOT_CARD_INDICATORS):
            return True
        return True
    return False


def _find_empty_setup_slot(
    v: View,
    *,
    is_mem_step: bool,
    next_dim: bool,
    attempts: int,
    last_slot_idx: int | None = None,
) -> tuple[str, tuple[float, float], str, int | None] | None:
    """Find the next empty own slot on `step2_support` / `step3_memory` (`20/20`).

    Returns `(label, point, reason_tag, slot_idx)` via explicit `+`/`×`/`空き`/`未編成` OCR markers
    (including `state="dim"` empty slot buttons) or slot-grid fallback when `次へ` is `dim`
    or a `step3_memory` preset is empty.
    """
    slot_pts = STEP3_MEMORY_SLOT_POINTS if is_mem_step else STEP2_SUPPORT_SLOT_POINTS
    slot_prefix = "メモリー" if is_mem_step else "サポート"
    y_min = 0.54 if is_mem_step else 0.565
    empty_el = next(
        (
            e
            for e in sorted(v.elements, key=lambda el: (round(el.centre[1], 2), round(el.centre[0], 2)))
            if e.kind in ("button", "text", "icon", "tile")
            and y_min <= e.centre[1] <= 0.77
            and not (e.centre[0] <= 0.25 and e.centre[1] <= 0.56 and _SETUP_PRESET_INDEX_RE.search(_clean(e.text)))
            and not (not is_mem_step and e.centre[0] >= 0.65 and e.centre[1] >= 0.67)
            and "レンタル" not in _clean(e.text)
            and _clean(e.text) in _STEP3_EMPTY_SLOT_TOKENS
        ),
        None,
    )
    if empty_el is not None:
        matched_idx = next(
            (
                idx
                for idx, pt in enumerate(slot_pts)
                if abs(empty_el.centre[0] - pt[0]) <= 0.145 and abs(empty_el.centre[1] - pt[1]) <= 0.048
            ),
            None,
        )
        return (empty_el.text or f"{slot_prefix}1", empty_el.centre, "empty_slot", matched_idx)

    if (is_mem_step and _is_step3_memory_preset_empty(v)) or next_dim:
        reason = "empty_preset" if (is_mem_step and _is_step3_memory_preset_empty(v)) else "next_disabled"
        if slot_pts:
            unfilled_indices = {
                idx for idx, pt in enumerate(slot_pts) if not _slot_has_filled_card(v, pt[0], pt[1])
            }
            start = 0 if last_slot_idx is None else (last_slot_idx + 1) % len(slot_pts)
            ordered = [(start + offset) % len(slot_pts) for offset in range(len(slot_pts))]
            if unfilled_indices:
                idx = next(i for i in ordered if i in unfilled_indices)
            else:
                idx = start if last_slot_idx is not None else (attempts % len(slot_pts))
            return (f"{slot_prefix}{idx + 1}", slot_pts[idx], reason, idx)
    return None


_ANOTHER_VER_DECLINE_LABELS: tuple[str, ...] = (
    "切り替えない",
    "×切り替えない",
    "X切り替えない",
    "x切り替えない",
    "メ切り替えない",
)


def _find_another_ver_decline_button(v: View) -> El | None:
    """Detect the `プロデュースアイドル変更` Another ver. switch modal and return its `切り替えない` button."""
    joined = _clean(" ".join(e.text for e in v.elements if e.text))
    if "プロデュースアイドル変更" not in joined:
        return None
    if not any(tok in joined for tok in ("切り替えますか", "アナザーver", "アナザーVer", "アナザーVER")):
        return None
    for e in v.elements:
        if e.kind != "button" or e.state in ("dim", "disabled"):
            continue
        cleaned = re.sub(r"\s+", "", _clean(e.text))
        if cleaned in _ANOTHER_VER_DECLINE_LABELS or cleaned.endswith("切り替えない"):
            return e
    return None


_PROLONGED_DASH_RE = re.compile(r"(?<=[\u30A1-\u30FA\u3041-\u3096])[-−―—‐‑‒–－]")
_MEMORY_TILE_LOW_CONF = 0.75


def _canonical_memory_card_name(text: str) -> str | None:
    """Resolve a canonical skill card name from a `メモリー効果` OCR label, stripping a leading 1-2 char icon prefix."""
    raw = (text or "").strip()
    if not raw:
        return None

    def _lookup(candidate: str) -> str | None:
        hit = resolve.rules_canonical("card", candidate)
        if hit:
            return hit
        folded = _PROLONGED_DASH_RE.sub("ー", candidate)
        if folded != candidate:
            return resolve.rules_canonical("card", folded)
        return None

    name = _lookup(raw)
    if name:
        return name
    parts = re.split(r"[\s\u3000]+", raw, maxsplit=1)
    if len(parts) == 2 and 1 <= len(parts[0]) <= 2:
        return _lookup(parts[1])
    return None


def _is_memory_header_thumbnail(tile: El, header: El) -> bool:
    """True if `tile` is the small memory photo thumbnail beside the `メモリー効果` header pill."""
    header_top = header.box[1]
    header_bottom = header.box[1] + header.box[3]
    tile_top = tile.box[1]
    tile_bottom = tile.box[1] + tile.box[3]
    return tile_top < header_bottom and tile_bottom > header_top and tile.box[3] < 2.5 * header.box[3]


def _find_rental_plan_filter_el(v: View) -> El | None:
    """Find the `プラン適正` filter toggle on `rental_picker` (button or text, non-dim)."""
    for e in v.elements:
        if e.kind not in ("button", "text") or e.state in ("dim", "disabled"):
            continue
        cx, cy = e.centre
        if cx < 0.65 or not (0.70 <= cy <= 0.85):
            continue
        cleaned = re.sub(r"\s+", "", _clean(e.text))
        if cleaned.endswith("適正") and len(cleaned) <= 8:
            return e
    return None


RENTAL_PICKER_MAX_SCROLLS = 14
RENTAL_PICKER_MAX_REFRESHES = 8
RENTAL_PICKER_MAX_MATCH_ATTEMPTS = 2
RENTAL_PICKER_MAX_REOPENS = 2
_RENTAL_LV_RE = re.compile(r"(?:^|\b)LV\.?\s*(\d{1,3})\b", re.IGNORECASE)
_RENTAL_LV_LB_RE = re.compile(r"\b(\d{2})[.\s]*([xX×★☆◆◇凸]{1,4})\b")
_RENTAL_LB_RE = re.compile(r"(?:LB|凸)\s*([0-4])", re.IGNORECASE)
_SUPPORT_MASTER_CACHE: tuple[
    tuple[str, float | None],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
] | None = None


@dataclass(frozen=True)
class _RentalRow:
    row_id: str
    tap_el: El
    y_min: float
    y_max: float
    texts: tuple[str, ...]
    reward_tiles: tuple[str, ...]
    level: int = 0
    limit_break: int = 0
    has_plv: bool = False
    plv_norm: str = ""
    friend_name: str = ""


def _rental_header_sig(header_name: str | None, header_reward: str | None) -> str:
    """Canonical signature of the `rental_picker` header `(card_name|reward_name)`."""
    n = _clean(header_name or "")
    r = _clean(header_reward or "")
    return f"{n}|{r}" if (n or r) else ""


def _rental_target_spec(st: ProduceState) -> Mapping[str, Any] | None:
    """Return the configured target `rental_support` mapping, or `None` if unconfigured."""
    if isinstance(st.setup_rental_target, Mapping):
        return st.setup_rental_target
    if (
        isinstance(st.terminal_setup, Mapping)
        and isinstance(st.terminal_setup.get("rental_support"), Mapping)
    ):
        return st.terminal_setup.get("rental_support")
    return None


def _rental_row_identity(row: _RentalRow) -> tuple[str, str, str]:
    """Return `(row_id, plv_norm, friend_name)` for stable cross-frame row deduplication."""
    return (row.row_id, row.plv_norm, row.friend_name)


def _rental_rows_same_identity(row: _RentalRow, other: tuple[str, str, str]) -> bool:
    """True when `row` matches `other=(row_id, plv_norm, friend_name)` even across `icon`/`text` OCR flips."""
    other_id, other_plv, other_name = other
    if other_id and row.row_id == other_id:
        return True
    if row.plv_norm and other_plv and row.plv_norm == other_plv:
        if not row.friend_name or not other_name or row.friend_name == other_name:
            return True
    return False


def _is_rental_row_inspected(row: _RentalRow, st: ProduceState) -> bool:
    return row.row_id in st.setup_rental_inspected_rows or any(
        _rental_rows_same_identity(row, ident) for ident in st.setup_rental_inspected_meta
    )


def _record_rental_row_inspected(st: ProduceState, row: _RentalRow) -> None:
    if row.row_id not in st.setup_rental_inspected_rows:
        st.setup_rental_inspected_rows.append(row.row_id)
    if not any(_rental_rows_same_identity(row, ident) for ident in st.setup_rental_inspected_meta):
        st.setup_rental_inspected_meta.append(_rental_row_identity(row))


def _rental_match_attempts(row: _RentalRow, st: ProduceState) -> int:
    return max(
        (cnt for ident, cnt in st.setup_rental_match_attempts.items() if _rental_rows_same_identity(row, ident)),
        default=0,
    )


def _record_rental_match_attempt(st: ProduceState, row: _RentalRow) -> int:
    for ident in list(st.setup_rental_match_attempts):
        if _rental_rows_same_identity(row, ident):
            st.setup_rental_match_attempts[ident] += 1
            return st.setup_rental_match_attempts[ident]
    ident = _rental_row_identity(row)
    st.setup_rental_match_attempts[ident] = 1
    return 1


def _is_selected_rental_row(row: _RentalRow, st: ProduceState, header_sig: str) -> bool:
    """True when `row` is the currently selected friend row (re-tapping it would confirm & exit)."""
    sel = st.setup_rental_selected_row
    if sel is None:
        return False
    if header_sig and sel[3] and header_sig != sel[3]:
        return False
    return _rental_rows_same_identity(row, sel[:3])


def _step2_rental_slot_point(v: View) -> tuple[str, tuple[float, float]] | None:
    """Derive the 6th (rental) slot tap point on `step2_support` strictly from detected anchors."""
    if v.dialog:
        return None
    grid = slot20.setup_slot_grid(_view_to_scene(v), memory=False)
    if grid is not None and len(grid.cells) >= 6:
        cx, cy = grid.centre(5)
        return ("レンタル枠", (round(cx, 4), round(cy, 4)))
    badges = [
        e for e in v.elements
        if e.kind in ("button", "text", "icon")
        and "レンタル" in _clean(e.text)
        and e.centre[0] >= 0.55
        and 0.45 <= e.centre[1] <= 0.80
    ]
    if len(badges) == 1:
        b = badges[0]
        return (b.text, (round(b.centre[0], 4), round(b.centre[1], 4)))
    return None


def _normalize_plv_token(text: str) -> str:
    """Canonicalize `PLv 66` / `PLV66` -> `plv66` so OCR case/spacing jitter never perturbs row IDs."""
    m = _RENTAL_PLV_RE.search(_clean(text))
    if not m:
        return ""
    digits = re.sub(r"\D+", "", m.group(0))
    return f"plv{digits}" if digits else ""


def _rental_footer_top(v: View) -> float | None:
    """Return the top y-coordinate of the bottom `キャンセル`/`決定` bar on `rental_picker`, or None."""
    scene = _view_to_scene(v)
    cancel_btn, confirm_btn = slot20.picker_footer_buttons(scene)
    tops = [btn.y0 for btn in (cancel_btn, confirm_btn) if btn is not None]
    if not tops:
        tops = [
            e.box[1]
            for e in v.elements
            if e.kind in ("button", "text")
            and e.centre[1] >= 0.78
            and any(tok in _clean(e.text) for tok in ("決定", "キャンセル"))
        ]
    return min(tops) if tops else None


def _rental_refresh_point(v: View) -> tuple[float, float] | None:
    """Derive the tap point for the circular-arrows list-refresh button on `rental_picker`.

    Strictly anchored from the detected `Lv` sort/filter button on the toolbar row
    (zero blind hardcoded coordinates; fails closed to `None` when `v.dialog` is open
    or the `Lv` toolbar anchor is absent/ambiguous).
    """
    if v.dialog:
        return None
    footer_top = _rental_footer_top(v)
    lv_min_y = (footer_top - 0.12) if footer_top is not None else 0.75
    lv_max_y = footer_top if footer_top is not None else 0.87
    lv_btns = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and e.box[0] >= 0.50
        and e.box[2] >= 0.08
        and lv_min_y <= e.centre[1] <= lv_max_y
        and re.fullmatch(r"lv", _clean(e.text), re.IGNORECASE)
    ]
    if len(lv_btns) != 1:
        return None
    lv = lv_btns[0]
    detail_btn = next(
        (
            e for e in v.elements
            if e.kind in ("button", "text")
            and abs(e.centre[1] - lv.centre[1]) <= max(0.03, lv.box[3] * 1.5)
            and "編成詳細" in _clean(e.text)
        ),
        None,
    )
    min_x = (detail_btn.box[0] + detail_btn.box[2] + 0.05) if detail_btn is not None else 0.35

    # Prefer an explicit detected toolbar pill immediately to the left of `Lv` when present.
    left_pills = [
        e for e in v.elements
        if e is not lv
        and e.kind == "button"
        and abs(e.centre[1] - lv.centre[1]) <= max(0.025, lv.box[3])
        and min_x <= e.box[0]
        and (e.box[0] + e.box[2]) <= lv.box[0] + 0.01
        and (0.35 * lv.box[2]) <= e.box[2] <= (0.80 * lv.box[2])
        and not is_forbidden_tap_label(e.text)
    ]
    if len(left_pills) == 1:
        return (round(left_pills[0].centre[0], 4), round(left_pills[0].centre[1], 4))

    # Derive from `Lv`'s detected toolbar box (refresh pill center sits 0.423 * lv.w left of lv.x0).
    tap_x = lv.box[0] - 0.423 * lv.box[2]
    tap_y = lv.centre[1]
    if not (min_x <= tap_x < lv.box[0] - 0.02):
        return None
    return (round(tap_x, 4), round(tap_y, 4))


def _fold_support_name(text: str | None) -> str:
    """Canonical folded spelling for support card / reward name comparisons."""
    if not text:
        return ""
    folded = unicodedata.normalize("NFKC", fix_ocr(str(text)))
    return re.sub(r"[\s\u3000・･\-ー―~!！?？♪♡♥「」『』【】()（）\[\].。、,]+", "", folded).lower()


def _support_master_tables(
    data_dir: Path | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Cached `(by_id, by_folded_name, by_folded_reward)` tables from `master/supports.json`."""
    global _SUPPORT_MASTER_CACHE
    path: Path | None = None
    if data_dir is not None:
        cand = Path(data_dir) / "master" / "supports.json"
        if cand.is_file():
            path = cand
    if path is None:
        cand = master.master_dir() / "supports.json"
        if cand.is_file():
            path = cand
    mtime = path.stat().st_mtime if path is not None else None
    key = (str(path) if path is not None else "", mtime)
    if _SUPPORT_MASTER_CACHE is not None and _SUPPORT_MASTER_CACHE[0] == key:
        return _SUPPORT_MASTER_CACHE[1], _SUPPORT_MASTER_CACHE[2], _SUPPORT_MASTER_CACHE[3]
    by_id: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    by_reward: dict[str, list[dict[str, Any]]] = {}
    if path is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows = raw.get("supports", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for item in rows:
                if not isinstance(item, Mapping) or not item.get("id") or not item.get("name"):
                    continue
                rewards: set[str] = set()
                for ev in item.get("events") or ():
                    if not isinstance(ev, Mapping):
                        continue
                    for ef in ev.get("effects") or ():
                        if not isinstance(ef, Mapping):
                            continue
                        for rw in ef.get("rewards") or ():
                            if isinstance(rw, Mapping) and rw.get("name"):
                                rewards.add(str(rw["name"]))
                rec = {
                    "id": str(item["id"]),
                    "name": str(item["name"]),
                    "rarity": str(item.get("rarity") or "SSR"),
                    "type": str(item.get("type") or ""),
                    "plan": str(item.get("plan") or ""),
                    "max_level": int(item.get("max_level") or 60),
                    "level_caps": [int(c) for c in (item.get("level_caps") or ())],
                    "reward_names": frozenset(rewards),
                }
                by_id[rec["id"]] = rec
                fname = _fold_support_name(rec["name"])
                if fname:
                    by_name[fname] = rec
                for rname in rewards:
                    fr = _fold_support_name(rname)
                    if fr:
                        by_reward.setdefault(fr, []).append(rec)
        except (OSError, ValueError, TypeError):
            pass
    _SUPPORT_MASTER_CACHE = (key, by_id, by_name, by_reward)
    return by_id, by_name, by_reward


def _resolve_support_record(
    name_or_id: str | None,
    *,
    reward_name: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve a support card ID or OCR'd name/reward to its canonical masterdata record."""
    by_id, by_name, by_reward = _support_master_tables(data_dir)
    has_local_master = data_dir is not None and (Path(data_dir) / "master" / "supports.json").is_file()
    q = str(name_or_id or "").strip()
    if q:
        if q in by_id:
            return by_id[q]
        fq = _fold_support_name(q)
        if fq and fq in by_name:
            return by_name[fq]
        res = resolve.resolve("support", q)
        if isinstance(res, Mapping) and res.get("id") and not res.get("low_confidence"):
            rid = str(res["id"])
            if rid in by_id:
                return by_id[rid]
            if not has_local_master:
                return {
                    "id": rid,
                    "name": str(res.get("name") or q),
                    "rarity": str(res.get("rarity") or "SSR"),
                    "type": str(res.get("type") or ""),
                    "plan": str(res.get("plan") or ""),
                    "max_level": int(res.get("max_level") or 60),
                    "level_caps": [int(c) for c in (res.get("level_caps") or ())],
                    "reward_names": frozenset(),
                }
    if reward_name:
        fr = _fold_support_name(reward_name)
        matches = by_reward.get(fr) or []
        if len(matches) == 1:
            return matches[0]
    return None


def _build_rental_setup_entry(
    record: Mapping[str, Any],
    *,
    level: int = 0,
    limit_break: int = 0,
    fallback_spec: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a Rust-compatible `InvSupport` dict for `terminal_setup['rental_support']`."""
    max_lv = int(record.get("max_level") or 60)
    caps = [int(c) for c in (record.get("level_caps") or ())]
    same_as_spec = bool(fallback_spec and str(fallback_spec.get("id") or "") == str(record.get("id") or ""))
    if level > 0:
        lv = min(level, max_lv)
    elif same_as_spec and fallback_spec and fallback_spec.get("level"):
        lv = int(fallback_spec["level"])
    else:
        lv = max_lv
    max_lb = max(0, len(caps) - 1) if caps else 4
    if limit_break > 0:
        lb = min(limit_break, max_lb)
    elif same_as_spec and fallback_spec and fallback_spec.get("limit_break") is not None:
        lb = int(fallback_spec["limit_break"])
    elif caps:
        lb = next((i for i, cap in enumerate(caps) if lv <= cap), max_lb)
    else:
        lb = max_lb
    return {
        "id": str(record["id"]),
        "name": str(record["name"]),
        "rarity": str(record.get("rarity") or "SSR"),
        "type": str(record.get("type") or ""),
        "plan": str(record.get("plan") or ""),
        "level": lv,
        "limit_break": lb,
    }


@dataclass(frozen=True)
class _RentalTargetInfo:
    spec: Mapping[str, Any]
    record: Mapping[str, Any] | None
    id: str
    name: str
    folded_name: str
    reward_folded: frozenset[str]


def _build_rental_target_info(
    spec: Mapping[str, Any],
    *,
    data_dir: Path | None = None,
) -> _RentalTargetInfo:
    """Resolve a rental target spec dict into canonical ID/name/reward matchers."""
    rec = (
        _resolve_support_record(str(spec.get("id") or ""), data_dir=data_dir)
        or _resolve_support_record(str(spec.get("name") or ""), data_dir=data_dir)
    )
    tid = str((rec or spec).get("id") or "")
    tname = str((rec or spec).get("name") or "")
    return _RentalTargetInfo(
        spec=spec,
        record=rec,
        id=tid,
        name=tname,
        folded_name=_fold_support_name(tname),
        reward_folded=frozenset(
            _fold_support_name(r)
            for r in ((rec or {}).get("reward_names") or ())
            if _fold_support_name(r)
        ),
    )


def _resolve_rental_support_fallbacks(
    raw_fallbacks: Any,
    *,
    primary_id: str = "",
    data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Resolve an ordered `rental_support_fallbacks` list via `_resolve_support_record` (fail-closed)."""
    if not isinstance(raw_fallbacks, (list, tuple)):
        return []
    seen_ids: set[str] = {primary_id} if primary_id else set()
    resolved: list[dict[str, Any]] = []
    for entry in raw_fallbacks:
        rec: Mapping[str, Any] | None = None
        fallback_spec: Mapping[str, Any] | None = None
        if isinstance(entry, str):
            rec = _resolve_support_record(entry, data_dir=data_dir)
        elif isinstance(entry, Mapping):
            fallback_spec = entry
            rec = (
                _resolve_support_record(str(entry.get("id") or ""), data_dir=data_dir)
                or _resolve_support_record(str(entry.get("name") or ""), data_dir=data_dir)
            )
        if rec is None:
            continue
        rid = str(rec.get("id") or "")
        if not rid or rid in seen_ids:
            continue
        seen_ids.add(rid)
        resolved.append(_build_rental_setup_entry(rec, fallback_spec=fallback_spec))
    return resolved


def _rental_header_matches(
    target: _RentalTargetInfo,
    header_rec: Mapping[str, Any] | None,
    header_name: str | None,
    header_reward: str | None,
) -> bool:
    return bool(
        (target.id and header_rec is not None and str(header_rec.get("id") or "") == target.id)
        or (target.folded_name and header_name and _fold_support_name(header_name) == target.folded_name)
        or (
            target.reward_folded
            and header_reward
            and _fold_support_name(header_reward) in target.reward_folded
            and (header_rec is None or not target.id or str(header_rec.get("id") or "") == target.id)
        )
    )


def _rental_row_matches(
    target: _RentalTargetInfo,
    row: _RentalRow,
    *,
    data_dir: Path | None = None,
) -> bool:
    if target.reward_folded and any(_fold_support_name(rt) in target.reward_folded for rt in row.reward_tiles):
        return True
    for txt in row.texts:
        ft = _fold_support_name(txt)
        if target.folded_name and ft and (ft == target.folded_name or target.folded_name in ft):
            return True
        if target.id:
            rec = _resolve_support_record(txt, data_dir=data_dir)
            if rec is not None and str(rec.get("id") or "") == target.id:
                return True
    return False


def _rental_row_contradicts(target: _RentalTargetInfo, row: _RentalRow) -> bool:
    if not target.reward_folded or not row.reward_tiles:
        return False
    return not any(_fold_support_name(rt) in target.reward_folded for rt in row.reward_tiles)


def _rental_header_info(v: View) -> tuple[str | None, str | None]:
    """Read `(selected_support_name, selected_reward_name)` from the `rental_picker` header."""
    scene = _view_to_scene(v)
    header_name = slot20.support_header_name(scene)
    if header_name is None:
        # Support cards with no `獲得` reward (e.g. R cards) have no `獲得` tag;
        # derive the title line strictly below the detected stat-bar anchor.
        stat_ys = [
            e.box[1] + e.box[3]
            for e in v.elements
            if e.kind == "text"
            and e.centre[1] < 0.10
            and _clean(e.text) in ("ボーカル", "ダンス", "ビジュアル", "体力")
        ]
        if stat_ys:
            top_y = max(stat_ys) + 0.04
            title_cands = [
                e for e in v.elements
                if e.kind == "text"
                and top_y <= e.centre[1] <= top_y + 0.08
                and e.box[0] < 0.15
                and _clean(e.text)
                and not re.fullmatch(r"[\d.+%]+", _clean(e.text))
            ]
            if title_cands:
                header_name = fix_ocr(max(title_cands, key=lambda e: len(e.text)).text).strip()
    reward_name: str | None = None
    reward_tiles = [
        e for e in v.elements
        if e.kind == "tile"
        and e.tile_class in ("item", "card")
        and e.centre[1] < 0.35
        and e.centre[0] < 0.42
        and _clean(e.text)
    ]
    if reward_tiles:
        reward_name = fix_ocr(reward_tiles[0].text).strip()
    else:
        reward_btns = [
            e for e in v.elements
            if e.kind in ("button", "text")
            and 0.23 <= e.centre[1] <= 0.32
            and e.centre[0] < 0.42
            and _clean(e.text)
            and _clean(e.text) != "獲得"
        ]
        if reward_btns:
            reward_name = fix_ocr(reward_btns[0].text).strip()
    return header_name, reward_name


def _rental_list_swipe(v: View, *, up: bool = False) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Derive a downward- or upward-scrolling drag inside the `rental_picker` friend list from detected anchors."""
    scene = _view_to_scene(v)
    band = slot20.list_band(scene)
    if band is None:
        pi = slot20.page_indicator(scene)
        row_tops = [
            e.box[1] for e in v.elements
            if e.kind in ("button", "text") and 0.20 <= e.centre[1] <= 0.77 and e.state != "dim"
        ]
        band_top = pi.y1 if pi is not None else (min(row_tops) if row_tops else None)
        footer_tops = [
            e.box[1] for e in v.elements
            if e.kind in ("button", "text")
            and e.centre[1] >= 0.75
            and any(tok in _clean(e.text) for tok in ("決定", "キャンセル", "編成詳細", "適正"))
        ]
        band_bottom = min(footer_tops) if footer_tops else None
        if band_top is None or band_bottom is None:
            return None
        band = (band_top, band_bottom)
    band_top, band_bottom = band
    band_h = band_bottom - band_top
    if band_h < 0.12:
        return None
    cancel_btn, confirm_btn = slot20.picker_footer_buttons(scene)
    if cancel_btn is not None and confirm_btn is not None:
        drag_x = (cancel_btn.cx + confirm_btn.cx) / 2.0
    else:
        in_band = [
            e for e in v.elements
            if e.kind in ("button", "text")
            and band_top <= e.centre[1] <= band_bottom
            and e.centre[0] < 0.74
        ]
        if not in_band:
            return None
        drag_x = (min(e.box[0] for e in in_band) + max(e.box[0] + e.box[2] for e in in_band)) / 2.0
    start_y = band_top + (0.28 if up else 0.72) * band_h
    end_y = band_top + (0.72 if up else 0.28) * band_h
    return (
        (round(drag_x, 4), round(start_y, 4)),
        (round(drag_x, 4), round(end_y, 4)),
    )


def _parse_rental_level_lb(texts: Sequence[str]) -> tuple[int, int]:
    """Extract `(level, limit_break)` from a rental row's OCR strings (0 when absent)."""
    level = 0
    lb = 0
    for raw in texts:
        t = unicodedata.normalize("NFKC", str(raw or ""))
        m_lv_lb = _RENTAL_LV_LB_RE.search(t)
        if m_lv_lb:
            level = max(level, int(m_lv_lb.group(1)))
            lb = max(lb, len(m_lv_lb.group(2)))
        m_lv = _RENTAL_LV_RE.search(t)
        if m_lv:
            level = max(level, int(m_lv.group(1)))
        m_lb = _RENTAL_LB_RE.search(t)
        if m_lb:
            lb = max(lb, int(m_lb.group(1)))
    return level, lb


def _extract_rental_rows(
    v: View,
    card_candidates: Sequence[El],
    follow_ys: Sequence[float],
    has_friend_list_layout: bool,
    y_min: float,
) -> list[_RentalRow]:
    """Group eligible `rental_picker` elements into distinct friend rows with reward tiles & levels."""
    if not card_candidates:
        return []
    footer_top = _rental_footer_top(v)
    tile_y_max = (footer_top - 0.02) if footer_top is not None else 0.84

    if has_friend_list_layout and follow_ys:
        def _row_idx(y: float) -> int:
            return sum(1 for fy in follow_ys if fy <= y + 0.01)

        grouped: dict[int, list[El]] = {}
        for e in card_candidates:
            grouped.setdefault(_row_idx(e.centre[1]), []).append(e)

        prelim: list[tuple[El, El | None, list[El], tuple[str, ...], str, int, int]] = []
        for idx in sorted(grouped):
            cands = sorted(grouped[idx], key=lambda e: (round(e.centre[1], 2), round(e.centre[0], 2)))
            left_cands = [e for e in cands if e.box[0] < 0.15]
            left_text_cands = [e for e in left_cands if e.kind == "text"]
            plv_cands = [e for e in cands if _RENTAL_PLV_RE.search(_clean(e.text))]
            tap_el = (
                left_text_cands[0]
                if left_text_cands
                else (plv_cands[0] if plv_cands else (left_cands[0] if left_cands else cands[0]))
            )
            row_els = [
                e for e in v.elements
                if e.kind in ("button", "text")
                and y_min <= e.centre[1] <= 0.79
                and _row_idx(e.centre[1]) == idx
            ]
            plv_el = next(
                (
                    e for e in v.elements
                    if e.kind == "text"
                    and (y_min - 0.02) <= e.centre[1] <= tile_y_max
                    and _row_idx(e.centre[1]) == idx
                    and _RENTAL_PLV_RE.search(_clean(e.text))
                ),
                None,
            )
            texts = tuple(e.text for e in row_els if _clean(e.text))
            plv_norm = (
                _normalize_plv_token(plv_el.text)
                if plv_el is not None
                else next((tok for t in texts if (tok := _normalize_plv_token(t))), "")
            )
            level, lb = _parse_rental_level_lb(texts)
            prelim.append((tap_el, plv_el, row_els, texts, plv_norm, level, lb))

        # Associate reward tiles (including 3rd-row tiles near y≈0.805 above the bottom bar)
        # with rows cleanly by vertical proximity to each row's `PLv`/name anchor.
        row_tiles: list[list[str]] = [[] for _ in prelim]
        candidate_tiles = [
            e for e in v.elements
            if e.kind == "tile"
            and e.tile_class in ("item", "card")
            and (y_min - 0.04) <= e.centre[1] <= tile_y_max
            and 0.08 <= e.box[2] <= 0.22
            and _clean(e.text)
        ]

        def _tile_row_dist(tile_cy: float, plv_el: El | None, tap_el: El) -> float:
            if plv_el is not None:
                return abs(tile_cy - (plv_el.centre[1] + 0.045))
            d_below = abs(tile_cy - (tap_el.centre[1] + 0.055))
            if tap_el.centre[1] < 0.48:
                return min(d_below, abs(tile_cy - tap_el.centre[1]))
            return d_below

        for tile in candidate_tiles:
            best_i = -1
            best_d = 0.065
            t_cy = tile.centre[1]
            for i, (tap_el, plv_el, _row_els, _texts, _plv_norm, _lv, _lb) in enumerate(prelim):
                d = _tile_row_dist(t_cy, plv_el, tap_el)
                if d <= best_d:
                    best_d = d
                    best_i = i
            if best_i >= 0:
                row_tiles[best_i].append(fix_ocr(tile.text).strip())

        rows: list[_RentalRow] = []
        for i, (tap_el, _plv_el, row_els, texts, plv_norm, level, lb) in enumerate(prelim):
            row_id = f"{_clean(tap_el.text)}|{plv_norm}" if plv_norm else _clean(tap_el.text)
            friend_name = (
                _clean(tap_el.text)
                if (
                    tap_el.kind == "text"
                    and tap_el.box[0] < 0.15
                    and not _RENTAL_PLV_RE.search(_clean(tap_el.text))
                )
                else ""
            )
            rows.append(
                _RentalRow(
                    row_id=row_id,
                    tap_el=tap_el,
                    y_min=min(e.box[1] for e in row_els) if row_els else tap_el.box[1],
                    y_max=max(e.box[1] + e.box[3] for e in row_els) if row_els else tap_el.box[1] + tap_el.box[3],
                    texts=texts,
                    reward_tiles=tuple(row_tiles[i]),
                    level=level,
                    limit_break=lb,
                    has_plv=bool(plv_norm),
                    plv_norm=plv_norm,
                    friend_name=friend_name,
                )
            )
        return rows

    rows = []
    for e in card_candidates:
        adj_tiles = tuple(
            fix_ocr(t.text).strip()
            for t in v.elements
            if t.kind == "tile"
            and t.tile_class in ("item", "card")
            and (y_min - 0.04) <= t.centre[1] <= tile_y_max
            and abs(t.centre[1] - e.centre[1]) <= 0.08
            and 0.08 <= t.box[2] <= 0.22
            and _clean(t.text)
        )
        plv_norm = _normalize_plv_token(e.text)
        level, lb = _parse_rental_level_lb((e.text,))
        friend_name = _clean(e.text) if (e.kind == "text" and not plv_norm) else ""
        rows.append(
            _RentalRow(
                row_id=plv_norm or _clean(e.text),
                tap_el=e,
                y_min=e.box[1],
                y_max=e.box[1] + e.box[3],
                texts=(e.text,),
                reward_tiles=adj_tiles,
                level=level,
                limit_break=lb,
                has_plv=bool(plv_norm),
                plv_norm=plv_norm,
                friend_name=friend_name,
            )
        )
    return rows


def _clear_rental_pass_state(st: ProduceState) -> None:
    """Clear per-pass `rental_picker` scan progress while preserving the selected-row guard."""
    st.setup_rental_scrolls = 0
    st.setup_rental_inspected_rows.clear()
    st.setup_rental_inspected_meta.clear()
    st.setup_rental_match_attempts.clear()
    st.setup_rental_last_viewport = ()
    st.setup_rental_exhausted = False
    st.setup_rental_seen_fallback_ids.clear()
    st.setup_rental_fallback_target = None


def _reset_rental_search_state(st: ProduceState) -> None:
    """Clear per-visit `rental_picker` search progress (preserving verified actual/target rental)."""
    st.setup_rental_picked = False
    st.setup_rental_filter_toggled = False
    st.setup_rental_refreshes = 0
    st.setup_rental_selected_row = None
    st.setup_rental_pending_tap = None
    _clear_rental_pass_state(st)


def _sync_rental_to_terminal_setup(
    st: ProduceState,
    actual_rental: Mapping[str, Any] | None,
    *,
    target_rental: Mapping[str, Any] | None = None,
    fallback: bool = False,
) -> None:
    """Record the verified rented support card on `st` and sync `st.terminal_setup`."""
    st.setup_rental_actual = dict(actual_rental) if isinstance(actual_rental, Mapping) else None
    st.setup_rental_verified = True
    st.setup_rental_reopen_attempts = 0
    if fallback:
        exp_id = str((target_rental or {}).get("id") or "?")
        exp_name = str((target_rental or {}).get("name") or "?")
        act_id = str((actual_rental or {}).get("id") or "unresolved")
        act_name = str((actual_rental or {}).get("name") or "unresolved")
        log.warning(
            "rental_picker: target rental_support %s (%s) not found in friend list; "
            "fell back to %s (%s) and synced terminal_setup",
            exp_id,
            exp_name,
            act_id,
            act_name,
        )
    if isinstance(st.terminal_setup, dict):
        st.terminal_setup["rental_support"] = (
            dict(actual_rental) if isinstance(actual_rental, Mapping) else None
        )


def _plan_rental_picker(
    v: View,
    st: ProduceState,
    result: dict[str, Any],
    step_tag: str,
    joined_wizard: str,
) -> dict[str, Any]:
    """Unified `rental_picker` planner: target `rental_support` matching, bounded scroll, fallback, and `terminal_setup` sync."""
    # Friend rental support / memory picker: select the target (or top eligible) rental card,
    # then confirm `決定` once active/selected (never tap `リセット`, `おまかせ`,
    # `フォロー`, `編成詳細`, or skill-card / P-item detail preview icons).
    confirm_btn = next(
        (
            e for e in v.elements
            if e.kind in ("button", "text")
            and e.centre[1] >= 0.78
            and _clean(e.text) in (_clean("決定"), _clean("決定する"))
        ),
        None,
    )
    cleaned_joined_rental = _clean(joined_wizard)
    has_friend_list_layout = (
        "編成詳細" in cleaned_joined_rental
        or any(w in cleaned_joined_rental for w in ("フォロー", "フォロ-", "フォロワー", "ゲスト", "プラン適正", "プ適正"))
        or any(_RENTAL_PLV_RE.search(_clean(e.text)) for e in v.elements)
        or (
            "ボーカル" in cleaned_joined_rental
            and "ダンス" in cleaned_joined_rental
            and "ビジュアル" in cleaned_joined_rental
        )
    )
    y_min = 0.44 if has_friend_list_layout else 0.20

    def _is_eligible_rental_el(e: El) -> bool:
        if e.kind not in ("tile", "button", "text") or e.state == "dim":
            return False
        # Skill-card / P-item / P-drink preview icons open `スキルカード詳細` modals.
        if e.kind == "tile" and e.tile_class in ("card", "item", "drink"):
            return False
        cx, cy = e.centre
        if not (y_min <= cy <= 0.77):
            return False
        if has_friend_list_layout:
            # Friend rows place the friend name flush-left (`x < 0.15`) and `PLv`/bio
            # in the right-middle column (`0.49 <= x < 0.74`). Exclude the middle zone
            # (`0.15 <= x < 0.49`: skill-card preview icons & floating card tooltips)
            # and the right-edge `フォロー` / `プラン適正` column (`cx >= 0.74`).
            bx0 = e.box[0]
            if not (bx0 < 0.15 or (0.49 <= bx0 < 0.74 and cx < 0.74)):
                return False
        ct = _clean(e.text)
        if (
            not ct
            or ct in _RENTAL_PICKER_SKIP_EXACT
            or _RENTAL_PAGE_RE.match(ct)
            or re.fullmatch(r"[+\-]\d+", ct)
        ):
            return False
        if any(bad in ct for bad in _RENTAL_PICKER_BAD_SUBSTRINGS):
            return False
        if is_forbidden_tap_label(e.text):
            return False
        return True

    # A friend's card flagged プラン不一致 (live 2026-12-12: the top row, preselected) is never taken:
    # drop every candidate whose row (from its line down to the next row) carries the badge.
    # Rows badged サポート重複 (the friend's card is already in the formation; taking it opens
    # 「サポートカード入れ替え」, live 2026-12-12 on x11) are skipped the same way.
    mismatch_ys = [
        e.centre[1] for e in v.elements
        if _has_plan_mismatch(e.text, allow_single_char=False) or "重複" in _clean(e.text)
    ]

    # Rows are delimited by their 「PLv N」 lines (every friend row has one; a friend without
    # フォロー/相互フォロー shows no badge, so those cannot delimit rows), else by the フォロー badges.
    follow_ys = sorted(
        e.centre[1] - 0.05 for e in v.elements
        if re.match(r"^PL[vV]\s*\d", _clean(e.text))
    )
    if not follow_ys:
        follow_ys = sorted(e.centre[1] for e in v.elements if "フォロ" in _clean(e.text))

    def _row_of(y: float) -> int:
        return sum(1 for fy in follow_ys if fy <= y + 0.01)

    def _row_mismatched(e: El) -> bool:
        if follow_ys:
            return any(_row_of(my) == _row_of(e.centre[1]) for my in mismatch_ys)
        return any(0.0 <= my - e.centre[1] <= 0.07 or abs(my - e.centre[1]) <= 0.025 for my in mismatch_ys)

    card_candidates = sorted(
        (e for e in v.elements if _is_eligible_rental_el(e) and not _row_mismatched(e)),
        key=lambda e: (round(e.centre[1], 2), round(e.centre[0], 2)),
    )
    rental_rows = _extract_rental_rows(v, card_candidates, follow_ys, has_friend_list_layout, y_min)
    target_spec = _rental_target_spec(st)
    result["parsed"]["candidates"] = [c.text for c in card_candidates[:6]]

    primary_info: _RentalTargetInfo | None = None
    active_info: _RentalTargetInfo | None = None
    fallback_infos: list[_RentalTargetInfo] = []
    using_fallback = False
    header_name: str | None = None
    header_reward: str | None = None
    header_sig = ""
    header_rec: Mapping[str, Any] | None = None
    header_matches_target = False

    if target_spec is not None:
        # Target `rental_support` configured in loadout: resolve via masterdata (zero hardcoded names).
        primary_info = _build_rental_target_info(target_spec, data_dir=st.run_data_dir)
        fallback_infos = [
            _build_rental_target_info(fb, data_dir=st.run_data_dir)
            for fb in st.setup_rental_fallbacks
            if isinstance(fb, Mapping)
        ]
        active_fallback = (
            st.setup_rental_fallback_target
            if isinstance(st.setup_rental_fallback_target, Mapping)
            else None
        )
        using_fallback = active_fallback is not None
        active_info = (
            _build_rental_target_info(active_fallback, data_dir=st.run_data_dir)
            if active_fallback is not None
            else primary_info
        )
        header_name, header_reward = _rental_header_info(v)
        header_sig = _rental_header_sig(header_name, header_reward)
        pending_tap = st.setup_rental_pending_tap
        st.setup_rental_pending_tap = None
        if pending_tap is not None:
            tapped_ident, pre_header_sig, was_inspecting = pending_tap
            header_changed = bool(header_sig != pre_header_sig and (header_sig or pre_header_sig))
            if header_changed or was_inspecting:
                st.setup_rental_selected_row = (*tapped_ident, header_sig)
        if (
            st.setup_rental_selected_row is not None
            and header_sig
            and st.setup_rental_selected_row[3]
            and header_sig != st.setup_rental_selected_row[3]
        ):
            st.setup_rental_selected_row = None
        header_rec = _resolve_support_record(
            header_name, reward_name=header_reward, data_dir=st.run_data_dir
        )
        header_matches_target = _rental_header_matches(active_info, header_rec, header_name, header_reward)
        result["parsed"]["target_rental_id"] = active_info.id or None
        result["parsed"]["target_rental_name"] = active_info.name or None
        result["parsed"]["header_rental_name"] = header_name
        result["parsed"]["header_matches_target"] = header_matches_target
        if using_fallback:
            result["parsed"]["fallback_rental_active"] = True

    confirm_active = confirm_btn is not None and confirm_btn.state != "dim"
    confirm_ready = bool(
        confirm_active
        and (
            (
                header_matches_target
                or (st.setup_rental_allow_fallback and st.setup_rental_exhausted and st.setup_rental_picked)
            )
            if target_spec is not None
            else st.setup_rental_picked
        )
    )
    result["parsed"]["confirm_ready"] = confirm_ready

    def _emit_confirm(
        *,
        actual_entry: Mapping[str, Any] | None = None,
        fallback: bool = False,
        reason: str,
        extra_rec: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        assert confirm_btn is not None
        if target_spec is not None:
            _sync_rental_to_terminal_setup(st, actual_entry, target_rental=target_spec, fallback=fallback)
        _reset_rental_search_state(st)
        rec_out: dict[str, Any] = {"action": "confirm_rental", "step": step_tag}
        if extra_rec:
            rec_out.update(extra_rec)
        result["recommendation"] = rec_out
        result["planned_tap"] = {
            "label": confirm_btn.text,
            "point": list(confirm_btn.centre),
            "reason": reason,
        }
        return result

    def _emit_matched_confirm(info: _RentalTargetInfo, *, is_fallback: bool) -> dict[str, Any]:
        actual_entry = (
            _build_rental_setup_entry(header_rec, fallback_spec=info.spec)
            if header_rec is not None
            else (
                _build_rental_setup_entry(info.record, fallback_spec=info.spec)
                if info.record is not None
                else dict(info.spec)
            )
        )
        extra_rec: dict[str, Any] = {
            "rental_id": actual_entry.get("id"),
            "rental_name": actual_entry.get("name"),
        }
        if is_fallback and primary_info is not None:
            extra_rec["fallback"] = True
            extra_rec["expected_rental_id"] = primary_info.id or None
        return _emit_confirm(
            actual_entry=actual_entry,
            fallback=is_fallback,
            reason=(
                f"confirm fallback friend rental card ({actual_entry.get('name') or info.name})"
                if is_fallback
                else f"confirm target friend rental card ({actual_entry.get('name') or info.name})"
            ),
            extra_rec=extra_rec,
        )

    # 1. Confirm immediately when target header matches (or no target is configured and a row was picked).
    if target_spec is not None and active_info is not None and header_matches_target and confirm_active:
        return _emit_matched_confirm(active_info, is_fallback=using_fallback)
    if target_spec is None and confirm_ready:
        return _emit_confirm(reason="confirm selected friend rental card (決定)")

    # 2. No eligible rows visible -> toggle プラン適正 once, else fail closed.
    if not rental_rows:
        plan_filter_el = None if st.setup_rental_filter_toggled else _find_rental_plan_filter_el(v)
        if plan_filter_el is not None:
            st.setup_rental_filter_toggled = True
            result["recommendation"] = {
                "action": "filter_rental_plan",
                "step": step_tag,
                "label": plan_filter_el.text,
            }
            result["planned_tap"] = {
                "label": plan_filter_el.text,
                "point": list(plan_filter_el.centre),
                "reason": "toggle プラン適正 filter on rental_picker",
            }
        else:
            result["recommendation"] = {
                "action": "stop_no_rental_card",
                "step": step_tag,
                "reason": "no friend card of the idol's plan found on screen",
            }
        return result

    # 3-5. Target search: direct match (Lv/LB tiebreak), inspect uncontradicted row,
    #      bounded scroll, bounded friend-list refresh (`リスト更新`), and prioritized fallback selection.
    if target_spec is not None and primary_info is not None and active_info is not None:
        if not using_fallback and not st.setup_rental_exhausted and fallback_infos:
            for fb in fallback_infos:
                if fb.id and fb.id not in st.setup_rental_seen_fallback_ids:
                    if any(_rental_row_matches(fb, r, data_dir=st.run_data_dir) for r in rental_rows):
                        st.setup_rental_seen_fallback_ids.append(fb.id)

        stable_rows = [r for r in rental_rows if r.has_plv or r.y_min >= 0.45]
        viewport_sig = tuple(r.row_id for r in (stable_rows or rental_rows))
        pass_exhausted = bool(
            not st.setup_rental_exhausted
            and st.setup_rental_scrolls > 0
            and st.setup_rental_last_viewport
            and viewport_sig == st.setup_rental_last_viewport
        )

        def _search_target_pass(
            info: _RentalTargetInfo,
            *,
            scroll_up: bool,
            is_fallback: bool,
        ) -> dict[str, Any] | None:
            matching_rows = [
                r for r in rental_rows
                if _rental_row_matches(info, r, data_dir=st.run_data_dir)
                and not _is_rental_row_inspected(r, st)
                and not _is_selected_rental_row(r, st, header_sig)
                and _rental_match_attempts(r, st) < RENTAL_PICKER_MAX_MATCH_ATTEMPTS
            ]
            if matching_rows:
                matching_rows.sort(key=lambda r: (-r.level, -r.limit_break, round(r.y_min, 3)))
                best = matching_rows[0]
                attempts = _record_rental_match_attempt(st, best)
                st.setup_rental_picked = True
                if attempts >= RENTAL_PICKER_MAX_MATCH_ATTEMPTS:
                    _record_rental_row_inspected(st, best)
                st.setup_rental_pending_tap = (_rental_row_identity(best), header_sig, False)
                rec_match: dict[str, Any] = {
                    "action": "select_rental_card",
                    "step": step_tag,
                    "pick": best.tap_el.text,
                    "target_match": True,
                    "target_rental_id": info.id or None,
                }
                if attempts > 1:
                    rec_match["retry"] = attempts
                if is_fallback:
                    rec_match["fallback"] = True
                    rec_match["expected_rental_id"] = primary_info.id or None
                result["recommendation"] = rec_match
                result["planned_tap"] = {
                    "label": best.tap_el.text,
                    "point": list(best.tap_el.centre),
                    "reason": (
                        f"select matching fallback friend rental ({info.name or info.id} via {best.tap_el.text})"
                        if is_fallback
                        else f"select matching target friend rental ({info.name or info.id} via {best.tap_el.text})"
                    ),
                }
                return result

            if not is_fallback:
                uninspected = [
                    r for r in rental_rows
                    if not _is_rental_row_inspected(r, st)
                    and not _is_selected_rental_row(r, st, header_sig)
                    and not _rental_row_contradicts(info, r)
                    and not (has_friend_list_layout and not r.has_plv and r.y_min < 0.45)
                ]
                if uninspected:
                    probe = uninspected[0]
                    st.setup_rental_picked = True
                    _record_rental_row_inspected(st, probe)
                    st.setup_rental_pending_tap = (_rental_row_identity(probe), header_sig, True)
                    result["recommendation"] = {
                        "action": "select_rental_card",
                        "step": step_tag,
                        "pick": probe.tap_el.text,
                        "inspecting": True,
                        "target_rental_id": info.id or None,
                    }
                    result["planned_tap"] = {
                        "label": probe.tap_el.text,
                        "point": list(probe.tap_el.centre),
                        "reason": f"inspect friend rental card ({probe.tap_el.text}) for target {info.name or info.id}",
                    }
                    return result

            swipe = _rental_list_swipe(v, up=scroll_up)
            if swipe is not None and st.setup_rental_scrolls < RENTAL_PICKER_MAX_SCROLLS:
                st.setup_rental_scrolls += 1
                st.setup_rental_last_viewport = viewport_sig
                direction = "up" if scroll_up else "down"
                rec_scroll: dict[str, Any] = {
                    "action": "scroll_rental_picker",
                    "step": step_tag,
                    "scroll": st.setup_rental_scrolls,
                    "refresh": st.setup_rental_refreshes,
                    "target_rental_id": info.id or None,
                }
                if scroll_up:
                    rec_scroll["direction"] = "up"
                if is_fallback:
                    rec_scroll["fallback"] = True
                    rec_scroll["expected_rental_id"] = primary_info.id or None
                result["recommendation"] = rec_scroll
                result["planned_tap"] = {
                    "label": "フレンドリスト",
                    "point": list(swipe[0]),
                    "drag_to": list(swipe[1]),
                    "reason": (
                        f"scroll rental_picker {direction} "
                        f"({st.setup_rental_scrolls}/{RENTAL_PICKER_MAX_SCROLLS}) "
                        f"for {info.name or info.id}"
                    ),
                }
                return result
            return None

        def _emit_stop_target_not_found() -> dict[str, Any]:
            assert primary_info is not None
            exp_id = primary_info.id or "?"
            exp_name = primary_info.name or "?"
            result["recommendation"] = {
                "action": "stop_rental_target_not_found",
                "step": step_tag,
                "expected_rental_id": primary_info.id or None,
                "expected_rental_name": primary_info.name or None,
                "refreshes": st.setup_rental_refreshes,
                "max_refreshes": RENTAL_PICKER_MAX_REFRESHES,
                "reason": (
                    f"required rental_support {exp_id} ({exp_name}) "
                    f"not found after {st.setup_rental_refreshes} refreshes"
                ),
            }
            return result

        if not st.setup_rental_exhausted and not pass_exhausted:
            found_step = _search_target_pass(
                active_info, scroll_up=using_fallback, is_fallback=using_fallback
            )
            if found_step is not None:
                return found_step
            pass_exhausted = True

        if pass_exhausted and not st.setup_rental_exhausted:
            if not using_fallback:
                refresh_pt = (
                    _rental_refresh_point(v)
                    if st.setup_rental_refreshes < RENTAL_PICKER_MAX_REFRESHES
                    else None
                )
                if refresh_pt is not None:
                    st.setup_rental_refreshes += 1
                    _clear_rental_pass_state(st)
                    result["recommendation"] = {
                        "action": "refresh_rental_picker",
                        "step": step_tag,
                        "refresh": st.setup_rental_refreshes,
                        "target_rental_id": primary_info.id or None,
                    }
                    result["planned_tap"] = {
                        "label": "リスト更新",
                        "point": list(refresh_pt),
                        "reason": (
                            f"refresh rental_picker friend list "
                            f"({st.setup_rental_refreshes}/{RENTAL_PICKER_MAX_REFRESHES}) "
                            f"for {primary_info.name or primary_info.id}"
                        ),
                    }
                    return result

                if not st.setup_rental_allow_fallback:
                    st.setup_rental_exhausted = True
                    return _emit_stop_target_not_found()

                chosen_fb = next(
                    (fb for fb in fallback_infos if fb.id and fb.id in st.setup_rental_seen_fallback_ids),
                    None,
                )
                if chosen_fb is not None:
                    _clear_rental_pass_state(st)
                    st.setup_rental_fallback_target = dict(chosen_fb.spec)
                    result["parsed"]["target_rental_id"] = chosen_fb.id or None
                    result["parsed"]["target_rental_name"] = chosen_fb.name or None
                    result["parsed"]["fallback_rental_active"] = True
                    if confirm_active and _rental_header_matches(chosen_fb, header_rec, header_name, header_reward):
                        return _emit_matched_confirm(chosen_fb, is_fallback=True)
                    fb_step = _search_target_pass(chosen_fb, scroll_up=True, is_fallback=True)
                    if fb_step is not None:
                        return fb_step
            st.setup_rental_exhausted = True

        # Strict fail-closed default when required `rental_support` cannot be rented.
        if not st.setup_rental_allow_fallback:
            return _emit_stop_target_not_found()

        # 6a. Exhausted friend list without finding target (explicit fallback opt-in only):
        #     confirm picked fallback and sync `terminal_setup`.
        if confirm_active and st.setup_rental_picked:
            actual_entry = _build_rental_setup_entry(header_rec) if header_rec is not None else None
            return _emit_confirm(
                actual_entry=actual_entry,
                fallback=True,
                reason=f"confirm fallback friend rental card ({(actual_entry or {}).get('name') or header_name or 'selected'})",
                extra_rec={
                    "fallback": True,
                    "expected_rental_id": primary_info.id or None,
                    "rental_id": actual_entry.get("id") if actual_entry else None,
                    "rental_name": actual_entry.get("name") if actual_entry else header_name,
                },
            )

    # 6b. Select best eligible row (fallback after target exhaustion, or default when no target is configured).
    fallback_pool = (
        [r for r in rental_rows if r.has_plv or r.y_min >= 0.45]
        if has_friend_list_layout
        else rental_rows
    ) or rental_rows

    def _fallback_sort_key(row: _RentalRow) -> tuple[int, int, int, float]:
        prio = next(
            (
                idx
                for idx, fb in enumerate(fallback_infos)
                if _rental_row_matches(fb, row, data_dir=st.run_data_dir)
            ),
            len(fallback_infos),
        )
        return (prio, -row.level, -row.limit_break, round(row.y_min, 3))

    best_row = (
        sorted(fallback_pool, key=_fallback_sort_key)[0]
        if target_spec is not None
        else fallback_pool[0]
    )
    st.setup_rental_picked = True
    rec_pick: dict[str, Any] = {
        "action": "select_rental_card",
        "step": step_tag,
        "pick": best_row.tap_el.text,
    }
    if target_spec is not None and primary_info is not None:
        rec_pick["fallback"] = True
        rec_pick["expected_rental_id"] = primary_info.id or None
    result["recommendation"] = rec_pick
    result["planned_tap"] = {
        "label": best_row.tap_el.text,
        "point": list(best_row.tap_el.centre),
        "reason": (
            f"select fallback friend rental card ({best_row.tap_el.text})"
            if target_spec is not None
            else f"select eligible friend rental card ({best_row.tap_el.text})"
        ),
    }
    return result


def _step1_idol_carousel_point(v: View, *, prev: bool) -> tuple[float, float] | None:
    """Derive the next/prev idol tap point on `1.アイドル選択` from detected frame anchors.

    Never falls back to hardcoded coordinates: returns `None` when neither an explicit
    carousel button nor the toolbar + bottom-action anchors framing the bottom idol strip
    are present on `v`.
    """
    if v.dialog:
        return None
    expected = "前のアイドル" if prev else "次のアイドル"
    arrows = [
        e for e in v.elements
        if e.kind == "button" and e.state != "dim" and _clean(e.text) == expected
    ]
    if len(arrows) == 1:
        return (round(arrows[0].centre[0], 4), round(arrows[0].centre[1], 4))

    action_els = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and e.box[1] > 0.50
        and any(tok in _clean(e.text) for tok in _STEP1_ACTION_TOKENS)
    ]
    if not action_els:
        return None
    bot_y = min(e.box[1] for e in action_els)

    toolbar_els = [
        e for e in v.elements
        if e.kind in ("button", "text")
        and e.box[1] > 0.35
        and e.box[1] + e.box[3] < bot_y - 0.10
        and any(tok in _clean(e.text) for tok in _STEP1_TOOLBAR_TOKENS)
    ]
    if not toolbar_els:
        return None
    top_y = max(e.box[1] + e.box[3] for e in toolbar_els)
    band_h = bot_y - top_y
    if band_h < 0.10:
        return None

    plan_el = next(
        (e for e in toolbar_els if any(tok in _clean(e.text) for tok in ("プラン", "フラン"))),
        None,
    )
    ichiran_el = next((e for e in toolbar_els if "一覧" in _clean(e.text)), None)
    ikusei_el = next((e for e in action_els if "育成情報" in _clean(e.text)), None)
    next_el = next((e for e in action_els if _clean(e.text) == "次へ"), None)
    detail_el = next((e for e in action_els if "編成詳細" in _clean(e.text)), None)

    ref_left = (
        ichiran_el.box[0] + 0.5 * ichiran_el.box[2]
        if ichiran_el is not None
        else (
            ikusei_el.box[0] + 0.35 * ikusei_el.box[2]
            if ikusei_el is not None
            else None
        )
    )
    ref_right = (
        plan_el.centre[0]
        if plan_el is not None
        else (
            next_el.centre[0]
            if next_el is not None
            else (
                0.5 * (ikusei_el.centre[0] + detail_el.centre[0])
                if ikusei_el is not None and detail_el is not None
                else None
            )
        )
    )
    strip_tiles = [
        e for e in v.elements
        if e.kind == "tile"
        and top_y - 0.02 <= e.box[1]
        and e.box[1] + e.box[3] <= bot_y + 0.02
        and e.box[2] >= 0.15
        and e.box[3] >= 0.08
        and (ref_left is None or e.box[0] >= ref_left)
        and (ref_right is None or e.centre[0] < ref_right)
    ]
    selected_tile: El | None = None
    if len(strip_tiles) == 1:
        selected_tile = strip_tiles[0]
    elif len(strip_tiles) > 1:
        ordered = sorted(strip_tiles, key=lambda e: e.box[2] * e.box[3], reverse=True)
        if ordered[0].box[2] * ordered[0].box[3] >= 1.25 * (ordered[1].box[2] * ordered[1].box[3]):
            selected_tile = ordered[0]

    candidates: list[tuple[float, float]] = []
    if selected_tile is not None:
        tx, ty, tw, th = selected_tile.box
        tile_y = ty + 0.45 * th
        tile_x = (tx - 0.35 * tw) if prev else (tx + tw + 0.35 * tw)
        candidates.append((tile_x, tile_y))

    ocr_y = top_y + 0.45 * band_h
    if prev:
        if ichiran_el is not None:
            candidates.append((ichiran_el.box[0] + 0.75 * ichiran_el.box[2], ocr_y))
        if ikusei_el is not None:
            candidates.append((ikusei_el.box[0] + 0.35 * ikusei_el.box[2], ocr_y))
    else:
        if plan_el is not None:
            candidates.append((plan_el.centre[0], ocr_y))
        if next_el is not None:
            candidates.append((next_el.centre[0], ocr_y))
        if ikusei_el is not None and detail_el is not None:
            candidates.append((0.5 * (ikusei_el.centre[0] + detail_el.centre[0]), ocr_y))

    for x, y in candidates:
        if 0.06 < x < 0.94 and top_y < y < bot_y:
            return (round(x, 4), round(y, 4))
    return None


def _preset_swipe(v: View, is_mem: bool, *, prev: bool) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """A drag across the formation's slot grid (found from the preset counter, リセット and おまかせ) that
    switches the saved preset: right to left for the next one, left to right for the previous."""
    from gk.agent import slot20

    grid = slot20.setup_slot_grid(_view_to_scene(v), is_mem)
    if grid is None:
        return None
    x0, _, _, _ = grid.cells[0]
    x1 = grid.cells[-1][2]
    y = grid.centre(0)[1]
    a, b = x0 + 0.15 * (x1 - x0), x1 - 0.15 * (x1 - x0)
    return ((a, y), (b, y)) if prev else ((b, y), (a, y))


def _view_to_scene(v: View) -> dict:
    return {"ts": v.ts, "elements": [{"kind": e.kind, "box": list(e.box), "text": e.text, "state": e.state}
                                     for e in v.elements]}


def _extract_setup_preset_index(v: View) -> str | None:
    """Extract the `N/20` saved-preset counter on `step2_support` / `step3_memory`.

    Restricted to the left-middle band (`x <= 0.45`, `0.40 <= y <= 0.72`) so top-right
    `親愛度 33/37` counters (`x > 0.75`, `y < 0.30`) are never mistaken for a preset index.
    """
    for e in v.elements:
        if e.kind not in ("button", "text", "icon"):
            continue
        cx, cy = e.centre
        if cx > 0.45 or not (0.40 <= cy <= 0.72):
            continue
        m = _SETUP_PRESET_INDEX_RE.search(_clean(e.text))
        if not m:
            continue
        cur, total = int(m.group(1)), int(m.group(2))
        if 1 <= cur <= total <= 50 and total >= 2:
            return f"{cur}/{total}"
    return None


def _parse_preset_ratio(preset_index: str | None) -> tuple[int, int] | None:
    if not preset_index or "/" not in preset_index:
        return None
    try:
        cur_s, total_s = preset_index.split("/", 1)
        cur, total = int(cur_s), int(total_s)
        if 1 <= cur <= total and total >= 2:
            return cur, total
    except ValueError:
        return None
    return None


def _norm_challenge_item_name(text: str) -> str:
    cleaned = _clean(text).replace("（", "(").replace("）", ")")
    return re.sub(r"\s+", "", cleaned)


# POLICY[DESKTOP-02] Challenge selection uses plan and stat priorities.
def _recommended_challenge_p_items(st: ProduceState) -> list[str]:
    if st.idol:
        recs = produce_master.recommend_challenge_p_items(st.idol)
        if recs:
            return recs
    primary_stat = max(("vo", "da", "vi"), key=lambda k: float(st.stat_weights.get(k, 1.0)))
    return produce_master.recommend_challenge_p_items(
        "",
        plan=st.plan or "センス",
        specialty=st.specialty,
        family=st.family,
        primary_stat=primary_stat,
    )


def _score_setup_slot_card(e: El, nearby_texts: Sequence[str], *, target_plan: str) -> tuple[float, float, float]:
    """Score a candidate support card / memory in `support_picker` or `memory_picker`."""
    combined = " ".join([_clean(e.text), *(_clean(t) for t in nearby_texts)])
    score = 5.0 if e.kind in ("button", "tile") else 0.0
    if target_plan:
        if target_plan in combined:
            score += 50.0
        for other_plan in PLANS:
            if other_plan != target_plan and other_plan in combined:
                score -= 200.0
    if "プラン適正" in combined or "プ適正" in combined:
        score += 20.0
    if "SSR" in combined.upper():
        score += 40.0
    elif "SR" in combined.upper():
        score += 20.0
    elif re.search(r"(?<![A-Z])R(?![A-Z])", combined.upper()):
        score += 5.0
    if m_lv := _SETUP_CARD_LV_RE.search(combined):
        score += min(100, int(m_lv.group(1))) * 0.5
    if m_rank := _SETUP_MEMORY_RANK_RE.search(combined.upper()):
        score += _MEMORY_RANK_SCORES.get(m_rank.group(1).upper(), 0.0)
    return (score, -round(e.centre[1], 2), -round(e.centre[0], 2))


def _base_card_name(name: str | None) -> str:
    """Strip trailing upgrade `+`/`＋` markers for tile-vs-preview card matching."""
    return (name or "").strip().rstrip("+＋").strip()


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
                        score=(float(e["score"]) if e.get("score") is not None else None),
                        ref=(dict(e["ref"]) if isinstance(e.get("ref"), Mapping) else None),
                    ))
                else:
                    els.append(El("text", (0.1, 0.1 + 0.04 * idx, 0.3, 0.04), str(e)))
            raw_size = scene.get("size")
            size = (
                (int(raw_size[0]), int(raw_size[1]))
                if isinstance(raw_size, (list, tuple)) and len(raw_size) == 2
                else None
            )
            return View(els, float(scene.get("ts") or 0.0), size=size)
        els = []
        y = 0.05
        if isinstance(scene.get("title"), str) and scene["title"].strip():
            els.append(El("text", (0.05, 0.02, 0.35, 0.04), scene["title"].strip()))
        if isinstance(scene.get("dialog"), str) and scene["dialog"].strip():
            els.append(El("dialog", (0.1, 0.25, 0.8, 0.06), scene["dialog"].strip()))
        for txt in scene.get("texts") or ():
            els.append(El("text", (0.1, y, 0.6, 0.04), str(txt)))
            y = min(0.92, y + 0.05)
        raw_size = scene.get("size")
        size = (
            (int(raw_size[0]), int(raw_size[1]))
            if isinstance(raw_size, (list, tuple)) and len(raw_size) == 2
            else None
        )
        return View(els, float(scene.get("ts") or 0.0), size=size)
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
                    (float(entry["score"]) if entry.get("score") is not None else None),
                    (dict(entry["ref"]) if isinstance(entry.get("ref"), Mapping) else None),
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
    """Find an element whose normalized text equals or contains one of `words` (no loose SequenceMatcher)."""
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


def _all_texts(v: View) -> list[str]:
    return [_clean(e.text) for e in v.elements if _clean(e.text)]


def _el_from_target(v: View, raw: Mapping[str, Any] | None) -> El | None:
    """Resolve a Rust `UiTarget` dict back to its original `El` in `v` (preserving float64 geometry)."""
    if raw is None:
        return None
    idx = raw.get("index")
    if isinstance(idx, int) and 0 <= idx < len(v.elements):
        return v.elements[idx]
    bx = raw.get("box_xywh") or (0.1, 0.1, 0.3, 0.04)
    return El(
        kind=str(raw.get("kind") or "text"),
        box=(float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3])),
        text=str(raw.get("text") or ""),
        state=str(raw.get("state") or ""),
    )


def _find_consult_exit(
    v: View,
    words: Sequence[str] = ("相談を終了", "相談終了", "終了", "戻る"),
) -> El | None:
    """Find the active consult/特別指導 exit button via Rust `gk-produce::screen::find_consult_exit`."""
    view = _as_view(v)
    raw = _rust.load().find_consult_exit(view, list(words))
    return _el_from_target(view, raw)


def _find_picker_skip(v: View, *, extra: Sequence[str] = ()) -> El | None:
    """Find a bottom-row skip/decline button on a card/drink picker via Rust `gk-produce::screen`."""
    view = _as_view(v)
    if extra and any(_clean(w) == "破棄" for w in extra):
        raw = _rust.load().parse_drink_offers(view, drink_names=[])
    else:
        raw = _rust.load().parse_card_offers(view, card_names=[])
    return _el_from_target(view, raw.get("skip_el"))


# POLICY[DESKTOP-03] Unidentified drinks use text priority and held-slot tie breaks.
def _score_overflow_row_text(text: str) -> float:
    """Heuristic priority score for a `Pドリンク所持上限` row's effect description (Rust `gk-produce`)."""
    return float(_rust.load().score_overflow_row_text(str(text or "")))


# ───────────────────────────── screen classifier (Rust `gk-produce::screen`) ─────────────────────────────

@dataclass(frozen=True)
class ScreenInfo:
    """Structured screen classification with guardrail report and matched cues."""
    kind: str
    danger: DangerReport
    cues: tuple[str, ...] = ()
    summary: str = ""
    setup_step: str | None = None
    modal_title: str | None = None
    acquired_item: str | None = None
    acquired_card: str | None = None
    supply_gift_target: El | None = None
    is_produce_complete: bool = False
    is_generated_memory_detail: bool = False
    is_memory_photo_select: bool = False
    lesson_clear_target: float | None = None
    lesson_perfect_target: float | None = None
    battle_turns_left: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "dangerous": self.danger.dangerous,
            "in_consult_shop": self.danger.in_consult_shop,
            "danger": self.danger.to_dict(),
            "cues": list(self.cues),
            "summary": self.summary,
        }


# Tap-planner allowlists & label tables used by `scout_scene` / `produce_play` (not classifiers).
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
    "スキップ確認",
    "再挑戦確認",
    "ターン終了",
    "夕ーン終了",
    "フォロー確認",
)

_TURN_END_MODAL_TITLES: frozenset[str] = frozenset({"ターン終了", "夕ーン終了"})
_RETRY_CONFIRM_MODAL_TITLE = "再挑戦確認"
_MEMORY_PHOTO_SAVE_MODAL_TITLE = "メモリーフォト保存確認"
_FOLLOW_CONFIRM_MODAL_TITLE = "フォロー確認"
_FULL_HP_RECOVERY_MODAL_TITLE = "体力最大回復確認"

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
        "フォロー",
        "フォロ-",
        "フォロー中",
        "フォロワー",
        "ゲスト",
        "プラン適正",
        "プ適正",
        "Lv",
        "LV",
        "獲得",
        "★",
    )
)

_RENTAL_PICKER_BAD_SUBSTRINGS: tuple[str, ...] = (
    "リセット",
    "おまかせ",
    "絞り込",
    "リスト更新",
    "フォロー",
    "フォロ-",
    "フォロワー",
    "ゲスト",
    "プラン適正",
    "プ適正",
    "プ正",
    "プラン正",
    "プラン適",
    "プラ適正",
    "プン適正",
    "適正",
    "✔",
    "✓",
    "編成詳細",
    "スキルカード",
    "スカード",
    "スド",
    "上昇",
    "確率",
    "強化",
    "重複不可",
    "パラメータ",
    "除外に移動",
    "レッスン中",
    "レスン中",
)
_RENTAL_PAGE_RE = re.compile(r"^\d+/\d+$")
_RENTAL_PLV_RE = re.compile(r"PLV\s*\d+", re.IGNORECASE)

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

_SUPPLY_GIFT_CUES: frozenset[str] = frozenset({"活動支給", "差し入れ"})
SUPPLY_GIFT_MAX_STREAK: int = 12
_BATTERY_PCT_RE = re.compile(r"^\d{1,3}%$")
_CLOCK_OR_TIMER_RE = re.compile(r"^(?:\d{1,2}:\d{2}(?::\d{2})?|\d+(?:\.\d+)?s)$", re.IGNORECASE)
_RESULT_PROGRESS_IGNORE: frozenset[str] = frozenset({
    "TAP",
    "TAPで次へ",
    "タップで次へ",
    "タップして次へ",
    "TAPTONEXT",
    "次へ",
    "次",
    "SKIP",
    "早送り",
    "MENU",
})


def _result_advance_progress_tag(v: View) -> str:
    """Build a normalized screen-content fingerprint for post-result `TAPで次へ` / `次へ` screens.

    Distinguishes sequential post-produce result cards (fan gain, score breakdown, idol rank,
    achievements, rewards) that share the same advance button position, while keeping identical
    stuck frames stable (ignoring clock/timer strings, battery %, and bare advance labels).
    """
    tokens: set[str] = set()
    for e in v.elements:
        if e.kind not in ("text", "button", "tile"):
            continue
        ct = _clean(e.text)
        if not ct:
            continue
        compact = re.sub(r"\s+", "", ct)
        upper = compact.upper()
        if upper in _RESULT_PROGRESS_IGNORE:
            continue
        if _BATTERY_PCT_RE.match(compact) or _CLOCK_OR_TIMER_RE.match(compact):
            continue
        tokens.add(compact)
    return "|".join(sorted(tokens))[:240] if tokens else "empty"


def _event_dialogue_progress_tag(v: View) -> str:
    """Build a dialogue-line fingerprint (speaker + dialogue text, excluding bottom/top controls)."""
    parts: list[str] = []
    for e in v.elements:
        _, cy = e.centre
        if not (0.65 <= cy <= 0.88):
            continue
        ct = _clean(e.text)
        if ct:
            parts.append(ct)
    return "|".join(parts)[:120]


def _supply_gift_progress_tag(v: View) -> str:
    """Build a noise-resistant progress fingerprint for sequential `活動支給` / `差し入れ` gifts.

    Captures top-center HUD stamina/P-point counters (`0.35 <= cx <= 0.68`, `0.02 <= cy <= 0.18`),
    main-body reward banners (`0.18 < cy < 0.88`), and bottom-left P-drink tiles
    (`cx < 0.45`, `cy >= 0.88`), while ignoring noisy chrome (`審査基準`, `menu`, `+`, battery `%`).
    """
    tokens: set[str] = set()
    for e in v.elements:
        ct = _clean(e.text)
        if not ct:
            continue
        cx, cy = e.centre
        if e.kind in ("text", "button") and 0.35 <= cx <= 0.68 and 0.02 <= cy <= 0.18:
            if not _BATTERY_PCT_RE.match(ct):
                tokens.add(ct)
        elif e.kind in ("text", "button", "tile") and 0.18 < cy < 0.88:
            tokens.add(ct)
        elif e.kind == "tile" and cx < 0.45 and cy >= 0.88:
            tokens.add(ct)
    return "|".join(sorted(tokens)) if tokens else "idle"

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


def _find_tap_to_start_el(v: View) -> El | None:
    """Return a `TAP TO START` element (button or text) on the Victory Live MV pre-start screen."""
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        ct = _clean(e.text).upper()
        if "TAPTOSTART" in ct or "TAPT0START" in ct:
            return e
    return None


def _is_result_generate_label(label: str) -> bool:
    return _clean(label) in ("生成", "生成する")


def _memory_generate_tap_points(el: El) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return `(primary_point, retry_point)` for the circular `生成` button on the `MEMORY` screen.

    The circular `生成` button spans `y_norm ~ [0.697, 0.827]` with center `~0.762`, which sits
    dead-center inside ColorOS's `homegesture_displayid_0` touch dead band `[0.748, 0.778]`
    (`y in [718, 747]` on 540x960). When the center falls inside `COLOROS_HOMEGESTURE_DEAD_BAND_Y`,
    aim at the upper interior (`y + 0.25*h`, ~0.729) first and alternate to the lower interior
    (`y + 0.75*h`, ~0.795) on retry so both points stay well inside the circle and clear the dead band.
    """
    _, y, _, h = el.box
    cx, cy = el.centre
    cx_r = round(float(cx), 5)
    cy_r = round(float(cy), 5)
    dead_lo, dead_hi = COLOROS_HOMEGESTURE_DEAD_BAND_Y
    if dead_lo <= cy <= dead_hi:
        if h >= 0.08:
            y_upper = round(min(y + 0.25 * h, dead_lo - 0.012), 5)
            y_lower = round(max(y + 0.75 * h, dead_hi + 0.012), 5)
            # Keep both points safely inside the circular button bounds.
            y_upper = round(max(y_upper, y + 0.12 * h), 5)
            y_lower = round(min(y_lower, y + 0.88 * h), 5)
        else:
            # OCR matched only the tight `生成` text glyph inside the circular button (~±0.065 radius).
            y_upper = round(min(cy - 0.033, dead_lo - 0.012), 5)
            y_lower = round(max(cy + 0.033, dead_hi + 0.012), 5)
        return (cx_r, y_upper), (cx_r, y_lower)
    retry_y = round(y + 0.25 * h, 5) if h >= 0.08 else cy_r
    return (cx_r, cy_r), (cx_r, retry_y)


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


_PITEM_REVEAL_BOTTOM_ACTION_TOKENS = (
    "キャンセル", "チェンジ", "強化", "削除", "獲得", "受け取", "カスタマイズ", "終了",
)
_PITEM_REVEAL_SCHEDULE_DISQUALIFIERS = ("行動を選択", "おすすめ", "早送り")
_STANDALONE_SCHEDULE_TILE_LABELS = frozenset(
    ("おでかけ", "お出かけ", "相談", "授業", "休む", "特別指導", "活動支給", "中間試験", "最終試験")
)


def _find_pitem_reveal_banners(v: View) -> list[tuple[El, str]]:
    """Return `(element, canonical_item_name)` for wide mid-lower primary P-item reveal banners."""
    hits: list[tuple[El, str]] = []
    for e in v.elements:
        if (
            e.kind == "button"
            and e.state == "primary"
            and 0.50 <= e.centre[1] <= 0.80
            and e.box[2] >= 0.40
        ):
            item = resolve.rules_canonical("item", _clean(e.text))
            if item:
                hits.append((e, item))
    return hits


def _has_bottom_picker_action_button(v: View) -> bool:
    """True when a bottom picker/confirm action button (`y >= 0.78`) is present."""
    return any(
        e.kind == "button"
        and e.centre[1] >= 0.78
        and any(tok in _clean(e.text) for tok in _PITEM_REVEAL_BOTTOM_ACTION_TOKENS)
        for e in v.elements
    )


def _is_shadowed_week_schedule_pitem_popup(v: View) -> str | None:
    """Return canonical P-item name when a P-item reveal popup was shadowed as `week_schedule`.

    A P-item whose canonical name contains a schedule keyword (e.g. `お嬢様おでかけセット`
    containing `おでかけ`) causes Rust `inspect_produce_screen` to treat its wide primary banner
    as a `week_schedule` tile, suppressing `pitem_popup` detection. Strictly fail-closed:
    requires a unique wide mid-lower primary canonical P-item banner, description text below the
    banner, zero tiles, zero bottom picker/confirm buttons, zero schedule prompts, and zero other
    buttons or standalone/merged schedule-option text in the lower half (`y >= 0.55`).
    """
    if v.dialog is not None or any(e.kind == "tile" for e in v.elements):
        return None
    if _has_bottom_picker_action_button(v):
        return None
    banners = _find_pitem_reveal_banners(v)
    if len(banners) != 1:
        return None
    banner_el, pitem_name = banners[0]
    if any(
        tok in _clean(e.text)
        for e in v.elements
        for tok in _PITEM_REVEAL_SCHEDULE_DISQUALIFIERS
    ):
        return None
    if any(
        e is not banner_el and e.kind == "button" and e.centre[1] >= 0.55
        for e in v.elements
    ):
        return None
    bx, by, bw, bh = banner_el.box
    banner_bottom = by + bh
    has_description_below = any(
        e is not banner_el
        and e.kind == "text"
        and len(_clean(e.text)) >= 4
        and banner_bottom - 0.01 <= e.centre[1] <= 0.92
        and e.box[0] >= bx - 0.05
        and e.box[0] + e.box[2] <= bx + bw + 0.05
        for e in v.elements
    )
    if not has_description_below:
        return None
    if any(
        e is not banner_el
        and e.centre[1] >= 0.55
        and (_clean(e.text) in _STANDALONE_SCHEDULE_TILE_LABELS or _is_merged_schedule_text(e.text))
        for e in v.elements
    ):
        return None
    return pitem_name


def inspect_produce_screen(
    scene: Any,
    *,
    guard: ProduceGuard | None = None,
    post_produce: bool = False,
    in_consult: bool = False,
) -> ScreenInfo:
    """Classify a produce screen from `Scene` / `View` OCR via Rust `gk-produce::screen`."""
    _ = guard  # `gk_produce::inspect_produce_screen` invokes `classify_danger` directly in Rust.
    v = _as_view(scene)
    from gk.agent import slot20
    v_guard = slot20.sanitize_challenge_badge_view(v)
    raw = _rust.load().inspect_produce_screen(
        v_guard,
        lib=_rust.library(),
        post_produce=bool(post_produce),
        in_consult=bool(in_consult),
    )
    danger = _report_from_rust(raw["danger"])
    kind = str(raw["kind"])
    cues = tuple(str(c) for c in (raw.get("cues") or ()))
    summary = str(raw.get("summary") or "")
    if kind in ("scenario_select", "unknown") and not danger.dangerous:
        joined = " ".join(_clean(e.text) for e in v.elements if _clean(e.text))
        joined_upper = joined.upper()
        has_top_left_produce_header = any(
            _clean(e.text) == "プロデュース" and e.box[1] < 0.15 and e.centre[1] < 0.15 and e.centre[0] < 0.45
            for e in v.elements
        )
        has_scenario_chrome = any(
            tok in joined_upper
            for tok in (
                "遊び方", "イベントモード", "シナリオ選択", "難易度選択",
                "プロデュース開始", "プロデュース再開", "サポートカード編成",
                "メモリー編成", "フレンド選択", "レジェンド", "LEGEND",
            )
        )
        has_home_produce_btn = any(
            e.kind in ("button", "text")
            and e.centre[1] >= 0.65
            and (_clean(e.text) == "プロデュース" or re.fullmatch(r"プロデュース中(?:\d+週目)?", _clean(e.text)))
            for e in v.elements
        )
        home_markers = sum(
            any(w in _clean(e.text) for e in v.elements)
            for w in ("プレゼント", "ミッション", "活動費", "お仕事", "ショップ", "コンテスト", "ホーム")
        )
        has_real_scenario_ui = has_top_left_produce_header or any(
            tok in joined_upper
            for tok in (
                "遊び方", "イベントモード", "シナリオ選択", "難易度選択",
                "プロデュース開始", "プロデュース再開", "サポートカード編成",
                "メモリー編成", "フレンド選択", "プロデュース設定",
            )
        )
        if not has_top_left_produce_header and not has_scenario_chrome and has_home_produce_btn and home_markers >= 3:
            kind = "lobby"
            cues = ("プロデュース",)
            summary = "home / produce lobby"
        elif kind == "scenario_select" and not has_real_scenario_ui:
            cleaned_texts = [_clean(e.text) for e in v.elements]
            if any(re.search(r"(?:Vo|Da|Vi)\.?が\d+上昇した", ct) for ct in cleaned_texts):
                kind = "popup_reward"
                cues = ("stat_gain",)
                summary = "reward popup (stat_gain)"
            elif any(re.search(r"/\d{4}", ct) or "UP!" in ct.upper() for ct in cleaned_texts):
                kind = "unknown"
                cues = ("in_produce_transition",)
                summary = "transient stat gauge transition"
    if not danger.dangerous and _has_system_interrupt_text(v) and (kind == "event_choice" or v.dialog is not None):
        if kind != "unknown" or not any(c in cues for c in ("日付変更", "データ更新")):
            kind = "unknown"
            cues = ("system_interrupt",)
            summary = "system interruption modal"
    if (
        not danger.dangerous
        and kind == "consult"
        and _is_dimmed_consult_announcement_backdrop(v)
        and not _is_blocked_reward_view(v)
    ):
        kind = "popup_reward"
        cue = next(
            (
                marker
                for t in _announcement_texts(v)
                for marker in (
                    "を強化しました",
                    "が強化されました",
                    "を削除しました",
                    "が削除されました",
                    "を獲得しました",
                    "にチェンジしました",
                    "にチエンジしました",
                )
                if marker in t
            ),
            "popup_reward",
        )
        cues = (cue,)
        summary = f"reward popup ({cue})"
    if not danger.dangerous and _find_another_ver_decline_button(v) is not None:
        kind = "setup_wizard"
        cues = ("プロデュースアイドル変更", "another_ver_modal")
        summary = "setup wizard (another_ver_modal)"
    elif (
        not danger.dangerous
        and kind == "setup_wizard"
        and len(cues) > 1
        and cues[1] == "rental_picker"
        and v.dialog is None
        and any("所持メモリ" in _clean(e.text) for e in v.elements)
        and not any("フォロー" in _clean(e.text) for e in v.elements)
    ):
        cues = ("所持メモリー", "memory_picker")
        summary = "setup wizard (memory_picker)"
    acquired_item = raw.get("acquired_item")
    acquired_card = raw.get("acquired_card")
    modal_title = raw.get("modal_title")
    if (
        not danger.dangerous
        and kind == "week_schedule"
        and (shadowed_pitem := _is_shadowed_week_schedule_pitem_popup(v)) is not None
    ):
        kind = "popup_reward"
        cues = ("pitem_popup",)
        summary = "reward popup (pitem_popup)"
        acquired_item = shadowed_pitem
    elif (
        not danger.dangerous
        and kind == "card_pick"
        and cues == ("スキルカードチェンジ",)
        and v.dialog is None
        and not _has_bottom_picker_action_button(v)
        and not any(
            "スキルカードチェンジ" in _clean(e.text) and "スキルカードチェンジ時" not in _clean(e.text)
            for e in v.elements
        )
    ):
        tiles = [e for e in v.elements if e.kind == "tile"]
        if not tiles:
            pitem_hits = [item for _, item in _find_pitem_reveal_banners(v)]
            if len(pitem_hits) == 1:
                kind = "popup_reward"
                cues = ("pitem_popup",)
                summary = "reward popup (pitem_popup)"
                acquired_item = pitem_hits[0]
            elif any("終了時" in _clean(e.text) or "発動" in _clean(e.text) for e in v.elements):
                kind = "popup_reward"
                cues = ("pitem_popup",)
                summary = "reward popup (pitem_popup)"
        elif len(tiles) == 1 and tiles[0].tile_class == "card":
            tile_card = resolve.rules_canonical("card", _clean(tiles[0].text))
            if tile_card and any(
                e.kind in ("text", "button")
                and e.state != "dim"
                and resolve.rules_canonical("card", _clean(e.text)) == tile_card
                for e in v.elements
            ):
                kind = "unknown"
                cues = ()
                summary = "unknown"
    if (
        not danger.dangerous
        and kind == "event_choice"
        and cues == ("event_choice",)
        and v.dialog is None
    ):
        joined = "".join(_clean(e.text) for e in v.elements if _clean(e.text))
        ev_screen = parse_event_screen(v)
        if (
            not ev_screen.choices
            and ev_screen.skip_el is None
            and ev_screen.fast_forward_el is None
            and ev_screen.advance_el is None
            and "選択肢" not in joined
        ):
            if not _EVENT_SIGNED_DELTA_RE.search(joined):
                kind = "unknown"
                cues = ("in_produce_transition",)
                summary = "transient dimmed dialogue speaker"
            elif (
                not any(e.state == "primary" for e in v.all("button"))
                and any(
                    _is_support_ability_toast_text(_clean(e.text))
                    for e in v.elements
                    if e.kind in ("button", "text")
                )
            ):
                kind = "unknown"
                cues = ("in_produce_transition",)
                summary = "transient support ability toast"
    if (
        not danger.dangerous
        and kind == "event_choice"
        and v.dialog is None
        and danger.in_consult_shop
        and _consult_card_receipt_layout(v) is not None
    ):
        kind = "consult"
        cues = ("相談", "card_receipt")
        summary = "相談 (card receipt overlay)"
    elif (
        not danger.dangerous
        and kind in ("unknown", "event_choice")
        and v.dialog is None
        and not danger.in_consult_shop
        and (unlabeled_receipt := _unlabeled_card_receipt_layout(v)) is not None
    ):
        _, acquired_card = unlabeled_receipt
        kind = "popup_reward"
        cues = ("card_popup",)
        summary = f"reward popup (card_popup: {acquired_card})"
    if not danger.dangerous and kind != "lesson_or_exam":
        from gk.agent import battle_targets, pile_scan

        if battle_targets.is_battle_pile_picker(v):
            kind = "lesson_or_exam"
            cues = ("pile_picker",)
            summary = "battle pile picker modal"
        elif (inv_overlay := pile_scan.owned_inventory_overlay_close(v)) is not None:
            inv_title, _ = inv_overlay
            kind = "setup_modal"
            cues = (inv_title, "owned_inventory_overlay")
            summary = f"owned inventory overlay ({inv_title})"
            modal_title = inv_title
    return ScreenInfo(
        kind=kind,
        danger=danger,
        cues=cues,
        summary=summary,
        setup_step=(
            cues[1]
            if kind == "setup_wizard" and len(cues) > 1 and cues[1] in ("another_ver_modal", "memory_picker")
            else raw.get("setup_step")
        ),
        modal_title=modal_title,
        acquired_item=acquired_item,
        acquired_card=acquired_card,
        supply_gift_target=_el_from_target(v, raw.get("supply_gift_target")),
        is_produce_complete=bool(raw.get("is_produce_complete", False)),
        is_generated_memory_detail=bool(raw.get("is_generated_memory_detail", False)),
        is_memory_photo_select=bool(raw.get("is_memory_photo_select", False)),
        lesson_clear_target=(
            float(raw["lesson_clear_target"]) if raw.get("lesson_clear_target") is not None else None
        ),
        lesson_perfect_target=(
            float(raw["lesson_perfect_target"]) if raw.get("lesson_perfect_target") is not None else None
        ),
        battle_turns_left=(
            int(raw["battle_turns_left"]) if raw.get("battle_turns_left") is not None else None
        ),
    )


def classify_produce_screen(
    scene: Any,
    *,
    guard: ProduceGuard | None = None,
    post_produce: bool = False,
) -> str:
    """Return the canonical produce screen label for `scene` (one of `SCREEN_TYPES`)."""
    return inspect_produce_screen(scene, guard=guard, post_produce=post_produce).kind


# ───────────────────────────── weekly schedule parser (Rust `gk-produce::screen`) ─────────────────────────────

@dataclass
class WeekOption:
    """One actionable weekly schedule option with tap target coordinates."""
    kind: str  # lesson, oikomi, rest, consult, special_guidance, allowance, outing, class, exam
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
    has_merged_option: bool = False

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
            verified = growth.validated(state.growth_reading, state.idol)
            if state.difficulty == "legend" and verified:
                # The screen shows final totals. Rust uses these instead of its base-rate fallback.
                status["growth_pct"] = verified["growth_pct"]
            status["rests_left"] = state.rests_left()
            if state.difficulty == "legend" and (bonus := state.lesson_limit_up()):
                status["lesson_limit_up"] = float(bonus)
            status["drinks"] = list(state.drinks)
            status["deck"] = list(state.deck)
        else:
            status["difficulty"] = DEFAULT_DIFFICULTY
        return status

    def to_pick_options(self) -> list[dict[str, Any]]:
        return [o.to_pick_dict() for o in self.options if o.kind != "exam"]

    def exam_option(self) -> WeekOption | None:
        return next((o for o in self.options if o.kind == "exam"), None)


def _week_option_from_rust(v: View, raw: Mapping[str, Any]) -> WeekOption | None:
    idx = raw.get("element_index")
    if not isinstance(idx, int) or not 0 <= idx < len(v.elements):
        return None
    el = v.elements[idx]
    box = el.box
    point = el.centre
    return WeekOption(
        kind=str(raw["kind"]),
        stat=raw.get("stat"),
        sp=bool(raw.get("sp", False)),
        label=str(raw.get("label") or ""),
        box=box,
        point=point,
        el=el,
        stamina_cost=int(raw["stamina_cost"]) if raw.get("stamina_cost") is not None else None,
        expected_gain=float(raw["expected_gain"]) if raw.get("expected_gain") is not None else None,
    )


_HUD_STAMINA_PP_RE = re.compile(r"\s*[^\d\s/]{0,2}\s*(\d{1,3}/\d{1,3})\s+(\d{1,4})\s*")
_HUD_STAMINA_SLASH_FIX_RE = re.compile(r"\s*[^\d\s/]{0,2}\s*(\d{1,2})[17Il|](\d{2})\s*")


def _split_hud_stamina_pp(v: View) -> View:
    """Split merged `'45/45 370'` or slash-misread `'33745'`/`'❤37145'` top-HUD stamina elements.

    Appending after `v.elements` preserves every original element index (`0..len(v.elements)-1`)
    so Rust `UiTarget.element_index` lookups against `v` remain exact.
    """
    extra: list[El] = []
    has_slash_stamina = any("/" in _clean(o.text) and o.box[1] < 0.07 for o in v.elements)
    for e in v.elements:
        if e.box[1] >= 0.14 or not (0.20 <= e.centre[0] <= 0.80):
            continue
        txt = unicodedata.normalize("NFKC", e.text or "")
        m = _HUD_STAMINA_PP_RE.fullmatch(txt)
        if m:
            x, y, w, h = e.box
            stamina_txt, pp_txt = m.group(1), m.group(2)
            cx_w = max(w * 0.30, 0.10)
            cx_x = e.centre[0] - cx_w / 2.0
            extra.append(El("text", (cx_x, y, cx_w, max(h * 0.42, 0.02)), stamina_txt))
            extra.append(El("text", (cx_x, y + max(h * 0.50, 0.03), cx_w, max(h * 0.45, 0.02)), pp_txt))
            continue
        if (not has_slash_stamina and 0.36 <= e.box[0] <= 0.56 and e.box[1] < 0.065
                and e.box[1] + e.box[3] <= 0.085 and (sm := _HUD_STAMINA_SLASH_FIX_RE.fullmatch(txt))):
            cur, cap = int(sm.group(1)), int(sm.group(2))
            if 30 <= cap <= 85 and 0 <= cur <= cap:
                extra.append(El("text", e.box, f"{cur}/{cap}"))
    return View([*v.elements, *extra], v.ts) if extra else v


_HUD_STAT_RING_RE = re.compile(r"^(?:(\d{1,4})\s*)?(/\d{3,4})$")


def _split_hud_stat_ring_denoms(v: View) -> View:
    """Split `/cap` icon detections on stat rings into text elements so Rust parses standalone stat numbers."""
    out: list[El] = []
    changed = False
    for e in v.elements:
        if (e.kind == "icon" and 0.15 <= e.box[0] <= 0.78 and 0.15 <= e.box[1] <= 0.65
                and e.box[2] >= 0.08 and e.box[3] >= 0.06):
            txt = unicodedata.normalize("NFKC", e.text or "").replace(",", "").strip()
            if m := _HUD_STAT_RING_RE.fullmatch(txt):
                x, y, w, h = e.box
                bottom = y + h
                if m.group(1):
                    out.append(El("text", (x + w * 0.15, bottom - 0.056, w * 0.70, 0.028), m.group(1)))
                out.append(El("text", (x + 0.02, bottom - 0.028, max(0.08, w - 0.02), 0.026), m.group(2)))
                changed = True
                continue
        out.append(e)
    return View(out, v.ts) if changed else v


_HUD_STAT_CAP_RE = re.compile(r"^(?:(\d{1,4})\s*)?/(\d{3,4})$")
_HUD_STAT_EXACT_LABELS: tuple[frozenset[str], ...] = (
    frozenset({"VO", "ボーカル"}),
    frozenset({"DA", "ダンス"}),
    frozenset({"VI", "ビジュアル"}),
)
_HUD_STAT_INLINE_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("VO", "ボーカル"),
    ("DA", "ダンス"),
    ("VI", "ビジュアル"),
)


def _hud_stat_axis_anchors(v: View) -> list[tuple[float, float] | None]:
    """Derive `[vo, da, vi]` (cx, cy) column anchors from detected `%`, `/cap`, or label elements."""
    from gk.agent import ocr_norm

    # 1. Three evenly-spaced growth-rate `%` anchors on a common horizontal band.
    pct_els = sorted(
        (
            e for e in v.elements
            if e.kind in ("text", "button", "icon")
            and ocr_norm.parse_pct_with_icon(e.text) is not None
        ),
        key=lambda e: e.centre[0],
    )
    if len(pct_els) == 3:
        xs = [e.centre[0] for e in pct_els]
        ys = [e.centre[1] for e in pct_els]
        g01, g12 = xs[1] - xs[0], xs[2] - xs[1]
        if (
            g01 >= 0.10
            and g12 >= 0.10
            and abs(g01 - g12) <= 0.35 * max(g01, g12)
            and max(ys) - min(ys) <= 0.08
        ):
            return [(e.centre[0], e.centre[1]) for e in pct_els]

    # 2. Three evenly-spaced `/cap` anchors on a common horizontal band.
    cap_pts: list[tuple[float, float]] = []
    for e in v.elements:
        txt = unicodedata.normalize("NFKC", e.text or "").replace(",", "").strip()
        compact = re.sub(r"\s+", "", txt)
        m = _HUD_STAT_CAP_RE.fullmatch(compact)
        if m and 1000 <= int(m.group(2)) <= 3500:
            cap_pts.append(e.centre)
        elif _clean(e.text) in ("/3000", "13000", "/1500", "/1800"):
            cap_pts.append(e.centre)
    cap_pts.sort(key=lambda p: p[0])
    dedup_caps: list[tuple[float, float]] = []
    for p in cap_pts:
        if not dedup_caps or abs(p[0] - dedup_caps[-1][0]) >= 0.06:
            dedup_caps.append(p)
    if len(dedup_caps) == 3:
        xs = [p[0] for p in dedup_caps]
        ys = [p[1] for p in dedup_caps]
        g01, g12 = xs[1] - xs[0], xs[2] - xs[1]
        if (
            g01 >= 0.10
            and g12 >= 0.10
            and abs(g01 - g12) <= 0.35 * max(g01, g12)
            and max(ys) - min(ys) <= 0.08
        ):
            return [dedup_caps[0], dedup_caps[1], dedup_caps[2]]

    # 3. Exact `Vo`/`Da`/`Vi` label elements when present.
    anchors: list[tuple[float, float] | None] = [None, None, None]
    for idx, labels in enumerate(_HUD_STAT_EXACT_LABELS):
        for e in v.elements:
            if _clean(e.text).upper() in labels:
                anchors[idx] = e.centre
                break
    return anchors


def _element_has_stat_value(e: El, val: int) -> bool:
    """True when `e.text` contains standalone stat integer `val` (not a `/cap`, `+gain`, or `%`)."""
    txt = unicodedata.normalize("NFKC", e.text or "").replace(",", "")
    if "%" in txt or "％" in txt:
        return False
    target = str(val)
    for m in re.finditer(r"(?<![/\uff0f+\uff0b\d])(\d{1,4})(?!\d)", txt):
        if m.group(1) == target:
            return True
    return False


def _has_inline_stat_label(v: View, axis_idx: int, val: int) -> bool:
    """True when an element explicitly pairs axis `axis_idx`'s label with `val` inline."""
    prefixes = _HUD_STAT_INLINE_PREFIXES[axis_idx]
    target = str(val)
    for e in v.elements:
        ct = _clean(e.text)
        if "レッスン" in ct or "試験" in ct:
            continue
        up = ct.upper()
        if any(p in up for p in prefixes) and _element_has_stat_value(e, val):
            return True
    return False


def _validate_hud_stat_columns(v: View, stats: dict[str, int | None]) -> dict[str, int | None]:
    """Reject cross-column stat theft (e.g. `Da` stealing `Vi`'s number) using detected anchors."""
    axes = ("vo", "da", "vi")
    out = dict(stats)
    anchors = _hud_stat_axis_anchors(v)

    # When all 3 column anchors are detected, require each non-inline stat value to appear
    # inside its own anchor-derived x-column `[x_lo, x_hi]`.
    if all(a is not None for a in anchors):
        xs = [a[0] for a in anchors if a is not None]
        m01 = (xs[0] + xs[1]) / 2.0
        m12 = (xs[1] + xs[2]) / 2.0
        half = (m12 - m01) / 2.0
        bounds = (
            (xs[0] - half, m01),
            (m01, m12),
            (m12, xs[2] + half),
        )
        for idx, axis in enumerate(axes):
            val = out.get(axis)
            if val is None or _has_inline_stat_label(v, idx, val):
                continue
            x_lo, x_hi = bounds[idx]
            if not any(
                x_lo <= e.centre[0] < x_hi and _element_has_stat_value(e, val)
                for e in v.elements
            ):
                out[axis] = None

    # Even without all 3 anchors, a single numeric element cannot be claimed by two axes.
    for i in range(3):
        for j in range(i + 1, 3):
            ai, aj = axes[i], axes[j]
            vi_val, vj_val = out.get(ai), out.get(aj)
            if vi_val is None or vi_val != vj_val:
                continue
            if _has_inline_stat_label(v, i, vi_val) and _has_inline_stat_label(v, j, vj_val):
                continue
            matches = [e for e in v.elements if _element_has_stat_value(e, vi_val)]
            if len(matches) != 1:
                continue
            ex = matches[0].centre[0]
            anc_i, anc_j = anchors[i], anchors[j]
            if anc_i is not None and anc_j is not None:
                if abs(ex - anc_i[0]) < abs(ex - anc_j[0]):
                    out[aj] = None
                else:
                    out[ai] = None
            elif anc_j is not None:
                out[ai] = None
            elif anc_i is not None:
                out[aj] = None
    return out


_MERGED_SCHEDULE_STAT_PATTERNS = (
    re.compile(r"(?<![a-z])vo(?![a-z])|ボーカル|ポーカル", re.I),
    re.compile(r"(?<![a-z])da(?![a-z])|ダンス", re.I),
    re.compile(r"(?<![a-z])vi(?![a-z])|ビジュアル", re.I),
)
_MERGED_SCHEDULE_ACTIVITY_PATTERNS = (
    re.compile(r"レッス|追い込み|おいこみ"),
    re.compile(r"相談"),
    re.compile(r"特別指導"),
    re.compile(r"おでかけ|お出かけ"),
    re.compile(r"授業"),
    re.compile(r"活動支給"),
    re.compile(r"休む"),
    re.compile(r"中間試験|最終試験"),
)
_MAX_SINGLE_SCHEDULE_OPTION_WIDTH = 0.36
_WEEK_CONFIRM_SELECT_RECOVERY_S = 2.0
_WEEK_CONFIRM_SELECT_MIN_FRAMES = 2
_WEEK_CONFIRM_MAX_RECOVERIES = 2


def _is_merged_schedule_text(text: str) -> bool:
    """True when one OCR box merges >= 2 schedule tile labels (e.g. `Vo.レッスンDa.レッス:Vi.レッスン`)."""
    ct = _clean(unicodedata.normalize("NFKC", text or ""))
    if not ct or any(tok in ct for tok in ("。", "、", "ます", "行動を選択", "おすすめ")):
        return False
    if len(re.findall(r"レッス", ct)) >= 2 or len(re.findall(r"追い込み|おいこみ", ct)) >= 2:
        return True
    if _MERGED_SCHEDULE_ACTIVITY_PATTERNS[0].search(ct) and sum(
        1 for pat in _MERGED_SCHEDULE_STAT_PATTERNS if pat.search(ct)
    ) >= 2:
        return True
    return sum(1 for pat in _MERGED_SCHEDULE_ACTIVITY_PATTERNS if pat.search(ct)) >= 2


def _is_merged_schedule_option(el: El, kind: str) -> bool:
    """True when a parsed schedule option box spans or merges multiple tiles."""
    if _is_merged_schedule_text(el.text):
        return True
    return kind != "exam" and el.box[2] > _MAX_SINGLE_SCHEDULE_OPTION_WIDTH


def parse_week_status(
    scene: Any,
    *,
    total_weeks: int = LEGEND_TOTAL_WEEKS,
    midterm_week: int = LEGEND_MIDTERM_WEEK,
) -> WeekStatus:
    """Parse weekly HUD counters and schedule buttons via Rust `gk-produce::screen::parse_week_status`."""
    v = _as_view(scene)
    aug = _split_hud_stat_ring_denoms(_split_hud_stamina_pp(v))
    raw = _rust.load().parse_week_status(aug, total_weeks=int(total_weeks), midterm_week=int(midterm_week))
    raw_stats = raw.get("stats") or {}
    parsed_stats = _validate_hud_stat_columns(
        aug,
        {
            "vo": int(raw_stats["vo"]) if raw_stats.get("vo") is not None else None,
            "da": int(raw_stats["da"]) if raw_stats.get("da") is not None else None,
            "vi": int(raw_stats["vi"]) if raw_stats.get("vi") is not None else None,
        },
    )
    options: list[WeekOption] = []
    has_merged_option = False
    for opt in raw.get("options") or ():
        wo = _week_option_from_rust(v, opt)
        if wo is None:
            continue
        if _is_merged_schedule_option(wo.el, wo.kind):
            has_merged_option = True
            continue
        options.append(wo)
    if not has_merged_option:
        has_merged_option = any(
            e.kind in ("button", "text", "icon")
            and e.centre[1] >= 0.55
            and _is_merged_schedule_text(e.text)
            for e in v.elements
        )
    return WeekStatus(
        week=int(raw["week"]) if raw.get("week") is not None else None,
        total_weeks=int(raw.get("total_weeks", total_weeks)),
        midterm_week=int(raw.get("midterm_week", midterm_week)),
        weeks_remaining=int(raw["weeks_remaining"]) if raw.get("weeks_remaining") is not None else None,
        weeks_to_exam=int(raw["weeks_to_exam"]) if raw.get("weeks_to_exam") is not None else None,
        phase=str(raw.get("phase") or "unknown"),
        stamina=int(raw["stamina"]) if raw.get("stamina") is not None else None,
        max_stamina=int(raw["max_stamina"]) if raw.get("max_stamina") is not None else None,
        p_points=int(raw["p_points"]) if raw.get("p_points") is not None else None,
        stats=parsed_stats,
        options=options,
        next_is_oikomi=bool(raw.get("next_is_oikomi", False)),
        next_is_exam=bool(raw.get("next_is_exam", False)),
        has_merged_option=has_merged_option,
    )


# ───────────────────────────── card / drink / deck / consult / event / result parsers (Rust) ─────────────────────────────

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
    rerolls_left: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [c.to_dict() for c in self.candidates],
            "can_skip": self.skip_el is not None,
            "has_confirm": self.confirm_el is not None,
            "confirm_enabled": self.confirm_el is not None and self.confirm_el.state != "dim",
            "has_reroll": self.reroll_el is not None,
            "rerolls_left": self.rerolls_left,
            "has_recommended": self.recommended_el is not None,
            "selected_name": self.selected_name,
        }


@dataclass
class DeckPickerScreen:
    """Structured result for `upgrade_pick`, `delete_pick`, and `change_pick` screens."""
    kind: str = "delete_pick"
    candidates: list[OfferCandidate] = field(default_factory=list)
    selectable_candidates: list[OfferCandidate] = field(default_factory=list)
    trouble_candidates: list[str] = field(default_factory=list)
    selected_name: str | None = None
    selected_base_name: str | None = None
    confirm_el: El | None = None
    confirm_enabled: bool = False
    skip_el: El | None = None
    cancel_el: El | None = None
    is_confirm_modal: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "candidates": [c.to_dict() for c in self.candidates],
            "selectable_candidates": [c.to_dict() for c in self.selectable_candidates],
            "trouble_candidates": list(self.trouble_candidates),
            "can_skip": self.skip_el is not None,
            "has_confirm": self.confirm_el is not None,
            "confirm_enabled": self.confirm_enabled,
            "selected_name": self.selected_name,
            "selected_base_name": self.selected_base_name,
            "is_confirm_modal": self.is_confirm_modal,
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
class CustomOptionRow:
    text: str
    cost: int | None = None
    dimmed: bool = False
    selected: bool = False
    el: El | None = None
    point: tuple[float, float] = (0.5, 0.5)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "cost": self.cost,
            "dimmed": self.dimmed,
            "selected": self.selected,
            "point": list(self.point),
        }


@dataclass
class ConsultScreen:
    p_points: int | None = None
    cards: list[OfferCandidate] = field(default_factory=list)
    drinks: list[OfferCandidate] = field(default_factory=list)
    custom_options: list[CustomOptionRow] = field(default_factory=list)
    upgrade_el: El | None = None
    delete_el: El | None = None
    exchange_el: El | None = None
    customize_el: El | None = None
    exit_el: El | None = None
    cancel_el: El | None = None
    confirm_el: El | None = None
    upgrade_cost: int | None = None
    delete_cost: int | None = None
    selected_name: str | None = None
    is_exchange_confirm: bool = False
    is_customize_confirm: bool = False
    is_exit_confirm: bool = False
    is_tokubetsu_shido: bool = False
    is_custom_picker: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "p_points": self.p_points,
            "cards": [c.to_dict() for c in self.cards],
            "drinks": [d.to_dict() for d in self.drinks],
            "custom_options": [o.to_dict() for o in self.custom_options],
            "can_upgrade": self.upgrade_el is not None,
            "can_delete": self.delete_el is not None,
            "can_exchange": self.exchange_el is not None,
            "can_customize": self.customize_el is not None,
            "can_exit": self.exit_el is not None,
            "can_cancel": self.cancel_el is not None,
            "has_confirm": self.confirm_el is not None,
            "confirm_enabled": self.confirm_el is not None and self.confirm_el.state == "primary",
            "selected_name": self.selected_name,
            "is_exchange_confirm": self.is_exchange_confirm,
            "is_customize_confirm": self.is_customize_confirm,
            "is_exit_confirm": self.is_exit_confirm,
            "is_tokubetsu_shido": self.is_tokubetsu_shido,
            "is_custom_picker": self.is_custom_picker,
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


def _slot_key(point: Sequence[float]) -> list[int]:
    return [round(float(point[0]) * 10), round(float(point[1]) * 10)]


def _offer_from_rust(v: View, raw: Mapping[str, Any]) -> OfferCandidate:
    idx = raw.get("element_index")
    if isinstance(idx, int) and 0 <= idx < len(v.elements):
        el = v.elements[idx]
        box = el.box
        point = el.centre
    else:
        bx = raw.get("box_xywh") or (0.1, 0.1, 0.3, 0.04)
        box = (float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3]))
        pt = raw.get("point") or (box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)
        point = (float(pt[0]), float(pt[1]))
        el = El(kind="text", box=box, text=str(raw.get("raw_text") or raw.get("name") or ""))
    return OfferCandidate(
        name=str(raw["name"]),
        raw_text=str(raw.get("raw_text") or ""),
        match_score=float(raw.get("match_score") or 0.0),
        box=box,
        point=point,
        el=el,
        price=int(raw["price"]) if raw.get("price") is not None else None,
        kind=str(raw.get("kind") or "card"),
    )


def parse_card_offers(scene: Any, *, card_names: Sequence[str] | None = None) -> CardPickScreen:
    """Parse candidate skill cards and action buttons via Rust `gk-produce::screen::parse_card_offers`."""
    v = _as_view(scene)
    raw = _rust.load().parse_card_offers(
        v,
        lib=_rust.library(),
        card_names=list(card_names) if card_names is not None else None,
    )
    return CardPickScreen(
        candidates=[_offer_from_rust(v, c) for c in (raw.get("candidates") or ())],
        skip_el=_el_from_target(v, raw.get("skip_el")),
        confirm_el=_el_from_target(v, raw.get("confirm_el")),
        reroll_el=_el_from_target(v, raw.get("reroll_el")),
        recommended_el=_el_from_target(v, raw.get("recommended_el")),
        selected_name=raw.get("selected_name"),
        rerolls_left=raw.get("rerolls_left"),
    )


def parse_deck_picker(
    scene: Any,
    kind: str = "delete_pick",
    *,
    card_names: Sequence[str] | None = None,
) -> DeckPickerScreen:
    """Parse `upgrade_pick`, `delete_pick`, or `change_pick` via Rust `gk-produce::screen::parse_deck_picker`."""
    v = _as_view(scene)
    raw = _rust.load().parse_deck_picker(
        v,
        kind=kind,
        lib=_rust.library(),
        card_names=list(card_names) if card_names is not None else None,
    )
    return DeckPickerScreen(
        kind=str(raw.get("kind") or kind),
        candidates=[_offer_from_rust(v, c) for c in (raw.get("candidates") or ())],
        selectable_candidates=[_offer_from_rust(v, c) for c in (raw.get("selectable_candidates") or ())],
        trouble_candidates=[str(n) for n in (raw.get("trouble_candidates") or ())],
        selected_name=raw.get("selected_name"),
        selected_base_name=raw.get("selected_base_name"),
        confirm_el=_el_from_target(v, raw.get("confirm_el")),
        confirm_enabled=bool(raw.get("confirm_enabled", False)),
        skip_el=_el_from_target(v, raw.get("skip_el")),
        cancel_el=_el_from_target(v, raw.get("cancel_el")),
        is_confirm_modal=bool(raw.get("is_confirm_modal", False)),
    )


def parse_upgrade_pick(scene: Any, *, card_names: Sequence[str] | None = None) -> DeckPickerScreen:
    """Parse an `upgrade_pick` deck grid via Rust `gk-produce::screen::parse_deck_picker`."""
    return parse_deck_picker(scene, "upgrade_pick", card_names=card_names)


def parse_delete_pick(scene: Any, *, card_names: Sequence[str] | None = None) -> DeckPickerScreen:
    """Parse a `delete_pick` deck grid via Rust `gk-produce::screen::parse_deck_picker`."""
    return parse_deck_picker(scene, "delete_pick", card_names=card_names)


def parse_change_pick(scene: Any, *, card_names: Sequence[str] | None = None) -> DeckPickerScreen:
    """Parse a `change_pick` deck grid via Rust `gk-produce::screen::parse_deck_picker`."""
    return parse_deck_picker(scene, "change_pick", card_names=card_names)


def parse_drink_offers(scene: Any, *, drink_names: Sequence[str] | None = None) -> DrinkPickScreen:
    """Parse P-drink / P-item pick, swap, or overflow modals via Rust `gk-produce::screen::parse_drink_offers`."""
    v = _as_view(scene)
    raw = _rust.load().parse_drink_offers(
        v,
        lib=_rust.library(),
        drink_names=list(drink_names) if drink_names is not None else None,
    )
    replace_els = [
        el for t in (raw.get("replace_els") or ())
        if (el := _el_from_target(v, t)) is not None
    ]
    overflow_rows = [
        OverflowDrinkRow(
            index=int(r["index"]),
            section=str(r["section"]),
            text=str(r.get("text") or ""),
            point=(float(r["point"][0]), float(r["point"][1])),
            selected=bool(r.get("selected", False)),
            drink_name=r.get("drink_name"),
        )
        for r in (raw.get("overflow_rows") or ())
    ]
    return DrinkPickScreen(
        candidates=[_offer_from_rust(v, c) for c in (raw.get("candidates") or ())],
        skip_el=_el_from_target(v, raw.get("skip_el")),
        confirm_el=_el_from_target(v, raw.get("confirm_el")),
        replace_els=replace_els,
        slot_count=int(raw.get("slot_count", 3)),
        is_pitem=bool(raw.get("is_pitem", False)),
        selected_name=raw.get("selected_name"),
        is_overflow=bool(raw.get("is_overflow", False)),
        overflow_rows=overflow_rows,
        remaining_select=int(raw["remaining_select"]) if raw.get("remaining_select") is not None else None,
        receive_blocked_by_cap=bool(raw.get("receive_blocked_by_cap", False)),
    )


def _overflow_confirm_primary(dp: DrinkPickScreen) -> bool:
    """Whether the overflow modal confirm button (`残す`) is active/primary."""
    el = dp.confirm_el
    if el is None:
        return False
    if el.state == "primary":
        return True
    return el.kind == "text" and el.state != "dim" and dp.remaining_select == 0


def _bind_overflow_rows(v: View, dp: DrinkPickScreen, *, frame: Any = None) -> None:
    """Bind checkbox positions to the current frame before planning or verifying a tap."""
    overflow_rows = dp.overflow_rows
    limit = produce_pick.DEFAULT_MAX_DRINK_SLOTS
    # The Rust parser also returns placeholder rows for OCR gaps. Only
    # observed rows can supply Y. Derive the checkbox column from this
    # frame's selected row bounds (including horizontally split row buttons)
    # or the aligned headers and footer.
    footer = dp.confirm_el
    headers = [e for e in v.all("text") if _clean(e.text) in ("受け取ったドリンク", "手持ちのドリンク")]
    min_row_y = min((h.box[1] + h.box[3] for h in headers), default=0.0)
    max_row_y = footer.box[1] if footer else 1.0
    row_buttons = [
        e for e in v.all("button")
        if e is not footer
        and e.box[1] >= min_row_y - 0.01
        and e.box[1] + e.box[3] <= max_row_y + 0.02
    ]

    drink_db = rulelang.drink_db()
    modal_tiles = sorted(
        (
            (e, canon)
            for e in v.all("tile")
            if (e.tile_class == "drink" or getattr(e, "cls", "") == "drink")
            and e.text
            and e.box[1] >= min_row_y - 0.01
            and e.box[1] + e.box[3] <= max_row_y + 0.01
            and (canon := resolve.rules_canonical("drink", e.text))
            and canon in drink_db
        ),
        key=lambda item: item[0].centre[1],
    )

    # When Rust's row grouping leaves a placeholder gap (e.g. a tall multi-line row
    # without a button element merged with the next row), reconstruct the 4 rows
    # directly from the 4 vertically aligned drink tiles and section headers.
    if (
        (len(overflow_rows) != limit + 1 or not all(row.text for row in overflow_rows))
        and footer is not None
        and len(headers) == 2
        and len(modal_tiles) == limit + 1
    ):
        recv_hdr = next((h for h in headers if _clean(h.text) == "受け取ったドリンク"), None)
        held_hdr = next((h for h in headers if _clean(h.text) == "手持ちのドリンク"), None)
        if recv_hdr is not None and held_hdr is not None and recv_hdr.centre[1] < held_hdr.centre[1]:
            recv_tiles = [t for t in modal_tiles if recv_hdr.box[1] + recv_hdr.box[3] <= t[0].centre[1] < held_hdr.box[1]]
            held_tiles = [t for t in modal_tiles if held_hdr.box[1] + held_hdr.box[3] <= t[0].centre[1] < footer.box[1]]
            if len(recv_tiles) == 1 and len(held_tiles) == limit:
                ordered = [("received", recv_tiles[0])] + [("held", t) for t in held_tiles]
                rebuilt: list[OverflowDrinkRow] = []
                for idx, (section, (tile, canon)) in enumerate(ordered):
                    if section == "received":
                        band_top = recv_hdr.box[1] + recv_hdr.box[3]
                        band_bot = held_hdr.box[1]
                    else:
                        h_idx = idx - 1
                        band_top = (
                            held_hdr.box[1] + held_hdr.box[3]
                            if h_idx == 0
                            else 0.5 * (held_tiles[h_idx - 1][0].centre[1] + tile.centre[1])
                        )
                        band_bot = (
                            footer.box[1]
                            if h_idx == limit - 1
                            else 0.5 * (tile.centre[1] + held_tiles[h_idx + 1][0].centre[1])
                        )
                    band_els = sorted(
                        (
                            e for e in v.elements
                            if e.kind in ("text", "button")
                            and e is not footer
                            and e not in headers
                            and _clean(e.text)
                            and band_top - 0.005 <= e.centre[1] <= band_bot + 0.005
                        ),
                        key=lambda e: (round(e.centre[1] / 0.015), e.box[0]),
                    )
                    row_text = " ".join(_clean(e.text) for e in band_els) or canon
                    rebuilt.append(
                        OverflowDrinkRow(
                            index=idx,
                            section=section,
                            text=row_text,
                            point=(0.875, tile.centre[1]),
                            selected=False,
                            drink_name=canon,
                        )
                    )
                dp.overflow_rows = overflow_rows = rebuilt

    band_spans: list[tuple[float, float]] = []
    row_button_bands: list[tuple[float, float] | None] = []
    for row in overflow_rows:
        matched = [
            e for e in row_buttons
            if e.box[1] <= row.point[1] <= e.box[1] + e.box[3]
            and abs(e.centre[1] - row.point[1]) < max(e.box[3] * 0.4, 0.03)
        ]
        if not matched:
            row_button_bands.append(None)
            continue
        intervals = sorted((e.box[0], e.box[0] + e.box[2]) for e in matched)
        merged: list[list[float]] = []
        for a, b in intervals:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        span_left = merged[0][0]
        span_right = merged[-1][1]
        span_w = span_right - span_left
        covered_w = sum(b - a for a, b in merged)
        heights = [e.box[3] for e in matched]
        uniform_h = len(matched) < 2 or (min(heights) > 0 and max(heights) / min(heights) <= 1.35)
        if row.selected:
            band_spans.append((span_left, span_w))
            row_button_bands.append((min(e.box[1] for e in matched), max(e.box[1] + e.box[3] for e in matched)))
        elif len(matched) >= 1 and span_w >= 0.65 and covered_w >= 0.80 * span_w and uniform_h:
            row.selected = True
            band_spans.append((span_left, span_w))
            row_button_bands.append((min(e.box[1] for e in matched), max(e.box[1] + e.box[3] for e in matched)))
            merged_text = " ".join(
                _clean(b.text) for b in sorted(matched, key=lambda b: b.box[0]) if _clean(b.text)
            )
            if merged_text and len(_clean(merged_text)) > len(_clean(row.text)):
                row.text = merged_text
        else:
            row_button_bands.append(None)
    if band_spans:
        left, width = max(band_spans, key=lambda s: s[1])
    elif footer and len(headers) == 2:
        left = min(e.box[0] for e in headers)
        width = 2 * (footer.centre[0] - left)
    else:
        left = width = 0
    if (not footer or not 0 <= left < left + width <= 1 or width <= footer.box[2]
            or len(overflow_rows) != limit + 1
            or not all(row.text for row in overflow_rows)):
        dp.overflow_rows = []
        return

    # Strict 1-to-1 vertically aligned drink tile anchor & identity binding.
    # Anchoring checkbox Y to the 1-to-1 drink tile midline keeps both taps and
    # frame checkbox sampling centered even when a scroll-clipped row shifts its
    # detected button centre upward.
    tile_midlines: dict[int, float] = {}
    if modal_tiles:
        row_matches: list[list[int]] = [[] for _ in overflow_rows]
        tile_matches: list[list[int]] = [[] for _ in modal_tiles]
        for r_idx, row in enumerate(overflow_rows):
            ry = row.point[1]
            btn_band = row_button_bands[r_idx] if r_idx < len(row_button_bands) else None
            for t_idx, (tile, _) in enumerate(modal_tiles):
                in_tile = tile.box[1] - 0.01 <= ry <= tile.box[1] + tile.box[3] + 0.01
                in_btn = btn_band is not None and btn_band[0] <= tile.centre[1] <= btn_band[1]
                if in_tile or in_btn:
                    row_matches[r_idx].append(t_idx)
                    tile_matches[t_idx].append(r_idx)
        for r_idx, row in enumerate(overflow_rows):
            if len(row_matches[r_idx]) == 1:
                t_idx = row_matches[r_idx][0]
                if len(tile_matches[t_idx]) == 1:
                    tile, canon = modal_tiles[t_idx]
                    tile_midlines[r_idx] = tile.centre[1]
                    if not row.drink_name:
                        row.drink_name = canon

    for r_idx, row in enumerate(overflow_rows):
        row.point = (left + width * .94, tile_midlines.get(r_idx, row.point[1]))

    # When the live frame is available, verify each checkbox's actual orange fill
    # directly at its anchor-derived `(left + width * 0.94, row.point[1])` point.
    if frame is not None and getattr(frame, "ndim", 0) >= 2:
        import numpy as np
        fh, fw = frame.shape[:2]
        rx = max(4, int(round(0.015 * fw)))
        ry = max(4, int(round(0.010 * fh)))
        checked: list[bool] = []
        fully_clipped: list[bool] = []
        for row in overflow_rows:
            cx = int(round(row.point[0] * fw))
            cy = int(round(row.point[1] * fh))
            y0, y1 = max(0, cy - ry), min(fh, cy + ry)
            x0, x1 = max(0, cx - rx), min(fw, cx + rx)
            patch = frame[y0:y1, x0:x1]
            if patch.size == 0:
                checked.append(row.selected)
                fully_clipped.append(False)
                continue
            b_ch, g_ch, r_ch = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
            white_row = np.all((r_ch >= 245) & (g_ch >= 245) & (b_ch >= 245), axis=1)
            vis_end = len(white_row)
            while vis_end > 0 and white_row[vis_end - 1]:
                vis_end -= 1
            is_clipped = vis_end < len(white_row) and (len(white_row) - vis_end) >= 2
            fully_clipped.append(is_clipped and vis_end == 0)
            if is_clipped and vis_end > 0:
                # Row is scroll-clipped at the bottom modal margin: sample the
                # visible in-viewport sliver (extending slightly upward in case
                # the clipped tile box shifted cy below the viewport edge).
                vis_y1 = y0 + vis_end
                vis_y0 = max(0, min(y0, vis_y1 - ry))
                vis_patch = frame[vis_y0:vis_y1, x0:x1]
                vb, vg, vr = vis_patch[:, :, 0], vis_patch[:, :, 1], vis_patch[:, :, 2]
                orange_frac = float(np.mean((vr > 200) & (vg > 70) & (vg < 190) & (vb < 80)))
            else:
                orange_frac = float(np.mean((r_ch > 200) & (g_ch > 70) & (g_ch < 190) & (b_ch < 80)))
            checked.append(orange_frac >= 0.25)
        if dp.confirm_el is not None and dp.confirm_el.kind == "text":
            bx, by, bw, bh = dp.confirm_el.box
            cx0 = max(0, int(round((bx - 0.04) * fw)))
            cx1 = min(fw, int(round((bx + bw + 0.04) * fw)))
            cy0 = max(0, int(round((by - 0.01) * fh)))
            cy1 = min(fh, int(round((by + bh + 0.01) * fh)))
            c_patch = frame[cy0:cy1, cx0:cx1]
            if c_patch.size > 0:
                cb, cg, cr = c_patch[:, :, 0], c_patch[:, :, 1], c_patch[:, :, 2]
                c_orange = float(np.mean((cr > 200) & (cg > 70) & (cg < 190) & (cb < 80)))
                dp.confirm_el = replace(dp.confirm_el, state="primary" if c_orange >= 0.25 else "dim")
        # If the bottom row's checkbox is completely clipped below the scroll
        # viewport (vis_end == 0) while all other rows are unclipped and verified,
        # `あと0個選択` + primary `残す` guarantees `limit` of `limit + 1` rows
        # are checked, so `limit - 1` checked unclipped rows implies the clipped
        # bottom row is the remaining checked row.
        if (
            dp.remaining_select == 0
            and _overflow_confirm_primary(dp)
            and len(checked) == limit + 1
            and fully_clipped[-1]
            and not any(fully_clipped[:-1])
            and not checked[-1]
            and sum(checked[:-1]) == limit - 1
        ):
            checked[-1] = True
        if dp.remaining_select in (None, limit - sum(checked)):
            for row, is_checked in zip(overflow_rows, checked):
                row.selected = is_checked


def _fold_overflow_effect(text: str) -> str:
    """Fold OCR confusables, icon glyphs, and katakana/hiragana distinctions for P-drink effect matching."""
    cleaned = ocr_norm.strip_icon_glyphs(text)
    cleaned = re.sub(r"^[回囲国団図]\s*(?=スキルカード)", "", cleaned)
    cleaned = re.sub(r"[AＡ](?=アクティブ)", "", cleaned)
    return "".join(
        chr(ord(ch) - 0x60) if 0x30A1 <= ord(ch) <= 0x30F6 else ch
        for ch in ocr_norm.fold_jp_ocr(cleaned)
    )


def _resolve_overflow_names(
    overflow_rows: list[OverflowDrinkRow],
    *,
    held_drinks: Sequence[str] | None = None,
) -> None:
    """Only a unique effect match can supply a missing drink identity."""
    effects: dict[str, set[str]] = {}
    folded_effects: dict[str, set[str]] = {}
    for name, rule in rulelang.drink_db().items():
        source = "".join(rule.get("source_text") or [])
        key = _clean(source)
        if key:
            canon = resolve.rules_canonical("drink", name) or name
            effects.setdefault(key, set()).add(canon)
            folded_key = _fold_overflow_effect(source)
            if folded_key:
                folded_effects.setdefault(folded_key, set()).add(canon)
    effect_verified: list[bool] = []
    for row in overflow_rows:
        matches = effects.get(_clean(row.text), set())
        if len(matches) != 1:
            matches = folded_effects.get(_fold_overflow_effect(row.text), set())
        if len(matches) == 1:
            row.drink_name, = matches
            effect_verified.append(True)
        else:
            if row.drink_name:
                row.drink_name = resolve.rules_canonical("drink", row.drink_name) or row.drink_name
            effect_verified.append(False)

    # Reconcile a single scroll-clipped, textless (tile-only) held row against
    # the tracked held inventory when all other held rows have observed effect
    # text and form a strict sub-multiset of `held_drinks`.
    if held_drinks:
        from collections import Counter
        held_indices = [i for i, r in enumerate(overflow_rows) if r.section == "held"]
        tracked = [resolve.rules_canonical("drink", d) or d for d in held_drinks if d]
        if len(held_indices) == len(tracked):
            textless = [
                i for i in held_indices
                if not effect_verified[i]
                and _clean(overflow_rows[i].text) in ("", _clean(overflow_rows[i].drink_name or ""))
            ]
            if len(textless) == 1:
                other_names = [
                    overflow_rows[i].drink_name
                    for i in held_indices
                    if i != textless[0] and overflow_rows[i].drink_name
                ]
                if len(other_names) == len(held_indices) - 1 and not (Counter(other_names) - Counter(tracked)):
                    rem = Counter(tracked) - Counter(other_names)
                    if sum(rem.values()) == 1:
                        missing, = rem.elements()
                        overflow_rows[textless[0]].drink_name = missing


def _custom_option_from_rust(v: View, raw: Mapping[str, Any]) -> CustomOptionRow:
    idx = raw.get("element_index")
    if isinstance(idx, int) and 0 <= idx < len(v.elements):
        el: El | None = v.elements[idx]
        point = el.centre
    else:
        bx = raw.get("box_xywh") or (0.1, 0.4, 0.8, 0.08)
        box = (float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3]))
        pt = raw.get("point") or (box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)
        point = (float(pt[0]), float(pt[1]))
        el = El(
            kind="button",
            box=box,
            text=str(raw.get("text") or ""),
            state=str(raw.get("state") or ""),
        )
    return CustomOptionRow(
        text=str(raw.get("text") or ""),
        cost=int(raw["cost"]) if raw.get("cost") is not None else None,
        dimmed=bool(raw.get("dimmed", False)),
        selected=bool(raw.get("selected", False)),
        el=el,
        point=point,
    )


def _normalize_consult_prices(v: View) -> View:
    """Normalize P-icon price prefixes (`? 100`, `P 110`) and icon/text price pills under shop tiles."""
    changed = False
    els: list[El] = []
    tiles = [e for e in v.elements if e.kind == "tile" and e.tile_class in ("card", "drink") and 0.33 <= e.box[1] <= 0.62]

    def _pill_price(text: str) -> str | None:
        t = _clean(text)
        stripped = ocr_norm.strip_icon_glyphs(t)
        if stripped.isdigit() and 2 <= len(stripped) <= 3 and t.endswith(stripped):
            return stripped
        return None

    def _inside_tile_art(e: El) -> bool:
        if e.kind != "text" or _pill_price(e.text) is None:
            return False
        cx, cy = e.centre
        return any(
            tx - 0.01 <= cx <= tx + tw + 0.01 and ty - 0.01 <= cy < ty + th
            for tx, ty, tw, th in (t.box for t in tiles)
        )

    for e in v.elements:
        if _inside_tile_art(e):
            # Replace in-place (preserving element indices for _el_from_target / _offer_from_rust).
            els.append(El(e.kind, e.box, "", e.state, e.badge, e.tile_class))
            changed = True
            continue
        if e.kind == "button" and 0.45 <= e.centre[1] <= 0.67:
            t = _clean(e.text)
            price = _pill_price(e.text)
            if price is not None and price != t:
                els.append(El(e.kind, e.box, price, e.state, e.badge, e.tile_class))
                changed = True
                continue
        els.append(e)
    for tile in tiles:
        tx, ty, tw, th = tile.box
        has_btn = any(
            e.kind == "button" and tx - 0.02 <= e.centre[0] <= tx + tw + 0.02
            and ty + th - 0.01 <= e.centre[1] <= ty + 1.55 * th
            for e in els
        )
        if not has_btn:
            cands = [
                (e, price) for e in els
                if e.kind in ("icon", "text") and tx - 0.02 <= e.centre[0] <= tx + tw + 0.02
                and ty + th - 0.01 <= e.centre[1] <= ty + 1.55 * th
                and (price := _pill_price(e.text)) is not None
            ]
            if len(cands) == 1:
                e, price = cands[0]
                els.append(El("button", e.box, price, "secondary", False, ""))
                changed = True
    return View(els, v.ts) if changed else v


def parse_consult_screen(
    scene: Any,
    *,
    card_names: Sequence[str] | None = None,
    drink_names: Sequence[str] | None = None,
    upgrade_count: int = 0,
    delete_count: int = 0,
) -> ConsultScreen:
    """Parse the in-produce 相談 / 特別指導 shop via Rust `gk-produce::screen::parse_consult_shop`."""
    v = _as_view(scene)
    aug = _normalize_consult_prices(_split_hud_stamina_pp(v))
    raw = _rust.load().parse_consult_shop(
        aug,
        lib=_rust.library(),
        master=produce_master._rust_master(),
        card_names=list(card_names) if card_names is not None else None,
        drink_names=list(drink_names) if drink_names is not None else None,
        upgrade_count=int(upgrade_count),
        delete_count=int(delete_count),
    )
    cs = ConsultScreen(
        p_points=int(raw["p_points"]) if raw.get("p_points") is not None else None,
        cards=[_offer_from_rust(v, c) for c in (raw.get("cards") or ())],
        drinks=[_offer_from_rust(v, d) for d in (raw.get("drinks") or ())],
        custom_options=[_custom_option_from_rust(v, o) for o in (raw.get("custom_options") or ())],
        upgrade_el=_el_from_target(v, raw.get("upgrade_el")),
        delete_el=_el_from_target(v, raw.get("delete_el")),
        exchange_el=_el_from_target(v, raw.get("exchange_el")),
        customize_el=_el_from_target(v, raw.get("customize_el")),
        exit_el=_el_from_target(v, raw.get("exit_el")),
        cancel_el=_el_from_target(v, raw.get("cancel_el")),
        confirm_el=_el_from_target(v, raw.get("confirm_el")),
        upgrade_cost=int(raw["upgrade_cost"]) if raw.get("upgrade_cost") is not None else None,
        delete_cost=int(raw["delete_cost"]) if raw.get("delete_cost") is not None else None,
        selected_name=raw.get("selected_name"),
        is_exchange_confirm=bool(raw.get("is_exchange_confirm", False)),
        is_customize_confirm=bool(raw.get("is_customize_confirm", False)),
        is_exit_confirm=bool(raw.get("is_exit_confirm", False)),
        is_tokubetsu_shido=bool(raw.get("is_tokubetsu_shido", False)),
        is_custom_picker=bool(raw.get("is_custom_picker", False)),
    )
    if cs.confirm_el is None and not (cs.is_exchange_confirm or cs.is_exit_confirm or cs.is_customize_confirm):
        fallback_confirm = [
            e for e in v.all("button")
            if e.centre[1] >= 0.78 and 0.25 <= e.centre[0] <= 0.75
            and ocr_norm.fold_dakuten(_clean(e.text)) == "交換する"
        ]
        if len(fallback_confirm) == 1:
            cs.confirm_el = fallback_confirm[0]
    return cs


_EVENT_SIGNED_DELTA_RE = re.compile(r"[+＋\-－]\s*\d+")
_EVENT_CHEVRON_TOKENS: frozenset[str] = frozenset({">>", ">", "»", "》"})
_SUPPORT_ABILITY_TRIGGER_RE = re.compile(
    r"(?:獲得|得|終了|選択|クリア|チェンジ|強化|削除|交換)時[、,]"
)
_SUPPORT_PASSIVE_TOAST_EFFECTS: tuple[str, ...] = (
    "上昇",
    "回復",
    "Pポイント",
    "スキルカード",
    "Pドリンク",
    "ボーカル",
    "ダンス",
    "ビジュアル",
    "体力",
    "パラメータ",
)


def _is_support_ability_toast_text(text: str) -> bool:
    """True when cleaned text describes a passive support/P-item trigger toast."""
    if not text or not _SUPPORT_ABILITY_TRIGGER_RE.search(text):
        return False
    return (
        any(eff in text for eff in _SUPPORT_PASSIVE_TOAST_EFFECTS)
        or _EVENT_SIGNED_DELTA_RE.search(text) is not None
    )


def _is_dimmed_speaker_choice(v: View, c: El) -> bool:
    """True when `c` is a dimmed lower-left dialogue speaker nameplate pill."""
    if c.kind != "button" or c.state != "dim":
        return False
    if c.box[0] >= 0.25 or not (0.64 <= c.centre[1] <= 0.80):
        return False
    ct = _clean(c.text)
    if not ct or len(ct) > 10:
        return False
    if _EVENT_SIGNED_DELTA_RE.search(ct):
        return False
    if any(tok in ct for tok in _EVENT_TOOLTIP_HINTS) or any(tok in ct for tok in ("回復", "選択")):
        return False
    if any(
        _clean(e.text) in _EVENT_CHEVRON_TOKENS and abs(e.centre[1] - c.centre[1]) < 0.04
        for e in v.elements
    ):
        return False
    return True


def _is_support_ability_toast_choices(v: View, choices: Sequence[El]) -> bool:
    """True when `parse_event_choices` emitted only non-interactive support-ability toast banners
    (optionally alongside a dimmed lower-left speaker nameplate pill).

    When stacked support-card / P-item trigger toasts (e.g. `アクティブスキルカード獲得時、
    ダンス上昇+2`) appear over post-activity dialogue, the lower banner sits inside Rust
    `parse_event_choices`'s y-band as a `secondary` button. Strictly fail-closed: requires no
    dialog, no `選択肢` prompt, no `primary` button, no chevron tokens on any choice row, at
    least one `secondary` passive-trigger toast banner, and every other choice (if any) to be
    a dimmed speaker nameplate.
    """
    if not choices or v.dialog is not None:
        return False
    if any(e.state == "primary" and e.centre[1] < 0.88 for e in v.all("button")):
        return False
    if any("選択肢" in _clean(e.text) for e in v.elements):
        return False
    toast_count = 0
    for c in choices:
        if c.kind == "button" and c.state == "secondary" and _is_support_ability_toast_text(_clean(c.text)):
            if any(
                _clean(e.text) in _EVENT_CHEVRON_TOKENS and abs(e.centre[1] - c.centre[1]) < 0.04
                for e in v.elements
            ):
                return False
            toast_count += 1
        elif _is_dimmed_speaker_choice(v, c):
            continue
        else:
            return False
    return toast_count > 0


def _is_lone_dimmed_speaker_choice(v: View, choices: Sequence[El]) -> bool:
    """True when `parse_event_choices` emitted only a single dimmed speaker nameplate pill.

    During post-popup / pre-picker transitions (e.g. W2 `授業` after dismissing `眠気` while
    `チェンジ` fades in over `あさり先生`'s dialogue box), a dimmed speaker nameplate merged with
    the dialogue box frame can exceed Rust `is_speaker_zone`'s width/height cap (`w < 0.55` or
    `h <= 0.045`). Genuine Gakumas event choice menus always have 2–3 choices, so a lone dim
    non-effect button in the lower-left speaker zone is never an actionable choice.
    """
    return len(choices) == 1 and _is_dimmed_speaker_choice(v, choices[0])


def parse_event_screen(scene: Any) -> EventScreen:
    """Parse produce dialogue / event options via Rust `gk-produce::screen::parse_event_choices`."""
    v = _as_view(scene)
    raw = _rust.load().parse_event_choices(v)
    choices: list[El] = []
    for t in raw.get("choices") or ():
        el = _el_from_target(v, t)
        if el is None:
            continue
        if isinstance(t, Mapping) and str(t.get("state") or "") == "dim" and el.state != "dim":
            el = replace(el, state="dim")
        choices.append(el)
    selected_choice = _el_from_target(v, raw.get("selected_choice"))
    if _is_lone_dimmed_speaker_choice(v, choices) or _is_support_ability_toast_choices(v, choices):
        choices = []
        selected_choice = None
    tooltips = {int(k): str(val) for k, val in (raw.get("choice_tooltips") or {}).items()}
    skip_raw = raw.get("skip_el")
    skip_el = _el_from_target(v, skip_raw)
    if skip_el is not None and isinstance(skip_raw, Mapping):
        bx = skip_raw.get("box_xywh")
        if bx is not None and len(bx) == 4:
            rbox = (float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3]))
            if any(abs(a - b) > 1e-4 for a, b in zip(rbox, skip_el.box)):
                skip_el = El(
                    kind=str(skip_raw.get("kind") or skip_el.kind),
                    box=rbox,
                    text=str(skip_raw.get("text") or skip_el.text),
                    state=str(skip_raw.get("state") or skip_el.state),
                )
    return EventScreen(
        choices=choices,
        selected_choice=selected_choice,
        skip_el=skip_el,
        fast_forward_el=_el_from_target(v, raw.get("fast_forward_el")),
        advance_el=_el_from_target(v, raw.get("advance_el")),
        choice_tooltips=tooltips,
        tooltip_text=raw.get("tooltip_text"),
    )


parse_event_choices = parse_event_screen


_RESULT_FORBIDDEN_BUTTON_TOKENS: tuple[str, ...] = (
    "変換",
    "メモリー一覧",
    "メモリーー覧",
    "メモリ一覧",
    "メモリー変換",
    "メモリ変換",
    "削除",
    "お気に入り",
)
_MEMORY_DETAIL_MARKERS: tuple[str, ...] = (
    "メモリー変換",
    "メモリ変換",
    "メモリー一覧",
    "メモリーー覧",
    "メモリ一覧",
    "獲得可能スキルカード",
    "再生成",
)


def _is_forbidden_result_button(text: str) -> bool:
    """Return True when a result-screen element label must never be tapped to advance."""
    ct = _clean(text)
    return bool(ct) and any(tok in ct for tok in _RESULT_FORBIDDEN_BUTTON_TOKENS)


def _select_safe_result_done_el(v: View, done_el: El | None) -> El | None:
    """Filter forbidden memory/conversion buttons and prefer a bottom `次へ`/`完了`/`ホームへ` button."""
    if done_el is not None and not _is_forbidden_result_button(done_el.text):
        return done_el
    preferred = ("次へ", "完了", "ホームへ")
    best: tuple[int, int, float, El] | None = None
    for e in v.elements:
        if e.kind not in ("button", "text") or e.state == "dim":
            continue
        if e.centre[1] < 0.78:
            continue
        if _is_forbidden_result_button(e.text):
            continue
        ct = _clean(e.text)
        if not ct:
            continue
        rank: int | None = None
        for idx, tok in enumerate(preferred):
            if ct == tok or tok in ct:
                rank = idx
                break
        if rank is None:
            continue
        kind_prio = 0 if e.kind == "button" else 1
        cand = (rank, kind_prio, -e.centre[1], e)
        if best is None or cand[:3] < best[:3]:
            best = cand
    return best[3] if best is not None else None


def parse_result_screen(scene: Any) -> dict[str, Any]:
    """Extract final rank, score, memory flags, and exit/next button via Rust `gk-produce::screen::parse_result_screen`."""
    v = _as_view(scene)
    raw = _rust.load().parse_result_screen(v)
    done_el = _select_safe_result_done_el(v, _el_from_target(v, raw.get("done_el")))
    if done_el is None:
        from gk.agent import memory_finish

        if memory_finish.is_memory_generate_screen(v):
            done_el = memory_finish._find_generate_control(v)
    return {
        "rank": raw.get("rank"),
        "score": int(raw["score"]) if raw.get("score") is not None else None,
        "memory_generated": bool(raw.get("memory_generated", False)),
        # The legacy parser flag also describes photo selection and the
        # pre-generation prompt. Neither proves that generation succeeded.
        "memory_receipt": bool(raw.get("is_memory_reveal") or raw.get("is_generated_memory_detail")
                               or (raw.get("memory_generated") and not raw.get("is_memory_photo_select")
                                   and not raw.get("is_memory_generate"))),
        "is_produce_complete": bool(raw.get("is_produce_complete", False)),
        "is_terminal_text": bool(raw.get("is_terminal_text", False)),
        "done_el": done_el,
    }


def extract_bottom_bar_drinks(scene: Any, *, drink_names: Sequence[str] | None = None) -> list[str]:
    """Extract held P-drink names from bottom-bar `/api/scene` `tile` elements via Rust `gk-produce::screen`."""
    v = _as_view(scene)
    return list(
        _rust.load().extract_bottom_bar_drinks(
            v,
            lib=_rust.library(),
            drink_names=list(drink_names) if drink_names is not None else None,
        )
    )


def _lesson_dial_target(v: View, prefix: str) -> float | None:
    """Recover a pure multi-digit `CLEARまで` / `PERFECTまで` dial target when Rust grabs turn text."""
    labels = [e for e in v.elements if prefix in _clean(e.text)]
    if len(labels) != 1:
        return None
    lbl = labels[0]
    best: tuple[float, int] | None = None
    for e in v.elements:
        if e is lbl:
            continue
        t = _clean(e.text)
        if not re.fullmatch(r"\d{2,4}", t):
            continue
        if (abs(e.centre[0] - lbl.centre[0]) <= max(lbl.box[2], 0.14)
                and e.centre[1] > lbl.box[1]
                and e.box[1] <= lbl.box[1] + 0.12):
            dist = abs(e.centre[0] - lbl.centre[0]) + abs(e.centre[1] - (lbl.centre[1] + 0.03))
            if best is None or dist < best[0]:
                best = (dist, int(t))
    return float(best[1]) if best is not None else None


def parse_battle_hud(scene: Any) -> dict[str, Any]:
    """Parse battle HUD targets, remaining turns, rival score, and cues via Rust `gk-produce::screen`."""
    v = _as_view(scene) if scene is not None else View([], 0.0)
    out = dict(_rust.load().parse_battle_hud(v))
    if out.get("is_lesson_cue") and not out.get("is_exam_cue"):
        if (out.get("clear_score") is None or float(out["clear_score"]) < 20) and (
            recovered := _lesson_dial_target(v, "CLEARまで")
        ) is not None and recovered >= 20:
            out["clear_score"] = recovered
        if (out.get("perfect_score") is None or float(out["perfect_score"]) < 20) and (
            recovered := _lesson_dial_target(v, "PERFECTまで")
        ) is not None and recovered >= 20:
            out["perfect_score"] = recovered
    return out


def sync_bottom_bar_drinks(state: ProduceState, scene: Any) -> list[str]:
    """Sync held P-drinks from visible bottom-bar `tile` elements into `state.drinks`.

    Populates `state.drinks` on mid-run resumes (when `state.drinks` is empty) and refreshes
    whenever the scene sees at least as many drinks as `state.drinks` currently tracks.
    """
    detected = resolve.canonical_list("drink", extract_bottom_bar_drinks(scene), plan=state.resolve_plan())
    if detected and len(detected) >= len(state.drinks):
        state.drinks = detected[:produce_pick.DEFAULT_MAX_DRINK_SLOTS]
    return list(state.drinks)


async def _recover_visible_drinks(r: Run, state: ProduceState, view: View, *, battle: bool = False) -> None:
    """Fill a missing or partial map inventory using current toolbar art before planning."""
    data = getattr(getattr(getattr(r, "service", None), "cfg", None), "data", None)
    if data is None or not hasattr(r, "frame") or view.dialog:
        return
    if not battle:
        texts = [norm(e.text) for e in view.elements]
        if (not any("審査基準" in t or "審查基準" in t for t in texts)
                or not any(re.fullmatch(r"\d{1,2}/\d{1,2}", t) for t in texts)):
            return
    try:
        frame = await r.frame()
    except (OSError, TimeoutError):
        return
    if not hasattr(frame, "shape"):
        return
    icons = road.read_battle_drinks(frame, zukan_root=data / "zukan", held_row=True)
    names = [name for _, name, _ in icons]
    # An incomplete map read must not throw away an already known drink.
    # Battle replay independently reads what remains after any consumption.
    if (names and len(names) >= len(state.drinks)) or road.complete_drink_bar(frame, icons):
        state.drinks = names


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
    custom_cards: dict[str, dict[str, Any]] = field(default_factory=dict)
    custom_card_slots: dict[str, list[int]] = field(default_factory=dict)
    custom_receipts: dict[str, dict[str, Any]] = field(default_factory=dict)
    consult_upgrade_count: int = 0
    consult_delete_count: int = 0
    rest_weeks: list[int] = field(default_factory=list)
    # Challenge P-item triggers fired so far (`ChallengeTriggers`: cards_acquired / slot1 / school_end /
    # every3), each raising the exam rivals' score; persisted in the run JSON.
    challenge_triggers: dict[str, int] = field(default_factory=dict)
    school_weeks: list[int] = field(default_factory=list)  # 授業 weeks already counted
    consult_bought_slots: list[list[int]] = field(default_factory=list)
    consult_selected_target: dict[str, Any] | None = None
    consult_pending_confirm: dict[str, Any] | None = None
    consult_unupgradeable_slots: list[list[int]] = field(default_factory=list)
    consult_last_upgrade_slot: list[int] | None = None
    consult_skip_actions: set[str] = field(default_factory=set)
    consult_skip_targets: dict[str, set[str]] = field(default_factory=dict)
    _consult_shop_cache: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False, compare=False)
    tokubetsu_customize_count: int = 0
    tokubetsu_tried_slots: list[list[int]] = field(default_factory=list)
    tokubetsu_target_card: str | None = None
    tokubetsu_target_option: str | None = None
    tokubetsu_selected_slot: list[int] | None = None
    tokubetsu_pending_variant: dict[str, Any] | None = None
    tokubetsu_pending_cost: int | None = None
    tokubetsu_stale_preview: bool = False  # runtime-only: resumed on unpaid preview whose master effects changed
    training_authorization: tuple | None = None
    training_cancel_authorization: tuple | None = None
    training_execution: tuple | None = None
    tokubetsu_pending_confirm: tuple[str, float, int] | None = None  # one frame, never restored
    setup_preset_cycles: dict[str, int] = field(default_factory=dict)
    setup_presets_checked: dict[str, list[str]] = field(default_factory=dict)
    setup_slot_fill_attempts: dict[str, int] = field(default_factory=dict)
    setup_slot_filled_count: dict[str, int] = field(default_factory=dict)
    setup_last_slot_idx: dict[str, int] = field(default_factory=dict)
    setup_next_stuck_on_preset: dict[str, str] = field(default_factory=dict)
    setup_next_pending: tuple[str, float] | None = None
    setup_picker_selected: bool = False
    setup_picker_tried_slots: list[tuple[float, float]] = field(default_factory=list)
    setup_picker_last_pick_pt: tuple[float, float] | None = None
    setup_picker_plan_filtered: bool = False
    setup_picker_scrolls: int = 0
    target_preset: int | None = 20
    # Slot-20 writer progress per setup step (`step2_support` / `step3_memory`): True once preset 20 holds the
    # loadout winner (or the run keeps the preset as it is, `loadout=keep`).
    slot20_done: dict[str, bool] = field(default_factory=dict)
    setup_rental_picked: bool = False
    setup_rental_filter_toggled: bool = False
    setup_rental_target: dict[str, Any] | None = None
    setup_rental_fallbacks: list[dict[str, Any]] = field(default_factory=list)
    setup_rental_allow_fallback: bool = False
    setup_rental_actual: dict[str, Any] | None = None
    setup_rental_verified: bool = False
    setup_rental_scrolls: int = 0
    setup_rental_refreshes: int = 0
    setup_rental_inspected_rows: list[str] = field(default_factory=list, repr=False)
    setup_rental_inspected_meta: list[tuple[str, str, str]] = field(default_factory=list, repr=False)
    setup_rental_match_attempts: dict[tuple[str, str, str], int] = field(default_factory=dict, repr=False)
    setup_rental_selected_row: tuple[str, str, str, str] | None = field(default=None, repr=False)
    setup_rental_pending_tap: tuple[tuple[str, str, str], str, bool] | None = field(default=None, repr=False)
    setup_rental_reopen_attempts: int = 0
    setup_rental_last_viewport: tuple[str, ...] = field(default=(), repr=False)
    setup_rental_exhausted: bool = False
    setup_rental_seen_fallback_ids: list[str] = field(default_factory=list, repr=False)
    setup_rental_fallback_target: dict[str, Any] | None = field(default=None, repr=False)
    setup_challenge_items_done: bool = False
    setup_challenge_slot_idx: int = 0
    setup_challenge_picking_item: str = ""
    setup_challenge_equipped: list[str] = field(default_factory=list)
    _step4_challenge_panel_waits: int = field(default=0, init=False, repr=False, compare=False)
    growth_reading: dict | None = None  # two matching full displayed rows for this idol card
    setup_idol_steps: int = 0
    setup_idol_seen: list[str] = field(default_factory=list)
    setup_idol_dir: str = "next"
    setup_idol_last_key: str = ""
    setup_idol_reversed: bool = False
    setup_idol_unchanged_streak: int = 0
    setup_idol_trail: dict[str, int] = field(default_factory=dict, repr=False)
    setup_idol_pos: int = field(default=0, repr=False)
    setup_idol_last_id: str = field(default="", repr=False)
    plan_explicit: bool = False
    # The plan as known from the idol (or given explicitly), "" while `plan` is only the センス default or a
    # deck guess. Only this one narrows masterdata name resolution: a wrong plan filter snaps reads to
    # unrelated cards / items.
    known_plan: str = ""
    stats_suspect: dict[str, int] = field(default_factory=dict)  # pending stat candidate awaiting multi-frame confirmation
    _stat_filter: StatFilter = field(default_factory=StatFilter, init=False, repr=False, compare=False)
    _applied_sig_item: str = field(default="", repr=False)
    _applied_sig_card: str = field(default="", repr=False)
    _last_passive_upgrade: tuple[int, str, float] | None = field(default=None, init=False, repr=False, compare=False)
    _last_passive_delete: tuple[int, str, float] | None = field(default=None, init=False, repr=False, compare=False)
    _last_passive_acquire: tuple[int, str, float] | None = field(default=None, init=False, repr=False, compare=False)
    _last_passive_change: tuple[int, str, str, float] | None = field(default=None, init=False, repr=False, compare=False)
    pending_drink_replace: dict[str, Any] | None = None
    drink_cap_skip_pending: bool = False
    # Skill-card offer rerolls: spent on the current page / over the run (see `_card_offer_decision`).
    offer_rerolls_page: int = 0
    offer_rerolls_used: int = 0
    # One-use evidence for the very next frame. Never restored across sessions.
    pending_reroll: tuple[float, int | None] | None = None
    last_week_pick: dict[str, Any] | None = None
    week_confirm_pending: dict[str, Any] | None = None
    week_completed: int | None = None
    _week_confirm_select_frames: int = field(default=0, init=False, repr=False, compare=False)
    _week_confirm_recoveries: tuple[int | None, int] = field(
        default=(None, 0), init=False, repr=False, compare=False
    )
    _week_hud_incomplete_streak: int = field(default=0, init=False, repr=False, compare=False)
    activity_selection: dict[str, Any] | None = None
    final_visit_pick: str | None = None
    final_visit_confirmed: bool = False
    restored_shop: dict[str, Any] | None = None
    pending_change: tuple[str, str, float, tuple[str, ...]] | None = None
    consult_upgrade_request: dict[str, Any] | None = None
    consult_delete_request: dict[str, Any] | None = None  # only this shop visit, never restored
    pending_delete: tuple[str, str, float] | None = None  # target, expected next control, scene timestamp
    last_change_pick_base: str | None = None
    last_change_pick_point: tuple[float, float] | None = None
    # Per-visit deck-picker (`change_pick`, `upgrade_pick`, `delete_pick`) disproved-tile tracking.
    # Runtime only; cleared when leaving the picker screen kind or confirming/cancelling.
    picker_last_tap: tuple[str, str, tuple[float, float]] | None = field(
        default=None, init=False, repr=False
    )
    picker_disproved_tiles: dict[str, dict[str, set[tuple[int, int]]]] = field(
        default_factory=dict, init=False, repr=False
    )
    resume_lesson: dict[str, Any] | None = None
    terminal_version: int = 0
    # Runtime only. Never accept a filesystem root from a saved campaign.
    run_data_dir: Path | None = field(default=None, init=False, repr=False, compare=False)
    terminal_setup: dict[str, Any] | None = None
    campaign_origin: str | None = None
    campaign_parent: str | None = None
    weekly_forecasts: list[dict[str, Any]] = field(default_factory=list)
    campaign_sources: list[str] = field(default_factory=list)
    _legacy_lineage: bool = field(default=False, repr=False)
    resume_evidence: dict[str, Any] | None = None
    prior_history: list[dict[str, Any]] = field(default_factory=list, repr=False)  # loaded via sources
    midterm_result: dict[str, int] | None = None
    final_retries_used: int = 0
    retry_context: dict[str, Any] | None = None  # fresh final result only, never restored
    retry_entry: dict[str, Any] | None = None  # original inventory until the battle reread
    last_battle_spec: dict[str, Any] | None = None
    battle_items_verified: bool = False
    final_rank: str | None = None
    final_score: int | None = None
    memory_generated: bool = False
    post_produce: bool = False
    history: list[dict[str, Any]] = field(default_factory=list)
    guard_audit: list[dict[str, Any]] = field(default_factory=list)
    guard_block: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not all(self.stats.get(k) == 100 for k in ("vo", "da", "vi")):
            for k in ("vo", "da", "vi"):
                val = self.stats.get(k)
                if type(val) is int and val > 0:
                    self._stat_filter.seed(k, val)
        explicit_deck = bool(self.deck)
        if self.plan:
            self.plan_explicit = True
            self.known_plan = self.plan
        if self.idol:
            self.apply_idol(self.idol, override_plan=not self.plan_explicit, _seed_deck=not explicit_deck)
        if not self.plan:
            self.plan = "センス"
        if not explicit_deck and not self.deck:
            self.deck = _starter_deck_for(
                self.plan,
                self.difficulty,
                signature_card=self._applied_sig_card,
                family=self.family or self.specialty,
            )

    def apply_idol(
        self,
        idol_or_info: str | produce_master.IdolPlanInfo,
        *,
        override_plan: bool = False,
        _seed_deck: bool = True,
    ) -> bool:
        """Populate `plan`, `specialty`, `family`, and Vo/Da/Vi target weights from `produce_master`."""
        info = (
            idol_or_info
            if isinstance(idol_or_info, produce_master.IdolPlanInfo)
            else exact_idol(str(idol_or_info))
        )
        if info is None or self.plan_explicit and self.plan != info.plan:
            return False
        if isinstance(idol_or_info, produce_master.IdolPlanInfo):
            if not _step1_idol_matches(self, info):
                return False
            if self.idol != info.id:
                self.idol = info.full_name
        old_plan = self.plan
        if override_plan or not self.plan:
            self.plan = info.plan
            if info.plan:
                self.known_plan = info.plan
        if override_plan:
            if info.specialty:
                self.specialty = info.specialty
            if info.family:
                self.family = info.family
            w = produce_pick.idol_stat_weights(info)
            if w is not None:
                self.stat_weights = dict(w)
            if _seed_deck and self.plan and self.plan != old_plan:
                self.deck = _starter_deck_for(
                    self.plan,
                    self.difficulty,
                    signature_card=info.signature_card_name,
                    family=info.family or info.specialty,
                )
        else:
            if not self.specialty:
                self.specialty = info.specialty
            if not self.family:
                self.family = info.family
            # Only replace uniform default weights so explicit caller overrides are respected.
            if all(abs(float(self.stat_weights.get(k, 1.0)) - 1.0) < 1e-6 for k in ("vo", "da", "vi")):
                w = produce_pick.idol_stat_weights(info)
                if w is not None:
                    self.stat_weights = dict(w)
        if info.signature_card_name:
            sig_card = info.signature_card_name.strip()
            db = rulelang.card_db()
            if _seed_deck and self.deck and sig_card in db:
                if (
                    override_plan
                    and self._applied_sig_card
                    and _base_card_name(self._applied_sig_card) != _base_card_name(sig_card)
                    and self._applied_sig_card in self.deck
                ):
                    self.deck.remove(self._applied_sig_card)
                if not any(_base_card_name(c) == _base_card_name(sig_card) for c in self.deck):
                    self.deck.append(sig_card)
            self._applied_sig_card = sig_card
        if info.signature_item_name:
            if (
                override_plan
                and self._applied_sig_item
                and _base_card_name(self._applied_sig_item) != _base_card_name(info.signature_item_name)
                and self._applied_sig_item in self.items
            ):
                self.items.remove(self._applied_sig_item)
                self.battle_items_verified = False
            base_sig = _base_card_name(info.signature_item_name)
            if not any(_base_card_name(it) == base_sig for it in self.items):
                self.add_item(info.signature_item_name)
            self._applied_sig_item = info.signature_item_name
        return True

    def clear_week_confirm_pending(self, *, reset_recoveries: bool = True) -> None:
        self.week_confirm_pending = None
        self._week_confirm_select_frames = 0
        if reset_recoveries:
            self._week_confirm_recoveries = (None, 0)

    def note_week_screen(self, screen: str) -> None:
        """Record that `self.week`'s confirmed schedule action entered an in-week activity screen."""
        if screen in ("week_schedule", "unknown"):
            return
        if (
            self.week_confirm_pending is not None
            and self.week_confirm_pending.get("week") == self.week
            and screen in _WEEK_ACTIVITY_SCREENS
        ):
            self.week_completed = self.week
        self.clear_week_confirm_pending()

    def clear_consult_visit(self) -> None:
        self.consult_bought_slots.clear()
        self.restored_shop = None
        self.consult_selected_target = None
        self.consult_upgrade_request = None
        self.consult_delete_request = None
        self.consult_pending_confirm = None
        self.consult_unupgradeable_slots.clear()
        self.consult_last_upgrade_slot = None
        self.consult_skip_actions.clear()
        self.consult_skip_targets.clear()
        self._consult_shop_cache.clear()
        self.tokubetsu_customize_count = 0
        self.tokubetsu_tried_slots.clear()
        self.tokubetsu_target_card = None
        self.tokubetsu_target_option = None
        self.tokubetsu_selected_slot = None
        self.tokubetsu_pending_variant = None
        self.tokubetsu_pending_cost = None
        self.tokubetsu_stale_preview = False
        self.tokubetsu_pending_confirm = None

    def mark_consult_slot_bought(self, slot: Sequence[int] | None) -> None:
        if slot is None or len(slot) < 2:
            return
        key = [int(slot[0]), int(slot[1])]
        if key not in self.consult_bought_slots:
            self.consult_bought_slots.append(key)

    def mark_consult_target_unavailable(self, action: str, target: str | None) -> None:
        if target:
            self.consult_skip_targets.setdefault(action, set()).add(str(target))
        else:
            self.consult_skip_actions.add(action)

    def update_from_week(self, ws: WeekStatus) -> None:
        if self.campaign_parent and ws.week is not None and ws.week < self.week:
            return  # a stale map or truncated read cannot roll an attached campaign backwards
        prev_week = self.week
        if ws.week is not None:
            self.week = ws.week
            self.week_completed = None
        if ws.weeks_remaining is not None:
            self.weeks_remaining = ws.weeks_remaining
        if ws.weeks_to_exam is not None:
            self.weeks_to_exam = ws.weeks_to_exam
        if ws.stamina is not None:
            self.stamina = ws.stamina
        if ws.max_stamina is not None:
            self.max_stamina = max(ws.max_stamina, self.stamina)
        if ws.p_points is not None:
            same_week = ws.week is None or ws.week == prev_week
            if not (same_week and _is_ppoints_truncation(self.p_points, ws.p_points)):
                self.p_points = ws.p_points
        for k in ("vo", "da", "vi"):
            if ws.stats.get(k) is not None:
                self._accept_stat(k, int(ws.stats[k]))
        self.updated_at = time.time()

    def _accept_stat(self, key: str, value: int) -> None:
        """Accept a stat OCR reading through the bounded-step + multi-read filter.

        Plausible gains (0 < delta <= 450) and initial seeds (<= 3000) commit
        immediately; large upward jumps (> 450) require 2 agreeing frames within
        +/-15; downward drops require 3 agreeing frames within +/-15.
        """
        cap = LEGEND_STAT_CAPS[key] if self.difficulty == "legend" else 3000
        if self.difficulty == "legend" and not 0 < value <= cap:
            return
        cur = self.stats.get(key)
        if not self._stat_filter.seeded(key):
            current = cur if (type(cur) is int and cur != 100) else None
        else:
            current = cur if type(cur) is int else None
        eff, _status = self._stat_filter.update(key, value, max_stat=cap, current=current)
        if eff is not None:
            self.stats[key] = eff
        pending = self._stat_filter.pending(key)
        if pending is not None:
            self.stats_suspect[key] = int(pending["value"])
        else:
            self.stats_suspect.pop(key, None)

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

    def resolve_plan(self) -> str | None:
        """The plan to narrow masterdata name resolution with: only a plan known from the idol (or given
        explicitly), never the センス default."""
        return self.known_plan or None

    def _note_uncustomized_copy_added(self, name: str, before_count: int, after_count: int) -> None:
        """Keep a valid training receipt's copy count in sync when an uncustomized copy joins the deck."""
        receipt = self.custom_receipts.get(name)
        if (isinstance(receipt, dict)
                and type(receipt.get("copies")) is int
                and receipt["copies"] == before_count
                and after_count > before_count):
            receipt["copies"] = after_count

    def _sync_custom_receipts_after_reconcile(self, before_deck: Sequence[str]) -> list[str]:
        """Keep valid training receipts' copy counts in sync when battle opening reconciliation
        adjusts tracked copy counts without an in-game deletion or card change.
        Returns card names whose copy count was lowered from a phantom pre-battle count."""
        lowered: list[str] = []
        for name, receipt in self.custom_receipts.items():
            if not isinstance(receipt, dict) or type(receipt.get("copies")) is not int:
                continue
            before_count = sum(1 for c in before_deck if c == name)
            after_count = self.deck.count(name)
            if (after_count >= 1
                    and after_count != before_count
                    and receipt["copies"] == before_count
                    and self.custom_cards.get(name) == receipt.get("variant")
                    and self.custom_card_slots.get(name) == receipt.get("slot")):
                receipt["copies"] = after_count
                if after_count < before_count:
                    lowered.append(name)
        return lowered

    def add_card(self, name: str) -> None:
        db = rulelang.card_db()
        name = resolve.canonical("card", name, plan=self.resolve_plan())
        if name in db:
            before = len(self.deck)
            before_count = self.deck.count(name)
            self.deck = produce_pick._add_card_to_deck(self.deck, name, db)
            after_count = self.deck.count(name)
            if after_count > before_count:
                self._note_uncustomized_copy_added(name, before_count, after_count)
            if len(self.deck) > before:  # an unchanged unique copy or upgrade never fires an acquisition
                self.note_card_acquired()
            self.infer_plan()

    def add_item(self, name: str) -> None:
        """Add a P-item snapped to its masterdata name; a P-item list holds each item once (its `+` wins)."""
        cleaned = (name or "").strip()
        if not cleaned:
            return
        self.battle_items_verified = False
        if resolve.resolver() is None:
            if cleaned not in self.items:
                self.items.append(cleaned)
            return
        self.items = resolve.canonical_list("item", [*self.items, cleaned], plan=self.resolve_plan(), unique=True)

    def _deck_index(self, name: str) -> int | None:
        """Index of the deck card that is `name` (compared by canonical spelling: `POW!` is `POW！`)."""
        if name in self.deck:
            return self.deck.index(name)
        key = resolve.card_key(name)
        return next((i for i, c in enumerate(self.deck) if resolve.card_key(c) == key), None)

    def upgrade_card(self, base_name: str) -> bool:
        base = resolve.card_key(base_name)
        base = base[:-1] if base.endswith("+") else base
        up = f"{base}+"
        db = rulelang.card_db()
        if up not in db:
            return False
        i = self._deck_index(base)
        if i is not None:
            before_count = self.deck.count(up)
            self.deck[i] = up
            after_count = self.deck.count(up)
            if after_count > before_count:
                self._note_uncustomized_copy_added(up, before_count, after_count)
            return True
        return False

    def delete_card(self, name: str) -> bool:
        i = self._deck_index(name)
        if i is not None and len(self.deck) > 1:
            del self.deck[i]
            return True
        return False

    def to_state_cfg(self, *, lesson_week: int | None = None) -> dict[str, Any]:
        """Build a `produce_pick` exam evaluation config mirroring this 初 レジェンド produce state."""
        from gk.exam import instances

        week = self.week if lesson_week is None else lesson_week
        finished_midterm = week == self.midterm_week and self.midterm_result is not None
        exam_kind = "midterm" if week <= self.midterm_week and not finished_midterm else "final"
        espec = produce_master.exam_spec(exam_kind, idol=self.idol or None)
        turn_count = espec.turns if espec is not None else (10 if exam_kind == "midterm" else 12)
        events: dict[str, str] = {}
        if espec is not None and espec.gimmicks:
            for g in espec.gimmicks:
                turn = g.get("turn")
                text = str(g.get("text") or "").strip()
                if turn is None or not text:
                    continue
                key = str(int(turn))
                events[key] = f"{events[key]}\n{text}" if key in events else text
        # Match SimState::eval_stage_spec. Value the deck as it stands for the upcoming
        # exam. Criteria are thresholds in score_mults, not guaranteed future growth.
        eval_stats = {}
        for k, cap in LEGEND_STAT_CAPS.items():
            value = int(self.stats.get(k) or 0)
            if not 0 < value <= cap:
                # Sparse resumes can lack a stat. Use only readings linked to this campaign.
                value = next((v for row in reversed(self.prior_history + self.history)
                              if 0 < (v := int((row.get("stats") or {}).get(k) or 0)) <= cap), 100)
            eval_stats[k] = value
        max_hp = max(1, int(self.max_stamina), int(self.stamina))
        exam_stamina = min(max_hp, max(15, int(self.stamina) + max_hp * 7 // 10))
        cfg: dict[str, Any] = {
            "plan": self.plan,
            "idol": self.idol,
            "week": week,
            "midterm_week": self.midterm_week,
            "exam_kind": exam_kind,
            "deck": list(self.deck),
            **instances.config(self.deck, self.custom_cards, getattr(self, "custom_receipts", {}),
                               slots=self.custom_card_slots),
            "stats": eval_stats,
            "stamina": exam_stamina,
            "max_stamina": max_hp,
            "drinks": list(self.drinks),
            "items": list(self.items),
            "challenge_triggers": dict(self.challenge_triggers),
            "challenge_items": self.challenge_items(),
            "turn_count": turn_count,
            "events": events,
        }
        # Only observed post-midterm stats. A speculative lesson_week override,
        # missing readings or an unverified past score cannot support a forecast.
        if (lesson_week is None and self.difficulty == "legend" and self.midterm_result
                and self.midterm_week < week <= self.total_weeks and not self.post_produce
                and all(self.stats.get(k) == v and v != 100 for k, v in eval_stats.items())):
            verified = growth.validated(self.growth_reading, self.idol)
            cfg["forecast"] = {**self.midterm_result, "growth_pct": verified["growth_pct"] if verified else None}
        if espec is not None and espec.curve:
            cfg["mults"] = espec.score_mults(
                float(eval_stats.get("vo", 0)),
                float(eval_stats.get("da", 0)),
                float(eval_stats.get("vi", 0)),
            )
        _attach_loadout_battle_policy(cfg, self)
        return cfg

    def note_rest(self, kind: Any) -> None:
        """Record this week as a 休む week when the confirmed schedule tile is a rest (once per week)."""
        if kind == "rest" and self.week not in self.rest_weeks:
            self.rest_weeks.append(self.week)
        elif kind == "class":
            self.note_school_week()

    def lesson_limit_up(self) -> int:
        # Never count merely recommended items as equipped on a resumed run.
        return slot20.challenge_lesson_limit(self.challenge_items())

    def challenge_items(self) -> list[str]:
        """Only equipped items can contribute to an exam or a rival forecast."""
        if self.difficulty != "legend":
            return []
        # A resumed setup can hold only the first scan's two items. A later pile read
        # can recover the third. Never count duplicates or combine contradictory sets.
        equipped = [n for n in dict.fromkeys(self.setup_challenge_equipped) if n in slot20.CHALLENGE_ITEMS]
        return _known_challenge_items(equipped, self.items)

    def _advance_challenge(self, event: str) -> None:
        items = self.challenge_items()
        # Keep counting acquisitions before a resumed run's first inventory read.
        # A recommendation alone never supplies a buff or raises a rival line.
        if not items and self.difficulty == "legend":
            items = _recommended_challenge_p_items(self)
        if not items:
            return
        try:
            out = produce_pick.challenge_triggers(
                items, self.challenge_triggers, event=event, deck_len=len(self.deck)
            )
        except (AttributeError, TypeError, ValueError) as e:  # an older libgk_py.so without the binding
            log.warning("challenge triggers unavailable: %s", e)
            return
        self.challenge_triggers = {k: int(out[k]) for k in ("cards_acquired", "slot1", "school_end", "every3")}

    def note_card_acquired(self) -> None:
        """A card joined the deck (call after adding it): the 17-card and every-3-cards items may fire."""
        self._advance_challenge("card")

    def note_school_week(self) -> None:
        """A 授業 week was taken (once per week): the 授業 item may fire."""
        week = self.week
        if week in self.school_weeks and self.difficulty == "legend":
            # Both early classes can read W1. A card reward after a prior confirmation
            # distinguishes the next class from a repeated SELECT on the same one.
            history = self.prior_history + self.history
            last = next((i for i, e in reversed(list(enumerate(history)))
                         if e.get("screen") == "week_schedule" and e.get("planned_tap")
                         and (e.get("recommendation") or {}).get("kind") == "confirm_selected"), None)
            if (last is not None and history[last].get("week") == week
                    and any(e.get("screen") == "card_pick" and e.get("planned_tap")
                            and (e.get("recommendation") or {}).get("action") == "confirm_card"
                            for e in history[last + 1:])
                    and (produce_master.week_schedule(week + 1) or {}).get("steps") == ["school"]):
                week += 1
        if week not in self.school_weeks:
            self.school_weeks.append(week)
            self._advance_challenge("school")

    def rival_mult(self) -> float:
        """Rival score scaling from the Challenge triggers so far (1.0 without items), as the emulator's."""
        items = self.challenge_items()
        if not items:
            return 1.0
        try:
            return float(produce_pick.challenge_triggers(items, self.challenge_triggers)["rival_mult"])
        except (AttributeError, TypeError, ValueError) as e:
            log.warning("challenge triggers unavailable: %s", e)
            return 1.0

    def rests_left(self) -> int:
        """休む uses left: masterdata `max_refresh_count` minus the weeks a rest was confirmed."""
        return max(0, _legend_max_refresh() - len(self.rest_weeks))

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "scenario": self.scenario,
            "difficulty": self.difficulty,
            "idol": self.idol,
            "plan": self.plan,
            "known_plan": self.known_plan,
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
            "pending_drink_replace": self.pending_drink_replace,
            "drinks": list(self.drinks),
            "custom_cards": {str(k): dict(v) for k, v in self.custom_cards.items()},
            "custom_card_slots": {k: list(v) for k, v in self.custom_card_slots.items()},
            "custom_receipts": {k: dict(v) for k,v in self.custom_receipts.items()},
            "tokubetsu_customize_count": self.tokubetsu_customize_count,
            "consult_upgrade_count": self.consult_upgrade_count,
            "consult_delete_count": self.consult_delete_count,
            "rest_weeks": list(self.rest_weeks),
            "challenge_triggers": dict(self.challenge_triggers),
            "setup_challenge_equipped": list(self.setup_challenge_equipped),
            "growth_reading": growth.validated(self.growth_reading, self.idol),
            "school_weeks": list(self.school_weeks),
            "week_completed": self.week_completed,
            "last_battle_spec": self.last_battle_spec,
            "battle_items_verified": bool(self.battle_items_verified),
            "terminal_version": self.terminal_version,
            "terminal_setup": self.terminal_setup,
            "campaign_origin": self.campaign_origin,
            "weekly_forecasts": list(self.weekly_forecasts),
            # An archive predating lineage lists has no claim to a complete,
            # empty ancestry. Preserve absence when reserializing that file.
            **({} if self._legacy_lineage and not self.campaign_sources and not self.campaign_parent
               else {"campaign_parent": self.campaign_parent, "campaign_sources": list(self.campaign_sources)}),
            "resume_evidence": self.resume_evidence,
            "offer_rerolls_used": self.offer_rerolls_used,
            "offer_rerolls_page": self.offer_rerolls_page,
            "final_visit_confirmed": self.final_visit_confirmed,
            "slot20_done": dict(self.slot20_done),
            "setup_rental_picked": self.setup_rental_picked,
            "setup_rental_filter_toggled": self.setup_rental_filter_toggled,
            "setup_rental_target": dict(self.setup_rental_target) if isinstance(self.setup_rental_target, Mapping) else None,
            "setup_rental_fallbacks": [dict(fb) for fb in self.setup_rental_fallbacks if isinstance(fb, Mapping)],
            "setup_rental_allow_fallback": self.setup_rental_allow_fallback,
            "setup_rental_actual": dict(self.setup_rental_actual) if isinstance(self.setup_rental_actual, Mapping) else None,
            "setup_rental_verified": self.setup_rental_verified,
            "setup_challenge_items_done": self.setup_challenge_items_done,
            "midterm_result": self.midterm_result,
            "final_retries_used": self.final_retries_used,
            "final_rank": self.final_rank,
            "final_score": self.final_score,
            "memory_generated": self.memory_generated,
            "post_produce": self.post_produce,
            "history": list(self.history),
            "guard_audit": list(self.guard_audit),
            "guard_block": self.guard_block,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ProduceState:
        """Restore a persisted `ProduceState` from `to_dict()` JSON."""
        raw_stats = raw.get("stats")
        stats = (
            {str(k): int(v) for k, v in raw_stats.items()}
            if isinstance(raw_stats, Mapping)
            else {"vo": 100, "da": 100, "vi": 100}
        )
        raw_weights = raw.get("stat_weights")
        stat_weights = (
            {str(k): float(v) for k, v in raw_weights.items()}
            if isinstance(raw_weights, Mapping)
            else {"vo": 1.0, "da": 1.0, "vi": 1.0}
        )
        raw_custom = raw.get("custom_cards")
        custom_cards = (
            {str(k): dict(v) for k, v in raw_custom.items() if isinstance(v, Mapping)}
            if isinstance(raw_custom, Mapping)
            else {}
        )
        st = cls(
            run_id=str(raw.get("run_id") or "restored"),
            scenario=str(raw.get("scenario") or DEFAULT_SCENARIO),
            difficulty=str(raw.get("difficulty") or DEFAULT_DIFFICULTY),
            idol=str(raw.get("idol") or ""),
            plan=str(raw.get("plan") or ""),
            specialty=str(raw.get("specialty") or ""),
            family=str(raw.get("family") or ""),
            dry_run=bool(raw.get("dry_run", True)),
            status=str(raw.get("status") or "running"),
            started_at=float(raw.get("started_at") or time.time()),
            updated_at=float(raw.get("updated_at") or time.time()),
            week=int(raw.get("week") or 1),
            total_weeks=int(raw.get("total_weeks") or LEGEND_TOTAL_WEEKS),
            midterm_week=int(raw.get("midterm_week") or LEGEND_MIDTERM_WEEK),
            weeks_remaining=(
                int(raw["weeks_remaining"]) if raw.get("weeks_remaining") is not None else None
            ),
            weeks_to_exam=(
                int(raw["weeks_to_exam"]) if raw.get("weeks_to_exam") is not None else None
            ),
            stamina=int(raw.get("stamina") if raw.get("stamina") is not None else 30),
            max_stamina=int(raw.get("max_stamina") if raw.get("max_stamina") is not None else 40),
            p_points=int(raw.get("p_points") or 0),
            stats=stats,
            stat_weights=stat_weights,
            deck=[str(c) for c in (raw.get("deck") or ())],
            items=[str(it) for it in (raw.get("items") or ())],
            pending_drink_replace=raw.get("pending_drink_replace"),
            drinks=[str(d) for d in (raw.get("drinks") or ())],
            custom_cards=custom_cards,
            custom_receipts={k:dict(v) for k,v in raw["custom_receipts"].items()
                             if k in custom_cards and isinstance(v, Mapping) and v.get("variant")==custom_cards[k]
                             and v.get("slot")== (raw.get("custom_card_slots") or {}).get(k)
                             and type(v.get("copies")) is int and v["copies"] > 0}
                            if isinstance(raw.get("custom_receipts"), Mapping) and
                               isinstance(raw.get("custom_card_slots"),Mapping) else {},
            custom_card_slots={k: list(v) for k,v in (raw.get("custom_card_slots") or {}).items()
                               if k in custom_cards and isinstance(v, list) and len(v)==2
                               and all(type(i) is int and i>=0 for i in v)}
                              if isinstance(raw.get("custom_card_slots"), Mapping) else {},
            tokubetsu_customize_count=int(raw.get("tokubetsu_customize_count") or 0),
            consult_upgrade_count=int(raw.get("consult_upgrade_count") or 0),
            consult_delete_count=int(raw.get("consult_delete_count") or 0),
            rest_weeks=[int(w) for w in (raw.get("rest_weeks") or ())],
            setup_challenge_equipped=list(raw.get("setup_challenge_equipped") or ()),
            growth_reading=growth.validated(raw.get("growth_reading"), str(raw.get("idol") or "")),
            challenge_triggers={str(k): int(v) for k, v in (raw.get("challenge_triggers") or {}).items()},
            school_weeks=[int(w) for w in (raw.get("school_weeks") or ())],
            week_completed=(
                int(raw["week_completed"]) if raw.get("week_completed") is not None else None
            ),
            midterm_result=dict(raw["midterm_result"]) if isinstance(raw.get("midterm_result"), Mapping) else None,
            final_retries_used=int(raw.get("final_retries_used", 0) or 0),
            terminal_version=int(raw.get("terminal_version", 0)),
            terminal_setup=raw.get("terminal_setup"),
            campaign_origin=str(raw["campaign_origin"]) if raw.get("campaign_origin") else None,
            campaign_parent=str(raw["campaign_parent"]) if raw.get("campaign_parent") else None,
            weekly_forecasts=produceweb.merge_weekly_forecasts(raw.get("weekly_forecasts")),
            campaign_sources=list(raw.get("campaign_sources") or ()),
            _legacy_lineage="campaign_sources" not in raw and "campaign_parent" not in raw,
            resume_evidence=dict(raw["resume_evidence"]) if raw.get("resume_evidence") else None,
            offer_rerolls_used=int(raw.get("offer_rerolls_used") or 0),
            offer_rerolls_page=int(raw.get("offer_rerolls_page") or 0),
            final_visit_confirmed=bool(raw.get("final_visit_confirmed")),
            slot20_done=dict(raw.get("slot20_done") or {}),
            setup_rental_picked=bool(raw.get("setup_rental_picked")),
            setup_rental_filter_toggled=bool(raw.get("setup_rental_filter_toggled")),
            setup_rental_target=(
                dict(raw["setup_rental_target"])
                if isinstance(raw.get("setup_rental_target"), Mapping)
                else None
            ),
            setup_rental_fallbacks=[
                dict(fb) for fb in (raw.get("setup_rental_fallbacks") or ()) if isinstance(fb, Mapping)
            ],
            setup_rental_allow_fallback=bool(raw.get("setup_rental_allow_fallback")),
            setup_rental_actual=(
                dict(raw["setup_rental_actual"])
                if isinstance(raw.get("setup_rental_actual"), Mapping)
                else None
            ),
            setup_rental_verified=bool(raw.get("setup_rental_verified")),
            setup_challenge_items_done=bool(raw.get("setup_challenge_items_done")),
            last_battle_spec=(
                dict(raw["last_battle_spec"])
                if isinstance(raw.get("last_battle_spec"), Mapping)
                else None
            ),
            final_rank=str(raw["final_rank"]) if raw.get("final_rank") is not None else None,
            final_score=int(raw["final_score"]) if raw.get("final_score") is not None else None,
            memory_generated=bool(raw.get("memory_generated", False)),
            post_produce=bool(raw.get("post_produce", False)),
            history=[dict(h) for h in (raw.get("history") or ()) if isinstance(h, Mapping)],
            guard_audit=[dict(a) for a in (raw.get("guard_audit") or ()) if isinstance(a, Mapping)],
            guard_block=(
                dict(raw["guard_block"])
                if isinstance(raw.get("guard_block"), Mapping)
                else None
            ),
        )
        # Initializing a new run seeds an idol signature and default weights.
        # A checkpoint's explicit inventory and weights take precedence, even
        # for a deliberately empty item list or a uniform distribution.
        if "items" in raw:
            st.items = [str(item) for item in raw["items"] or ()]
        st.battle_items_verified = bool(raw.get("battle_items_verified", False))
        if "deck" in raw:
            st.deck = [str(card) for card in raw["deck"] or ()]
        if isinstance(raw_weights, Mapping):
            st.stat_weights = stat_weights
        # Runs saved before `known_plan` existed: a plan restored next to an idol was the idol's.
        st.known_plan = str(raw["known_plan"] or "") if "known_plan" in raw else (st.plan if st.idol else "")
        return st


def make_run_id(scenario: str = DEFAULT_SCENARIO, idol: str = "", difficulty: str = DEFAULT_DIFFICULTY) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safe_idol = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff-]+", "_", idol.strip()) if idol else "auto"
    safe_scen = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff-]+", "_", scenario.strip()) or DEFAULT_SCENARIO
    safe_diff = re.sub(r"[^\w-]+", "_", difficulty.strip().lower()) or DEFAULT_DIFFICULTY
    return f"{stamp}-{safe_scen}-{safe_diff}-{safe_idol}"


def runs_dir(data_dir: Path) -> Path:
    return _runs_dir(data_dir, mkdir=True)


def save_run(data_dir: Path, state: ProduceState, event: dict[str, Any] | None = None) -> Path:
    """Persist structured produce run JSON (and optional JSONL event row) under `$GK_DATA/produce/runs/`."""
    state.updated_at = time.time()
    out_dir = runs_dir(data_dir)
    json_path = out_dir / f"{state.run_id}.json"
    tmp_path = out_dir / f".{state.run_id}.json.tmp"
    snapshot = state.to_dict()
    tmp_path.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp_path.replace(json_path)
    owner = getattr(state, "_evidence", None)
    recorder = owner() if owner else None
    if recorder is not None and recorder.state is state:
        recorder.checkpoint(snapshot, event)
    if event is not None:
        jsonl_path = out_dir / f"{state.run_id}.jsonl"
        with jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
    return json_path


def _data_dir_for(r: Any) -> Path:
    svc = getattr(r, "service", None)
    cfg = getattr(svc, "cfg", None)
    if cfg is not None and getattr(cfg, "data", None) is not None:
        return Path(cfg.data)
    return Path(os.environ.get("GK_DATA", "data"))


def _count_guard_blocks(state: ProduceState) -> int:
    audit_blocks = sum(
        1
        for entry in state.guard_audit
        if isinstance(entry, Mapping)
        and (entry.get("decision") == "block" or entry.get("event") == "guard_blocked")
    )
    flag_block = 1 if (state.guard_block or state.status == "guard_blocked") else 0
    return max(audit_blocks, flag_block)


def _compact_recommendation(rec: Any) -> dict[str, Any] | None:
    """Trim heavy ranked/options lists for compact recent-step timeline entries."""
    if not isinstance(rec, Mapping):
        return None
    out: dict[str, Any] = {}
    for k, v in rec.items():
        if k in ("ranked", "options"):
            continue
        if k == "best" and isinstance(v, Mapping):
            out[k] = {
                bk: bv
                for bk, bv in v.items()
                if bk not in ("ranked", "options")
            }
        else:
            out[k] = v
    return out


def _compact_recent_step(ev: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in ("ts", "step", "event", "screen", "week", "category", "matched_text", "reason", "label", "wait_kind", "error"):
        if ev.get(k) is not None:
            out[k] = ev[k]
    tap = ev.get("planned_tap")
    if isinstance(tap, Mapping):
        out["planned_tap"] = {
            k: tap[k] for k in ("label", "reason") if tap.get(k) is not None
        }
    if ev.get("drink_reserve"):
        out["drink_reserve"] = ev["drink_reserve"]
    rec = _compact_recommendation(ev.get("recommendation"))
    if rec:
        out["recommendation"] = rec
    return out


def build_live_payload(
    state: ProduceState,
    *,
    active: bool,
    screen: str | None = None,
    step: int | None = None,
    recommendation: Mapping[str, Any] | None = None,
    planned_tap: Mapping[str, Any] | None = None,
    in_battle: bool = False,
    max_recent: int = 25,
) -> dict[str, Any]:
    """Build a compact `produce` bus payload for the web console's live Produce panel."""
    last_ev = state.history[-1] if state.history else None
    eff_step = step
    if eff_step is None:
        eff_step = int(last_ev.get("step") or 0) if isinstance(last_ev, Mapping) else 0
    eff_screen = screen
    if eff_screen is None and isinstance(last_ev, Mapping):
        eff_screen = last_ev.get("screen")
    eff_rec = recommendation
    if eff_rec is None and isinstance(last_ev, Mapping) and isinstance(last_ev.get("recommendation"), Mapping):
        eff_rec = last_ev["recommendation"]
    eff_tap = planned_tap
    if eff_tap is None and isinstance(last_ev, Mapping) and isinstance(last_ev.get("planned_tap"), Mapping):
        eff_tap = last_ev["planned_tap"]
    eff_term = last_ev.get("terminal") if isinstance(last_ev, Mapping) and isinstance(last_ev.get("terminal"), Mapping) else None

    tail = (state.prior_history[-max_recent:] + state.history[-max_recent:])[-max_recent:]
    recent = [_compact_recent_step(ev) for ev in tail if isinstance(ev, Mapping)]
    return {
        "active": bool(active),
        "updated": time.time(),
        "run_id": state.run_id,
        "campaign_origin": state.campaign_origin,
        "campaign_parent": state.campaign_parent,
        "weekly_forecasts": list(state.weekly_forecasts),
        "campaign_sources": list(state.campaign_sources),
        "resume_evidence": state.resume_evidence,
        "status": state.status,
        "dry_run": bool(state.dry_run),
        "scenario": state.scenario,
        "difficulty": state.difficulty,
        "idol": state.idol,
        "plan": state.plan,
        "specialty": state.specialty,
        "week": int(state.week),
        "total_weeks": int(state.total_weeks),
        "midterm_week": int(state.midterm_week),
        "weeks_remaining": state.weeks_remaining,
        "weeks_to_exam": state.weeks_to_exam,
        "stats": {
            "vo": int(state.stats.get("vo", 0)),
            "da": int(state.stats.get("da", 0)),
            "vi": int(state.stats.get("vi", 0)),
        },
        "stat_weights": {
            "vo": round(float(state.stat_weights.get("vo", 1.0)), 3),
            "da": round(float(state.stat_weights.get("da", 1.0)), 3),
            "vi": round(float(state.stat_weights.get("vi", 1.0)), 3),
        },
        "stamina": state.stamina,
        "max_stamina": state.max_stamina,
        "p_points": state.p_points,
        "deck": list(state.deck),
        "items": list(state.items),
        "drinks": list(state.drinks),
        "guard_blocks": _count_guard_blocks(state),
        "guard_block": dict(state.guard_block) if isinstance(state.guard_block, Mapping) else None,
        "in_battle": bool(in_battle),
        "screen": eff_screen,
        "step": int(eff_step),
        "recommendation": dict(eff_rec) if isinstance(eff_rec, Mapping) else None,
        "planned_tap": dict(eff_tap) if isinstance(eff_tap, Mapping) else None,
        "terminal": dict(eff_term) if isinstance(eff_term, Mapping) else None,
        "recent_steps": recent,
        "final_rank": state.final_rank,
        "final_score": state.final_score,
    }


async def _emit_produce_live(
    r: Any,
    state: ProduceState,
    *,
    active: bool,
    screen: str | None = None,
    step: int | None = None,
    recommendation: Mapping[str, Any] | None = None,
    planned_tap: Mapping[str, Any] | None = None,
    in_battle: bool = False,
) -> dict[str, Any]:
    """Publish a `produce` bus update without ever raising or slowing down the loop."""
    payload = build_live_payload(
        state,
        active=active,
        screen=screen,
        step=step,
        recommendation=recommendation,
        planned_tap=planned_tap,
        in_battle=in_battle,
    )
    state._weekly_payload = payload
    svc = getattr(r, "service", None)
    send = getattr(svc, "send", None)
    if callable(send):
        try:
            await send(envelope(PRODUCE_LIVE_TOPIC, payload))
        except Exception:
            log.exception("produce live: send")
    return payload


async def _publish_battle_inventory(r, state, names, source):
    """Refresh display from verified battle evidence without mutating the campaign inventory."""
    if source not in ("toolbar", "confirmed_use"):
        return
    payload = dict(getattr(state, "_weekly_payload", None) or build_live_payload(state, active=True))
    payload.update(drinks=[resolve.rules_canonical("drink", n) or n for n in names], in_battle=True,
                   drink_observation=source, stats=dict(state.stats), updated=time.time())
    state._weekly_payload = payload
    send = getattr(getattr(r, "service", None), "send", None)
    if callable(send):
        await send(envelope(PRODUCE_LIVE_TOPIC, payload))


# ───────────────────────────── recommendation engine glue ─────────────────────────────

def _pick_eval_dict(ev: produce_pick.PickEval) -> dict[str, Any]:
    return {
        **produce_pick.forecast_fields(ev),
        "candidate": ev.candidate,
        "mean_score": round(ev.mean_score, 2),
        "delta_vs_base": round(ev.delta_vs_base, 2),
        "win_rate_vs_base": round(ev.win_rate_vs_base, 4),
        "se": round(ev.se, 2),
    }


def _drink_eval_dict(ev: produce_pick.DrinkPickEval) -> dict[str, Any]:
    return {
        **produce_pick.forecast_fields(ev),
        "candidate": ev.candidate,
        "mean_score": round(ev.mean_score, 2),
        "delta_vs_base": round(ev.delta_vs_base, 2),
        "win_rate_vs_base": round(ev.win_rate_vs_base, 4),
        "se": round(ev.se, 2),
        "replace_slot": ev.replace_slot,
        "replaced": ev.replaced,
        "resulting_drinks": list(ev.resulting_drinks),
    }


def _event_state(state: ProduceState) -> dict[str, Any]:
    return {
        "stamina": state.stamina, "max_stamina": state.max_stamina, "p_points": state.p_points,
        "drinks_count": len(state.drinks), "max_drinks": produce_pick.DEFAULT_MAX_DRINK_SLOTS,
        "stats": state.stats, "stat_weights": state.stat_weights, "stat_cap": LEGEND_STAT_CAPS["vo"],
        "week": state.week, "plan": state.known_plan or None, "family": state.family,
    }


def _event_rows(choices: Sequence[El], ranked: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for row in ranked:
        choice = choices[row["choice_index"]]
        row.update(
            kind="event", target=choice.text, available=choice.state != "dim",
            reason=row.get("effect_summary") or "Unknown effect",
        )
    return ranked


def _event_options(
    choices: Sequence[El],
    state: ProduceState,
    tooltips: Mapping[int, str] | None,
) -> list[dict[str, Any]]:
    supported = state.scenario == DEFAULT_SCENARIO and state.difficulty == DEFAULT_DIFFICULTY
    ranked = produce_pick.rank_event_choices(
        [{"text": _clean(el.text), "tooltip": (tooltips or {}).get(i)} for i, el in enumerate(choices)],
        _event_state(state), data=None if supported else {},
    )
    return _event_rows(choices, ranked)


def _separate_class_cost(v: View, ev: EventScreen, st: ProduceState) -> View:
    """A disabled cost badge on the selected answer can merge into the preview tooltip."""
    if not ev.selected_choice:
        return v
    if any(_clean(e.text) == "授業" for e in v.elements):
        event_kind, pat, field = "school", r"-[0-9]+", "stamina_cost"
    elif any(_clean(e.text) in ("おでかけ", "お出かけ") for e in v.elements):
        event_kind, pat, field = "activity", r"[Pp]-[0-9]+", "p_point_cost"
    else:
        return v
    choice = ev.selected_choice
    badges = [e for e in v.all("button") if e.state == "dim" and re.fullmatch(pat, _clean(e.text))
              and choice.box[0] <= e.centre[0] <= choice.box[0]+choice.box[2]
              and abs(e.centre[1]-choice.box[1]) < e.box[3]]
    if len(badges) != 1:
        return v
    badge = badges[0]
    trial = View([e for e in v.elements if e is not badge], v.ts)
    revised = parse_event_screen(trial)
    if revised.selected_choice != choice or revised.choices != ev.choices:
        return v
    rows = (produce_master.load_hajime_legend() or {}).get("events", {}).get("suggestions", [])
    costs = {row.get(field) for row in rows if row.get("kind") == event_kind
             and row.get("plan") in (None, st.plan, "フリー")
             and _clean("".join(row.get("lines", []))) == _clean(revised.tooltip_text or "")}
    ct = _clean(badge.text)
    expected = -int(ct) if event_kind == "school" else int(ct.split("-", 1)[1])
    return trial if costs == {expected} else v


_EVENT_LEADING_ICON_PUNCT = "「」『』|｜§ß•・●○◆◇■□△▲▼▽☆★♪♫"
_CHOICE_ICON_CHARS = frozenset(_EVENT_LEADING_ICON_PUNCT + "()[]<>日县区田目口ロ因回月且白自貝具百申由甲四皿円国図団園以〇◯◎◉")
_CHOICE_DIGIT_UNITS = ("回", "位", "個", "%", "倍", "枚", "人", "タ", "周", "P", "pt", "点", "話", "章", "週")
_CHOICE_COST_BADGE_RE = re.compile(r"^[Pp]?[-−+]\d{1,3}$")


def _converge_choice_icon_prefix(prev_text: str, cur_text: str) -> str | None:
    """Strip circular icon glyph OCR noise (`日」`, `县`, `2`), merged cost badges (`-80`, `P-80`), and Latin diacritic jitter (`Š`->`S`) on a shared choice label."""
    a = ocr_norm.fold_latin_diacritics(_clean(prev_text))
    b = ocr_norm.fold_latin_diacritics(_clean(cur_text))
    if not a or not b:
        return None
    if a == b:
        return a
    limit = min(len(a), len(b))
    suf = 0
    while suf < limit and a[-(suf + 1)] == b[-(suf + 1)]:
        suf += 1
    pa, pb = a[:len(a) - suf], b[:len(b) - suf]
    shared = a[len(a) - suf:] if suf else ""
    if suf < 3:
        return None
    da = any(ch.isdigit() for ch in pa)
    db = any(ch.isdigit() for ch in pb)
    if da and db:
        return None
    if (da or db) and (
        shared[0].isdigit()
        or any(
            shared.lower().startswith("pt") if unit == "pt" else shared.startswith(unit)
            for unit in _CHOICE_DIGIT_UNITS
        )
    ):
        return None
    cost_a = bool(_CHOICE_COST_BADGE_RE.fullmatch(pa))
    cost_b = bool(_CHOICE_COST_BADGE_RE.fullmatch(pb))
    if cost_a != cost_b:
        other = pb if cost_a else pa
        has_jp = any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in shared)
        if (
            has_jp
            and len(other) <= 2
            and all(ch.isascii() or ch in _CHOICE_ICON_CHARS for ch in other)
        ):
            return shared
        return None
    if len(pa) > 2 or len(pb) > 2 or suf * 2 < max(len(a), len(b)):
        return None
    if not (
        all(ch.isascii() or ch in _CHOICE_ICON_CHARS for ch in pa)
        and all(ch.isascii() or ch in _CHOICE_ICON_CHARS for ch in pb)
    ):
        return None
    if (da and len(pa) > 1) or (db and len(pb) > 1):
        return None
    return shared


def _stabilize_event_review(
    v: View,
    ev: EventScreen,
    prior: Mapping[str, Any] | None,
) -> tuple[View, Mapping[str, Any] | None]:
    """Converge matching choices whose leading icon or cost-badge OCR drifted between preview taps."""
    if not isinstance(prior, Mapping) or not isinstance(prior.get("labels"), list) or len(prior["labels"]) != len(ev.choices):
        return v, prior
    new_prior_labels = list(prior["labels"])
    repl: dict[int, str] = {}
    changed = False
    for idx, (prev_lbl, choice) in enumerate(zip(prior["labels"], ev.choices)):
        prev_s = str(prev_lbl)
        conv = _converge_choice_icon_prefix(prev_s, choice.text)
        if conv is not None and _clean(prev_s) != _clean(choice.text):
            new_prior_labels[idx] = conv
            repl[id(choice)] = conv
            changed = True
    if changed:
        decide_prior = {**prior, "labels": new_prior_labels}
        decide_v = View([replace(e, text=repl[id(e)]) if id(e) in repl else e for e in v.elements], v.ts)
        return decide_v, decide_prior
    return v, prior


def _event_choice_folded_key(text: str) -> str:
    return ocr_norm.fold_jp_ocr(_clean(text).lstrip(_EVENT_LEADING_ICON_PUNCT))


def _event_labels_ocr_similar(a: str, b: str) -> bool:
    """Mirror `gk_produce_ui::screen::ocr_similar` to detect false-positive same-frame collisions."""
    ca, cb = _clean(a), _clean(b)
    if "".join(ch for ch in ca if ch.isascii() and ch.isdigit()) != "".join(
        ch for ch in cb if ch.isascii() and ch.isdigit()
    ):
        return False
    fa, fb = ocr_norm.fold_jp_ocr(ca), ocr_norm.fold_jp_ocr(cb)
    if not fa or not fb:
        return False
    if fa == fb:
        return True
    min_len, max_len = min(len(fa), len(fb)), max(len(fa), len(fb))
    if max_len < 5 or min_len < 4:
        return False
    dist = customs.edit_distance(fa, fb)
    return (max_len <= 8 and dist <= 1) or (
        max_len >= 9 and dist <= 2 and SequenceMatcher(None, fa, fb).ratio() >= 0.80
    )


def _disambiguate_similar_event_choices(
    v: View,
    ev: EventScreen,
    prior: Mapping[str, Any] | None,
) -> tuple[View, Mapping[str, Any] | None, dict[int, str]]:
    """Disambiguate genuinely distinct sibling event choices that collide under fuzzy `ocr_similar`.

    Rust `gk_produce_ui::event::decide` applies cross-frame `ocr_similar` (up to 2 edits on
    length >= 9) to detect duplicate choice rows on the same frame, which false-triggers on
    template-sharing Japanese dialogue options (e.g. `倉本さんのような子ですね` vs
    `氷渡さんのような子ですね`).

    Fail-closed: only tags choices when there is no ambiguous selection, no disabled selected
    choice, all choices are vertically separated with non-empty pairwise-distinct folded keys,
    and re-parsing the tagged view preserves the exact choice list.
    """
    choices = ev.choices
    n = len(choices)
    if n < 2:
        return v, prior, {}
    if sum(1 for c in choices if c.state == "primary") > 1:
        return v, prior, {}
    if ev.selected_choice is not None and ev.selected_choice.state == "dim":
        return v, prior, {}

    cur_keys = [_event_choice_folded_key(c.text) for c in choices]
    if any(not k for k in cur_keys) or len(set(cur_keys)) != n:
        return v, prior, {}
    for i in range(n):
        for j in range(i + 1, n):
            min_h = min(choices[i].box[3], choices[j].box[3])
            if abs(choices[i].centre[1] - choices[j].centre[1]) < min_h * 0.5:
                return v, prior, {}

    prior_labels: list[str] | None = None
    if isinstance(prior, Mapping) and isinstance(prior.get("labels"), list) and len(prior["labels"]) == n:
        cand_prior = [str(lbl) for lbl in prior["labels"]]
        prior_keys = [_event_choice_folded_key(lbl) for lbl in cand_prior]
        if any(not k for k in prior_keys) or len(set(prior_keys)) != n:
            return v, prior, {}
        prior_labels = cand_prior

    colliding: set[int] = set()
    for i in range(n):
        for j in range(i + 1, n):
            if _event_labels_ocr_similar(choices[i].text, choices[j].text) or (
                prior_labels is not None and _event_labels_ocr_similar(prior_labels[i], prior_labels[j])
            ):
                colliding.add(i)
                colliding.add(j)
    if not colliding:
        return v, prior, {}

    tags = {i: f"#{i + 1}" for i in sorted(colliding)}
    repl = {id(choices[i]): f"{choices[i].text}{tag}" for i, tag in tags.items()}
    tagged_v = View([replace(e, text=repl[id(e)]) if id(e) in repl else e for e in v.elements], v.ts)
    parsed_tagged = parse_event_screen(tagged_v)
    if len(parsed_tagged.choices) != n or any(
        abs(a.centre[1] - b.centre[1]) >= 0.001 for a, b in zip(parsed_tagged.choices, choices)
    ):
        return v, prior, {}

    tagged_prior = prior
    if prior_labels is not None and isinstance(prior, Mapping):
        tagged_prior = {
            **prior,
            "labels": [
                f"{lbl}{tags[i]}" if i in tags else lbl for i, lbl in enumerate(prior_labels)
            ],
        }
    return tagged_v, tagged_prior, tags


_SHORT_CHOICE_EXCLUDED_CHARS = frozenset(">»》<×✕+-/|()[]「」『』")


def _reconcile_short_primary_choice(
    v: View,
    ev: EventScreen,
    prior: Mapping[str, Any] | None,
) -> tuple[View, EventScreen, list[El] | None]:
    """Recover a selected primary choice pill whose OCR collapsed to 1 char (e.g. orange pill white text).

    Fail-closed: requires an active prior review with exactly one missing choice slot matching
    `prior["expected"]`, all surviving sibling labels matching `prior["labels"]`, exactly one
    unparsed 1-char `primary` button structurally aligned in the sibling choice stack, and
    folded-character corroboration against the expected prior label.
    """
    if (
        ev.selected_choice is not None
        or not ev.choices
        or not isinstance(prior, Mapping)
    ):
        return v, ev, None
    labels = prior.get("labels")
    expected = prior.get("expected")
    if (
        not isinstance(labels, list)
        or len(labels) != len(ev.choices) + 1
        or not isinstance(expected, int)
        or not (0 <= expected < len(labels))
    ):
        return v, ev, None
    enabled = prior.get("enabled")
    if isinstance(enabled, list) and len(enabled) == len(labels) and not enabled[expected]:
        return v, ev, None
    pill_siblings = [
        c for c in ev.choices
        if c.kind == "button" and c.box[0] < 0.18 and c.box[2] >= 0.50
    ]
    if not pill_siblings:
        return v, ev, None

    excluded_ids = {id(c) for c in ev.choices} | {
        id(el) for el in (ev.skip_el, ev.fast_forward_el, ev.advance_el) if el is not None
    }
    candidates: list[El] = []
    for el in v.elements:
        if id(el) in excluded_ids or el.kind != "button" or el.state != "primary":
            continue
        ct = _clean(el.text)
        if len(ct) != 1 or ct.isdigit() or ct in _SHORT_CHOICE_EXCLUDED_CHARS:
            continue
        bx, _, bw, bh = el.box
        cy = el.centre[1]
        if not (0.46 <= cy <= 0.78) or bx >= 0.18 or bw < 0.50:
            continue
        if not all(
            abs(bx - c.box[0]) <= 0.04
            and abs(bw - c.box[2]) <= 0.08
            and abs(bh - c.box[3]) <= 0.025
            for c in pill_siblings
        ):
            continue
        if any(abs(cy - c.centre[1]) < 0.055 for c in ev.choices):
            continue
        if not any(
            0.060 <= abs(cy - c.centre[1]) <= 0.100 or 0.140 <= abs(cy - c.centre[1]) <= 0.180
            for c in ev.choices
        ):
            continue
        candidates.append(el)
    if len(candidates) != 1:
        return v, ev, None

    cand = candidates[0]
    combined = sorted([*ev.choices, cand], key=lambda e: e.centre[1])
    slot_idx = combined.index(cand)
    if slot_idx != expected:
        return v, ev, None

    for idx, choice in enumerate(combined):
        if idx == slot_idx:
            continue
        prev_s = str(labels[idx])
        cur_s = choice.text
        if (
            _clean(prev_s) != _clean(cur_s)
            and ocr_norm.fold_jp_ocr(_clean(prev_s)) != ocr_norm.fold_jp_ocr(_clean(cur_s))
            and _converge_choice_icon_prefix(prev_s, cur_s) is None
        ):
            return v, ev, None

    missing_label = _clean(str(labels[slot_idx]))
    folded_ct = ocr_norm.fold_jp_ocr(_clean(cand.text))
    folded_missing = ocr_norm.fold_jp_ocr(missing_label)
    if len(missing_label) < 2 or len(folded_ct) != 1 or folded_ct not in folded_missing:
        return v, ev, None

    reconciled_v = View(
        [replace(e, text=missing_label) if e is cand else e for e in v.elements],
        v.ts,
    )
    reconciled_ev = parse_event_screen(reconciled_v)
    if (
        len(reconciled_ev.choices) != len(labels)
        or reconciled_ev.selected_choice is None
        or reconciled_ev.selected_choice not in reconciled_ev.choices
        or reconciled_ev.choices.index(reconciled_ev.selected_choice) != slot_idx
        or any(
            abs(a.centre[1] - b.centre[1]) >= 0.001
            for a, b in zip(reconciled_ev.choices, combined)
        )
    ):
        return v, ev, None
    return reconciled_v, reconciled_ev, combined


def _review_event(
    v: View,
    ev: EventScreen,
    st: ProduceState,
    result: dict[str, Any],
    *,
    deals: int = 32,
) -> None:
    """Only the immediately preceding event step can supply preview evidence."""
    previous = st.history[-1] if st.history else (st.prior_history[-1] if st.prior_history else {})
    prior = (previous.get("recommendation") or {}).get("review") if previous.get("screen") == "event_choice" else None
    v, ev, orig_choices = _reconcile_short_primary_choice(v, ev, prior)
    if orig_choices is not None:
        result["parsed"] = ev.to_dict()
    v = _separate_class_cost(v, ev, st)
    decide = getattr(_rust.load(), "produce_event_decision", None)
    if decide is None:
        result["recommendation"] = {"action": "wait_event_effects", "reason": "Event evaluator unavailable"}
        return
    stabilized_v, stabilized_prior = _stabilize_event_review(v, ev, prior)
    stabilized_ev = ev if stabilized_v is v else parse_event_screen(stabilized_v)
    decide_v, decide_prior, disambig_tags = _disambiguate_similar_event_choices(
        stabilized_v, stabilized_ev, stabilized_prior,
    )
    rec = decide(
        decide_v, json.dumps(_event_state(st)), st.scenario == DEFAULT_SCENARIO and st.difficulty == DEFAULT_DIFFICULTY,
        json.dumps(decide_prior) if decide_prior else None, produce_master._rust_master(),
    )
    if disambig_tags and isinstance(rec.get("review"), Mapping):
        review_labels = rec["review"].get("labels")
        if isinstance(review_labels, list):
            rec["review"] = {
                **rec["review"],
                "labels": [
                    str(lbl).removesuffix(disambig_tags[i]) if i in disambig_tags else lbl
                    for i, lbl in enumerate(review_labels)
                ],
            }
    result["recommendation"] = rec
    _event_rows(ev.choices, rec["ranked"])
    all_enabled_scored = (
        rec["action"] in ("preview_choice", "confirm_choice")
        and any(r.get("available") for r in rec["ranked"])
        and not any(r.get("score") is None for r in rec["ranked"] if r.get("available"))
    )
    if st.terminal_version and all_enabled_scored:
        from gk.agent import terminal

        event_kind = None
        if any(_clean(e.text) == "授業" for e in v.elements):
            event_kind = "school"
        elif any(_clean(e.text) in ("おでかけ", "お出かけ") for e in v.elements):
            event_kind = "activity"
        ev_decided = stabilized_ev
        review_raw = rec.get("review")
        if isinstance(review_raw, Mapping) and isinstance(review_raw.get("previews"), list) and len(review_raw["previews"]) == len(ev.choices):
            previews: list[str | None] = list(review_raw["previews"])
        else:
            if (
                isinstance(decide_prior, Mapping)
                and isinstance(decide_prior.get("previews"), list)
                and len(decide_prior["previews"]) == len(ev.choices)
            ):
                previews = list(decide_prior["previews"])
            else:
                previews = [None] * len(ev.choices)
            sel_i = (
                ev_decided.choices.index(ev_decided.selected_choice)
                if ev_decided.selected_choice in ev_decided.choices
                else None
            )
            if sel_i is not None and ev_decided.tooltip_text:
                previews[sel_i] = _clean(ev_decided.tooltip_text)
        try:
            term_res = terminal.event_choices(
                st,
                ev.choices,
                rec["ranked"],
                previews,
                deals,
                event_kind=event_kind,
            )
        except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
            result["recommendation"] = {
                "action": "wait_event_effects",
                "reason": f"campaign event unavailable: {exc}",
                "ranked": rec["ranked"],
            }
            return
        if term_res is not None:
            ordered_indices, eval_by_choice, term_report = term_res
            result["parsed"]["terminal"] = term_report
            by_idx = {int(r["choice_index"]): r for r in rec["ranked"]}
            reordered: list[dict[str, Any]] = []
            for c_idx in ordered_indices:
                row = dict(by_idx[c_idx])
                est = eval_by_choice[c_idx]
                row["score"] = round(float(est["mean_grade"]), 2)
                row["mean_grade"] = round(float(est["mean_grade"]), 2)
                row["delta_vs_base"] = round(float(est["delta_vs_base"]), 2)
                row["paired_se_vs_base"] = round(float(est["paired_se_vs_base"]), 2)
                row["win_rate_vs_base"] = round(float(est["win_rate_vs_base"]), 4)
                row["terminal"] = True
                reordered.append(row)
            for r in rec["ranked"]:
                if int(r["choice_index"]) not in eval_by_choice:
                    reordered.append(r)
            rec["ranked"] = reordered
            best_idx = ordered_indices[0]
            best_score = round(float(eval_by_choice[best_idx]["mean_grade"]), 2)
            selected_idx = ev.choices.index(ev.selected_choice) if ev.selected_choice in ev.choices else None
            rec["choice_index"] = best_idx
            rec["score"] = best_score
            if selected_idx == best_idx:
                rec["action"] = "confirm_choice"
                rec["review"] = None
                rec["reason"] = "Selected answer verified by terminal E[Eval]"
            else:
                if isinstance(review_raw, Mapping):
                    review_obj = dict(review_raw)
                    review_obj["expected"] = best_idx
                    review_obj["previews"] = previews
                else:
                    review_obj = {
                        "week": st.week,
                        "plan": st.resolve_plan() if hasattr(st, "resolve_plan") else st.plan,
                        "labels": [_clean(c.text) for c in ev_decided.choices],
                        "enabled": [c.state != "dim" for c in ev.choices],
                        "previews": previews,
                        "expected": best_idx,
                    }
                rec["action"] = "preview_choice"
                rec["review"] = review_obj
                rec["reason"] = "Select highest terminal E[Eval] answer for verification"
    if rec["action"] in ("preview_choice", "confirm_choice"):
        tap_choices = orig_choices if orig_choices is not None else ev.choices
        pick = tap_choices[rec["choice_index"]]
        rec["choice"] = ev.choices[rec["choice_index"]].text
        result["planned_tap"] = {
            "label": pick.text, "point": list(pick.centre),
            "reason": "confirm event choice (2nd tap)" if rec["action"] == "confirm_choice"
            else "preview event choice (1st tap)",
        }


def choose_event_option(
    choices: Sequence[El],
    state: ProduceState,
    *,
    tooltips: Mapping[int, str] | None = None,
    deals: int = 32,
) -> El | None:
    """A winner requires a score for every enabled answer."""
    rows = [r for r in _event_options(choices, state, tooltips) if r["available"]]
    if not rows or any(row["score"] is None for row in rows):
        return None
    if state.terminal_version and len(rows) >= 2:
        from gk.agent import terminal

        previews = [(tooltips or {}).get(i) for i in range(len(choices))]
        term_res = terminal.event_choices(state, choices, rows, previews, deals)
        if term_res is not None:
            ordered_indices, _, _ = term_res
            return choices[ordered_indices[0]]
    return choices[rows[0]["choice_index"]]


_choose_event_option = choose_event_option


def _reconcile_confirmed_upgrade(state: ProduceState, up_target: str) -> bool:
    """Apply a confirmed `upgrade_pick` to `state.deck` and increment `consult_upgrade_count`."""
    if state.upgrade_card(up_target):
        state.consult_upgrade_count += 1
        return True
    base_key = resolve.card_key(up_target).removesuffix("+")
    up_key = f"{base_key}+"
    db = rulelang.card_db()
    plan = state.resolve_plan()
    if (
        up_key in db
        and (not plan or slot20.plan_allows(plan, db[up_key].get("plan")))
        and state._deck_index(up_key) is None
    ):
        state.add_card(up_key)
        if state._deck_index(up_key) is not None:
            state.consult_upgrade_count += 1
            return True
    return False


def _filter_plan_legal_candidates(
    candidates: Sequence[OfferCandidate],
    plan: str | None,
    db: dict[str, Any],
    *,
    require_known: bool = False,
) -> tuple[list[OfferCandidate], set[str]]:
    """Drop impossible off-plan (and optionally unknown-catalog) icon misreads while recording them."""
    rejected: set[str] = set()
    kept: list[OfferCandidate] = []
    for c in candidates:
        entry = db.get(c.name) or db.get(resolve.card_key(c.name))
        if require_known and entry is None:
            rejected.add(c.name)
            continue
        if plan and not slot20.plan_allows(plan, (entry or {}).get("plan")):
            rejected.add(c.name)
            continue
        kept.append(c)
    return kept, rejected


def _picker_eval_state_cfg(
    st: ProduceState,
    visible_cands: Sequence[OfferCandidate],
    *,
    sync_threshold: int = 6,
    filtered: bool = False,
) -> dict[str, Any]:
    """A filtered grid is a list of possible actions, never proof of a smaller deck."""
    visible_names = [c.name for c in visible_cands if c.name]
    if (not filtered and len(visible_names) >= max(sync_threshold, len(st.deck))
            and (not st.campaign_parent or not Counter(st.deck) - Counter(visible_names))):
        st.deck = list(visible_names)
    cfg = st.to_state_cfg()
    eval_deck = list(cfg.get("deck") or ())
    # Match known copies one-to-one. A visible upgrade can explain an old base card,
    # but a missing + on a tile must not erase a known upgrade in persistent state.
    remaining = Counter(resolve.card_key(c) for c in eval_deck)
    missing = []
    for name in visible_names:
        key = resolve.card_key(name)
        if remaining[key]:
            remaining[key] -= 1
        else:
            missing.append(name)
    locked_instances = set((cfg.get("custom_instances") or {}).keys())
    for name in missing:
        base = resolve.card_key(_base_card_name(name))
        replace = next(
            (
                i for i, c in enumerate(eval_deck)
                if remaining[resolve.card_key(c)]
                and resolve.card_key(_base_card_name(c)) == base
                and str(i) not in locked_instances
            ),
            None,
        )
        if replace is None:
            if not any(remaining[resolve.card_key(c)] and resolve.card_key(_base_card_name(c)) == base
                       for c in eval_deck):
                eval_deck.append(name)
        else:
            remaining[resolve.card_key(eval_deck[replace])] -= 1
            # A missing + on a tile icon must never downgrade a known upgrade in persistent state.
            if name.endswith("+") or not eval_deck[replace].endswith("+"):
                eval_deck[replace] = name
    cfg["deck"] = eval_deck
    return cfg


def _is_support_passive_toast(v: View) -> bool:
    """True when a transient support-card passive trigger toast is shown with no actionable picker UI."""
    if v.dialog:
        return False
    if any(e.state == "primary" for e in v.all("button")):
        return False
    if any(e.tile_class == "card" for e in v.all("tile")):
        return False
    return any(
        _is_support_ability_toast_text(_clean(e.text))
        for e in v.elements
        if e.kind in ("button", "text")
    )


def _picker_tile_key(point: Sequence[float]) -> tuple[int, int]:
    """Quantize a normalized deck-picker tile centre to its grid slot key."""
    key = _slot_key(point)
    return (int(key[0]), int(key[1]))


def _clear_picker_visit_state(st: ProduceState, *, keep_kind: str | None = None) -> None:
    """Clear transient deck-picker disproved-tile tracking except for `keep_kind`."""
    if st.picker_last_tap is not None and st.picker_last_tap[0] != keep_kind:
        st.picker_last_tap = None
    if keep_kind is None:
        st.picker_disproved_tiles.clear()
    else:
        for k in list(st.picker_disproved_tiles):
            if k != keep_kind:
                del st.picker_disproved_tiles[k]


def _picker_preview_matches(
    st: ProduceState,
    screen_kind: str,
    wanted_name: str,
    selected_name: str,
) -> bool:
    """Whether a picker's top preview `selected_name` matches the tapped `wanted_name`."""
    wanted_key = resolve.card_key(wanted_name)
    sel_key = resolve.card_key(selected_name)
    if sel_key == wanted_key:
        return True
    if screen_kind in ("change_pick", "delete_pick"):
        return (
            not wanted_key.endswith("+")
            and sel_key == f"{wanted_key}+"
            and st._deck_index(sel_key) is None
        )
    return False


def record_picker_tap(
    state: ProduceState,
    screen: str,
    rec: Mapping[str, Any] | None,
    planned: Mapping[str, Any] | None,
) -> None:
    """Record an executed guarded tile tap on a deck picker (`change_pick`, `upgrade_pick`, `delete_pick`)."""
    if screen not in ("change_pick", "upgrade_pick", "delete_pick") or not rec:
        return
    act = rec.get("action")
    if act in (
        "confirm_change", "cancel_change",
        "confirm_delete", "cancel_delete",
        "confirm_upgrade", "cancel_upgrade",
    ):
        state.picker_last_tap = None
        return
    rec_key = "change" if screen == "change_pick" else ("delete" if screen == "delete_pick" else "upgrade")
    target = rec.get(rec_key)
    point = (planned or {}).get("point")
    if target and isinstance(point, (list, tuple)) and len(point) >= 2:
        state.picker_last_tap = (
            screen,
            resolve.card_key(str(target)),
            (float(point[0]), float(point[1])),
        )


def _record_picker_disproved_if_mismatched(
    st: ProduceState,
    screen_kind: str,
    selected_name: str | None,
) -> bool:
    """If the last executed tile tap in `screen_kind` yielded a mismatched non-empty preview,
    record its quantized slot as disproved for the wanted card.

    Returns True when a prior executed tap for `screen_kind` was disproved.
    """
    if not selected_name:
        return False
    if st.picker_last_tap is not None and st.picker_last_tap[0] == screen_kind:
        _, wanted_key, last_point = st.picker_last_tap
        st.picker_last_tap = None
        if not _picker_preview_matches(st, screen_kind, wanted_key, selected_name):
            st.picker_disproved_tiles.setdefault(screen_kind, {}).setdefault(wanted_key, set()).add(
                _picker_tile_key(last_point)
            )
            return True
        return False
    if (
        screen_kind == "change_pick"
        and st.pending_change is not None
        and st.pending_change[1] == "preview"
        and st.last_change_pick_base is not None
        and st.last_change_pick_point is not None
    ):
        wanted_key = resolve.card_key(st.pending_change[0])
        if not _picker_preview_matches(st, screen_kind, wanted_key, selected_name):
            st.picker_disproved_tiles.setdefault(screen_kind, {}).setdefault(wanted_key, set()).add(
                _picker_tile_key(st.last_change_pick_point)
            )
            return _base_card_name(selected_name) != _base_card_name(wanted_key)
    return False


def _is_picker_tile_disproved(
    st: ProduceState,
    screen_kind: str,
    wanted_name: str,
    point: Sequence[float],
) -> bool:
    """Return True if the tile at `point` was already disproved for `wanted_name` on this visit."""
    by_card = st.picker_disproved_tiles.get(screen_kind)
    if not by_card:
        return False
    disproved = by_card.get(resolve.card_key(wanted_name))
    return bool(disproved and _picker_tile_key(point) in disproved)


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
    screen_kind = "change_pick" if is_change else "delete_pick"
    rec_key = "change" if is_change else "delete"
    confirm_action = "confirm_change" if is_change else "confirm_delete"
    cancel_action = "cancel_change" if is_change else "cancel_delete"

    dp = parse_change_pick(v) if is_change else parse_delete_pick(v)
    cancel_el = dp.skip_el
    result["parsed"] = dp.to_dict()
    just_disproved = _record_picker_disproved_if_mismatched(st, screen_kind, dp.selected_name)
    visible = dp.candidates
    selectable = dp.selectable_candidates
    if not is_change:
        # An icon match can yield an impossible off-plan card. Keep it in the raw
        # parse for diagnosis without feeding it to either deck sync or pricing.
        visible, rejected = _filter_plan_legal_candidates(visible, st.resolve_plan(), rulelang.card_db())
        result["parsed"]["incompatible_tiles"] = sorted(rejected)
        selectable = [c for c in selectable if c.name not in rejected and c.el.state != "dim"]
    locked_deck = bool(st.pending_change or st.campaign_origin or st.campaign_parent)
    if not is_change and st.consult_delete_request:
        from gk.agent.shop_target import plan_delete
        plan_delete(v, st, dp, selectable, result)
        return
    from gk.agent import card_change as _card_change

    tile_deck_names: dict[int, str] = {}
    if locked_deck:
        # Seeing a base icon is not evidence that a tracked upgrade disappeared.
        # Keep the complete campaign model, and map each visible tile to its deck entry.
        eval_cfg = st.to_state_cfg()
        badges = v.all("badge") if is_change else []
        mapped_selectable = []
        for c in selectable:
            if is_change:
                base = resolve.card_key(c.name).removesuffix("+")
                plus = f"{base}+"
                has_badge = any(
                    c.el.box[0] < b.centre[0] <= c.el.box[0] + c.el.box[2] * 1.15
                    and c.el.box[1] <= b.centre[1] <= c.el.box[1] + c.el.box[3]
                    for b in badges
                )
                if c.name in st.deck and (plus not in st.deck or not has_badge):
                    mapped = c.name
                elif plus in st.deck:
                    mapped = plus
                elif base in st.deck:
                    mapped = base
                else:
                    mapped = None
                if mapped is not None and not _card_change.custom_change_blocked(st, mapped):
                    tile_deck_names[id(c)] = mapped
                    mapped_selectable.append(c)
            elif c.name in st.deck:
                tile_deck_names[id(c)] = c.name
                mapped_selectable.append(c)
        selectable = mapped_selectable
    else:
        eval_cfg = _picker_eval_state_cfg(st, visible, filtered=False)
        if is_change:
            selectable = [c for c in selectable if not _card_change.custom_change_blocked(st, c.name)]
        for c in selectable:
            tile_deck_names[id(c)] = c.name
    cand_names = list(dict.fromkeys(tile_deck_names[id(c)] for c in selectable))
    confirm_ready = dp.confirm_enabled

    ranked: list[produce_pick.PickEval] | None = None
    if confirm_ready and dp.confirm_el is not None:
        wrong_selected = just_disproved
        pending_diff_card = False
        if (
            is_change
            and dp.selected_name is not None
            and st.pending_change is not None
            and st.pending_change[1] == "preview"
        ):
            pending_old = st.pending_change[0]
            sel_base = dp.selected_base_name or _base_card_name(dp.selected_name)
            if (
                not _picker_preview_matches(st, screen_kind, pending_old, dp.selected_name)
                and sel_base != _base_card_name(pending_old)
            ):
                # `card_change.confirmation` will reject confirming a different card than `pending_change`;
                # immediately treat it as wrong_selected so we select the right tile instead of stalling on wait_change.
                pending_diff_card = True
                wrong_selected = True
        if not wrong_selected and is_change and dp.selected_name is not None and cand_names:
            sel_base = dp.selected_base_name or _base_card_name(dp.selected_name)
            if st.last_change_pick_base is not None and sel_base == st.last_change_pick_base:
                # We just tapped this exact card on the previous step: confirm immediately
                # instead of re-rolling Monte Carlo or tripping on glow-misread tile icons.
                wrong_selected = False
            else:
                rank_cands = list(cand_names)
                if sel_base and not any(_base_card_name(c) == sel_base for c in rank_cands):
                    if st.terminal_version:
                        sel_deck_name = next(
                            (
                                n for n in (dp.selected_name, sel_base)
                                if n and n in st.deck
                            ),
                            None,
                        )
                        if sel_deck_name is not None:
                            rank_cands.append(sel_deck_name)
                    else:
                        db = rulelang.card_db()
                        sel_eval_name = (
                            dp.selected_name
                            if dp.selected_name in db
                            else (sel_base if sel_base in db else None)
                        )
                        if sel_eval_name is not None:
                            rank_cands.append(sel_eval_name)
                            eval_deck = list(eval_cfg.get("deck") or ())
                            if sel_eval_name not in eval_deck:
                                eval_deck.append(sel_eval_name)
                                eval_cfg["deck"] = eval_deck
                if st.terminal_version:
                    from gk.agent import terminal
                    try:
                        ranked, result["parsed"]["terminal"] = terminal.deck_actions(
                            st,
                            [(n, n, dict(kind="change")) for n in rank_cands],
                            deals,
                            cancel_el is not None,
                        )
                    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                        result["recommendation"] = {"action": "wait_change", "reason": str(exc)}
                        return
                else:
                    ranked = produce_pick.rank_deletions(
                        eval_cfg,
                        rank_cands,
                        allow_skip=cancel_el is not None,
                        deals=deals,
                    )
                if (
                    ranked
                    and ranked[0].candidate is not None
                    and sel_base != _base_card_name(ranked[0].candidate)
                ):
                    sel_eval = next(
                        (
                            ev
                            for ev in ranked
                            if ev.candidate is not None and _base_card_name(ev.candidate) == sel_base
                        ),
                        None,
                    )
                    if (
                        sel_eval is None
                        or (ranked[0].mean_score - sel_eval.mean_score > max(0.0, ranked[0].se))
                    ):
                        wrong_selected = True
                    # Same-tile guard: if we would re-tap the exact tile coordinate we just tapped
                    # on the previous step because its glowing icon was misread to a different card
                    # name, confirm instead of looping on the same tile.
                    if wrong_selected and not pending_diff_card and st.last_change_pick_point is not None:
                        target_tile = next(
                            (
                                c for c in selectable
                                if tile_deck_names.get(id(c), c.name) == ranked[0].candidate
                                and not _is_picker_tile_disproved(st, screen_kind, ranked[0].candidate, c.point)
                            ),
                            None,
                        )
                        if (
                            target_tile is not None
                            and _base_card_name(tile_deck_names.get(id(target_tile), target_tile.name)) != st.last_change_pick_base
                            and abs(target_tile.point[0] - st.last_change_pick_point[0]) < 0.05
                            and abs(target_tile.point[1] - st.last_change_pick_point[1]) < 0.05
                        ):
                            wrong_selected = False
        if not wrong_selected:
            if is_change:
                st.last_change_pick_base = None
                st.last_change_pick_point = None
            _clear_picker_visit_state(st, keep_kind=None)
            picked_name = dp.selected_name or (dp.candidates[0].name if dp.candidates else None)
            result["recommendation"] = {"action": confirm_action, rec_key: picked_name}
            result["planned_tap"] = {
                "label": dp.confirm_el.text,
                "point": list(dp.confirm_el.centre),
                "reason": f"confirm skill card {mode} ({dp.confirm_el.text})",
            }
            return

    if cand_names:
        if ranked is None and st.terminal_version:
            from gk.agent import terminal
            action_kind = "change" if is_change else "delete"
            wait_action = "wait_change" if is_change else "wait_delete"
            try:
                ranked, result["parsed"]["terminal"] = terminal.deck_actions(
                    st, [(n, n, dict(kind=action_kind)) for n in cand_names], deals, cancel_el is not None)
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                result["recommendation"] = {"action": wait_action, "reason": str(exc)}
                return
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
            if is_change:
                st.last_change_pick_base = None
                st.last_change_pick_point = None
            else:
                st.consult_skip_actions.add("delete")
            _clear_picker_visit_state(st, keep_kind=None)
            result["recommendation"]["action"] = cancel_action
            result["planned_tap"] = {
                "label": cancel_el.text,
                "point": list(cancel_el.centre),
                "reason": "skip card change" if is_change else "skip card deletion",
            }
        else:
            matching_tiles = [
                c for c in selectable
                if tile_deck_names.get(id(c), c.name) == best.candidate
            ]
            chosen = next(
                (
                    c for c in matching_tiles
                    if not _is_picker_tile_disproved(st, screen_kind, best.candidate, c.point)
                ),
                None,
            )
            if chosen is not None:
                chosen_name = tile_deck_names.get(id(chosen), chosen.name)
                if is_change:
                    st.last_change_pick_base = _base_card_name(chosen_name)
                    st.last_change_pick_point = (float(chosen.point[0]), float(chosen.point[1]))
                result["planned_tap"] = {
                    "label": chosen.el.text,
                    "point": list(chosen.point),
                    "reason": f"{mode} {chosen_name} (delta={best.delta_vs_base:+.1f})",
                }
            elif matching_tiles:
                # All matching tiles for `best.candidate` were disproved by preview; fail closed safely.
                if is_change:
                    st.last_change_pick_base = None
                    st.last_change_pick_point = None
                st.picker_last_tap = None
                result["recommendation"] = {
                    "action": "wait_change" if is_change else "wait_delete",
                    rec_key: best.candidate,
                    "reason": f"all candidate tiles disproved for {best.candidate}",
                }
                result["planned_tap"] = None
    elif cancel_el is not None:
        if is_change:
            st.last_change_pick_base = None
            st.last_change_pick_point = None
        else:
            st.consult_skip_actions.add("delete")
        _clear_picker_visit_state(st, keep_kind=None)
        result["recommendation"] = {"action": cancel_action, rec_key: None}
        result["planned_tap"] = {
            "label": cancel_el.text,
            "point": list(cancel_el.centre),
            "reason": f"cancel {mode} picker (no visible deck candidate)",
        }
    elif not dp.candidates and _is_support_passive_toast(v):
        result["recommendation"] = {
            "action": "wait_reward_transition",
            "reason": "support passive trigger toast",
        }


def _custom_entry_for_card(card_name: str, mcustoms: Mapping[str, dict[str, Any]]) -> dict[str, Any] | None:
    if not card_name or not mcustoms:
        return None
    return mcustoms.get(customs.fold(card_name))


def _current_custom_pick_counts(
    entry: Mapping[str, Any],
    rec: Mapping[str, Any] | None,
) -> list[int]:
    opts = entry.get("options") or ()
    n_opts = len(opts)
    if n_opts == 0:
        return []
    if isinstance(rec, Mapping):
        raw_counts = rec.get("pick_counts")
        if isinstance(raw_counts, Sequence) and not isinstance(raw_counts, (str, bytes)) and len(raw_counts) == n_opts:
            return [int(x) for x in raw_counts]
        raw_picks = rec.get("picks")
        if isinstance(raw_picks, Sequence) and not isinstance(raw_picks, (str, bytes)) and raw_picks:
            label = str(raw_picks[0])
            for v in entry.get("variants") or ():
                vp = v.get("picks") or ()
                if len(vp) == n_opts and customs._pick_label(dict(entry), list(vp)) == label:
                    return [int(x) for x in vp]
    return [0] * n_opts


def _next_custom_steps(
    card_name: str,
    entry: Mapping[str, Any],
    custom_cards: Mapping[str, Any],
    budget: int,
) -> list[dict[str, Any]]:
    opts = entry.get("options") or ()
    if not opts:
        return []
    cur_picks = _current_custom_pick_counts(entry, custom_cards.get(card_name))
    variants_by_picks = {
        tuple(int(x) for x in v["picks"]): v
        for v in (entry.get("variants") or ())
        if len(v.get("picks") or ()) == len(opts)
    }
    steps: list[dict[str, Any]] = []
    for i, opt in enumerate(opts):
        cur_lv = cur_picks[i]
        points = opt.get("points") or ()
        if cur_lv >= len(points):
            continue
        cost = int(points[cur_lv])
        if cost > budget:
            continue
        next_picks = list(cur_picks)
        next_picks[i] = cur_lv + 1
        variant = variants_by_picks.get(tuple(next_picks))
        if variant is None:
            continue
        step_label = f"{opt['label']}{'' if len(points) == 1 else f' Lv{cur_lv + 1}'}"
        record = customs.master_variant(dict(entry), variant)
        record["pick_counts"] = list(next_picks)
        steps.append({
            "option_index": i,
            "option_label": str(opt["label"]),
            "step_label": step_label,
            "cost": cost,
            "next_picks": next_picks,
            "variant": variant,
            "record": record,
        })
    return steps


def _training_wait(result: dict[str, Any], reason: str) -> dict[str, Any]:
    """Normal no-tap handling polls for fresh evidence, then stops if it stays unreadable."""
    info = dict(result.get("screen_info") or {})
    info.setdefault("cues", [])
    info.setdefault("summary", reason)
    result["screen_info"] = info
    result["recommendation"] = {"best": {"kind": "wait_training_grid", "reason": reason}, "options": []}
    result["planned_tap"] = None
    return result


def _training_steps(name: str, st: ProduceState) -> list[dict[str, Any]]:
    entry = _custom_entry_for_card(name, customs.master_customs())
    if not entry or not entry.get("options") or not entry.get("variants"):
        raise ValueError(f"no verified customization table for {name}")
    if name in st.custom_cards:
        counts = _current_custom_pick_counts(entry, st.custom_cards[name])
        if not any(counts) or not any(v["picks"] == counts for v in entry["variants"]):
            raise ValueError(f"unresolved customization level for {name}")
    if any(not opt.get("points") or any(type(c) is not int or c <= 0 for c in opt["points"])
           for opt in entry["options"]):
        raise ValueError(f"unknown customization price for {name}")
    return _next_custom_steps(name, entry, st.custom_cards, 10**9)


def _rank_training(cfg, name, steps, audit, deals, state=None):
    """Shared scoring for the hub and picker. Never interpret a missing evaluation as zero."""
    by_label = {step["step_label"]: step for step in steps}
    if not steps:
        return None
    if state and state.terminal_version:
        from gk.agent import terminal
        actions = [(name, label, dict(kind="training", picks=step["next_picks"], price=step["cost"]))
                   for label, step in by_label.items()]
        rows, report = terminal.deck_actions(state, actions, deals, True)
        audit.setdefault("terminal", {})[name] = report
        raw_ranked = report.get("ranked") if isinstance(report, dict) else None
        has_raw = isinstance(raw_ranked, list) and len(raw_ranked) == len(rows)
        choices = []
        for idx, row in enumerate(rows):
            if row.candidate is not None:
                step = by_label[row.candidate]
                audit["ranked"].append({"target": name, **_pick_eval_dict(row), "cost": step["cost"],
                                        "effects": step["record"]["effects"]})
                if not (has_raw and bool(raw_ranked[idx].get("eliminated", False))):
                    choices.append(row)
        if not choices:
            return None
        top = max(
            choices,
            key=lambda r: (training.training_lcb_score(r.delta_vs_base, r.se), -by_label[r.candidate]["cost"]),
        )
        return (
            (by_label[top.candidate], top.delta_vs_base)
            if training.training_lcb_score(top.delta_vs_base, top.se) > 0
            else None
        )
    variants = [(k, s["variant"]) for k, s in by_label.items()]
    if name in cfg.get("custom_unresolved", []):
        raise ValueError("missing proof for previous customization")
    previous = (cfg.get("custom") or {}).get(name)
    instances = cfg.get("custom_instances") or {}
    existing = [key for key, record in instances.items() if record["name"] == name]
    if existing:
        if len(existing) != 1 or previous:
            raise ValueError("multiple previous customized copies")
        instance = instances[existing[0]]
        if instance.get("basis") != "exchangeable" or not instance.get("record"):
            raise ValueError("expected a confirmed training instance in a shuffled deck")
        previous = instance["record"]
        cfg = dict(cfg, custom_instances={k:v for k,v in instances.items() if k != existing[0]})
    if previous:
        entry = _custom_entry_for_card(name, customs.master_customs())
        counts = _current_custom_pick_counts(entry, previous)
        prior = next((c for c in entry["variants"] if c["picks"] == counts), None)
        if prior is None:
            raise ValueError("missing previous training level")
        cfg = dict(cfg, custom={k:v for k,v in cfg["custom"].items() if k != name})
        variants.append(("keep_current", prior))
        # POLICY[DESKTOP-05] A second level changes only one copy. Small samples can reverse the incremental winner.
        deals = max(512, deals)
        audit["deals"] = deals
    ranked = produce_pick.rank_customs(cfg, name, variants, allow_skip=True, deals=deals)
    prior_delta = next((r.delta_vs_base for r in ranked if r.candidate == "keep_current"), None)
    if previous and (prior_delta is None or not math.isfinite(prior_delta)):
        raise ValueError("missing prior training evaluation")
    choices = [r for r in ranked if r.candidate not in (None, "keep_current")]
    if previous:
        choices = [r._replace(delta_vs_base=r.delta_vs_base-prior_delta) for r in choices]
    if (len(choices) != len(steps) or {r.candidate for r in choices} != set(by_label)
            or any(not math.isfinite(r.delta_vs_base) for r in choices)):
        raise ValueError(f"incomplete rankings for {name}")
    for r in choices:
        step = by_label[r.candidate]
        audit["ranked"].append({"target": name, **_pick_eval_dict(r), "cost": step["cost"],
                                "effects": step["record"]["effects"]})
        if previous:
            # The paired mean gain above compares to the current variant. The raw
            # hit rate compares to the unmodified card, so don't report it here.
            audit["ranked"][-1].pop("win_rate_vs_base", None)
    top = max(
        choices,
        key=lambda r: (training.training_lcb_score(r.delta_vs_base, r.se), -by_label[r.candidate]["cost"]),
    )
    return (
        (by_label[top.candidate], top.delta_vs_base)
        if training.training_lcb_score(top.delta_vs_base, top.se) > 0
        else None
    )


_DEFAULT_RANK_TRAINING = _rank_training


def _exit_confirm_cancel_el(v: View, cs: ConsultScreen) -> El | None:
    """Return the unique secondary キャンセル button on a 特別指導終了確認 modal."""
    labels = ("キャンセル", "×キャンセル", "Xキャンセル", "メキャンセル")
    if (
        cs.cancel_el is not None
        and cs.cancel_el.state != "dim"
        and cs.cancel_el in v.elements
        and _clean(cs.cancel_el.text) in labels
    ):
        return cs.cancel_el
    matches = [
        e for e in v.all("button")
        if e.state == "secondary" and _clean(e.text) in labels
    ]
    return matches[0] if len(matches) == 1 else None


def _plan_tokubetsu_shido(v, cs, st, result, *, deals, frame, pending):
    """Bind each training action to the grid, option rows or a single guarded transaction."""
    budget = st.p_points
    # POLICY[DESKTOP-05] Initial training comparisons use caller deals under terminal_version > 0, else >= 128 deals.
    deals = training.training_deals(deals, terminal_version=st.terminal_version)
    audit = result["parsed"]["training"] = {
        "deals": deals,
        "budget": budget, "visible": [], "candidates": [], "deck_size": len(st.deck), "min_cost": None, "ranked": [],
    }

    def wait(reason):
        return _training_wait(result, reason)

    def tap(el, kind, reason, *, options=(), **details):
        if not el or el.state == "dim" or el not in v.elements or not el.text:
            return wait(f"unverified {kind} control")
        result["recommendation"] = {"best": {"kind": kind, "reason": reason, **details}, "options": list(options)}
        result["planned_tap"] = {"label": el.text, "point": list(el.centre), "reason": reason}
        return result

    target = st.tokubetsu_target_card
    if cs.is_customize_confirm:
        # Only training_debit.plan can bind execution to the typed receipt.
        return wait("typed training receipt required")
    if cs.is_exit_confirm:
        proof = None
        if pending and pending[0] in ("exit", "exit_scored"):
            if 0 < v.ts - pending[1] <= 30 and pending[2] == budget:
                proof = (
                    "exit_scored"
                    if pending[0] == "exit_scored" or training.declined_remaining_custom(st)
                    else "exit"
                )
        elif pending is None:
            proof = training.verified_exit_confirm_proof(st, now=v.ts)
        if not proof or not cs.confirm_el or cs.confirm_el.state != "primary":
            return wait("missing or stale training confirmation evidence")
        if not cs.is_tokubetsu_shido or _clean(cs.confirm_el.text) not in ("終了する", "終了", "はい", "決定", "決定する"):
            return wait("training exit conflicts with remaining choices")
        if proof != "exit_scored" and any("まだカスタマイズ可能" in _clean(e.text) for e in v.elements):
            cancel_el = _exit_confirm_cancel_el(v, cs)
            if cancel_el is not None:
                return tap(
                    cancel_el,
                    "cancel_exit_confirm",
                    "cancel premature 特別指導 exit confirmation",
                )
            return wait("training exit conflicts with remaining choices")
        return tap(cs.confirm_el, "confirm_exit", "confirm verified 特別指導 exit")

    if pending or v.dialog or any("カスタマイズ確認" in _clean(e.text) for e in v.elements):
        return wait("unresolved training dialog")
    if training.exhausted_grid(v, cs, st):
        return tap(
            cs.exit_el,
            "exit",
            "both customizations acknowledged and no further cards available",
            scored=training.declined_remaining_custom(st),
        )
    if cs.p_points is None:
        return wait("unknown training balance")
    completed = training.completed_grid(v, cs, st, frame=frame)
    if not completed and (menu := training.plan_menu(v, cs, st, result, frame, deals)):
        return menu
    if cs.is_custom_picker:
        from gk.exam import instances
        name = cs.selected_name
        if (not name or name not in st.deck or (target and target != name) or not cs.custom_options
                or st.tokubetsu_customize_count >= TOKUBETSU_MAX_PER_VISIT
                or instances.config(st.deck, st.custom_cards, st.custom_receipts,
                                    slots=st.custom_card_slots).get("custom_unresolved")
                or not any(e.kind == "text" and _clean(e.text) == _clean(name) for e in v.elements)):
            return wait("unverified training picker identity")
        steps = _training_steps(name, st)
        entry = _custom_entry_for_card(name, customs.master_customs())
        all_labels = [opt["label"] for opt in (entry or {}).get("options") or () if opt.get("label")]
        rows = {}
        for row in cs.custom_options:
            label = training.option_label(row.text)
            matches = [
                s for s in steps
                if training._option_label_matches(label, s["option_label"], all_labels)
                or training._option_label_matches(label, s["step_label"], all_labels)
            ]
            if matches:
                label = _clean(matches[0]["option_label"])
            if not matches and row.dimmed and not row.selected and entry:
                if any(training._option_label_matches(label, opt["label"], all_labels) for opt in entry["options"]):
                    continue  # maxed level without a next variant
            if (len(matches) != 1 or label in rows or not row.cost or row.cost != matches[0]["cost"]
                    or not row.el or not training.price_matches(v, row.el, row.cost)):
                return wait("unresolved training option or price")
            rows[label] = row
        if not steps or len(rows) != len(steps):
            return wait("incomplete training picker")
        from gk.agent import training_debit
        provable = [s for s in steps if training_debit.provable_step(name, st, s)]
        available = [s for s in provable if s["cost"] <= budget and not rows[_clean(s["option_label"])].dimmed]
        audit["candidates"] = [name]
        audit["min_cost"] = min(s["cost"] for s in steps)
        best = _rank_training(st.to_state_cfg(), name, available, audit, deals, state=st)
        if not best:
            return tap(cs.cancel_el, "cancel_custom_picker", "no positive affordable verified training option",
                       target=name)
        step, delta = best
        row = rows[_clean(step["option_label"])]
        selected = [r for r in cs.custom_options if r.selected]
        details = dict(target=name, option=step["option_label"], step_label=step["step_label"],
                       cost=step["cost"], variant=step["record"], delta_vs_base=round(delta, 2))
        if selected or (cs.confirm_el and cs.confirm_el.state == "primary"):
            if (selected != [row] or not cs.confirm_el or cs.confirm_el.state != "primary" or target != name
                    or st.tokubetsu_target_option != step["option_label"]
                    or st.tokubetsu_pending_cost != step["cost"] or st.tokubetsu_pending_variant != step["record"]):
                return wait("training selection does not match the planned effect")
            return tap(cs.confirm_el, "tap_customize_confirm", f"review {name} {step['step_label']}",
                       options=audit["ranked"], **details)
        return tap(row.el, "select_custom_option", f"select {name} {step['step_label']}",
                   options=audit["ranked"], **details)

    remaining = {int(m[1]) for e in v.elements
                 if (m := re.search(r"カスタマイズ可能.*あと(\d+)枚", _clean(e.text)))}
    if len(remaining) > 1 or (remaining and max(remaining) > TOKUBETSU_MAX_PER_VISIT - st.tokubetsu_customize_count):
        return wait("training visit counter disagrees")
    if remaining == {0} or st.tokubetsu_customize_count >= TOKUBETSU_MAX_PER_VISIT:
        if not training.has_remaining_customizing_target(v, cs, st):
            return tap(
                cs.exit_el,
                "exit",
                "特別指導 visit cap reached",
                scored=training.declined_remaining_custom(st),
            )

    upgrade = cs.upgrade_el if "upgrade" not in st.consult_skip_actions else None
    if upgrade and upgrade.state == "dim":
        upgrade = None
    if upgrade and (not cs.upgrade_cost or not training.price_matches(v, upgrade, cs.upgrade_cost, below=True)):
        return wait("unknown training upgrade price")
    if not cs.cards:
        return wait("await readable 特別指導 cards")
    if frame is not None and (not st.deck or st.week not in (st.midterm_week-1, st.total_weeks-1)):
        return wait("missing campaign deck or training week")
    tiles = [e for e in v.all("tile") if e.tile_class in ("", "card")]
    if completed:
        tiles = [e for e in tiles if any(e == c.el for c in cs.cards)]
    if frame is not None and training.missing_peer(frame, tiles):
        return wait("unmatched training upgrade mark")
    if (len(tiles) != len(cs.cards) or len({c.box for c in cs.cards}) != len(tiles)
            or any(c.el not in tiles or not c.el.text or resolve.card_key(c.el.text) != resolve.card_key(c.name)
                   for c in cs.cards)):
        return wait("unresolved training tile identity")
    eligible = {}
    audit["disabled"] = []
    for card in cs.cards:
        dim = card.el.state == "dim"
        if frame is not None:
            reading = training.tile_evidence(frame, card.el)
            if reading is None:
                return wait("ambiguous training tile brightness")
            plus, shaded = reading
            occluded = (
                None if plus else training.occluded_customizing_card(
                    v, card.el, _base_card_name(card.name), _slot_key(card.point), st,
                )
            )
            if not plus and not occluded and not card.name.endswith("+"):
                base = _base_card_name(card.name)
                upgraded = base + "+"
                if (
                    base not in st.deck
                    and upgraded in st.deck
                    and (upgraded in st.custom_cards or training.has_customizing_badge(v, card.el))
                ):
                    occluded = upgraded
            if (dim and not shaded) or (card.name.endswith("+") and not plus and not occluded):
                return wait("contradictory training tile")
            dim = shaded
            if plus:
                card.name = _base_card_name(card.name) + "+"
            elif occluded:
                card.name = occluded
        audit["visible"].append(card.name)
        if card.name not in rulelang.card_db():
            return wait("unknown training card")
        if dim:
            audit["disabled"].append(card.name)
            continue
        if not card.name.endswith("+"):
            if frame is None and ("基本" in card.name or upgrade):
                continue
            return wait(f"unresolved upgrade mark for {card.name}")
        if _slot_key(card.point) not in st.tokubetsu_tried_slots:
            # A standard one-title confirmation tracks levels on the card.
            # A W17 receipt instead binds one specific copy and its menu.
            continuing_visit_card = (
                card.name in training.visit_targets(st)
                and card.name not in training.declined_targets(st)
                and training.confirmed_copy(st, card.name)
                and st.custom_card_slots.get(card.name) == _slot_key(card.point)
                and bool(_training_steps(card.name, st))
            )
            if card.name not in st.custom_cards or continuing_visit_card or (
                not st.final_visit_confirmed and st.deck.count(card.name) == 1
                and card.name not in st.custom_card_slots and card.name not in st.custom_receipts
            ):
                eligible.setdefault(card.name, card)
    if not eligible and not upgrade:
        return wait("no verified available training cards")
    cfg = _picker_eval_state_cfg(st, cs.cards, filtered=True)
    from copy import copy as _copy
    eval_state = _copy(st)
    eval_state.deck = list(cfg["deck"])
    audit.update(deck=cfg["deck"], deck_size=len(cfg["deck"]), candidates=list(eligible))
    if (cfg.get("custom_unresolved") or any(cfg["deck"].count(k) > 1
            and not training.confirmed_copy(st, k) for k in st.custom_cards)):
        return wait("customized duplicate needs per-copy evidence")
    actions = []
    if eval_state.terminal_version and _rank_training is _DEFAULT_RANK_TRAINING:
        from gk.agent import terminal, training_debit
        batch_actions = []
        steps_by_card: dict[str, dict[str, dict[str, Any]]] = {}
        for name, card in eligible.items():
            steps = _training_steps(name, eval_state)
            if not steps:
                return wait(f"active card has no verified next step for {name}")
            minimum = min(s["cost"] for s in steps)
            audit["min_cost"] = min(audit["min_cost"] or minimum, minimum)
            provable = [s for s in steps if training_debit.provable_step(name, eval_state, s)]
            if not provable:
                continue
            affordable = [s for s in provable if s["cost"] <= budget]
            if affordable:
                by_label = {s["step_label"]: s for s in affordable}
                steps_by_card[name] = by_label
                for label, step in by_label.items():
                    batch_actions.append((
                        name,
                        ("customize", name, label),
                        dict(kind="training", picks=step["next_picks"], price=step["cost"]),
                    ))
        upgrade_wanted = bool(upgrade and budget >= cs.upgrade_cost)
        actions_up = (
            [(n, ("upgrade", n), dict(kind="upgrade", price=cs.upgrade_cost))
             for n in dict.fromkeys(eval_state.deck)
             if not n.endswith("+") and n + "+" in rulelang.card_db()]
            if upgrade_wanted else []
        )
        batch_actions.extend(actions_up)
        if batch_actions:
            rows, report = terminal.deck_actions(eval_state, batch_actions, deals, True)
            raw_ranked = report.get("ranked") or []
            if (len(rows) != len(raw_ranked) or len(rows) != 1 + len(batch_actions)
                    or any(not math.isfinite(r.delta_vs_base) for r in rows)):
                return wait("missing training evaluation")
            audit["terminal"] = report
            best_by_card: dict[str, dict[str, Any]] = {}
            best_upgrade = None
            upgrade_rows_seen = 0
            for row, raw in zip(rows, raw_ranked):
                cand = row.candidate
                if cand is None:
                    if upgrade_wanted:
                        audit["ranked"].append({"cost": cs.upgrade_cost, **_pick_eval_dict(row)})
                    continue
                kind_tag = cand[0]
                eliminated = bool(raw.get("eliminated", False))
                if kind_tag == "customize":
                    _, name, step_label = cand
                    step = steps_by_card[name][step_label]
                    ev = row._replace(candidate=step_label)
                    audit["ranked"].append({
                        "target": name, **_pick_eval_dict(ev),
                        "cost": step["cost"], "effects": step["record"]["effects"],
                    })
                    lcb = training.training_lcb_score(row.delta_vs_base, row.se)
                    if not eliminated and lcb > 0:
                        cand_act = dict(
                            kind="customize", target=name, option=step["option_label"],
                            step_label=step["step_label"], cost=step["cost"],
                            delta_vs_base=row.delta_vs_base, _lcb=lcb,
                            slot=_slot_key(eligible[name].point),
                        )
                        prev = best_by_card.get(name)
                        if prev is None or (-cand_act["_lcb"], cand_act["cost"]) < (-prev["_lcb"], prev["cost"]):
                            best_by_card[name] = cand_act
                elif kind_tag == "upgrade":
                    _, up_name = cand
                    upgrade_rows_seen += 1
                    ev = row._replace(candidate=up_name)
                    audit["ranked"].append({"cost": cs.upgrade_cost, **_pick_eval_dict(ev)})
                    lcb = training.training_lcb_score(row.delta_vs_base, row.se)
                    if not eliminated and lcb > 0:
                        cand_up = dict(
                            kind="upgrade", target=up_name, cost=cs.upgrade_cost,
                            price=cs.upgrade_cost, delta_vs_base=row.delta_vs_base, _lcb=lcb,
                        )
                        if best_upgrade is None or (-cand_up["_lcb"], cand_up["cost"]) < (-best_upgrade["_lcb"], best_upgrade["cost"]):
                            best_upgrade = cand_up
            if actions_up and upgrade_rows_seen != len(actions_up):
                return wait("missing upgrade evaluation")
            actions.extend(best_by_card.values())
            if best_upgrade is not None:
                actions.append(best_upgrade)
    else:
        from gk.agent import training_debit
        for name, card in eligible.items():
            steps = _training_steps(name, eval_state)
            if not steps:
                return wait(f"active card has no verified next step for {name}")
            minimum = min(s["cost"] for s in steps)
            audit["min_cost"] = min(audit["min_cost"] or minimum, minimum)
            provable = [s for s in steps if training_debit.provable_step(name, eval_state, s)]
            if not provable:
                continue
            best = _rank_training(cfg, name, [s for s in provable if s["cost"] <= budget], audit, deals, state=eval_state)
            if best:
                step, delta = best
                matched_row = next(
                    (
                        r for r in reversed(audit["ranked"])
                        if r.get("target") == name and r.get("candidate") == step["step_label"]
                    ),
                    None,
                )
                lcb = training.training_lcb_score(delta, matched_row.get("se") if isinstance(matched_row, dict) else None)
                actions.append(dict(kind="customize", target=name, option=step["option_label"],
                                    step_label=step["step_label"], cost=step["cost"], delta_vs_base=delta,
                                    _lcb=lcb, slot=_slot_key(card.point)))
        if upgrade and budget >= cs.upgrade_cost:
            if eval_state.terminal_version:
                from gk.agent import terminal
                actions_up = [(n, n, dict(kind="upgrade", price=cs.upgrade_cost)) for n in dict.fromkeys(eval_state.deck)
                              if not n.endswith("+") and n+"+" in rulelang.card_db()]
                ranked, audit["terminal_upgrades"] = terminal.deck_actions(eval_state, actions_up, deals, True)
            else:
                ranked = produce_pick.rank_upgrades(cfg, deals=deals)
            if not ranked or not math.isfinite(ranked[0].delta_vs_base):
                return wait("missing upgrade evaluation")
            audit["ranked"].extend({"cost": cs.upgrade_cost, **_pick_eval_dict(r)} for r in ranked)
            up_choices = [r for r in ranked if r.candidate is not None]
            if up_choices:
                top_up = max(up_choices, key=lambda r: training.training_lcb_score(r.delta_vs_base, r.se))
                top_up_lcb = training.training_lcb_score(top_up.delta_vs_base, top_up.se)
                if top_up_lcb > 0:
                    actions.append(dict(kind="upgrade", target=top_up.candidate, cost=cs.upgrade_cost,
                                        price=cs.upgrade_cost, delta_vs_base=top_up.delta_vs_base, _lcb=top_up_lcb))
    if not actions:
        if target:
            return wait("unsettled training selection")
        if not audit["ranked"]:
            min_cost = audit["min_cost"] or 20
            if budget < min_cost and any(
                not training.has_insufficient_pp_badge(v, card.el)
                for card in eligible.values()
            ):
                return wait("training balance conflicts with affordable cards on grid")
        reason = "no positive training gain" if audit["ranked"] else "all verified training prices exceed balance"
        return tap(cs.exit_el, "exit", reason, scored=bool(audit["ranked"]))
    actions.sort(key=lambda a: (-a.get("_lcb", a["delta_vs_base"]), a["cost"]))
    for action in actions:
        action.pop("_lcb", None)
    best = actions[0]
    name = best["target"]
    details = {k: val for k, val in best.items() if k != "kind"}
    # POLICY[DESKTOP-05] Greedy comparison retains one continuation per card.
    # Training keeps just one preferred variant per card on the hub.
    forecasts = {(r.get("target"), r["candidate"]): r["produce_forecast"]
                 for r in audit["ranked"] if "produce_forecast" in r}
    for action in actions:
        key = ((action["target"], action["step_label"]) if action["kind"] == "customize"
               else (None, action["target"]))
        if key in forecasts:
            action["produce_forecast"] = forecasts[key]
    if best["kind"] == "upgrade":
        return tap(upgrade, "upgrade", f"特別指導 upgrade {name}", options=actions, **details)
    if not cs.customize_el:
        return wait("missing training control")
    if cs.customize_el.state == "primary" and not completed:
        if (cs.selected_name != name or (target and target != name)
                or (st.tokubetsu_selected_slot and st.tokubetsu_selected_slot != best["slot"])
                or not any(e.kind == "text" and _clean(e.text) == _clean(name) for e in v.elements)):
            return wait("unverified training preview")
        return tap(cs.customize_el, "tap_customize", f"open 特別指導 options for {name}", options=actions, **details)
    if st.tokubetsu_selected_slot or (cs.selected_name and not completed):
        return wait("await training card selection")
    return tap(eligible[name].el, "select_custom_card", f"特別指導 select {name} ({best['step_label']})",
               options=actions, **details)


# ───────────────────────────── skill-card offer reroll ─────────────────────────────

def offer_reroll_enabled() -> bool:
    """Reroll weak skill-card offers (`GK_OFFER_REROLL=0` disables; default on)."""
    return os.environ.get("GK_OFFER_REROLL", "1").strip().lower() not in ("0", "false", "off", "no")


def offer_rerolls_left(st: ProduceState, cp: CardPickScreen) -> int:
    """Rerolls we may still spend: the on-screen `あとN回` when read, else a conservative run budget of 1."""
    if cp.reroll_el is None:
        return 0
    if cp.rerolls_left is not None:
        return max(0, int(cp.rerolls_left))
    return max(0, 1 - st.offer_rerolls_used)


def _offer_decision_summary(d: Mapping[str, Any]) -> dict[str, Any]:
    return {
        k: (round(d[k], 2) if isinstance(d.get(k), float) else d.get(k))
        for k in ("action", "best_delta", "ev_reroll", "reserve_cost", "threshold", "rerolls_left", "pool_size", "reason")
    }


def _card_offer_decision(
    st: ProduceState, cp: CardPickScreen, cand_names: Sequence[str], deals: int, view: View | None = None,
) -> tuple[list[produce_pick.PickEval], dict[str, Any] | None]:
    """Rank the offers and (when a free reroll is available) decide take / skip / reroll in Rust.

    A reroll is only considered when the guard's free-reroll gate passes on `view`; a screen that
    shows any currency/purchase cue or dialog never rerolls (the offers are simply ranked).
    """
    allow_skip = cp.skip_el is not None
    left = offer_rerolls_left(st, cp) if offer_reroll_enabled() else 0
    if left > 0 and view is not None and not card_reroll_allowed(view)[0]:
        left = 0
    # POLICY[DESKTOP-06] Limit search to one redraw per page.
    if left <= 0 or st.offer_rerolls_page >= 1:
        return produce_pick.rank_card_picks(st.to_state_cfg(), cand_names, allow_skip=allow_skip, deals=deals), None
    d = produce_pick.decide_card_offer(
        st.to_state_cfg(),
        cand_names,
        allow_skip=allow_skip,
        rerolls_left=left,
        rerolled_this_page=st.offer_rerolls_page,
        deals=deals,
    )
    ranked = [produce_pick.pick_row(r) for r in d.get("ranked") or ()]
    ranked.sort(key=lambda e: (e.delta_vs_base, e.mean_score, e.win_rate_vs_base), reverse=True)
    if not ranked:
        ranked = produce_pick.rank_card_picks(st.to_state_cfg(), cand_names, allow_skip=allow_skip, deals=deals)
    return ranked, d


def _schedule_tile_centre(frame: Any, badge: El) -> list[float] | None:
    """Resolve the rectangular picture inside the selected schedule tile above its badge."""
    import cv2

    height, width = frame.shape[:2]
    bx, by = badge.centre
    bw, bh = badge.box[2:]
    if bw <= 0 or bh <= 0:
        return None
    # Look for the enclosed illustration in the tile's white frame. Its width and gap
    # to the badge scale with that badge, even when the OCR misses or truncates the label.
    white = cv2.inRange(frame, (220, 220, 220), (255, 255, 255))
    matches = []
    max_w = max(2.25 * bw, 0.25)
    max_gap = max(3 * bh, 0.06)
    for contour in cv2.findContours(white, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (1.0 <= w / h <= 1.3 and bw <= w / width <= max_w):
            continue
        if not (x <= bx * width <= x + w and 0 <= by - (y + h) / height <= max_gap):
            continue
        if cv2.contourArea(contour) >= 0.9 * w * h:
            matches.append([(x + w / 2) / width, (y + h / 2) / height])
    return matches[0] if len(matches) == 1 else None


_SCHEDULE_BADGE_LABELS = frozenset(("SELECT", "SELEC", "SELECI", "SELEC1", "SELEC!", "選択中"))
_SCHEDULE_PARTIAL_BADGE_LABELS = _SCHEDULE_BADGE_LABELS | frozenset(("SEL", "SEI", "SELE", "ELECT"))
_TERMINAL_WEEK_KINDS = frozenset(("outing", "allowance", "consult", "rest", "class", "lesson"))
_SCHEDULE_STEP_TO_WEEK_KIND: dict[str, str] = {
    "school": "class",
    "activity": "outing",
    "allowance": "allowance",
    "consult": "consult",
    "special_guidance": "special_guidance",
    "legend_lesson": "lesson",
    "lesson": "lesson",
    "sp_lesson": "lesson",
    "oikomi": "lesson",
    "midterm_exam": "exam",
    "final_exam": "exam",
}
_WEEK_HUD_SOLE_OPTION_RETRY_THRESHOLD = 1
_WEEK_HUD_MULTI_OPTION_RETRY_THRESHOLD = 2
_WEEK_ACTIVITY_SCREENS = frozenset((
    "lesson_or_exam",
    "card_pick",
    "drink_pick",
    "popup_reward",
    "event_choice",
    "consult",
    "upgrade_pick",
    "delete_pick",
    "change_pick",
    "result",
))


def _week_schedule_spec(week: int) -> tuple[frozenset[str], frozenset[str], bool] | None:
    """Return `(expected_kinds, allowed_kinds, is_lesson_trio_week)` for a scheduled week."""
    sched = produce_master.week_schedule(week)
    if not isinstance(sched, Mapping):
        return None
    steps = tuple(sched.get("steps") or ())
    expected_kinds = frozenset(
        _SCHEDULE_STEP_TO_WEEK_KIND[s]
        for s in steps
        if s in _SCHEDULE_STEP_TO_WEEK_KIND
    )
    if not expected_kinds:
        return None
    allowed_kinds = expected_kinds | ({"rest"} if not (expected_kinds <= {"class", "exam"}) else frozenset())
    is_lesson_trio_week = any(s in ("legend_lesson", "lesson", "sp_lesson") for s in steps)
    return expected_kinds, allowed_kinds, is_lesson_trio_week


def _week_options_match_spec(
    options: Sequence[Mapping[str, Any]],
    spec: tuple[frozenset[str], frozenset[str], bool],
    *,
    require_complete: bool = True,
) -> bool:
    """Verify visible schedule options against `(expected_kinds, allowed_kinds, is_lesson_trio_week)`."""
    expected_kinds, allowed_kinds, is_lesson_trio_week = spec
    visible_kinds = frozenset(str(o.get("kind") or "") for o in options if o.get("kind"))
    if not visible_kinds or not (visible_kinds <= allowed_kinds):
        return False
    if not require_complete:
        return True
    if not (expected_kinds <= visible_kinds):
        return False
    if is_lesson_trio_week:
        lesson_stats = {o.get("stat") for o in options if o.get("kind") == "lesson"}
        if not ({"vo", "da", "vi"} <= lesson_stats):
            return False
    return True


def _visible_week_phase(v: View, ws: WeekStatus) -> str | None:
    """Return `'midterm'`, `'final'`, `'ambiguous'`, or `None` from the top-left phase header."""
    if ws.phase in ("midterm", "final"):
        return ws.phase
    has_midterm = False
    has_final = False
    for e in v.elements:
        if e.centre[1] > 0.25:
            continue
        t = norm(e.text)
        if not t:
            continue
        if "中間まで" in t or "明日は中間試験" in t:
            has_midterm = True
        if "最終まで" in t or "明日は最終試験" in t:
            has_final = True
    if has_midterm and has_final:
        return "ambiguous"
    if has_midterm:
        return "midterm"
    if has_final:
        return "final"
    return None


def _has_completed_week_in_history(st: ProduceState, week: int) -> bool:
    """True when saved run history shows a confirmed action for `week` followed by an in-week
    activity screen."""
    history = st.prior_history + st.history
    last_confirm = None
    for i in range(len(history) - 1, -1, -1):
        ev = history[i]
        if ev.get("dry_run") or ev.get("week") != week or not ev.get("planned_tap"):
            continue
        scr = ev.get("screen")
        rec = ev.get("recommendation") or {}
        if scr == "week_schedule" and (
            rec.get("kind") in ("confirm_selected", "exam")
            or bool(rec.get("activity"))
        ):
            last_confirm = i
            break
        if scr == "setup_modal" and rec.get("modal") == "休み確認":
            tap = ev.get("planned_tap") or {}
            if _clean(str(tap.get("label") or "")) == "休む":
                return True
    if last_confirm is None:
        return False
    return any(
        ev.get("screen") in _WEEK_ACTIVITY_SCREENS
        and ev.get("week") in (None, week)
        for ev in history[last_confirm + 1:]
    )


def _infer_missing_week_advance(
    v: View,
    st: ProduceState,
    ws: WeekStatus,
) -> dict[str, Any] | None:
    """When `ws.week` is missing on a Legend `week_schedule`, infer a strict `+1` week advance
    if `st.week` is completed or contradicted by visible options and `st.week + 1` strictly matches
    both the visible schedule options and visible phase text. Returns metadata or `None`."""
    if (
        ws.week is not None
        or ws.has_merged_option
        or not ws.options
        or st.difficulty != "legend"
        or st.total_weeks != LEGEND_TOTAL_WEEKS
    ):
        return None
    if not isinstance(st.week, int) or not (1 <= st.week < st.total_weeks):
        return None
    next_week = st.week + 1
    next_spec = _week_schedule_spec(next_week)
    if next_spec is None:
        return None
    opt_dicts = [o.to_pick_dict() for o in ws.options]
    if not _week_options_match_spec(opt_dicts, next_spec, require_complete=True):
        return None
    phase = _visible_week_phase(v, ws)
    if phase == "ambiguous":
        return None
    if phase == "midterm" and not (1 <= next_week < st.midterm_week):
        return None
    if phase == "final" and not (st.midterm_week < next_week < st.total_weeks):
        return None

    week_done = st.week_completed == st.week or _has_completed_week_in_history(st, st.week)
    cur_spec = _week_schedule_spec(st.week)
    visible_kinds = frozenset(o.kind for o in ws.options if o.kind)
    contradicts_current = cur_spec is not None and not (visible_kinds <= cur_spec[1])
    if not (week_done or contradicts_current):
        return None

    reasons: list[str] = []
    if week_done:
        reasons.append("week_completed")
    if contradicts_current:
        reasons.append("schedule_mismatch")
    return {
        "from_week": st.week,
        "to_week": next_week,
        "reason": "+".join(reasons),
        "phase": phase,
        "visible_kinds": sorted(visible_kinds),
    }


_HUD_STAMINA_DENOM_RE = re.compile(r"^/(\d{2,3})$")


def _visible_hud_stamina_denom(v: View | None, ws: WeekStatus) -> int | None:
    """Return the unique visible top-HUD stamina denominator (e.g. `'/30'` -> `30`), or `None`."""
    if ws.max_stamina is not None:
        return ws.max_stamina
    if v is None:
        return None
    denoms: set[int] = set()
    for e in v.elements:
        if e.kind not in ("text", "icon", "button"):
            continue
        if e.box[1] >= 0.12 or not (0.25 <= e.centre[0] <= 0.75):
            continue
        txt = re.sub(r"\s+", "", unicodedata.normalize("NFKC", e.text or ""))
        m = _HUD_STAMINA_DENOM_RE.fullmatch(txt)
        if m:
            denoms.add(int(m.group(1)))
    return next(iter(denoms)) if len(denoms) == 1 else None


def _week_hud_fallback_info(
    st: ProduceState,
    ws: WeekStatus,
    options: Sequence[Mapping[str, Any]],
    *,
    v: View | None = None,
) -> dict[str, Any] | None:
    """Return fallback metadata when an incomplete `week_schedule` HUD can safely fall back
    to tracked `st.week` / `st.stats` / `st.stamina` after bounded retries, or `None` to hold fail-closed."""
    if (
        ws.has_merged_option
        or ws.p_points is None
        or st.stats_suspect
        or not options
    ):
        return None
    if not isinstance(st.week, int) or not (1 <= st.week <= st.total_weeks):
        return None
    if ws.week is not None and ws.week != st.week:
        return None
    if st.difficulty != "legend" or st.total_weeks != LEGEND_TOTAL_WEEKS:
        return None

    spec = _week_schedule_spec(st.week)
    if spec is None or not _week_options_match_spec(options, spec, require_complete=False):
        return None

    retries_done = st._week_hud_incomplete_streak - 1

    if ws.stamina is None or ws.max_stamina is None:
        # Clipped stamina numerator fallback (e.g. `"/30"`): strictly fail-closed and never
        # stacked with missing-stat fallback.
        if ws.stamina is not None:
            return None
        if ws.p_points != st.p_points:
            return None
        if any(ws.stats.get(k) is None or ws.stats[k] != st.stats.get(k) for k in ("vo", "da", "vi")):
            return None
        if (
            type(st.stamina) is not int
            or type(st.max_stamina) is not int
            or not (0 < st.stamina <= st.max_stamina)
        ):
            return None
        denom = _visible_hud_stamina_denom(v, ws)
        if denom is None or denom != st.max_stamina:
            return None
        if not _week_options_match_spec(options, spec, require_complete=True):
            return None
        if retries_done < _WEEK_HUD_MULTI_OPTION_RETRY_THRESHOLD:
            return None
        return {
            "mode": "tracked_stamina",
            "tracked_week": st.week,
            "missing_week": ws.week is None,
            "missing_stats": [],
            "stamina": st.stamina,
            "max_stamina": st.max_stamina,
            "retries": retries_done,
        }

    readable_stats = tuple(k for k in ("vo", "da", "vi") if ws.stats.get(k) is not None)
    missing_stats = tuple(k for k in ("vo", "da", "vi") if ws.stats.get(k) is None)
    if len(readable_stats) < 2:
        return None
    if any(ws.stats[k] != st.stats.get(k) for k in readable_stats):
        return None
    if any(not isinstance(st.stats.get(k), int) or st.stats[k] <= 0 for k in missing_stats):
        return None

    expected_kinds, _, is_lesson_trio_week = spec
    visible_kinds = frozenset(str(o.get("kind") or "") for o in options if o.get("kind"))

    is_sole_option = (
        len(options) == 1
        and len(expected_kinds) == 1
        and visible_kinds == expected_kinds
        and not is_lesson_trio_week
    )
    if is_sole_option:
        threshold = _WEEK_HUD_SOLE_OPTION_RETRY_THRESHOLD
        mode = "sole_option"
    else:
        if not _week_options_match_spec(options, spec, require_complete=True):
            return None
        threshold = _WEEK_HUD_MULTI_OPTION_RETRY_THRESHOLD
        mode = "tracked_stats"

    if retries_done < threshold:
        return None
    return {
        "mode": mode,
        "tracked_week": st.week,
        "missing_week": ws.week is None,
        "missing_stats": list(missing_stats),
        "retries": retries_done,
    }


def _schedule_badge(v: View) -> El | None:
    badges = [e for e in v.elements if _clean(e.text).upper() in _SCHEDULE_BADGE_LABELS
              and e.centre[1] >= 0.72]
    return badges[0] if len(badges) == 1 else None


def _schedule_partial_badge(v: View, pick: Mapping[str, Any] | None) -> El | None:
    """Find a truncated `SELECT` badge directly below a saved `last_week_pick` anchor."""
    if not pick or not pick.get("point"):
        return None
    px, py = float(pick["point"][0]), float(pick["point"][1])
    hits = [
        e for e in v.elements
        if _clean(e.text).upper() in _SCHEDULE_PARTIAL_BADGE_LABELS
        and abs(e.centre[0] - px) <= 0.09
        and -0.02 <= e.centre[1] - py <= 0.07
    ]
    return hits[0] if len(hits) == 1 else None


def _boxes_overlap(a: Sequence[float], b: Sequence[float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _schedule_tooltip(v: View) -> El | None:
    """Return the unique selected-activity tooltip bubble on `week_schedule`, if present."""
    if v.dialog or any("行動を選択" in _clean(e.text) for e in v.elements):
        return None
    hits = [
        e for e in v.elements
        if e.kind == "button"
        and e.state != "dim"
        and e.box[2] >= 0.40
        and 0.55 <= e.centre[1] <= 0.72
        and "。" in (e.text or "")
    ]
    return hits[0] if len(hits) == 1 else None


_SCHEDULE_TOOLTIP_KINDS = ("class", "consult", "training", "outing", "rest", "lesson", "allowance")


def _tooltip_matches_schedule_activity(
    tooltip_text: str,
    kind: str | None,
    stat: str | None = None,
    label: str = "",
) -> bool:
    """Verify that a selected `week_schedule` tooltip bubble describes the given activity."""
    t = _clean(tooltip_text).replace("体カ", "体力")
    if not t:
        return False
    lbl = _clean(label).replace("别", "別")
    if kind == "class" or "授業" in lbl:
        return "選択肢により様々な効果" in t or ("体力を消費" in t and "パラメータを獲得" in t)
    if kind == "consult" or "相談" in lbl:
        return "様々なメリット効果" in t or ("Pポイントを消費" in t and "回復" not in t and "カスタマイズ" not in t)
    if kind in ("training", "special_guidance") or "特別指導" in lbl:
        return "カスタマイズ" in t
    if kind == "outing" or "おでかけ" in lbl:
        return ("Pポイントを消費" in t and "体力を回復" in t) or "おでかけ" in t
    if kind == "rest" or "休む" in lbl:
        return "体力を回復" in t and "Pポイントを消費" not in t
    if kind == "lesson":
        stat_word = {"vo": "ボーカル", "da": "ダンス", "vi": "ビジュアル"}.get((stat or "").lower())
        if stat_word:
            return stat_word in t and "上昇" in t
        return any(w in t for w in ("ボーカル", "ダンス", "ビジュアル")) and "上昇" in t
    if kind == "allowance" or "活動支給" in lbl:
        return "Pポイント" in t and ("獲得" in t or "手に入" in t)
    return False


def _tooltip_matches_any_schedule_activity(tooltip_text: str) -> bool:
    return any(_tooltip_matches_schedule_activity(tooltip_text, kind) for kind in _SCHEDULE_TOOLTIP_KINDS)


def _week_pick_selection_evidence(
    v: View,
    ws: WeekStatus,
    pick: Mapping[str, Any],
) -> tuple[El | None, El | None, bool]:
    """Detect selection evidence around a saved `last_week_pick` when its tile label is occluded.

    Returns `(confirm_el, partial_badge, has_tooltip)`.
    """
    has_tooltip = _schedule_tooltip(v) is not None
    partial_badge = _schedule_partial_badge(v, pick)
    pt = pick.get("point")
    if not pt or len(pt) < 2:
        return None, partial_badge, has_tooltip
    px, py = float(pt[0]), float(pt[1])
    saved_box = pick.get("box")
    other_boxes = [o.box for o in ws.options]

    # 1. Active `primary` tile/slot directly above the saved anchor (e.g. expanded SP Da.レッスン).
    primary_hits = [
        e for e in v.elements
        if e.kind in ("button", "tile", "icon")
        and e.state == "primary"
        and e.text
        and abs(e.centre[0] - px) <= max(e.box[2] / 2, 0.08)
        and -0.03 <= py - e.centre[1] <= max(0.14, 1.5 * e.box[3])
        and not any(_boxes_overlap(e.box, ob) for ob in other_boxes)
    ]
    if len(primary_hits) == 1 and (has_tooltip or partial_badge is not None):
        return primary_hits[0], partial_badge, has_tooltip

    # 2. Partial/truncated label fragment of the saved tile directly at the saved anchor (e.g. `Da.`).
    prev_label = _clean(str(pick.get("label") or ""))
    prev_stat = str(pick.get("stat") or "").lower()
    if has_tooltip and len(prev_label) >= 2:
        frag_hits = []
        for e in v.elements:
            if e.state == "dim" or not e.text or any(_boxes_overlap(e.box, ob) for ob in other_boxes):
                continue
            ct = _clean(e.text)
            if len(ct) < 2:
                continue
            matches_prefix = prev_label.startswith(ct) or (
                bool(prev_stat) and ct.lower().startswith(prev_stat + ".")
            )
            if not matches_prefix:
                continue
            near_x = (
                saved_box is not None
                and len(saved_box) == 4
                and saved_box[0] - 0.03 <= e.centre[0] <= saved_box[0] + saved_box[2] + 0.03
            ) or abs(e.centre[0] - px) <= 0.10
            if near_x and abs(e.centre[1] - py) <= 0.05:
                frag_hits.append(e)
        if len(frag_hits) == 1:
            return frag_hits[0], partial_badge, has_tooltip

    return None, partial_badge, has_tooltip


def _is_skip_control_text(text: str) -> bool:
    """True for `SKIP`, 1-2 char icon-prefixed `DSKIP`/`dSKIP`/`>SKIP`, or `スキップ`."""
    ct = _clean(text)
    if not ct:
        return False
    u = ct.upper()
    return u == "SKIP" or (len(u) <= 6 and u.endswith("SKIP")) or "スキップ" in ct


def _is_story_dialogue_control(e: El) -> bool:
    """True for story fast-forward/skip pills along the top or bottom bar (often tagged `dim`)."""
    if e.kind not in ("button", "text", "icon"):
        return False
    cy = e.centre[1]
    if not (cy >= 0.85 or cy <= 0.15):
        return False
    ct = _clean(e.text)
    return bool(ct) and ("早送り" in ct or ct == "早送" or _is_skip_control_text(ct))


def _anchored_dialogue_control(v: View, tap: Mapping[str, Any]) -> bool:
    """Verify a planned story fast-forward/skip control against `v`, allowing translucent `dim` fill."""
    label = _clean(str(tap.get("label") or ""))
    point = tap.get("point")
    if not label or not point or tap.get("drag_to") or "retry_point" in tap:
        return False
    return any(
        _is_story_dialogue_control(e)
        and _clean(e.text) == label
        and all(abs(a - b) < 0.001 for a, b in zip(point, e.centre, strict=True))
        for e in v.elements
    )


def _anchored_home_resume_control(v: View, tap: Mapping[str, Any]) -> bool:
    """Verify Home's translucent `プロデュース中` resume pill against `v`, allowing `dim` fill."""
    if v.dialog or not v.is_home:
        return False
    label = _clean(str(tap.get("label") or ""))
    point = tap.get("point")
    if (
        not label
        or not point
        or tap.get("drag_to")
        or "retry_point" in tap
        or not re.fullmatch(r"プロデュース中(?:\d+週目)?", label)
    ):
        return False
    matches = [
        e
        for e in v.elements
        if e.kind in ("button", "text")
        and e.centre[1] >= 0.65
        and _clean(e.text) == label
        and all(abs(a - b) < 0.001 for a, b in zip(point, e.centre, strict=True))
    ]
    return len(matches) == 1


def _dialogue_line(v: View) -> El | None:
    """Pick the longest safe dialogue body line when no skip/fast-forward control is anchored."""
    if v.dialog or any(e.kind == "tile" for e in v.elements):
        return None
    if any(
        e.kind in ("text", "button")
        and 0.60 <= e.centre[1] <= 0.75
        and resolve.rules_canonical("drink", _clean(e.text)) is not None
        for e in v.elements
    ):
        return None
    candidates = [
        e for e in v.elements
        if e.kind == "text"
        and e.state != "dim"
        and 0.68 <= e.centre[1] <= 0.88
        and len(_clean(e.text)) >= 4
        and not inspect_produce_screen(View([e], v.ts)).danger.dangerous
    ]
    return max(candidates, key=lambda e: len(_clean(e.text)), default=None)


def _anchored_tap(v: View, tap: Mapping[str, Any]) -> bool:
    """Check the planned label and every tap endpoint against the current scene."""
    label = _clean(str(tap.get("label") or ""))
    point = tap.get("point")
    if not label or not point or tap.get("drag_to"):
        return False
    if "overflow_row" in tap:
        # Independently rebind the derived checkbox to the same named row.
        dp = parse_drink_offers(v)
        _bind_overflow_rows(v, dp)
        _resolve_overflow_names(dp.overflow_rows)
        return bool(dp.is_overflow and "retry_point" not in tap and len(dp.overflow_rows) == produce_pick.DEFAULT_MAX_DRINK_SLOTS + 1
                    and all(row.drink_name for row in dp.overflow_rows)
                    and sum(row.index == tap["overflow_row"] and _clean(row.drink_name) == label and list(row.point) == point
                            for row in dp.overflow_rows) == 1)
    for e in v.elements:
        if not e.text or _clean(e.text) != label:
            continue
        if e.state == "disabled":
            continue
        if e.state == "dim":
            if not _is_result_generate_label(label):
                continue
            from gk.agent import memory_finish

            if not memory_finish.is_active_generate_control(e):
                continue
        # A real generated-memory button can have an interior alternate target.
        if _is_result_generate_label(label):
            x, y, w, h = e.box
            if all(x <= px <= x + w and y <= py <= y + h for px, py in (point, tap.get("retry_point", point))):
                return True
        if all(abs(a - b) < 0.001 for a, b in zip(point, e.centre, strict=True)) and "retry_point" not in tap:
            return True
    return False


def _normalize_banner_text(observed: str) -> str:
    return re.sub(r"(?<=[\u3040-\u30ff])[\-−]", "ー", _clean(observed))


def _resolve_card_from_banner_text(text: str) -> str | None:
    """Resolve a canonical card name from a receipt title, tolerating a 1-2 char leading icon prefix."""
    obs = _normalize_banner_text(text)
    if not obs:
        return None
    for candidate in (obs, obs[1:], obs[2:]):
        if len(candidate) >= 2 and (card := resolve.rules_canonical("card", candidate)):
            return card
    return None


def _matches_banner_title(observed: str, canonical: str) -> bool:
    """Match a reward banner title allowing a 1-2 char icon prefix or bounded OCR similarity."""
    obs = _normalize_banner_text(observed)
    exp = _clean(canonical)
    if not obs or not exp:
        return False
    if obs == exp:
        return True
    if len(obs) in (len(exp) + 1, len(exp) + 2) and obs.endswith(exp):
        return True
    from gk.agent import supply
    return any(
        supply.effect_matches(candidate, exp)
        for candidate in (obs, obs[1:] if len(obs) > len(exp) else "")
        if candidate
    )


def _popup_tiles(v: View) -> list[El]:
    tiles = list(v.all("tile"))
    if not tiles:
        return []
    # Anchor-derived bottom-strip exclusion (aligned with bottom inventory controls or below
    # popup text content) and relative-area noise filtering so tiny artifacts and bottom-bar
    # drink slots never mask a real centered reward tile.
    max_area = max(t.box[2] * t.box[3] for t in tiles)
    strip_anchors = [
        e for e in v.elements
        if e.kind == "button" and e.box[1] > 0.85 and _clean(e.text) in ("+", "＋", "国", "")
    ]
    content_bottom = max(
        (e.box[1] + e.box[3] for e in v.elements if e.kind in ("text", "button") and e.box[1] < 0.85),
        default=0.0,
    )
    out: list[El] = []
    for e in tiles:
        area = e.box[2] * e.box[3]
        in_bottom_strip = any(
            abs(e.centre[1] - a.centre[1]) <= max(e.box[3], a.box[3])
            for a in strip_anchors
        )
        below_content_edge = e.box[1] >= max(content_bottom, 0.88) and area < 0.015
        if in_bottom_strip and (area < 0.015 or area < 0.35 * max_area):
            continue
        if below_content_edge and (e.tile_class == "drink" or area < 0.25 * max_area or area < 0.004):
            continue
        if max_area >= 0.01 and area < 0.12 * max_area:
            continue
        out.append(e)
    return out


_PASSIVE_SELECT_DESC_RE = re.compile(
    r"(?:[0-9０-９一二三四五]?枚|まで)?選択(?:時|して(?!くだ)|て獲得|し(?!てくだ)|肢を追加)"
)
_CARD_CHANGE_TO_RE = re.compile(r"にチェ[ン]?ジ|にチエンジ")
_CARD_CHANGE_PAST_RE = re.compile(r"(?:にチェ[ン]?ジ|にチエンジ)(?:しました|した)[!。]?$")
_CARD_CHANGE_WO_RE = re.compile(r"[をが].+?(?:にチェ[ン]?ジ|にチエンジ)(?:しました|した)?[!。]?$")
_PASSIVE_REWARD_WORDS: tuple[str, ...] = (
    "獲得しました",
    "を強化しました",
    "獲得Pポイント",
    "が強化されました",
    "を削除しました",
    "が削除されました",
    "が上昇しました",
    "上昇した!",
)
_PASSIVE_GAIN_PPOINT_RE = re.compile(r"(?<!を)獲得Pポイント")
_REWARD_BLOCKED_WORDS: tuple[str, ...] = (
    "選択", "決定", "受け取", "購入", "交換", "キャンセル", "使う", "捨てる",
    "削除する", "除去", "更新", "支払", "確認", "ジュエル", "再挑戦", "SELECT",
)
_CARD_UPGRADE_ANNOUNCE_RE = re.compile(r"^(.+?)(?:を強化しました|が強化されました)[!。]?$")
_CARD_DELETE_ANNOUNCE_RE = re.compile(r"^(.+?)(?:を削除しました|が削除されました)[!。]?$")
_CARD_ACQUIRE_ANNOUNCE_RE = re.compile(r"^(.+?)を獲得しました[!。]?$")


def _is_card_change_announcement(text: str) -> bool:
    clean = _clean(text)
    if _CARD_CHANGE_PAST_RE.search(clean):
        return True
    if not _CARD_CHANGE_TO_RE.search(clean):
        return False
    if any(tok in clean for tok in ("を選択して", "異なる", "チェンジ時", "チェジ時", "チエンジ時")):
        return False
    return bool(_CARD_CHANGE_WO_RE.search(clean))


def _has_passive_word(text: str) -> bool:
    clean = _clean(text)
    return (
        any(word != "獲得Pポイント" and word in clean for word in _PASSIVE_REWARD_WORDS)
        or bool(_PASSIVE_GAIN_PPOINT_RE.search(clean))
        or _is_card_change_announcement(clean)
    )


def _has_card_action_announcement(v: View) -> bool:
    for text in _announcement_texts(v):
        if (
            _CARD_UPGRADE_ANNOUNCE_RE.fullmatch(text)
            or _CARD_DELETE_ANNOUNCE_RE.fullmatch(text)
            or _CARD_ACQUIRE_ANNOUNCE_RE.fullmatch(text)
            or _is_card_change_announcement(text)
        ):
            return True
    return False


def _announcement_texts(v: View) -> list[str]:
    els = sorted(
        (e for e in v.elements if e.kind in ("text", "button") and _clean(e.text)),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    texts = [_clean(e.text) for e in els]
    for a, b in zip(els, els[1:]):
        if abs(b.centre[1] - a.centre[1]) <= 0.06 and abs(b.box[0] - a.box[0]) <= 0.12:
            a_clean = _clean(a.text)
            b_clean = _clean(b.text)
            if a_clean.endswith("を獲得") and not b_clean.startswith(("しました", "した")):
                continue
            texts.append(a_clean + b_clean)
    return texts


def _is_dimmed_consult_announcement_backdrop(v: View) -> bool:
    return (
        not v.dialog
        and not any(e.state == "primary" for e in v.all("button"))
        and any(e.state == "dim" and _clean(e.text) == "相談" for e in v.all("button"))
        and _has_card_action_announcement(v)
    )


def _has_blocked_reward_controls(v: View, *, extra_words: tuple[str, ...] = ()) -> bool:
    words = (*_REWARD_BLOCKED_WORDS, *extra_words)
    consult_backdrop = _is_dimmed_consult_announcement_backdrop(v)

    def _ignore_backdrop_el(e: El) -> bool:
        if not consult_backdrop:
            return False
        clean_t = _clean(e.text)
        return (
            (e.kind == "text" and (
                "Pポイントと交換するものを選んでください" in clean_t
                or clean_t == "カスタマイズ確認"
            ))
            or (e.kind == "button" and e.state == "dim" and clean_t in ("交換する", "削除"))
        )

    for e in v.elements:
        if _ignore_backdrop_el(e):
            continue
        t = _clean(e.text)
        if e.kind == "text":
            t = _PASSIVE_SELECT_DESC_RE.sub("", t)
        t_up = t.upper()
        if any(word in t_up for word in words):
            return True
    text_els = sorted(
        (e for e in v.elements if e.kind == "text" and _clean(e.text) and not _ignore_backdrop_el(e)),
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
                joined = _PASSIVE_SELECT_DESC_RE.sub("", _clean(a.text) + _clean(b.text)).upper()
                if any(word in joined for word in words):
                    return True
            if same_row_next:
                joined = _PASSIVE_SELECT_DESC_RE.sub("", _clean(left.text) + _clean(right.text)).upper()
                if any(word in joined for word in words):
                    return True
    return False


def _is_blocked_reward_view(v: View) -> bool:
    return _has_blocked_reward_controls(v)


def _effect_readings(below: Sequence[El]) -> list[str]:
    """Expand below-banner effect elements into whole texts, whitespace-split lines, and adjacent joins."""
    readings: list[str] = []
    for e in below:
        text = e.text
        if not text:
            continue
        readings.append(text)
        parts = [part for part in re.split(r"\s+", text.strip()) if part]
        if len(parts) > 1:
            readings.extend(parts)
            readings.extend(a + b for a, b in zip(parts, parts[1:]))
    readings.extend(
        a.text + b.text
        for a, b in zip(below, below[1:])
        if abs(b.centre[1] - a.centre[1]) < 2 * max(a.box[3], b.box[3], 0.015)
    )
    return readings


def _card_reveal_effects_match(
    v: View,
    banner: El,
    name: str,
    *,
    require_below_banner: bool = False,
) -> bool:
    """Confirm a single-card reveal via once/unique/exhaust flags or corroborated effect lines below banner."""
    if require_below_banner:
        if any(
            e.centre[1] > banner.centre[1]
            and any(tok in _clean(e.text) for tok in ("レッスン中1回", "重複不可", "消去"))
            for e in v.all("text")
        ):
            return True
    elif any(
        any(tok in _clean(e.text) for tok in ("レッスン中1回", "重複不可", "消去"))
        for e in v.elements
        if e.kind in ("text", "button")
    ):
        return True

    effect = (rulelang.card_db().get(name) or {}).get("source_text", [])
    if not effect:
        return False
    below = sorted(
        (
            e for e in v.elements
            if e.kind in ("text", "button")
            and e is not banner
            and (e.kind == "text" or e.state not in ("primary", "dim"))
            and e.centre[1] > banner.centre[1]
        ),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    if not below:
        return False
    from gk.agent import supply

    readings = _effect_readings(below)
    matched = 0
    for line in effect:
        clean_line = _clean(line)
        if not clean_line:
            continue
        pat = re.compile(rf"(?<!\d){re.escape(clean_line)}(?!\d)")
        if any(supply.effect_matches(r, line) or pat.search(_clean(r)) for r in readings):
            matched += 1
    return matched >= min(len(effect), 2) and matched >= 1


def _single_card_popup_match(v: View, report: Mapping[str, Any]) -> tuple[El, str] | None:
    """Match a single-tile card reveal banner/title under `card_popup` or shadowed `pitem_popup`."""
    if _has_card_action_announcement(v):
        return None
    popup_tiles = _popup_tiles(v)
    cues = (report.get("recommendation") or {}).get("cues") or (report.get("screen_info") or {}).get("cues") or ()
    primary = [e for e in v.all("button") if e.state == "primary"]
    if len(popup_tiles) != 1 or len(primary) != 1 or not any(c in cues for c in ("card_popup", "pitem_popup")):
        return None
    tile = popup_tiles[0]
    if tile.tile_class in ("item", "drink"):
        return None
    tile_name = resolve.rules_canonical("card", tile.text) if tile.text else None
    if tile.text and not tile_name:
        return None
    raw_acquired = (report.get("parsed") or {}).get("acquired_card") or ""
    acquired = resolve.rules_canonical("card", raw_acquired) if raw_acquired else None

    candidates: list[str] = []
    if acquired:
        if not tile_name or _clean(acquired).removesuffix("+") == _clean(tile_name).removesuffix("+"):
            candidates.append(acquired)
    elif tile_name:
        if not _clean(tile_name).endswith("+"):
            up_name = resolve.rules_canonical("card", f"{tile_name}+")
            if up_name and up_name in rulelang.card_db():
                candidates.append(up_name)
        candidates.append(tile_name)
    else:
        for e in v.elements:
            if e.kind in ("text", "button") and e.state != "dim" and e is not primary[0]:
                if cand := resolve.rules_canonical("card", e.text):
                    if cand not in candidates:
                        candidates.append(cand)

    for name in candidates:
        is_shadowed_plus = (
            acquired is None
            and tile_name is not None
            and not _clean(tile_name).endswith("+")
            and _clean(name) == _clean(f"{tile_name}+")
        )
        if is_shadowed_plus:
            banner_ok = (
                resolve.rules_canonical("card", primary[0].text) == name
                or _matches_banner_title(primary[0].text, name)
            )
            titles = [
                e for e in v.elements
                if e.kind in ("text", "button")
                and e.state != "dim"
                and e is not primary[0]
                and (
                    resolve.rules_canonical("card", e.text) == name
                    or _clean(e.text) == _clean(name)
                    or ocr_norm.fold_jp_ocr(e.text) == ocr_norm.fold_jp_ocr(name)
                )
            ]
        else:
            banner_ok = _matches_banner_title(primary[0].text, name)
            titles = [
                e for e in v.elements
                if e.kind in ("text", "button")
                and e.state != "dim"
                and e is not primary[0]
                and (
                    _clean(e.text) == _clean(name)
                    or ocr_norm.fold_jp_ocr(e.text) == ocr_norm.fold_jp_ocr(name)
                )
            ]
        if len(titles) == 1 and banner_ok and _card_reveal_effects_match(v, primary[0], name):
            return titles[0], name
        if (
            not titles
            and banner_ok
            and tile_name is not None
            and _clean(name).removesuffix("+") == _clean(tile_name).removesuffix("+")
            and primary[0].centre[1] > tile.centre[1]
            and not any(
                _clean(e.text) in ("決定", "キャンセル", "受け取る", "選択", "交換", "交換する")
                for e in v.elements
            )
            and _card_reveal_effects_match(v, primary[0], name, require_below_banner=True)
        ):
            return primary[0], name
    return None


def _reward_line(v: View, report: Mapping[str, Any]) -> El | None:
    """A passive receipt needs an observed anchor, even when its name is unreadable."""
    popup_tiles = _popup_tiles(v)
    cues = (report.get("recommendation") or {}).get("cues", ())
    if "メモリー効果" in cues:
        mem_headers = [e for e in v.elements if _clean(e.text) == "メモリー効果"]
        if len(mem_headers) == 1:
            popup_tiles = [t for t in popup_tiles if not _is_memory_header_thumbnail(t, mem_headers[0])]
    is_reward_summary = "獲得Pポイント" in cues and any("獲得アイテム" in _clean(e.text) for e in v.elements)
    allow_consult_backdrop = (
        _is_dimmed_consult_announcement_backdrop(v)
        and len([t for t in popup_tiles if t.box[2] >= 0.25 and 0.30 <= t.centre[0] <= 0.70]) <= 1
    )
    if v.dialog or (len(popup_tiles) > 1 and not is_reward_summary and not allow_consult_backdrop):
        return None
    primary = [e for e in v.all("button") if e.state == "primary"]
    if _is_blocked_reward_view(v):
        return None
    if "判定" in cues and not primary:
        return next((e for e in v.elements if e.state != "dim" and _clean(e.text) == "判定"), None)
    if "メモリー効果" in cues and not popup_tiles and len(primary) == 2:
        return next((e for e in primary if _clean(e.text) == "メモリー効果"
                     and any(resolve.rules_canonical("card", b.text) for b in primary if b != e)), None)
    if primary:
        # Rainbow title strip on the earned item is itself detected as a primary button.
        item = report["parsed"].get("item")
        if (len(primary) == 1 and item and _matches_banner_title(primary[0].text, item)
                and resolve.rules_canonical("item", item)
                and not any(_clean(e.text) in ("決定", "キャンセル", "受け取る") for e in v.elements)):
            return primary[0]
    if (match := _single_card_popup_match(v, report)) is not None:
        return match[0]
    has_passive_announcement = any(
        _has_passive_word(e.text) for e in v.elements if e.kind in ("text", "button")
    ) or any(_has_passive_word(t) for t in _announcement_texts(v))
    if primary and not (
        len(primary) == 1 and _clean(primary[0].text) == "戻す" and has_passive_announcement
    ):
        return None
    if not primary and "合格条件" in (report.get("recommendation") or {}).get("cues", ()):
        conditions = [e for e in v.elements if e.kind == "text" and e.state != "dim" and "合格条件" in _clean(e.text)]
        if (len(conditions) == 1 and any(re.search(r"\d+位以[内上]", _clean(e.text)) for e in v.elements)
                and not any(_clean(e.text) in ("再挑戦", "決定", "挑戦する", "キャンセル", "閉じる", "ショップ") for e in v.elements)):
            return conditions[0]
    labels = [_clean(report["parsed"].get(k) or "") for k in ("item", "acquired_card")]
    card_label = _clean(report["parsed"].get("acquired_card") or "")
    if not primary and "card_popup" in cues and len(popup_tiles) == 1:
        markers = [e for e in v.elements if e.kind in ("text", "button") and e.state != "dim"
                   and _clean(e.text).startswith("レッスン中1回")]
        if len(markers) == 1 and any(_clean(e.text) == "NEW" for e in v.all("text")):
            return markers[0]
    for allow_dim in (False, True):
        for e in v.elements:
            if e.kind not in ("text", "button") or (e.state == "dim" and not allow_dim):
                continue
            text = _clean(e.text)
            if (_has_passive_word(text)
                    or (not primary and not allow_dim and (
                        any(c in _POST_PRODUCE_BANNER_MARKERS and _clean(c) in text for c in cues)
                        or any(name and (name == text or (len(text) == len(name)+1 and text[1:] == name
                                and any(c in cues for c in ("card_popup", "pitem_popup")))) for name in labels)
                    ))):
                return e
        if not allow_dim and not primary and "card_popup" in cues and card_label:
            for e in v.elements:
                if e.kind not in ("button", "text") or e.state == "dim":
                    continue
                text = _clean(e.text)
                if text.startswith(card_label) and len(text) > len(card_label):
                    tail = text[len(card_label):]
                elif len(text) > len(card_label) + 1 and text[1:].startswith(card_label):
                    tail = text[len(card_label) + 1:]
                else:
                    continue
                if e.kind == "button" or any(tok in tail for tok in ("レッスン中", "使用時", "消去")):
                    return e
    # Split-line passive announcement fallback (e.g. `思考の基本を削除` + `しました`).
    els = sorted(
        (e for e in v.elements if e.kind in ("text", "button") and _clean(e.text)),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    for allow_dim in (False, True):
        for a, b in zip(els, els[1:]):
            if (a.state == "dim" or b.state == "dim") and not allow_dim:
                continue
            if abs(b.centre[1] - a.centre[1]) <= 0.06 and abs(b.box[0] - a.box[0]) <= 0.12:
                a_clean = _clean(a.text)
                b_clean = _clean(b.text)
                if a_clean.endswith("を獲得") and not b_clean.startswith(("しました", "した")):
                    continue
                if _has_passive_word(a_clean + b_clean):
                    return a
    return None


async def _verify_growth(r: Run, v: View, state: ProduceState) -> None:
    """Read a changed complete row twice. An unreadable frame cannot create or update growth rates."""
    if state.difficulty != "legend" or not state.idol:
        return
    candidate = growth.observation(v, state.idol)
    if not candidate or candidate == state.growth_reading:
        return
    reader = getattr(getattr(r, "service", None), "reader", None)
    if not reader or not hasattr(r, "frame"):
        return
    try:
        fresh = _as_view(await asyncio.to_thread(reader, await r.frame()))
    except (OSError, TimeoutError, ValueError):
        return
    if growth.observation(fresh, state.idol) == candidate:
        state.growth_reading = candidate


_EVENT_TOOLTIP_HINTS: tuple[str, ...] = (
    "体力", "元気", "Pポイント", "スキルカード", "Pドリンク", "Pアイテム",
    "ボーカル", "ダンス", "ビジュアル", "上昇", "減少", "獲得",
    "強化", "チェンジ", "削除", "トラブル", "トラプル", "ランダム",
)


_FALLBACK_P_POINTS_READER: Any = None


def _get_fallback_p_points_reader() -> Any:
    global _FALLBACK_P_POINTS_READER
    if _FALLBACK_P_POINTS_READER is None:
        from gk.agent.reader import Reader
        _FALLBACK_P_POINTS_READER = Reader()
    return _FALLBACK_P_POINTS_READER


def _reread_crop_text_sync(
    frame: Any,
    box: tuple[float, float, float, float],
    reader: Any,
    *,
    scale: int = 1,
) -> str | None:
    """Synchronously re-read a normalized box crop with optional cubic upscaling and 24 px replicate padding."""
    if frame is None or getattr(frame, "ndim", 0) < 2 or reader is None:
        return None
    fh, fw = frame.shape[:2]
    x0 = max(0, int(math.floor(box[0] * fw)))
    y0 = max(0, int(math.floor(box[1] * fh)))
    x1 = min(fw, int(math.ceil((box[0] + box[2]) * fw)))
    y1 = min(fh, int(math.ceil((box[1] + box[3]) * fh)))
    if x1 <= x0 or y1 <= y0:
        return None
    import cv2
    from gk.agent import vision
    crop = frame[y0:y1, x0:x1]
    if scale > 1:
        crop = cv2.resize(crop, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    padded = cv2.copyMakeBorder(crop, 24, 24, 24, 24, cv2.BORDER_REPLICATE)
    scene = reader(padded)
    items = [
        item for item in ((scene or {}).get("elements") or ())
        if isinstance(item, Mapping)
        and item.get("kind") in ("text", "button")
        and (item.get("text") or "").strip()
        and len(item.get("box") or ()) == 4
        and item["box"][2] > 0 and item["box"][3] > 0
    ]
    if not items:
        return None
    ordered = vision.order_reading_rows(items, row_tol=0.5)
    joined = " ".join(str(item.get("text") or "").strip() for item in ordered).strip()
    return joined or None


async def _reread_crop_text(
    frame: Any,
    box: tuple[float, float, float, float],
    reader: Any,
    *,
    scale: int = 1,
) -> str | None:
    """Re-read a normalized box crop with optional cubic upscaling and 24 px replicate padding."""
    return await asyncio.to_thread(_reread_crop_text_sync, frame, box, reader, scale=scale)


async def _reread_event_tooltip(
    r: Run, v: View, *, scale: int = 1, frame: Any = None,
) -> tuple[View | None, Any]:
    """Re-read a wide multi-line event preview tooltip via a padded frame crop when OCR misordered or dropped text."""
    reader = getattr(getattr(r, "service", None), "reader", None)
    if not reader or not hasattr(r, "frame") or v.dialog:
        return None, frame
    parsed = parse_event_screen(v)
    if not parsed.choices or not parsed.selected_choice:
        return None, frame
    min_choice_cy = min(c.centre[1] for c in parsed.choices)
    candidates = [
        el for el in v.elements
        if el.kind == "button"
        and el.state != "primary"
        and el.box[0] < 0.25
        and el.box[2] >= 0.45
        and el.box[3] >= 0.07
        and 0.32 <= el.centre[1] <= 0.54
        and el.centre[1] < min_choice_cy
        and any(tok in _clean(el.text) for tok in _EVENT_TOOLTIP_HINTS)
    ]
    loose_texts: list[El] = []
    if len(candidates) == 1:
        btn = candidates[0]
        crop_box = btn.box
        prior_text = btn.text
    elif len(candidates) == 0:
        min_choice_top = min(c.box[1] for c in parsed.choices)
        top_bound = max(
            [0.32]
            + [
                el.box[1] + el.box[3] + 0.005
                for el in v.elements
                if el.kind == "text"
                and 0.24 <= el.centre[1] <= 0.33
                and (_clean(el.text).startswith("/") or _clean(el.text) == "13000" or _clean(el.text).endswith("3000"))
            ]
        )
        loose_texts = [
            el for el in v.elements
            if el.kind == "text"
            and top_bound <= el.centre[1] <= min_choice_top - 0.015
            and el.box[0] < 0.58
            and (ct := _clean(el.text))
            and (len(ct) > 1 or ("\u3040" <= ct <= "\u30ff") or ("\u4e00" <= ct <= "\u9fff") or ct == "ー")
            and not ct.isdigit()
            and not ct.startswith("/")
        ]
        if not loose_texts or not any(
            tok in _clean("".join(el.text for el in loose_texts)) for tok in _EVENT_TOOLTIP_HINTS
        ):
            return None, frame
        from gk.agent import vision
        x0 = max(0.0, min(el.box[0] for el in loose_texts) - 0.02)
        y0 = max(0.0, min(el.box[1] for el in loose_texts) - 0.01)
        x1 = min(1.0, max(el.box[0] + el.box[2] for el in loose_texts) + 0.02)
        y1 = min(1.0, max(el.box[1] + el.box[3] for el in loose_texts) + 0.01)
        crop_box = (x0, y0, x1 - x0, y1 - y0)
        ordered = vision.order_reading_rows(loose_texts, row_tol=0.6)
        prior_text = " ".join(el.text for el in ordered)
    else:
        return None, frame
    if frame is None:
        from gk.agent.actions import Failed
        try:
            frame = await r.frame()
        except (Failed, OSError, TimeoutError):
            return None, None
    joined = await _reread_crop_text(frame, crop_box, reader, scale=scale)
    if not joined or _clean(joined) == _clean(prior_text):
        return None, frame
    if len(candidates) == 1:
        elements = [
            El(el.kind, el.box, joined, el.state, el.badge, el.tile_class) if el is btn else el
            for el in v.elements
        ]
    else:
        loose_ids = {id(el) for el in loose_texts}
        first_id = id(loose_texts[0])
        elements = []
        for el in v.elements:
            if id(el) == first_id:
                elements.append(El("text", crop_box, joined, "", False, ""))
            elif id(el) not in loose_ids:
                elements.append(el)
    return View(elements, v.ts), frame


async def _reread_week_stamina(r: Run, v: View) -> View:
    """Re-read top-bar stamina with 2x/3x padded crops when map or picker OCR drops or misreads `/`."""
    reader = getattr(getattr(r, "service", None), "reader", None)
    if (v.dialog or not hasattr(r, "frame") or not reader
            or not any(w in e.text for e in v.elements for w in (
                "行動を選択", "選んでください", "受け取る", "特別指導", "特别指導", "相談", "カスタマイズメニュー",
            ))):
        return v
    ws = parse_week_status(v)
    if ws.stamina is not None and ws.max_stamina is not None:
        return v
    p_el = None
    if ws.p_points is not None:
        p_cands = [
            e for e in v.elements
            if e.kind in ("text", "button")
            and 0.28 <= e.centre[0] <= 0.72
            and e.centre[1] < 0.15
            and norm(e.text) == str(ws.p_points)
        ]
        if len(p_cands) == 1:
            p_el = p_cands[0]
    candidates = [
        e for e in v.elements
        if e.kind in ("text", "button")
        and 0.28 <= e.centre[0] <= 0.72
        and 0.0 < e.centre[1] < 0.12
        and e.box[2] > 0 and e.box[3] > 0
        and re.fullmatch(r"[^\d\s/]{0,2}(?:\d{4,7}|\d{1,3}[/|｜lI!]\d{1,3})", norm(e.text))
        and (p_el is None or e.centre[1] < p_el.centre[1])
    ]
    if len(candidates) != 1:
        return v
    el = candidates[0]
    from gk.agent.actions import Failed
    try:
        frame = await r.frame()
    except (Failed, OSError, TimeoutError):
        return v
    for scale in (2, 3):
        joined = await _reread_crop_text(frame, el.box, reader, scale=scale)
        if not joined:
            continue
        updated = View(
            [El(e.kind, e.box, joined, e.state, e.badge, e.tile_class) if e is el else e for e in v.elements],
            v.ts,
        )
        updated_ws = parse_week_status(updated)
        if updated_ws.stamina is not None and updated_ws.max_stamina is not None:
            return updated
    return v


def _is_ppoints_truncation(prev_p: int | None, new_p: int | None) -> bool:
    """True when `new_p` is a strict leading-digit prefix truncation of `prev_p` (e.g. 50 -> 5, 150 -> 15)."""
    if prev_p is None or new_p is None or prev_p < 10 or not (0 < new_p < prev_p):
        return False
    return str(prev_p).startswith(str(new_p))


def _recovered_truncated_training_ppoints(st: ProduceState, observed: int | None) -> bool:
    """True when `observed` restores a same-week pre-visit balance after an earlier prefix truncation with zero debits."""
    if not _is_ppoints_truncation(observed, st.p_points):
        return False
    if training.visit_count(st) != 0:
        return False
    for ev in reversed((*st.prior_history, *st.history)):
        if ev.get("week") != st.week:
            break
        if ev.get("screen") == "consult":
            continue
        if ev.get("p_points") is not None:
            return int(ev["p_points"]) == observed
    return False


def _training_grid_contradicts_low_pp(v: View, p_points: int) -> bool:
    """True on a 特別指導 grid when `p_points < 20` yet >= 1 non-dim card tile lacks `Pポイント不足`."""
    if p_points >= 20:
        return False
    if not any(
        w in e.text
        for e in v.elements
        for w in ("特別指導", "特别指導", "カスタマイズするスキルカード")
    ):
        return False
    tiles = [e for e in v.all("tile") if e.tile_class in ("", "card") and e.state != "dim"]
    if not tiles:
        return False
    return any(not training.has_insufficient_pp_badge(v, tile) for tile in tiles)


def _week_p_points_crop_plan(
    v: View,
    state: ProduceState | None = None,
    *,
    force_on_mismatch: bool = False,
) -> tuple[tuple[float, float, float, float], list[El], int | None, bool] | None:
    """Compute stamina-anchored P-point crop box and base elements when top-bar P-points need re-reading."""
    if (v.dialog
            or not any(w in e.text for e in v.elements for w in (
                "行動を選択", "選んでください", "受け取る", "特別指導", "特别指導", "相談", "カスタマイズメニュー",
            ))):
        return None
    ws = parse_week_status(v)
    if ws.stamina is None or ws.max_stamina is None:
        return None
    suspect_truncation = (
        ws.p_points is not None
        and (
            (state is not None and _is_ppoints_truncation(state.p_points, ws.p_points))
            or _training_grid_contradicts_low_pp(v, ws.p_points)
        )
    )
    mismatch = (
        force_on_mismatch
        and state is not None
        and ws.p_points is not None
        and ws.p_points != state.p_points
    )
    if ws.p_points is not None and not suspect_truncation and not mismatch:
        return None
    stamina_cands = [
        e for e in v.elements
        if e.kind in ("text", "button")
        and 0.28 <= e.centre[0] <= 0.72
        and 0.0 < e.centre[1] < 0.12
        and e.box[2] > 0 and e.box[3] > 0
        and re.fullmatch(r"[^\d\s/]{0,2}(?:\d{1,3}[/|｜lI!]\d{1,3}|\d{1,2}[17Il|]\d{2})", norm(e.text))
    ]
    if len(stamina_cands) != 1:
        return None
    bx, by, bw, bh = stamina_cands[0].box
    if bh >= 0.06:
        crop_box = (bx + 0.40 * bw, by + 0.60 * bh, 0.60 * bw, 0.40 * bh + 0.01)
    else:
        right_limit = min(
            (
                e.box[0] - 0.005
                for e in v.elements
                if e.kind in ("text", "button")
                and e.box[0] > bx + bw
                and e.box[1] < by + 3.5 * bh
                and e.box[1] + e.box[3] > by
            ),
            default=1.0,
        )
        crop_w = min(max(bw, right_limit - bx), bw * 1.30)
        crop_h = min(0.055, max(0.042, 2.0 * bh))
        crop_box = (bx, by + bh, crop_w, min(crop_h, max(0.0, 1.0 - (by + bh))))
    stamina_cy = stamina_cands[0].centre[1]
    base_elements = list(v.elements)
    if suspect_truncation or mismatch:
        old_str = str(ws.p_points)
        old_els = [
            e for e in base_elements
            if (
                _clean(e.text) == old_str
                and 0.38 <= e.centre[0] <= 0.63
                and 0.06 <= e.centre[1] <= 0.165
                and e.centre[1] > stamina_cy
            )
        ]
        if old_els:
            old_el = old_els[0]
            ox, oy, ow, oh = old_el.box
            cx0 = min(crop_box[0], max(0.0, ox - 0.02))
            cy0 = min(crop_box[1], max(0.0, oy - 0.006))
            cx1 = max(crop_box[0] + crop_box[2], min(1.0, ox + ow + 0.06))
            cy1 = max(crop_box[1] + crop_box[3], min(1.0, oy + oh + 0.012))
            crop_box = (cx0, cy0, cx1 - cx0, cy1 - cy0)
            old_set = set(id(e) for e in old_els)
            base_elements = [e for e in base_elements if id(e) not in old_set]
    return crop_box, base_elements, ws.p_points, suspect_truncation


def _apply_reread_p_points(
    v: View,
    joined: str | None,
    crop_box: tuple[float, float, float, float],
    base_elements: list[El],
    old_pp: int | None,
    suspect_truncation: bool,
) -> View | None:
    if not joined:
        return None
    digits = re.sub(r"\s+", "", _clean(joined))
    if not re.fullmatch(r"\d{1,4}", digits):
        return None
    if suspect_truncation and int(digits) == old_pp:
        return None
    updated = View([*base_elements, El("text", crop_box, digits)], v.ts)
    if parse_week_status(updated).p_points == int(digits):
        return updated
    return None


def _reread_week_p_points_from_frame(
    v: View,
    frame: Any,
    *,
    state: ProduceState | None = None,
    reader: Any = None,
    force_on_mismatch: bool = False,
) -> View:
    """Synchronously re-read top-bar P-points from a captured frame using the stamina-anchored crop."""
    if frame is None or getattr(frame, "ndim", 0) < 2:
        return v
    plan = _week_p_points_crop_plan(v, state=state, force_on_mismatch=force_on_mismatch)
    if plan is None:
        return v
    crop_box, base_elements, old_pp, suspect_truncation = plan
    ocr_reader = reader if reader is not None else _get_fallback_p_points_reader()
    for scale in (2, 3):
        joined = _reread_crop_text_sync(frame, crop_box, ocr_reader, scale=scale)
        updated = _apply_reread_p_points(v, joined, crop_box, base_elements, old_pp, suspect_truncation)
        if updated is not None:
            return updated
    return v


async def _reread_week_p_points(r: Run, v: View, state: ProduceState | None = None) -> View:
    """Re-read top-bar P-points with 2x/3x padded crops derived from the stamina anchor when full-frame OCR drops or truncates digits."""
    reader = getattr(getattr(r, "service", None), "reader", None)
    if not hasattr(r, "frame") or not reader:
        return v
    plan = _week_p_points_crop_plan(v, state=state)
    if plan is None:
        return v
    crop_box, base_elements, old_pp, suspect_truncation = plan
    from gk.agent.actions import Failed
    try:
        frame = await r.frame()
    except (Failed, OSError, TimeoutError):
        return v
    for scale in (2, 3):
        joined = await _reread_crop_text(frame, crop_box, reader, scale=scale)
        updated = _apply_reread_p_points(v, joined, crop_box, base_elements, old_pp, suspect_truncation)
        if updated is not None:
            return updated
    return v


def _is_week_schedule_view(v: View) -> bool:
    """True when `v` is an active weekly schedule map, even if white `行動を選択` text is occluded."""
    return (
        any(w in e.text for e in v.elements for w in ("行動を選択", "選んでください"))
        or inspect_produce_screen(v).kind == "week_schedule"
    )


async def _reread_week_banner(r: Run, v: View, state: ProduceState) -> View:
    """Re-read the top-left week countdown box (`中間まで N週` / `最終まで N週`) when OCR drops the digit."""
    reader = getattr(getattr(r, "service", None), "reader", None)
    if (v.dialog or not hasattr(r, "frame") or not reader
            or not _is_week_schedule_view(v)):
        return v
    ws = parse_week_status(v, total_weeks=state.total_weeks, midterm_week=state.midterm_week)
    if ws.week is not None:
        return v
    hdr = next(
        (e for e in v.elements
         if e.kind in ("text", "button") and e.centre[0] < 0.35 and e.centre[1] < 0.15
         and any(k in norm(e.text) for k in ("中間まで", "最終まで"))),
        None,
    )
    if hdr is None:
        return v
    shu = next(
        (e for e in v.elements
         if e.kind in ("text", "button") and e.centre[0] < 0.35 and e.centre[1] < 0.15
         and norm(e.text) == "週"),
        None,
    )
    combined = shu is None and "週" in norm(hdr.text)
    if combined:
        bx, by, bw, bh = hdr.box
        if bw <= 0 or bh <= 0:
            return v
        crop_boxes = [(bx, by + 0.40 * bh, bw, 0.60 * bh), hdr.box]
        prefix = "最終まで" if "最終まで" in norm(hdr.text) else "中間まで"
    else:
        if shu is None or shu.box[1] < hdr.box[1]:
            return v
        x0 = max(0.0, hdr.box[0] - 0.02)
        y0 = max(0.0, hdr.box[1] + hdr.box[3] - 0.004)
        x1 = min(0.45, max(hdr.box[0] + hdr.box[2], shu.box[0] + shu.box[2]) + 0.02)
        y1 = min(0.20, shu.box[1] + shu.box[3] + 0.012)
        if x1 <= x0 or y1 <= y0:
            return v
        crop_boxes = [(x0, y0, x1 - x0, y1 - y0)]
        prefix = ""
    from gk.agent.actions import Failed
    try:
        frame = await r.frame()
    except (Failed, OSError, TimeoutError):
        return v
    for box in crop_boxes:
        for scale in (1, 2):
            joined = await _reread_crop_text(frame, box, reader, scale=scale)
            if not joined:
                continue
            m = re.search(r"(\d{1,2})\s*週", norm(joined))
            if not m:
                continue
            n = int(m.group(1))
            if not (1 <= n <= state.total_weeks):
                continue
            if combined:
                updated = View(
                    [El(e.kind, e.box, f"{prefix} {n}週", e.state, e.badge, e.tile_class) if e is hdr else e
                     for e in v.elements],
                    v.ts,
                )
            else:
                updated = View(
                    [El("text", box, f"{n}週") if e is shu else e for e in v.elements],
                    v.ts,
                )
            updated_ws = parse_week_status(updated, total_weeks=state.total_weeks, midterm_week=state.midterm_week)
            if updated_ws.week is not None:
                return updated
    return v


async def _schedule_sp_view(r: Run, v: View) -> View:
    """Attach measured icons only when the shared parser assigns them to the same tiles."""
    from gk.agent.lesson_hud import schedule_sp_badges

    if v.dialog or not hasattr(r, "frame") or not _is_week_schedule_view(v):
        return v
    labels = [e for e in v.elements if re.fullmatch(r"(?:Vo|Da|Vi)\.?レッスン", norm(e.text), re.I)]
    if not labels:
        return v
    try:
        badges = schedule_sp_badges(await r.frame(), labels)
    except (OSError, TimeoutError):
        return v
    if not badges:
        return v
    observed = View(v.elements + [El("icon", box, "SP") for box in badges.values()], v.ts)
    original = {o.label for o in parse_week_status(v).options if o.sp}
    enriched = {o.label for o in parse_week_status(observed).options if o.sp}
    return observed if enriched == original.union(badges) else v


async def _reread_schedule_below_tooltip(
    r: Run,
    v: View,
    state: ProduceState,
) -> tuple[View, tuple[El, ...]]:
    """Re-read the selected schedule tile + `SELECT` badge via 2x OCR anchored below the tooltip bubble."""
    tooltip = _schedule_tooltip(v)
    if tooltip is None:
        return v, ()
    bx, by, bw, bh = tooltip.box
    existing_badge = _schedule_badge(v)
    if existing_badge is not None and not (
        bx <= existing_badge.centre[0] <= bx + bw and existing_badge.centre[1] >= by + bh
    ):
        return v, ()
    reader = getattr(getattr(r, "service", None), "reader", None)
    if not reader or not hasattr(r, "frame"):
        return v, ()
    if inspect_produce_screen(v).kind != "week_schedule":
        return v, ()
    ws = parse_week_status(v)
    if ws.exam_option() is not None or any(o.kind != "exam" and o.el.state == "selected" for o in ws.options):
        return v, ()
    if existing_badge is not None:
        existing_selected = [
            o for o in ws.options
            if o.el.box[0] <= existing_badge.centre[0] <= o.el.box[0] + o.el.box[2]
            and o.el.centre[1] <= existing_badge.centre[1]
        ]
        if existing_selected:
            return v, ()
    pick = state.last_week_pick if (state.last_week_pick and state.last_week_pick.get("week") == state.week) else None
    if existing_badge is None and pick is not None:
        prev_kind = pick.get("kind")
        prev_stat = pick.get("stat")
        prev_label = _clean(str(pick.get("label") or ""))
        if any(
            o.kind == prev_kind
            and (
                (prev_stat is not None and o.stat == prev_stat)
                or (prev_stat is None and prev_label and _clean(o.label) == prev_label)
                or (prev_stat is None and not prev_label)
            )
            for o in ws.options
        ):
            return v, ()
        if _week_pick_selection_evidence(v, ws, pick)[0] is not None:
            return v, ()

    from gk.agent.actions import Failed
    try:
        img = await r.frame()
    except (Failed, OSError, TimeoutError):
        return v, ()
    if img is None or getattr(img, "ndim", 0) < 2:
        return v, ()
    fh, fw = img.shape[:2]
    x0 = max(0, int(math.floor(bx * fw)))
    x1 = min(fw, int(math.ceil((bx + bw) * fw)))
    y0 = max(0, int(math.floor((by + bh) * fh)))
    y1 = fh
    if x1 <= x0 or y1 <= y0:
        return v, ()

    import cv2
    scale = 2
    pad = 24
    crop = img[y0:y1, x0:x1]
    zoomed = cv2.resize(crop, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    padded = cv2.copyMakeBorder(zoomed, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    try:
        scene = await asyncio.to_thread(reader, padded)
    except (OSError, TimeoutError, ValueError, RuntimeError):
        return v, ()

    ph, pw = padded.shape[:2]
    recovered: list[El] = []
    for item in (scene or {}).get("elements") or ():
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("text") or "").strip()
        raw_box = item.get("box") or ()
        if not text or len(raw_box) != 4:
            continue
        ex, ey, ew, eh = (float(raw_box[0]), float(raw_box[1]), float(raw_box[2]), float(raw_box[3]))
        if ew <= 0 or eh <= 0:
            continue
        gx = (x0 + (ex * pw - pad) / scale) / fw
        gy = (y0 + (ey * ph - pad) / scale) / fh
        gw = (ew * pw / scale) / fw
        gh = (eh * ph / scale) / fh
        gx0 = max(0.0, gx)
        gy0 = max(0.0, gy)
        gx1 = min(1.0, gx + gw)
        gy1 = min(1.0, gy + gh)
        if gx1 <= gx0 or gy1 <= gy0:
            continue
        cx = (gx0 + gx1) / 2.0
        cy = (gy0 + gy1) / 2.0
        if not (bx <= cx <= bx + bw and cy >= by + bh):
            continue
        recovered.append(
            El(
                str(item.get("kind") or "text"),
                (gx0, gy0, gx1 - gx0, gy1 - gy0),
                text,
                str(item.get("state") or ""),
            )
        )
    if not recovered:
        return v, ()

    candidate = View(v.elements + recovered, v.ts)
    badge = (
        existing_badge
        if existing_badge is not None
        else (_schedule_badge(candidate) or _schedule_partial_badge(candidate, pick))
    )
    if badge is None or not (bx <= badge.centre[0] <= bx + bw and badge.centre[1] >= by + bh):
        return v, ()

    ws_cand = parse_week_status(candidate)
    selected = [
        o for o in ws_cand.options
        if o.el.box[0] <= badge.centre[0] <= o.el.box[0] + o.el.box[2]
        and o.el.centre[1] <= badge.centre[1]
    ]
    if len(selected) == 1:
        opt = selected[0]
        if not _tooltip_matches_schedule_activity(tooltip.text, opt.kind, opt.stat, opt.label):
            return v, ()
        if pick is not None:
            prev_kind = pick.get("kind")
            prev_stat = pick.get("stat")
            if opt.kind != prev_kind or (prev_stat is not None and opt.stat != prev_stat):
                return v, ()
        added = tuple(el for el in (opt.el, badge) if el not in v.elements)
        return (View(v.elements + list(added), v.ts), added) if added else (v, ())

    if pick is not None:
        if not _tooltip_matches_schedule_activity(
            tooltip.text,
            pick.get("kind"),
            pick.get("stat"),
            str(pick.get("label") or ""),
        ):
            return v, ()
    elif not _tooltip_matches_any_schedule_activity(tooltip.text):
        return v, ()
    if _schedule_tile_centre(img, badge) is None:
        return v, ()
    added = (badge,) if badge not in v.elements else ()
    return (View(v.elements + list(added), v.ts), added) if added else (v, ())


def _verified_delete_receipt(view: View, target: str, state: ProduceState, label: str) -> int | None:
    """Read only the confirmation body. A faded background tile never identifies the card."""
    if ((view.dialog and _clean(view.dialog.text) != "スキルカード削除確認")
            or target not in rulelang.card_db() or state._deck_index(target) is None
            or label not in ("削除", "決定", "はい", "OK")):
        return None
    controls = [e for e in view.all("button") if _clean(e.text) == label and e.state != "dim"]
    if len(controls) != 1:
        return None
    if view.dialog:
        x, y, width, height = view.dialog.box
        body = [e for e in view.all("text") if x <= e.centre[0] <= x + width
                and y <= e.centre[1] <= min(y + height, controls[0].centre[1])]
    else:
        # On the live sheet the two layered panels often suppress dialog detection.
        # The title, prompt, exact debit, cancel and active button must all agree.
        titles = [e for e in view.elements if _clean(e.text) == "スキルカード削除"]
        prompts = [e for e in view.all("text") if _clean(e.text) == "Pポイントを使用してスキルカードを削除しますか?"]
        cancels = [e for e in view.all("button") if e.state == "secondary"
                   and _clean(e.text) in ("キャンセル", "Xキャンセル", "×キャンセル")]
        if (label != "削除" or controls[0].state != "primary" or not state.consult_delete_request
                or len(titles) != 1 or len(prompts) != 1 or len(cancels) != 1
                or not titles[0].centre[1] < prompts[0].centre[1] < min(cancels[0].centre[1], controls[0].centre[1])):
            return None
        body = [e for e in view.all("text") if titles[0].centre[1] < e.centre[1] < controls[0].centre[1]]
    prompts = [e for e in body if "スキルカードを削除しますか" in _clean(e.text)]
    if len(prompts) > 1:
        return None
    if prompts:
        body = [e for e in body if e.centre[1] > prompts[0].centre[1]]
    names = [resolve.rules_canonical("card", e.text) for e in body]
    arrows = [e for e in body if _clean(e.text) == "→"]
    target_key = resolve.card_key(target)
    if not any(names) and len(prompts) == 1 and (len(arrows) == 1 or (not arrows and view.dialog)):
        # The detector can merge the entire card description into a secondary panel, or OCR can
        # drop a character from the modal card title (e.g. `至高のエタメ+` for `至高のエンタメ+`).
        upper_bound = arrows[0].centre[1] if len(arrows) == 1 else controls[0].centre[1]

        def in_receipt(e):
            return prompts[0].centre[1] < e.centre[1] < upper_bound

        panels = [e for e in view.all("button") if in_receipt(e) and e.state != "dim"]
        icons = [e for e in view.all("tile") if in_receipt(e)]
        if (
            not view.dialog
            and len(arrows) == 1
            and len(icons) == 1
            and 1 <= len(panels) <= 2
            and all(p.state == "secondary" for p in panels)
        ):
            icon = icons[0]
            ix, iy, iw, ih = icon.box
            cx, cy = icon.centre
            icon_key = resolve.card_key(icon.text)
            card_panels = [
                p for p in panels
                if p.text.split() and resolve.rules_canonical("card", p.text.split()[0])
            ]
            if len(card_panels) == 1:
                card_panel = card_panels[0]
                x, y, w, h = card_panel.box
                other_panels = [p for p in panels if p is not card_panel]
                companions_ok = all(
                    (
                        p.box[0] <= cx <= p.box[0] + p.box[2]
                        and p.box[1] <= cy <= p.box[1] + p.box[3]
                        and abs((p.box[0] + p.box[2]) - x) <= 0.05
                        and abs(p.box[1] - y) <= 0.03
                        and abs(p.box[3] - h) <= 0.03
                    )
                    for p in other_panels
                )
                icon_aligned = y < cy < y + h and (
                    (x < cx < x + w) or (cx <= x and ix + iw >= x - 0.08)
                )
                if (
                    companions_ok
                    and icon_aligned
                    and icon.tile_class in ("", "card")
                    and resolve.rules_canonical("card", card_panel.text.split()[0]) == target_key
                    and icon_key.removesuffix("+") == target_key.removesuffix("+")
                    and not (icon_key.endswith("+") and not target_key.endswith("+"))
                ):
                    names = [target_key]
        elif not panels and len(icons) == 1:
            icon = icons[0]
            ix, iy, iw, ih = icon.box
            icon_base = resolve.card_key(icon.text).removesuffix("+")
            icon_has_plus = (
                resolve.card_key(icon.text).endswith("+")
                or any(ix <= b.centre[0] <= ix + iw and iy <= b.centre[1] <= iy + ih for b in view.all("badge"))
            )
            title_candidates = sorted(
                (
                    e for e in body
                    if in_receipt(e)
                    and e.box[0] >= ix + iw - 0.02
                    and iy - 0.02 <= e.centre[1] <= iy + ih
                ),
                key=lambda e: e.centre[1],
            )
            if (
                title_candidates
                and icon.tile_class in ("", "card")
                and icon_base == target_key.removesuffix("+")
                and icon_has_plus == target_key.endswith("+")
            ):
                title_text = _clean(title_candidates[0].text)
                resolved = resolve.resolve("card", title_text)
                if (
                    title_text.endswith("+") == target_key.endswith("+")
                    and resolved is not None
                    and resolved.get("matched_by") == "name"
                    and not resolved.get("low_confidence")
                    and resolve.card_key(str(resolved.get("name") or "")) == target_key
                ):
                    names = [target_key]
    if [n for n in names if n] != [target_key]:
        return None
    if not arrows and not prompts:
        if any("使用" in e.text or "消費" in e.text or _clean(e.text).isdigit() for e in body):
            return None
        return 0  # structured deletion dialog with no debit requested
    if len(arrows) != 1:
        return None
    arrow = arrows[0]
    row = sorted((e for e in body if _clean(e.text).isdigit()
                  and abs(e.centre[1] - arrow.centre[1]) <= max(e.box[3], arrow.box[3])), key=lambda e: e.centre[0])
    if len(row) != 2 or not row[0].centre[0] < arrow.centre[0] < row[1].centre[0]:
        return None
    before, after = (int(_clean(e.text)) for e in row)
    cost = produce_master.consult_cost("delete", count=state.consult_delete_count)
    return cost if before == state.p_points and cost and before - after == cost else None


def _ranking_advanced(state: ProduceState) -> bool:
    """A lingering ranking screen is not a second authorization for Next."""
    for event in reversed(state.prior_history + state.history):
        if event.get("screen") == "lesson_or_exam" or event.get("week") != state.week:
            return False
        if event.get("screen") == "exam_ranking" and event.get("planned_tap"):
            return (event.get("recommendation") or {}).get("action") in ("advance_exam_ranking", "keep_final")
    return False


async def _ranking_next(r: Run, v: View) -> El | None:
    """Recognize only the advance control, separately from the nearby retry action."""
    logs = final_retry._log_elements(v)
    if (v.dialog or len(logs) != 1 or any(_clean(e.text) in ("次へ", "終了", "完了") for e in v.all("button"))):
        return None
    return await _next_pill(r, v, logs[0].centre[1])


async def _next_pill(r: Run, v: View, below: float) -> El | None:
    """Only a unique button beneath a verified panel label with a separate 次へ read."""
    import cv2

    frame = await r.frame()
    height, width = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    stats = cv2.connectedComponentsWithStats(cv2.inRange(hsv, (4, 160, 215), (24, 255, 255)))[2]
    pills = [(int(x), int(y), int(w), int(h)) for x, y, w, h, area in stats[1:]
             if w > .25*width and 2.3 < w/h < 4.5 and area > .6*w*h and y/height > below]
    if len(pills) != 1:
        return None
    x, y, w, h = pills[0]
    if any((_is_forbidden_result_button(e.text) or "再挑戦" in e.text or "保存" in e.text or "生成" in e.text)
           and x <= e.centre[0]*width <= x+w and y <= e.centre[1]*height <= y+h for e in v.elements):
        return None
    labels = await road.ocr_regions(r, frame, {"next": (x+w//3, y, w//2, h, 3, 1)})
    if [_clean(e["text"]) for e in labels["next"]] != ["次へ"]:
        return None
    return El("button", (x/width, y/height, w/width, h/height), "次へ", "primary")


def _last_reward_input(state: ProduceState) -> dict[str, Any] | None:
    """Only intervening unreadable reward frames may separate an input from its receipt."""
    from itertools import chain, islice

    recent = chain(reversed(state.history), reversed(state.prior_history))
    for event in islice(recent, 240):
        if event.get("week") != state.week or event.get("dry_run"):
            break
        if event.get("planned_tap"):
            if event.get("reason"):
                # Aborted before `guarded_tap` (e.g. loop/limit stop): never sent as input.
                continue
            return event
        if event.get("screen") not in ("popup_reward", "event_choice", "unknown", "card_pick"):
            break
    return None


def _lesson_drink_receipt(v: View, state: ProduceState) -> tuple[El, str] | None:
    """A drink name and its exact rule in a post-lesson reveal, never a drink picker."""
    if (v.dialog or any(e.state == "primary" for e in v.all("button"))
            or not any("レッスン" in e.text for e in v.elements)
            or not any("獲得Pポ" in _clean(e.text) or (
                re.fullmatch(r"獲得P.", _clean(e.text)) and any(
                    _clean(n.text).isdigit() and n.box[0] > e.box[0] + e.box[2]
                    and e.box[1] <= n.centre[1] <= e.box[1] + e.box[3] for n in v.all("text")))
                for e in v.elements)
            or any(any(word in _clean(e.text) for word in ("選択", "決定", "使う", "キャンセル", "交換", "受け取"))
                   for e in v.elements)):
        return None
    from gk.agent import supply

    items = list(supply.drink_titles(v.all("text"), v.all("text")))
    if len(items) != 1:
        return None
    title, name = items[0]
    effect = rulelang.drink_db()[name].get("source_text", [])
    if not supply.drink_effects(v.all("text"), title, effect[:1]):
        return None
    prior = _last_reward_input(state)
    rec = (prior.get("recommendation") or {}) if prior else {}
    label_ok = bool(prior and (
        _clean(prior["planned_tap"].get("label", "")) == "獲得Pポイント"
        or (prior.get("week") == state.week and "stat_gain" in (rec.get("cues") or ()))
    ))
    if (not prior or prior["screen"] != "popup_reward" or not prior.get("ts")
            or not v.ts > prior["ts"] or not label_ok
            or rec.get("action") != "dismiss_popup" or rec.get("drink") == name):
        return None
    return title, name


def _single_card_reveal(v: View, state: ProduceState) -> tuple[El, str] | None:
    """Acknowledge a confirmed card only after the deck has gained exactly one copy."""
    if (
        not state.campaign_origin
        or v.dialog
        or not any(
            "中間まで" in e.text
            or "最終まで" in e.text
            or norm(e.text) in ("授業", "おでかけ", "特別指導", "相談")
            or (e.centre[1] < 0.15 and "レッスン" in norm(e.text))
            for e in v.elements
        )
        or _has_blocked_reward_controls(v, extra_words=("チェンジ",))
    ):
        return None
    cards = [e for e in v.all("tile") if e.tile_class == "card"]
    if len(cards) != 1:
        return None
    card = cards[0]
    base = norm(card.text).removesuffix("+")
    if not base:
        return None
    labels, titles = legend_reward.overlay_roles(
        v, card, lambda text: _matches_banner_title(text, base) or _matches_banner_title(text, base + "+")
    )
    if len(titles) != 1 or titles[0].box[1] <= card.box[1] + card.box[3]:
        return None
    if any(e != titles[0] and e.state == "primary" for e in v.all("button")):
        return None
    exact_labels = [e for e in labels if norm(e.text).removesuffix("+") == base]
    if len(exact_labels) != 1:
        return None
    label, title = exact_labels[0], titles[0]
    name = resolve.rules_canonical("card", label.text)
    if (
        not name
        or norm(card.text).removesuffix("+") != norm(name).removesuffix("+")
        or norm(label.text) != name
        or not _matches_banner_title(title.text, name)
        or norm(title.text).endswith("+") != name.endswith("+")
        or not card.centre[1] < label.centre[1] < title.centre[1]
        or abs(card.centre[0] - title.centre[0]) > card.box[2] / 3
        or not _card_reveal_effects_match(v, title, name, require_below_banner=True)
    ):
        return None
    prior = _last_reward_input(state)
    if not prior or not prior.get("ts") or v.ts <= prior["ts"]:
        return None
    decision = prior.get("recommendation") or {}
    before = prior.get("offer_deck")
    if (prior.get("screen") == "card_pick" and decision.get("action") == "confirm_card"
            and decision.get("pick") == name and before and state.deck.count(name) == before.count(name) + 1):
        return title, name
    return None


def _consult_exit_button(v: View) -> El | None:
    """Bottom-right `相談` exit button only, never card/drink text like `以降、ターン終了時、`."""
    return next(
        (e for e in v.all("button")
         if _clean(e.text).lstrip("×Xメ") in ("終了", "相談を終了") and e.centre[1] >= 0.75),
        None,
    )


_CONSULT_RECEIPT_FORBIDDEN_WORDS = ("交換しますか", "決定", "キャンセル", "受け取", "捨てる")
_UNLABELED_CARD_RECEIPT_FORBIDDEN_BUTTON_WORDS = (
    "決定", "選択", "交換", "削除", "強化", "終了", "再挑戦", "再抽選", "スキップ",
    "キャンセル", "受け取", "おでかけ", "レッスン", "授業", "相談", "休む",
    "活動支給", "試験", "特別指導", "次へ", "戻る", "閉じる",
)
_PRODUCE_HUD_CUE_WORDS = ("最終まで", "中間まで", "審査基準", "審查基準")


def _card_receipt_overlay_layout(
    v: View,
    *,
    cs: Any | None = None,
    expected_name: str | None = None,
    require_consult_header: bool = True,
) -> tuple[El, str] | None:
    """Match a centered skill-card acquisition receipt overlay (fail-closed).

    When `require_consult_header` is True (default), requires the `相談` top-left header
    (unless `expected_name` is supplied from a verified purchase) and allows dimmed shop
    tiles in the background. When False, matches an unlabeled in-produce earned skill-card
    receipt overlay over a produce HUD/event background with stricter single-tile and
    non-actionable-control guards.
    """
    if v.dialog:
        return None
    if cs is None:
        cs = parse_consult_screen(v)
    if (
        cs.is_tokubetsu_shido
        or cs.is_exchange_confirm
        or cs.is_exit_confirm
        or cs.is_custom_picker
        or cs.is_customize_confirm
        or any(e is not None and e.state != "dim" for e in (cs.upgrade_el, cs.delete_el, cs.confirm_el))
        or any(
            any(word in _clean(e.text) for word in _CONSULT_RECEIPT_FORBIDDEN_WORDS)
            for e in v.elements
        )
    ):
        return None
    if expected_name is None:
        if require_consult_header:
            if not any(
                e.kind in ("button", "text")
                and e.box[0] <= 0.30
                and e.box[1] <= 0.15
                and "相談" in _clean(e.text)
                for e in v.elements
            ):
                return None
        else:
            if _is_blocked_reward_view(v):
                return None
            if len([t for t in v.all("tile") if t.tile_class == "card"]) != 1:
                return None
            has_hud_cue = any(
                e.kind in ("button", "text")
                and e.box[1] <= 0.15
                and (
                    any(word in _clean(e.text) for word in _PRODUCE_HUD_CUE_WORDS)
                    or bool(re.search(r"\d+\s*週", _clean(e.text)))
                )
                for e in v.elements
            )
            has_new_badge = any(
                e.kind in ("button", "text")
                and 0.45 <= e.centre[1] <= 0.72
                and _clean(e.text).upper() == "NEW"
                for e in v.elements
            )
            if not (has_hud_cue or has_new_badge):
                return None
    card_db = rulelang.card_db()
    if expected_name is not None:
        if expected_name not in card_db:
            return None
        base_name = expected_name.removesuffix("+")
        match_targets: tuple[str, ...] = (expected_name, base_name)
    else:
        match_targets = ()

    def _matches_targets(text: str, targets: tuple[str, ...]) -> bool:
        return (
            resolve.rules_canonical("card", text) in targets
            or _resolve_card_from_banner_text(text) in targets
            or any(_matches_banner_title(text, target) for target in targets)
        )

    reveal_tiles = [
        t for t in v.all("tile")
        if t.tile_class == "card"
        and 0.30 <= t.centre[0] <= 0.70
        and 0.35 <= t.centre[1] <= 0.65
        and t.box[2] >= 0.22
        and (
            expected_name is None
            or not _clean(t.text)
            or _matches_targets(t.text, match_targets)
        )
    ]
    if len(reveal_tiles) != 1:
        return None
    reveal_tile = reveal_tiles[0]

    if expected_name is None:
        tile_clean = _clean(reveal_tile.text)
        if tile_clean:
            tile_card = resolve.rules_canonical("card", tile_clean)
        else:
            tile_bottom = reveal_tile.box[1] + reveal_tile.box[3]
            nameplate_cards = {
                card.removesuffix("+")
                for e in v.all("text")
                if tile_bottom - 0.04 <= e.centre[1] <= tile_bottom + 0.05
                and abs(e.centre[0] - reveal_tile.centre[0]) <= reveal_tile.box[2] / 2
                and (card := resolve.rules_canonical("card", _clean(e.text)))
            }
            if len(nameplate_cards) == 1:
                tile_card = next(iter(nameplate_cards))
            elif not nameplate_cards:
                banner_cards = {
                    card.removesuffix("+")
                    for e in v.all("button")
                    if e.box[2] >= 0.45
                    and 0.55 <= e.centre[1] <= 0.75
                    and (card := _resolve_card_from_banner_text(e.text))
                }
                tile_card = next(iter(banner_cards)) if len(banner_cards) == 1 else None
            else:
                tile_card = None
        if not tile_card:
            return None
        base_name = tile_card.removesuffix("+")
        plus_name = f"{base_name}+"
        match_targets = tuple(n for n in (plus_name, base_name) if n in card_db)
        if not match_targets:
            return None

    banners = [
        e for e in v.all("button")
        if e.box[2] >= 0.45
        and 0.55 <= e.centre[1] <= 0.75
        and _matches_targets(e.text, match_targets)
    ]
    if not banners:
        tile_bottom = reveal_tile.box[1] + reveal_tile.box[3]
        banners = [
            e for e in v.all("text")
            if e.box[1] > tile_bottom + 0.015
            and 0.62 <= e.centre[1] <= 0.75
            and abs(e.centre[0] - reveal_tile.centre[0]) <= reveal_tile.box[2] / 2
            and _matches_targets(e.text, match_targets)
        ]
    if (
        len(banners) != 1
        or any(e != banners[0] and e.state == "primary" for e in v.all("button"))
    ):
        return None
    banner = banners[0]

    if expected_name is None and not require_consult_header:
        if any(
            e is not banner
            and e.state != "dim"
            and any(word in _clean(e.text) for word in _UNLABELED_CARD_RECEIPT_FORBIDDEN_BUTTON_WORDS)
            for e in v.all("button")
        ):
            return None

    if expected_name is not None:
        canonical_name = expected_name
    else:
        ev = parse_event_screen(v)
        if (
            ev.skip_el is not None
            or ev.fast_forward_el is not None
            or ev.advance_el is not None
            or any(c != banner for c in ev.choices)
        ):
            return None
        banner_clean = _clean(banner.text)
        if plus_name in card_db and ("+" in banner_clean or "＋" in banner_clean):
            canonical_name = plus_name
        elif base_name in card_db:
            canonical_name = base_name
        else:
            canonical_name = match_targets[0]

    from gk.agent import supply

    effect = card_db[canonical_name].get("source_text", [])
    below = sorted(
        (
            e for e in v.elements
            if e.kind in ("text", "button") and e is not banner
            and (e.kind == "text" or e.state not in ("primary", "dim"))
            and banner.box[1] + banner.box[3] <= e.centre[1] <= 0.90
        ),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    readings = _effect_readings(below)
    if (
        effect
        and sum(1 for line in effect if any(supply.effect_matches(text, line) for text in readings)) < min(len(effect), 2)
        and not _card_reveal_effects_match(v, banner, canonical_name, require_below_banner=True)
    ):
        return None
    return banner, canonical_name


def _consult_card_receipt_layout(
    v: View,
    *,
    cs: Any | None = None,
    expected_name: str | None = None,
) -> tuple[El, str] | None:
    """Match a centered `相談` skill-card acquisition receipt overlay (fail-closed)."""
    return _card_receipt_overlay_layout(v, cs=cs, expected_name=expected_name, require_consult_header=True)


def _unlabeled_card_receipt_layout(v: View) -> tuple[El, str] | None:
    """Match an unlabeled in-produce earned skill-card receipt overlay (fail-closed)."""
    return _card_receipt_overlay_layout(v, require_consult_header=False)


def _consult_purchase_receipt(v: View, state: ProduceState, cs: Any | None = None) -> tuple[El, str, str] | None:
    """Acknowledge a confirmed 相談 drink or card reveal overlay over the shop."""
    if cs is None:
        cs = parse_consult_screen(v)
    exit_btn = _consult_exit_button(v)
    if (v.dialog or cs.is_exchange_confirm or cs.is_exit_confirm or cs.is_custom_picker or cs.is_customize_confirm
            or any(any(word in _clean(e.text) for word in _CONSULT_RECEIPT_FORBIDDEN_WORDS)
                   for e in v.elements)):
        return None
    last = next((e for e in reversed([*state.prior_history, *state.history]) if e.get("planned_tap")), None)
    if not last or last.get("screen") != "consult" or last.get("week") != state.week:
        return None
    if not last.get("ts") or v.ts <= last["ts"]:
        return None
    best = (last.get("recommendation") or {}).get("best") or {}
    item_kind = best.get("item_kind")
    if best.get("kind") != "confirm_exchange" or item_kind not in ("buy_drink", "buy_card"):
        return None
    from gk.agent import supply

    if item_kind == "buy_drink":
        if exit_btn is not None and exit_btn.state != "dim":
            return None
        name = resolve.rules_canonical("drink", str(best.get("target") or ""))
        if not name or name not in state.drinks:
            return None
        body_els = [e for e in v.elements if e.kind in ("text", "button") and 0.45 <= e.centre[1] <= 0.85]
        title_els = [
            e for e in body_els
            if e.state != "dim" and 0.60 <= e.centre[1] <= 0.78 and 0.25 <= e.centre[0] <= 0.75
        ]
        titles = list(supply.drink_titles(title_els, body_els))
        if len(titles) != 1 or titles[0][1] != name:
            return None
        title, _ = titles[0]
        if any(e is not title and e.state == "primary" for e in v.all("button")):
            return None
        effect = rulelang.drink_db()[name].get("source_text", [])
        if not _drink_effects_match(body_els, title, effect):
            return None
        return title, name, "buy_drink"

    name = resolve.rules_canonical("card", str(best.get("target") or ""))
    if not name or name not in state.deck:
        return None
    matched = _consult_card_receipt_layout(v, cs=cs, expected_name=name)
    if matched is None:
        return None
    banner, canonical_name = matched
    return banner, canonical_name, "buy_card"


def _consult_purchase_receipt_result(
    v: View,
    state: ProduceState,
    result: dict[str, Any],
    cs: Any | None = None,
) -> dict[str, Any] | None:
    """Apply a verified 相談 drink/card purchase reveal overlay onto `result`."""
    receipt = _consult_purchase_receipt(v, state, cs)
    if not receipt:
        return None
    title, name, item_kind = receipt
    rec: dict[str, Any] = {"action": "dismiss_popup", "receipt_only": True}
    if item_kind == "buy_drink":
        rec["drink"] = name
        why = f"acknowledge confirmed 相談 drink {name}"
    else:
        rec["acquired_card"] = name
        why = f"acknowledge confirmed 相談 card {name}"
    result.update(
        screen="popup_reward",
        recommendation=rec,
        planned_tap={
            "label": title.text,
            "point": list(title.centre),
            "reason": why,
        },
    )
    return result


def _consult_drink_receipt(v: View, state: ProduceState, cs: Any | None = None) -> tuple[El, str] | None:
    receipt = _consult_purchase_receipt(v, state, cs)
    if receipt and receipt[2] == "buy_drink":
        return receipt[0], receipt[1]
    return None


def _attached_drink_effect_matches(observed: str, expected: str) -> bool:
    """Strict subsequence OCR check for a drink effect strip directly attached below an exact primary drink banner."""
    obs = _clean(observed)
    exp = _clean(expected)
    if not obs or not exp:
        return False
    obs_folded = ocr_norm.fold_jp_ocr(obs)
    exp_folded = ocr_norm.fold_jp_ocr(exp)
    if (
        re.findall(r"[0-9+\-%]", obs) != re.findall(r"[0-9+\-%]", exp)
        or re.findall(r"[A-Z]", obs) != re.findall(r"[A-Z]", exp)
        or re.findall(r"[\u4e00-\u9fff]", obs_folded) != re.findall(r"[\u4e00-\u9fff]", exp_folded)
    ):
        return False
    if len(exp_folded) < 10 or len(obs_folded) < 6 or len(obs_folded) > len(exp_folded):
        return False
    if len(exp_folded) - len(obs_folded) > 4:
        return False
    it = iter(exp_folded)
    if not all(ch in it for ch in obs_folded):
        return False
    return ocr_norm.match_canonical(obs, (exp,), min_similarity=0.80) == exp


def _drink_effects_match(elements: Sequence[El], title: El, effect: Sequence[str]) -> bool:
    """Verify drink rule text below `title`, tolerating a single merged inline stat-icon glyph."""
    from gk.agent import supply

    if supply.drink_effects(elements, title, effect):
        return True
    cleaned_els: list[El] = []
    changed = False
    for e in elements:
        if e is not title and e.centre[1] > title.centre[1]:
            cleaned = training.strip_inline_stat_icons(
                ocr_norm.strip_icon_glyphs(e.text, strip_p=False)
            )
            if cleaned and cleaned != e.text:
                cleaned_els.append(replace(e, text=cleaned))
                changed = True
                continue
        cleaned_els.append(e)
    return changed and supply.drink_effects(cleaned_els, title, effect)


def _standalone_drink_reveal(v: View, *, allow_dim_consult: bool = False) -> tuple[El, str] | None:
    """Detect a standalone P-drink acquisition reveal banner (name + exact rule text) over in-produce dialogue."""
    if v.dialog:
        return None
    _disallowed = (
        "使う", "選んでください", "決定", "キャンセル", "受け取",
        "捨てる", "再抽選", "獲得Pポ", "保持しておく", "残す", "Pドリンク所持上限",
    )
    if allow_dim_consult:
        exit_btn = _consult_exit_button(v)
        if exit_btn is not None and exit_btn.state not in ("dim", "disabled"):
            return None
        if any(
            any(word in _clean(e.text) for word in _disallowed)
            or ocr_norm.contains_ui_select_cue(e.text)
            or (
                "交換" in _clean(e.text)
                and "交換済" not in _clean(e.text)
                and e.state not in ("dim", "disabled")
            )
            or (
                e.kind == "button"
                and "削除" in _clean(e.text)
                and e.state not in ("dim", "disabled")
            )
            for e in v.elements
        ):
            return None
    elif any(
        any(word in _clean(e.text) for word in (*_disallowed, "交換"))
        or ocr_norm.contains_ui_select_cue(e.text)
        for e in v.elements
    ):
        return None
    has_produce_hud = any(
        "中間まで" in e.text
        or "最終まで" in e.text
        or any(k in _clean(e.text) for k in ("審査基準", "審查基準", "審査基准", "審查基准"))
        or norm(e.text) in ("授業", "おでかけ", "特別指導", "相談", "活動支給", "差し入れ")
        or (e.centre[1] < 0.15 and "レッスン" in norm(e.text))
        for e in v.elements
    )
    if not has_produce_hud:
        return None
    from gk.agent import supply

    titles = [
        (el, name)
        for el, name in supply.drink_titles([e for e in v.elements if e.kind in ("text", "button")], v.all("text"))
        if el.state not in ("dim", "disabled")
        and (
            (0.60 <= el.centre[1] <= 0.78 and 0.25 <= el.centre[0] <= 0.75)
            if allow_dim_consult
            else (0.45 <= el.centre[1] <= 0.78)
        )
    ]
    if len(titles) != 1:
        return None
    title, name = titles[0]
    if any(
        "選択" in _clean(e.text) and (e.kind != "text" or e.centre[1] <= title.centre[1])
        for e in v.elements
    ):
        return None
    effect = rulelang.drink_db()[name].get("source_text", [])
    if not effect or any(e != title and e.state == "primary" for e in v.all("button")):
        return None
    if not _drink_effects_match(v.elements, title, effect):
        exact_primary_banner = (
            title.kind == "button"
            and title.state == "primary"
            and title.box[2] >= 0.40
            and 0.56 <= title.centre[1] <= 0.75
            and ocr_norm.fold_jp_ocr(_clean(title.text)) == ocr_norm.fold_jp_ocr(name)
        )
        if not exact_primary_banner:
            return None
        tx, ty, tw, th = title.box
        attached = [
            e for e in v.elements
            if e is not title
            and e.kind in ("button", "text")
            and e.state != "primary"
            and e.box[2] >= 0.35
            and abs(e.box[0] - tx) <= 0.08
            and abs(e.box[2] - tw) <= 0.12
            and ty + th - 0.015 <= e.box[1] <= ty + th + 0.025
        ]
        expected_lines = ["".join(effect)] if len(effect) > 1 else list(effect)
        if not any(
            _attached_drink_effect_matches(e.text, exp_line)
            for e in attached
            for exp_line in (*effect, *expected_lines)
        ):
            return None
    return title, name


def _card_pick_drink_overlay(v: View, cp: CardPickScreen) -> tuple[El, str] | None:
    """Detect a foreground P-drink reveal overlay over a dimmed `card_pick`."""
    if (
        v.dialog
        or cp.confirm_el is None
        or cp.confirm_el.state != "dim"
        or cp.candidates
        or any(
            any(word in _clean(e.text) for word in ("選んでください", "Pドリンク所持上限", "保持しておく", "残す"))
            for e in v.elements
        )
    ):
        return None
    from gk.agent import supply

    titles = [
        (el, name)
        for el, name in supply.drink_titles([e for e in v.elements if e.kind in ("text", "button")], v.all("text"))
        if el.state not in ("dim", "disabled")
        and 0.45 <= el.centre[1] <= 0.78
        and el.box[1] + el.box[3] < cp.confirm_el.box[1]
    ]
    if len(titles) != 1:
        return None
    title, name = titles[0]

    def _is_support_toast_icon_tile(tile: El) -> bool:
        """Tiny unnamed left-margin icon on a dimmed support-card trigger toast above the drink banner."""
        return (
            not _clean(tile.text)
            and tile.ref is None
            and tile.box[0] <= 0.12
            and tile.box[2] <= 0.11
            and tile.box[3] <= 0.08
            and tile.box[1] + tile.box[3] <= title.box[1] + 0.02
        )

    card_tiles = [e for e in v.all("tile") if e.tile_class == "card" and not _is_support_toast_icon_tile(e)]
    body_tiles = [
        e for e in v.all("tile")
        if e.centre[1] < cp.confirm_el.box[1] and not _is_support_toast_icon_tile(e)
    ]
    if len(card_tiles) > 1 or len(body_tiles) > 1:
        return None
    # The centered P-drink bottle artwork directly above the reveal banner is occasionally
    # emitted by the tile detector as a single unnamed `tile` (`class="card"` or `"drink"`).
    # Allow at most one such unnamed tile strictly above and aligned with the drink banner and
    # dimmed `受け取る` button; reject any named, multi-tile, or off-center card/drink tile.
    for tile in (*card_tiles, *body_tiles):
        if (
            _clean(tile.text)
            or tile.box[1] + tile.box[3] > title.box[1] + 0.02
            or abs(tile.centre[0] - title.centre[0]) > max(title.box[2] * 0.5, tile.box[2])
            or abs(tile.centre[0] - cp.confirm_el.centre[0]) > cp.confirm_el.box[2] * 0.5
        ):
            return None
    effect = rulelang.drink_db()[name].get("source_text", [])
    exact_primary_banner = (
        title.kind == "button"
        and title.state == "primary"
        and title.box[2] >= 0.40
        and 0.56 <= title.centre[1] <= 0.75
        and ocr_norm.fold_jp_ocr(_clean(title.text)) == ocr_norm.fold_jp_ocr(name)
    )

    def _is_attached_effect_button(e: El) -> bool:
        tx, ty, tw, th = title.box
        ex, ey, ew, eh = e.box
        return (
            exact_primary_banner
            and ew >= 0.35
            and ty + th - 0.01 <= ey <= ty + th + 0.02
            and ey + eh < cp.confirm_el.box[1]
            and ex + ew > tx
            and ex < tx + tw
        )

    if (
        not effect
        or any(
            e is not title and e.state == "primary" and not _is_attached_effect_button(e)
            for e in v.all("button")
        )
        or any(
            e is not title
            and e.state not in ("dim", "disabled")
            and any(word in _clean(e.text) for word in ("決定", "キャンセル", "交換する", "購入", "使う", "捨てる", "再抽選する"))
            for e in v.all("button")
        )
    ):
        return None
    effect_elements = [e for e in v.elements if e.kind in ("text", "button") and e is not title]
    if not _drink_effects_match(effect_elements, title, effect) and not exact_primary_banner:
        return None
    return title, name


def _card_pick_drink_overlay_result(
    v: View,
    st: ProduceState,
    cp: CardPickScreen,
    result: dict,
    *,
    mutate_state: bool,
) -> dict | None:
    drink_overlay = _card_pick_drink_overlay(v, cp)
    if not drink_overlay:
        return None
    title, name = drink_overlay
    if mutate_state and name not in st.drinks and len(st.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
        st.drinks.append(name)
    result.update(
        screen="popup_reward",
        parsed={"drink": name},
        recommendation={"action": "dismiss_popup", "drink": name},
        planned_tap={
            "label": title.text,
            "point": list(title.centre),
            "reason": f"dismiss P-drink reveal overlay ({name})",
        },
    )
    return result


def _selected_drink_receive_receipt(v: View, state: ProduceState) -> tuple[El, str] | None:
    """Verify a standalone P-drink reveal on resume against trailing `select_drink` + `受け取る` history."""
    reveal = _standalone_drink_reveal(v)
    if reveal is None:
        return None
    title, name = reveal
    confirm_ev = _last_reward_input(state)
    if not confirm_ev:
        return None
    c_rec = confirm_ev.get("recommendation") or {}
    c_tap = confirm_ev.get("planned_tap") or {}
    if (
        confirm_ev.get("week") != state.week
        or not confirm_ev.get("ts")
        or confirm_ev["ts"] >= v.ts
        or _clean(str(c_tap.get("label") or "")) != "受け取る"
        or c_rec.get("action") not in ("confirm_drink", "confirm_card")
    ):
        return None
    events = [*state.prior_history, *state.history]
    try:
        idx = len(events) - 1 - next(i for i, e in enumerate(reversed(events)) if e is confirm_ev)
    except StopIteration:
        return None
    for prev in reversed(events[:idx]):
        if prev.get("week") != state.week or prev.get("dry_run"):
            return None
        if not prev.get("planned_tap"):
            if prev.get("screen") in ("unknown", "drink_pick"):
                continue
            return None
        p_rec = prev.get("recommendation") or {}
        if prev.get("screen") == "drink_pick" and p_rec.get("action") == "select_drink":
            picked = resolve.rules_canonical("drink", str(p_rec.get("pick") or ""))
            if picked == name:
                return title, name
        return None
    return None


def _accepted_drink_receipt(v: View, state: ProduceState) -> tuple[El, str] | None:
    """A just-confirmed drink can cover dialogue before the map opens."""
    if (v.dialog or not state.campaign_origin or
            any(any(word in _clean(e.text) for word in ("使う","選択","決定","キャンセル","受け取","交換","捨てる"))
                for e in v.elements)):
        return None
    event = _last_reward_input(state)
    if not event:
        return None
    rec=event.get("recommendation") or {}
    if (event["screen"]!="drink_pick" or rec.get("action")!="confirm_drink"
            or not event.get("ts") or event["ts"]>=v.ts or not rec.get("pick")
            or _clean(event["planned_tap"].get("label",""))!="受け取る"):
        return None
    name=resolve.rules_canonical("drink",rec["pick"])
    if not name or name not in state.drinks or state.drinks!=rec.get("resulting_drinks"):
        return None
    from gk.agent import supply

    titles = list(supply.drink_titles([e for e in v.elements if e.kind in ("text", "button")], v.all("text")))
    if len(titles) != 1 or titles[0][1] != name:
        return None
    title, _ = titles[0]
    effect = rulelang.drink_db()[name].get("source_text", [])
    if (any(e != title and e.state == "primary" for e in v.all("button"))
            or not supply.drink_effects(v.elements, title, effect)):
        return None
    return title, name


async def _enrich_training_preview_view(r, view: View, frame) -> View:
    """Re-OCR a single-tile training menu preview above カスタマイズメニュー to recover icon-swallowed lines."""
    if frame is None or not hasattr(frame, "shape") or getattr(getattr(r, "service", None), "reader", None) is None:
        return view
    headers = [e for e in view.elements if _clean(e.text) == "カスタマイズメニュー"]
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    previews = [e for e in tiles if len(headers) == 1 and e.centre[1] < headers[0].box[1]]
    if len(headers) != 1 or len(previews) != 1:
        return view
    from gk.agent import road
    H, W = frame.shape[:2]
    header_y = headers[0].box[1]
    tile_right = previews[0].box[0] + previews[0].box[2]
    preview_top = max(0.0, previews[0].box[1] - 0.1 * previews[0].box[3])
    rx = max(0, int(tile_right * W))
    ry = max(0, int(preview_top * H))
    rw = W - rx
    rh = min(H, int(header_y * H)) - ry
    if rw < 16 or rh < 16:
        return view
    ocr_out = await road.ocr_regions(r, frame, {"preview": (rx, ry, rw, rh, 2)})
    preview_texts = [
        El("text", (bx / W, by / H, bw / W, bh / H), item["text"])
        for item in ocr_out.get("preview") or ()
        for bx, by, bw, bh in [item["box"]]
        if item.get("text") and bw > 0 and bh > 0
    ]
    if not preview_texts:
        return view
    kept = [
        e for e in view.elements
        if not (e.kind in ("text", "icon") and e.centre[0] > tile_right and preview_top < e.centre[1] < header_y)
    ]
    return View([*kept, *preview_texts], view.ts)


def _detect_training_picker_columns(
    view: View,
    frame: Any,
) -> tuple[list[tuple[int, int, int, int, str]], tuple[int, int, int, int], list[El]] | None:
    """Segment horizontal 特別指導 option cards visually inside the menu strip."""
    if frame is None or not hasattr(frame, "shape") or len(frame.shape) < 3 or view.dialog:
        return None
    headers = [e for e in view.elements if _clean(e.text) == "カスタマイズメニュー"]
    executes = [e for e in view.all("button") if _clean(e.text) == "実行する"]
    if len(headers) != 1 or len(executes) != 1:
        return None
    header, execute = headers[0], executes[0]
    H, W = frame.shape[:2]
    if H <= 0 or W <= 0:
        return None
    y_top = max(0, round((header.box[1] + header.box[3]) * H) + 1)
    row_btns = [
        e for e in view.all("button")
        if header.centre[1] < e.centre[1] < execute.box[1]
        and _clean(e.text) not in ("×終了", "X終了", "メ終了", "終了")
        and not re.fullmatch(r"合計あと\d+回", _clean(e.text))
    ]
    stop_ys = [round(execute.box[1] * H)] + [
        round(e.box[1] * H)
        for e in view.elements
        if e.box[1] > header.box[1] + header.box[3]
        and (
            _clean(e.text) in ("×終了", "X終了", "メ終了", "終了")
            or re.fullmatch(r"合計あと\d+回", _clean(e.text))
        )
    ]
    y_bot = min(H, min(stop_ys))
    x0, x1 = 0, W
    if y_bot - y_top < 24 or x1 - x0 < round(0.30 * W):
        return None
    import cv2
    import numpy as np

    roi = frame[y_top:y_bot, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    rh = y_bot - y_top
    mid = hsv[int(rh * 0.35):int(rh * 0.70), :, :]
    card_mask = (mid[:, :, 1] > 55) | (mid[:, :, 2] > 240) | (mid[:, :, 2] < 185)
    col_fill = card_mask.mean(axis=0) > 0.55
    min_w = round(0.12 * W)
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for idx, active in enumerate(col_fill):
        if active and start is None:
            start = idx
        elif not active and start is not None:
            if idx - start >= min_w:
                runs.append((start, idx))
            start = None
    if start is not None and len(col_fill) - start >= min_w:
        runs.append((start, len(col_fill)))
    if not (1 <= len(runs) <= 4):
        return None
    col_boxes: list[tuple[int, int, int, int, str]] = []
    for rx0, rx1 in runs:
        sub = hsv[:, rx0:rx1, :]
        row_fill = ((sub[:, :, 1] > 55) | (sub[:, :, 2] > 240) | (sub[:, :, 2] < 185)).mean(axis=1) > 0.55
        ys = np.where(row_fill)[0]
        if len(ys) == 0:
            continue
        ry0, ry1 = int(ys[0]), int(ys[-1]) + 1
        cw, ch = rx1 - rx0, ry1 - ry0
        if ch < 16:
            continue
        p95 = float(np.percentile(sub[ry0:ry1, :, 2], 95))
        col_state = "dim" if p95 <= 175 else "primary"
        col_boxes.append((x0 + rx0, y_top + ry0, cw, ch, col_state))
    if not col_boxes:
        return None
    return col_boxes, (x0, y_top, x1, y_bot), row_btns


async def _enrich_training_picker_view(r, view: View, frame) -> View:
    """Split merged 特別指導 option row controls into per-column buttons and re-OCR each column."""
    if getattr(getattr(r, "service", None), "reader", None) is None:
        return view
    detected = _detect_training_picker_columns(view, frame)
    if detected is None:
        return view
    col_boxes, (_x0, y_top, _x1, _y_bot), row_btns = detected
    H, W = frame.shape[:2]
    regions: dict[str, tuple[int, int, int, int, int]] = {}
    for idx, (cx, cy, cw, ch, _col_state) in enumerate(col_boxes):
        crop_top = max(0, y_top - 4)
        crop_bot = min(H, cy + ch + 12)
        crop_x = max(0, cx - 2)
        crop_w = min(W - crop_x, cw + 4)
        if crop_w >= 8 and crop_bot - crop_top >= 8:
            regions[f"col_{idx}"] = (crop_x, crop_top, crop_w, crop_bot - crop_top, 1)
    if not regions:
        return view
    from gk.agent import road

    ocr_out = await road.ocr_regions(r, frame, regions)
    new_els: list[El] = []
    for idx, (cx, cy, cw, ch, col_state) in enumerate(col_boxes):
        items = sorted(ocr_out.get(f"col_{idx}") or (), key=lambda it: (it["box"][1], it["box"][0]))
        body: list[str] = []
        for it in items:
            txt = (it.get("text") or "").strip()
            if not txt:
                continue
            bx, by, bw, bh = it["box"]
            if bw <= 0 or bh <= 0:
                continue
            nt = _clean(txt)
            if re.fullmatch(r"あと\d+回", nt) or nt == "カスタマイズ上限":
                new_els.append(El("text", (bx / W, by / H, bw / W, bh / H), txt))
            else:
                body.append(txt)
        if body:
            new_els.append(El("button", (cx / W, cy / H, cw / W, ch / H), " ".join(body), col_state))
    if not new_els:
        return view
    strip_y0 = (y_top - 6) / H
    strip_y1 = (max(cy + ch for _, cy, _, ch, _ in col_boxes) + 8) / H
    strip_x0 = (min(cx for cx, *_ in col_boxes) - 6) / W
    strip_x1 = (max(cx + cw for cx, _, cw, *_ in col_boxes) + 6) / W
    row_btn_ids = {id(b) for b in row_btns}
    kept = [
        e for e in view.elements
        if id(e) not in row_btn_ids
        and not (
            e.kind in ("text", "icon")
            and strip_y0 <= e.centre[1] <= strip_y1
            and strip_x0 <= e.centre[0] <= strip_x1
            and not (
                _clean(e.text) in ("カスタマイズメニュー", "実行する", "×終了", "X終了", "メ終了", "終了")
                or re.fullmatch(r"合計あと\d+回", _clean(e.text))
            )
        )
    ]
    return View([*kept, *new_els], view.ts)


def _recent_delete_payment_confirm(state: ProduceState, ts: float, *, window_s: float = 5.0) -> bool:
    """True when the most recent tapped event on this week was `confirm_delete_payment` within `window_s`."""
    for ev in reversed(state.history):
        if not ev.get("planned_tap"):
            continue
        rec = ev.get("recommendation") or {}
        ev_ts = ev.get("ts")
        return bool(
            ev.get("week") == state.week
            and not ev.get("dry_run")
            and rec.get("action") == "confirm_delete_payment"
            and isinstance(ev_ts, (int, float))
            and 0 < ts - float(ev_ts) <= window_s
        )
    return False


async def _scout_live_scene(r: Run, v: View, state: ProduceState, deals: int, guard: ProduceGuard) -> dict[str, Any]:
    from gk.agent import training_debit
    if training_debit.success(v):
        return training_debit.collect(v, state)
    if training_debit.present(v):
        return await training_debit.plan(r, v, state, {"parsed": {}})
    if reason := training_debit.transition_wait(state, v):
        return _training_wait({"screen": "consult", "parsed": {}, "screen_info": {"cues": []}}, reason)
    await _recover_visible_drinks(r, state, v)
    await _verify_growth(r, v, state)
    v = await _reread_week_banner(r, v, state)
    if state.terminal_version:
        recovered_stats = await growth.missing_map_stats(r, v, state)
        for axis, value in recovered_stats.items():
            cur = state.stats.get(axis)
            if isinstance(cur, int) and value < cur:
                # Full-frame + >=3 multi-scale/mask crops unanimously verified a lower stat
                # than a stale single-frame upward misread; re-seed the filter so resume proceeds.
                state.stats[axis] = value
                state._stat_filter.seed(axis, value)
                state.stats_suspect.pop(axis, None)
        v_applied = growth.apply_map_stats(v, recovered_stats)
        if v_applied is v:
            # Only feed `StatFilter` directly if `apply_map_stats` did not inject into `v`;
            # otherwise `scout_scene` will feed it once via `update_from_week_status`.
            for axis, value in recovered_stats.items():
                state._accept_stat(axis, value)
        v = v_applied
    frame = None
    if hasattr(r, "frame") and v.all("tile") and any(
        "カスタマイズ" in e.text or "特別指導" in e.text.replace("别", "別") for e in v.elements
    ):
        from gk.agent.actions import Failed
        try:
            frame = await r.frame()
        except (Failed, OSError, TimeoutError):
            return _training_wait({"screen": "consult", "parsed": {}}, "await training frame")
    selected = state.consult_selected_target or {}
    if (selected.get("terminal") and selected.get("kind") == "buy_card" and v.find("交換する")
            and hasattr(r, "frame")):
        frame = await r.frame()
    if frame is None and hasattr(r, "frame") and any("ドリンク所持上限" in _clean(e.text) for e in v.elements):
        from gk.agent.actions import Failed
        try:
            frame = await r.frame()
        except (Failed, OSError, TimeoutError):
            frame = None
    prepared = await _schedule_sp_view(r, await _reread_week_p_points(r, await _reread_week_stamina(r, v), state=state))
    prepared, tooltip_recovered = await _reread_schedule_below_tooltip(r, prepared, state=state)
    if tooltip_recovered:
        v.elements.extend(el for el in tooltip_recovered if el not in v.elements)

    async def _run_scout(view: View) -> dict[str, Any]:
        if state.terminal_version:
            with clock(r).span("think"):
                return await asyncio.to_thread(scout_scene, view, state, deals=deals, guard=guard, training_frame=frame)
        return scout_scene(view, state, deals=deals, guard=guard, training_frame=frame)

    report = await _run_scout(prepared)
    if (
        report["screen"] == "consult"
        and frame is not None
        and not report.get("planned_tap")
        and (best := (report.get("recommendation") or {}).get("best") or {}).get("kind") == "wait_training_grid"
        and best.get("reason") in (
            "unverified training menu context",
            "training menu effect level unverified",
            "training original level changed",
            "training changed card does not match selection",
        )
        and getattr(getattr(r, "service", None), "reader", None) is not None
    ):
        enriched = await _enrich_training_preview_view(r, prepared, frame)
        if enriched is not prepared:
            prepared = enriched
            report = await _run_scout(enriched)
    if (
        report["screen"] == "consult"
        and frame is not None
        and not report.get("planned_tap")
        and (best := (report.get("recommendation") or {}).get("best") or {}).get("kind") == "wait_training_grid"
        and best.get("reason") in (
            "missing training option levels",
            "training price or label not corroborated",
            "training option bracket missing",
        )
        and getattr(getattr(r, "service", None), "reader", None) is not None
    ):
        enriched = await _enrich_training_picker_view(r, prepared, frame)
        if enriched is not prepared:
            report = await _run_scout(enriched)
            if (
                report.get("planned_tap") is not None
                and not _anchored_tap(v, report["planned_tap"])
                and _anchored_tap(enriched, report["planned_tap"])
            ):
                v.elements[:] = enriched.elements
    if (
        report["screen"] == "event_choice"
        and (report.get("recommendation") or {}).get("action") == "wait_event_effects"
        and not report.get("planned_tap")
    ):
        tooltip_frame = None
        for scale in (1, 2):
            reread, tooltip_frame = await _reread_event_tooltip(
                r, prepared, scale=scale, frame=tooltip_frame,
            )
            if reread is None:
                if tooltip_frame is None:
                    break
                continue
            candidate = await _run_scout(reread)
            report = candidate
            if candidate.get("planned_tap") is not None:
                break
    if report["screen"] == "consult" and report["parsed"].get("training"):
        previous = training_debit.last_training_action(state)
        best = (report.get("recommendation") or {}).get("best") or {}
        switching_unpaid_option = (
            best.get("kind") == "select_custom_option"
            and best.get("target") == (previous or {}).get("target")
            and bool(best.get("option"))
            and bool((previous or {}).get("option"))
            and best.get("option") != (previous or {}).get("option")
        )
        if (
            previous
            and best.get("kind") == previous.get("kind")
            and report.get("planned_tap")
            and not switching_unpaid_option
        ):
            return _training_wait(report, "await transition after training action")
    if report["screen"] in ("unknown","event_choice","popup_reward") and not report.get("planned_tap"):
        if card := _single_card_reveal(v, state):
            title, name = card
            report.update(screen="popup_reward", recommendation={"action": "dismiss_popup",
                          "acquired_card": name, "receipt_only": True},
                          planned_tap={"label": title.text, "point": list(title.centre),
                                       "reason": "acknowledge confirmed card reveal"})
        elif receipt := _lesson_drink_receipt(v, state) or _accepted_drink_receipt(v, state):
            title, name = receipt
            report.update(screen="popup_reward", recommendation={"action": "dismiss_popup", "drink": name},
                          planned_tap={"label": title.text, "point": list(title.centre),
                                       "reason": f"advance observed lesson drink {name}"})
    if report["screen"] == "exam_ranking" and _ranking_advanced(state):
        report.update(planned_tap=None, recommendation={"action": "wait_exam_transition",
                                                        "reason": "already advanced this exam ranking"})
        return report
    if report["screen"] == "exam_ranking" and not report.get("planned_tap") and hasattr(r, "frame"):
        if button := await _ranking_next(r, v):
            v.elements.append(button)
            report["planned_tap"] = {"label": button.text, "point": list(button.centre),
                                     "reason": "advance exam ranking via verified 次へ"}
    if report["screen"] == "setup_modal" and (report.get("recommendation") or {}).get("modal") == _RETRY_CONFIRM_MODAL_TITLE:
        await final_retry.plan_failed_exit_free_retry(_data_dir_for(r), state, guard, v, report)
    if report["screen"] in ("result", "setup_modal"):
        texts = [_clean(e.text) for e in v.elements]
        if ((state.post_produce or any("メモリー" in t for t in texts))
                and any(any(k in t for k in ("上書き", "入れ替えますか", "置き換えますか")) for t in texts)):
            report["planned_tap"] = None
            report["recommendation"] = {"action": "stop_memory_overwrite", "reason": "existing memory needs review"}
            return report
    if state.post_produce and state.final_score and report.get("planned_tap"):
        # The grade and memory are already bound to this campaign. A delayed
        # redraw of the same enabled button must not submit the operation twice.
        last = next((event for event in reversed(state.history) if event.get("planned_tap")), {})
        previous = last.get("recommendation") or {}
        current = report.get("recommendation") or {}
        repeated_generation = previous.get("action") == current.get("action") == "generate_memory"
        repeated_photo = previous.get("modal") == current.get("modal") == "メモリーフォト保存確認"
        if repeated_generation or repeated_photo:
            report.update(screen="result", planned_tap=None,
                          recommendation={"action":"wait_result", "reason":"await memory transition"})
            return report
    if (report["screen"]=="result" and state.memory_generated and state.final_score
            and state.post_produce and not report.get("planned_tap") and hasattr(r,"frame")):
        from gk.agent import day_reset
        if day_reset.completed(v):
            if button:=day_reset.completion_next(v,await r.frame()):
                report["recommendation"]={"action":"finish_produce","reason":"verified Produce completed"}
                report["planned_tap"]={"label":button.text,"point":list(button.centre),
                                       "reason":"leave confirmed completed Produce"}
                return report
    if (report["screen"] == "result" and report.get("parsed", {}).get("needs_next")
            and not v.dialog and hasattr(r, "frame") and getattr(getattr(r, "service", None), "reader", None)):
        anchors = [e for e in v.elements if e.kind in ("text", "button") and any(
            t in _clean(e.text) for t in ("メモリーにするフォト", "獲得可能スキルカード", "獲得アイテム", "プロデュース完了"))]
        if len(anchors) == 1 and (button := await _next_pill(r, v, anchors[0].centre[1])):
            v.elements.append(button)
            report["recommendation"]["action"] = "advance_result"
            report["planned_tap"] = {"label": button.text, "point": list(button.centre),
                                     "reason": "advance result via independently verified 次へ"}
    from gk.agent import card_change
    if not card_change.confirmation(state, v, report):
        reselect = card_change.reselect_for_resume(state, v, report)
        if reselect is not None:
            deck_key, tile_el = reselect
            state.last_change_pick_base = _base_card_name(deck_key)
            state.last_change_pick_point = (float(tile_el.centre[0]), float(tile_el.centre[1]))
            report["recommendation"] = {"action": "select_change", "change": deck_key}
            report["planned_tap"] = {
                "label": tile_el.text,
                "point": list(tile_el.centre),
                "reason": f"re-select preselected {deck_key} before confirm",
            }
            return report
        report["recommendation"] = {"action": "wait_change", "reason": "missing matching change preview"}
        report["planned_tap"] = None
        return report
    from gk.agent import upgrade_receipt
    if upgrade_receipt.debit_prompt(v):
        report.update(screen="upgrade_pick", planned_tap=None)
        upgrade_receipt.plan(v, state, None, report)
        return report
    previous, state.pending_delete = state.pending_delete, None
    rec = report.get("recommendation") or {}
    preview = report["screen"] == "delete_pick" and rec.get("action") == "confirm_delete"
    modal = report["screen"] == "setup_modal" and rec.get("modal") == "スキルカード削除確認"
    payment = any("スキルカードを削除しますか" in _clean(e.text) for e in v.elements)
    if (previous and previous[1] == "preview" and rec.get("action") == "cancel_delete"
            and (report.get("planned_tap") or {}).get("missing_delete_target")):
        return report
    if (
        previous
        and previous[1] == "preview"
        and not payment
        and not state.consult_delete_request
        and report["screen"] == "delete_pick"
        and rec.get("action") is None
        and rec.get("delete")
        and report.get("planned_tap") is not None
        and state.picker_disproved_tiles.get("delete_pick")
    ):
        return report
    if payment and not modal and previous and previous[1] == "modal" and state.consult_delete_request:
        buttons = [e for e in v.all("button") if _clean(e.text) == "削除" and e.state == "primary"]
        if len(buttons) == 1 and not v.dialog:
            modal, preview = True, False
            rec = {"action": "confirm_delete_payment", "modal": "スキルカード削除確認"}
            report.update(screen="setup_modal", recommendation=rec,
                          planned_tap={"label": buttons[0].text, "point": list(buttons[0].centre),
                                       "reason": f"confirm matched shop deletion {previous[0]}"})
    _delete_settle_ok = bool(
        previous
        and not payment
        and not modal
        and not v.dialog
        and 0 < v.ts - previous[2] <= 5.0
        and (not state.consult_delete_request or previous[0] == state.consult_delete_request.get("target"))
        and not any(_clean(e.text) == "スキルカード削除" for e in v.elements)
    )
    if _delete_settle_ok and previous[1] == "modal" and preview:
        name = report["parsed"].get("selected_name")
        if (
            name
            and name not in report["parsed"].get("incompatible_tiles", ())
            and resolve.card_key(name) == resolve.card_key(previous[0])
            and any(e.kind == "text" and _clean(e.text) == _clean(name) for e in v.elements)
        ):
            state.pending_delete = previous
            report["planned_tap"] = None
            report["recommendation"] = {
                "action": "wait_delete_modal",
                "delete": previous[0],
                "reason": "awaiting deletion confirmation modal",
            }
            return report
    if _delete_settle_ok and previous[1] == "preview" and report["screen"] == "delete_pick" and not preview:
        parsed_dp = report.get("parsed") or {}
        planned_target = rec.get("delete") or rec.get("target")
        if (
            not parsed_dp.get("confirm_enabled")
            and not parsed_dp.get("is_confirm_modal")
            and rec.get("action") in (None, "select_delete", "wait_delete")
            and (not planned_target or resolve.card_key(str(planned_target)) == resolve.card_key(previous[0]))
        ):
            state.pending_delete = previous
            report["planned_tap"] = None
            report["recommendation"] = {
                "action": "wait_delete_preview",
                "delete": previous[0],
                "reason": "awaiting deletion preview panel",
            }
            return report
    if not previous and (payment or preview or modal) and _recent_delete_payment_confirm(state, v.ts):
        report["planned_tap"] = None
        report["recommendation"] = {
            "action": "wait_delete_confirm",
            "reason": "awaiting deletion confirmation toast",
        }
        return report
    if (payment and not modal) or (previous and not (preview or modal)):
        report["planned_tap"] = None
        report["recommendation"] = {"action": "stop_unverified_delete", "reason": "Unexpected deletion confirmation"}
        return report
    if preview or modal:
        # Only an immediately preceding guarded tap can authorize the next stage.
        # A selected tile alone is ambiguous because the icon and title may disagree.
        expected = "preview" if preview else "modal"
        ok = bool(previous and previous[1] == expected and 0 < v.ts - previous[2] <= 30)
        if previous and preview:
            name = report["parsed"].get("selected_name")
            prev_key = resolve.card_key(previous[0])
            name_key = resolve.card_key(name) if name else ""
            matches_prev = bool(
                name_key == prev_key
                or (
                    not state.consult_delete_request
                    and not prev_key.endswith("+")
                    and name_key == f"{prev_key}+"
                    and state._deck_index(name_key) is None
                )
            )
            ok = bool(ok and name and name not in report["parsed"].get("incompatible_tiles", ())
                      and matches_prev
                      and any(e.kind == "text" and _clean(e.text) == _clean(name) for e in v.elements))
            if ok and name_key != prev_key:
                rec["delete"] = previous[0]
        if previous and modal:
            label = _clean(str((report.get("planned_tap") or {}).get("label") or ""))
            cost = _verified_delete_receipt(v, previous[0], state, label)
            ok = ok and cost is not None
            if state.consult_delete_request:
                ok = (ok and previous[0] == state.consult_delete_request.get("target")
                      and cost == state.consult_delete_request.get("price"))
            if ok:
                rec["delete_cost"] = cost
        if not ok:
            report["planned_tap"] = None
            report["recommendation"] = {"action": "stop_unverified_delete",
                                        "reason": "Unverified card deletion target or debit"}
            return report
        if modal and previous:
            rec["delete"] = previous[0]
    if rec.get("kind") != "locate_selected":
        # Offline planners also describe legacy guessed targets. No guessed point
        # can become a tap in either live procedure, even on a known screen.
        tap = report.get("planned_tap")
        rec = report.get("recommendation") or {}
        if not tap and report["screen"] == "popup_reward" and hasattr(r, "frame"):
            from gk.agent import supply

            cue = next(iter(rec.get("cues") or ()), "")
            if supply.supply_screen(v, cue):
                box = supply.chest(await r.frame(), v, cue)
                if box:
                    v.elements.append(box)
                    tap = report["planned_tap"] = {"label": box.text, "point": list(box.centre),
                                                   "reason": f"open detected {cue} reward box"}
        if (report["screen"]=="setup_modal" and rec.get("modal")=="レンタル可能"
                and state.slot20_done.get("step3_memory") and hasattr(r,"frame")):
            from gk.agent import supervised
            if supervised.rental_notice(v):
                tap=report["planned_tap"]=None
                if button:=await _next_pill(r,v,v.dialog.box[1]):
                    v.elements.append(button)
                    report["recommendation"]={"action":"dismiss_setup_modal","modal":"レンタル可能"}
                    tap=report["planned_tap"]={"label":button.text,"point":list(button.centre),
                        "reason":"confirm four verified owned memories without rental"}
        if tap and report["screen"] == "setup_wizard":
            action = rec.get("action")
            if (action == "setup_next" and not _anchored_tap(v,tap)
                    and rec.get("step") in {"step1_idol","step2_support","step3_memory"}
                    and not v.dialog and hasattr(r,"frame") and getattr(getattr(r,"service",None),"reader",None)
                    and not any(_clean(e.text)=="次へ" for e in v.elements)):
                anchors = [e for e in v.elements if any(k in _clean(e.text) for k in
                           ("アイドル選択","サポート選択","メモリー選択"))]
                if len(anchors)==1 and (button:=await _next_pill(r,v,anchors[0].centre[1])):
                    v.elements.append(button)
                    tap.update(label=button.text, point=list(button.centre), reason="verified setup Next control")
            if (action=="open_rental_picker" and rec.get("step")=="step2_support"
                    and report["parsed"].get("empty_rental_slot") and not _anchored_tap(v,tap)
                    and hasattr(r,"frame")):
                from gk.agent import supervised
                if add:=supervised.empty_rental_plus(v,await r.frame()):
                    v.elements.append(add)
                    tap.update(label=add.text,point=list(add.centre), reason="open confirmed empty rental slot")
            if action == "open_rental_picker" and rec.get("step") == "step2_support" and rec.get("reopen"):
                reopen_target = _step2_rental_slot_point(v)
                if reopen_target is not None:
                    tap["label"] = reopen_target[0]
                    tap["point"] = list(reopen_target[1])
                    return report
            if action in ("next_setup_preset", "prev_setup_preset"):
                swipe = _preset_swipe(v, rec.get("step") == "step3_memory", prev=action == "prev_setup_preset")
                if swipe is not None:
                    tap.update(point=list(swipe[0]), drag_to=list(swipe[1]))
                    return report
            if action == "scroll_rental_picker":
                swipe = _rental_list_swipe(v, up=rec.get("direction") == "up")
                if swipe is not None:
                    tap.update(point=list(swipe[0]), drag_to=list(swipe[1]))
                    return report
            if action == "refresh_rental_picker":
                pt = _rental_refresh_point(v)
                if pt is not None:
                    tap["point"] = list(pt)
                    return report
            if action in ("next_idol", "prev_idol"):
                pt = _step1_idol_carousel_point(v, prev=action == "prev_idol")
                if pt is not None:
                    tap["point"] = list(pt)
                    return report
            if action == "cancel_setup_picker":
                from gk.agent import slot20
                cancel_btn, _ = slot20.picker_footer_buttons(_view_to_scene(v))
                if cancel_btn is not None:
                    tap["label"] = cancel_btn.text
                    tap["point"] = [cancel_btn.cx, cancel_btn.cy]
                    report["planned_tap"] = tap
                    return report
        is_non_choice_dialogue = (
            report["screen"] == "event_choice"
            and not v.dialog
            and not (report.get("parsed") or {}).get("choices")
            and not (report.get("screen_info") or {}).get("danger", {}).get("dangerous")
        )
        if tap is not None and not _anchored_tap(v, tap):
            if (
                is_non_choice_dialogue
                and rec.get("action") in ("skip", "fast_forward")
                and _anchored_dialogue_control(v, tap)
            ) or (
                report["screen"] == "lobby"
                and rec.get("action") == "enter_produce"
                and not (report.get("screen_info") or {}).get("danger", {}).get("dangerous")
                and _anchored_home_resume_control(v, tap)
            ):
                report["planned_tap"] = tap
            else:
                report["planned_tap"] = None
                report["target_unreadable"] = True
                if report["screen"] == "result":
                    report["recommendation"] = {**rec, "action": "wait_result", "reason": "await visible result control"}
                if report["screen"] == "popup_reward":
                    line = _reward_line(v, report)
                    if line is not None:
                        report["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                                 "reason": "advance via visible reward message"}
                        report.pop("target_unreadable")
                if is_non_choice_dialogue and report.get("planned_tap") is None:
                    if (line := _dialogue_line(v)) is not None:
                        report["recommendation"] = {"action": "advance"}
                        report["planned_tap"] = {
                            "label": line.text,
                            "point": list(line.centre),
                            "reason": "advance dialogue via visible text line",
                        }
                        report.pop("target_unreadable", None)
        elif tap is None and is_non_choice_dialogue:
            if (line := _dialogue_line(v)) is not None:
                report["recommendation"] = {"action": "advance"}
                report["planned_tap"] = {
                    "label": line.text,
                    "point": list(line.centre),
                    "reason": "advance dialogue via visible text line",
                }
        # Compare the final grounded label, including a reward line that replaced
        # an unreadable control. A lingering confirmation cannot grant another copy.
        if report.get("planned_tap") and rec.get("action") in ("confirm_card", "dismiss_popup"):
            prior = _last_reward_input(state) or {}
            last = prior.get("recommendation") or {}
            label = _clean(report["planned_tap"]["label"])
            same_label = label == _clean((prior.get("planned_tap") or {}).get("label", ""))
            # Supply boxes open sequentially and have their own bounded loop guard.
            gift = any(c in _SUPPLY_GIFT_CUES for c in rec.get("cues", ()))
            same_receipt = rec == last or (
                label in ("メモリー効果", "獲得Pポイント")
                and rec.get("memory_card") == last.get("memory_card")
            ) or (
                bool(rec.get("upgrade_receipt"))
                and rec.get("upgrade_receipt") == last.get("upgrade_receipt")
            ) or (
                bool(rec.get("delete_receipt"))
                and rec.get("delete_receipt") == last.get("delete_receipt")
            ) or (
                bool(rec.get("acquire_receipt"))
                and rec.get("acquire_receipt") == last.get("acquire_receipt")
            )
            if rec["action"] == last.get("action") and (
                    rec["action"] == "confirm_card" or (same_label and same_receipt and not gift)):
                report.update(planned_tap=None, recommendation={"action": "wait_reward_transition"})
        return report
    badge = _schedule_badge(v) or _schedule_partial_badge(v, state.last_week_pick)
    if badge is not None and hasattr(r, "frame"):
        centre = _schedule_tile_centre(await r.frame(), badge)
        if centre is not None:
            if state.last_week_pick is not None and state.last_week_pick.get("week") == state.week:
                state.note_rest(state.last_week_pick.get("kind"))
                state.last_week_pick = None
            report["recommendation"]["kind"] = "confirm_selected"
            report["planned_tap"] = {"label": badge.text, "point": centre,
                                     "reason": "confirm schedule action on detected tile above SELECT"}
    return report


def _replacement(rec):
    if rec.get("replace_slot") is None:
        return {}
    return {k: rec[k] for k in ("replace_slot", "replaced", "resulting_drinks")}


def _remember_replacement(st, rec):
    detail = _replacement(rec)
    st.pending_drink_replace = dict(detail, pick=rec.get("pick") or rec.get("target")) if detail else None


def _matches_replacement(st, pick):
    pending = st.pending_drink_replace or {}
    slot = pending.get("replace_slot")
    if (not pick or pending.get("pick") != pick or type(slot) is not int
            or len(st.drinks) != produce_pick.DEFAULT_MAX_DRINK_SLOTS
            or not 0 <= slot < len(st.drinks) or st.drinks[slot] != pending.get("replaced")):
        return False
    expected = list(st.drinks)
    expected[slot] = pick
    return expected == pending.get("resulting_drinks")


def _overflow_plan(dp, st, deals, result):
    """Bind the chosen inventory to observed rows, including duplicate names and preselected rows."""
    from collections import Counter
    from copy import copy
    from gk.agent import terminal

    rows = dp.overflow_rows
    _resolve_overflow_names(rows)
    raw_names = [r.drink_name for r in rows]
    _resolve_overflow_names(rows, held_drinks=st.drinks)
    result["parsed"] = dp.to_dict()
    if not (st.terminal_version or st.pending_drink_replace or all(r.drink_name for r in rows)):
        return None
    held = [r.drink_name for r in rows if r.section == "held"]
    new = [r.drink_name for r in rows if r.section == "received"]
    limit = produce_pick.DEFAULT_MAX_DRINK_SLOTS
    if len(held) != limit or len(new) != 1 or len(rows) != limit + 1 or not all(held + new):
        result["recommendation"] = {"action": "wait_drink", "reason": "incomplete overflow identities"}
        return result
    if _matches_replacement(st, new[0]) and Counter(st.drinks) == Counter(held):
        desired = st.pending_drink_replace["resulting_drinks"]
    else:
        trial = copy(st)
        trial.drinks = held
        try:
            if st.terminal_version:
                ranked, result["parsed"]["terminal"] = terminal.rewards(trial, new, deals, "drink", True)
            else:
                ranked = produce_pick.rank_drink_picks(trial.to_state_cfg(), new, max_slots=limit,
                                                       allow_skip=True, deals=deals)
            desired = list(ranked[0].resulting_drinks)
        except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError, IndexError) as exc:
            result["recommendation"] = {"action": "wait_drink", "reason": str(exc)}
            return result
    result["recommendation"] = {"action": "wait_drink", "reason": "unverified overflow selection"}
    if len(desired) != limit or Counter(desired) - Counter(held + new):
        return result
    remaining = Counter(desired)
    selected = [r for r in rows if r.selected]
    if (
        dp.remaining_select == 0
        and _overflow_confirm_primary(dp)
        and len(selected) == limit - 1
        and all(r.section == "held" for r in selected)
        and not any(
            ev.get("week") == st.week
            and (ev.get("recommendation") or {}).get("action") == "select_overflow_drink"
            for ev in (st.history or ())[-6:]
        )
    ):
        for row in rows:
            if row.section == "held" and not row.selected:
                row.selected = True
                break
        selected = [r for r in rows if r.selected]
    if dp.remaining_select not in (None, limit - len(selected)):
        return result
    change = None
    for row in selected:
        if not remaining[row.drink_name]:
            change = row
            break
        remaining[row.drink_name] -= 1
    if not change:
        change = next((r for r in rows if not r.selected and remaining[r.drink_name]), None)
    if change:
        tap_label = (
            raw_names[change.index]
            if 0 <= change.index < len(raw_names) and raw_names[change.index]
            else change.drink_name
        )
        result["recommendation"] = dict(action="select_overflow_drink", pick=change.drink_name,
                                        row_index=change.index, resulting_drinks=desired,
                                        remaining_select=dp.remaining_select, deselect=change.selected)
        result["planned_tap"] = dict(label=tap_label, point=list(change.point), overflow_row=change.index,
                                     reason="toggle P-drink overflow row for ranked inventory")
    elif len(selected) == limit and _overflow_confirm_primary(dp):
        result["recommendation"] = dict(action="confirm_overflow", pick=None, selected_count=limit,
                                        resulting_drinks=[r.drink_name for r in selected])
        result["planned_tap"] = dict(label=dp.confirm_el.text, point=list(dp.confirm_el.centre),
                                     reason="confirm P-drink overflow (残す)")
    return result


def _confirmed_card_reveal_result(
    v: View,
    st: ProduceState,
    result: dict[str, Any],
    cp: CardPickInfo | None = None,
) -> dict[str, Any] | None:
    """Advance a standalone post-card_pick card-reveal overlay (even if classified as event_choice/unknown)."""
    if (v.dialog or (cp is not None and (cp.confirm_el is not None or cp.reroll_el is not None or cp.skip_el is not None))
            or _has_blocked_reward_controls(v, extra_words=("再抽選",))):
        return None
    prior = _last_reward_input(st) or {}
    pick = prior.get("recommendation") or {}
    name = pick.get("pick")
    before = prior.get("offer_deck")
    tiles = [e for e in _popup_tiles(v) if e.tile_class == "card"]
    if not (name and prior.get("week") in (None, st.week) and len(tiles) == 1 and prior.get("screen") == "card_pick"
            and pick.get("action") == "confirm_card" and before
            and st.deck.count(name) == before.count(name) + 1
            and prior.get("ts") and v.ts > prior["ts"]
            and (not tiles[0].text
                 or resolve.card_key(tiles[0].text).removesuffix("+") == resolve.card_key(name).removesuffix("+"))):
        return None
    name_base = resolve.card_key(name).removesuffix("+")
    if cp is not None and len({resolve.card_key(c.name).removesuffix("+") for c in cp.candidates}) > 1:
        return None
    card_effect_lines = {_clean(line) for line in (rulelang.card_db().get(name) or {}).get("source_text", [])}
    if any(
        e.state != "dim"
        and e.kind in ("button", "text")
        and (
            (e.centre[1] >= 0.70 and _clean(e.text) in ("獲得", "受け取る", "選択", "再抽選", "スキップ"))
            or (
                0.15 <= e.centre[1] <= 0.85
                and _clean(e.text) not in card_effect_lines
                and (other := resolve.rules_canonical("card", _clean(e.text))) is not None
                and resolve.card_key(other).removesuffix("+") != name_base
            )
        )
        for e in v.elements
    ):
        return None
    titles, bars = legend_reward.overlay_roles(v, tiles[0], lambda text: _matches_banner_title(text, name))
    if (not bars and len(titles) == 2 and titles[0].centre[1] != titles[1].centre[1]
            and all(t.centre[1] > tiles[0].centre[1]
                    and abs(t.centre[0] - tiles[0].centre[0]) <= tiles[0].box[2] / 2 for t in titles)):
        titles = [max(titles, key=lambda e: e.centre[1])]
    if (len(titles) == 1 and titles[0].centre[1] > tiles[0].centre[1]
            and abs(titles[0].centre[0] - tiles[0].centre[0]) <= tiles[0].box[2] / 2
            and not any(e.state == "primary" and e not in bars and e not in titles for e in v.all("button"))):
        result.update(
            screen="popup_reward",
            recommendation={"action": "dismiss_popup", "receipt_only": True, "acquired_card": name},
            planned_tap={"label": titles[0].text, "point": list(titles[0].centre),
                         "reason": "advance confirmed card reveal"},
        )
        return result
    return None


def _confirmed_card_linger_result(
    v: View,
    st: ProduceState,
    cp: CardPickInfo,
    result: dict[str, Any],
) -> dict[str, Any] | None:
    """Hold on a fading `card_pick` frame right after `confirm_card`, even when `受け取る` OCR-drifts."""
    prior = _last_reward_input(st)
    if not prior or prior.get("dry_run") or prior.get("screen") != "card_pick" or prior.get("week") != st.week:
        return None
    pick_rec = prior.get("recommendation") or {}
    before_deck = prior.get("offer_deck")
    pick_name = str(pick_rec.get("pick") or "")
    prior_ts = prior.get("ts")
    if (
        pick_rec.get("action") != "confirm_card"
        or pick_rec.get("legend")
        or not pick_name
        or not isinstance(before_deck, list)
        or prior_ts is None
        or not 0 < float(v.ts) - float(prior_ts) <= 10.0
        or st.deck.count(pick_name) != before_deck.count(pick_name) + 1
    ):
        return None
    drifted_btn = any(
        e.state not in ("dim", "disabled")
        and ("受け取" in _clean(e.text) or like(e.text, "受け取る"))
        and "受け取らない" not in _clean(e.text)
        and e.centre[1] >= 0.78
        for e in v.all("button")
    )
    preview_visible = (
        cp.selected_name is not None and resolve.card_key(cp.selected_name) == resolve.card_key(pick_name)
    ) or any(
        c.box[1] < 0.55 and resolve.card_key(c.name) == resolve.card_key(pick_name)
        for c in cp.candidates
    )
    if not (drifted_btn or preview_visible):
        return None
    result.update(
        screen="popup_reward",
        recommendation={"action": "wait_reward_transition", "reason": "await confirmed card reveal"},
        planned_tap=None,
    )
    return result


def scout_scene(
    scene: Any,
    state: ProduceState | None = None,
    *,
    deals: int = 16,
    guard: ProduceGuard | None = None,
    training_frame: Any = None,
) -> dict[str, Any]:
    """Read-only screen classification, guardrail audit, parsing, and `produce_pick` recommendation."""
    v = _as_view(scene)
    st = state if state is not None else ProduceState(run_id="scout", dry_run=True)
    info = inspect_produce_screen(v, guard=guard, post_produce=st.post_produce)
    if info.kind not in ("week_schedule", "unknown"):
        st.note_week_screen(info.kind)
    if info.kind not in ("consult", "drink_pick"):
        st.pending_drink_replace = None
    if info.kind != "setup_wizard":
        st._step4_challenge_panel_waits = 0
    pending_reroll, st.pending_reroll = st.pending_reroll, None
    pending_training, st.tokubetsu_pending_confirm = st.tokubetsu_pending_confirm, None
    if state is not None:
        if info.kind != "popup_reward":
            st._last_passive_upgrade = None
            st._last_passive_delete = None
            st._last_passive_acquire = None
            st._last_passive_change = None
        if info.kind != "change_pick":
            st.last_change_pick_base = None
            st.last_change_pick_point = None
        _clear_picker_visit_state(
            st,
            keep_kind=info.kind if info.kind in ("change_pick", "upgrade_pick", "delete_pick") else None,
        )
        if info.kind != "week_schedule":
            st.last_week_pick = None
            st._week_hud_incomplete_streak = 0
            if info.kind != "setup_modal":
                st.activity_selection = None
        sync_bottom_bar_drinks(st, v)
        joined_hud = " ".join(_all_texts(v))
        if "明日は最終試験" in joined_hud:
            if st.total_weeks - 1 > st.week:
                st.week_completed = None
            st.week = max(st.week, st.total_weeks - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            st.weeks_to_exam = max(0, st.total_weeks - st.week)
        elif "明日は中間試験" in joined_hud:
            if st.midterm_week - 1 > st.week:
                st.week_completed = None
            st.week = max(st.week, st.midterm_week - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            if st.week <= st.midterm_week:
                st.weeks_to_exam = max(0, st.midterm_week - st.week)
        elif info.kind in ("popup_reward", "event_choice", "drink_pick", "card_pick", "upgrade_pick", "change_pick"):
            ws_hud = parse_week_status(v, total_weeks=st.total_weeks, midterm_week=st.midterm_week)
            if ws_hud.week is not None and ws_hud.week == st.week + 1:
                st.week = ws_hud.week
                st.week_completed = None
                if ws_hud.weeks_remaining is not None:
                    st.weeks_remaining = ws_hud.weeks_remaining
                if ws_hud.weeks_to_exam is not None:
                    st.weeks_to_exam = ws_hud.weeks_to_exam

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

    if info.kind == "unknown" and "日付変更" in info.cues:
        from gk.agent import day_reset
        if (title_btn := day_reset.interruption(v)) is not None:
            result["recommendation"] = {
                "action": "return_to_title",
                "reason": "daily reset modal (日付変更)",
            }
            result["planned_tap"] = {
                "label": title_btn.text,
                "point": list(title_btn.centre),
                "reason": "return from daily reset to Produce",
            }
            return result

    if info.kind == "unknown":
        from gk.agent import day_reset
        if (login_ev := day_reset.step(v)) is not None and login_ev[0] == "login":
            login_el = login_ev[1]
            result["recommendation"] = {
                "action": "dismiss_login_bonus",
                "reason": f"login bonus ({login_el.text})",
            }
            result["planned_tap"] = {
                "label": login_el.text,
                "point": list(login_el.centre),
                "reason": "dismiss login bonus",
            }
            return result

    if info.kind in ("event_choice", "unknown", "popup_reward"):
        if legend_reward.reveal(v, st, result):
            return result
        if (
            info.kind == "unknown"
            and info.danger.in_consult_shop
            and (consult_res := _consult_purchase_receipt_result(v, st, result)) is not None
        ):
            return consult_res
        if info.kind in ("event_choice", "unknown") and (reveal_res := _confirmed_card_reveal_result(v, st, result)):
            return reveal_res
        if info.kind == "popup_reward" and "pitem_popup" in info.cues and not info.acquired_item:
            if receipt := _lesson_drink_receipt(v, st):
                title, name = receipt
                result.update(
                    screen="popup_reward",
                    parsed={"drink": name},
                    recommendation={"action": "dismiss_popup", "drink": name},
                    planned_tap={
                        "label": title.text,
                        "point": list(title.centre),
                        "reason": f"advance observed lesson drink {name}",
                    },
                )
                return result
        if (
            info.kind in ("event_choice", "unknown")
            or (
                info.kind == "popup_reward"
                and ("drink_popup" in info.cues or ("pitem_popup" in info.cues and not info.acquired_item))
            )
        ) and (drink_reveal := _standalone_drink_reveal(v)):
            title, name = drink_reveal
            if state is not None and name not in st.drinks and len(st.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                st.drinks.append(name)
            result.update(
                screen="popup_reward",
                parsed={"drink": name},
                recommendation={"action": "dismiss_popup", "drink": name},
                planned_tap={
                    "label": title.text,
                    "point": list(title.centre),
                    "reason": f"dismiss P-drink acquisition reveal ({name})",
                },
            )
            return result

    if info.kind == "week_schedule":
        prev_week = st.week
        ws = parse_week_status(v, total_weeks=st.total_weeks, midterm_week=st.midterm_week)
        if ws.has_merged_option:
            st._week_hud_incomplete_streak = 0
            st.update_from_week(ws)
            result["parsed"] = ws.to_dict()
            result["recommendation"] = {
                "kind": "wait_activity",
                "action": "wait_schedule_ocr",
                "reason": "merged schedule OCR box; reread",
            }
            return result
        activity = activity_schedule.recognize(st, ws)
        if st.activity_selection and not activity:
            st.activity_selection = None
            if ws.week is None or ws.week <= prev_week:
                result["recommendation"] = {"kind": "wait_activity", "reason": "schedule changed, reread"}
                return result
        st.update_from_week(ws)
        if activity:
            result["parsed"] = ws.to_dict()
            activity_schedule.plan(st, ws, v, result, deals=deals)
            return result
        week_inferred = _infer_missing_week_advance(v, st, ws)
        if week_inferred is not None:
            st.week = int(week_inferred["to_week"])
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            st.weeks_to_exam = max(
                0,
                (st.midterm_week if st.week <= st.midterm_week else st.total_weeks) - st.week,
            )
            st.week_completed = None
            st.last_week_pick = None
            st.clear_week_confirm_pending()
            log.warning(
                "week_schedule OCR missed week digit; advancing tracked week %d -> %d "
                "(reason=%s, phase=%s, options=%s)",
                week_inferred["from_week"],
                week_inferred["to_week"],
                week_inferred["reason"],
                week_inferred["phase"] or "none",
                ",".join(week_inferred["visible_kinds"]),
            )
        joined_ws = " ".join(_all_texts(v))
        if "明日は最終試験" in joined_ws:
            if st.total_weeks - 1 > st.week:
                st.week_completed = None
            st.week = max(prev_week, st.week, st.total_weeks - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            st.weeks_to_exam = max(0, st.total_weeks - st.week)
        elif "明日は中間試験" in joined_ws:
            if st.midterm_week - 1 > st.week:
                st.week_completed = None
            st.week = max(prev_week, st.week, st.midterm_week - 1)
            st.weeks_remaining = max(0, st.total_weeks - st.week)
            if st.week <= st.midterm_week:
                st.weeks_to_exam = max(0, st.midterm_week - st.week)
        result["parsed"] = ws.to_dict()
        if week_inferred is not None:
            result["parsed"]["week_inferred"] = week_inferred
        if st.growth_reading:
            result["parsed"]["growth_reading"] = growth.validated(st.growth_reading, st.idol)
        kinds = {o.kind for o in ws.options}
        if st.difficulty == "legend" and st.total_weeks == 18 and (
            final_visit.VENUES.issubset(kinds)
            or (st.final_visit_pick and kinds != {"exam"})
            or (st.total_weeks - 1 in (prev_week, st.week) and (kinds & final_visit.VENUES or kinds <= {"rest"}))
            or (ws.week is None and kinds & final_visit.VENUES)
        ):
            final_visit.plan(v, st, ws, result, deals)
            return result
        if st.week_confirm_pending is not None:
            pending_week = st.week_confirm_pending.get("week")
            if ws.week is not None and pending_week is not None and ws.week != pending_week:
                st.clear_week_confirm_pending()
            else:
                has_select = _schedule_badge(v) is not None or any(
                    o.kind != "exam" and o.el.state == "selected" for o in ws.options
                )
                pending_ts = st.week_confirm_pending.get("ts")
                elapsed = (
                    float(v.ts) - float(pending_ts)
                    if isinstance(pending_ts, (int, float)) and float(pending_ts) > 0 and float(v.ts) > 0
                    else None
                )
                rec_week, rec_count = st._week_confirm_recoveries
                week_key = ws.week if ws.week is not None else pending_week
                if rec_week != week_key:
                    rec_count = 0
                if has_select:
                    st._week_confirm_select_frames += 1
                else:
                    st._week_confirm_select_frames = 0
                if (
                    has_select
                    and elapsed is not None
                    and elapsed >= _WEEK_CONFIRM_SELECT_RECOVERY_S
                    and st._week_confirm_select_frames >= _WEEK_CONFIRM_SELECT_MIN_FRAMES
                    and rec_count < _WEEK_CONFIRM_MAX_RECOVERIES
                ):
                    st.clear_week_confirm_pending(reset_recoveries=False)
                    st._week_confirm_recoveries = (week_key, rec_count + 1)
                else:
                    result["recommendation"] = {
                        "kind": "wait_activity",
                        "reason": "waiting for confirmed schedule action to open",
                    }
                    return result
        exam_opt = ws.exam_option()
        if exam_opt is not None:
            st.last_week_pick = None
            result["recommendation"] = {
                "kind": "exam",
                "label": exam_opt.label,
                "reason": f"mandatory exam ({exam_opt.label})",
            }
            result["planned_tap"] = {"label": exam_opt.label, "point": list(exam_opt.point), "reason": "enter exam"}
            return result
        # If a schedule tile is already highlighted (`SELECT`/`SELEC`/`SELECI`/`選択中` badge below
        # it or `state == "selected"`), confirm with 2nd tap without re-ranking against flickered stats.
        selec_el = _schedule_badge(v)
        if selec_el is not None:
            selected = [o for o in ws.options if o.el.box[0] <= selec_el.centre[0] <= o.el.box[0] + o.el.box[2]
                        and o.el.centre[1] <= selec_el.centre[1]]
            if len(selected) == 1:
                if st.last_week_pick is not None and st.last_week_pick.get("week") == st.week:
                    st.note_rest(st.last_week_pick.get("kind"))
                else:
                    st.note_rest(selected[0].kind)
                st.last_week_pick = None
                result["recommendation"] = {"kind": "confirm_selected", "reason": "confirm already-selected schedule tile"}
                result["planned_tap"] = {"label": selected[0].label, "point": list(selected[0].point),
                                         "reason": "confirm schedule action (2nd tap)"}
            else:
                result["recommendation"] = {"kind": "locate_selected", "reason": "locate tile above SELECT"}
            return result
        selected_opt = next((o for o in ws.options if o.kind != "exam" and o.el.state == "selected"), None)
        if selected_opt is not None:
            st.note_rest(selected_opt.kind)
            st.last_week_pick = None
            result["recommendation"] = {
                "kind": "confirm_selected",
                "stat": selected_opt.stat,
                "label": selected_opt.label,
                "reason": f"confirm already-selected schedule tile ({selected_opt.label})",
                "action": selected_opt.to_pick_dict(),
            }
            result["planned_tap"] = {
                "label": selected_opt.label,
                "point": list(selected_opt.point),
                "reason": f"confirm schedule action ({selected_opt.label}, 2nd tap)",
            }
            return result
        # If tap 1 already picked a schedule tile on this same week, stabilize the 2nd confirmation
        # tap against minor stat OCR flicker or tile-label occlusion between tap 1 and tap 2.
        if (
            state is not None
            and st.last_week_pick is not None
            and st.last_week_pick.get("week") == st.week
        ):
            prev_kind = st.last_week_pick.get("kind")
            prev_stat = st.last_week_pick.get("stat")
            prev_label = _clean(str(st.last_week_pick.get("label") or ""))
            matched_opt = next(
                (
                    o
                    for o in ws.options
                    if o.kind == prev_kind
                    and (
                        (prev_stat is not None and o.stat == prev_stat)
                        or (prev_stat is None and prev_label and _clean(o.label) == prev_label)
                        or (prev_stat is None and not prev_label)
                    )
                ),
                None,
            )
            if matched_opt is not None:
                st.last_week_pick = None
                st.note_rest(matched_opt.kind)
                result["recommendation"] = {
                    "kind": "confirm_selected",
                    "stat": matched_opt.stat,
                    "label": matched_opt.label,
                    "reason": f"confirm previously selected schedule tile ({matched_opt.label})",
                    "action": matched_opt.to_pick_dict(),
                }
                result["planned_tap"] = {
                    "label": matched_opt.label,
                    "point": list(matched_opt.point),
                    "reason": f"confirm schedule action ({matched_opt.label}, 2nd tap)",
                }
                return result
            confirm_el, partial_badge, has_tooltip = _week_pick_selection_evidence(v, ws, st.last_week_pick)
            if confirm_el is not None:
                st.last_week_pick = None
                st.note_rest(prev_kind)
                result["recommendation"] = {
                    "kind": "confirm_selected",
                    "stat": prev_stat,
                    "label": prev_label or prev_kind,
                    "reason": f"confirm occluded selected schedule tile ({prev_label or prev_kind})",
                }
                result["planned_tap"] = {
                    "label": confirm_el.text,
                    "point": list(confirm_el.centre),
                    "reason": f"confirm schedule action ({prev_label or prev_kind}, 2nd tap)",
                }
                return result
            waits = int(st.last_week_pick.get("waits") or 0)
            if partial_badge is not None and waits < 3:
                st.last_week_pick["waits"] = waits + 1
                result["recommendation"] = {
                    "kind": "locate_selected",
                    "stat": prev_stat,
                    "label": prev_label or prev_kind,
                    "reason": f"locate tile above SELECT ({prev_label or prev_kind})",
                }
                return result
            if waits < 3:
                st.last_week_pick["waits"] = waits + 1
                result["recommendation"] = {
                    "kind": "wait_week_confirm",
                    "stat": prev_stat,
                    "label": prev_label or prev_kind,
                    "waits": waits + 1,
                    "reason": (
                        "selected schedule tile label occluded; waiting for confirmation anchor"
                        if has_tooltip
                        else "waiting for previous week_schedule selection confirmation"
                    ),
                }
                return result
            st.last_week_pick = None
        pick_opts = ws.to_pick_options()
        if pick_opts:
            rec = None
            if st.terminal_version and kinds <= _TERMINAL_WEEK_KINDS:
                from gk.agent import terminal
                options = [o.to_pick_dict() for o in ws.options if o.el.state not in ("dim", "disabled")
                           and (o.kind != "rest" or st.rests_left() > 0)]
                if (
                    any(o["kind"] == "rest" for o in options)
                    and any(o["kind"] in ("consult", "special_guidance") for o in options)
                    and final_visit.is_noop_pre_exam_rest(
                        st,
                        week=ws.week if ws.week is not None else st.week,
                        stamina=ws.stamina if ws.stamina is not None else st.stamina,
                        max_stamina=ws.max_stamina if ws.max_stamina is not None else st.max_stamina,
                    )
                ):
                    options = [o for o in options if o["kind"] != "rest"]
                if growth.incomplete_schedule_hud(v, st, ws):
                    st._week_hud_incomplete_streak += 1
                    fallback = _week_hud_fallback_info(st, ws, options, v=v)
                    if fallback is None:
                        result["recommendation"] = {"kind": "wait_activity", "reason": "incomplete week_schedule HUD"}
                        return result
                    if fallback["mode"] == "tracked_stamina":
                        ws.stamina = st.stamina
                        ws.max_stamina = st.max_stamina
                        result["parsed"]["stamina"] = st.stamina
                        result["parsed"]["max_stamina"] = st.max_stamina
                    log.warning(
                        "week_schedule HUD incomplete after %d retries "
                        "(mode=%s, week=%s->%d, stamina=%s/%s, missing_stats=%s); falling back to tracked HUD state (stats=%s)",
                        fallback["retries"],
                        fallback["mode"],
                        ws.week,
                        st.week,
                        ws.stamina,
                        ws.max_stamina,
                        ",".join(fallback["missing_stats"]) or "none",
                        st.stats,
                    )
                    result["parsed"]["hud_fallback"] = fallback
                    st._week_hud_incomplete_streak = 0
                else:
                    st._week_hud_incomplete_streak = 0
                try:
                    if len(options) == 1:
                        sole = options[0]
                        sole_choice = terminal._activity_choice(sole)
                        sole_score = produce_pick.WeekActionScore(
                            sole,
                            sole["kind"],
                            sole.get("stat"),
                            bool(sole.get("sp", False)),
                            0.0,
                            "sole legal schedule action (skipped terminal MC)",
                        )
                        rec = produce_pick.WeekRecommendation(
                            sole,
                            sole_score.kind,
                            sole_score.stat,
                            sole_score.score,
                            sole_score.reason,
                            (sole_score,),
                        )
                        result["parsed"]["terminal"] = {
                            "skipped": True,
                            "reason": "sole_legal_option",
                            "choices": [sole_choice],
                            "best_index": 0,
                            "ranked": [{"index": 0, "mean_grade": 0.0, "seeds_evaluated": 0}],
                        }
                    else:
                        rec, result["parsed"]["terminal"] = terminal.activity(st, options, deals)
                except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                    result["recommendation"] = {"kind": "wait_activity", "reason": str(exc)}
                    return result
            if rec is None:
                rec = produce_pick.recommend_week_action(
                    ws.to_status_dict(st),
                    pick_opts,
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
                lbl = str(rec.action.get("label") or rec.kind)
                pt = list(rec.action["point"])
                if state is not None:
                    box = rec.action.get("box")
                    st.last_week_pick = {
                        "week": st.week,
                        "kind": rec.kind,
                        "stat": rec.stat,
                        "label": lbl,
                        "point": pt,
                        **({"box": list(box)} if isinstance(box, (list, tuple)) and len(box) == 4 else {}),
                        "waits": 0,
                    }
                result["planned_tap"] = {
                    "label": lbl,
                    "point": pt,
                    "reason": rec.reason,
                }
        return result

    if info.kind == "card_pick":
        if (not v.dialog
                and any(
                    ("スキルカード獲得時" in (t + t) or ("スキルカード獲得" in (t + t) and "上昇" in t))
                    for e in v.elements if (t := norm(e.text))
                )
                and any(norm(e.text) == "受け取る" and e.state == "dim" for e in v.all("button"))):
            if overlay_res := _card_pick_drink_overlay_result(
                v, st, parse_card_offers(v), result, mutate_state=state is not None
            ):
                return overlay_res
            result.update(screen="popup_reward", recommendation={"action": "wait_reward_transition"})
            return result
        if "reroll_confirm" in info.cues:
            # An intervening scene, duplicate/stale frame or resumed session cannot authorize
            # confirming a reroll (`再抽選する`), so safely cancel back to the card offers.
            if not pending_reroll or not 0 < v.ts - pending_reroll[0] <= 15:
                cancel_controls = [
                    e for e in v.elements
                    if e.kind == "button"
                    and e.state not in ("dim", "disabled")
                    and _clean(e.text) in _REROLL_CANCEL_LABELS
                ]
                if len(cancel_controls) == 1:
                    el = cancel_controls[0]
                    result["recommendation"] = {"action": "cancel_reroll", "reason": "no fresh reroll request"}
                    result["planned_tap"] = {
                        "label": el.text,
                        "point": list(el.centre),
                        "reason": "cancel stale skill card reroll modal (no fresh reroll request)",
                    }
                    return result
                result["recommendation"] = {"action": "wait_reroll", "reason": "no fresh reroll request"}
                return result
            count = pending_reroll[1]
            allowed = (count is not None and count > 0 and offer_reroll_enabled()
                       and card_reroll_allowed(v, prior_count=count)[0])
            labels = ("再抽選する",) if allowed else _REROLL_CANCEL_LABELS
            controls = [e for e in v.elements if e.kind == "button" and e.state != "dim" and _clean(e.text) in labels]
            result["recommendation"] = {"action": "confirm_reroll" if allowed else "cancel_reroll",
                                        "prior_count": count}
            if len(controls) == 1:
                el = controls[0]
                result["planned_tap"] = {
                    "label": el.text,
                    "point": list(el.centre),
                    "reason": "confirm verified skill card reroll" if allowed else "cancel unverified reroll",
                    **({"card_reroll": True, "prior_count": count} if allowed else {}),
                }
            return result
        cp = parse_card_offers(v)
        result["parsed"] = cp.to_dict()
        # Hold briefly for the `スキルカード再抽選確認` modal when a stale pre-modal `card_pick`
        # frame arrives right after tapping `再抽選` with unchanged `rerolls_left`.
        if (
            pending_reroll is not None
            and 0 < v.ts - pending_reroll[0] <= 2.5
            and pending_reroll[1] is not None
            and cp.rerolls_left == pending_reroll[1]
        ):
            st.pending_reroll = pending_reroll
            result["recommendation"] = {"action": "wait_reroll", "reason": "awaiting reroll confirm modal"}
            return result
        if reveal_res := _confirmed_card_reveal_result(v, st, result, cp):
            return reveal_res
        if legend := legend_reward.card_grid(v, st, cp, result, deals):
            return legend
        if cp.confirm_el and _clean(cp.confirm_el.text) == "受け取る":
            from gk.agent import shop_target
            cp.candidates = shop_target.with_badges(v, cp.candidates)
            result["parsed"] = cp.to_dict()
            # A just-earned card can cover the old offers while the disabled
            # receive button is still visible. Never rank this receipt as a new offer.
            tiles = [e for e in v.all("tile") if e.tile_class == "card"]
            if cp.confirm_el.state == "dim" and len(tiles) == 1 and not v.dialog:
                tile = tiles[0]
                tile_base = resolve.card_key(tile.text).removesuffix("+")
                unnamed_reveal = (
                    not tile_base
                    and not any("選んでください" in _clean(e.text) for e in v.elements)
                    and tile.box[1] + tile.box[3] < cp.confirm_el.box[1]
                    and tile.box[2] >= cp.confirm_el.box[2] * 0.65
                    and abs(tile.centre[0] - cp.confirm_el.centre[0]) <= tile.box[2] / 3
                )
                seen = [
                    e for e in v.elements
                    if e.kind in ("text", "button") and e.state != "dim"
                    and (n := resolve.rules_canonical("card", e.text))
                    and legend_reward.is_receipt(st, n)
                    and (
                        (tile_base and n.removesuffix("+") == tile_base)
                        or (
                            unnamed_reveal
                            and tile.centre[1] < e.centre[1] < cp.confirm_el.box[1]
                            and abs(e.centre[0] - tile.centre[0]) <= tile.box[2] / 2
                            and {c.name.removesuffix("+") for c in cp.candidates} <= {n.removesuffix("+")}
                        )
                    )
                ]
                if len(seen) == 2 and resolve.card_key(seen[0].text) == resolve.card_key(seen[1].text):
                    seen = [min(seen, key=lambda e: e.centre[1])]
                if len(seen) == 1:
                    result.update(screen="popup_reward",
                                  recommendation={"action": "dismiss_popup", "receipt_only": True,
                                                  "acquired_card": resolve.card_key(seen[0].text)},
                                  planned_tap={"label": seen[0].text, "point": list(seen[0].centre),
                                               "reason": "advance matching earned card receipt"})
                    return result
            if overlay_res := _card_pick_drink_overlay_result(v, st, cp, result, mutate_state=state is not None):
                return overlay_res
        cand_names = [c.name for c in cp.candidates]
        if linger_res := _confirmed_card_linger_result(v, st, cp, result):
            return linger_res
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
            from gk.agent import terminal
            if reconciled := terminal.reconcile_offered_unique_cards(st, cand_names):
                result["parsed"]["reconciled_unique_cards"] = reconciled
            if st.terminal_version:
                left = offer_rerolls_left(st, cp) if offer_reroll_enabled() else 0
                redraw = left > 0 and st.offer_rerolls_page < 1 and card_reroll_allowed(v)[0]
                try:
                    ranked, audit = terminal.rewards(st, cand_names, deals, "card", cp.skip_el is not None, redraw)
                except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                    result["recommendation"] = {"action": "wait_card", "reason": str(exc)}
                    return result
                result["parsed"]["terminal"] = audit
                offer_decision = None
                if audit["choices"][audit["best_index"]]["kind"] == "reroll":
                    offer_decision = dict(action="reroll", reason="highest mean final evaluation", rerolls_left=left)
            else:
                ranked, offer_decision = _card_offer_decision(st, cp, cand_names, deals, v)
            if offer_decision is not None and offer_decision["action"] == "reroll" and cp.reroll_el is not None:
                result["recommendation"] = {
                    "pick": None,
                    "action": "reroll_offer",
                    "reroll": _offer_decision_summary(offer_decision),
                    "ranked": [_pick_eval_dict(ev) for ev in ranked],
                }
                result["planned_tap"] = {
                    "label": cp.reroll_el.text,
                    "point": list(cp.reroll_el.centre),
                    "reason": f"reroll skill card offers ({offer_decision['reason']})",
                    "card_reroll": True,
                }
                return result
            best = ranked[0]
            result["recommendation"] = {
                "pick": best.candidate,
                "delta_vs_base": round(best.delta_vs_base, 2),
                "mean_score": round(best.mean_score, 2),
                "win_rate_vs_base": round(best.win_rate_vs_base, 4),
                "ranked": [_pick_eval_dict(ev) for ev in ranked],
            }
            if offer_decision is not None:
                result["recommendation"]["reroll"] = _offer_decision_summary(offer_decision)
            if best.candidate is None and cp.skip_el is not None:
                result["recommendation"]["action"] = "skip_card"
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
                        if cp.confirm_el is not None:
                            result["recommendation"]["action"] = "select_card"
                        result["planned_tap"] = {
                            "label": chosen.el.text,
                            "point": list(chosen.point),
                            "reason": f"pick card {chosen.name} (delta={best.delta_vs_base:+.1f})",
                        }
        elif cp.skip_el is None and _is_support_passive_toast(v):
            result["recommendation"] = {
                "action": "wait_reward_transition",
                "reason": "support passive trigger toast",
            }
        elif confirm_is_acquire and cp.confirm_el is not None:
            result["recommendation"] = {"pick": None, "action": "wait_reward_tiles",
                                        "reason": "no verified skill card tile"}
        return result

    if info.kind == "drink_pick":
        if receipt := _lesson_drink_receipt(v, st):
            title, name = receipt
            result.update(screen="popup_reward", recommendation={"action": "dismiss_popup", "drink": name},
                          planned_tap={"label": title.text, "point": list(title.centre),
                                       "reason": f"advance observed lesson drink {name}"})
            return result
        from gk.agent import supply
        if supply.drink_transition(v, st, result):
            return result
        dp = parse_drink_offers(v)
        if dp.is_overflow:
            _bind_overflow_rows(v, dp, frame=training_frame)
            if _overflow_plan(dp, st, deals, result) is not None:
                return result
            selected_rows = [row for row in dp.overflow_rows if row.selected]
            unselected_rows = [row for row in dp.overflow_rows if not row.selected]
            can_confirm = (
                dp.confirm_el is not None
                and dp.confirm_el.state != "dim"
                and (dp.remaining_select is None or dp.remaining_select == 0)
            )
            if can_confirm and len(selected_rows) == produce_pick.DEFAULT_MAX_DRINK_SLOTS:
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
                best_row = max(unselected_rows, key=lambda r: (
                    _score_overflow_row_text(r.text), r.section == "held", -r.index))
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
            result["recommendation"] = {"action": "wait_drink", "reason": "incomplete overflow selection"}
            return result
        result["parsed"] = dp.to_dict()
        if dp.replace_els and not dp.is_pitem:
            # A direct swap needs the chosen held name aligned with exactly one control.
            pending = st.pending_drink_replace or {}
            result["recommendation"] = {"action": "wait_drink", "reason": "unverified replacement control"}
            if not _matches_replacement(st, dp.selected_name):
                return result
            buttons = [b for b in dp.replace_els if b.state not in ("dim", "disabled")
                       and any(e.kind in ("text", "tile") and e.box[0] + e.box[2] <= b.box[0]
                               and b.box[1] <= e.centre[1] <= b.box[1] + b.box[3]
                               and resolve.rules_canonical("drink", e.text) == pending["replaced"]
                               for e in v.elements)]
            if len(buttons) == 1:
                button = buttons[0]
                result["recommendation"] = dict(action="replace_drink", pick=pending["pick"],
                                                resulting_drinks=pending["resulting_drinks"])
                result["planned_tap"] = dict(label=button.text, point=list(button.centre),
                                             reason="replace verified held P-drink")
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
                dp.confirm_el.state not in ("dim", "disabled")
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
                last = (st.history[-1].get("recommendation") or {}) if st.history else {}
                if (last.get("action") == "select_pitem_slot"
                        and resolve.rules_canonical("item", picked_name or "") != last.get("pick")):
                    result["recommendation"] = {"action": "wait_pitem_identity"}
                    return result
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
            pending = st.pending_drink_replace
            if pending and not _matches_replacement(st, dp.selected_name):
                result["recommendation"] = {"action": "wait_drink", "reason": "changed replacement preview"}
                return result
            result["recommendation"] = dict(pick=picked_name, action="confirm_drink", **_replacement(pending or {}))
            if picked_name and len(st.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                result["recommendation"]["resulting_drinks"] = [*st.drinks, picked_name]
            result["planned_tap"] = {
                "label": dp.confirm_el.text,
                "point": list(dp.confirm_el.centre),
                "reason": f"confirm selected P-drink ({picked_name or 'selected'})",
            }
            return result
        # On 2-step `受け取るPドリンク` pickers when all 3 P-drink slots are full, selecting a
        # drink leaves `受け取る` disabled (`dim`) with a red `Pドリンク所持上限` warning pill
        # beneath it. Tapping drink tiles cannot enable `受け取る`; decline via the
        # 2-step `受け取らない` checkbox -> primary `受け取らない` confirm flow instead.
        if dp.receive_blocked_by_cap:
            if dp.skip_el is not None and dp.skip_el in v.elements and dp.skip_el.state not in ("dim", "disabled"):
                is_confirm_skip = dp.skip_el.state == "primary"
                skip_label = dp.skip_el.text
                skip_point = list(dp.skip_el.centre)
            else:
                result["recommendation"] = {"action": "wait_drink", "reason": "missing decline control"}
                return result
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
            if st.terminal_version:
                from gk.agent import terminal
                try:
                    ranked, audit = terminal.rewards(st, cand_names, deals, "drink", dp.skip_el is not None)
                except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                    result["recommendation"] = {"action": "wait_drink", "reason": str(exc)}
                    return result
                result["parsed"]["terminal"] = audit
            else:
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
                is_confirm_skip = dp.skip_el.state == "primary"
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
            # Compare actual detected item tiles and retain the exact label for the guard.
            # If every conditional bonus is inactive, the observed order breaks ties.
            result["recommendation"] = {"action": "wait_reward_tiles"}
            if dp.is_pitem and not v.dialog:
                tiles = [(e, resolve.rules_canonical("item", e.text)) for e in v.all("tile")
                         if e.tile_class == "item" and e.state != "dim"]
                if (len(tiles) == dp.slot_count and all(n for _, n in tiles)
                        and len({n for _, n in tiles}) == len(tiles)):
                    offers = sorted(tiles, key=lambda pair: pair[0].centre[0])
                    if st.terminal_version:
                        from gk.agent import terminal
                        try:
                            ranked, result["parsed"]["terminal"] = terminal.rewards(
                                st, [name for _, name in offers], deals, "item", False)
                        except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                            result["recommendation"] = {"action": "wait_reward_tiles", "reason": str(exc)}
                            return result
                        rows = [_pick_eval_dict(row) for row in ranked]
                    else:
                        cfg = st.to_state_cfg(lesson_week=st.total_weeks)
                        rows = [{"candidate": name, "mean_score": round(produce_pick.eval_deck(
                            dict(cfg, items=[*cfg["items"], name]), deals=deals, workers=1)["mean"], 2)}
                                for _, name in offers]
                        rows.sort(key=lambda row: row["mean_score"], reverse=True)
                    top = rows[0]
                    tile = next(e for e, n in offers if n == top["candidate"])
                    if not st.terminal_version:
                        for row in rows:
                            row["delta_vs_base"] = row["mean_score"] - rows[-1]["mean_score"]
                    result["recommendation"] = {**top, "pick": top["candidate"], "action": "select_pitem_slot",
                                                  "ranked": rows}
                    result["planned_tap"] = {"label": tile.text, "point": list(tile.centre),
                                             "reason": "select detected P-item " + top["candidate"]}
        elif dp.skip_el is not None and dp.skip_el.state == "primary":
            result["recommendation"] = {"action": "wait_reward_tiles", "reason": "missing named drink targets"}
        elif dp.skip_el is None and dp.confirm_el is None:
            # Defense-in-depth: if a centered `Pドリンク獲得` / `Pアイテム獲得` splash banner
            # ever reaches `drink_pick` with no candidates, no `受け取る`, and no `受け取らない`,
            # tap the banner itself to open/advance the reward.
            banner_el = next(
                (
                    e
                    for e in v.elements
                    if e.kind in ("text", "button", "icon", "tile")
                    and e.state != "dim"
                    and 0.25 <= e.centre[1] <= 0.80
                    and any(m in _clean(e.text) for m in ("Pドリンク獲得", "Pアイテム獲得"))
                    and "獲得時" not in _clean(e.text)
                    and "受け取らない" not in _clean(e.text)
                ),
                None,
            )
            if banner_el is not None:
                lbl = banner_el.text.strip() or "Pドリンク獲得"
                result["recommendation"] = {"pick": None, "action": "open_drink_banner"}
                result["planned_tap"] = {
                    "label": lbl,
                    "point": list(banner_el.centre),
                    "reason": f"open {lbl} reward banner",
                }
        return result

    if info.kind == "consult":
        cs = parse_consult_screen(
            v,
            upgrade_count=st.consult_upgrade_count,
            delete_count=st.consult_delete_count,
        )
        prior_p_points = st.p_points
        if cs.p_points is not None:
            if cs.is_tokubetsu_shido and cs.p_points != st.p_points:
                from gk.agent import training_debit
                if (
                    training_debit.last_training_action(st)
                    and not _recovered_truncated_training_ppoints(st, cs.p_points)
                ):
                    return _training_wait(result, "training balance conflicts with the latest transaction")
                if _is_ppoints_truncation(st.p_points, cs.p_points):
                    return _training_wait(result, "suspect truncated training P-point reading")
            st.p_points = cs.p_points
        if (cs.is_tokubetsu_shido or cs.is_custom_picker or cs.is_customize_confirm or pending_training
                or any("カスタマイズ" in e.text for e in v.elements) and cs.is_exit_confirm):
            result["parsed"] = cs.to_dict()
            try:
                return _plan_tokubetsu_shido(v, cs, st, result, deals=deals, frame=training_frame,
                                             pending=pending_training)
            except (ValueError, TypeError, KeyError, IndexError, RuntimeError, OSError, AttributeError, ImportError) as exc:
                return _training_wait(result, f"unverified training decision: {exc}")
        if st.restored_shop and not cs.is_exchange_confirm and not cs.is_exit_confirm:
            from gk.agent.shop_resume import price_restored_offers

            if not price_restored_offers(st.restored_shop, v, cs):
                result["recommendation"] = {"action": "wait_shop", "reason": "unverified shop stock"}
                return result
        result["parsed"] = cs.to_dict()

        # Training confirmations require the one-use evidence checked above.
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
            if (st.terminal_version or st.restored_shop or st.campaign_origin or st.campaign_parent) and (
                                     not st.consult_pending_confirm or not pending.get("target")
                                     or not pending.get("price") or pending["price"] > st.p_points
                                     or (cs.selected_name and _clean(cs.selected_name) != _clean(pending["target"]))):
                result["recommendation"] = {"action": "wait_shop", "reason": "unverified shop confirmation"}
                return result
            item_kind = pending.get("item_kind") or pending.get("kind")
            result["recommendation"] = {
                "best": {
                    **_replacement(pending),
                    "kind": "confirm_exchange",
                    "item_kind": item_kind,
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

        if (st.consult_pending_confirm and not cs.is_exchange_confirm and not cs.is_exit_confirm
                and not cs.is_custom_picker and not cs.is_customize_confirm):
            pending_ts = float(st.consult_pending_confirm.get("ts") or 0.0)
            if pending_ts > 0 and float(v.ts) - pending_ts <= 6.0 and cs.p_points in (None, prior_p_points):
                st.p_points = prior_p_points
                result["recommendation"] = {
                    "action": "wait_shop_transition",
                    "reason": "awaiting 相談 confirmation modal",
                }
                return result
            if pending_ts > 0 and float(v.ts) - pending_ts > 6.0:
                st.consult_pending_confirm = None

        if (consult_res := _consult_purchase_receipt_result(v, st, result, cs)) is not None:
            return consult_res
        if "card_receipt" in info.cues:
            result["recommendation"] = {
                "action": "wait_shop",
                "reason": "unverified 相談 card receipt overlay",
            }
            return result
        last = next((e for e in reversed([*st.prior_history, *st.history]) if e.get("planned_tap")), None)
        last_rec = (last.get("recommendation") or {}) if last is not None else {}
        last_best = (last_rec.get("best") or {}) if last is not None else {}
        recent_same_week_tap = bool(
            last is not None
            and last.get("week") == st.week
            and last.get("ts")
            and 0.0 <= float(v.ts) - float(last["ts"]) <= 6.0
        )
        is_paid_exchange = bool(
            recent_same_week_tap
            and last.get("screen") == "consult"
            and last_best.get("kind") == "confirm_exchange"
            and last_best.get("price")
        )
        is_paid_card_action = bool(
            recent_same_week_tap
            and (
                (last.get("screen") == "upgrade_pick" and last_rec.get("action") == "pay_upgrade")
                or (
                    last.get("screen") in ("delete_pick", "setup_modal")
                    and (
                        last_rec.get("action") == "confirm_delete_payment"
                        or (
                            last.get("screen") == "setup_modal"
                            and last_rec.get("modal") == "スキルカード削除確認"
                            and last_rec.get("delete_cost")
                        )
                    )
                )
            )
        )
        is_recent_paid_debit = is_paid_exchange or is_paid_card_action
        is_recent_consult_receipt_dismiss = bool(
            last is not None
            and last.get("week") == st.week
            and last.get("ts")
            and 0.0 <= float(v.ts) - float(last["ts"]) <= 8.0
            and _is_consult_receipt_dismiss_tap(last)
        )
        if (is_recent_paid_debit
                and cs.p_points is not None and prior_p_points is not None and cs.p_points > prior_p_points):
            st.p_points = prior_p_points
            result["recommendation"] = {
                "action": "wait_shop_transition",
                "reason": (
                    "awaiting 相談 purchase reveal"
                    if is_paid_exchange
                    else "awaiting 相談 post-payment overlay"
                ),
            }
            return result
        if (
            not cs.is_exchange_confirm
            and not cs.is_exit_confirm
            and not cs.is_custom_picker
            and not cs.is_customize_confirm
            and (drink_reveal := _standalone_drink_reveal(v, allow_dim_consult=True))
        ):
            title, name = drink_reveal
            if state is not None and name not in st.drinks and len(st.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                st.drinks.append(name)
            result.update(
                screen="popup_reward",
                parsed={"drink": name},
                recommendation={"action": "dismiss_popup", "drink": name},
                planned_tap={
                    "label": title.text,
                    "point": list(title.centre),
                    "reason": f"dismiss 相談 bonus P-drink reveal ({name})",
                },
            )
            return result
        exit_btn = _consult_exit_button(v)
        if (not cs.is_exchange_confirm and not cs.is_exit_confirm and not cs.is_custom_picker
                and not cs.is_customize_confirm and (
                    exit_btn is None
                    or (exit_btn.state == "dim" and (
                        st.terminal_version or st.campaign_origin or st.campaign_parent
                        or not any(
                            e.state == "secondary" and abs(e.centre[1] - exit_btn.centre[1]) <= exit_btn.box[3]
                            for e in v.all("button")
                        )
                    ))
                )):
            if (is_recent_paid_debit
                    and prior_p_points is not None and cs.p_points is not None and cs.p_points > prior_p_points):
                st.p_points = prior_p_points
                result["recommendation"] = {
                    "action": "wait_shop_transition",
                    "reason": "awaiting 相談 post-payment overlay",
                }
                return result
            if is_recent_consult_receipt_dismiss:
                result["recommendation"] = {
                    "action": "wait_shop_transition",
                    "reason": "awaiting 相談 post-receipt transition",
                }
                return result
            result["recommendation"] = {"action": "wait_shop", "reason": "awaiting 相談 overlay or transition"}
            return result
        if (last is not None and last.get("screen") == "consult" and last.get("week") == st.week
                and last_best.get("kind") in ("upgrade", "delete", "exit") and last.get("ts")
                and 0.0 <= float(v.ts) - float(last["ts"]) <= 2.5
                and not cs.is_exit_confirm and not cs.is_exchange_confirm
                and not cs.is_custom_picker and not cs.is_customize_confirm):
            result["recommendation"] = {
                "action": "wait_shop_transition",
                "reason": f"awaiting 相談 {last_best['kind']} transition",
            }
            return result

        # 2. If we previously tapped a shop tile to select it, and `交換する` is STILL not primary,
        #    wait briefly (1-2 frames) for the detail panel / `交換する` button transition before
        #    treating that tile as sold out (`交換済`) or unselectable and marking it bought.
        confirm_primary = cs.confirm_el is not None and cs.confirm_el.state == "primary"
        if not confirm_primary and st.consult_selected_target is not None:
            sel = st.consult_selected_target
            sel_waits = int(sel.get("wait_frames") or 0)
            sel_ts = float(sel.get("ts") or 0.0)
            if (sel_ts <= 0.0 and last is not None and last.get("screen") == "consult"
                    and last.get("week") == st.week
                    and last_best.get("kind") in ("buy_card", "buy_drink") and last.get("ts")):
                sel_ts = float(last["ts"])
            within_window = sel_ts <= 0.0 or 0.0 <= float(v.ts) - sel_ts <= 2.5
            if sel_waits < 2 and within_window:
                sel["wait_frames"] = sel_waits + 1
                result["recommendation"] = {
                    "action": "wait_shop_transition",
                    "reason": f"awaiting 相談 {sel.get('kind') or 'selection'} transition",
                }
                return result
            st.mark_consult_slot_bought(sel.get("slot"))
            st.consult_selected_target = None
        if confirm_primary and cs.selected_name and st.consult_bought_slots:
            confirmed_slots = {
                tuple(best["slot"])
                for e in (*st.prior_history, *st.history)
                if e.get("planned_tap") and e.get("week") == st.week
                for best in [(e.get("recommendation") or {}).get("best") or {}]
                if best.get("kind") == "confirm_exchange" and best.get("slot")
            }
            sel_card_key = resolve.card_key(cs.selected_name)
            sel_drink_key = resolve.canonical("drink", cs.selected_name, plan=st.resolve_plan())
            live_selected_slots = {
                tuple(_slot_key(c.point))
                for c in cs.cards
                if c.el.state not in ("dim", "disabled")
                and resolve.card_key(c.name) == sel_card_key
            } | {
                tuple(_slot_key(d.point))
                for d in cs.drinks
                if d.el.state not in ("dim", "disabled")
                and resolve.canonical("drink", d.name, plan=st.resolve_plan()) == sel_drink_key
            }
            unmark = live_selected_slots - confirmed_slots
            if unmark:
                st.consult_bought_slots = [s for s in st.consult_bought_slots if tuple(s) not in unmark]

        budget = st.p_points
        bought_set = {tuple(s) for s in st.consult_bought_slots}
        drinks_full = len(st.drinks) >= produce_pick.DEFAULT_MAX_DRINK_SLOTS or any(
            "Pドリンク所持上限" in _clean(e.text) for e in v.elements
        )
        avail_drinks = [] if drinks_full else [d for d in cs.drinks if tuple(_slot_key(d.point)) not in bought_set]
        from gk.agent import shop_target
        avail_cards = shop_target.with_badges(v, [c for c in cs.cards if tuple(_slot_key(c.point)) not in bought_set])
        reviewed = None
        if confirm_primary and st.consult_selected_target and (st.terminal_version or st.campaign_origin or st.campaign_parent):
            pending = st.consult_selected_target
            stock = pending.get("review_stock")
            upgraded = cs.selected_name == (pending.get("target") or "") + "+"
            if stock or (upgraded and pending.get("terminal") and training_frame is not None):
                try:
                    reviewed = shop_target.selected_stock(v, training_frame, st, st.consult_selected_target)
                except ValueError as exc:
                    result["recommendation"] = {"action":"wait_shop","reason":str(exc)}
                    return result
                if stock and [(c.name,c.price,_slot_key(c.point)) for c in reviewed] != stock:
                    result["recommendation"] = {"action":"wait_shop","reason":"changed stock"}
                    return result
            if not stock:
                reviewed = shop_target.review_upgrade(v, st, cs.selected_name, reviewed or avail_cards,
                                                       _slot_key, cs.confirm_el)
            if reviewed:
                avail_cards = [c for c in reviewed if tuple(_slot_key(c.point)) not in bought_set]
        if st.terminal_version:
            from gk.agent import terminal
            actions_ranked, forecast, original_options = [], None, []
            if not confirm_primary or reviewed or st.consult_selected_target is None:
                try:
                    actions_ranked, forecast, original_options = terminal.shop(
                        st, cs, avail_cards, avail_drinks, deals, _slot_key)
                except (ValueError, RuntimeError, TypeError, KeyError, OSError, AttributeError, ImportError) as exc:
                    result["recommendation"] = {"action": "wait_shop", "reason": f"campaign forecast unavailable: {exc}"}
                    return result
            elif not st.consult_selected_target.get("terminal"):
                result["recommendation"] = {"action": "wait_shop", "reason": "missing campaign comparison"}
                return result
        else:
            dlr = []
            actions_ranked: list[dict[str, Any]] = []
            option_details: dict[str, dict[str, Any]] = {}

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
                    option_details["buy_drink"] = produce_pick.forecast_fields(top_d)
                    actions_ranked.append({
                        **(_replacement(_drink_eval_dict(top_d)) if len(st.drinks) == produce_pick.DEFAULT_MAX_DRINK_SLOTS else {}),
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
                    option_details["buy_card"] = produce_pick.forecast_fields(top_c)
                    actions_ranked.append({
                        "kind": "buy_card",
                        "target": cand.name,
                        "delta_vs_base": round(top_c.delta_vs_base, 2),
                        "price": cand.price,
                        "label": cand.el.text,
                        "point": list(cand.point),
                        "slot": _slot_key(cand.point),
                    })

            from gk.agent import terminal as _terminal
            prune_basics = _terminal.prune_exam_excluded_basics(st)
            up_cost = (
                cs.upgrade_cost
                if cs.upgrade_cost is not None
                else (produce_master.consult_cost("upgrade", count=st.consult_upgrade_count) or 100)
            )
            if "upgrade" not in st.consult_skip_actions and cs.upgrade_el is not None and budget >= up_cost:
                skip_up = set(st.consult_skip_targets.get("upgrade") or ())
                up_cands = None
                if prune_basics:
                    card_db = rulelang.card_db()
                    up_cands = [
                        c for c in dict.fromkeys(st.deck)
                        if c not in skip_up and "基本" not in c and not c.endswith("+") and (c + "+") in card_db
                    ]
                ur = (
                    produce_pick.rank_upgrades(st.to_state_cfg(), upgradable=up_cands, deals=deals)
                    if (up_cands is None or up_cands)
                    else []
                )
                top_up = next((x for x in ur if x.candidate is not None and x.candidate not in skip_up), None)
                if top_up is not None and top_up.delta_vs_base > 0:
                    option_details["upgrade"] = produce_pick.forecast_fields(top_up)
                    actions_ranked.append({
                        "kind": "upgrade",
                        "target": top_up.candidate,
                        "delta_vs_base": round(top_up.delta_vs_base, 2),
                        "price": up_cost,
                        "label": cs.upgrade_el.text,
                        "point": list(cs.upgrade_el.centre),
                    })

            del_cost = (
                cs.delete_cost
                if cs.delete_cost is not None
                else (produce_master.consult_cost("delete", count=st.consult_delete_count) or 100)
            )
            # POLICY[DESKTOP-07] Exclude decks at or below six before ranking deletion.
            if "delete" not in st.consult_skip_actions and cs.delete_el is not None and budget >= del_cost and len(st.deck) > 6:
                skip_del = set(st.consult_skip_targets.get("delete") or ())
                del_cands = None
                if prune_basics:
                    card_db = rulelang.card_db()
                    del_cands = [
                        c for c in dict.fromkeys(st.deck)
                        if c not in skip_del
                        and "基本" not in c
                        and (card_db.get(c) or card_db.get(c.removesuffix("+")) or {}).get("type") != "trouble"
                    ]
                dlr = (
                    produce_pick.rank_deletions(st.to_state_cfg(), removable=del_cands, allow_skip=True, deals=deals)
                    if (del_cands is None or del_cands)
                    else []
                )
                top_del = next((x for x in dlr if x.candidate is not None and x.candidate not in skip_del), None)
                if top_del is not None and top_del.delta_vs_base > 0:
                    option_details["delete"] = produce_pick.forecast_fields(top_del)
                    actions_ranked.append({
                        "kind": "delete",
                        "target": top_del.candidate,
                        "delta_vs_base": round(top_del.delta_vs_base, 2),
                        "price": del_cost,
                        "label": cs.delete_el.text,
                        "point": list(cs.delete_el.centre),
                    })

            # POLICY[DESKTOP-07] Immediate shop gains and insertion order decide ties.
            actions_ranked.sort(key=lambda a: a["delta_vs_base"], reverse=True)

            # The shop exposes one best target per action kind. Only decorate copies
            # sent to the console, keeping all pricing and receipt inputs unchanged.
            original_options = [{**a, **option_details[a["kind"]]} for a in actions_ranked]

        # 3. If an item is ALREADY selected (`交換する` is `primary`), tap `交換する` instead of
        #    re-tapping the same card (which would open `スキルカード詳細`!).
        if confirm_primary and cs.confirm_el is not None:
            if reviewed:
                if not st.terminal_version:
                    reranked, audit = shop_target.price(st, actions_ranked, affordable_cards, dlr, deals, _slot_key)
                else:
                    reranked, audit = actions_ranked, forecast
                best = reranked[0] if reranked else {}
                if (best.get("kind") == "buy_card" and best.get("target") == cs.selected_name
                        and best.get("slot") == st.consult_selected_target.get("slot")
                        and best.get("price") == st.consult_selected_target.get("price")
                        and best.get("delta_vs_base", 0) > 0):
                    st.consult_selected_target = dict(best)
                    result["parsed"]["reviewed_upgrade"] = best
                    if audit:
                        result["parsed"]["shop_forecast"] = audit
                elif st.terminal_version and (not best or best.get("kind") != "buy_card"
                                              or best.get("slot") != st.consult_selected_target.get("slot")):
                    if best:
                        if best["kind"] == "buy_card" and st.consult_selected_target.get("review_stock"):
                            best = dict(best, review_stock=st.consult_selected_target["review_stock"])
                        result["planned_tap"] = {"label":best["label"], "point":best["point"],
                                                 "reason":"select higher ranked verified shop option"}
                    elif cs.exit_el and cs.exit_el.state == "secondary" and norm(cs.exit_el.text).lstrip("×X") in ("終了", "相談を終了"):
                        best = {"kind":"exit","reason":"saving points maximizes mean final evaluation"}
                        result["planned_tap"] = {"label":cs.exit_el.text,"point":list(cs.exit_el.centre),
                                                 "reason":"exit after comparing upgraded shop offers"}
                    result["recommendation"] = {"best":best,"shop_forecast":audit,"options":original_options}
                    return result
                else:
                    result["recommendation"] = {"action": "wait_shop", "reason": "upgraded preview did not win review"}
                    return result
            elif st.terminal_version and st.consult_selected_target is None:
                best = actions_ranked[0] if actions_ranked else None
                sel_name = cs.selected_name or ""
                if best and best.get("kind") in ("buy_card", "buy_drink"):
                    is_card = best["kind"] == "buy_card"
                    same_target = bool(
                        sel_name and (
                            resolve.card_key(sel_name) == resolve.card_key(best.get("target") or "")
                            if is_card
                            else resolve.canonical("drink", sel_name, plan=st.resolve_plan())
                            == resolve.canonical("drink", best.get("target") or "", plan=st.resolve_plan())
                        )
                    )
                    if same_target and best.get("price") and best["price"] <= st.p_points:
                        st.consult_selected_target = dict(best)
                    elif (
                        is_card
                        and sel_name
                        and road.name_key(sel_name).rstrip("+") == road.name_key(str(best.get("target") or "")).rstrip("+")
                    ):
                        result["recommendation"] = {"action": "wait_shop", "reason": "unverified exchange preview"}
                        return result
            if st.consult_selected_target is not None or not st.terminal_version:
                if (st.terminal_version or st.restored_shop or st.campaign_origin or st.campaign_parent) and (
                        not st.consult_selected_target or not cs.selected_name
                        or (
                            resolve.card_key(cs.selected_name) != resolve.card_key(st.consult_selected_target.get("target") or "")
                            if st.consult_selected_target.get("kind") != "buy_drink"
                            else resolve.canonical("drink", cs.selected_name, plan=st.resolve_plan())
                            != resolve.canonical("drink", st.consult_selected_target.get("target") or "", plan=st.resolve_plan())
                        )
                        or not st.consult_selected_target.get("price")
                        or st.consult_selected_target["price"] > st.p_points):
                    result["recommendation"] = {"action": "wait_shop", "reason": "unverified exchange preview"}
                    return result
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
                            **_replacement(wanted_selected),
                            "kind": "tap_exchange",
                            "item_kind": wanted_selected.get("kind"),
                            "target": cs.selected_name or wanted_selected.get("target"),
                            "slot": wanted_selected.get("slot"),
                            "price": wanted_selected.get("price"),
                        },
                        "options": original_options,
                    }
                    if st.terminal_version and forecast:
                        result["recommendation"]["shop_forecast"] = forecast
                    result["planned_tap"] = {
                        "label": cs.confirm_el.text,
                        "point": list(cs.confirm_el.centre),
                        "reason": f"tap 交換する for selected {cs.selected_name or wanted_selected.get('target')}",
                    }
                    return result

        if not st.terminal_version:
            actions_ranked, forecast = shop_target.price(st, actions_ranked, affordable_cards, dlr, deals, _slot_key)
        if actions_ranked:
            best_a = actions_ranked[0]
            result["recommendation"] = {"best": best_a, "options": original_options}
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
        if forecast and result.get("recommendation"):
            result["recommendation"]["shop_forecast"] = forecast
            if st.terminal_version and not actions_ranked:
                result["recommendation"]["best"]["reason"] = "saving points maximizes mean final evaluation"
            if forecast.get("plans") and not actions_ranked:
                result["recommendation"]["best"]["reason"] = "holding points minimizes worst forecast shortfall"
        return result

    if info.kind == "upgrade_pick":
        up = parse_upgrade_pick(v)
        result["parsed"] = up.to_dict()
        if "upgrade" in st.consult_skip_actions:
            from gk.agent import shop_cancel
            cancel_el = None if v.dialog else shop_cancel.cancel_button(v)
            if cancel_el is not None:
                _clear_picker_visit_state(st, keep_kind=None)
                result["recommendation"] = {"action": "cancel_upgrade", "upgrade": None}
                result["planned_tap"] = {
                    "label": cancel_el.text,
                    "point": list(cancel_el.centre),
                    "reason": "cancel skipped upgrade picker",
                    "missing_upgrade_target": True,
                }
            else:
                result["recommendation"] = {"action": "wait_upgrade"}
            return result
        if st.consult_upgrade_request:
            from gk.agent import upgrade_receipt
            upgrade_receipt.plan(v, st, up, result)
            return result
        from gk.agent import upgrade_receipt
        is_paid_upgrade = bool(
            upgrade_receipt.debit_prompt(v)
            or upgrade_receipt._preview_prices(v, up.confirm_el)
            or info.danger.in_consult_shop
        )
        joined_up = " ".join(_all_texts(v))
        if "強化できません" in joined_up and st.consult_last_upgrade_slot is not None:
            if st.consult_last_upgrade_slot not in st.consult_unupgradeable_slots:
                st.consult_unupgradeable_slots.append(list(st.consult_last_upgrade_slot))
            st.consult_last_upgrade_slot = None
        db = rulelang.card_db()
        legal_cands, rejected_tiles = _filter_plan_legal_candidates(
            up.candidates, st.resolve_plan(), db, require_known=True,
        )
        if rejected_tiles:
            result["parsed"]["incompatible_tiles"] = sorted(rejected_tiles)
        eval_cfg = _picker_eval_state_cfg(st, legal_cands, filtered=True)
        eval_deck = list(eval_cfg.get("deck") or ())
        eval_deck_set = set(eval_deck)
        just_disproved = _record_picker_disproved_if_mismatched(st, "upgrade_pick", up.selected_name)
        confirm_ready = up.confirm_enabled and "強化できません" not in joined_up
        unup_set = {tuple(s) for s in st.consult_unupgradeable_slots}
        avail_cands = [c for c in legal_cands if tuple(_slot_key(c.point)) not in unup_set]
        lit_cands = [c for c in avail_cands if c.el.state != "dim"]
        pick_cands = lit_cands if lit_cands else avail_cands
        upgradeable = list(dict.fromkeys(
            c.name for c in pick_cands
            if not c.name.endswith("+")
            and f"{c.name}+" in db
            and c.name in eval_deck_set
        ))
        if is_paid_upgrade and (
            confirm_ready
            or upgrade_receipt.debit_prompt(v)
            or not ("強化できません" in joined_up and not upgradeable)
        ):
            result["recommendation"] = {"action": "wait_upgrade", "reason": "unreceipted paid upgrade_pick"}
            return result
        if confirm_ready and up.confirm_el is not None and not just_disproved:
            _clear_picker_visit_state(st, keep_kind=None)
            picked_name = up.selected_name or (up.candidates[0].name if up.candidates else None)
            result["recommendation"] = {"action": "confirm_upgrade", "upgrade": picked_name}
            result["planned_tap"] = {
                "label": up.confirm_el.text,
                "point": list(up.confirm_el.centre),
                "reason": f"confirm skill card upgrade ({up.confirm_el.text})",
            }
            return result
        if upgradeable:
            if st.terminal_version:
                from copy import copy as _copy
                from gk.agent import terminal
                eval_state = _copy(st)
                eval_state.deck = eval_deck
                try:
                    ranked, result["parsed"]["terminal"] = terminal.deck_actions(
                        eval_state, [(n, n, dict(kind="upgrade")) for n in upgradeable], deals, False)
                except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                    result["recommendation"] = {"action": "wait_upgrade", "reason": str(exc)}
                    return result
            else:
                ranked = produce_pick.rank_upgrades(eval_cfg, upgradeable, deals=deals)
            best = ranked[0]
            matching_tiles = [c for c in pick_cands if c.name == best.candidate]
            chosen = next(
                (
                    c for c in matching_tiles
                    if not _is_picker_tile_disproved(st, "upgrade_pick", best.candidate, c.point)
                ),
                None,
            )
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
            elif matching_tiles:
                st.picker_last_tap = None
                result["recommendation"] = {
                    "action": "wait_upgrade",
                    "upgrade": best.candidate,
                    "reason": f"all candidate tiles disproved for {best.candidate}",
                }
                result["planned_tap"] = None
        elif (cancel_el := up.skip_el) is not None:
            st.consult_skip_actions.add("upgrade")
            _clear_picker_visit_state(st, keep_kind=None)
            result["recommendation"] = {"action": "cancel_upgrade", "upgrade": None}
            result["planned_tap"] = {
                "label": cancel_el.text,
                "point": list(cancel_el.centre),
                "reason": "cancel upgrade picker (no upgradeable card left)",
            }
        elif not up.candidates and _is_support_passive_toast(v):
            result["recommendation"] = {
                "action": "wait_reward_transition",
                "reason": "support passive trigger toast",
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
        if ev.choices:
            _review_event(v, ev, st, result, deals=deals)
        elif ev.skip_el is not None:
            result["recommendation"] = {"action": "skip"}
            result["planned_tap"] = {"label": ev.skip_el.text, "point": list(ev.skip_el.centre), "reason": "skip dialogue"}
        elif ev.fast_forward_el is not None:
            result["recommendation"] = {"action": "fast_forward"}
            result["planned_tap"] = {"label": ev.fast_forward_el.text, "point": list(ev.fast_forward_el.centre), "reason": "fast-forward dialogue"}
        elif ev.advance_el is not None:
            result["recommendation"] = {"action": "advance"}
            result["planned_tap"] = {"label": ev.advance_el.text, "point": list(ev.advance_el.centre), "reason": "advance event"}
        else:
            bottom_ctrl = next(
                (
                    e for e in v.elements
                    if e.centre[1] >= 0.88
                    and any(tok in _clean(e.text).upper() for tok in ("AUTO", "オート", "ログ"))
                ),
                None,
            )
            if bottom_ctrl is not None:
                result["recommendation"] = {"action": "skip"}
                result["planned_tap"] = {
                    "label": "SKIP",
                    "point": [0.30, round(bottom_ctrl.centre[1], 4)],
                    "reason": "skip dialogue (bottom bar fallback)",
                }
        return result

    if info.kind == "popup_reward":
        if "victory_live_start" in info.cues:
            tap_start_el = _find_tap_to_start_el(v)
            if tap_start_el is not None:
                result["recommendation"] = {
                    "action": "start_victory_live",
                    "cues": list(info.cues),
                }
                result["planned_tap"] = {
                    "label": tap_start_el.text.strip() or "TAP TO START",
                    "point": list(tap_start_el.centre),
                    "reason": "start victory live MV (TAP TO START)",
                }
            else:
                result["recommendation"] = {
                    "action": "wait_reward_transition",
                    "cues": list(info.cues),
                    "reason": "waiting for victory live TAP TO START",
                }
                result["planned_tap"] = None
            return result
        cue = info.cues[0] if info.cues else "popup"
        is_supply_gift = cue in _SUPPLY_GIFT_CUES
        def _centered_class_card_pair(tile: El, *, require_tile_text: bool) -> tuple[str, El] | None:
            tile_base = _clean(tile.text).removesuffix("+")
            if require_tile_text and not tile_base:
                return None
            below = sorted(
                (
                    e for e in v.elements
                    if (e.kind == "text" or (e.kind == "button" and e.state == "secondary"))
                    and e.centre[1] > tile.centre[1]
                    and abs(e.centre[0] - tile.centre[0]) <= tile.box[2] / 2
                ),
                key=lambda e: e.centre[1],
            )
            matches: list[tuple[str, El]] = []
            for i, upper in enumerate(below):
                cand = resolve.rules_canonical("card", upper.text)
                if cand is None or (tile_base and cand.removesuffix("+") != tile_base):
                    continue
                lowers = [
                    lower for lower in below[i + 1:]
                    if lower.centre[1] > upper.centre[1]
                    and (
                        resolve.rules_canonical("card", lower.text) == cand
                        or _matches_banner_title(lower.text, cand)
                    )
                ]
                if len(lowers) == 1:
                    matches.append((cand, lowers[0]))
            if len(matches) == 1:
                return matches[0]
            return None

        def _class_card_receipt_match() -> tuple[str | None, list[El], bool] | None:
            if _has_card_action_announcement(v):
                return None
            if "class_card_receipt" in info.cues:
                name = info.acquired_card
                tiles = [e for e in v.all("tile") if e.tile_class == "card"]
                if name is None and len(tiles) == 1 and not v.dialog and not _is_blocked_reward_view(v):
                    if (pair := _centered_class_card_pair(tiles[0], require_tile_text=False)) is not None:
                        return (pair[0], [pair[1]], True)
                titles = [
                    e for e in v.elements
                    if (e.kind == "text" or (e.kind == "button" and e.state == "secondary"))
                    and _clean(e.text) == name
                    and (not tiles or (
                        e.centre[1] > tiles[0].centre[1]
                        and abs(e.centre[0] - tiles[0].centre[0]) <= tiles[0].box[2] / 2
                    ))
                ]
                if len(titles) == 2 and titles[0].centre[1] != titles[1].centre[1]:
                    titles = [max(titles, key=lambda e: e.centre[1])]
                return (name, titles, True)
            if (
                ("pitem_popup" in info.cues or any("獲得時" in _clean(c) for c in info.cues))
                and info.acquired_item is None
                and not v.dialog
                and not any(e.state == "primary" for e in v.all("button"))
                and (
                    any(e.kind == "button" and _clean(e.text) == "授業" for e in v.elements)
                    or any("獲得時" in _clean(c) for c in info.cues)
                )
                and (
                    any("授業終" in _clean(e.text) for e in v.elements)
                    or any("獲得時" in _clean(e.text) for e in v.elements)
                )
                and not _is_blocked_reward_view(v)
                and not any(
                    tok in _clean(e.text)
                    for e in v.elements
                    for tok in (
                        "強化するスキルカード", "削除するスキルカード", "チェンジするスキルカード",
                        "残りター", "残ター", "早送り", "スキップ", "オート",
                        "定期公演", "相談を終了", "閉じる", "残す",
                    )
                )
                and not any(
                    _clean(e.text) in (
                        "獲得", "獲得する", "強化", "強化する",
                        "削除", "削除する", "チェンジ", "チェンジする", "手札", "山札",
                    )
                    for e in v.elements
                )
            ):
                tiles = [e for e in v.all("tile") if e.tile_class == "card"]
                if len(tiles) != 1:
                    return None
                if (pair := _centered_class_card_pair(tiles[0], require_tile_text=True)) is not None:
                    return (pair[0], [pair[1]], False)
            return None

        if (class_match := _class_card_receipt_match()) is not None:
            name, titles, explicit_cue = class_match
            prior = _last_reward_input(st) or {}
            pick = prior.get("recommendation") or {}
            before = prior.get("offer_deck")
            if (name and len(titles) == 1 and pick.get("action") == "confirm_card" and pick.get("pick") == name
                    and before and st.deck.count(name) == before.count(name) + 1
                    and prior.get("ts") and v.ts > prior["ts"]):
                result["recommendation"] = {"action": "dismiss_popup", "receipt_only": True, "acquired_card": name}
                result["planned_tap"] = {"label": titles[0].text, "point": list(titles[0].centre),
                                         "reason": "advance confirmed class card receipt"}
                return result
            if explicit_cue:
                return result
        has_change_announcement = any(
            _CARD_CHANGE_TO_RE.search(_clean(c)) for c in info.cues
        ) or any(_is_card_change_announcement(t) for t in _announcement_texts(v)) or (
            bool(st.pending_change)
            and any(
                _CARD_CHANGE_TO_RE.search(t)
                and not any(tok in t for tok in ("を選択して", "異なる", "チェンジ時", "チェジ時", "チエンジ時"))
                for t in _announcement_texts(v)
            )
        )
        if has_change_announcement:
            from gk.agent import card_change
            evidence = card_change.receipt(st, v) if st.pending_change else card_change.passive_receipt(st, v)
            if evidence:
                line, result["recommendation"] = evidence
                if line is not None:
                    result["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                             "reason": "advance verified card replacement"}
                return result
            if st.pending_change:
                result["recommendation"] = {"action": "wait_change", "reason": "change receipt incomplete"}
                return result
        elif st.pending_change and "card_popup" in info.cues:
            from gk.agent import card_change
            if card_change.pending_receipt_source(st, v) is not None:
                result["recommendation"] = {"action": "wait_change", "reason": "waiting for card change reveal"}
                return result
        if "メモリー効果" in info.cues and not v.dialog:
            headers = [e for e in v.elements if _clean(e.text) == "メモリー効果"]
            if len(headers) == 1:
                header = headers[0]
                header_bottom = header.box[1] + header.box[3]
                cards = [
                    e for e in v.all("tile")
                    if e.tile_class == "card"
                    and e.box[1] >= header_bottom
                    and not _is_memory_header_thumbnail(e, header)
                ]
            else:
                cards = []
            if len(headers) == len(cards) == 1 and headers[0].centre[1] < cards[0].centre[1]:
                card_tile = cards[0]
                base = resolve.card_key(card_tile.text).removesuffix("+")
                card_top = card_tile.box[1]
                card_band_bottom = card_tile.box[1] + card_tile.box[3] + 0.10
                band_titles = [
                    name
                    for e in v.elements
                    if e.kind in ("text", "button")
                    and card_top <= e.centre[1] <= card_band_bottom
                    and (name := _canonical_memory_card_name(e.text))
                ]
                if base:
                    titles = {
                        name
                        for e in v.elements
                        if e.kind in ("text", "button")
                        and (name := _canonical_memory_card_name(e.text))
                        and name.removesuffix("+") == base
                    }
                    if not titles:
                        unique_band = set(band_titles)
                        low_tile_conf = (
                            card_tile.score is not None and card_tile.score < _MEMORY_TILE_LOW_CONF
                        )
                        if len(unique_band) == 1 and (len(band_titles) >= 2 or low_tile_conf):
                            titles = unique_band
                else:
                    titles = set(band_titles)
                if len(titles) == 1 and not any(_clean(e.text) in ("決定", "選択", "キャンセル")
                                                for e in v.all("button")):
                    name = titles.pop()
                    seen = any(ev.get("week") == st.week and (ev.get("recommendation") or {}).get(
                        "memory_card") == name for ev in [*st.prior_history, *st.history])
                    if state is not None and not seen:
                        st.add_card(name)
                    result["parsed"]["acquired_card"] = name
                    result["recommendation"] = {"action": "dismiss_popup", "cues": list(info.cues), "memory_card": name}
                    result["planned_tap"] = {"label": headers[0].text, "point": list(headers[0].centre),
                                             "reason": "advance verified memory effect"}
                    return result
        pitem_name = info.acquired_item if "pitem_popup" in info.cues else None
        if "pitem_popup" in info.cues and state is not None:
            st.battle_items_verified = False
        if pitem_name:
            if state is not None:
                st.add_item(pitem_name)
            result["parsed"]["item"] = pitem_name

        def _is_buy_card_receipt(name: str) -> bool:
            key = resolve.card_key(name)
            for ev in reversed([*st.prior_history, *st.history]):
                if ev.get("week") != st.week or ev.get("dry_run"):
                    return False
                if ev.get("planned_tap"):
                    best_c = (ev.get("recommendation") or {}).get("best") or {}
                    return (
                        ev.get("screen") == "consult"
                        and best_c.get("kind") == "confirm_exchange"
                        and best_c.get("item_kind") == "buy_card"
                        and resolve.card_key(str(best_c.get("target") or "")) == key
                        and st._deck_index(name) is not None
                    )
                if ev.get("screen") == "popup_reward":
                    ev_rec = ev.get("recommendation") or {}
                    if ev_rec.get("action") == "wait_reward_transition":
                        continue
                if ev.get("screen") not in ("popup_reward", "event_choice", "unknown"):
                    return False
            return False

        def _is_card_change_receipt(name: str) -> bool:
            key = resolve.card_key(name)
            for ev in reversed([*st.prior_history, *st.history]):
                if ev.get("week") != st.week or ev.get("dry_run"):
                    return False
                if ev.get("planned_tap"):
                    ev_rec = ev.get("recommendation") or {}
                    return (
                        ev.get("screen") == "popup_reward"
                        and ev_rec.get("action") == "dismiss_popup"
                        and resolve.card_key(str(ev_rec.get("replacement") or "")) == key
                        and st._deck_index(name) is not None
                    )
                if ev.get("screen") == "popup_reward":
                    ev_rec = ev.get("recommendation") or {}
                    if ev_rec.get("action") == "wait_reward_transition":
                        continue
                if ev.get("screen") not in ("popup_reward", "unknown"):
                    return False
            return False

        def _is_prompted_card_receipt(name: str) -> bool:
            if (
                legend_reward.is_receipt(st, name)
                or _is_buy_card_receipt(name)
                or _is_card_change_receipt(name)
            ):
                return True
            prior = _last_reward_input(st) or {}
            rec = prior.get("recommendation") or {}
            if (
                prior.get("screen") == "card_pick"
                and rec.get("action") == "confirm_card"
                and resolve.card_key(str(rec.get("pick") or "")) == resolve.card_key(name)
                and st._deck_index(name) is not None
            ):
                return True
            return (
                prior.get("screen") == "popup_reward"
                and rec.get("action") == "dismiss_popup"
                and resolve.card_key(str((prior.get("planned_tap") or {}).get("label") or ""))
                == resolve.card_key(name)
                and not rec.get("acquired_card")
            )

        card_popup_name = info.acquired_card if "card_popup" in info.cues else None
        if (
            card_popup_name is None
            and pitem_name is None
            and "pitem_popup" in info.cues
            and not v.dialog
            and not _is_blocked_reward_view(v)
            and (shadowed := _single_card_popup_match(v, result)) is not None
        ):
            shadowed_name = shadowed[1]
            if not (
                _is_prompted_card_receipt(shadowed_name)
                and not legend_reward.is_receipt(st, shadowed_name)
                and not _is_buy_card_receipt(shadowed_name)
            ):
                card_popup_name = shadowed_name
        if card_popup_name:
            last = (_last_reward_input(st) or {}).get("recommendation") or {}
            if last.get("action") == "dismiss_popup" and last.get("acquired_card") == card_popup_name:
                result["recommendation"] = {"action": "wait_reward_transition"}
                return result
            result["parsed"]["acquired_card"] = card_popup_name

        def _apply_card_popup_grant() -> None:
            if (
                not card_popup_name
                or state is None
                or _is_prompted_card_receipt(card_popup_name)
            ):
                return
            key = resolve.card_key(card_popup_name)
            if (
                st._last_passive_acquire is not None
                and st._last_passive_acquire[:2] == (st.week, key)
                and float(v.ts) >= st._last_passive_acquire[2]
            ):
                return
            # The Rust screen catalogue recognizes some trouble titles outside the rule DB.
            # Preserve an explicit one-use receipt rather than guessing a similar named card.
            lines = {_clean(e.text).lstrip("・") for e in v.elements if e.kind in ("button", "text")}
            if (not resolve.rules_canonical("card", card_popup_name) and _clean(card_popup_name) in lines
                    and "使用時、消去" in lines):
                st.deck.append(card_popup_name)
                st.note_card_acquired()
            else:
                st.add_card(card_popup_name)
            st._last_passive_acquire = (st.week, key, float(v.ts))

        tap_next_el = None if is_supply_gift else _find_tap_to_next_el(v)
        is_post_produce_or_judgement = (
            "判定" in info.cues
            or any(c in _POST_PRODUCE_BANNER_MARKERS for c in info.cues)
            or any(sub in _clean(c).upper() for c in info.cues for sub in _TAP_TO_NEXT_SUBSTRINGS)
        )
        def _earned_upgrade_name(raw: str) -> str | None:
            raw = (raw or "").strip("「」")
            canon = resolve.rules_canonical("card", raw)
            if canon:
                return canon
            if state is None or not raw:
                return None
            # Single-vowel OCR drops (e.g. パフォマンス vs パフォーマンス, トークタイ vs トークタイム)
            # can miss exact lookup; recover against unambiguous un-upgraded deck cards.
            from difflib import SequenceMatcher

            db = rulelang.card_db()
            bases = {c for c in st.deck if not c.endswith("+") and f"{c}+" in db}
            screen_titles = {_clean(e.text) for e in v.elements if e.kind in ("text", "button")}
            clean_raw = _clean(raw)

            def _sim(c: str) -> float:
                return SequenceMatcher(None, clean_raw, _clean(c)).ratio()

            hits = [c for c in bases if _sim(c) >= 0.85 and _clean(f"{c}+") in screen_titles]
            if len(hits) == 1:
                return hits[0]
            ranked = sorted(((_sim(c), c) for c in bases), reverse=True)
            if len(ranked) == 1 and ranked[0][0] >= 0.85:
                return ranked[0][1]
            if len(ranked) >= 2 and ranked[0][0] >= 0.85 and ranked[0][0] - ranked[1][0] >= 0.15:
                return ranked[0][1]
            return None

        def _upgrade_already_applied(name: str) -> bool:
            key = resolve.card_key(name)
            if st._last_passive_upgrade is not None:
                w, k, prev_ts = st._last_passive_upgrade
                if w == st.week and k == key and float(v.ts) >= prev_ts:
                    return True
            for ev in reversed([*st.prior_history, *st.history]):
                if ev.get("week") != st.week or ev.get("dry_run"):
                    break
                rec = ev.get("recommendation") or {}
                if ev.get("screen") == "popup_reward" and (
                    resolve.card_key(str(rec.get("earned_upgrade") or "")) == key
                    or resolve.card_key(str(rec.get("upgrade_receipt") or "")) == key
                ):
                    return True
                if ev.get("planned_tap"):
                    return (
                        rec.get("action") in ("pay_upgrade", "confirm_upgrade")
                        and resolve.card_key(str(rec.get("upgrade") or "")) == key
                    )
            return False

        def _delete_already_applied(name: str) -> bool:
            key = resolve.card_key(name)
            if st._last_passive_delete is not None:
                w, k, prev_ts = st._last_passive_delete
                if w == st.week and k == key and float(v.ts) >= prev_ts:
                    return True
            for ev in reversed([*st.prior_history, *st.history]):
                if ev.get("week") != st.week or ev.get("dry_run"):
                    break
                rec = ev.get("recommendation") or {}
                if ev.get("screen") == "popup_reward" and (
                    resolve.card_key(str(rec.get("earned_delete") or "")) == key
                    or resolve.card_key(str(rec.get("delete_receipt") or "")) == key
                ):
                    return True
                if ev.get("planned_tap"):
                    if (
                        ev.get("screen") == "setup_modal"
                        and rec.get("modal") == "スキルカード削除確認"
                        and resolve.card_key(str(rec.get("delete") or "")) == key
                    ) or (
                        rec.get("action") in ("confirm_delete", "confirm_delete_payment")
                        and resolve.card_key(str(rec.get("delete") or "")) == key
                    ):
                        return True
                    return False
            return False

        def _acquire_already_applied(name: str) -> bool:
            key = resolve.card_key(name)
            if st._last_passive_acquire is not None:
                w, k, prev_ts = st._last_passive_acquire
                if w == st.week and k == key and float(v.ts) >= prev_ts:
                    return True
            if _is_prompted_card_receipt(name):
                return True
            for ev in reversed([*st.prior_history, *st.history]):
                if ev.get("week") != st.week or ev.get("dry_run"):
                    break
                rec = ev.get("recommendation") or {}
                if ev.get("screen") == "popup_reward" and (
                    resolve.card_key(str(rec.get("earned_acquire") or "")) == key
                    or resolve.card_key(str(rec.get("acquire_receipt") or "")) == key
                    or resolve.card_key(str(rec.get("acquired_card") or "")) == key
                ):
                    return True
                if ev.get("planned_tap"):
                    best_c = rec.get("best") or {}
                    return bool(
                        (rec.get("action") == "receive_legend"
                         and resolve.card_key(str(rec.get("pick") or "")) == key)
                        or (best_c.get("kind") == "confirm_exchange"
                            and best_c.get("item_kind") == "buy_card"
                            and resolve.card_key(str(best_c.get("target") or "")) == key)
                    )
            return False

        def _extract_announced(pattern: re.Pattern[str]) -> list[str]:
            direct = [
                m.group(1).strip("「」")
                for el in v.elements
                if el.kind in ("text", "button")
                and (m := pattern.fullmatch(_clean(el.text)))
            ]
            if direct:
                return direct
            els = sorted(
                (e for e in v.elements if e.kind in ("text", "button") and _clean(e.text)),
                key=lambda e: (e.centre[1], e.centre[0]),
            )
            return [
                m.group(1).strip("「」")
                for a, b in zip(els, els[1:])
                if abs(b.centre[1] - a.centre[1]) <= 0.06
                and abs(b.box[0] - a.box[0]) <= 0.12
                and (m := pattern.fullmatch(_clean(a.text) + _clean(b.text)))
            ]

        rec_popup: dict[str, Any] = {"action": "dismiss_popup", "cues": list(info.cues)}
        reward_blocked = _is_blocked_reward_view(v)
        earned = [_earned_upgrade_name(raw) for raw in _extract_announced(_CARD_UPGRADE_ANNOUNCE_RE)]
        if state is not None and len(earned) == 1 and earned[0] and not v.dialog and not reward_blocked:
            name = earned[0]
            rec_popup["upgrade_receipt"] = name
            # A paid/confirmed upgrade or earlier popup frame already changed the deck;
            # guard before applying to a copy (supports 2-copy cards like `ステップの基本`).
            if (
                st.deck.count(name) >= 1
                and not name.endswith("+")
                and not _upgrade_already_applied(name)
                and st.upgrade_card(name)
            ):
                rec_popup["earned_upgrade"] = name
                st._last_passive_upgrade = (st.week, resolve.card_key(name), float(v.ts))

        def _resolve_announced_card(raw: str) -> str | None:
            return resolve.rules_canonical("card", raw) or (
                resolve.rules_canonical("card", raw.replace("一", "ー")) if "一" in raw else None
            )

        deleted = [_resolve_announced_card(raw) for raw in _extract_announced(_CARD_DELETE_ANNOUNCE_RE)]
        if state is not None and len(deleted) == 1 and deleted[0] and not v.dialog and not reward_blocked:
            del_name = deleted[0]
            rec_popup["delete_receipt"] = del_name
            if (
                st._deck_index(del_name) is not None
                and not _delete_already_applied(del_name)
                and st.delete_card(del_name)
            ):
                rec_popup["earned_delete"] = del_name
                st._last_passive_delete = (st.week, resolve.card_key(del_name), float(v.ts))

        acquired_raws = _extract_announced(_CARD_ACQUIRE_ANNOUNCE_RE)
        if state is not None and len(acquired_raws) == 1 and not v.dialog and not reward_blocked:
            acq_raw = acquired_raws[0]
            acq_item = resolve.rules_canonical("item", acq_raw)
            if acq_item and pitem_name is None:
                st.add_item(acq_item)
                pitem_name = acq_item
                result["parsed"]["item"] = acq_item
            elif not acq_item and card_popup_name is None:
                acq_card = resolve.rules_canonical("card", acq_raw)
                if acq_card:
                    rec_popup["acquire_receipt"] = acq_card
                    if not _acquire_already_applied(acq_card):
                        st.add_card(acq_card)
                        rec_popup["earned_acquire"] = acq_card
                        rec_popup["acquired_card"] = acq_card
                        result["parsed"]["acquired_card"] = acq_card
                        st._last_passive_acquire = (st.week, resolve.card_key(acq_card), float(v.ts))
        if pitem_name:
            rec_popup["item"] = pitem_name
        if card_popup_name:
            rec_popup["acquired_card"] = card_popup_name
            if _is_prompted_card_receipt(card_popup_name):
                rec_popup["receipt_only"] = True
        result["recommendation"] = rec_popup
        def _is_passive_toast_thumbnail(t: El) -> bool:
            if _clean(t.text):
                return False
            cx, cy = t.centre
            return any(
                e.kind == "button"
                and "時、" in _clean(e.text)
                and e.box[0] <= cx <= e.box[0] + e.box[2]
                and e.box[1] <= cy <= e.box[1] + e.box[3]
                and t.box[2] < e.box[2]
                and t.box[3] < e.box[3]
                for e in v.elements
            )

        non_toast_tiles = [t for t in _popup_tiles(v) if not _is_passive_toast_thumbnail(t)]
        is_passive_trigger_gift = (
            info.supply_gift_target is not None
            and pitem_name is None
            and card_popup_name is None
            and not non_toast_tiles
            and "獲得時" in _clean(info.supply_gift_target.text)
        )
        is_passive_trigger_toast = (
            ("pitem_popup" in info.cues or any("獲得時" in _clean(c) for c in info.cues) or is_passive_trigger_gift)
            and pitem_name is None
            and card_popup_name is None
            and tap_next_el is None
            and not v.dialog
            and not non_toast_tiles
            and not _is_blocked_reward_view(v)
            and not any(e.state == "primary" for e in v.all("button"))
            and not any(_has_passive_word(e.text) for e in v.elements if e.kind in ("text", "button"))
            and not any(_has_passive_word(t) for t in _announcement_texts(v))
        )
        if is_supply_gift:
            gift_el = info.supply_gift_target
            if gift_el is not None and gift_el.centre[1] >= 0.15 and not is_passive_trigger_gift:
                result["planned_tap"] = {
                    "label": gift_el.text.strip() or cue,
                    "point": list(gift_el.centre),
                    "reason": f"open {cue} gift/reward",
                }
                _apply_card_popup_grant()
                return result
            # The title alone does not locate a gift box.
            if not is_passive_trigger_toast:
                return result
        if (
            info.supply_gift_target is not None
            and info.supply_gift_target.centre[1] >= 0.15
            and not is_passive_trigger_gift
        ):
            gift_el = info.supply_gift_target
            result["planned_tap"] = {
                "label": gift_el.text.strip() or cue,
                "point": list(gift_el.centre),
                "reason": f"open {cue} reward banner",
            }
            _apply_card_popup_grant()
            return result
        if tap_next_el is not None:
            result["planned_tap"] = {
                "label": tap_next_el.text.strip() or "TAPで次へ",
                "point": list(tap_next_el.centre),
                "reason": f"advance popup ({cue})",
            }
            _apply_card_popup_grant()
            return result
        if "stat_gain" in info.cues:
            _apply_observed_stat_gain(st, v)
            lines = [e for e in v.elements if e.kind in ("button", "text") and "上昇した" in _clean(e.text)]
            if lines:
                line = sorted(lines, key=lambda e: e.centre[1])[len(lines) // 2]
                result["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                         "reason": "dismiss observed stat gain banner"}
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
                _apply_card_popup_grant()
                return result
        line = _reward_line(v, result)
        if line is not None:
            result["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                     "reason": f"dismiss reward popup ({cue})"}
            _apply_card_popup_grant()
            return result
        is_lesson_end_stat_toast = (
            pitem_name is None
            and card_popup_name is None
            and tap_next_el is None
            and not v.dialog
            and not _is_blocked_reward_view(v)
            and any(_clean(e.text) == "獲得アイテム" for e in v.elements if e.kind in ("text", "button"))
            and any(
                ("レッスン終了時" in _clean(e.text) or "試験終了時" in _clean(e.text))
                and ("上昇" in _clean(e.text) or "回復" in _clean(e.text))
                for e in v.elements
                if e.kind in ("text", "button")
            )
            and not any(
                e.state == "primary" and e.centre[1] >= 0.70
                for e in v.all("button")
            )
        )
        if is_passive_trigger_toast or is_lesson_end_stat_toast:
            result["recommendation"] = {
                "action": "wait_reward_transition",
                "cues": list(info.cues),
                "reason": (
                    "passive P-item trigger toast"
                    if is_passive_trigger_toast
                    else "end-of-lesson support stat-up banner"
                ),
            }
            result["planned_tap"] = None
        return result

    if info.kind == "setup_modal":
        modal_title = info.cues[0] if info.cues else ""
        if "owned_inventory_overlay" in info.cues:
            from gk.agent import pile_scan

            inv_overlay = pile_scan.owned_inventory_overlay_close(v)
            if inv_overlay is not None:
                inv_title, close_el = inv_overlay
                result["recommendation"] = {"action": "dismiss_setup_modal", "modal": inv_title}
                result["planned_tap"] = {
                    "label": close_el.text,
                    "point": list(close_el.centre),
                    "reason": f"close owned inventory overlay ({inv_title})",
                }
            return result
        if st.activity_selection:
            if modal_title == "休み確認" and (st.activity_selection["kind"] != "rest"
                                              or v.ts <= st.activity_selection["ts"]):
                result["recommendation"] = {"kind": "wait_activity", "reason": "unexpected rest confirmation"}
                return result
            st.activity_selection = None
        if modal_title == legend_reward.MODAL and st.midterm_result:
            return legend_reward.confirm(v, st, result)
        if (st.final_visit_pick or st.week == st.total_weeks - 1) and modal_title in ("相談開始確認", "特別指導開始確認"):
            if final_visit.LABELS[modal_title.removesuffix("開始確認")] != st.final_visit_pick:
                result["recommendation"] = {"kind": "wait_visit", "reason": "conflicting visit confirmation"}
                return result
            st.final_visit_confirmed = True
        is_detail_modal = modal_title in ("スキルカード詳細", "Pドリンク詳細", "Pアイテム詳細", "編成詳細")
        is_turn_end_modal = modal_title in _TURN_END_MODAL_TITLES
        is_retry_confirm_modal = modal_title == _RETRY_CONFIRM_MODAL_TITLE
        is_memory_photo_save_modal = modal_title == _MEMORY_PHOTO_SAVE_MODAL_TITLE
        is_follow_confirm_modal = modal_title == _FOLLOW_CONFIRM_MODAL_TITLE
        is_full_hp_recovery_modal = modal_title == _FULL_HP_RECOVERY_MODAL_TITLE
        is_swap_confirm_modal = modal_title in ("サポートカード入れ替え", "メモリー入れ替え") or (
            "すでに同名の" in _clean(" ".join(e.text for e in v.elements))
        )
        if is_swap_confirm_modal:
            st.setup_picker_selected = False
            if st.setup_picker_last_pick_pt is not None:
                st.setup_picker_tried_slots.append(st.setup_picker_last_pick_pt)
                st.setup_picker_last_pick_pt = None
        if is_memory_photo_save_modal or is_retry_confirm_modal or is_follow_confirm_modal:
            st.post_produce = True
        guard_rental_slot20 = (
            modal_title == "レンタル可能"
            and state is not None
            and st.target_preset is not None
            and not st.slot20_done.get("step3_memory")
        )
        if modal_title == "キャンセル確認":
            # Leaving a setup picker unsaved (「…選択状態を保存せずに戻ります」): discard.
            modal_words_override: tuple[str, ...] | None = ("OK", "oK", "Ok", "ok")
        elif modal_title == "メモリー編成確認":
            # 「メモリーを編成可能な未編成の枠があります」: complete only when the slot-20 writer left a slot empty on
            # purpose (the loadout has fewer than 4 memories); otherwise go back to step 3.
            modal_words_override = ("完了する",) if st.slot20_done.get("step3_memory") else ("キャンセル",)
        elif guard_rental_slot20:
            # 「レンタルメモリーを編成せず次へ進みますか？」: before step-3 slot-20 verification/write completes,
            # cancel back to `3.メモリー選択` instead of tapping `次へ`.
            modal_words_override = ("キャンセル",)
        else:
            modal_words_override = None
        modal_words = modal_words_override or (
            ("プロデュース終了", "プロデュース 終了", "プロデュス終了", "プロデース終了", "プロデユス終了")
            if is_retry_confirm_modal
            else ("キャンセル", "閉じる", "いいえ")
            if is_swap_confirm_modal
            else ("キャンセル", "閉じる", "次へ", "ホームへ", "いいえ")
            if is_follow_confirm_modal
            else ("決定", "決定する")
            if is_memory_photo_save_modal
            else ("選択する",)
            if is_full_hp_recovery_modal
            else ("閉じる", "キャンセル", "OK", "次へ", "決定", "決定する")
            if modal_title == "Pドリンク詳細"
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
        min_btn_y = (
            0.75
            if (
                is_turn_end_modal
                or is_retry_confirm_modal
                or is_follow_confirm_modal
                or is_swap_confirm_modal
                or is_full_hp_recovery_modal
            )
            else 0.45
        )
        active_bottom_btns = sorted(
            (
                e for e in v.elements
                if e.kind == "button"
                and e.state != "dim"
                and e.centre[1] >= min_btn_y
                and (not is_full_hp_recovery_modal or e.centre[0] >= 0.50)
                and (
                    not is_retry_confirm_modal
                    or ("再挑戦" not in _clean(e.text) and "無料" not in _clean(e.text))
                )
                and (
                    not is_follow_confirm_modal
                    or ("フォロー" not in _clean(e.text) and "フォロ-" not in _clean(e.text))
                )
            ),
            key=lambda e: (e.centre[1] < 0.75, e.state != "primary"),
        )
        confirm_btn = next(
            (e for w in modal_words for e in active_bottom_btns if _clean(e.text) == _clean(w)),
            None,
        )
        if confirm_btn is None and any(_clean(w) == "キャンセル" for w in modal_words):
            # Live OCR commonly reads left cancel footer buttons as `× キャンセル` / `X キャンセル` / `メキャンセル`.
            confirm_btn = next(
                (
                    e
                    for e in active_bottom_btns
                    if (
                        _clean(e.text).lstrip("×xX✕✖メ") == "キャンセル"
                        or "キャンセル" in _clean(e.text)
                    )
                    and "確認" not in _clean(e.text)
                ),
                None,
            )
        if confirm_btn is None:
            if is_follow_confirm_modal:
                confirm_btn = next(
                    (
                        e
                        for w in modal_words
                        for e in active_bottom_btns
                        if _clean(w) in _clean(e.text)
                    ),
                    None,
                )
            elif is_retry_confirm_modal:
                retry_end_labels = (
                    "プロデュース終了",
                    "プロデュス終了",
                    "プロデース終了",
                    "プロデユス終了",
                    "プロデュ-ス終了",
                )
                retry_produce_tokens = (
                    "プロデュース",
                    "プロデュス",
                    "プロデース",
                    "プロデユス",
                    "プロデュ-ス",
                )
                confirm_btn = _find_exact_or_contains(v, retry_end_labels, ("button",))
                if confirm_btn is not None and (
                    confirm_btn.centre[1] < 0.75
                    or "再挑戦" in _clean(confirm_btn.text)
                    or "無料" in _clean(confirm_btn.text)
                ):
                    confirm_btn = None
                if confirm_btn is None:
                    # Live Android RapidOCR splits the two-line left footer button
                    # `[X プロデュース\n終了]` into `text("プロデュース"/"プロデース")` + `button("終了")`
                    # (with `再挑戦` on the right at x >= 0.50).
                    confirm_btn = next(
                        (
                            e
                            for e in active_bottom_btns
                            if e.centre[0] < 0.50 and _clean(e.text) == "終了"
                        ),
                        None,
                    )
                if confirm_btn is None:
                    confirm_btn = next(
                        (
                            e
                            for e in v.elements
                            if e.kind in ("button", "text")
                            and e.state != "dim"
                            and e.centre[0] < 0.50
                            and e.centre[1] >= 0.75
                            and "再挑戦" not in _clean(e.text)
                            and "無料" not in _clean(e.text)
                            and any(tok in _clean(e.text) for tok in retry_end_labels)
                        ),
                        None,
                    )
                if confirm_btn is None:
                    produce_el = next(
                        (
                            e
                            for e in v.elements
                            if e.kind in ("button", "text")
                            and e.state != "dim"
                            and e.centre[0] < 0.50
                            and e.centre[1] >= 0.75
                            and any(tok in _clean(e.text) for tok in retry_produce_tokens)
                        ),
                        None,
                    )
                    if produce_el is not None:
                        confirm_btn = next(
                            (
                                e
                                for e in v.elements
                                if e.kind in ("button", "text")
                                and e.state != "dim"
                                and e.centre[0] < 0.50
                                and e.centre[1] >= 0.75
                                and _clean(e.text) == "終了"
                            ),
                            produce_el,
                        )
                if confirm_btn is None and any(
                    e.centre[0] >= 0.50
                    and e.centre[1] >= 0.75
                    and "再挑戦" in _clean(e.text)
                    for e in v.elements
                ):
                    confirm_btn = next(
                        (
                            e
                            for e in active_bottom_btns
                            if e.centre[0] < 0.50 and _clean(e.text) in ("X", "×")
                        ),
                        None,
                    )
            else:
                confirm_btn = _find_any(v, modal_words, ("button",))
        if confirm_btn is None and modal_title == "編成詳細":
            back_el = next(
                (
                    e
                    for e in v.elements
                    if e.state != "dim"
                    and e.centre[1] >= 0.85
                    and e.centre[0] <= 0.30
                    and (
                        (e.kind == "icon" and _clean(e.text).lower() == "back")
                        or _clean(e.text) in ("戻る", "閉じる")
                    )
                ),
                None,
            )
            if back_el is not None:
                result["recommendation"] = {"action": "dismiss_setup_modal", "modal": modal_title}
                result["planned_tap"] = {
                    "label": "戻る" if back_el.kind == "icon" else back_el.text,
                    "point": list(back_el.centre),
                    "reason": "close detail modal (編成詳細)",
                }
                return result
        if confirm_btn is not None:
            tap_label = (
                "プロデュース終了"
                if is_retry_confirm_modal and _clean(confirm_btn.text) != "プロデュース終了"
                else confirm_btn.text
            )
            result["recommendation"] = {"action": "dismiss_setup_modal", "modal": modal_title}
            result["planned_tap"] = {
                "label": tap_label,
                "point": list(confirm_btn.centre),
                "reason": (
                    "end failed produce run without retry (再挑戦確認 -> プロデュース終了)"
                    if is_retry_confirm_modal
                    else f"cancel duplicate swap modal ({modal_title} -> {tap_label})"
                    if is_swap_confirm_modal
                    else f"decline post-produce friend follow (フォロー確認 -> {tap_label})"
                    if is_follow_confirm_modal
                    else f"confirm full-HP event recovery modal ({modal_title} -> {tap_label})"
                    if is_full_hp_recovery_modal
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
            and not is_follow_confirm_modal
            and not is_swap_confirm_modal
            and not guard_rental_slot20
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
        if step_tag != "step4_confirm":
            st.growth_reading = None  # revisiting support or memory setup invalidates prior totals
            st._step4_challenge_panel_waits = 0
        if step_tag != "rental_picker":
            _reset_rental_search_state(st)
        joined_wizard = " ".join(_all_texts(v))
        result["parsed"] = {"step": step_tag, "label": info.cues[0] if info.cues else ""}
        if st.setup_next_pending is not None:
            pending_step, pending_ts = st.setup_next_pending
            elapsed = (v.ts - pending_ts) if (v.ts > 0.0 and pending_ts > 0.0) else 0.0
            if step_tag != pending_step or elapsed < 0.0 or elapsed >= SETUP_NEXT_TRANSITION_WAIT_S:
                st.setup_next_pending = None
            else:
                result["recommendation"] = {
                    "action": "wait_setup_transition",
                    "step": step_tag,
                    "reason": f"awaiting {step_tag} 次へ transition",
                }
                return result
        if step_tag == "another_ver_modal":
            decline_btn = _find_another_ver_decline_button(v)
            if decline_btn is not None:
                result["recommendation"] = {
                    "action": "dismiss_another_ver_modal",
                    "step": step_tag,
                    "modal": "プロデュースアイドル変更",
                }
                result["planned_tap"] = {
                    "label": decline_btn.text,
                    "point": list(decline_btn.centre),
                    "reason": "decline Another ver. idol switch to keep requested idol",
                }
                return result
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
            if not ap_ok:
                st._step4_challenge_panel_waits = 0
                result["recommendation"] = {"action": "stop_insufficient_ap", "step": step_tag}
                return result

            from gk.agent import slot20

            empty_challenge = slot20.step4_empty_challenge_slots(_view_to_scene(v))
            result["parsed"]["challenge_empty_slots"] = empty_challenge
            if st.difficulty == "legend":
                if empty_challenge is None:
                    if st._step4_challenge_panel_waits < STEP4_CHALLENGE_PANEL_MAX_WAITS:
                        st._step4_challenge_panel_waits += 1
                        result["recommendation"] = {
                            "action": "wait_step4_challenge_panel",
                            "step": step_tag,
                            "challenge_empty_slots": None,
                            "challenge_equipped": list(st.setup_challenge_equipped),
                            "wait_count": st._step4_challenge_panel_waits,
                            "wait_limit": STEP4_CHALLENGE_PANEL_MAX_WAITS,
                            "reason": (
                                "awaiting Challenge P-item panel on 開始確認 "
                                f"({st._step4_challenge_panel_waits}/{STEP4_CHALLENGE_PANEL_MAX_WAITS})"
                            ),
                        }
                        return result
                    result["recommendation"] = {
                        "action": "stop_challenge_items_missing",
                        "step": step_tag,
                        "challenge_empty_slots": None,
                        "challenge_equipped": list(st.setup_challenge_equipped),
                        "reason": "Challenge P-item panel not found on 開始確認",
                    }
                    return result
                st._step4_challenge_panel_waits = 0
                if empty_challenge > 0:
                    result["recommendation"] = {
                        "action": "stop_challenge_items_missing",
                        "step": step_tag,
                        "challenge_empty_slots": empty_challenge,
                        "challenge_equipped": list(st.setup_challenge_equipped),
                        "reason": f"{empty_challenge} Challenge P-item slot(s) 未設定",
                    }
                    return result
            else:
                st._step4_challenge_panel_waits = 0
            if st.campaign_origin == st.run_id or any(
                (row.get("recommendation") or {}).get("action") == "start_produce"
                and row.get("planned_tap") for row in st.history
            ):
                result["recommendation"] = {"action": "wait_start", "reason": "already submitted Produce start"}
                return result
            start_el = _find_any(v, ("プロデュース開始",), ("button", "text"))
            if start_el is None or start_el.state in ("dim", "disabled"):
                result["recommendation"] = {"action": "wait_start", "reason": "await enabled Produce start"}
                return result
            pt = list(start_el.centre)
            # Logged so a start without Challenge items is explainable from the run .jsonl alone.
            result["recommendation"] = {
                "action": "start_produce",
                "step": step_tag,
                "challenge_empty_slots": empty_challenge,
                "challenge_equipped": list(st.setup_challenge_equipped),
            }
            result["planned_tap"] = {
                "label": "プロデュース開始",
                "point": pt,
                "reason": "start 定期公演『初』 レジェンド produce (boost items untouched)",
            }
            return result

        if step_tag in ("challenge_item_picker", "support_picker", "memory_picker"):
            # These pickers are driven only by the slot-20 writer (`gk.agent.slot20`), which reads each
            # candidate's name before 決定. Met here (a run resumed mid-setup), leave without saving.
            from gk.agent import slot20

            cancel_btn, _ = slot20.picker_footer_buttons(_view_to_scene(v))
            if cancel_btn is None:
                result["recommendation"] = {"action": "stop_unexpected_picker", "step": step_tag}
                return result
            result["recommendation"] = {"action": "cancel_setup_picker", "step": step_tag}
            result["planned_tap"] = {
                "label": cancel_btn.text,
                "point": [cancel_btn.cx, cancel_btn.cy],
                "reason": f"leave the {step_tag} unchanged (only the slot-20 writer picks)",
            }
            return result

        if step_tag == "rental_picker":
            # POLICY[DESKTOP-08] Target configured `rental_support` first (with bounded scroll);
            # fall back to best available rental and sync `terminal_setup` when absent.
            return _plan_rental_picker(v, st, result, step_tag, joined_wizard)

        # Steps 1-3: on step2/step3, NEVER tap `おまかせ` or `リセット` (guardrail forbids overwriting
        # saved formations). Instead:
        # 1) If any card shows `プラン不一致` (OCR: `プラ不一致`), swipe to the next saved preset.
        # 2) Else if the 6th `レンタルのみ` slot is empty, open the friend rental picker.
        # 3) Else if `次へ` is still disabled (`state == "dim"`), swipe to the next saved preset.
        next_el = _find_any(v, ("次へ",), ("button", "text"))
        if next_el is None:
            # The DMM / x11 read often misses the orange 「→ 次へ」 pill (2026-12-12); it sits between
            # 育成情報 and 編成詳細 on their row, so take it from those two when both are read.
            left = _find_any(v, ("育成情報",), ("button", "text"))
            right = _find_any(v, ("編成詳細",), ("button", "text"))
            if left is not None and right is not None and abs(left.centre[1] - right.centre[1]) < 0.02:
                x0, x1 = left.box[0] + left.box[2], right.box[0]
                if x1 - x0 > 0.15:
                    by, bh = left.box[1], left.box[3]
                    next_el = El("button", (x0 + 0.02, by, x1 - x0 - 0.04, bh), "次へ")
        if step_tag in ("step2_support", "step3_memory"):
            st.setup_picker_selected = False
            st.setup_picker_tried_slots.clear()
            st.setup_picker_last_pick_pt = None
            st.setup_picker_plan_filtered = False
            st.setup_picker_scrolls = 0
            preset_index = _extract_setup_preset_index(v)
            if preset_index is not None:
                result["parsed"]["preset"] = preset_index
            preset_ratio = _parse_preset_ratio(preset_index)
            preset_total = preset_ratio[1] if preset_ratio is not None else None

            def _record_checked_preset() -> list[str]:
                checked = st.setup_presets_checked.setdefault(step_tag, [])
                if preset_index is not None and preset_index not in checked:
                    checked.append(preset_index)
                return checked

            def _presets_exhausted(cycles_done: int, checked: list[str]) -> bool:
                if cycles_done >= SETUP_PRESET_MAX_CYCLES:
                    return True
                if preset_total is not None and preset_total > 0 and cycles_done >= preset_total and len(checked) >= preset_total:
                    return True
                return False

            cleaned_joined = _clean(joined_wizard)
            mismatch_el = next(
                (
                    e
                    for e in v.elements
                    if 0.45 <= e.centre[1] <= 0.80 and _has_plan_mismatch(e.text)
                ),
                None,
            )
            has_plan_mismatch = mismatch_el is not None or _has_plan_mismatch(joined_wizard, allow_single_char=False)
            if has_plan_mismatch:
                result["parsed"]["plan_mismatch"] = True
            rental_slot = next(
                (
                    e for e in v.elements
                    if e.kind in ("button", "text")
                    and "レンタルのみ" in _clean(e.text)
                    and e.centre[1] < 0.85
                ),
                None,
            )

            # Slot 20/20-only management mode (default target_preset=20):
            # NEVER edit or reset presets 1..19; swipe via shortest path toward 20/20 first.
            if st.target_preset is not None and preset_ratio is not None:
                cur_slot, total_slots = preset_ratio
                target_slot = min(max(1, int(st.target_preset)), total_slots)
                result["parsed"]["target_preset"] = f"{target_slot}/{total_slots}"
                if cur_slot != target_slot:
                    cycles = st.setup_preset_cycles.get(step_tag, 0)
                    if cycles >= SETUP_PRESET_MAX_CYCLES:
                        result["recommendation"] = {
                            "action": "stop_no_matching_preset",
                            "step": step_tag,
                            "reason": "preset_navigation_exhausted",
                            "plan": st.plan,
                            "preset": preset_index,
                            "target_preset": f"{target_slot}/{total_slots}",
                        }
                        return result
                    fwd = (target_slot - cur_slot) % total_slots
                    bwd = (cur_slot - target_slot) % total_slots
                    use_prev = bwd <= fwd
                    st.setup_preset_cycles[step_tag] = cycles + 1
                    result["recommendation"] = {
                        "action": "prev_setup_preset" if use_prev else "next_setup_preset",
                        "step": step_tag,
                        "reason": f"navigate_to_preset_{target_slot}",
                        "preset": preset_index,
                        "target_preset": f"{target_slot}/{total_slots}",
                    }
                    swipe = _preset_swipe(v, step_tag == "step3_memory", prev=use_prev)
                    if swipe is None:
                        result["recommendation"] = {
                            "action": "stop_no_matching_preset",
                            "step": step_tag,
                            "reason": "preset_grid_not_found",
                            "preset": preset_index,
                        }
                        return result
                    result["planned_tap"] = {
                        "label": "‹ 前の編成" if use_prev else "次の編成 ›",
                        "point": list(swipe[0]),
                        "drag_to": list(swipe[1]),
                        "reason": f"swipe preset carousel toward {target_slot}/{total_slots} from {preset_index} ({step_tag})",
                    }
                    return result

                # Verified on target slot 20/20. The own slots are written only by the slot-20 writer
                st.setup_preset_cycles.pop(step_tag, None)
                st.setup_presets_checked.pop(step_tag, None)
                if not st.slot20_done.get(step_tag):
                    result["recommendation"] = {
                        "action": "write_slot20",
                        "step": step_tag,
                        "preset": preset_index,
                    }
                    return result
                if rental_slot is not None:
                    result["parsed"]["empty_rental_slot"] = True
                    result["recommendation"] = {"action": "open_rental_picker", "step": step_tag}
                    result["planned_tap"] = {
                        "label": rental_slot.text,
                        "point": list(rental_slot.centre),
                        "reason": f"open empty friend rental slot on {preset_index} ({step_tag})",
                    }
                    return result
                if has_plan_mismatch:
                    result["parsed"]["plan_mismatch"] = True
                    result["recommendation"] = {
                        "action": "stop_no_matching_preset",
                        "step": step_tag,
                        "reason": "plan_mismatch",
                        "plan": st.plan,
                        "preset": preset_index,
                    }
                    return result
                if next_el is None or next_el.state == "dim":
                    result["parsed"]["next_disabled"] = True
                    result["recommendation"] = {
                        "action": "stop_no_matching_preset",
                        "step": step_tag,
                        "reason": "next_disabled",
                        "plan": st.plan,
                        "preset": preset_index,
                    }
                    return result
            elif st.target_preset is not None:
                if rental_slot is not None:
                    result["parsed"]["empty_rental_slot"] = True
                    result["recommendation"] = {"action": "open_rental_picker", "step": step_tag}
                    result["planned_tap"] = {
                        "label": rental_slot.text,
                        "point": list(rental_slot.centre),
                        "reason": f"open empty friend rental slot ({step_tag})",
                    }
                    return result
                next_dim = next_el is not None and next_el.state == "dim"
                empty_mem = step_tag == "step3_memory" and _is_step3_memory_preset_empty(v)
                if has_plan_mismatch or next_dim or empty_mem:
                    # Target preset mode (default `20/20`): never swipe away when the preset
                    # counter is temporarily unreadable on a transition frame; wait instead.
                    result["recommendation"] = {
                        "action": "wait",
                        "step": step_tag,
                        "reason": "preset_index_unreadable",
                        "target_preset": int(st.target_preset),
                    }
                    return result
            else:
                # Read-only cycling mode (`target_preset=None`):
                # NEVER tap any slot-edit or `リセット` button.
                if has_plan_mismatch:
                    result["parsed"]["plan_mismatch"] = True
                    checked = _record_checked_preset()
                    cycles = st.setup_preset_cycles.get(step_tag, 0)
                    if _presets_exhausted(cycles, checked):
                        rec_stop: dict[str, Any] = {
                            "action": "stop_no_matching_preset",
                            "step": step_tag,
                            "reason": "plan_mismatch",
                            "plan": st.plan,
                            "checked_presets": list(checked),
                        }
                        if preset_index is not None:
                            rec_stop["preset"] = preset_index
                        result["recommendation"] = rec_stop
                        return result
                    st.setup_preset_cycles[step_tag] = cycles + 1
                    rec_next: dict[str, Any] = {
                        "action": "next_setup_preset",
                        "step": step_tag,
                        "reason": "plan_mismatch",
                    }
                    if preset_index is not None:
                        rec_next["preset"] = preset_index
                    result["recommendation"] = rec_next
                    result["planned_tap"] = {
                        "label": "次の編成 ›",
                        "point": list(SETUP_PRESET_SWIPE_START),
                        "drag_to": list(SETUP_PRESET_SWIPE_END),
                        "reason": f"swipe saved preset carousel to clear plan mismatch ({step_tag})",
                    }
                    return result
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
                if next_el is not None and next_el.state == "dim":
                    result["parsed"]["next_disabled"] = True
                    checked = _record_checked_preset()
                    cycles = st.setup_preset_cycles.get(step_tag, 0)
                    if _presets_exhausted(cycles, checked):
                        rec_stop_dim: dict[str, Any] = {
                            "action": "stop_no_matching_preset",
                            "step": step_tag,
                            "reason": "next_disabled",
                            "plan": st.plan,
                            "checked_presets": list(checked),
                        }
                        if preset_index is not None:
                            rec_stop_dim["preset"] = preset_index
                        result["recommendation"] = rec_stop_dim
                        return result
                    st.setup_preset_cycles[step_tag] = cycles + 1
                    rec_next_dim: dict[str, Any] = {
                        "action": "next_setup_preset",
                        "step": step_tag,
                        "reason": "next_disabled",
                    }
                    if preset_index is not None:
                        rec_next_dim["preset"] = preset_index
                    result["recommendation"] = rec_next_dim
                    result["planned_tap"] = {
                        "label": "次の編成 ›",
                        "point": list(SETUP_PRESET_SWIPE_START),
                        "drag_to": list(SETUP_PRESET_SWIPE_END),
                        "reason": f"swipe saved preset carousel because 次へ is disabled ({step_tag})",
                    }
                    return result
                if step_tag == "step3_memory" and _is_step3_memory_preset_empty(v):
                    result["parsed"]["empty_memory_preset"] = True
                    checked = _record_checked_preset()
                    cycles = st.setup_preset_cycles.get(step_tag, 0)
                    if not _presets_exhausted(cycles, checked):
                        st.setup_preset_cycles[step_tag] = cycles + 1
                        rec_next_empty: dict[str, Any] = {
                            "action": "next_setup_preset",
                            "step": step_tag,
                            "reason": "empty_preset",
                        }
                        if preset_index is not None:
                            rec_next_empty["preset"] = preset_index
                        result["recommendation"] = rec_next_empty
                        result["planned_tap"] = {
                            "label": "次の編成 ›",
                            "point": list(SETUP_PRESET_SWIPE_START),
                            "drag_to": list(SETUP_PRESET_SWIPE_END),
                            "reason": f"swipe saved preset carousel to skip empty memory preset ({step_tag})",
                        }
                        return result
                st.setup_preset_cycles.pop(step_tag, None)
                st.setup_presets_checked.pop(step_tag, None)
            target_rental = _rental_target_spec(st) if step_tag == "step2_support" else None
            if (
                target_rental is not None
                and not st.setup_rental_verified
                and not st.setup_rental_allow_fallback
            ):
                reopen_target = (
                    _step2_rental_slot_point(v)
                    if st.setup_rental_reopen_attempts < RENTAL_PICKER_MAX_REOPENS
                    else None
                )
                result["parsed"]["rental_unverified"] = True
                if reopen_target is not None:
                    st.setup_rental_reopen_attempts += 1
                    _reset_rental_search_state(st)
                    result["recommendation"] = {
                        "action": "open_rental_picker",
                        "step": step_tag,
                        "reopen": st.setup_rental_reopen_attempts,
                        "expected_rental_id": target_rental.get("id") or None,
                        "reason": "reopen rental_picker because required rental_support is unverified",
                    }
                    result["planned_tap"] = {
                        "label": reopen_target[0],
                        "point": list(reopen_target[1]),
                        "reason": (
                            f"reopen rental_picker ({st.setup_rental_reopen_attempts}/"
                            f"{RENTAL_PICKER_MAX_REOPENS}) to verify required rental_support"
                        ),
                    }
                    return result
                exp_id = str(target_rental.get("id") or "?")
                exp_name = str(target_rental.get("name") or "?")
                result["recommendation"] = {
                    "action": "stop_rental_unverified",
                    "step": step_tag,
                    "expected_rental_id": target_rental.get("id") or None,
                    "expected_rental_name": target_rental.get("name") or None,
                    "reopens": st.setup_rental_reopen_attempts,
                    "max_reopens": RENTAL_PICKER_MAX_REOPENS,
                    "reason": (
                        f"required rental_support {exp_id} ({exp_name}) is still unverified "
                        f"after {st.setup_rental_reopen_attempts} rental_picker reopens"
                    ),
                }
                return result
        if step_tag == "step1_idol":
            st.setup_rental_reopen_attempts = 0
            st.setup_challenge_items_done = False
            st.setup_challenge_slot_idx = 0
            st.setup_challenge_picking_item = ""
            st.setup_challenge_equipped.clear()
            st.setup_slot_fill_attempts.clear()
            st.setup_slot_filled_count.clear()
            st.setup_last_slot_idx.clear()
            st.setup_next_stuck_on_preset.clear()
            header_raw = _extract_step1_idol_header(v)
            header_info = _parse_step1_idol_header(v, _header=header_raw)
            if header_info is not None:
                result["parsed"]["detected_idol"] = header_info.character_name
                result["parsed"]["detected_card"] = header_info.full_name
                result["parsed"]["detected_card_id"] = header_info.id
                result["parsed"]["detected_plan"] = header_info.plan
                if header_info.id:
                    if not st.setup_idol_trail:
                        st.setup_idol_pos = 0
                        st.setup_idol_trail[header_info.id] = 0
                    elif header_info.id != st.setup_idol_last_id:
                        st.setup_idol_pos += 1 if st.setup_idol_dir == "next" else -1
                        st.setup_idol_trail[header_info.id] = st.setup_idol_pos
                        if not st.dry_run and len(st.setup_idol_trail) >= 2:
                            _save_idol_carousel_order(st.run_data_dir, st.setup_idol_trail)
                    st.setup_idol_last_id = header_info.id
            uncatalogued_key = (
                _step1_idol_uncatalogued_contradicts(st, header_raw)
                if header_info is None
                else None
            )
            if (header_info is None and uncatalogued_key is None) or (
                not st.idol and not _step1_idol_matches(st, header_info)
            ):
                result["recommendation"] = {"action": "wait_idol", "reason": "need an unambiguous matching idol card"}
                return result
            if not st.idol:
                assert header_info is not None
                st.apply_idol(header_info, override_plan=True)
            else:
                if header_info is not None and _step1_idol_matches(st, header_info):
                    st.apply_idol(header_info, override_plan=True)
                    st.setup_idol_steps = 0
                    st.setup_idol_seen.clear()
                    st.setup_idol_dir = "next"
                    st.setup_idol_last_key = ""
                    st.setup_idol_reversed = False
                    st.setup_idol_unchanged_streak = 0
                    st.setup_idol_trail.clear()
                    st.setup_idol_pos = 0
                    st.setup_idol_last_id = ""
                else:
                    # Requested idol does not match the highlighted header card:
                    # NEVER fall through to `次へ`; step the bottom carousel instead.
                    if header_info is not None:
                        header_key = header_info.id or header_info.full_name or header_info.character_name
                    else:
                        header_key = uncatalogued_key or ""
                    # Linear carousel boundary: wait up to `STEP1_IDOL_SETTLE_WAITS` unchanged
                    # reads for the 3D idol swap animation (~2.5s) to settle before treating the
                    # unchanged header as a true carousel edge (reverse once, then stop safely).
                    same_as_last = bool(header_key) and header_key == st.setup_idol_last_key
                    if same_as_last:
                        if st.setup_idol_unchanged_streak < STEP1_IDOL_SETTLE_WAITS:
                            st.setup_idol_unchanged_streak += 1
                            rec_wait: dict[str, Any] = {
                                "action": "wait_idol",
                                "step": step_tag,
                                "requested_idol": st.idol,
                                "reason": "awaiting idol swap animation",
                            }
                            if header_key:
                                rec_wait["current_idol"] = header_key
                            result["recommendation"] = rec_wait
                            return result
                        hit_boundary = True
                    else:
                        st.setup_idol_unchanged_streak = 0
                        hit_boundary = False
                    exhausted = hit_boundary and st.setup_idol_reversed
                    wrapped = (
                        not st.setup_idol_reversed
                        and bool(header_key)
                        and len(st.setup_idol_seen) >= 2
                        and header_key == st.setup_idol_seen[0]
                    )
                    capped = st.setup_idol_steps >= STEP1_IDOL_MAX_STEPS
                    if exhausted or wrapped or capped:
                        stop_reason = (
                            "carousel_exhausted"
                            if exhausted
                            else ("carousel_wrapped" if wrapped else "max_steps")
                        )
                        result["recommendation"] = {
                            "action": "stop_idol_not_found",
                            "step": step_tag,
                            "requested_idol": st.idol,
                            "requested_plan": st.plan if st.plan_explicit else "",
                            "reason": stop_reason,
                            "steps": st.setup_idol_steps,
                            "seen_idols": list(st.setup_idol_seen),
                        }
                        return result
                    base_dir = (
                        _step1_idol_initial_dir(st, header_info)
                        if st.setup_idol_steps == 0 and not st.setup_idol_reversed
                        else st.setup_idol_dir
                    )
                    will_reverse = hit_boundary and not st.setup_idol_reversed
                    target_dir = ("prev" if base_dir == "next" else "next") if will_reverse else base_dir
                    is_prev = target_dir == "prev"
                    carousel_pt = _step1_idol_carousel_point(v, prev=is_prev)
                    if carousel_pt is None:
                        result["recommendation"] = {
                            "action": "wait_idol",
                            "step": step_tag,
                            "requested_idol": st.idol,
                            "reason": "carousel anchors not visible",
                        }
                        return result
                    st.setup_idol_dir = target_dir
                    if will_reverse:
                        st.setup_idol_reversed = True
                    if header_key and header_key not in st.setup_idol_seen:
                        st.setup_idol_seen.append(header_key)
                    st.setup_idol_last_key = header_key
                    st.setup_idol_unchanged_streak = 0
                    st.setup_idol_steps += 1
                    rec_next_idol: dict[str, Any] = {
                        "action": "prev_idol" if is_prev else "next_idol",
                        "step": step_tag,
                        "requested_idol": st.idol,
                    }
                    if header_key:
                        rec_next_idol["current_idol"] = header_key
                    result["recommendation"] = rec_next_idol
                    result["planned_tap"] = {
                        "label": "前のアイドル" if is_prev else "次のアイドル",
                        "point": list(carousel_pt),
                        "reason": f"step idol carousel {'left' if is_prev else 'toward'} {st.idol}",
                    }
                    return result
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
        options = [e for e in v.all("button") if _clean(e.text) in ("次へ", "終了", "完了")
                   and e.state not in ("disabled", "dim")]
        next_btn = options[0] if len(options) == 1 else (None if options else final_retry._primary_next_fallback(v))
        result["parsed"] = {"failed": failed}
        result["recommendation"] = {
            "action": "advance_exam_ranking",
            "failed": failed,
        }
        if next_btn:
            result["planned_tap"] = {"label": next_btn.text, "point": list(next_btn.centre),
                                     "reason": f"advance exam ranking via verified {next_btn.text}"}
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
            planned_tap: dict[str, Any] = {
                "label": done_label,
                "point": list(done_el.centre),
                "reason": reason,
            }
            if action == "generate_memory":
                primary_pt, retry_pt = _memory_generate_tap_points(done_el)
                planned_tap["point"] = list(primary_pt)
                if retry_pt != primary_pt:
                    planned_tap["retry_point"] = list(retry_pt)
                planned_tap["hold"] = MEMORY_GENERATE_TAP_HOLD_S
            result["planned_tap"] = planned_tap
        elif (res.get("is_produce_complete") or info.is_memory_photo_select
              or any("メモリーにするフォト" in c for c in info.cues)
              or any(tok in _clean(" ".join(_all_texts(v))) for tok in _MEMORY_DETAIL_MARKERS)):
            result["parsed"]["needs_next"] = True
            result["recommendation"] = {
                "action": "wait_result", "reason": "await verified result advance control",
                "rank": res["rank"], "score": res["score"], "memory_generated": res["memory_generated"],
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
        btn = next(
            (
                e
                for kind in ("button", "text")
                for e in v.elements
                if e.kind == kind and re.fullmatch(r"プロデュース中(?:\d+週目)?", _clean(e.text))
            ),
            None,
        )
        if btn is None and not st.campaign_parent:
            btn = _find_exact_or_contains(v, ("プロデュース",), ("button", "text"))
        if btn is not None:
            prior = next((event for event in reversed(st.history) if event.get("planned_tap")), {})
            if (prior.get("screen") == "lobby" and (prior.get("recommendation") or {}).get("action") == "enter_produce"
                    and prior["planned_tap"].get("label") == btn.text):
                result["recommendation"] = {"action": "wait_start", "reason": "await Produce entry"}
                return result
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
        joined_scen = " ".join(_all_texts(v))
        joined_scen_upper = joined_scen.upper()
        on_hajime = (
            "定期公演『初』" in info.cues
            or any(w in joined_scen for w in ("定期公演", "『初』"))
            or "HAJIME" in joined_scen_upper
        )
        other_scenario: str | None = None
        if not on_hajime:
            if (
                "H.I.F" in info.cues
                or any(w in joined_scen_upper for w in ("H.I.F", "HATSUBOSHI IDOL", "HATSUBOSHIIDOL"))
                or any(w in joined_scen for w in ("初星アイドル", "選抜試験"))
            ):
                other_scenario = "H.I.F"
            elif (
                "N.I.A" in info.cues
                or any(w in joined_scen_upper for w in ("N.I.A", "NEXT IDOL AUDITION", "NEXTIDOLAUDITION"))
                or "ネクストアイドル" in joined_scen
            ):
                other_scenario = "N.I.A"

        if st.scenario == "初" and other_scenario is not None:
            # Carousel order (left -> right): 定期公演『初』 -> N.I.A -> H.I.F.
            # Tap the left `<` carousel arrow at (0.0500, 0.4906) to step back toward 定期公演『初』.
            result["recommendation"] = {
                "action": "switch_scenario",
                "from_scenario": other_scenario,
                "scenario": st.scenario,
                "difficulty": st.difficulty,
                "label": "前のシナリオ (<)",
            }
            result["planned_tap"] = {
                "label": "前のシナリオ (<)",
                "point": list(SCENARIO_PREV_ARROW_POINT),
                "reason": f"switch scenario from {other_scenario} toward 定期公演『初』 (<)",
            }
            return result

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
    drag_to: tuple[float, float] | None = None,
    hold: float | None = None,
    allow_cancel: bool = False,
    allow_unknown_dialog: bool = False,
    state: ProduceState | None = None,
    data_dir: Path | None = None,
    card_reroll: bool = False,
    prior_count: int | None = None,
    verified_retry: bool = False,
) -> dict[str, Any]:
    """Run `ProduceGuard.check_tap` before any tap or drag; abort with error step on `GuardBlocked`.

    `card_reroll=True` (the skill-card `再抽選` button) uses the stricter free-reroll gate instead.
    """
    from gk.agent import training_debit

    try:
        if (reason.startswith("confirm verified training at ")
                or _clean(el.text) == "実行する" and training_debit.present(view)):
            if (not training_debit.typed_guard() or dry_run or drag_to or state is None or data_dir is None
                    or not point or card_reroll or verified_retry):
                if state is not None:
                    state.training_execution = None
                raise GuardBlocked("invalid training request", category="training", label=el.text)
            audit = guard.check_training(view, el.text, reason, point, state, data_dir)
        elif verified_retry:
            if dry_run or drag_to or state is None or data_dir is None or not point:
                raise GuardBlocked("invalid retry request", category="final_retry", label=el.text)
            audit = final_retry.authorize(data_dir, state, guard, view, el, point)
        elif card_reroll:
            audit = guard.check_card_reroll(view, reason, prior_count=prior_count)
        else:
            from gk.agent import slot20
            audit = guard.check_tap(
                slot20.sanitize_challenge_badge_view(view),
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
        if drag_to is not None:
            await r.step(
                f"[dry_run] would drag 「{el.text}」 ({pt[0]:.3f},{pt[1]:.3f})→({drag_to[0]:.3f},{drag_to[1]:.3f}) · {reason}"
            )
        else:
            await r.step(f"[dry_run] would tap 「{el.text}」 @ ({pt[0]:.3f},{pt[1]:.3f}) · {reason}")
        return audit

    if drag_to is not None:
        await r.drag(pt, drag_to, reason, label=el.text)
    elif hold is not None and "hold" in inspect.signature(r.tap).parameters:
        await r.tap(el, reason, point=pt, hold=hold)
    else:
        await r.tap(el, reason, point=pt)
    return audit


def _parse_battle_mode(scene: Any, state: ProduceState) -> tuple[bool, float | None, float | None]:
    """Infer `(is_lesson, clear_score, perfect_score)` via Rust `parse_battle_hud` and `ProduceState`."""
    v = _as_view(scene) if scene is not None else View([], 0.0)
    hud = parse_battle_hud(v)
    clear_score = float(hud["clear_score"]) if hud.get("clear_score") is not None else None
    perfect_score = float(hud["perfect_score"]) if hud.get("perfect_score") is not None else None
    joined = " ".join(_all_texts(v))

    if hud.get("is_lesson_cue") and not any(w in joined for w in ("中間試験", "最終試験")):
        return True, clear_score, perfect_score
    if hud.get("is_exam_cue"):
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
    """Infer whether the active lesson is an SP lesson from Rust `parse_battle_hud` or latest schedule choice."""
    if view is not None and parse_battle_hud(view).get("is_sp"):
        return True
    for ev in reversed(state.history):
        if ev.get("screen") == "week_schedule":
            rec = ev.get("recommendation") or {}
            act = rec.get("action")
            if isinstance(act, Mapping) and act.get("sp") is not None:
                return bool(act["sp"])
            if rec.get("kind") == "confirm_selected":
                continue  # SELECT alone often has no lesson metadata. Look at the preceding pick.
            ranked = rec.get("ranked")
            if isinstance(ranked, Sequence) and ranked and isinstance(ranked[0], Mapping):
                if ranked[0].get("sp") is not None:
                    return bool(ranked[0]["sp"])
            break
    return False


def _infer_exam_kind(view: View | None, state: ProduceState) -> str:
    """Infer `'midterm'` or `'final'` from Rust `parse_battle_hud`, `produce_master.week_schedule`, or `state.week`."""
    if view is not None:
        joined = " ".join(_all_texts(view))
        if "最終試験" in joined:
            return "final"
        if "中間試験" in joined:
            return "midterm"
        hud = parse_battle_hud(view)
        turns_left = hud.get("turns_left")
        if turns_left is not None and int(turns_left) >= 12:
            return "final"
        rival_score = hud.get("rival_score")
        if rival_score is not None and int(rival_score) >= 30_000:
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


def _known_challenge_items(previous: Sequence[str], observed: Sequence[str]) -> list[str]:
    """Persistent Challenge gear cannot be consumed. Keep corroborated names up to three slots."""
    known = [n for n in dict.fromkeys(previous) if n in slot20.CHALLENGE_ITEMS]
    union = list(dict.fromkeys([*known, *(n for n in observed if n in slot20.CHALLENGE_ITEMS)]))
    return union if len(union) <= 3 else known if len(known) <= 3 else []


def _merge_battle_items(
    existing: Sequence[str],
    incoming: Sequence[str] | None,
    *,
    sig_item: str = "",
    plan: str | None = None,
) -> list[str]:
    """Merge battle-read P-items while union-preserving the idol's signature P-item (preferring `+`), then snap
    the list to masterdata names (`gk.exam.resolve`; one entry per item, description fragments dropped)."""
    cleaned_incoming = [str(it).strip() for it in (incoming or ()) if str(it).strip()]
    cleaned_existing = [str(it).strip() for it in existing if str(it).strip()]
    base_items = cleaned_incoming if cleaned_incoming else cleaned_existing
    if cleaned_incoming:
        # A clipped P-item list must not erase known gear between weekly decisions.
        base_items = [n for n in cleaned_incoming if n not in slot20.CHALLENGE_ITEMS]
        base_items.extend(_known_challenge_items(cleaned_existing, cleaned_incoming))
    out: list[str] = []
    by_base: dict[str, int] = {}
    for it in base_items:
        b = _base_card_name(it)
        if b in by_base:
            idx = by_base[b]
            if it.endswith("+") and not out[idx].endswith("+"):
                out[idx] = it
        else:
            by_base[b] = len(out)
            out.append(it)
    sig_clean = (sig_item or "").strip()
    if sig_clean:
        sig_base = _base_card_name(sig_clean)
        candidates = [sig_clean]
        for src in (cleaned_existing, cleaned_incoming):
            for it in src:
                if _base_card_name(it) == sig_base:
                    candidates.append(it)
        preferred_sig = next((c for c in candidates if c.endswith("+")), sig_clean)
        if sig_base in by_base:
            out[by_base[sig_base]] = preferred_sig
        else:
            out.insert(0, preferred_sig)
    return resolve.canonical_list("item", out, plan=plan, unique=True)


def _pre_lesson_transition(event: Mapping[str, Any], week: int) -> bool:
    """Only passive transitions or pre-lesson reward popups may separate SELECT from battle."""
    if event.get("dry_run") or (event.get("week") is not None and event.get("week") != week):
        return False
    screen = event.get("screen")
    if screen in ("unknown", "event_choice"):
        return True
    if screen == "week_schedule" and not event.get("planned_tap"):
        return True
    if screen == "popup_reward":
        rec = event.get("recommendation") or {}
        return not event.get("planned_tap") or rec.get("action") == "dismiss_popup"
    if screen in ("card_pick", "drink_pick") and not event.get("planned_tap") and not event.get("recommendation"):
        return True
    if screen == "scenario_select" and not event.get("planned_tap"):
        return True
    return False


def _confirmed_lesson(state: ProduceState) -> tuple[int, Mapping[str, Any]] | None:
    """A lesson pick followed by SELECT and only the transition into battle."""
    history = state.history
    end = len(history)
    if end and history[-1].get("screen") == "lesson_or_exam":
        end -= 1
    while end and _pre_lesson_transition(history[end - 1], state.week):
        end -= 1
    # Low stamina can insert a start confirmation after confirm_selected (with or without a fading repeat).
    if end >= 3 and history[end - 1].get("screen") == "setup_modal":
        modal = history[end - 1]
        if (modal.get("week") == state.week and not modal.get("dry_run")
                and modal.get("recommendation") == {"action": "dismiss_setup_modal", "modal": "confirm_dialog"}
                and (modal.get("planned_tap") or {}).get("label") == "開始する"):
            end -= 1
    elif end >= 4 and history[end-2].get("screen") == "setup_modal":
        confirm, modal, repeat = history[end-3:end]
        if (modal.get("week") != state.week or modal.get("dry_run")
                or modal.get("recommendation") != {"action": "dismiss_setup_modal", "modal": "confirm_dialog"}
                or (modal.get("planned_tap") or {}).get("label") != "開始する"
                or not confirm.get("ts", 0) < modal.get("ts", 0) < repeat.get("ts", 0)
                or repeat.get("screen") != "week_schedule"):
            return None
        history = history[:end-2] + [repeat]
        end -= 1
    # During the fade into a confirmed lesson the same subject can
    # briefly be seen again, minus its SP icon. Never use that final
    # clipped tile as a new choice or a source for the lesson difficulty.
    if end >= 3 and (history[end-2].get("recommendation") or {}).get("kind") == "confirm_selected":
        original, confirm, repeat = history[end-3:end]
        first = (original.get("recommendation") or {}).get("action")
        last = (repeat.get("recommendation") or {}).get("action")
        spec = state.last_battle_spec or {}
        if (isinstance(first, Mapping) and isinstance(last, Mapping)
                and first.get("kind") == last.get("kind") == "lesson"
                and first.get("stat") in ("vo", "da", "vi")
                and first["stat"] == last.get("stat") == spec.get("turn_type")
                and spec.get("kind") == "lesson" and spec.get("week") == state.week
                and all(e.get("week") == state.week and e.get("screen") == "week_schedule"
                        and isinstance(e.get("planned_tap"), Mapping) for e in (original, confirm, repeat))
                and first.get("label") and first["label"] == last.get("label")
                and first["label"] == original["planned_tap"].get("label") == repeat["planned_tap"].get("label")
                and original.get("ts", 0) > 0 and original["ts"] < confirm.get("ts", 0) < repeat.get("ts", 0)):
            end -= 1
    if end == 1:
        confirm = history[0]
        rec = confirm.get("recommendation") or {}
        ptap = confirm.get("planned_tap")
        if (confirm.get("screen") == "week_schedule"
                and isinstance(ptap, Mapping)
                and rec.get("kind") == "confirm_selected"):
            action = rec.get("action")
            if isinstance(action, Mapping) and action.get("kind") == "lesson":
                return 0, action
            label = _clean(unicodedata.normalize("NFKC", str(ptap.get("label") or "")))
            if (not _is_merged_schedule_text(label)
                    and "レッスン" in label
                    and "追い込み" not in label
                    and "おいこみ" not in label):
                m = re.search(r"(Vo|Da|Vi)\.?", label, re.IGNORECASE)
                if m:
                    spec = state.last_battle_spec or {}
                    return 0, {
                        "kind": "lesson",
                        "stat": m.group(1).lower(),
                        "sp": bool(spec.get("sp") or "SP" in label.upper()),
                        "label": str(ptap.get("label") or ""),
                    }
        return None
    if end < 2:
        return None
    confirm_idx = end - 1
    pick_idx = end - 2
    while (pick_idx >= 0 and history[pick_idx].get("screen") == "week_schedule"
           and not history[pick_idx].get("planned_tap")):
        pick_idx -= 1
    if pick_idx < 0:
        return None
    pick, confirm = history[pick_idx], history[confirm_idx]
    if any(e.get("screen") != "week_schedule" or not e.get("planned_tap") for e in (pick, confirm)):
        return None
    action = (pick.get("recommendation") or {}).get("action")
    if not isinstance(action, Mapping) or action.get("kind") != "lesson":
        return None
    if (confirm.get("recommendation") or {}).get("kind") != "confirm_selected":
        return None
    return pick_idx, action


def _pending_campaign_battle_entry(
    state: ProduceState,
    *,
    include_current_history: bool = False,
) -> Mapping[str, Any] | None:
    """Return confirmed lesson/oikomi/exam metadata on `state.week` that has not yet handed off to battle."""
    history = [*state.prior_history, *state.history] if include_current_history else list(state.prior_history)
    end = len(history)
    while end and _pre_lesson_transition(history[end - 1], state.week):
        end -= 1
    if end >= 2 and history[end - 1].get("screen") == "setup_modal":
        modal = history[end - 1]
        if (
            not modal.get("dry_run")
            and modal.get("week") in (state.week, None)
            and (modal.get("planned_tap") or {}).get("label") in ("開始する", "挑戦する")
        ):
            end -= 1
            while end and _pre_lesson_transition(history[end - 1], state.week):
                end -= 1
    if end < 1:
        return None
    last = history[end - 1]
    if (
        last.get("screen") != "week_schedule"
        or last.get("dry_run")
        or not last.get("planned_tap")
        or last.get("week") not in (state.week, None)
    ):
        return None
    rec = last.get("recommendation") or {}
    if rec.get("kind") == "exam":
        return {
            "kind": "exam",
            "label": rec.get("label") or (last.get("planned_tap") or {}).get("label"),
        }
    if rec.get("kind") != "confirm_selected":
        return None
    direct_action = rec.get("action")
    if isinstance(direct_action, Mapping) and direct_action.get("kind") in ("lesson", "oikomi", "exam"):
        return dict(direct_action)
    pick_idx = end - 2
    while (
        pick_idx >= 0
        and history[pick_idx].get("screen") == "week_schedule"
        and not history[pick_idx].get("planned_tap")
        and history[pick_idx].get("week") in (state.week, None)
    ):
        pick_idx -= 1
    if pick_idx < 0:
        return None
    pick = history[pick_idx]
    if (
        pick.get("screen") != "week_schedule"
        or pick.get("dry_run")
        or not pick.get("planned_tap")
        or pick.get("week") not in (state.week, None)
    ):
        return None
    pick_rec = pick.get("recommendation") or {}
    action = pick_rec.get("action")
    if isinstance(action, Mapping) and action.get("kind") in ("lesson", "oikomi", "exam"):
        return dict(action)
    if pick_rec.get("kind") in ("lesson", "oikomi", "exam"):
        return {
            "kind": pick_rec.get("kind"),
            "stat": pick_rec.get("stat"),
            "sp": bool(pick_rec.get("sp")),
            "label": pick_rec.get("label") or (pick.get("planned_tap") or {}).get("label"),
        }
    return None


def _verify_pending_campaign_battle_entry(
    view: View,
    state: ProduceState,
    *,
    guard: ProduceGuard,
) -> Mapping[str, Any] | None:
    """Return pending battle metadata when `view` is a fresh Turn 1 `lesson_or_exam` matching `prior_history`."""
    if view.dialog or guard.classify(view).dangerous:
        return None
    pending = _pending_campaign_battle_entry(state, include_current_history=False)
    if pending is None:
        return None
    hud = parse_battle_hud(view)
    kind = str(pending.get("kind") or "")
    turns_left = hud.get("turns_left")
    if kind in ("lesson", "oikomi"):
        if hud.get("is_exam_cue"):
            return None
        lspec = produce_master.lesson_spec(
            state.week,
            sp=bool(pending.get("sp")),
            family=state.family or state.specialty or None,
        )
        if turns_left is not None and lspec is not None and lspec.turns > 0 and int(turns_left) != lspec.turns:
            return None
        return pending
    if kind == "exam":
        if hud.get("is_lesson_cue"):
            return None
        espec = produce_master.exam_spec(_infer_exam_kind(view, state), idol=state.idol or None)
        if turns_left is not None and espec is not None and espec.turns > 0 and int(turns_left) != espec.turns:
            return None
        return pending
    return None


def _verify_pending_full_hp_event_modal(
    view: View,
    state: ProduceState,
    *,
    guard: ProduceGuard,
) -> bool:
    """Return True when `view` is a verified full-HP event recovery modal matching `prior_history`."""
    info = inspect_produce_screen(view, guard=guard)
    if info.kind != "setup_modal" or info.modal_title != _FULL_HP_RECOVERY_MODAL_TITLE or info.danger.dangerous:
        return False
    if state.stamina is None or state.max_stamina is None or state.max_stamina <= 0 or state.stamina < state.max_stamina:
        return False
    last_tapped = next(
        (ev for ev in reversed(state.prior_history) if ev.get("planned_tap")),
        None,
    )
    if not last_tapped:
        return False
    if last_tapped.get("week") not in (state.week, None):
        return False
    return (
        last_tapped.get("screen") == "event_choice"
        and (last_tapped.get("recommendation") or {}).get("action") == "confirm_choice"
    )


_REOPEN_LABELS = {"プロデュース中", "プロデュース再開", "再開する"}


def _is_reopen_label(label: str) -> bool:
    c = _clean(label)
    return c in _REOPEN_LABELS or bool(re.fullmatch(r"プロデュース中(?:\d+週目)?", c))


def _campaign_reopen(view: View) -> bool:
    for e in view.elements:
        c = _clean(e.text)
        if c == "プロデュース再開" or re.fullmatch(r"プロデュース中(?:\d+週目)?", c):
            return True
    return False


def _campaign_week_matches(view: View, opening: str, state: ProduceState) -> bool:
    if opening not in ("reopen", "week_schedule"):
        return True
    visible = {
        int(m[1])
        for el in view.elements
        if (m := re.fullmatch(r"(?:プロデュース中)?(\d+)(?:/\d+)?週目", _clean(el.text)))
    }
    return not visible or visible in ({state.week}, {state.week + 1})


def _resume_challenge(data_dir: Path, state: ProduceState, screen: str) -> str | None:
    """Direct re-entry is recent and in-Produce. Exact named resumes have their own preflights."""
    if state.dry_run or screen not in campaign_state.DIRECT_SCREENS:
        return None
    try:
        return campaign_state.restore(data_dir, state, interrupted_battle=screen == "lesson_or_exam")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _apply_observed_stat_gain(state: ProduceState, v: View) -> dict[str, int]:
    """Apply post-lesson/exam stat-up banner gains when the displayed total matches `cur + delta`."""
    numbers = {_clean(e.text) for e in v.elements if _clean(e.text)}
    applied: dict[str, int] = {}
    for text in numbers:
        if match := re.search(r"(Vo|Da|Vi)\.?が(\d+)上昇した", text, re.IGNORECASE):
            key = match[1].lower()
            delta = int(match[2])
            cur = state.stats.get(key)
            if delta > 0 and isinstance(cur, int) and cur > 0:
                cap = LEGEND_STAT_CAPS[key] if state.difficulty == "legend" else 3000
                target = min(cap, cur + delta)
                if target > cur and str(target) in numbers:
                    state.stats[key] = target
                    state._stat_filter.seed(key, target)
                    state.stats_suspect.pop(key, None)
                    applied[key] = target
    return applied


def _resume_stopped_lesson(data_dir: Path, state: ProduceState, run_id: str, *, reward: View | None = None) -> bool:
    """Restore map context from the explicitly named last interrupted lesson. Never reuse tap plans."""
    if not exact_idol(state.idol) or Path(run_id).name != run_id:
        return False
    try:
        recent = campaign_state.segments(data_dir, state)[::-1]
        if not recent or recent[0]["run_id"] != run_id:
            return False
        previous = ProduceState.from_dict(recent[0])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
    spec = previous.last_battle_spec or {}
    if reward is not None:
        # Match the displayed post-lesson totals against the saved pre-lesson stats.
        numbers = {_clean(e.text) for e in reward.elements}
        matching = set()
        for text in numbers:
            if match := re.search(r"(Vo|Da|Vi)\.?が(\d+)上昇した", text, re.IGNORECASE):
                key = match[1].lower()
                if str(previous.stats.get(key, 0) + int(match[2])) in numbers:
                    matching.add(key)
        if len(matching) < 2 or previous.status != "stopped":
            return False
        while previous.history and previous.history[-1]["screen"] == "unknown":
            previous.history.pop()
    # A failed verification on entry creates a segment with just the handoff.
    # Follow only consecutive matching segments back to an actual confirmed lesson.
    windows = []
    segment_week = previous.week
    pre_lesson_entry = False
    for i, row in enumerate(recent):
        segment = previous if not i else ProduceState.from_dict(row)
        if i:
            child = recent[i - 1]
            link = child.get("campaign_parent") or child["history"][0].get("resume_lesson")
            if (link and link != segment.run_id) or previous.campaign_origin != segment.campaign_origin:
                return False
        battle = segment.last_battle_spec or {}
        eff_week, seg_pending = _effective_lesson_week(segment)
        in_lesson = (
            bool(segment.history)
            and segment.history[-1].get("screen") == "lesson_or_exam"
            and battle.get("kind") == "lesson"
            and (
                battle.get("week") == segment.week
                or (eff_week != segment.week and battle.get("week") in (eff_week, None))
            )
            and (not battle.get("turn_type") or not spec.get("turn_type")
                 or battle.get("turn_type") == spec.get("turn_type"))
        )
        if i == 0:
            pre_lesson_stop = (
                reward is None
                and segment.status == "stopped"
                and not battle
                and seg_pending is not None
                and seg_pending[1].get("kind") == "lesson"
                and segment.history[seg_pending[0]].get("week") in (eff_week, segment.week, None)
                and bool(segment.history)
                and segment.history[-1].get("screen") == "unknown"
                and all(_pre_lesson_transition(ev, eff_week) for ev in segment.history[seg_pending[0] + 2:])
            )
        else:
            pre_lesson_stop = (
                not battle
                and bool(segment.history)
                and _pre_lesson_transition(segment.history[-1], eff_week)
            )
        if (segment.status not in ("stopped", "failed") or segment.dry_run
                or not (in_lesson or pre_lesson_stop)
                or any(getattr(state, k) != getattr(segment, k) for k in ("idol", "plan", "difficulty", "scenario"))
                or segment.week != previous.week
                or not produce_master.lesson_spec(eff_week)):
            return False
        if not i:
            segment_week = eff_week
            pre_lesson_entry = pre_lesson_stop
        if previous.campaign_origin and previous.campaign_origin == segment.campaign_origin:
            windows.append((segment.started_at, segment.updated_at))
        pending = seg_pending
        if pending:
            if (spec.get("turn_type") and pending[1].get("stat")
                    and pending[1].get("stat") != spec.get("turn_type")):
                return False
            break
        only_handoff_after_transitions = (
            bool(segment.history)
            and segment.history[-1].get("screen") == "lesson_or_exam"
            and not segment.history[-1].get("planned_tap")
            and (segment.history[-1].get("recommendation") or {}).get("action") == "handoff_battle"
            and all(_pre_lesson_transition(ev, eff_week) for ev in segment.history[:-1])
        )
        if not only_handoff_after_transitions:
            return False
    else:
        return False
    try:
        campaign_state.restore(
            data_dir,
            state,
            expected_id=run_id,
            interrupted_battle=reward is None and not pre_lesson_entry,
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
    if segment_week > state.week:
        state.week = segment_week
        state.weeks_remaining = max(0, state.total_weeks - state.week)
        state.weeks_to_exam = (
            state.weeks_remaining if state.week > state.midterm_week else state.midterm_week - state.week
        )
    if reward is not None:
        return True
    if pre_lesson_entry:
        state.resume_lesson = {
            **pending[1],
            "trace_windows": [],
            "lesson_limit_up": 0,
            "sp": bool(pending[1].get("sp")),
            "pre_lesson": True,
        }
        return True
    state.resume_lesson = {**pending[1], "trace_windows": windows, "lesson_limit_up": spec.get("lesson_limit_up", 0),
                           "sp": bool(spec.get("sp") or pending[1].get("sp"))}
    # A later verification-only handoff may have misclassified the icon. Recover the
    # original selected subject's intro, never the current remaining/preview number.
    intro_state = segment if segment_week == segment.week else ProduceState.from_dict({**segment.to_dict(), "week": segment_week})
    intro, cap = _intro_lesson_targets(intro_state, segment.family or segment.specialty or None)
    if (intro and pending[1].get("stat") == battle.get("turn_type") and battle.get("turn_type")
            and (cap or (intro.clear_score == battle.get("clear_score")
                         and intro.clear_score not in segment.stats.values()
                         and intro.clear_score != segment.stamina))):
        state.resume_lesson.update(sp=intro.kind == "sp", verified_intro=True)
        if cap:
            state.resume_lesson["lesson_limit_up"] = cap - intro.perfect_score
    return True


def _effective_lesson_week(state: ProduceState) -> tuple[int, tuple[int, Mapping[str, Any]] | None]:
    """Return `(effective_week, confirmed_lesson)` advancing 1 stale week when prior schedule corroborated it."""
    current = _confirmed_lesson(state)
    if current and produce_master.lesson_spec(state.week) is None and produce_master.lesson_spec(state.week + 1):
        index, _ = current
        steps = (produce_master.week_schedule(state.week) or {}).get("steps") or []
        before = state.history[:index]
        prior = [i for i, e in enumerate(before) if e.get("screen") == "week_schedule"]
        if len(prior) >= 2:
            pick, confirm = (before[i] for i in prior[-2:])
            if (pick.get("week") == confirm.get("week") == state.week
                    and pick.get("planned_tap") and confirm.get("planned_tap")
                    and (pick.get("recommendation") or {}).get("kind") in steps
                    and (confirm.get("recommendation") or {}).get("kind") == "confirm_selected"
                    and any(e.get("screen") == "popup_reward" for e in before[prior[-1] + 1:])):
                return state.week + 1, current
        if prior:
            pick = before[prior[-1]]
            if (pick.get("week") == state.week
                    and pick.get("planned_tap")
                    and (pick.get("recommendation") or {}).get("kind") in [*steps, "rest"]
                    and any(e.get("screen") == "setup_modal" and e.get("planned_tap")
                            for e in before[prior[-1] + 1:])):
                return state.week + 1, current
    return state.week, current


def _lesson_context(r: Run, state: ProduceState) -> Mapping[str, Any]:
    """Recover a missing lesson week only from corroborated schedule history."""
    if state.dry_run or state.difficulty != "legend":
        return {}
    eff_week, current = _effective_lesson_week(state)
    if current:
        if eff_week > state.week:
            state.week = eff_week
            state.weeks_remaining = max(0, state.total_weeks - state.week)
            if state.weeks_to_exam is not None:
                state.weeks_to_exam = max(0, state.weeks_to_exam - 1)
        return current[1]
    # A new live run may begin directly on the lesson after a stopped transition.
    if ((state.week != 1 and not state.campaign_parent) or not exact_idol(state.idol) or not state.history
            or state.history[-1].get("screen") != "lesson_or_exam"
            or any(e.get("screen") not in ("unknown", "event_choice") for e in state.history[:-1])):
        return {}
    data_dir = _data_dir_for(r)
    try:
        records = campaign_state.segments(data_dir, state)
        if not records:
            return {}
        previous = ProduceState.from_dict(records[-1])
        pending = _confirmed_lesson(previous)
        if (previous.status != "stopped" or not pending or previous.history[-1].get("screen") != "unknown"
                or not 0 <= state.started_at - previous.updated_at <= 600
                or not produce_master.lesson_spec(previous.week)):
            return {}
        if not state.campaign_parent:
            campaign_state.restore(data_dir, state, interrupted_battle=True)
        elif state.campaign_parent != previous.run_id:
            return {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}
    return pending[1]


def _lesson_intro_hint(v: View) -> list[int]:
    """During the lesson intro, the turn counter and unlabeled CLEAR can precede SKIP."""
    labels = [norm(e.text) for e in v.elements]
    if not any(re.search("残り[夕タ]", t) for t in labels):
        return []
    return [int(t) for t in labels if re.fullmatch(r"[0-9]{2,3}", t)]


def _intro_lesson_targets(state: ProduceState, family: str | None) -> tuple[produce_master.LessonSpec | None, int | None]:
    """Match intro cues against the two exact master tiers for this confirmed lesson week."""
    candidates = [s for sp in (False, True)
                  if (s := produce_master.lesson_spec(state.week, sp=sp, family=family))]
    hints = set()
    for ev in reversed(state.history[:-1]):
        if ev.get("screen") not in ("unknown", "event_choice"):
            break
        hints.update(ev.get("lesson_clear_hints") or ())
        choice = (ev.get("recommendation") or {}).get("choice") or ""
        cap = re.search(r"PERFECT上限UP([0-9]+)→([0-9]+)", norm(choice))
        if cap:
            before, after = map(int, cap.groups())
            for spec in candidates:
                if before == spec.perfect_score and 0 < after - before <= 90:
                    return spec, after
    matches = [s for s in candidates if s.clear_score in hints]
    return (matches[0], None) if len(matches) == 1 else (None, None)


def _attach_loadout_battle_policy(target: dict[str, Any], state: ProduceState) -> None:
    """Copy optional per-loadout `plan_weights` and `battle_policy` from `state.terminal_setup`."""
    setup = getattr(state, "terminal_setup", None)
    if not isinstance(setup, Mapping):
        return
    if setup.get("plan_weights") is not None:
        pw = setup["plan_weights"]
        target["plan_weights"] = dict(pw) if isinstance(pw, Mapping) else pw
    if setup.get("battle_policy") is not None:
        target["battle_policy"] = setup["battle_policy"]


def _exam_battle_spec(state: ProduceState, exam_kind: str) -> dict[str, Any] | None:
    """Build each candidate from unscaled master data, including its own pass line and utility."""
    espec = produce_master.exam_spec(exam_kind, idol=state.idol or None)
    if espec is None:
        return None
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
    _apply_rival_boost(battle_spec, state.rival_mult())
    battle_spec["battle_utility"] = _battle_utility_for(state, battle_spec, False)
    return battle_spec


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
) -> str:
    """Delegate an active produce lesson or exam battle to `road.play_battle` and sync drinks/stamina back.

    Consults `produce_master.lesson_spec` (for lessons) and `produce_master.exam_spec` (for W10 midterm
    and W18 final exams) so HUD gaps fall back to exact masterdata thresholds, turn counts, score
    curves, criteria weights, and rival rank targets.
    """
    if view is not None:
        from gk.agent import battle_targets

        if not battle_targets.is_battle_pile_picker(view):
            sync_bottom_bar_drinks(state, view)
            await _recover_visible_drinks(r, state, view, battle=True)
    inferred_lesson, parsed_clear, parsed_perfect = _parse_battle_mode(view, state)
    eff_lesson = inferred_lesson if is_lesson is None else bool(is_lesson)
    eff_clear = parsed_clear if clear_score is None else clear_score
    eff_perfect = parsed_perfect if perfect_score is None else perfect_score

    battle_spec: dict[str, Any] | None = None
    if eff_lesson:
        context = state.resume_lesson or _lesson_context(r, state)
        pre_lesson = bool(context.get("pre_lesson"))
        resumed = state.resume_lesson is not None and not pre_lesson
        state.resume_lesson = None
        verified_intro = resumed and context.get("verified_intro")
        is_sp = bool(context.get("sp")) or (not verified_intro and _infer_lesson_sp(view, state))
        if not verified_intro and not is_sp and not state.dry_run and hasattr(r, "frame"):
            from gk.agent.lesson_hud import lesson_sp_visible

            is_sp = lesson_sp_visible(await r.frame())
        if resumed:
            # A mid-lesson dial shows the remaining gap, sometimes alongside a projected gap.
            eff_clear, eff_perfect = clear_score, perfect_score
        elif clear_score is None and eff_clear == state.stamina:
            eff_clear = None
        family_arg = state.family or state.specialty or None
        lspec = produce_master.lesson_spec(
            state.week,
            sp=is_sp,
            family=family_arg,
        )
        if context and not resumed:
            intro, cap = _intro_lesson_targets(state, family_arg)
            if intro and (cap or eff_clear is None or eff_clear < 40 or eff_clear == state.stamina):
                lspec = intro
                eff_clear = float(intro.clear_score)
                if cap:
                    eff_perfect = float(cap)
        # When `state.week` is stale (e.g. off by 1 week after a resumed intermediate screen) and HUD
        # clearly read `CLEARまで` >= 40, recover the exact tier from unique Legend clear thresholds
        # so `perfect_score` is wired rather than falling back to `None`.
        if (
            eff_clear is not None
            and eff_clear >= 40
            and (
                lspec is None
                or abs(eff_clear - lspec.clear_score) > max(5.0, 0.15 * lspec.clear_score)
            )
        ):
            best_spec = None
            best_diff: float | None = None
            for cand_sp in (is_sp, not is_sp):
                for cand_tier in range(1, 6):
                    cand = produce_master.lesson_spec(None, sp=cand_sp, family=family_arg, tier=cand_tier)
                    if cand is None or cand.clear_score <= 0:
                        continue
                    diff = abs(eff_clear - cand.clear_score)
                    if diff <= max(5.0, 0.15 * cand.clear_score) and (best_diff is None or diff < best_diff):
                        best_diff = diff
                        best_spec = cand
            if best_spec is not None:
                lspec = best_spec
        lesson_turn_type: str | None = context.get("stat")
        for ev in reversed(state.history):
            if ev.get("screen") == "week_schedule":
                rec = ev.get("recommendation") or {}
                cand_stat = rec.get("stat")
                if not cand_stat and isinstance(rec.get("action"), Mapping):
                    cand_stat = rec["action"].get("stat")
                if not cand_stat and isinstance(rec.get("ranked"), Sequence) and rec["ranked"]:
                    first_rec = rec["ranked"][0]
                    if isinstance(first_rec, Mapping):
                        cand_stat = first_rec.get("stat")
                if isinstance(cand_stat, str):
                    low = cand_stat.strip().lower()
                    if low in ("vo", "da", "vi"):
                        lesson_turn_type = low
                        break
                lbl = str(rec.get("label") or "")
                for tok, code in (("ボーカル", "vo"), ("ダンス", "da"), ("ビジュアル", "vi"), ("vo", "vo"), ("da", "da"), ("vi", "vi")):
                    if tok in lbl.lower():
                        lesson_turn_type = code
                        break
                if lesson_turn_type:
                    break
        if lesson_turn_type is None and view is not None:
            joined_v = " ".join(_all_texts(view))
            for tok, code in (("ボーカルレッスン", "vo"), ("ダンスレッスン", "da"), ("ビジュアルレッスン", "vi")):
                if tok in joined_v:
                    lesson_turn_type = code
                    break
        if lspec is not None:
            # Prefer clearly read HUD `CLEARまで`/`PERFECTまで`; fall back to exact masterdata
            # when OCR is missing or implausibly out of range (e.g. truncated `4.0` vs `60.0`).
            if eff_clear is None or (
                lspec.clear_score > 0
                and (eff_clear < 0.5 * lspec.clear_score or eff_clear > 1.5 * lspec.clear_score)
            ):
                eff_clear = float(lspec.clear_score)
            limit_up = max(state.lesson_limit_up(), int(context.get("lesson_limit_up", 0)))
            master_perfect = lspec.perfect_score + limit_up
            use_master = eff_perfect is None or (
                master_perfect > 0 and (eff_perfect < 0.5 * master_perfect or eff_perfect > 1.5 * master_perfect)
            )
            if use_master:
                eff_perfect = float(master_perfect)
            battle_spec = {
                "kind": "lesson",
                "week": lspec.week if lspec.week is not None else state.week,
                "tier": lspec.tier,
                "sp": lspec.kind == "sp",
                "turns": lspec.turns,
                "clear_score": int(eff_clear),
                "perfect_score": int(eff_perfect),
                "stamina_cost": lspec.stamina_cost,
                "stamina": state.stamina,
                "max_stamina": state.max_stamina,
                "lesson_limit_up": limit_up,
                "perfect_from_master": use_master,
                "stat_gain_clear": lspec.stat_gain_clear,
                "stat_gain_perfect": lspec.stat_gain_perfect,
                "gimmicks": [dict(g) for g in lspec.gimmicks],
                **({"turn_type": lesson_turn_type} if lesson_turn_type in ("vo", "da", "vi") else {}),
            }
    else:
        verified_exam = getattr(r, "verified_exam", None)
        exam_kind = verified_exam[0] if verified_exam else _infer_exam_kind(view, state)
        if verified_exam and exam_kind == "final":
            from gk.agent import exam_entry
            if receipt := exam_entry.reconcile(state, verified_exam):
                await r.step(f"verified final entry stats {receipt['observed']} from {receipt['source']}")
        battle_spec = _exam_battle_spec(state, exam_kind)
        if battle_spec and state.idol:
            # The popup schedule becomes available only inside road.play_battle.
            other = "midterm" if exam_kind == "final" else "final"
            battle_spec["alternate_exam"] = _exam_battle_spec(state, other)

    if eff_lesson and battle_spec is None:
        # An unknown tier still has drinks and a deck. The last known phase selects
        # the exam, but we cannot count any future lesson offers without a week.
        battle_spec = {"kind": "lesson", "stamina": state.stamina, "max_stamina": state.max_stamina}
        if eff_clear is not None and (eff_clear < 40 or eff_clear == state.stamina):
            eff_clear = None

    sig_item = state._applied_sig_item
    if not sig_item and state.idol:
        idol_info = produce_master.idol_plan(state.idol)
        if idol_info is not None and idol_info.signature_item_name:
            sig_item = idol_info.signature_item_name
            state._applied_sig_item = sig_item
    known_items = _merge_battle_items(state.items, None, sig_item=sig_item, plan=state.resolve_plan())
    if battle_spec is not None:
        _attach_loadout_battle_policy(battle_spec, state)
        battle_spec["items"] = list(known_items)
        if state.battle_items_verified and known_items:
            battle_spec["items_verified"] = True
        if state.difficulty == "legend":
            battle_spec["challenge_items"] = state.challenge_items()
            battle_spec["challenge_triggers"] = dict(state.challenge_triggers)
        # `plan` narrows the battle's P-item resolution (`road.battle_plan`): only a plan known from the idol.
        if state.resolve_plan():
            battle_spec["plan"] = state.resolve_plan()
        if state.deck:
            battle_spec["deck"] = list(state.deck)  # road.deck_with_spec_fallback when the pile read is short
        if state.custom_cards:
            battle_spec.update(custom_cards=dict(state.custom_cards), custom_card_slots=dict(state.custom_card_slots),
                               custom_receipts=dict(getattr(state, "custom_receipts", {})))
        if eff_lesson:
            battle_spec["battle_utility"] = _battle_utility_for(state, battle_spec, True)
            # The battle loop finishes this input after reading the actual deck and drink slots.
            exam_cfg = state.to_state_cfg(lesson_week=battle_spec.get("week"))
            if "week" not in battle_spec:
                exam_cfg["week"] = 0
            battle_spec["drink_exam_cfg"] = exam_cfg

    state.last_battle_spec = battle_spec
    objective = "lesson" if eff_lesson else "mean"
    mode_tag = "lesson" if eff_lesson else (str(battle_spec.get("kind") or "exam") if battle_spec else "exam")
    await r.step(
        f"handing off {mode_tag} battle (week {state.week}, plan {state.plan}, "
        f"objective={objective}, clear={eff_clear}, perfect={eff_perfect}, "
        f"drinks={list(state.drinks)}, think={think}s)"
    )
    call_kwargs: dict[str, Any] = {
        "drinks": list(state.drinks),
        "is_lesson": eff_lesson,
        "clear_score": eff_clear,
        "perfect_score": eff_perfect,
        "objective": objective,
        "guard": guard,
    }
    if battle_spec is not None and _play_battle_accepts_spec(road.play_battle):
        call_kwargs["battle_spec"] = battle_spec
    # A produce run contains several independent battles. Only road.current_battle
    # may reattach a trace for an actual resume.
    r.lesson_trace_windows = context.get("trace_windows") if eff_lesson and resumed else None
    if not getattr(r, "verified_exam", None):
        r.exam_trace_windows = None
    r.exam_resume_scope = ((state.campaign_origin, tuple(state.campaign_sources))
                           if getattr(r, "verified_exam", None) else None)
    r.road_trace = None
    battle_started = time.time()
    r.road_inventory = lambda names, source: _publish_battle_inventory(r, state, names, source)
    try:
        outcome = await road.play_battle(r, think, **call_kwargs)
    finally:
        r.road_inventory = None
    battle_res = getattr(r, "battle_result", None)
    mirror = getattr(r, "road_mirror", None)
    if isinstance(battle_res, Mapping):
        original = final_retry.linked_opening(_data_dir_for(r), state, getattr(r, "road_trace", None),
                                              battle_res.get("entry"), r.exam_resume_scope) if r.exam_resume_scope else None
        entry, started = original or (battle_res.get("entry"), battle_started)
        final_retry.capture(state, entry, battle_res, started)
        if battle_res.get("drinks") is not None:
            state.drinks = resolve.canonical_list(
                "drink", [str(d) for d in battle_res["drinks"]], plan=state.resolve_plan())
        if battle_res.get("stamina") is not None:
            state.stamina = max(0, int(battle_res["stamina"]))
        if battle_res.get("max_stamina") is not None:
            state.max_stamina = max(state.max_stamina, int(battle_res["max_stamina"]))
        read_deck_raw = battle_res.get("deck")
        if read_deck_raw:
            read_deck = resolve.canonical_list(
                "card", [str(c) for c in read_deck_raw if str(c).strip()], plan=state.resolve_plan())
            read_deck_complete = bool(
                battle_res.get("deck_complete") or battle_res.get("read_deck_complete")
            )
            if read_deck and read_deck_complete and "deck_read" in battle_res:
                deck_read = battle_res.get("deck_read")
                tab_count = deck_read.get("tab_count") if isinstance(deck_read, Mapping) else None
                verified_complete = (
                    isinstance(deck_read, Mapping)
                    and bool(deck_read.get("opening"))
                    and deck_read.get("complete") is True
                    and deck_read.get("source") != "tracked"
                    and (deck_read.get("permanent_inventory") or {}).get("status") != "unknown"
                    and (tab_count is None or tab_count == len(read_deck))
                )
                equipped_items = list(state.items)
                if battle_res.get("items"):
                    equipped_items.extend(str(x) for x in battle_res["items"])
                if isinstance(entry, Mapping):
                    for key in ("item_names", "items"):
                        vals = entry.get(key)
                        if isinstance(vals, (list, tuple)):
                            equipped_items.extend(str(x) for x in vals if isinstance(x, str))
                promote_upgrades = (
                    verified_complete
                    and isinstance(deck_read, Mapping)
                    and deck_read.get("opening") is True
                    and deck_read.get("turn_at_scan") == 1
                    and not _has_battle_start_card_upgrade_item(equipped_items)
                )
                before_deck = list(state.deck)
                state.deck = campaign_state.reconcile_opening(
                    state.deck, read_deck, complete=verified_complete,
                    promote_upgrades=promote_upgrades,
                )
                state._sync_custom_receipts_after_reconcile(before_deck)
                if (verified_complete and isinstance(entry, Mapping)
                        and state.retry_context
                        and state.retry_context.get("restriction") == "incomplete final rules"
                        and entry.get("custom_unresolved")):
                    from gk.agent import review_resume

                    resolved_entry = review_resume._resolve_upgraded_customs(
                        entry, state, {"deck": list(state.deck), "last_battle_spec": {"deck": before_deck}},
                    )
                    if resolved_entry is not entry:
                        final_retry.capture(state, resolved_entry, battle_res, started)
            elif (read_deck and "deck_read" not in battle_res and
                  (read_deck_complete or (len(read_deck) >= len(state.deck)
                   and (not state.campaign_parent or not Counter(state.deck) - Counter(read_deck))))):
                # Legacy handoffs have no pile provenance.
                before_deck = list(state.deck)
                state.deck = read_deck
                state._sync_custom_receipts_after_reconcile(before_deck)
        if battle_res.get("items") is not None:
            incoming = list(battle_res["items"])
            # A clipped battle tab can omit permanent map and support effects
            # on the original run as well as after a restart.
            incoming.extend(name for name in state.items if name not in slot20.CHALLENGE_ITEMS)
            state.items = _merge_battle_items(
                state.items,
                incoming,
                sig_item=state._applied_sig_item,
                plan=state.resolve_plan(),
            )
        is_midterm_exam = (
            not eff_lesson
            and isinstance(battle_spec, Mapping)
            and battle_spec.get("kind") == "midterm"
        )
        if is_midterm_exam:
            # Clearing Midterm can upgrade the idol's signature P-item without changing Pアイテム(N).
            state.battle_items_verified = False
        elif (
            battle_res.get("items_scanned") is True
            and not battle_res.get("items_skipped")
        ) or (
            "items_scanned" not in battle_res
            and battle_res.get("items_skipped") is False
            and battle_res.get("items") is not None
        ):
            state.battle_items_verified = True
    elif mirror is not None and getattr(mirror, "s", None) is not None:
        state.drinks = mirror.remaining_drinks()
        state.stamina = max(0, int(mirror.s.stamina))
        state.max_stamina = max(state.max_stamina, int(mirror.s.max_stamina))
    state.updated_at = time.time()
    return outcome


def _has_battle_start_card_upgrade_item(items) -> bool:
    """True when any equipped P-item can temporarily upgrade cards in battle."""
    from gk.exam import rulelang

    db = rulelang.item_db()
    for raw in items:
        if not raw:
            continue
        name = resolve.rules_canonical("item", str(raw)) or str(raw)
        entry = db.get(name) or db.get(str(raw))
        if not isinstance(entry, Mapping):
            continue
        spec = entry.get("item_spec")
        if isinstance(spec, Mapping) and spec.get("domain") != "map":
            for eff in spec.get("effects") or ():
                if isinstance(eff, Mapping) and "upgrade" in str(eff.get("op") or ""):
                    return True
        src = "".join(str(x) for x in (entry.get("source_text") or ()))
        if any(tok in src for tok in ("レッスン中強化", "試験中強化", "バトル中強化")):
            return True
    return False


def _scaled(value: Any, mult: float) -> int:
    return int(float(value) * mult + 0.5)  # Rust `f64::round` (half away from zero) for scores >= 0


def _apply_rival_boost(spec: dict[str, Any], mult: float) -> None:
    """Scale a produce exam's rival lines by the Challenge P-items' boost, as the emulator does.

    The game adds each item's `ライバルのスコアがN%増加` per trigger, so the 3rd-place pass line, the 1st-place
    target and the rivals' min/max bands all grow with the triggers so far. The unboosted values stay under
    `*_base`; `rival_mult` records the factor. No-op at 1.0.
    """
    spec["rival_mult"] = round(float(mult), 4)
    if abs(mult - 1.0) < 1e-9:
        return
    for key in ("target_score", "pass_target_score"):
        if spec.get(key) is not None:
            spec[f"{key[:-6]}_base"] = int(spec[key])
            spec[key] = _scaled(spec[key], mult)
    boosted = []
    for rv in spec.get("rivals") or ():
        rv = dict(rv)
        for k in ("min", "max", "score", "target_score"):
            if rv.get(k) is not None:
                rv[k] = _scaled(rv[k], mult)
        boosted.append(rv)
    spec["rivals"] = boosted


def _battle_utility_for(state: ProduceState, battle_spec: Mapping[str, Any], is_lesson: bool) -> dict[str, Any] | None:
    """Week-aware `BattleUtility` for this battle (Rust `battle_utility_for_week`), or `None` if gk_py lacks it.

    Lessons attach per-slot exam values after reading the live inventory. The Midterm maps score through
    the Legend midterm curve with the pass line (`pass_target_score`) and +504 clear bonus; the Final uses the
    Legend final curve. Midterm/Final put no value on surviving HP or drinks.
    """
    week = int(battle_spec.get("week") or state.week)
    fail_score = 0 if is_lesson else int(battle_spec.get("pass_target_score") or 0)
    try:
        return produce_pick.battle_utility_for_week(
            week,
            is_lesson=is_lesson,
            stamina=int(state.stamina),
            max_stamina=int(state.max_stamina),
            rests_left=state.rests_left(),
            fail_score=fail_score if battle_spec.get("kind") == "midterm" else 0,
            total_weeks=int(state.total_weeks or LEGEND_TOTAL_WEEKS),
            midterm_week=int(state.midterm_week or LEGEND_MIDTERM_WEEK),
        )
    except (AttributeError, TypeError, ValueError) as e:  # an older libgk_py.so without the binding
        log.warning("battle utility unavailable: %s", e)
        return None


UNKNOWN_LOADING_RETRY_SLEEP_S = 0.25
UNKNOWN_LOADING_MAX_RETRIES = 188  # 47.0s sleep-only (>= 45s loading budget)
UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES = 528  # 132.0s sleep-only (>= 130s ending concert MV budget)
LANDSCAPE_MV_REVEAL_MAX_TAPS = 2
LANDSCAPE_MV_REVEAL_MIN_FRAME_GAP = 3
LANDSCAPE_MV_REVEAL_MIN_ELAPSED_S = 5.0
LANDSCAPE_MV_SKIP_MAX_TAPS = 4
UNKNOWN_HUD_MAX_RETRIES = 10
IN_PRODUCE_TRANSITION_MAX_RETRIES = 54  # 10.8s sleep-only (~30s wall-clock budget for multi-stat + rank-up animations)
ANIMATION_SKIP_MAX_STREAK = 6
ANIMATION_SKIP_SLEEP_S = 0.25
UNKNOWN_STRICT_MAX_RETRIES = 4
UNKNOWN_POST_LOADING_MIN_ELAPSED_S = 8.0
UNKNOWN_POST_LOADING_MAX_RETRIES = 27  # 5.40s sleep-only parity with prior 12 * 0.45s
UNKNOWN_RETRY_SLEEP_S = 0.20
NO_PLANNED_TAP_MAX_STREAK = 4
SETTLE_DIALOGUE_S = 0.12
SETTLE_FAST_S = 0.12
SETTLE_MODERATE_S = 0.45
SETTLE_SETUP_TRANSITION_S = 0.85
SETUP_NEXT_TRANSITION_WAIT_S = 4.5
STEP4_CHALLENGE_PANEL_MAX_WAITS = 4
WAIT_PRODUCE_SCREEN_TIMEOUT_S = 25.0  # normal commus, 3-stat rank-ups & concerts take 13–22s
FRAME_GATE_POLL_S: float = 0.15
FRAME_GATE_TRANSITION_MAX_S: float = 1.80
FRAME_GATE_STILL_MAX_S: float = 2.50
FRAME_GATE_STILL_CONSECUTIVE: int = 2
FRAME_GATE_POST_TAP_MAX_S: float = 0.80
FRAME_GATE_DIFF_THRESHOLD: float = 0.5
_FRAME_GATED_UNKNOWN_WAIT_KINDS: frozenset[str] = frozenset({
    "loading/transition",
    "post-produce reveal/transition",
    "in-produce transition",
    "post-loading transition",
    "post-skip transition",
    "post-action transition",
})
_SETUP_WIZARD_ADVANCE_STEPS: tuple[str, ...] = ("step1_idol", "step2_support", "step3_memory")


def _setup_modal_advancing_step(
    rec: Mapping[str, Any],
    planned: Mapping[str, Any] | None,
    state: ProduceState,
) -> str | None:
    """Return the setup_wizard step being exited when `dismiss_setup_modal` confirms advancing."""
    if state.post_produce or rec.get("action") != "dismiss_setup_modal":
        return None
    tap_label = _clean(str((planned or {}).get("label") or ""))
    if tap_label not in ("次へ", "完了する", "進む"):
        return None
    modal = str(rec.get("modal") or "")
    for ev in reversed(state.history):
        ev_screen = ev.get("screen")
        if ev_screen == "unknown" or (ev_screen == "setup_modal" and not ev.get("planned_tap")):
            continue
        if ev_screen == "setup_wizard":
            ev_rec = ev.get("recommendation") or {}
            ev_step = str(ev_rec.get("step") or "")
            if ev_step in _SETUP_WIZARD_ADVANCE_STEPS and ev_rec.get("action") == "setup_next":
                return ev_step
        break
    if modal == "レンタル可能" and tap_label == "次へ":
        return "step3_memory"
    if modal == "メモリー編成確認" and tap_label == "完了する":
        return "step3_memory"
    return None
_NO_TAP_INTENTIONAL_ACTIONS: frozenset[str] = frozenset({
    "wait_result",
    "loading",
    "finish",
    "handoff_battle",
})
_SETTLING_WAIT_ACTIONS: frozenset[str] = frozenset({
    "wait_reward_transition",
    "wait_exam_transition",
    "wait_start",
    "wait_shop_transition",
    "wait_setup_transition",
    "wait_delete_preview",
    "wait_delete_modal",
    "wait_step4_challenge_panel",
})

_DOWNLOAD_LABELS = ("データダウンロード中", "データダウロード中", "セットアップ中")
_DOWNLOAD_PROGRESS_RE = re.compile(r"(?:100|[0-9]{1,2})(?:[.][0-9]+)?%")
_LOADING_OR_NETWORK_MARKERS: tuple[str, ...] = (
    "NOWLOADING",
    "NOWLOAD",
    "LOADING",
    "CONNECTING",
    "CONNECTI",
    *_DOWNLOAD_LABELS,
    "ダウンロード中",
    "移動中",
    "通信中",
)
_TRUNCATED_LOADING_LABELS: frozenset[str] = frozenset({"動中", "移中", "移動"})
_SYSTEM_INTERRUPT_MARKERS: tuple[str, ...] = (
    "データ更新",
    "デタ更新",
    "通信エラー",
    "認証エラー",
    "日付変更",
)
_MODERATE_SETTLE_ACTIONS: frozenset[str] = frozenset({
    "enter_produce",
    "start_produce",
    "setup_next",
    "dismiss_setup_modal",
    "dismiss_another_ver_modal",
    "cancel_setup_picker",
    "open_rental_picker",
    "filter_rental_plan",
    "select_rental_card",
    "scroll_rental_picker",
    "refresh_rental_picker",
    "confirm_rental",
    "next_setup_preset",
    "prev_setup_preset",
    "confirm_choice",
    "confirm_card",
    "confirm_drink",
    "confirm_pitem",
    "select_overflow_drink",
    "confirm_overflow",
    "confirm_skip_drink",
    "confirm_upgrade",
    "confirm_delete",
    "confirm_delete_payment",
    "confirm_change",
    "confirm_reroll",
    "reroll_offer",
    "skip_dialogue",
    "cancel_upgrade",
    "cancel_delete",
    "cancel_change",
    "cancel_reroll",
    "generate_memory",
    "finish",
})
_MODERATE_SETTLE_LABELS: tuple[str, ...] = (
    "SELECT",
    "受け取る",
    "獲得",
    "交換",
    "チェンジ",
    "終了",
    "プロデュース開始",
    "プロデュース終了",
    "開始する",
    "再開する",
    "挑戦する",
)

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
    ws = parse_week_status(v)
    return (
        ws.stamina is not None
        or ws.week is not None
        or ws.weeks_remaining is not None
        or ws.weeks_to_exam is not None
    )


_BATTLE_ENTRY_TRANSITION_MARKERS: tuple[str, ...] = (
    "残りターン",
    "CLEARまで",
    "目標",
    "ターン後",
)


def _is_battle_entry_transition(v: View, state: ProduceState, *, danger: DangerReport) -> bool:
    """Return True for lesson/exam intro frames (`目標`, `CLEARまで`, `残りターン数`) after a confirmed entry."""
    if v.dialog or danger.dangerous:
        return False
    joined = " ".join(_all_texts(v))
    if not joined:
        return False
    joined_upper = joined.upper()
    if not (
        any(tok in joined or tok in joined_upper for tok in _BATTLE_ENTRY_TRANSITION_MARKERS)
        or re.search(r"残り[夕タ]", joined)
    ):
        return False
    return _pending_campaign_battle_entry(state, include_current_history=True) is not None


_ANDROID_STATUS_BAR_MAX_Y = 0.06
_ANDROID_STATUS_BAR_TEXT_RE = re.compile(
    r"^(?:[⚡🔋+]?\d{1,3}%|(?:100|[1-9]?\d)|\d{1,2}:\d{2}|5G|4G|LTE|VOLTE|WI-?FI|HD|NFC)$",
    re.IGNORECASE,
)
_TRANSITION_ART_TEXT_RE = re.compile(r"^[rnm]?ot[eo]b[o0]{1,2}k?$", re.IGNORECASE)


def _is_android_status_bar_element(e: El) -> bool:
    """Return True for Android top status-bar / ColorOS charging-pill overlays (`y < 0.06`).

    Examples seen on OnePlus CPH2723 (ColorOS) during black-fade loading screens:
    `96%`, `100%`, `967%` (OCR glitch of charging pill), `100`, `13:17`, `5G`.
    Never matches dialogs or anything in the main game viewport (`y >= 0.06`).
    """
    if e.kind == "dialog" or e.centre[1] >= _ANDROID_STATUS_BAR_MAX_Y:
        return False
    compact = re.sub(r"\s+", "", _clean(e.text))
    if not compact:
        return False
    return bool(_ANDROID_STATUS_BAR_TEXT_RE.match(compact))


def _is_transition_art_text(text: str) -> bool:
    """Return True for non-interactive background-art text on between-week transitions (e.g. `notebook`/`rotebook`)."""
    compact = re.sub(r"\s+", "", _clean(text))
    return bool(compact) and bool(_TRANSITION_ART_TEXT_RE.match(compact))


def _is_transition_art_element(e: El) -> bool:
    """Return True for non-interactive background-art text on between-week transitions (e.g. `notebook`/`rotebook`)."""
    return e.kind == "text" and _is_transition_art_text(e.text)


_LOADING_FRAGMENT_PUNCT = " \t\n\r-−―ｰ─—ー一._・…"
_LOADING_FRAGMENT_INNER_BAR_RE = re.compile(r"[\s\-−―ｰ─—ー一]+")
_LOADING_ASCII_FRAGMENTS: frozenset[str] = frozenset({
    "NO",
    "NOW",
    "NOWL",
    "NOWLO",
    "NOWLOA",
    "LOAD",
    "LOADI",
    "LOADIN",
    "JNO",
})


def _is_loading_emblem_text(t: str) -> bool:
    """Return True for a 1–2 char ASCII crest/logo OCR artifact (e.g. `M`, `N`, `-NO`)
    or a truncated `NOW LOADING` ASCII fragment (`-NO`, `J-NO`, `J一NO`, `NOW`, `LOAD`),
    never `OK`, digits, or Japanese labels."""
    if not t:
        return False
    stripped = t.strip(_LOADING_FRAGMENT_PUNCT)
    if not stripped:
        return False
    if stripped.isascii() and stripped.isalpha():
        upper = stripped.upper()
        if upper == "OK":
            return False
        if len(upper) <= 2:
            return True
        return upper in _LOADING_ASCII_FRAGMENTS
    compact = _LOADING_FRAGMENT_INNER_BAR_RE.sub("", stripped)
    return bool(compact) and compact.isascii() and compact.isalpha() and compact.upper() in _LOADING_ASCII_FRAGMENTS


def _is_download_progress(v: View) -> bool:
    """X11 can present download text as buttons. Never accept other controls or a modal."""
    if any(e.kind in ("tile", "dialog") for e in v.elements):
        return False
    labels = [_clean(e.text) for e in v.elements if e.text or e.kind == "button"]
    return any(t in _DOWNLOAD_LABELS for t in labels) and all(
        t in _DOWNLOAD_LABELS
        or bool(_DOWNLOAD_PROGRESS_RE.fullmatch(t))
        or _is_loading_emblem_text(t)
        for t in labels
    )


def _is_produce_loading_stepper(v: View) -> bool:
    """Return True for the in-game `<Step1> <Step2> <Step3>` Produce loading splash."""
    if any(e.kind in ("tile", "dialog") for e in v.elements):
        return False
    steps = {
        m.group(1)
        for e in v.elements
        if (m := re.search(r"(?:^|[^A-Z0-9])STEP\s*([1-3])(?:$|[^A-Z0-9])", _clean(e.text).upper()))
    }
    return len(steps) >= 2


def _text_has_loading_marker(text: str) -> bool:
    """Return True when `text` contains a loading/network marker (`NOW LOADING`, `CONNECTI`, `移動中`, etc.)."""
    upper = _clean(text).upper()
    return bool(upper) and any(tok in upper for tok in _LOADING_OR_NETWORK_MARKERS)


def _is_truncated_loading_label(text: str) -> bool:
    """Return True for OCR-truncated `移動中` pill labels (`動中`, `移中`, `移動`) with optional trailing dots."""
    compact = re.sub(r"\s+", "", _clean(text)).rstrip(".・…。")
    return compact in _TRUNCATED_LOADING_LABELS


def _is_loading_or_transition_scene(v: View, *, include_loading_text: bool = True) -> bool:
    """Return True when `v` is an empty/black-fade loading screen or non-interactive transition frame.

    Ignores Android top status-bar / battery-pill elements at `y < 0.06` (`96%`, `100%`, `967%`,
    `13:17`, etc.) and between-week notebook transition art (`notebook` / `rotebook`) when there
    are NO interactive buttons, tiles, dialogs, or system interrupts in the main viewport.
    """
    if not v.elements:
        return True
    if any(e.kind == "dialog" for e in v.elements):
        return False
    if _has_system_interrupt_text(v):
        return False
    remaining = [e for e in v.elements if not _is_android_status_bar_element(e)]
    if not remaining:
        return True
    if _is_download_progress(v) or _is_produce_loading_stepper(v):
        return True
    if any(e.kind in ("dialog", "tile") for e in remaining):
        return False
    if include_loading_text and _has_loading_text(v):
        return all(
            _text_has_loading_marker(e.text)
            or not _clean(e.text)
            or e.state == "dim"
            or _is_transition_art_text(e.text)
            for e in remaining
            if e.kind == "button"
        )
    if include_loading_text and any(_is_truncated_loading_label(e.text) for e in remaining):
        return all(
            _is_truncated_loading_label(e.text)
            or (
                e.kind != "button"
                and (
                    not _clean(e.text)
                    or _is_transition_art_text(e.text)
                    or _is_loading_emblem_text(_clean(e.text))
                )
            )
            for e in remaining
        )
    if any(e.kind == "button" for e in remaining):
        return False
    non_empty = [_clean(e.text) for e in remaining if _clean(e.text)]
    if len(non_empty) == 1 and _is_loading_emblem_text(non_empty[0]):
        return True
    return all(not _clean(e.text) or _is_transition_art_element(e) for e in remaining)


_LANDSCAPE_MV_FORBIDDEN_CUES: tuple[str, ...] = (
    "ジュエル",
    "ショップ",
    "課金",
    "購入",
    "消費",
    "リタイア",
    "諦め",
    "あきらめ",
    "中止",
    "破棄",
    "削除",
    "変換",
    "上書き",
    "メモリー",
    "ガシャ",
    "AP",
    "円",
    "¥",
    "￥",
    "$",
    "＄",
)
_LANDSCAPE_MV_NON_WATERMARK_CUES: tuple[str, ...] = (
    "TAPTOSTART",
    "TAPで次へ",
    "キャンセル",
    "確認",
    "決定",
    "完了",
    "次へ",
    *_LANDSCAPE_MV_FORBIDDEN_CUES,
)
_LANDSCAPE_MV_SKIP_CONFIRM_PROMPTS: tuple[str, ...] = (
    "ライブをスキップ",
    "スキップしますか",
)
_LANDSCAPE_MV_SKIP_CONFIRM_LABELS: frozenset[str] = frozenset({
    "スキップ",
    "スキップする",
    "はい",
    "決定",
    "決定する",
})


def _view_size(v: View, r: Any = None) -> tuple[float, float] | None:
    """Return `(w, h)` for `v` (falling back to `r.service.scene_raw['size']`) when valid."""
    size = getattr(v, "size", None)
    if size is None and r is not None:
        raw = getattr(getattr(r, "service", None), "scene_raw", None)
        if isinstance(raw, Mapping):
            raw_size = raw.get("size")
            if isinstance(raw_size, (list, tuple)) and len(raw_size) == 2:
                size = raw_size
    if not size or len(size) != 2:
        return None
    try:
        w, h = float(size[0]), float(size[1])
    except (TypeError, ValueError):
        return None
    if not (w > 0 and h > 0):
        return None
    return (w, h)


def _is_landscape_frame(v: View, r: Any = None) -> bool:
    """Return True when `v` has a valid landscape frame size (`w > h > 0`)."""
    size = _view_size(v, r)
    return size is not None and size[0] > size[1] > 0


def _is_landscape_mv_scene(v: View, r: Any = None, *, danger: Any = None) -> bool:
    """Return True when the current scene is a landscape frame (e.g. `960x540` post-Final-Exam
    Live Concert MV) with no dialog, system interrupt, or dangerous overlay."""
    if not _is_landscape_frame(v, r):
        return False
    if v.dialog is not None:
        return False
    if danger is not None and getattr(danger, "dangerous", False):
        return False
    if _has_system_interrupt_text(v):
        return False
    return True


def _is_landscape_mv_reveal_candidate(v: View, r: Any = None, *, danger: DangerReport | None = None) -> bool:
    """Return True when a post-final landscape MV frame is safe for a bounded center reveal tap:
    landscape (`w > h`), no dialog, no danger/caution, no loading/interrupt, zero interactive
    controls, and empty or minimal watermark-only OCR."""
    checked_danger = danger if danger is not None else classify_danger(v)
    if checked_danger.dangerous or checked_danger.matches:
        return False
    if not _is_landscape_mv_scene(v, r, danger=checked_danger):
        return False
    if _has_loading_text(v):
        return False
    if any(e.kind in ("button", "tile") for e in v.elements):
        return False
    non_empty = [e for e in v.elements if _clean(e.text)]
    if len(non_empty) > 2:
        return False
    for e in non_empty:
        ct = _clean(e.text)
        if len(ct) > 32 or _is_skip_control_text(ct):
            return False
        upper = ct.upper()
        if any(cue in ct or cue in upper for cue in _LANDSCAPE_MV_NON_WATERMARK_CUES):
            return False
    return True


def _landscape_mv_skip_control(
    v: View,
    r: Any = None,
    *,
    danger: DangerReport | None = None,
) -> tuple[str, El, str, bool] | None:
    """Return `(action, el, reason, allow_unknown_dialog)` for a revealed landscape MV skip
    button (`スキップ`/`SKIP`/`スキップする`) or its confirmation dialog (`ライブをスキップ`/
    `スキップしますか` with `キャンセル` + unique confirm button). Strictly fail-closed."""
    if not _is_landscape_frame(v, r):
        return None
    checked_danger = danger if danger is not None else classify_danger(v)
    if checked_danger.dangerous or checked_danger.matches:
        return None
    if _has_system_interrupt_text(v) or _has_loading_text(v):
        return None

    if v.dialog is not None:
        all_text = " ".join(_clean(e.text) for e in v.elements if e.text)
        all_upper = all_text.upper()
        if any(cue in all_text or cue in all_upper for cue in _LANDSCAPE_MV_FORBIDDEN_CUES):
            return None
        if not any(prompt in all_text for prompt in _LANDSCAPE_MV_SKIP_CONFIRM_PROMPTS):
            return None
        has_cancel = any(
            e.kind == "button"
            and e.state not in ("dim", "disabled")
            and "キャンセル" in _clean(e.text)
            for e in v.elements
        )
        if not has_cancel:
            return None
        confirm_btns = [
            e
            for e in v.elements
            if e.kind == "button"
            and e.state not in ("dim", "disabled")
            and "キャンセル" not in _clean(e.text)
            and (
                _clean(e.text) in _LANDSCAPE_MV_SKIP_CONFIRM_LABELS
                or _clean(e.text).upper() == "SKIP"
            )
        ]
        if len(confirm_btns) != 1:
            return None
        confirm_el = confirm_btns[0]
        allow_unknown_dialog = not _is_skip_control_text(confirm_el.text)
        return (
            "confirm_skip_landscape_mv",
            confirm_el,
            "confirm skip post-final landscape MV",
            allow_unknown_dialog,
        )

    skip_btns = [
        e
        for e in v.elements
        if e.kind == "button"
        and e.state not in ("dim", "disabled")
        and _is_skip_control_text(e.text)
    ]
    if len(skip_btns) != 1:
        return None
    return (
        "skip_landscape_mv",
        skip_btns[0],
        "skip post-final landscape MV",
        False,
    )


def _has_loading_text(v: View) -> bool:
    """Return True when `v` shows loading/network markers (`NOW LOADING`, `CONNECTING`, `通信中`, etc.)."""
    return bool(v.elements) and any(_text_has_loading_marker(e.text) for e in v.elements)


_INTERRUPT_DASH_TRANS = str.maketrans({
    "-": "ー",
    "−": "ー",
    "―": "ー",
    "ｰ": "ー",
    "─": "ー",
    "—": "ー",
})


def _fold_interrupt_dashes(text: str) -> str:
    """Normalize prolonged-sound-mark OCR lookalikes (`-`, `−`, `―`, `ｰ`, `─`, `—`) to `ー`."""
    return text.translate(_INTERRUPT_DASH_TRANS)


def _has_system_interrupt_text(v: View) -> bool:
    """Return True when `v` shows a server/date interruption (`データ更新`, `通信エラー`, `日付変更`)."""
    if not v.elements:
        return False
    return any(
        any(tok in _fold_interrupt_dashes(_clean(e.text)) for tok in _SYSTEM_INTERRUPT_MARKERS)
        for e in v.elements
    )


_COMM_ERROR_FORBIDDEN = (
    "別の端末",
    "アクセストークン",
    "有効期限",
    "認証エラー",
    "エラーコード:1003",
    "時間が経っている",
    "タイトルに戻します",
    "メンテナンス",
    "タイトルへ戻ります",
    "タイトルヘ戻ります",
    "日付変更",
    "日付が変わりました",
    "データ更新",
    "デタ更新",
)


def _is_retryable_comm_error_view(v: View) -> bool:
    """Return True when `v` shows a transient network timeout dialog (excluding fatal/update/maintenance dialogs)."""
    if not _has_system_interrupt_text(v):
        return False
    cleaned = [_clean(e.text) for e in v.elements if _clean(e.text)]
    joined = " ".join(cleaned)
    compact = "".join(cleaned)
    if not re.search(r"通信エラ(?:ー|[-−―ｰ─—])", joined):
        return False
    if not ("通信中にエラーが発生しました" in joined or "通信に失敗" in joined):
        return False
    if any(tok in joined or tok in compact for tok in _COMM_ERROR_FORBIDDEN):
        return False
    return not ProduceGuard().classify(v).dangerous


def _retryable_comm_error_btn(v: View) -> El | None:
    """Return the single primary retry button only for transient network timeout dialogs."""
    if not _is_retryable_comm_error_view(v):
        return None
    btns = [
        e for e in v.elements
        if e.kind == "button" and e.state == "primary" and _clean(e.text) in ("リトライ", "再試行")
    ]
    return btns[0] if len(btns) == 1 else None


async def _resolve_retryable_comm_error_btn(r: Run, v: View) -> El | None:
    """Resolve `リトライ`/`再試行` on a transient `通信エラー` dialog, recovering when occluded in `/api/scene`."""
    if (btn := _retryable_comm_error_btn(v)) is not None:
        return btn
    if not _is_retryable_comm_error_view(v) or v.dialog is None or not hasattr(r, "frame"):
        return None
    reader = getattr(getattr(r, "service", None), "reader", None)
    if reader is None:
        return None
    dx, _dy, dw, dh = v.dialog.box
    if dw <= 0.0 or dh <= 0.0:
        return None
    title_btns = [
        e for e in v.elements
        if e.kind == "button" and e.state == "secondary" and "タイトル" in _clean(e.text)
    ]
    if len(title_btns) != 1:
        return None
    tx, ty, tw, th = title_btns[0].box
    if tx + tw > dx + dw * 0.52 or tw >= dw * 0.50 or th <= 0.0:
        return None
    rx = dx + dw - (tx - dx) - tw
    ry, rw, rh = ty, tw, th
    if not (tx + tw < rx and 0.0 <= rx < rx + rw <= 1.0 and 0.0 <= ry < ry + rh <= 1.0):
        return None
    import cv2
    import numpy as np

    frame = await r.frame()
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    x0 = max(0, int(rx * w))
    y0 = max(0, int(ry * h))
    x1 = min(w, int((rx + rw) * w))
    y1 = min(h, int((ry + rh) * h))
    if x1 <= x0 or y1 <= y0:
        return None
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    orange = (((hsv[..., 0] <= 25) | (hsv[..., 0] >= 170)) & (hsv[..., 1] >= 110) & (hsv[..., 2] >= 150))
    if float(orange.mean()) < 0.50:
        return None
    white_ink = (hsv[..., 1] <= 70) & (hsv[..., 2] >= 200)
    canvas = np.full((crop.shape[0] + 40, crop.shape[1] + 40, 3), 255, dtype=np.uint8)
    canvas[20:20 + crop.shape[0], 20:20 + crop.shape[1]][white_ink] = (20, 20, 20)

    def _scan_texts(res: Any) -> tuple[bool, str | None]:
        if res is None:
            return False, None
        raw_els = res.get("elements") if isinstance(res, Mapping) else getattr(res, "elements", res)
        if not isinstance(raw_els, Sequence) or isinstance(raw_els, (str, bytes)):
            return False, None
        texts = [_clean(str(item.get("text") if isinstance(item, Mapping) else getattr(item, "text", "") or ""))
                 for item in raw_els]
        texts = [t for t in texts if t]
        if any(tok in " ".join(texts) or tok in "".join(texts) for tok in _COMM_ERROR_FORBIDDEN):
            return True, None
        hits = [t for t in texts if t in ("リトライ", "再試行")]
        return False, (hits[0] if len(set(hits)) == 1 else None)

    forbidden, lbl = _scan_texts(await asyncio.to_thread(reader, canvas, ocr_only=True))
    if forbidden:
        return None
    if lbl is None:
        forbidden, lbl = _scan_texts(await asyncio.to_thread(reader, crop, ocr_only=True))
        if forbidden:
            return None
    if lbl is None:
        return None
    return El(kind="button", box=(rx, ry, rw, rh), text=lbl, state="primary")


def _animation_control(v: View, *, danger: DangerReport, post_produce: bool) -> El | None:
    """An unknown transition may advance only through a single explicit enabled skip control."""
    if (post_produce or danger.dangerous or danger.matches or v.dialog or _has_loading_text(v)
            or _has_system_interrupt_text(v) or not _is_produce_hud_transition(v)):
        return None
    controls = [e for e in v.elements if e.kind == "button" and e.state != "dim"
                and _clean(e.text) in ("演出スキップ", "アニメーションスキップ")]
    return controls[0] if len(controls) == 1 else None


def _post_tap_settle_s(
    screen: str,
    rec: Mapping[str, Any] | None = None,
    planned: Mapping[str, Any] | None = None,
    *,
    post_produce: bool = False,
) -> float:
    """Return action-aware post-tap settle duration (dialogue 0.12s, fast 0.12s, moderate 0.45s, setup transition 0.85s)."""
    rec_d = rec if isinstance(rec, Mapping) else {}
    plan_d = planned if isinstance(planned, Mapping) else {}
    action = str(rec_d.get("action") or "")
    label = _clean(str(plan_d.get("label") or ""))
    reason = str(plan_d.get("reason") or "")

    if screen == "event_choice" and action in ("advance", "skip", "fast_forward"):
        return SETTLE_DIALOGUE_S
    if screen == "popup_reward":
        if (
            any(str(c) in _SUPPLY_GIFT_CUES for c in (rec_d.get("cues") or ()))
            or any(c in label for c in _SUPPLY_GIFT_CUES)
        ):
            return SETTLE_MODERATE_S
        if action == "dismiss_popup":
            return SETTLE_FAST_S
    if not post_produce and action in (
        "setup_next",
        "dismiss_setup_modal",
        "refresh_rental_picker",
        "scroll_rental_picker",
    ):
        return max(SETTLE_MODERATE_S, SETTLE_SETUP_TRANSITION_S)
    if action == "confirm_delete":
        return max(SETTLE_MODERATE_S, SETTLE_SETUP_TRANSITION_S)
    if action in _MODERATE_SETTLE_ACTIONS:
        return SETTLE_MODERATE_S
    if screen == "week_schedule" and (
        rec_d.get("kind") in ("confirm_selected", "exam") or "2nd tap" in reason
    ):
        return SETTLE_MODERATE_S
    if screen == "consult":
        best_kind = str((rec_d.get("best") or {}).get("kind") or "")
        if best_kind in ("buy_card", "buy_drink"):
            return SETTLE_FAST_S
        return SETTLE_MODERATE_S
    if any(tok in label for tok in _MODERATE_SETTLE_LABELS):
        return SETTLE_MODERATE_S
    return SETTLE_FAST_S


def _wants_post_tap_frame_gate(
    screen: str,
    rec: Mapping[str, Any] | None = None,
    *,
    dry_run: bool = False,
    drag_to: Any = None,
) -> bool:
    """Return True when a post-tap local frame-change gate should guard OCR re-reads."""
    if dry_run or drag_to is not None:
        return False
    rec_action = str((rec if isinstance(rec, Mapping) else {}).get("action") or "")
    return (
        screen == "event_choice"
        or (screen == "popup_reward" and rec_action == "dismiss_popup")
        or (screen == "drink_pick" and rec_action == "select_overflow_drink")
    )


def _apply_post_tap_settle(r: Run, settle_s: float) -> None:
    """Align `r.tapped_at` so `Run._scene()` waits `settle_s` instead of blanket `SETTLE_AFTER_TAP`."""
    if hasattr(r, "tapped_at"):
        from gk.agent import actions as _actions
        delta = settle_s - float(_actions.SETTLE_AFTER_TAP)
        r.tapped_at = float(getattr(r, "tapped_at", 0.0)) + delta


def _post_tap_ts(scene_ts: float, tap_ts: float) -> float:
    """Use tap completion time when `r.tapped_at` is in the same clock domain as `v.ts`."""
    base = float(scene_ts)
    if tap_ts > 0.0 and abs(float(tap_ts) - base) < 3600.0:
        return max(base, float(tap_ts))
    return base


def _align_poll_ts(r: Run, v: View) -> None:
    """Mark `v.ts` as seen so `Run._scene()` requests a fresh frame without adding extra settle sleep."""
    if hasattr(r, "tapped_at"):
        from gk.agent import actions as _actions
        min_tapped = float(getattr(v, "ts", 0.0)) - float(_actions.SETTLE_AFTER_TAP) + 0.05
        r.tapped_at = max(float(getattr(r, "tapped_at", 0.0)), min_tapped)


async def _try_grab_frame(r: Any) -> Any | None:
    """Grab a local BGR frame if `r` supports `frame()`, returning None for frame-less mocks."""
    fn = getattr(r, "frame", None)
    if not callable(fn):
        return None
    try_local = getattr(r, "_try_local_frame", None)
    if callable(try_local):
        return await try_local()
    from gk.agent import actions as _actions
    import numpy as np

    try:
        frame = await fn()
    except (_actions.Failed, OSError, RuntimeError, AttributeError, ValueError, TypeError):
        return None
    if isinstance(frame, np.ndarray) and frame.ndim == 3 and frame.size > 0:
        return frame
    return None


async def _grab_frame_thumb(r: Any) -> Any | None:
    """Grab a downsampled frame thumbnail via `actions._frame_thumb`, or None if unavailable."""
    frame = await _try_grab_frame(r)
    if frame is None:
        return None
    from gk.agent import actions as _actions
    return _actions._frame_thumb(frame)


async def _wait_frame_change_or_settle(
    r: Any,
    *,
    ref_thumb: Any | None = None,
    max_wait_s: float | None = None,
    poll_s: float | None = None,
    settle_s: float | None = None,
    diff_threshold: float | None = None,
    min_initial_wait_s: float | None = None,
    post_tap: bool = False,
    require_still: bool = False,
) -> str | None:
    """Gate expensive `/api/scene` OCR calls behind cheap local `r.frame()` pixel diffs.

    Polls `r.frame()` every `poll_s` (bounded by `max_wait_s`) while the frame is unchanged
    (`diff < diff_threshold`) or blank/dark (`actions.is_blank_transition_frame`), exiting as soon
    as a non-blank pixel change occurs and settles for `settle_s` (default `MIN_SETTLE_AFTER_TAP`).
    When `require_still=True` (animated transitions on consecutive retries), instead waits out moving
    animation frames until `FRAME_GATE_STILL_CONSECUTIVE` consecutive still non-blank frame pairs
    (`diff < diff_threshold`) occur or `max_wait_s` (`FRAME_GATE_STILL_MAX_S`) elapses.
    Returns `"changed"`, `"still"`, `"timeout"`, `"unavailable"`, or `None` when `r` has no `frame()`.
    """
    if not callable(getattr(r, "frame", None)):
        return None
    from gk.agent import actions as _actions

    ref_blank = False
    if ref_thumb is None:
        ref_frame = await _try_grab_frame(r)
        if ref_frame is None:
            return None
        if _actions.is_blank_transition_frame(ref_frame):
            ref_blank = True
        else:
            ref_thumb = _actions._frame_thumb(ref_frame)

    effective_settle_s = (
        float(_actions.MIN_SETTLE_AFTER_TAP)
        if settle_s is None
        else max(0.0, float(settle_s))
    )
    poll_interval = max(0.01, float(FRAME_GATE_POLL_S if poll_s is None else poll_s))
    default_max_s = FRAME_GATE_STILL_MAX_S if require_still else FRAME_GATE_TRANSITION_MAX_S
    budget_s = max(0.0, float(default_max_s if max_wait_s is None else max_wait_s))
    threshold = float(FRAME_GATE_DIFF_THRESHOLD if diff_threshold is None else diff_threshold)
    if min_initial_wait_s is None:
        initial_s = min(float(_actions.MIN_SETTLE_AFTER_TAP), budget_s) if post_tap else 0.0
    else:
        initial_s = min(max(0.0, float(min_initial_wait_s)), budget_s)

    clock_fn = getattr(time, "monotonic", time.time)
    started = float(clock_fn())
    waited_s = 0.0
    saw_blank = ref_blank

    if require_still:
        prev_thumb = ref_thumb
        still_count = 0
        while True:
            elapsed = max(waited_s, float(clock_fn()) - started)
            remaining = budget_s - elapsed
            if remaining <= 1e-6:
                return "timeout"
            step_s = min(poll_interval, remaining)
            await nap(r, step_s)
            waited_s += step_s
            cur = await _try_grab_frame(r)
            if cur is None:
                return "unavailable"
            if _actions.is_blank_transition_frame(cur):
                prev_thumb = None
                still_count = 0
                continue
            cur_thumb = _actions._frame_thumb(cur)
            if prev_thumb is not None and _actions._thumb_diff(cur_thumb, prev_thumb) < threshold:
                still_count += 1
                if still_count >= FRAME_GATE_STILL_CONSECUTIVE:
                    return "still"
            else:
                still_count = 0
            prev_thumb = cur_thumb

    if initial_s > 0.0:
        await nap(r, initial_s)
        waited_s += initial_s
        cur = await _try_grab_frame(r)
        if cur is None:
            return "unavailable"
        if _actions.is_blank_transition_frame(cur):
            saw_blank = True
        elif ref_thumb is None or _actions._thumb_diff(_actions._frame_thumb(cur), ref_thumb) >= threshold:
            if effective_settle_s > 0.0:
                await nap(r, effective_settle_s)
            return "changed"

    while True:
        elapsed = max(waited_s, float(clock_fn()) - started)
        remaining = budget_s - elapsed
        if remaining <= 1e-6:
            return "timeout"
        step_s = min(poll_interval, remaining)
        await nap(r, step_s)
        waited_s += step_s
        cur = await _try_grab_frame(r)
        if cur is None:
            return "unavailable"
        if _actions.is_blank_transition_frame(cur):
            saw_blank = True
            continue
        if saw_blank or ref_thumb is None:
            if effective_settle_s > 0.0:
                await nap(r, effective_settle_s)
            return "changed"
        if _actions._thumb_diff(_actions._frame_thumb(cur), ref_thumb) >= threshold:
            if effective_settle_s > 0.0:
                await nap(r, effective_settle_s)
            return "changed"


def _scene_signature(v: View) -> tuple[float, tuple[tuple[str, str], ...]]:
    return (
        float(getattr(v, "ts", 0.0)),
        tuple((e.kind, _clean(e.text)) for e in v.elements),
    )


BENIGN_REPEAT_STRICT_LIMIT: int = 6
BENIGN_REPEAT_HARD_CAP: int = 8
BENIGN_REPEAT_MIN_ELAPSED_S: float = 4.0
BENIGN_REPEAT_SETTLE_S: float = 0.90


def _is_benign_advance_repeat_label(
    label: str,
    *,
    screen: str = "",
    rec_action: str = "",
) -> bool:
    """True for benign advance/skip transition labels (`DSKIP`, `SKIP`, `TAPで次へ`, or result-advance `TAP`)."""
    ct = _clean(label)
    if not ct:
        return False
    up = ct.upper()
    if _is_skip_control_text(ct) or any(sub in up for sub in _TAP_TO_NEXT_SUBSTRINGS):
        return True
    return up == "TAP" and screen == "result" and rec_action == "advance_result"


def _tail_repeat_count(seq: Sequence[Any]) -> int:
    if not seq:
        return 0
    last = seq[-1]
    n = 0
    for item in reversed(seq):
        if item == last:
            n += 1
        else:
            break
    return n


def _benign_repeat_grace(
    loop_kind: str | None,
    label_raw: str,
    recent_strict: Sequence[tuple[str, tuple[str, ...], str, tuple[int, int]]],
    recent_coarse: Sequence[tuple[str, str, tuple[int, int]]],
    recent_ts: Sequence[float],
    *,
    screen: str = "",
    rec_action: str = "",
) -> tuple[str | None, bool, bool]:
    """Allow brief settle grace on repeated `DSKIP`/`SKIP`/`TAPで次へ` (and result-advance `TAP`) taps.

    Returns `(effective_loop_kind, use_settle_grace, extra_nap)`.
    """
    if not _is_benign_advance_repeat_label(label_raw, screen=screen, rec_action=rec_action):
        return loop_kind, False, False
    strict_tail = _tail_repeat_count(recent_strict)
    coarse_tail = _tail_repeat_count(recent_coarse)
    tail_len = max(strict_tail, coarse_tail)
    settle_grace = tail_len >= 2
    if loop_kind != "1-step":
        return loop_kind, settle_grace, False
    elapsed_s = (
        max(0.0, float(recent_ts[-1]) - float(recent_ts[-tail_len]))
        if len(recent_ts) >= tail_len >= 2
        else 0.0
    )
    if tail_len < BENIGN_REPEAT_STRICT_LIMIT or (
        elapsed_s < BENIGN_REPEAT_MIN_ELAPSED_S and tail_len < BENIGN_REPEAT_HARD_CAP
    ):
        return None, True, True
    return loop_kind, True, False


def _consult_training_progress_tag(rec: Mapping[str, Any], state: ProduceState) -> str | None:
    """Return a state-progress tag for 特別指導 customization steps so Lv1→Lv2→Lv3 doesn't trip loop detection."""
    best = rec.get("best") if isinstance(rec, Mapping) else None
    if not isinstance(best, Mapping):
        return None
    bkind = str(best.get("kind") or "")
    if bkind not in ("select_custom_option", "tap_customize_confirm", "confirm_customize", "ack_custom_receipt"):
        return None
    target = str(best.get("target") or state.tokubetsu_target_card or "")
    p_val = best.get("balance") if bkind == "ack_custom_receipt" and isinstance(best.get("balance"), int) else state.p_points
    variant = best.get("variant") if isinstance(best.get("variant"), Mapping) else None
    if variant is None and bkind == "ack_custom_receipt" and target:
        receipt = state.custom_receipts.get(target)
        if isinstance(receipt, Mapping) and isinstance(receipt.get("variant"), Mapping):
            variant = receipt["variant"]
    picks = variant.get("pick_counts") if isinstance(variant, Mapping) else None
    if isinstance(picks, (list, tuple)) and picks:
        prog = ",".join(str(x) for x in picks)
    else:
        prog = str(best.get("step_label") or best.get("option") or "")
    return f"{bkind}:p{p_val}:{target}:{prog}"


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
    report = await _scout_live_scene(r, v, state, deals, guard)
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


LOADOUT_DEFAULT = Path("produce") / "loadout.json"


def _loadout_matches_idol(raw: Mapping[str, Any], idol: str) -> bool:
    """Return True when parsed loadout JSON `raw` matches the requested `idol` by `idol_id` or `idol`."""
    req = str(idol or "").strip()
    if not req:
        return False
    raw_idol_id = str(raw.get("idol_id") or "").strip()
    raw_idol = str(raw.get("idol") or "").strip()
    if not raw_idol_id and not raw_idol:
        return False
    if "supports" in raw and not isinstance(raw.get("supports"), list):
        return False
    if "memories" in raw and not isinstance(raw.get("memories"), list):
        return False
    req_info = exact_idol(req)
    if req_info is not None:
        if raw_idol_id and raw_idol_id == req_info.id:
            return True
        if raw_idol:
            if exact_idol(raw_idol) == req_info:
                return True
            if _norm_idol_text(raw_idol) == _norm_idol_text(req_info.full_name):
                return True
        return False
    if raw_idol_id and raw_idol_id == req:
        return True
    return bool(raw_idol and _norm_idol_text(raw_idol) == _norm_idol_text(req))


def _loadout_path(arg: str, data_dir: Path, *, idol: str = "") -> Path | None:
    """`loadout=auto` → newest matching `$GK_DATA/produce/loadout*.json` (excluding `*.bak.json`) for `idol`,
    falling back to `$GK_DATA/produce/loadout.json`; `keep` → None (keep preset 20 as it is); else a path."""
    if arg == "keep":
        return None
    if arg not in ("", "auto"):
        p = Path(arg)
        return p if p.is_absolute() else (data_dir / p)
    default_path = data_dir / LOADOUT_DEFAULT
    req_idol = str(idol or "").strip()
    if not req_idol:
        return default_path
    produce_dir = data_dir / "produce"
    if not produce_dir.is_dir():
        return default_path
    matches: list[tuple[int, bool, str, Path]] = []
    for cand in produce_dir.glob("loadout*.json"):
        if cand.name.lower().endswith(".bak.json") or not cand.is_file():
            continue
        try:
            raw = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, Mapping) or not _loadout_matches_idol(raw, req_idol):
            continue
        try:
            mtime_ns = cand.stat().st_mtime_ns
        except OSError:
            continue
        matches.append((mtime_ns, cand.name != LOADOUT_DEFAULT.name, cand.name, cand))
    if matches:
        matches.sort(reverse=True)
        return matches[0][3]
    return default_path


def _load_loadout_data(loadout_arg: str, data_dir: Path, *, idol: str = "") -> dict[str, Any] | None:
    """Read and parse the configured loadout JSON if present and valid."""
    path = _loadout_path(loadout_arg, data_dir, idol=idol)
    if path is None or not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _hydrate_state_from_loadout(state: ProduceState, loadout_arg: str, data_dir: Path) -> bool:
    """Populate blank idol/plan (and auto-started terminal setup) from the configured loadout JSON."""
    raw = _load_loadout_data(loadout_arg, data_dir, idol=state.idol)
    if not raw:
        return False
    loadout_idol = str(raw.get("idol") or "").strip()
    info = exact_idol(loadout_idol) if loadout_idol else None
    if info is None:
        return False
    changed = False
    if not state.idol:
        if state.plan and state.plan != info.plan:
            return False
        state.idol = info.full_name
        state.apply_idol(info.full_name, override_plan=False, _seed_deck=False)
        changed = True
    elif exact_idol(state.idol) != info:
        return False
    rental_spec = raw.get("rental_support")
    if isinstance(rental_spec, Mapping) and state.setup_rental_target is None:
        state.setup_rental_target = dict(rental_spec)
        changed = True
    if raw.get("allow_rental_fallback") is True and not state.setup_rental_allow_fallback:
        state.setup_rental_allow_fallback = True
        changed = True
    raw_fallbacks = raw.get("rental_support_fallbacks")
    if raw_fallbacks and not state.setup_rental_fallbacks:
        primary_id = str(
            (state.setup_rental_target or {}).get("id")
            or (rental_spec.get("id") if isinstance(rental_spec, Mapping) else "")
            or ""
        )
        resolved_fallbacks = _resolve_rental_support_fallbacks(
            raw_fallbacks, primary_id=primary_id, data_dir=data_dir
        )
        if resolved_fallbacks:
            state.setup_rental_fallbacks = resolved_fallbacks
            changed = True
    if not state.terminal_version and not state.campaign_origin and state.campaign_sources:
        origin_id = state.campaign_sources[0]
        origin_path = runs_dir(data_dir) / f"{origin_id}.json"
        if origin_id and Path(origin_id).name == origin_id and origin_path.is_file():
            try:
                origin_row = json.loads(origin_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                origin_row = None
            origin_idol = str((origin_row or {}).get("idol") or "").strip()
            if (
                isinstance(origin_row, dict)
                and origin_row.get("run_id") == origin_id
                and origin_row.get("dry_run") is False
                and (not origin_idol or exact_idol(origin_idol) == info)
                and (not origin_row.get("plan") or origin_row.get("plan") == state.plan)
                and any(
                    (h.get("recommendation") or {}).get("action") == "start_produce"
                    and h.get("planned_tap")
                    for h in (origin_row.get("history") or ())
                )
            ):
                prev_origin = state.campaign_origin
                prev_setup = state.terminal_setup
                state.campaign_origin = origin_id
                state.terminal_setup = raw
                try:
                    from gk.agent import terminal
                    from gk.exam import _rust

                    terminal.setup_for(state)
                    if hasattr(_rust.load(), "produce_terminal"):
                        state.terminal_version = 1
                        changed = True
                    else:
                        state.campaign_origin = prev_origin
                        state.terminal_setup = prev_setup
                except (ValueError, RuntimeError, OSError, TypeError, KeyError, ImportError):
                    state.campaign_origin = prev_origin
                    state.terminal_setup = prev_setup
    return changed


async def _slot20_hook(
    r: Run,
    guard: ProduceGuard,
    state: ProduceState,
    report: dict[str, Any],
    v: View,
    loadout_arg: str,
    data_dir: Path,
    dry_run: bool,
) -> str | None:
    """Run the slot-20 writer when the setup reaches it (docs/architecture.md, Slot 20 writer):
    the Challenge P-items on step 2 (Legend), then `write_slot20` on step 2 / step 3 of preset 20.
    Returns what it did (the loop then reads a fresh scene), or None. Raises `slot20.Stop`."""
    step = str((report.get("parsed") or {}).get("step") or "")
    rec = report.get("recommendation") or {}
    scene = _view_to_scene(v)
    raw = getattr(getattr(r, "service", None), "scene_raw", None)
    if isinstance(raw, dict) and raw.get("ts") == v.ts:
        scene = raw
    say = lambda text: r.step(text)  # noqa: E731
    if (
        step == "step2_support"
        and state.difficulty == "legend"
        and not state.setup_challenge_items_done
        and slot20.challenge_anchor(scene) is not None
    ):
        recs = _recommended_challenge_p_items(state)
        info = produce_master.idol_plan(state.idol) if state.idol else None
        order = list(info.stat_bias) if info and info.stat_bias else ["vi", "da", "vo"]
        if dry_run:
            await r.step(f"dry_run: would equip Challenge P-items (recommended {', '.join(recs)}; stat order {order})")
            state.setup_challenge_items_done = True
            return "challenge_dry_run"
        w = slot20.Writer(r, guard, state.plan, log_step=say)
        anchor = slot20.challenge_anchor(scene)
        m = slot20.TOTAL_RE.search(slot20._n(anchor.text)) if anchor else None
        if (m and int(m.group(1)) >= 90 and slot20.challenge_panel(scene) is None
                and slot20.challenge_panel(scene, await r.frame()) is None):
            # all three slots already hold an item (a rerun of the setup): the names are not read back; the
            # writer equips the recommendation when it fills slots, so assume it
            await r.step(f"Challenge P-items already equipped (合計 +{m.group(1)}); assuming {', '.join(recs)}")
            state.setup_challenge_equipped = list(recs)
            state.setup_challenge_items_done = True
            return "challenge_kept"
        state.setup_challenge_equipped = await w.equip_challenge(scene, recs, order)
        state.setup_challenge_items_done = True
        return "challenge_equipped"
    if rec.get("action") != "write_slot20" or step not in ("step2_support", "step3_memory"):
        return None
    path = _loadout_path(loadout_arg, data_dir, idol=state.idol)
    if path is None:
        await r.step(f"loadout=keep: preset 20 kept as it is on {step}")
        state.slot20_done[step] = True
        return "slot20_kept"
    if not path.exists():
        raise slot20.Stop(
            f"no loadout winner at {path}: run `produce_sim --search-loadout --out {path}` "
            "(docs/setup.md, Loadout search), or pass loadout=keep"
        )
    master_dir = data_dir / "master"
    winner = slot20.load_winner(path, data_dir / "inventory", master_dir=master_dir)
    problems = slot20.plan_problems(winner, state.plan, master_dir=master_dir)
    if winner.idol and state.idol and _norm_idol_text(winner.idol) != _norm_idol_text(state.idol):
        problems.append(f"the loadout is for {winner.idol}, this run is {state.idol}")
    if problems:
        raise slot20.Stop("plan guard refused the loadout: " + "; ".join(problems))
    if state.setup_rental_target is None and not state.setup_rental_verified:
        _hydrate_state_from_loadout(state, loadout_arg, data_dir)
    is_mem = step == "step3_memory"
    targets = winner.memories if is_mem else winner.supports
    if recorder := getattr(r, "produce_evidence", None):
        recorder.setup(step, targets, is_mem)
    names = [
        f"#{m.get('idx')} {slot20.memory_card(m).get('name')}" if is_mem else f"{m.get('name')} Lv{m.get('level')}"
        for m in targets
    ]
    if dry_run:
        await r.step(f"dry_run: would write preset 20 {step}: {', '.join(names)}")
        state.slot20_done[step] = True
        return "slot20_dry_run"
    await r.step(f"writing preset 20 {step} from {path.name}: {', '.join(names)}")
    w = slot20.Writer(r, guard, state.plan, log_step=say, master_dir=master_dir)
    if is_mem:
        inv_mems = json.loads((data_dir / "inventory" / "memories.json").read_text())["memories"]
        await w.write_memories(
            scene, targets, inv_mems, lambda t: resolve.resolve("card", t, plan=state.plan) if t else None
        )
    else:
        await w.write_supports(scene, targets, lambda t: resolve.resolve("support", t) if t else None)
    state.slot20_done[step] = True
    return "slot20_written"


def _rollback_dropped_training_tap(data_dir: Path, state: ProduceState, source: str, views: Sequence[View]) -> bool:
    """Undo in-memory debit mutation when evidence proves a sole confirm_customize tap was dropped."""
    from copy import deepcopy
    import hashlib
    from gk.agent import training_debit

    run_path = _runs_dir(data_dir) / f"{source}.json"
    ev_path = data_dir / "produce" / "evidence" / source / "events.jsonl"
    if not run_path.is_file() or not ev_path.is_file():
        return False
    raw_bytes = run_path.read_bytes()
    seg = json.loads(raw_bytes)
    seg_hist = seg.get("history") or []
    taps = [ev for ev in seg_hist if ev.get("planned_tap")]
    if len(taps) != 1 or seg_hist[0] is not taps[0]:
        return False
    best = (seg_hist[0].get("recommendation") or {}).get("best") or {}
    name = best.get("target")
    variant = best.get("variant")
    cost = best.get("cost")
    before = seg_hist[0].get("p_points")
    if (best.get("kind") != "confirm_customize" or not name or not isinstance(variant, Mapping)
            or type(cost) is not int or cost <= 0 or type(before) is not int or before != state.p_points + cost
            or state.custom_cards.get(name) != dict(variant) or name in state.custom_receipts
            or any(ev.get("screen") != "consult" or ev.get("week") != state.week or ev.get("planned_tap") is not None
                   for ev in seg_hist[1:])):
        return False
    parent_id = seg.get("campaign_parent")
    if not parent_id or Path(parent_id).name != parent_id:
        return False
    parent_path = _runs_dir(data_dir) / f"{parent_id}.json"
    if not parent_path.is_file():
        return False
    parent = json.loads(parent_path.read_text())
    if parent.get("p_points") != before:
        return False
    lines = [ln for ln in ev_path.read_text().splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    rows = [json.loads(ln) for ln in lines]
    if (any(r.get("seq") != i + 1 for i, r in enumerate(rows))
            or rows[0].get("event") != "start" or rows[0].get("run_id") != source
            or rows[0].get("mode") != "full" or rows[0].get("version") != 1
            or any(r.get("event") == "sent" for r in rows)
            or rows[-1].get("event") != "end" or rows[-1].get("run_id") != source
            or rows[-1].get("dropped") != 1
            or rows[-1].get("run_sha256") != hashlib.sha256(raw_bytes).hexdigest()):
        return False
    for view in views:
        if not training_debit.present(view):
            return False
        arrows = [e for e in view.elements if _clean(e.text) == "→"]
        if len(arrows) != 1:
            return False
        arrow = arrows[0]
        amounts = sorted(
            (e for e in view.elements if _clean(e.text).isdigit() and abs(e.centre[1] - arrow.centre[1]) < arrow.box[3] / 2),
            key=lambda e: e.centre[0],
        )
        if [_clean(e.text) for e in amounts] != [str(before), str(before - cost)]:
            return False
    if len(state.prior_history) < len(seg_hist) or state.prior_history[-len(seg_hist):] != seg_hist:
        return False
    state.p_points = before
    state.custom_cards = deepcopy(parent.get("custom_cards") or {})
    state.custom_card_slots = deepcopy(parent.get("custom_card_slots") or {})
    state.custom_receipts = deepcopy(parent.get("custom_receipts") or {})
    state.tokubetsu_customize_count = int(parent.get("tokubetsu_customize_count") or 0)
    state.prior_history = state.prior_history[:-len(seg_hist)]
    return True


def _reconcile_unreceipted_training_after_reopen(data_dir: Path, state: ProduceState, v: View) -> bool:
    """Roll back an unreceipted confirm_customize after Title/reopen if step-0 evidence & live grid agree."""
    from copy import deepcopy
    import hashlib
    from gk.agent import training_debit

    trailing_reopen = False
    last_ev = None
    for ev in reversed(state.prior_history):
        if not ev.get("planned_tap"):
            continue
        label = (ev["planned_tap"] or {}).get("label") or ""
        if ev.get("week") == state.week and _is_reopen_label(label):
            trailing_reopen = True
            continue
        last_ev = ev
        break
    reopened = bool(
        getattr(state, "_reopened_from_title", False)
        or trailing_reopen
        or any(_is_reopen_label((ev.get("planned_tap") or {}).get("label") or "") for ev in state.history)
    )
    if not reopened:
        return False
    cs = parse_consult_screen(v)
    if (not cs.is_tokubetsu_shido or cs.is_custom_picker or cs.is_customize_confirm
            or cs.customize_el is None or cs.customize_el.state != "dim" or cs.p_points is None):
        return False
    in_run_snap = getattr(state, "_unreceipted_confirm_snap", None)
    if isinstance(in_run_snap, Mapping) and in_run_snap.get("week") == state.week:
        snap_name = str(in_run_snap.get("name") or "")
        snap_p = in_run_snap.get("p_points")
        if snap_name and snap_name not in state.custom_receipts and snap_p is not None:
            if cs.p_points == snap_p and cs.p_points != state.p_points:
                state.p_points = cs.p_points
                state.custom_cards = deepcopy(in_run_snap.get("custom_cards") or {})
                state.custom_card_slots = deepcopy(in_run_snap.get("custom_card_slots") or {})
                state.tokubetsu_customize_count = int(in_run_snap.get("tokubetsu_customize_count") or 0)
                state.tokubetsu_target_card = None
                state.tokubetsu_selected_slot = None
                state.tokubetsu_target_option = None
                state.tokubetsu_pending_variant = None
                state.tokubetsu_pending_cost = None
                state.tokubetsu_pending_confirm = None
                state.training_authorization = None
                state.training_execution = None
                state._unreceipted_confirm_snap = None
                state._reopened_from_title = False
                return True
            if cs.p_points == state.p_points:
                state._unreceipted_confirm_snap = None
                state._reopened_from_title = False
                return False
    if any(
        ev.get("planned_tap") and not _is_reopen_label((ev["planned_tap"] or {}).get("label") or "")
        for ev in state.history
    ):
        return False
    if not last_ev or last_ev.get("week") != state.week or last_ev.get("screen") != "consult":
        return False
    last = (last_ev.get("recommendation") or {}).get("best") or {}
    if not last_ev.get("training") or last.get("kind") != "confirm_customize":
        return False
    name = last.get("target")
    variant = last.get("variant")
    cost = last.get("cost")
    if (not name or not isinstance(variant, Mapping) or type(cost) is not int or cost <= 0
            or name in state.custom_receipts or state.custom_cards.get(name) != dict(variant)
            or cs.p_points != state.p_points + cost):
        return False
    candidates = (
        list(reversed(state.campaign_sources))
        if state.campaign_sources
        else ([state.campaign_parent] if state.campaign_parent else [])
    )
    parent_id = None
    run_path = ev_path = None
    for seg_id in candidates:
        if not seg_id or Path(seg_id).name != seg_id:
            return False
        cand_run = _runs_dir(data_dir) / f"{seg_id}.json"
        if not cand_run.is_file():
            return False
        cand_doc = json.loads(cand_run.read_text())
        cand_hist = cand_doc.get("history") or []
        cand_taps = [ev for ev in cand_hist if ev.get("planned_tap")]
        if not cand_taps or all(_is_reopen_label((ev["planned_tap"] or {}).get("label") or "") for ev in cand_taps):
            if (cand_doc.get("p_points") != state.p_points
                    or cand_doc.get("custom_cards") != state.custom_cards
                    or cand_doc.get("custom_receipts") != state.custom_receipts
                    or int(cand_doc.get("tokubetsu_customize_count") or 0) != state.tokubetsu_customize_count):
                return False
            continue
        if cand_taps[-1] != last_ev:
            return False
        parent_id = seg_id
        run_path = cand_run
        ev_path = data_dir / "produce" / "evidence" / seg_id / "events.jsonl"
        break
    if not parent_id or run_path is None or ev_path is None or not ev_path.is_file():
        return False
    raw_bytes = run_path.read_bytes()
    lines = [ln for ln in ev_path.read_text().splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    rows = [json.loads(ln) for ln in lines]
    if (any(r.get("seq") != i + 1 for i, r in enumerate(rows))
            or rows[0].get("event") != "start" or rows[0].get("run_id") != parent_id
            or rows[0].get("mode") != "full" or rows[0].get("version") != 1
            or rows[-1].get("event") != "end" or rows[-1].get("run_id") != parent_id
            or rows[-1].get("run_sha256") != hashlib.sha256(raw_bytes).hexdigest()):
        return False
    ckpt = next((r for r in rows if r.get("event") == "checkpoint" and r.get("step") == 0), None)
    if not ckpt:
        return False
    snap = ckpt.get("snapshot") or {}
    if snap.get("p_points") != cs.p_points:
        return False
    prev_count = int(snap.get("tokubetsu_customize_count") or 0)
    remaining = {int(m[1]) for e in v.elements
                 if (m := re.search(r"カスタマイズ可能.*あと(\d+)枚", _clean(e.text)))}
    if remaining != {TOKUBETSU_MAX_PER_VISIT - prev_count}:
        return False
    state.p_points = cs.p_points
    state.custom_cards = deepcopy(snap.get("custom_cards") or {})
    state.custom_card_slots = deepcopy(snap.get("custom_card_slots") or {})
    state.custom_receipts = deepcopy(snap.get("custom_receipts") or {})
    state.tokubetsu_customize_count = prev_count
    state.tokubetsu_target_card = None
    state.tokubetsu_selected_slot = None
    state.tokubetsu_target_option = None
    state.tokubetsu_pending_variant = None
    state.tokubetsu_pending_cost = None
    while state.prior_history:
        tail = state.prior_history[-1]
        if tail.get("week") == state.week and (
            tail.get("screen") == "consult"
            or _is_reopen_label((tail.get("planned_tap") or {}).get("label") or "")
            or not tail.get("planned_tap")
        ):
            state.prior_history.pop()
        else:
            break
    state._reopened_from_title = False
    return True


def _verify_unreceipted_consult_delete_checkpoint(
    data_dir: Path,
    state: ProduceState,
    last_ev: Mapping[str, Any],
    card: str,
    cost: int,
) -> dict[str, Any] | None:
    """Verify sealed parent checkpoint evidence for an unreceipted `confirm_delete_payment`."""
    import hashlib

    last_step = last_ev.get("step")
    if (
        not isinstance(card, str)
        or not card
        or type(cost) is not int
        or cost <= 0
        or type(last_step) is not int
        or state.consult_delete_count < 1
    ):
        return None
    expected_cost = produce_master.consult_cost("delete", count=state.consult_delete_count - 1)
    if expected_cost != cost:
        return None
    pre_p_points = state.p_points + cost

    candidates = (
        list(reversed(state.campaign_sources))
        if state.campaign_sources
        else ([state.campaign_parent] if state.campaign_parent else [])
    )
    parent_id = None
    run_path = ev_path = None
    for seg_id in candidates:
        if not seg_id or Path(seg_id).name != seg_id:
            return None
        cand_run = _runs_dir(data_dir) / f"{seg_id}.json"
        if not cand_run.is_file():
            return None
        cand_doc = json.loads(cand_run.read_text())
        cand_hist = cand_doc.get("history") or []
        cand_taps = [ev for ev in cand_hist if ev.get("planned_tap")]
        cand_non_reopen = [
            ev for ev in cand_taps
            if not _is_reopen_label((ev["planned_tap"] or {}).get("label") or "")
        ]
        if not cand_non_reopen:
            if (
                cand_doc.get("p_points") != state.p_points
                or int(cand_doc.get("consult_delete_count") or 0) != state.consult_delete_count
                or cand_doc.get("deck") != state.deck
            ):
                return None
            continue
        last_cand_idx = next(i for i in range(len(cand_taps) - 1, -1, -1) if cand_taps[i] is cand_non_reopen[-1])
        if any(ev.get("week") != state.week for ev in cand_taps[last_cand_idx + 1:]):
            return None
        if cand_non_reopen[-1] != last_ev:
            return None
        parent_id = seg_id
        run_path = cand_run
        ev_path = data_dir / "produce" / "evidence" / seg_id / "events.jsonl"
        break
    if not parent_id or run_path is None or ev_path is None or not ev_path.is_file():
        return None
    raw_bytes = run_path.read_bytes()
    lines = [ln for ln in ev_path.read_text().splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    rows = [json.loads(ln) for ln in lines]
    if (
        any(r.get("seq") != i + 1 for i, r in enumerate(rows))
        or rows[0].get("event") != "start"
        or rows[0].get("run_id") != parent_id
        or rows[0].get("mode") != "full"
        or rows[0].get("version") != 1
        or rows[-1].get("event") != "end"
        or rows[-1].get("run_id") != parent_id
        or rows[-1].get("run_sha256") != hashlib.sha256(raw_bytes).hexdigest()
    ):
        return None
    ckpts = [
        r for r in rows
        if r.get("event") == "checkpoint"
        and type(r.get("step")) is int
        and r["step"] < last_step
    ]
    if not ckpts:
        return None
    ckpt = max(ckpts, key=lambda r: r["step"])
    snap = ckpt.get("snapshot") or {}
    snap_deck = snap.get("deck")
    if (
        snap.get("p_points") != pre_p_points
        or snap.get("consult_delete_count") is None
        or int(snap["consult_delete_count"]) != state.consult_delete_count - 1
        or not isinstance(snap_deck, list)
        or Counter(snap_deck) - Counter(state.deck) != Counter({card: 1})
        or Counter(state.deck) - Counter(snap_deck)
    ):
        return None
    return snap


def _find_reconcilable_consult_delete(
    data_dir: Path,
    state: ProduceState,
    v: View,
    *,
    allow_parked: bool = False,
) -> tuple[dict[str, Any], int] | None:
    """Verify an unreceipted `confirm_delete_payment` against sealed parent checkpoint evidence."""
    trailing_reopen = False
    last_ev: dict[str, Any] | None = None
    last_idx: int | None = None
    for idx in range(len(state.prior_history) - 1, -1, -1):
        ev = state.prior_history[idx]
        if not ev.get("planned_tap"):
            continue
        label = (ev["planned_tap"] or {}).get("label") or ""
        if ev.get("week") == state.week and _is_reopen_label(label):
            trailing_reopen = True
            continue
        last_ev = ev
        last_idx = idx
        break
    reopened = bool(
        getattr(state, "_reopened_from_title", False)
        or trailing_reopen
        or any(_is_reopen_label((ev.get("planned_tap") or {}).get("label") or "") for ev in state.history)
    )
    if any(
        ev.get("planned_tap") and not _is_reopen_label((ev["planned_tap"] or {}).get("label") or "")
        for ev in state.history
    ):
        return None
    if not reopened and not allow_parked:
        return None
    if inspect_produce_screen(v).kind != "consult":
        return None
    cs = parse_consult_screen(v, delete_count=state.consult_delete_count)
    if (
        cs.is_tokubetsu_shido
        or cs.is_custom_picker
        or cs.is_exchange_confirm
        or cs.is_customize_confirm
        or cs.is_exit_confirm
        or cs.p_points is None
        or cs.delete_el is None
        or cs.delete_el.state == "dim"
    ):
        return None
    if last_ev is None or last_idx is None or last_ev.get("week") != state.week or last_ev.get("screen") != "setup_modal":
        return None
    rec = last_ev.get("recommendation") or {}
    if rec.get("modal") != "スキルカード削除確認" and rec.get("action") != "confirm_delete_payment":
        return None
    card = rec.get("delete")
    cost = rec.get("delete_cost")
    if (
        not isinstance(card, str)
        or not card
        or type(cost) is not int
        or cost <= 0
        or cs.p_points != state.p_points + cost
        or cs.delete_cost != cost
    ):
        return None
    snap = _verify_unreceipted_consult_delete_checkpoint(data_dir, state, last_ev, card, cost)
    if snap is None:
        return None
    return snap, last_idx


def _reconcile_unreceipted_consult_delete_after_reopen(
    data_dir: Path,
    state: ProduceState,
    v: View,
    *,
    allow_parked: bool = False,
) -> bool:
    """Roll back an unreceipted `confirm_delete_payment` after Title/reopen if sealed checkpoint & live 相談 HUD agree."""
    found = _find_reconcilable_consult_delete(data_dir, state, v, allow_parked=allow_parked)
    if found is None:
        return False
    snap, last_idx = found
    state.p_points = int(snap["p_points"])
    state.consult_delete_count = int(snap["consult_delete_count"])
    state.deck = list(snap["deck"])
    state.consult_delete_request = None
    state.consult_pending_confirm = None
    state.pending_delete = None
    state.prior_history = state.prior_history[:last_idx]
    _replay_consult_bookkeeping(state)
    state._reopened_from_title = False
    return True


def _restore_training_menu(data_dir, state, source, views, *, frames=None, reader=None):
    """Restore only the selected training card. Payment authority never survives a restart."""
    campaign_state.restore(data_dir, state, expected_id=source)
    from gk.agent import training_debit
    if (not training_debit.confirmed_visit(state)
            or not state.campaign_origin or views[1].ts <= views[0].ts):
        raise ValueError("expected independent training menu reads")
    _rollback_dropped_training_tap(data_dir, state, source, views)
    if (
        len(views) >= 2
        and all(not view.dialog for view in views)
        and parse_consult_screen(views[0]).p_points == parse_consult_screen(views[1]).p_points
    ):
        _reconcile_unreceipted_training_after_reopen(data_dir, state, views[1])
    actions = [e for e in state.prior_history if e.get("planned_tap") and not e.get("reason")]
    if 0 <= state.tokubetsu_customize_count <= TOKUBETSU_MAX_PER_VISIT:
        remaining = TOKUBETSU_MAX_PER_VISIT - state.tokubetsu_customize_count
        grid_parsed = [parse_consult_screen(view) for view in views]
        initial_grid_ok = all(
            not view.dialog
            and not inspect_produce_screen(view).danger.dangerous
            and not training_debit.present(view)
            and not training_debit.success(view)
            and not any(
                _clean(e.text) in ("カスタマイズメニュー", "実行する", "カスタマイズ実行確認", "特別指導終了確認")
                for e in view.elements
            )
            and cs.is_tokubetsu_shido
            and not cs.is_custom_picker
            and not cs.is_customize_confirm
            and not cs.is_exit_confirm
            and cs.cards
            and cs.customize_el is not None
            and cs.customize_el.state == "dim"
            and {int(m[1]) for e in view.elements
                 if (m := re.search(r"カスタマイズ可能.*あと(\d+)枚", _clean(e.text)))} == {remaining}
            for view, cs in zip(views, grid_parsed)
        )
        if initial_grid_ok:
            grid_pp = {cs.p_points for cs in grid_parsed}
            obs_pp = next(iter(grid_pp)) if len(grid_pp) == 1 else None
            pp_ok = obs_pp is not None and (
                obs_pp == state.p_points
                or _recovered_truncated_training_ppoints(state, obs_pp)
            )
            if (
                not pp_ok
                and frames is not None
                and len(frames) == len(views)
                and all(frame is not None for frame in frames)
            ):
                reread_views = [
                    _reread_week_p_points_from_frame(
                        view,
                        frame,
                        state=state,
                        reader=reader,
                        force_on_mismatch=True,
                    )
                    for view, frame in zip(views, frames, strict=True)
                ]
                grid_parsed = [parse_consult_screen(view) for view in reread_views]
                grid_pp = {cs.p_points for cs in grid_parsed}
                obs_pp = next(iter(grid_pp)) if len(grid_pp) == 1 else None
                pp_ok = obs_pp is not None and (
                    obs_pp == state.p_points
                    or _recovered_truncated_training_ppoints(state, obs_pp)
                )
            if pp_ok:
                if obs_pp != state.p_points:
                    state.p_points = obs_pp
                state.tokubetsu_target_card = None
                state.tokubetsu_selected_slot = None
                state.tokubetsu_target_option = None
                state.tokubetsu_pending_variant = None
                state.tokubetsu_pending_cost = None
                state.tokubetsu_stale_preview = False
                return
    recent = list(reversed(actions))
    if recent and ((recent[0].get("recommendation") or {}).get("best") or {}).get("kind")=="cancel_custom_picker":
        frame_seq = frames if frames is not None else (None,) * len(views)
        if not all(
            training.completed_grid(v, parse_consult_screen(v), state, frame=f)
            or training.exhausted_grid(v, parse_consult_screen(v), state)
            for v, f in zip(views, frame_seq, strict=True)
        ):
            raise ValueError("unverified completed training grid")
        state.tokubetsu_customize_count = training.visit_count(state)
        return
    if recent and ((recent[0].get("recommendation") or {}).get("best") or {}).get("kind") == "exit":
        proof = training.verified_exit_confirm_proof(state)
        if not proof or not all(
            not inspect_produce_screen(v).danger.dangerous
            and (cs := parse_consult_screen(v)).is_tokubetsu_shido
            and cs.is_exit_confirm
            and cs.p_points in (None, state.p_points)
            and cs.confirm_el is not None
            and cs.confirm_el.state == "primary"
            and _clean(cs.confirm_el.text) in ("終了する", "終了", "はい", "決定", "決定する")
            and (
                proof == "exit_scored"
                or not any("まだカスタマイズ可能" in _clean(e.text) for e in v.elements)
                or _exit_confirm_cancel_el(v, cs) is not None
            )
            for v in views
        ):
            raise ValueError("unverified training exit confirmation")
        state.tokubetsu_customize_count = training.visit_count(state)
        state.tokubetsu_pending_confirm = (proof, max(views[0].ts, views[1].ts - 1.0), state.p_points)
        return
    for idx, event in enumerate(recent[:3]):
        receipt = (event.get("recommendation") or {}).get("best") or {}
        if receipt.get("kind") == "select_custom_card":
            break
        if receipt.get("kind") != "ack_custom_receipt":
            continue
        name = receipt.get("target")
        pending = [(e.get("recommendation") or {}).get("best") or {} for e in reversed(recent[:idx])]
        if (len(pending)==1 and pending[0].get("kind")=="tap_customize_confirm"
                and pending[0].get("automatic_preview") and pending[0].get("target")==name):
            # The game retained the last option after the previous verified purchase.
            # Require the newly opened receipt below, never reconstruct a missing tap.
            automatic_review = True
        else:
            automatic_review = False
        if (not name or name not in state.custom_card_slots or name not in state.custom_cards
                or receipt.get("balance") != state.p_points or event.get("week") != state.week
                or (not automatic_review and [d.get("kind") for d in pending] != ["select_custom_option","tap_customize_confirm"][:idx])
                or any(d.get("target") != name for d in pending)):
            raise ValueError("unmatched post-debit menu")
        if idx+1 >= len(recent):
            raise ValueError("missing debit behind acknowledgement")
        attested = recent[idx+1]
        confirmed = (attested.get("recommendation") or {}).get("best") or {}
        if (confirmed.get("kind") != "confirm_customize" or confirmed.get("target") != name
                or confirmed.get("variant") != state.custom_cards[name]
                or attested.get("week") != state.week or confirmed.get("cost") != receipt.get("cost")
                or attested.get("p_points") != state.p_points+receipt.get("cost")
                or _clean(event["planned_tap"]["label"]) != _clean(name+"をカスタマイズしました")):
            raise ValueError("training receipt was not matched to a debit")
        state.custom_receipts[name] = {"variant":dict(confirmed["variant"]),
                                       "slot":list(state.custom_card_slots[name]),"copies":state.deck.count(name)}
        state.tokubetsu_selected_slot = list(state.custom_card_slots[name])
        state.tokubetsu_target_card = name
        state.tokubetsu_customize_count = training.visit_count(state)
        if pending:
            step = pending[0]
            if any(any(d.get(k) != step.get(k) for k in ("cost","option","variant")) for d in pending):
                raise ValueError("training variant changed")
            state.tokubetsu_pending_cost = step["cost"]
            state.tokubetsu_target_option = step["option"]
            state.tokubetsu_pending_variant = step["variant"]
        from gk.agent.training_debit import present
        for view in views:
            if (idx == 2 or automatic_review) and present(view):
                continue
            if (idx == 2 or automatic_review or view.dialog or not view.find("カスタマイズメニュー")
                    or parse_consult_screen(view).p_points != state.p_points
                    or inspect_produce_screen(view).danger.dangerous):
                raise ValueError("unverified continuing training menu")
        return
    chosen = next((i for i, ev in enumerate(recent)
                   if (ev.get("recommendation") or {}).get("best", {}).get("kind") == "select_custom_card"), None)
    if chosen is None or chosen > 9:
        raise ValueError("unmatched training selection")
    chain = list(reversed(recent[:chosen+1]))
    raw_steps = [(ev.get("recommendation") or {}).get("best") or {} for ev in chain]
    steps = []
    idx = 0
    while idx < len(raw_steps):
        if (idx + 2 < len(raw_steps)
                and raw_steps[idx].get("kind") == "select_custom_option"
                and raw_steps[idx + 1].get("kind") == "tap_customize_confirm"
                and raw_steps[idx + 2].get("kind") in ("cancel_unprovable_training", "cancel_superseded_training")
                and raw_steps[idx].get("option") == raw_steps[idx + 1].get("option") == raw_steps[idx + 2].get("option")
                and raw_steps[idx + 1].get("variant") == raw_steps[idx].get("variant")):
            idx += 3
            continue
        if (idx + 1 < len(raw_steps)
                and raw_steps[idx].get("kind") == "select_custom_option"
                and raw_steps[idx + 1].get("kind") == "select_custom_option"):
            idx += 1
            continue
        steps.append(raw_steps[idx])
        idx += 1
    chosen = len(steps) - 1
    cancelled_preview = bool(
        chosen == 1
        and len(raw_steps) > len(steps)
        and raw_steps[-1].get("kind") in ("cancel_unprovable_training", "cancel_superseded_training")
    )
    sequence = ["select_custom_card", "tap_customize", "select_custom_option", "tap_customize_confirm"]
    if chosen < 0 or [step.get("kind") for step in steps] != (sequence + sequence[1:])[:len(steps)]:
        raise ValueError("interrupted training sequence")
    choice = steps[0]
    name, slot = choice.get("target"), choice.get("slot")
    repeated = bool(
        name and slot and name in state.custom_cards and training.confirmed_copy(state, name)
        and state.custom_card_slots.get(name) == slot and name in training.visit_targets(state)
    )
    if (not name or name not in state.deck or not slot or not choice.get("option")
            or (name in state.custom_cards and not repeated)
            or any(not training.confirmed_copy(state, k) for k in state.custom_cards)
            or _slot_key(chain[0]["planned_tap"]["point"]) != slot
            or any(ev.get("screen") != "consult" or ev.get("week") != state.week
                   or ev.get("p_points") != state.p_points for ev in chain)
            or any(step.get("target") != name for step in raw_steps)):
        raise ValueError("missing proven training selection")
    if any(step.get("slot") != slot for step in steps if step["kind"] == "tap_customize"):
        raise ValueError("changed training slot")
    if chosen > 3:
        # A closed, unpaid review can be followed by a fresh picker for the same slot.
        steps = [steps[0], *steps[4:]]
        chosen -= 3
    elif chosen == 3 and all(not training_debit.present(v) and v.find("カスタマイズメニュー")
                             and not v.find("実行する") for v in views):
        # Discard the interrupted preview. Recheck the unmodified menu below and
        # require the regular selected-slot and effect checks before a new review.
        if not all(e.get("screen") == "consult" and e.get("week") == state.week
                   and not e.get("planned_tap") for e in state.prior_history[state.prior_history.index(chain[-1])+1:]):
            raise ValueError("intervening training action")
        chosen = 0
    active = steps[2] if chosen >= 2 else (steps[1] if chosen == 1 else choice)
    if chosen >= 1 and (
        not active.get("option")
        or type(active.get("cost")) is not int
        or active["cost"] <= 0
        or (chosen >= 2 and any(step.get("option") != active["option"] or step.get("cost") != active["cost"] for step in steps[2:]))
    ):
        raise ValueError("missing proven training selection")
    for view in views:
        if chosen == 3:
            from gk.agent.training_debit import present
            if not present(view) or steps[3].get("variant") != steps[2].get("variant"):
                raise ValueError("changed training receipt")
            continue
        if view.dialog or not view.find("カスタマイズメニュー") or inspect_produce_screen(view).danger.dangerous:
            raise ValueError("unexpected training menu")
        cs = parse_consult_screen(view)
        if (not cs.is_tokubetsu_shido or cs.p_points != state.p_points
                or resolve.card_key(cs.selected_name or "") != name):
            raise ValueError("training identity or available points changed")
        if chosen:
            run = [e for e in view.all("button") if _clean(e.text) == "実行する"]
            allowed_states = ("dim", "primary") if cancelled_preview else (("dim",) if chosen == 1 else ("primary",))
            if len(run) != 1 or run[0].state not in allowed_states:
                raise ValueError("unexpected training execution state")
        elif not cs.customize_el or cs.customize_el.state != "primary" or cs.is_custom_picker:
            raise ValueError("unverified customize control")
    state.tokubetsu_customize_count = training.visit_count(state)
    state.tokubetsu_target_card = name
    state.tokubetsu_selected_slot = list(slot)
    state.tokubetsu_target_option = active["option"] if chosen >= 2 else None
    state.tokubetsu_stale_preview = False
    if chosen >= 2:
        prior_variant = steps[2].get("variant")
        all_steps = _training_steps(name, state)
        variants = [
            s for s in all_steps
            if s["option_label"] == active["option"]
            and s["record"] == prior_variant
            and s["cost"] == active["cost"]
        ]
        if len(variants) == 1:
            state.tokubetsu_pending_variant = dict(variants[0]["record"])
            state.tokubetsu_pending_cost = active["cost"]
        elif (
            chosen == 2
            and isinstance(prior_variant, Mapping)
            and prior_variant.get("source") == "master"
            and len([
                s for s in all_steps
                if s["option_label"] == active["option"]
                and s["cost"] == active["cost"]
                and s["record"].get("source") == prior_variant.get("source")
                and s["record"].get("picks") == prior_variant.get("picks")
                and s["record"].get("pick_counts") == prior_variant.get("pick_counts")
            ]) == 1
            and all(
                len([e for e in view.all("button") if _clean(e.text) == "一覧に戻る" and e.state == "secondary"]) == 1
                for view in views
            )
        ):
            # Master customization effects changed since the unpaid preview was opened
            # (e.g. a masterdata fix). Clear pending selection authority and return to
            # the card grid via 一覧に戻る so all cards are re-ranked under current data.
            state.tokubetsu_target_option = None
            state.tokubetsu_pending_variant = None
            state.tokubetsu_pending_cost = None
            state.tokubetsu_stale_preview = True
        else:
            raise ValueError("training option changed")


def _interrupted_inventory_close(v: View) -> El | None:
    """A lesson/exam inventory is not a reward picker even when it includes 獲得ガイド."""
    from gk.agent import pile_scan

    labels = [_clean(e.text) for e in v.elements]
    has_card_title = bool(pile_scan.card_inventory_titles(v))
    has_item_title = bool(pile_scan.item_inventory_titles(v))
    has_zone = any(z in t for t in labels for z in pile_scan.ZONES)
    has_battle_detail = any(
        ocr_norm.strip_icon_glyphs(e.text, strip_p=False) == "枚数詳細" for e in v.all("button")
    )
    if (v.dialog or not (has_card_title or has_item_title)
            or not any(pile_scan.card_tab_count(t) is not None for t in labels)
            or "Pアイテム" not in labels
            or not (has_zone or has_item_title or has_battle_detail)):
        return None
    found = [e for e in v.all("button") if _clean(e.text) == "閉じる" and e.state != "dim"]
    return found[0] if len(found) == 1 else None


def _is_interrupted_exam_checkpoint(data_dir: Path, campaign_id: str) -> bool:
    """True only when `campaign_id` points to a stopped/failed midterm or final exam checkpoint."""
    if not campaign_id or Path(campaign_id).name != campaign_id:
        return False
    try:
        saved = json.loads((runs_dir(data_dir) / (campaign_id + ".json")).read_text())
    except (OSError, ValueError, TypeError):
        return False
    history = saved.get("history") or []
    spec = saved.get("last_battle_spec") or {}
    return bool(
        history
        and history[-1].get("screen") == "lesson_or_exam"
        and spec.get("kind") in ("midterm", "final")
    )


def _is_post_produce_memory_screen(v: View, report: Mapping[str, Any]) -> bool:
    """True when `v` is in the post-produce Memory pipeline (photo select / save confirm /
    MEMORY generate / generated detail / 再生成 comparison), excluding overwrite blocks."""
    from gk.agent import memory_finish

    rec_action = str((report.get("recommendation") or {}).get("action") or "")
    if rec_action == "stop_memory_overwrite":
        return False
    comp = re.sub(r"\s+", "", " ".join(_all_texts(v)))
    if "上書き" in comp:
        return False
    cues = tuple(str(c) for c in ((report.get("screen_info") or {}).get("cues") or ()))
    return bool(
        memory_finish.is_photo_select_screen(v)
        or memory_finish.is_photo_save_confirm(v)
        or memory_finish.is_memory_generate_screen(v)
        or memory_finish.is_generated_memory_detail(v)
        or memory_finish.has_reroll_comparison(v)
        or rec_action == "generate_memory"
        or any("メモリーにするフォト" in c for c in cues)
    )


async def _recover_post_produce_commu_to_home(
    r: Run,
    *,
    guard: produce_guard.ProduceGuard,
    state: ProduceState,
    data_dir: Path,
    step_idx: int,
    exc: Exception,
) -> dict[str, Any]:
    """Recover from an auto-launched post-produce commu (e.g. idol birthday) to verified plain Home.

    Invoked only when `memory_finish.run_auto_memory` already tapped `完了する` and `r.home()`
    failed with `no way home from ...`. Never taps on dangerous or spend/currency screens, and
    re-raises `exc` unless verified plain Home (no active `プロデュース中`) is reached.
    """
    from gk.agent.actions import Failed

    waits = 0
    for _ in range(8):
        v = await r.scene(what="post-produce return-to-Home screen", timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S)
        if v.is_home and not v.dialog:
            active_btn, plain_btn = _find_home_produce_controls(v)
            if active_btn is None and plain_btn is not None:
                await r.step(
                    f"step {step_idx}: recovered post-produce commu to Home ({plain_btn.text!r})"
                )
                return {
                    "memory_generated": True,
                    "summary": f"recovered post-produce commu to Home ({plain_btn.text!r})",
                }
            raise exc
        if guard.classify(v).dangerous or _has_spend_or_currency_terms(v):
            raise exc

        ctrl: El | None = None
        if v.dialog:
            ctrl = next(
                (
                    b
                    for b in v.dialog_buttons()
                    if _clean(b.text) in ("スキップ", "OK", "閉じる")
                ),
                None,
            )
        if ctrl is None:
            story_ctrls = [e for e in v.elements if _is_story_dialogue_control(e)]
            ctrl = next(
                (e for e in story_ctrls if _is_skip_control_text(e.text)),
                story_ctrls[0] if story_ctrls else None,
            )
        if ctrl is None:
            ctrl = _find_tap_to_next_el(v)
        if ctrl is None:
            ctrl = next(
                (
                    e
                    for e in v.all("button")
                    if e.state != "dim" and _clean(e.text) in ("閉じる", "次へ", "完了する")
                ),
                None,
            )
        if ctrl is not None:
            waits = 0
            await guarded_tap(
                r,
                guard,
                v,
                ctrl,
                f"skip post-produce commu ({v.name})",
                state=state,
                data_dir=data_dir,
            )
            continue

        joined = _clean(" ".join(_all_texts(v))).upper()
        is_commu_or_fade = (
            not v.elements
            or _is_loading_or_transition_scene(v)
            or any(tok in joined for tok in ("誕生", "バースデー", "BIRTHDAY"))
        )
        if is_commu_or_fade and waits < 3:
            waits += 1
            _align_poll_ts(r, v)
            await nap(r, 0.8)
            continue

        try:
            home_v = await r.home()
        except Failed:
            raise exc
        if home_v.is_home and not home_v.dialog:
            active_btn, plain_btn = _find_home_produce_controls(home_v)
            if active_btn is None and plain_btn is not None:
                await r.step(
                    f"step {step_idx}: recovered post-produce commu via home() ({plain_btn.text!r})"
                )
                return {
                    "memory_generated": True,
                    "summary": f"recovered post-produce commu to Home ({plain_btn.text!r})",
                }
        raise exc
    raise exc


_REROLL_CANCEL_LABELS: frozenset[str] = frozenset({
    "キャンセル",
    "Xキャンセル",
    "×キャンセル",
    "メキャンセル",
})


def _unconfirmed_reroll_offer(state: ProduceState) -> dict[str, Any] | None:
    """Return the trailing unconfirmed `reroll_offer` tap on `state.week`, or None."""
    for event in reversed(state.prior_history):
        if event.get("week") != state.week or event.get("dry_run"):
            return None
        rec = event.get("recommendation") or {}
        tap = event.get("planned_tap")
        if event.get("screen") == "card_pick" and rec.get("action") == "wait_reroll" and not tap:
            continue
        if event.get("screen") == "card_pick" and rec.get("action") == "select_card":
            continue
        if (
            event.get("screen") == "card_pick"
            and rec.get("action") == "reroll_offer"
            and isinstance(tap, Mapping)
            and _clean(str(tap.get("label") or "")) == "再抽選"
        ):
            return event
        return None
    return None


def _reroll_confirm_cancel_button(v: View, *, guard: ProduceGuard) -> El | None:
    """Return the sole active cancel button on a safe `reroll_confirm` modal, else None."""
    if guard.classify(v).dangerous:
        return None
    if any(e.kind == "dialog" and _clean(e.text) != "スキルカード再抽選確認" for e in v.elements):
        return None
    info = inspect_produce_screen(v, guard=guard)
    if info.kind != "card_pick" or "reroll_confirm" not in info.cues:
        return None
    if not any(_clean(e.text) == "スキルカード再抽選確認" for e in v.elements):
        return None
    controls = [
        e for e in v.elements
        if e.kind == "button"
        and e.state not in ("dim", "disabled")
        and _clean(e.text) in _REROLL_CANCEL_LABELS
    ]
    return controls[0] if len(controls) == 1 else None


async def _recover_reroll_confirm(
    r: Run,
    guard: ProduceGuard,
    data_dir: Path,
    state: ProduceState,
    first_view: View,
    *,
    dry_run: bool,
) -> View:
    """Cancel an interrupted `reroll_confirm` modal on resume without spending a reroll."""
    if _unconfirmed_reroll_offer(state) is None:
        raise ValueError("missing unconfirmed reroll request in prior history")
    if _reroll_confirm_cancel_button(first_view, guard=guard) is None:
        raise ValueError("unverified reroll confirm modal on entry")
    second = await r.scene(lambda v: v.ts > first_view.ts, "matching reroll confirm modal")
    cancel_btn = _reroll_confirm_cancel_button(second, guard=guard)
    if cancel_btn is None:
        raise ValueError("reroll confirm modal changed before cancel")
    if dry_run:
        return first_view
    await guarded_tap(
        r,
        guard,
        second,
        cancel_btn,
        "cancel interrupted reroll confirmation",
        dry_run=dry_run,
        allow_cancel=True,
        state=state,
        data_dir=data_dir,
    )
    _apply_post_tap_settle(r, SETTLE_MODERATE_S)
    returned = await r.scene(
        lambda v: (
            v.ts > second.ts
            and not guard.classify(v).dangerous
            and (info := inspect_produce_screen(v, guard=guard)).kind == "card_pick"
            and "reroll_confirm" not in info.cues
        ),
        "returned skill-card offers after cancelling reroll confirm",
    )
    if guard.classify(returned).dangerous:
        raise ValueError("unexpected danger after cancelling reroll confirm")
    returned_info = inspect_produce_screen(returned, guard=guard)
    if returned_info.kind != "card_pick" or "reroll_confirm" in returned_info.cues:
        raise ValueError("did not return to card_pick offers after cancelling reroll confirm")
    state.offer_rerolls_used = max(0, state.offer_rerolls_used - 1)
    state.offer_rerolls_page = 0
    await r.step("cancelled interrupted reroll confirm modal, returning to card offers")
    return returned


def _replay_consult_bookkeeping(state: ProduceState) -> None:
    """Replay same-week `相談` slot-bought and skipped-action state from prior checkpoints."""
    for row in state.prior_history:
        if not (row.get("planned_tap") and row.get("week") == state.week):
            continue
        rec = row.get("recommendation") or {}
        best = rec.get("best") or {}
        bkind = best.get("kind")
        if bkind == "confirm_exit":
            state.clear_consult_visit()
            continue
        if bkind == "confirm_exchange":
            state.mark_consult_slot_bought(best.get("slot"))
        action = rec.get("action")
        if action in ("cancel_upgrade", "cancel_delete"):
            kind = action.removeprefix("cancel_")
            if rec.get("missing_target") and rec.get("target"):
                state.mark_consult_target_unavailable(kind, str(rec["target"]))
            else:
                state.consult_skip_actions.add(kind)


def _is_consult_receipt_dismiss_tap(ev: Mapping[str, Any]) -> bool:
    """True when `ev` is a verified `相談` receipt dismissal (`popup_reward` / `dismiss_popup`)."""
    if ev.get("screen") != "popup_reward":
        return False
    rec = ev.get("recommendation") or {}
    if rec.get("action") != "dismiss_popup":
        return False
    planned = ev.get("planned_tap") or {}
    cues = rec.get("cues") or ()
    label = str(planned.get("label") or "")
    reason = str(planned.get("reason") or "")
    return bool(
        (
            rec.get("receipt_only")
            and (
                rec.get("acquired_card")
                or rec.get("acquired_drink")
                or rec.get("drink")
                or "相談" in reason
            )
        )
        or any(c in ("を削除しました", "を強化しました") for c in cues)
        or "を削除しました" in label
        or "を強化しました" in label
        or "acknowledge confirmed 相談" in reason
        or (bool(rec.get("drink")) and "相談" in reason)
    )


def _is_settled_consult_tap(ev: Mapping[str, Any]) -> bool:
    """True when `ev` is a verified same-week `相談` tap that settles cleanly on the idle shop hub."""
    if _is_consult_receipt_dismiss_tap(ev):
        return True
    screen = ev.get("screen")
    rec = ev.get("recommendation") or {}
    best = rec.get("best") or {}
    action = rec.get("action")
    bkind = best.get("kind")
    if screen == "upgrade_pick" and action in ("cancel_upgrade", "confirm_upgrade"):
        return True
    if screen == "delete_pick" and action == "cancel_delete":
        return True
    if screen == "setup_modal" and action == "confirm_delete_payment":
        return True
    if screen == "consult" and bkind in ("confirm_exchange", "cancel_exchange", "cancel_exit_confirm"):
        return True
    return False


def _verify_mid_consult_hub_resume(
    first_view: View,
    later_view: View,
    state: ProduceState,
    *,
    guard: ProduceGuard,
) -> None:
    """Verify a mid-`相談` parked hub resume against exact checkpoint balance, stamina, costs, and history."""
    parsed_hubs: list[ConsultScreen] = []
    expected_up = produce_master.consult_cost("upgrade", count=state.consult_upgrade_count)
    expected_del = produce_master.consult_cost("delete", count=state.consult_delete_count)
    for v in (first_view, later_view):
        info = inspect_produce_screen(v, guard=guard)
        if info.kind != "consult" or info.danger.dangerous or not info.danger.in_consult_shop or v.dialog:
            raise ValueError("observed screen is not a safe idle 相談 hub")
        cs = parse_consult_screen(
            v,
            upgrade_count=state.consult_upgrade_count,
            delete_count=state.consult_delete_count,
        )
        if (
            cs.is_tokubetsu_shido
            or cs.is_custom_picker
            or cs.is_exchange_confirm
            or cs.is_customize_confirm
            or cs.is_exit_confirm
            or cs.selected_name is not None
            or cs.confirm_el is None
            or cs.confirm_el.state != "dim"
            or cs.exit_el is None
        ):
            raise ValueError("shop state is not an idle 相談 hub")
        if cs.p_points is None or cs.p_points != state.p_points:
            raise ValueError("observed P-points disagree with checkpoint")
        ws = parse_week_status(v)
        if ws.p_points is not None and ws.p_points != state.p_points:
            raise ValueError("observed HUD P-points disagree with checkpoint")
        if state.stamina is not None and state.max_stamina is not None:
            if ws.stamina != state.stamina or ws.max_stamina != state.max_stamina:
                raise ValueError("observed stamina disagrees with checkpoint")
        if cs.upgrade_cost is not None and cs.upgrade_cost != expected_up:
            raise ValueError("observed upgrade cost disagrees with checkpoint")
        if cs.delete_cost is not None and cs.delete_cost != expected_del:
            raise ValueError("observed delete cost disagrees with checkpoint")
        held = extract_bottom_bar_drinks(v)
        if held and held != state.drinks:
            raise ValueError("observed drinks disagree with checkpoint")
        parsed_hubs.append(cs)
    if (
        parsed_hubs[0].upgrade_cost != parsed_hubs[1].upgrade_cost
        or parsed_hubs[0].delete_cost != parsed_hubs[1].delete_cost
    ):
        raise ValueError("shop costs changed between observations")

    if not state.prior_history:
        raise ValueError("last tap was not entering 相談")
    last_ev = state.prior_history[-1]
    if last_ev.get("week") != state.week:
        raise ValueError("last event week disagrees with checkpoint")

    in_consult = False
    week_taps: list[tuple[int, Mapping[str, Any]]] = []
    for idx, ev in enumerate(state.prior_history):
        if ev.get("week") != state.week:
            continue
        if ev.get("resume_shop"):
            in_consult = True
        if not ev.get("planned_tap"):
            continue
        week_taps.append((idx, ev))
        rec = ev.get("recommendation") or {}
        best = rec.get("best") or {}
        if (
            ev.get("screen") == "week_schedule"
            and rec.get("kind") == "confirm_selected"
            and (ev.get("planned_tap") or {}).get("label") == "相談"
        ):
            in_consult = True
        elif best.get("kind") == "confirm_exit" or ev.get("screen") == "week_schedule":
            in_consult = False

    if not week_taps or not in_consult:
        raise ValueError("last tap was not entering 相談")
    last_tap_idx, last_tap = week_taps[-1]
    if not _is_settled_consult_tap(last_tap):
        raise ValueError("last tap was not entering 相談")

    for ev in state.prior_history[last_tap_idx + 1 :]:
        if (
            ev.get("week") != state.week
            or ev.get("planned_tap")
            or ev.get("screen") not in ("consult", "popup_reward", "unknown")
        ):
            raise ValueError("unexpected screen after last 相談 action")
    if last_ev.get("screen") == "consult":
        if last_ev.get("p_points") is not None and last_ev.get("p_points") != state.p_points:
            raise ValueError("last consult event P-points disagree with checkpoint")
        if (
            last_ev.get("stamina") is not None
            and state.stamina is not None
            and last_ev.get("stamina") != state.stamina
        ):
            raise ValueError("last consult event stamina disagrees with checkpoint")


def _verify_mid_consult_drink_reveal_resume(
    first_view: View,
    later_view: View,
    state: ProduceState,
    *,
    guard: ProduceGuard,
) -> str | None:
    """Verify a parked bonus P-drink reveal overlay over dimmed `相談` against checkpoint state and history."""
    names: list[str] = []
    for v in (first_view, later_view):
        info = inspect_produce_screen(v, guard=guard)
        if info.kind != "consult" or info.danger.dangerous or not info.danger.in_consult_shop or v.dialog:
            return None
        reveal = _standalone_drink_reveal(v, allow_dim_consult=True)
        if reveal is None:
            return None
        cs = parse_consult_screen(
            v,
            upgrade_count=state.consult_upgrade_count,
            delete_count=state.consult_delete_count,
        )
        if (
            cs.is_tokubetsu_shido
            or cs.is_custom_picker
            or cs.is_exchange_confirm
            or cs.is_customize_confirm
            or cs.is_exit_confirm
        ):
            return None
        if cs.p_points is None or cs.p_points != state.p_points:
            return None
        ws = parse_week_status(v)
        if ws.p_points is not None and ws.p_points != state.p_points:
            return None
        if state.stamina is not None and state.max_stamina is not None:
            if ws.stamina != state.stamina or ws.max_stamina != state.max_stamina:
                return None
        names.append(reveal[1])
    if names[0] != names[1]:
        return None
    if not state.prior_history:
        return None
    last_ev = state.prior_history[-1]
    if last_ev.get("week") != state.week:
        return None
    in_consult = False
    week_taps: list[tuple[int, Mapping[str, Any]]] = []
    for idx, ev in enumerate(state.prior_history):
        if ev.get("week") != state.week:
            continue
        if ev.get("resume_shop"):
            in_consult = True
        if not ev.get("planned_tap"):
            continue
        week_taps.append((idx, ev))
        rec = ev.get("recommendation") or {}
        best = rec.get("best") or {}
        if (
            ev.get("screen") == "week_schedule"
            and rec.get("kind") == "confirm_selected"
            and (ev.get("planned_tap") or {}).get("label") == "相談"
        ):
            in_consult = True
        elif best.get("kind") == "confirm_exit" or ev.get("screen") == "week_schedule":
            in_consult = False
    if not week_taps or not in_consult:
        return None
    last_tap_idx, last_tap = week_taps[-1]
    if not _is_settled_consult_tap(last_tap):
        return None
    for ev in state.prior_history[last_tap_idx + 1 :]:
        if (
            ev.get("week") != state.week
            or ev.get("planned_tap")
            or ev.get("screen") not in ("consult", "popup_reward", "unknown")
        ):
            return None
    if last_ev.get("screen") == "consult":
        if last_ev.get("p_points") is not None and last_ev.get("p_points") != state.p_points:
            return None
        if (
            last_ev.get("stamina") is not None
            and state.stamina is not None
            and last_ev.get("stamina") != state.stamina
        ):
            return None
    return names[0]


async def _recover_paid_upgrade_pick(
    r: Run,
    guard: ProduceGuard,
    state: ProduceState,
    first_view: View,
) -> View | None:
    """Restore an interrupted paid `相談` `upgrade_pick` only from verified prior history and two matching frames."""
    from gk.agent import upgrade_receipt
    from gk.agent.actions import Failed

    first_info = inspect_produce_screen(first_view, guard=guard)
    first_up = parse_upgrade_pick(first_view)
    week_taps = [
        e for e in state.prior_history
        if e.get("planned_tap") and e.get("week") == state.week
    ]
    last_tap = week_taps[-1] if week_taps else None
    last_rec = (last_tap.get("recommendation") or {}) if last_tap else {}
    entered_from_consult_upgrade = bool(
        last_tap
        and (
            (last_tap.get("screen") == "consult"
             and (last_rec.get("best") or {}).get("kind") == "upgrade")
            or (last_tap.get("screen") == "upgrade_pick"
                and last_rec.get("action") in ("select_upgrade", "preview_upgrade"))
        )
    )
    is_paid = bool(
        upgrade_receipt.debit_prompt(first_view)
        or upgrade_receipt._preview_prices(first_view, first_up.confirm_el)
        or first_info.danger.in_consult_shop
        or entered_from_consult_upgrade
    )
    if not is_paid:
        return None

    expected_price = produce_master.consult_cost("upgrade", count=state.consult_upgrade_count)

    def _valid_consult_event(ev: Mapping[str, Any]) -> tuple[dict[str, Any], str, int] | None:
        if ev.get("screen") != "consult" or ev.get("p_points") != state.p_points:
            return None
        best = (ev.get("recommendation") or {}).get("best") or {}
        target = best.get("target")
        price = best.get("price")
        if (best.get("kind") != "upgrade"
                or not isinstance(target, str)
                or target not in state.deck
                or not isinstance(price, int) or isinstance(price, bool)
                or price != expected_price
                or price > state.p_points):
            return None
        return dict(best), target, price

    def _is_upgrade_step(ev: Mapping[str, Any], action: str, c_target: str, c_price: int) -> bool:
        return (
            ev.get("screen") == "upgrade_pick"
            and ev.get("p_points") == state.p_points
            and ev.get("recommendation") == {
                "action": action,
                "upgrade": c_target,
                "price": c_price,
            }
        )

    phase: str | None = None
    consult_best: dict[str, Any] | None = None
    target = ""
    price = 0
    spurious_payment_cancel = False
    if upgrade_receipt.debit_prompt(first_view):
        if len(week_taps) >= 3 and (parsed_consult := _valid_consult_event(week_taps[-3])) is not None:
            c_best, c_target, c_price = parsed_consult
            if (_is_upgrade_step(week_taps[-2], "select_upgrade", c_target, c_price)
                    and _is_upgrade_step(week_taps[-1], "preview_upgrade", c_target, c_price)):
                phase, consult_best, target, price = "payment", c_best, c_target, c_price
        if phase != "payment":
            raise ValueError("interrupted payment prompt")
    if (phase is None and not upgrade_receipt.debit_prompt(first_view)
            and len(week_taps) >= 4 and (parsed_consult := _valid_consult_event(week_taps[-4])) is not None):
        c_best, c_target, c_price = parsed_consult
        last_cancel_rec = week_taps[-1].get("recommendation") or {}
        if (_is_upgrade_step(week_taps[-3], "select_upgrade", c_target, c_price)
                and _is_upgrade_step(week_taps[-2], "preview_upgrade", c_target, c_price)
                and week_taps[-1].get("screen") == "upgrade_pick"
                and week_taps[-1].get("p_points") == state.p_points
                and last_cancel_rec.get("action") == "cancel_upgrade"
                and last_cancel_rec.get("target") == c_target
                and last_cancel_rec.get("payment_layer") is False
                and not last_cancel_rec.get("missing_target")):
            phase, consult_best, target, price = "preview", c_best, c_target, c_price
            spurious_payment_cancel = True
    if phase is None and len(week_taps) >= 2 and (parsed_consult := _valid_consult_event(week_taps[-2])) is not None:
        c_best, c_target, c_price = parsed_consult
        if _is_upgrade_step(week_taps[-1], "select_upgrade", c_target, c_price):
            phase, consult_best, target, price = "preview", c_best, c_target, c_price
    if phase is None and len(week_taps) >= 1 and (parsed_consult := _valid_consult_event(week_taps[-1])) is not None:
        c_best, c_target, c_price = parsed_consult
        phase, consult_best, target, price = "tile", c_best, c_target, c_price
    if phase is None or consult_best is None:
        raise ValueError("missing matching prior consult upgrade authorization")

    try:
        later = await r.scene(lambda v: v.ts > first_view.ts, "second paid upgrade_pick observation")
    except (Failed, TimeoutError, StopAsyncIteration) as exc:
        raise ValueError(f"missing second observation ({exc})") from exc
    if not 0 < later.ts - first_view.ts <= 30:
        raise ValueError("stale or expired second upgrade_pick observation")

    for v in (first_view, later):
        info = inspect_produce_screen(v, guard=guard)
        up = parse_upgrade_pick(v)
        if phase == "payment":
            status, _btn = upgrade_receipt.verified_payment_button(v, state, target, price)
            if info.kind != "upgrade_pick" or info.danger.dangerous or v.dialog or status != "ok":
                raise ValueError("unverified paid upgrade payment modal")
            continue
        if (info.kind != "upgrade_pick"
                or info.danger.dangerous
                or v.dialog
                or upgrade_receipt.debit_prompt(v)
                or up.is_confirm_modal
                or upgrade_receipt._preview_prices(v, up.confirm_el) != [price]):
            raise ValueError("inconsistent paid upgrade_pick observation")
        if phase == "preview":
            if (not up.confirm_enabled
                    or up.confirm_el is None
                    or norm(up.confirm_el.text) != "強化"
                    or resolve.rules_canonical("card", up.selected_name or "") != target
                    or not any(resolve.rules_canonical("card", e.text) == target for e in v.all("text"))):
                raise ValueError("unverified paid upgrade_pick preview")
        elif up.confirm_enabled:
            raise ValueError("unexpected selection on tile-phase paid upgrade_pick")

    _replay_consult_bookkeeping(state)
    if spurious_payment_cancel:
        state.consult_skip_actions.discard("upgrade")
    state.consult_upgrade_request = dict(
        consult_best,
        ts=first_view.ts,
        phase=phase,
        price_waits=0,
        missing_waits=0,
    )
    return later


async def _recover_paid_delete_pick(
    r: Run,
    guard: ProduceGuard,
    state: ProduceState,
    first_view: View,
) -> View:
    """Restore an interrupted paid `相談` `delete_pick` only from verified prior history and two matching frames."""
    from gk.agent import upgrade_receipt
    from gk.agent.actions import Failed

    if any("スキルカードを削除しますか" in _clean(e.text) for e in first_view.elements):
        raise ValueError("interrupted payment prompt")

    expected_price = produce_master.consult_cost("delete", count=state.consult_delete_count)
    week_taps = [
        e for e in state.prior_history
        if e.get("planned_tap") and e.get("week") == state.week
    ]

    def _valid_consult_event(ev: Mapping[str, Any]) -> tuple[dict[str, Any], str, int] | None:
        if ev.get("screen") != "consult" or ev.get("p_points") != state.p_points:
            return None
        best = (ev.get("recommendation") or {}).get("best") or {}
        target = best.get("target")
        price = best.get("price")
        if (best.get("kind") != "delete"
                or not isinstance(target, str)
                or target not in state.deck
                or not isinstance(price, int) or isinstance(price, bool)
                or price != expected_price
                or price > state.p_points):
            return None
        return dict(best), target, price

    phase: str | None = None
    consult_best: dict[str, Any] | None = None
    target = ""
    price = 0
    if len(week_taps) >= 2 and (parsed_consult := _valid_consult_event(week_taps[-2])) is not None:
        c_best, c_target, c_price = parsed_consult
        last_rec = week_taps[-1].get("recommendation") or {}
        if (week_taps[-1].get("screen") == "delete_pick"
                and week_taps[-1].get("p_points") == state.p_points
                and last_rec.get("action") == "select_delete"
                and last_rec.get("delete") == c_target
                and last_rec.get("price") == c_price):
            phase, consult_best, target, price = "preview", c_best, c_target, c_price
    if phase is None and len(week_taps) >= 1 and (parsed_consult := _valid_consult_event(week_taps[-1])) is not None:
        c_best, c_target, c_price = parsed_consult
        phase, consult_best, target, price = "tile", c_best, c_target, c_price
    if phase is None or consult_best is None:
        raise ValueError("missing matching prior consult delete authorization")

    try:
        later = await r.scene(lambda v: v.ts > first_view.ts, "second paid delete_pick observation")
    except (Failed, TimeoutError, StopAsyncIteration) as exc:
        raise ValueError(f"missing second observation ({exc})") from exc
    if not 0 < later.ts - first_view.ts <= 30:
        raise ValueError("stale or expired second delete_pick observation")

    for v in (first_view, later):
        info = inspect_produce_screen(v, guard=guard)
        dp = parse_delete_pick(v)
        if (info.kind != "delete_pick"
                or info.danger.dangerous
                or v.dialog
                or any("スキルカードを削除しますか" in _clean(e.text) for e in v.elements)
                or dp.is_confirm_modal
                or upgrade_receipt._preview_prices(v, dp.confirm_el) != [price]):
            raise ValueError("inconsistent paid delete_pick observation")
        if phase == "preview":
            if (not dp.confirm_enabled
                    or dp.confirm_el is None
                    or norm(dp.confirm_el.text) not in ("削除", "削除する")
                    or resolve.card_key(dp.selected_name or "") != resolve.card_key(target)
                    or not any(resolve.card_key(e.text) == resolve.card_key(target) for e in v.all("text"))):
                raise ValueError("unverified paid delete_pick preview")
        elif dp.confirm_enabled:
            raise ValueError("unexpected selection on tile-phase paid delete_pick")

    _replay_consult_bookkeeping(state)
    state.consult_delete_request = dict(consult_best)
    if phase == "preview":
        state.pending_delete = (target, "preview", first_view.ts)
    return later


def _match_paid_delete_payment_history(
    state: ProduceState,
    *,
    data_dir: Path | None = None,
) -> tuple[dict[str, Any], str, int, dict[str, Any] | None, int | None] | None:
    """Verify prior tap chain `consult(delete)` -> `delete_pick(select_delete)` -> `delete_pick(confirm_delete)`
    (and optionally a trailing unreceipted `setup_modal(confirm_delete_payment)` backed by sealed checkpoint)."""
    week_taps = [
        (idx, e)
        for idx, e in enumerate(state.prior_history)
        if e.get("planned_tap") and e.get("week") == state.week
    ]
    if len(week_taps) < 3:
        return None

    rollback_snap: dict[str, Any] | None = None
    rollback_idx: int | None = None
    last_idx, last_ev = week_taps[-1]
    last_rec = last_ev.get("recommendation") or {}
    if (
        len(week_taps) >= 4
        and last_ev.get("screen") == "setup_modal"
        and last_rec.get("action") == "confirm_delete_payment"
        and last_rec.get("modal") == "スキルカード削除確認"
    ):
        if any(e.get("planned_tap") for e in state.prior_history[last_idx + 1:]):
            return None
        if any(e.get("planned_tap") for e in state.history):
            return None
        card = last_rec.get("delete")
        cost = last_rec.get("delete_cost")
        resolved_dir = data_dir or state.run_data_dir
        if (
            resolved_dir is None
            or not isinstance(card, str)
            or not card
            or type(cost) is not int
            or cost <= 0
            or last_ev.get("p_points") != state.p_points + cost
        ):
            return None
        snap = _verify_unreceipted_consult_delete_checkpoint(resolved_dir, state, last_ev, card, cost)
        if snap is None:
            return None
        consult_ev, select_ev, confirm_ev = (ev for _, ev in week_taps[-4:-1])
        expected_p_points = int(snap["p_points"])
        expected_delete_count = int(snap["consult_delete_count"])
        expected_deck = list(snap["deck"])
        rollback_snap = snap
        rollback_idx = last_idx
    else:
        consult_ev, select_ev, confirm_ev = (ev for _, ev in week_taps[-3:])
        expected_p_points = state.p_points
        expected_delete_count = state.consult_delete_count
        expected_deck = state.deck

    expected_price = produce_master.consult_cost("delete", count=expected_delete_count)
    if (
        consult_ev.get("screen") != "consult"
        or consult_ev.get("p_points") != expected_p_points
        or select_ev.get("screen") != "delete_pick"
        or select_ev.get("p_points") != expected_p_points
        or confirm_ev.get("screen") != "delete_pick"
        or confirm_ev.get("p_points") != expected_p_points
    ):
        return None
    best = (consult_ev.get("recommendation") or {}).get("best") or {}
    target = best.get("target")
    price = best.get("price")
    if (
        best.get("kind") != "delete"
        or not isinstance(target, str)
        or not (
            target in expected_deck
            or any(resolve.card_key(c) == resolve.card_key(target) for c in expected_deck)
        )
        or type(price) is not int
        or price != expected_price
        or price > expected_p_points
    ):
        return None
    if rollback_snap is not None and (
        last_rec.get("delete") != target or last_rec.get("delete_cost") != price
    ):
        return None
    select_rec = select_ev.get("recommendation") or {}
    confirm_rec = confirm_ev.get("recommendation") or {}
    if (
        select_rec.get("action") != "select_delete"
        or select_rec.get("delete") != target
        or select_rec.get("price") not in (None, price)
        or confirm_rec.get("action") != "confirm_delete"
        or confirm_rec.get("delete") != target
    ):
        return None
    return dict(best), target, price, rollback_snap, rollback_idx


def _probe_paid_delete_payment_view(
    view: View,
    guard: ProduceGuard,
    state: ProduceState,
    consult_best: Mapping[str, Any],
    target: str,
    price: int,
    *,
    rollback_snap: Mapping[str, Any] | None = None,
) -> El | None:
    if inspect_produce_screen(view, guard=guard).danger.dangerous:
        return None
    controls = [e for e in view.all("button") if _clean(e.text) == "削除" and e.state == "primary"]
    if len(controls) != 1:
        return None
    prev_request = state.consult_delete_request
    prev_p_points = state.p_points
    prev_delete_count = state.consult_delete_count
    prev_deck = state.deck
    try:
        if rollback_snap is not None:
            state.p_points = int(rollback_snap["p_points"])
            state.consult_delete_count = int(rollback_snap["consult_delete_count"])
            state.deck = list(rollback_snap["deck"])
        state.consult_delete_request = dict(consult_best)
        if _verified_delete_receipt(view, target, state, "削除") != price:
            return None
        return controls[0]
    finally:
        state.consult_delete_request = prev_request
        state.p_points = prev_p_points
        state.consult_delete_count = prev_delete_count
        state.deck = prev_deck


async def _recover_paid_delete_payment(
    r: Run,
    guard: ProduceGuard,
    state: ProduceState,
    first_view: View,
    *,
    data_dir: Path | None = None,
) -> View | None:
    """Restore a parked paid `スキルカード削除` confirmation modal when prior history and two frames verify it.

    Returns `None` (without consuming a second scene or mutating `state`) if prior history or `first_view`
    does not verify as a paid deletion receipt, allowing callers to fall back to `shop_cancel.recover`.
    Raises `ValueError` if `first_view` verified but the second observation fails or disagrees.
    """
    from gk.agent.actions import Failed

    matched = _match_paid_delete_payment_history(state, data_dir=data_dir)
    if matched is None:
        return None
    consult_best, target, price, rollback_snap, rollback_idx = matched
    first_btn = _probe_paid_delete_payment_view(
        first_view, guard, state, consult_best, target, price, rollback_snap=rollback_snap,
    )
    if first_btn is None:
        return None

    try:
        later = await r.scene(lambda v: v.ts > first_view.ts, "second paid delete payment observation")
    except (Failed, TimeoutError, StopAsyncIteration) as exc:
        raise ValueError(f"missing second observation ({exc})") from exc
    if not 0 < later.ts - first_view.ts <= 30:
        raise ValueError("stale or expired second delete payment observation")
    later_btn = _probe_paid_delete_payment_view(
        later, guard, state, consult_best, target, price, rollback_snap=rollback_snap,
    )
    if later_btn is None:
        raise ValueError("inconsistent paid delete payment observation")
    if any(
        abs(first_btn.centre[i] - later_btn.centre[i]) > later_btn.box[i + 2] / 10
        for i in (0, 1)
    ):
        raise ValueError("paid delete payment button moved between observations")

    if rollback_snap is not None and rollback_idx is not None:
        state.p_points = int(rollback_snap["p_points"])
        state.consult_delete_count = int(rollback_snap["consult_delete_count"])
        state.deck = list(rollback_snap["deck"])
        state.prior_history = state.prior_history[:rollback_idx]
    _replay_consult_bookkeeping(state)
    state.consult_delete_request = dict(consult_best)
    state.pending_delete = (target, "modal", first_view.ts)
    return later


def _retry_review_step_message(review: Mapping[str, Any]) -> str:
    payment_display = (review.get("payment") or {}).get("display") or "no free retry"
    return f"final retry · {review['summary']} · {payment_display}"


# A full campaign includes many animation-only observations and can exceed
# 200 steps before the midterm. Explicit shorter limits still take precedence.
DEFAULT_PRODUCE_STEPS = 3000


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
    max_steps = max(1, int(r.args.get("max_steps") or DEFAULT_PRODUCE_STEPS))
    deals = max(4, int(r.args.get("deals", "16") or "16"))
    think = max(0.25, float(r.args.get("think", "1") or "1"))
    plan = str(r.args.get("plan", "") or "").strip()
    loadout_arg = str(r.args.get("loadout", "auto") or "auto").strip()
    raw_memory_mode = str(r.args.get("memory", "reroll") or "reroll").strip().lower()
    memory_mode = raw_memory_mode if raw_memory_mode in ("reroll", "finish", "pause") else "reroll"
    raw_target_preset = r.args.get("target_preset", 20)
    if raw_target_preset in (None, "", "none", "None", "0", 0):
        target_preset: int | None = None
    else:
        target_preset = int(raw_target_preset)

    data_dir = _data_dir_for(r)
    campaign_id = str(r.args.get("resume_campaign", "") or "").strip()
    lesson_id = str(r.args.get("resume_lesson", "") or "").strip()
    shop_id = str(r.args.get("resume_shop", "") or "").strip()
    exam_id = str(r.args.get("resume_exam", "") or "").strip()
    resume_id = lesson_id or shop_id or exam_id
    if not idol and not campaign_id and not resume_id:
        loadout_raw = _load_loadout_data(loadout_arg, data_dir)
        if loadout_raw:
            info = exact_idol(str(loadout_raw.get("idol") or "").strip())
            if info is not None and (not plan or plan == info.plan):
                idol = info.full_name
                if not plan:
                    plan = info.plan

    guard = ProduceGuard()
    state = ProduceState(
        run_id=make_run_id(scenario, idol, difficulty),
        scenario=scenario,
        difficulty=difficulty,
        idol=idol,
        plan=plan,
        dry_run=dry_run,
        target_preset=target_preset,
    )
    state.run_data_dir = data_dir
    state.run_id = campaign_state.fresh_id(data_dir, state.run_id)
    from gk.agent import supervised
    supervised_live = supervised.enabled() and not dry_run
    if supervised_live:
        try:
            supervised.validate(data_dir, r.args)
        except (ValueError, OSError) as exc:
            return f"stopped safely: supervised preflight ({exc})"
    if getattr(getattr(r, "proc", None), "id", None) == "produce-play" and hasattr(r, "produce_evidence"):
        from gk.agent.produce_evidence import Recorder
        r.produce_evidence = Recorder.start(data_dir, state)
    recorder = getattr(r, "produce_evidence", None)
    if supervised_live and (not recorder or not recorder.full or recorder.dropped):
        return "stopped safely: high-coverage recording unavailable"
    if recorder and recorder.full:
        recorder.settings(deals, think, produce_pick.DEFAULT_SEED0, loadout_arg,
                          dict(campaign=campaign_id, lesson=lesson_id, shop=shop_id, exam=exam_id))
    if campaign_id and resume_id:
        return "stopped safely: specify only one resume source"
    shop_evidence = None
    if exam_id:
        if lesson_id or shop_id or not exact_idol(state.idol):
            return "stopped safely: specify just the interrupted exam and exact idol card"
        from gk.agent import exam_resume

        try:
            first_view = await exam_resume.verify(r, data_dir, state, guard, exam_id)
        except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
            return f"stopped safely: exam verification failed ({exc})"
        if dry_run:
            return "dry_run: matching interrupted exam checkpoint, schedule not opened"
    elif shop_id:
        from gk.agent import shop_resume

        if lesson_id or not exact_idol(state.idol):
            return "stopped safely: a shop receipt requires one exact idol card and no lesson request"
        try:
            first = await r.scene(lambda v: v.ts >= state.started_at, what="new shop observation")
            _align_poll_ts(r, first)
            first_view = await r.scene(lambda v: v.ts > first.ts, what="second independent shop observation")
            shop_evidence = shop_resume.validate_resume(data_dir, state, shop_id, (first, first_view))
            campaign_state.attach_shop(data_dir, state, shop_evidence["sources"])
        except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
            return f"stopped safely: shop verification failed ({exc})"
    elif lesson_id:
        from gk.agent import exam_resume

        first_view = await r.scene(what="verify interrupted lesson", timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S)
        if _interrupted_inventory_close(first_view):
            if not _resume_stopped_lesson(data_dir, state, lesson_id) or not state.campaign_origin:
                return "stopped safely: no matching interrupted campaign for the inventory"
            later = await r.scene(lambda v: v.ts > first_view.ts, what="verify open lesson inventory")
            close = _interrupted_inventory_close(later)
            if not close or later.ts <= first_view.ts:
                return "stopped safely: inventory changed"
            await guarded_tap(r, guard, later, close, "close verified interrupted lesson inventory",
                              dry_run=dry_run, state=state, data_dir=data_dir)
            if dry_run:
                return "dry_run: verified open lesson inventory"
            first_view = await r.scene(lambda v: inspect_produce_screen(v, guard=guard).kind == "lesson_or_exam",
                                       what="underlying lesson after inventory",
                                       timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S)
        elif exam_resume.is_open_drink_modal(first_view):
            if not _resume_stopped_lesson(data_dir, state, lesson_id) or not state.campaign_origin:
                return "stopped safely: no matching interrupted campaign for the P-drink modal"
            saved_lesson = json.loads((runs_dir(data_dir) / (lesson_id + ".json")).read_text())
            try:
                dry_target = await exam_resume.cancel_interrupted_drink(
                    r,
                    data_dir,
                    state,
                    guard,
                    lesson_id,
                    saved_lesson,
                    first_view,
                    hud_ready=lambda v: (
                        inspect_produce_screen(v, guard=guard).kind == "lesson_or_exam"
                        and bool(_parse_battle_mode(v, state)[0])
                    ),
                    require_evidence=False,
                )
            except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                return f"stopped safely: interrupted lesson P-drink verification failed ({exc})"
            if dry_target is not None:
                verified_view, close_btn = dry_target
                await guarded_tap(
                    r, guard, verified_view, close_btn,
                    "cancel interrupted lesson P-drink modal",
                    dry_run=True, state=state, data_dir=data_dir, allow_cancel=True,
                )
                return "dry_run: verified open lesson P-drink modal"
            first_view = await r.scene(
                lambda v: (
                    v.ts > first_view.ts
                    and not exam_resume.is_open_drink_modal(v)
                    and inspect_produce_screen(v, guard=guard).kind == "lesson_or_exam"
                    and bool(_parse_battle_mode(v, state)[0])
                ),
                what="underlying lesson after P-drink cancel",
                timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S,
            )
        first_info = inspect_produce_screen(first_view, guard=guard)
        reward = first_view if first_info.kind == "popup_reward" and "stat_gain" in first_info.cues else None
        if reward is None and (first_info.kind != "lesson_or_exam" or not _parse_battle_mode(first_view, state)[0]):
            return "stopped safely: cannot resume a lesson without a live lesson HUD"
        if not _resume_stopped_lesson(data_dir, state, resume_id, reward=reward):
            return "stopped safely: expected the latest stopped lesson for this idol and plan"
    elif campaign_id or not dry_run:
        # Check an interrupted shop before writing a segment. A failed preflight must never
        # supersede the real checkpoint or turn into a new Week 1.
        first_view = await r.scene(what="verify entry screen", timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S)
        if supervised_live and not campaign_id:
            from gk.agent import day_reset
            if supervised.challenge_explanation(first_view):
                try:
                    first_view = await supervised.leave_explanation(r, first_view, state, guard)
                except ValueError as exc:
                    return f"stopped safely: {exc}"
            if day_reset.is_title(first_view) or (day_reset.step(first_view) or (None,))[0] == "login":
                try:
                    first_view = await supervised.from_title(r, first_view, state, guard)
                except ValueError as exc:
                    return f"stopped safely: {exc}"
        if not campaign_id and not dry_run:
            from gk.agent import day_reset
            if day_reset.interruption(first_view) or (day_reset.step(first_view) or (None,))[0] == "login":
                try:
                    first_view = await day_reset.recover(r, data_dir, state, guard, None, first_view)
                except (KeyError, TypeError, ValueError, OSError) as exc:
                    return f"stopped safely: return-to-title recovery ({exc})"
        opening = inspect_produce_screen(first_view, guard=guard).kind
        has_records = any(runs_dir(data_dir).glob("*.json"))
        if _campaign_reopen(first_view):
            opening = "reopen"
        # The registered action always supplies the idol parameter, even when
        # blank (auto setup). Legacy standalone replays may omit it entirely.
        verify_entry = has_records or "idol" in r.args or opening == "reopen"
        from gk.agent import training_debit
        from gk.agent import day_reset
        if campaign_id and supervised_live and (supervised.final_setup(first_view)
                                                or supervised.rental_notice(first_view)):
            try:
                supervised.restore_setup(data_dir, state, campaign_id, first_view)
                opening = "recovered_setup"
            except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
                return f"stopped safely: unmatched pending setup ({exc})"
        elif campaign_id and day_reset.completed(first_view):
            try:
                day_reset.restore_completed(data_dir,state,campaign_id)
                opening="recovered_shop"
            except (ValueError,KeyError,TypeError) as exc:
                return f"stopped safely: incomplete result receipt ({exc})"
        elif campaign_id and day_reset.can_resume_entry(data_dir, campaign_id, first_view):
            try:
                first_view=await day_reset.recover(r,data_dir,state,guard,campaign_id,first_view)
                opening="recovered_shop"
                if inspect_produce_screen(first_view, guard=guard).kind == "consult" and not parse_consult_screen(first_view).is_tokubetsu_shido:
                    if not _reconcile_unreceipted_consult_delete_after_reopen(data_dir, state, first_view):
                        _replay_consult_bookkeeping(state)
            except (KeyError,TypeError,ValueError,OSError) as exc:
                return f"stopped safely: linked reset recovery ({exc})"
        elif campaign_id and any(_clean(e.text)=="再挑戦確認" for e in first_view.elements):
            from gk.agent import review_resume
            try:
                campaign_state.restore(data_dir,state,expected_id=campaign_id)
                if final_retry.failed_exit_free_modal(first_view) is not None and final_retry.retries_used(data_dir, state) == 0:
                    first_view = await review_resume.recover_failed_exit(r, data_dir, state, campaign_id, first_view, guard)
                else:
                    first_view=await review_resume.confirm_free(r,data_dir,state,campaign_id,first_view,guard)
                opening="recovered_shop"
            except (KeyError,ValueError,TypeError,OSError) as exc:
                return f"stopped safely: unverified retry continuation ({exc})"
        elif (
            campaign_id
            and _interrupted_inventory_close(first_view) is not None
            and _is_interrupted_exam_checkpoint(data_dir, campaign_id)
        ):
            from gk.agent import exam_resume
            try:
                first_view = await exam_resume.verify(
                    r, data_dir, state, guard, campaign_id, initial=first_view,
                )
                exam_id = campaign_id
                opening = "recovered_shop"
            except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
                return f"stopped safely: interrupted exam inventory verification failed ({exc})"
            if dry_run:
                return "dry_run: matching interrupted exam checkpoint, schedule not opened"
        elif campaign_id and training_debit.success(first_view):
            try:
                campaign_state.restore(data_dir, state, expected_id=campaign_id)
                later = await r.scene(lambda v: v.ts > first_view.ts, "second training completion observation")
                if not all(training_debit.collect(v, state)["planned_tap"] for v in (first_view, later)):
                    raise ValueError("training receipt inconsistent")
                first_view, opening = later, "recovered_shop"
            except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                return f"stopped safely: training result verification failed ({exc})"
        elif campaign_id and (
            training_debit.present(first_view)
            or (opening == "consult" and (
                any(_clean(e.text) == "カスタマイズメニュー" for e in first_view.elements)
                or parse_consult_screen(first_view).is_tokubetsu_shido
            ))
        ):
            try:
                has_frame = hasattr(r, "frame")
                service_reader = getattr(getattr(r, "service", None), "reader", None)
                has_reader = service_reader is not None and has_frame
                needs_training_frame = lambda vw: bool(
                    has_frame and (
                        training_debit.present(vw)
                        or any(_clean(e.text) == "カスタマイズメニュー" for e in vw.elements)
                        or parse_consult_screen(vw).is_tokubetsu_shido
                    )
                )
                needs_menu_preview = lambda vw: bool(has_reader and any(_clean(e.text) == "カスタマイズメニュー" for e in vw.elements))
                first_frame = await r.frame() if needs_training_frame(first_view) else None
                later = await r.scene(lambda v: v.ts > first_view.ts, "second training menu observation")
                later_frame = await r.frame() if needs_training_frame(later) else None
                if first_frame is not None and training_debit.present(first_view):
                    first_view = await training_debit.enrich_view(r, first_view, first_frame)
                if later_frame is not None and training_debit.present(later):
                    later = await training_debit.enrich_view(r, later, later_frame)
                try:
                    _restore_training_menu(
                        data_dir, state, campaign_id, (first_view, later),
                        frames=(first_frame, later_frame), reader=service_reader,
                    )
                except ValueError:
                    if not (
                        (first_frame is not None and not training_debit.present(first_view) and needs_menu_preview(first_view))
                        or (later_frame is not None and not training_debit.present(later) and needs_menu_preview(later))
                    ):
                        raise
                    if first_frame is not None and not training_debit.present(first_view) and needs_menu_preview(first_view):
                        first_view = await _enrich_training_preview_view(r, first_view, first_frame)
                    if later_frame is not None and not training_debit.present(later) and needs_menu_preview(later):
                        later = await _enrich_training_preview_view(r, later, later_frame)
                    _restore_training_menu(
                        data_dir, state, campaign_id, (first_view, later),
                        frames=(first_frame, later_frame), reader=service_reader,
                    )
                if training_debit.present(later):
                    step = training_debit.quoted_step(state)
                    if training_debit.provable_step(state.tokubetsu_target_card, state, step):
                        try:
                            await training_debit.authorize_async(r, state, first_view, later, later_frame, deals, first_frame=first_frame)
                        except training_debit.SupersededTrainingChoiceError:
                            cancel_first = training_debit.cancel_control(first_view, state, step, first_frame)
                            cancel_later = training_debit.cancel_control(later, state, step, later_frame)
                            if (
                                cancel_first is None
                                or cancel_later is None
                                or any(
                                    abs(cancel_first.centre[i] - cancel_later.centre[i]) > cancel_later.box[i + 2] / 10
                                    for i in (0, 1)
                                )
                            ):
                                raise ValueError("unverified superseded training modal")
                            state.training_cancel_authorization = (later.ts, cancel_later.centre)
                    elif not (
                        training_debit.cancel_control(first_view, state, step, first_frame)
                        and training_debit.cancel_control(later, state, step, later_frame)
                    ):
                        raise ValueError("unverified unprovable training modal")
                first_view, opening = later, "recovered_shop"
            except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                return f"stopped safely: training menu verification failed ({exc})"
        elif campaign_id and opening == "consult":
            exchange_btn = first_view.find("交換する", kinds=("button",))
            if exchange_btn is None or exchange_btn.state == "dim":
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    later = await r.scene(lambda v: v.ts > first_view.ts, "second 相談 verification observation")
                    if all(_consult_purchase_receipt(v, state) for v in (first_view, later)):
                        for row in state.prior_history:
                            if not (row.get("planned_tap") and row.get("week") == state.week):
                                continue
                            rec = row.get("recommendation") or {}
                            best = rec.get("best") or {}
                            if best.get("kind") == "confirm_exchange":
                                state.mark_consult_slot_bought(best.get("slot"))
                            if rec.get("action") in ("cancel_upgrade", "cancel_delete"):
                                state.consult_skip_actions.add(rec["action"].removeprefix("cancel_"))
                        state.consult_pending_confirm = None
                        state.consult_upgrade_request = None
                        first_view, opening = later, "recovered_shop"
                    elif _verify_mid_consult_drink_reveal_resume(first_view, later, state, guard=guard) is not None:
                        _replay_consult_bookkeeping(state)
                        state.consult_pending_confirm = None
                        state.consult_upgrade_request = None
                        first_view, opening = later, "recovered_shop"
                    else:
                        def _clean_consult_hub(view: View) -> ConsultScreen | None:
                            if inspect_produce_screen(view, guard=guard).kind != "consult":
                                return None
                            c = parse_consult_screen(view, delete_count=state.consult_delete_count)
                            if (c.is_tokubetsu_shido or c.is_custom_picker or c.is_exchange_confirm
                                    or c.is_customize_confirm or c.is_exit_confirm
                                    or c.selected_name is not None
                                    or (c.confirm_el is not None and c.confirm_el.state == "primary")
                                    or c.exit_el is None or c.p_points is None):
                                return None
                            return c

                        first_cs = _clean_consult_hub(first_view)
                        later_cs = _clean_consult_hub(later)
                        hub_ok = (
                            first_cs is not None
                            and later_cs is not None
                            and (
                                exchange_btn is not None
                                or (
                                    first_cs.delete_el is not None and first_cs.delete_el.state != "dim"
                                    and later_cs.delete_el is not None and later_cs.delete_el.state != "dim"
                                )
                            )
                        )
                        last_prior_tap = next(
                            (ev for ev in reversed(state.prior_history) if ev.get("planned_tap")),
                            None,
                        )
                        if (
                            hub_ok
                            and first_cs.p_points == later_cs.p_points
                            and first_cs.delete_cost == later_cs.delete_cost
                            and _find_reconcilable_consult_delete(data_dir, state, first_view, allow_parked=True) is not None
                            and _reconcile_unreceipted_consult_delete_after_reopen(data_dir, state, later, allow_parked=True)
                        ):
                            first_view, opening = later, "recovered_shop"
                        elif (
                            hub_ok
                            and last_prior_tap is not None
                            and last_prior_tap.get("week") == state.week
                            and _is_reopen_label((last_prior_tap.get("planned_tap") or {}).get("label") or "")
                            and first_cs.p_points == state.p_points == later_cs.p_points
                            and (
                                first_cs.delete_cost is None
                                or first_cs.delete_cost == later_cs.delete_cost == produce_master.consult_cost("delete", count=state.consult_delete_count)
                            )
                        ):
                            _replay_consult_bookkeeping(state)
                            first_view, opening = later, "recovered_shop"
                        elif exchange_btn is not None:
                            actions = [e for e in state.prior_history if e.get("planned_tap") and e.get("week") == state.week]
                            last_pick = ((actions[-1].get("recommendation") or {}).get("best") or {}) if actions else {}
                            full_drink_preview = (
                                actions
                                and actions[-1].get("screen") == "consult"
                                and actions[-1].get("p_points") == state.p_points
                                and last_pick.get("kind") == "buy_drink"
                                and len(state.drinks) >= produce_pick.DEFAULT_MAX_DRINK_SLOTS
                                and all(
                                    not (c := parse_consult_screen(v)).is_exchange_confirm
                                    and not c.is_customize_confirm
                                    and not c.is_exit_confirm
                                    and not c.is_custom_picker
                                    and not c.is_tokubetsu_shido
                                    and c.confirm_el is not None and c.confirm_el.state == "dim"
                                    and c.exit_el is not None
                                    and c.p_points == state.p_points
                                    and c.selected_name == resolve.rules_canonical("drink", str(last_pick.get("target") or ""))
                                    and any("Pドリンク所持上限" in _clean(e.text) for e in v.elements)
                                    for v in (first_view, later)
                                )
                            )
                            if full_drink_preview:
                                for row in actions:
                                    rec = row.get("recommendation") or {}
                                    if rec.get("action") in ("cancel_upgrade", "cancel_delete"):
                                        state.consult_skip_actions.add(rec["action"].removeprefix("cancel_"))
                                first_view, opening = later, "recovered_shop"
                            else:
                                for v in (first_view, later):
                                    csd = parse_consult_screen(v).to_dict()
                                    if (csd["confirm_enabled"] or csd["selected_name"] is not None or csd["is_exchange_confirm"]
                                            or csd["is_customize_confirm"] or csd["is_exit_confirm"] or csd["is_custom_picker"]
                                            or csd["is_tokubetsu_shido"] or not csd["can_exit"] or csd["p_points"] != state.p_points):
                                        raise ValueError("shop state is not an untouched entry")
                                week_taps = [e for e in state.prior_history if e.get("planned_tap") and e.get("week") == state.week]
                                untouched_entry = bool(
                                    week_taps
                                    and week_taps[-1].get("screen") == "week_schedule"
                                    and (week_taps[-1].get("recommendation") or {}).get("kind") == "confirm_selected"
                                    and week_taps[-1]["planned_tap"].get("label") == "相談"
                                )
                                if not untouched_entry:
                                    _verify_mid_consult_hub_resume(first_view, later, state, guard=guard)
                                    _replay_consult_bookkeeping(state)
                                first_view, opening = later, "recovered_shop"
                        else:
                            raise ValueError("missing 相談 receipt")
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                    if exchange_btn is not None:
                        return f"stopped safely: untouched shop verification failed ({exc})"
                    if isinstance(exc, ValueError) and str(exc) == "missing 相談 receipt":
                        return "stopped safely: an interrupted shop requires an explicit receipt"
                    return f"stopped safely: interrupted shop verification failed ({exc})"
            else:
                from gk.agent import shop_target
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    first_view = await shop_target.resume_preview(r, first_view, state)
                    opening = "recovered_shop"
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                    return f"stopped safely: shop preview verification failed ({exc})"
        elif opening == "consult" and (verify_entry or campaign_id):
            return "stopped safely: an interrupted shop requires an explicit receipt"
        if campaign_id:
            campaign_restored = False
            if opening == "unknown":
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    campaign_restored = True
                    if _is_retryable_comm_error_view(first_view) and (await _resolve_retryable_comm_error_btn(r, first_view)) is not None:
                        if dry_run:
                            return "dry_run: matching campaign checkpoint behind transient network error"
                        from gk.agent.actions import Failed
                        try:
                            later = await r.scene(
                                lambda v: v.ts > first_view.ts,
                                "verify transient network error",
                            )
                        except (Failed, TimeoutError, StopAsyncIteration) as exc:
                            raise ValueError(f"stale transient network error ({exc})") from exc
                        later_btn = (await _resolve_retryable_comm_error_btn(r, later)) if _is_retryable_comm_error_view(later) else None
                        if later_btn is not None:
                            if guard.classify(later).dangerous:
                                raise ValueError("dangerous transient network error")
                            await guarded_tap(
                                r,
                                guard,
                                later,
                                later_btn,
                                "retry transient network error on campaign resume",
                                state=state,
                                data_dir=data_dir,
                            )
                            try:
                                settled = await r.scene(
                                    lambda v: (
                                        v.ts > later.ts
                                        and not _is_retryable_comm_error_view(v)
                                        and not _is_loading_or_transition_scene(v)
                                    ),
                                    "post-retry produce screen",
                                    timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S,
                                )
                            except (Failed, TimeoutError, StopAsyncIteration) as exc:
                                raise ValueError(f"post-retry produce screen timed out ({exc})") from exc
                        else:
                            settled = later
                        first_view = settled
                        opening = inspect_produce_screen(first_view, guard=guard).kind
                        if opening == "result" and state.week >= state.total_weeks:
                            opening = "recovered_shop"
                    elif (
                        inspect_produce_screen(first_view, guard=guard).danger.in_consult_shop
                        and _consult_purchase_receipt(first_view, state)
                    ):
                        later = await r.scene(lambda v: v.ts > first_view.ts, "second 相談 verification observation")
                        if not (
                            inspect_produce_screen(later, guard=guard).danger.in_consult_shop
                            and _consult_purchase_receipt(later, state)
                        ):
                            raise ValueError("inconsistent 相談 purchase receipt")
                        _replay_consult_bookkeeping(state)
                        state.consult_pending_confirm = None
                        state.consult_upgrade_request = None
                        first_view, opening = later, "recovered_shop"
                    else:
                        def _matched_receipt(view: View) -> bool:
                            return bool(
                                _lesson_drink_receipt(view, state)
                                or _accepted_drink_receipt(view, state)
                                or _selected_drink_receive_receipt(view, state)
                                or _single_card_reveal(view, state)
                            )
                        if not _matched_receipt(first_view) and not dry_run and _last_reward_input(state):
                            from gk.agent.actions import Failed
                            prev_ts = first_view.ts
                            for _ in range(3):
                                try:
                                    candidate = await r.scene(
                                        lambda v: v.ts > prev_ts,
                                        "fresh reward receipt frame",
                                        timeout=5,
                                    )
                                except (Failed, TimeoutError, StopAsyncIteration):
                                    break
                                prev_ts = candidate.ts
                                if _matched_receipt(candidate):
                                    first_view = candidate
                                    break
                        if not _matched_receipt(first_view):
                            raise ValueError("missing matching reward transition")
                        opening = "verified_receipt"
                except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
                    return f"stopped safely: unverified receipt ({exc})"
            if opening == "delete_pick":
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                    return f"stopped safely: campaign verification failed ({exc})"
                campaign_restored = True
                if any("スキルカードを削除しますか" in _clean(e.text) for e in first_view.elements):
                    try:
                        recovered_payment = await _recover_paid_delete_payment(r, guard, state, first_view, data_dir=data_dir)
                    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                        return f"stopped safely: unverified paid delete payment ({exc})"
                    if recovered_payment is not None:
                        first_view, opening = recovered_payment, "recovered_shop"
                    else:
                        from gk.agent import shop_cancel
                        try:
                            first_view = await shop_cancel.recover(r, guard, first_view, state)
                        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                            return f"stopped safely: shop cancellation failed ({exc})"
                        if dry_run:
                            return "dry_run: matching unverified deletion, no cancellation sent"
                        opening = "recovered_shop"
                else:
                    try:
                        first_view = await _recover_paid_delete_pick(r, guard, state, first_view)
                    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                        return f"stopped safely: unverified paid delete_pick ({exc})"
                    opening = "recovered_shop"
            if opening == "upgrade_pick":
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                    return f"stopped safely: campaign verification failed ({exc})"
                campaign_restored = True
                try:
                    recovered = await _recover_paid_upgrade_pick(r, guard, state, first_view)
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                    return f"stopped safely: unverified paid upgrade_pick ({exc})"
                if recovered is not None:
                    first_view, opening = recovered, "recovered_shop"
            if opening == "card_pick" and "reroll_confirm" in inspect_produce_screen(first_view, guard=guard).cues:
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    first_view = await _recover_reroll_confirm(
                        r, guard, data_dir, state, first_view, dry_run=dry_run,
                    )
                except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                    return f"stopped safely: reroll confirmation cancellation failed ({exc})"
                if dry_run:
                    return "dry_run: matching unverified reroll confirm, no cancellation sent"
                opening = "recovered_shop"
            if opening == "result" and not first_view.dialog and not guard.classify(first_view).dangerous:
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                    return f"stopped safely: campaign verification failed ({exc})"
                campaign_restored = True
                if state.post_produce or state.week >= state.total_weeks:
                    state.post_produce = True
                    opening = "recovered_shop"
            if opening == "lesson_or_exam" and not first_view.dialog and not guard.classify(first_view).dangerous:
                try:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
                except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                    return f"stopped safely: campaign verification failed ({exc})"
                campaign_restored = True
                pending_battle = _verify_pending_campaign_battle_entry(first_view, state, guard=guard)
                if pending_battle is not None:
                    if pending_battle.get("kind") in ("lesson", "oikomi"):
                        state.resume_lesson = {
                            **pending_battle,
                            "trace_windows": [],
                            "lesson_limit_up": 0,
                            "sp": bool(pending_battle.get("sp")),
                            "pre_lesson": True,
                        }
                    opening = "verified_battle_entry"
            if opening == "setup_modal" and not guard.classify(first_view).dangerous:
                opening_info = inspect_produce_screen(first_view, guard=guard)
                if opening_info.modal_title == _FULL_HP_RECOVERY_MODAL_TITLE:
                    try:
                        campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                        return f"stopped safely: campaign verification failed ({exc})"
                    campaign_restored = True
                    if _verify_pending_full_hp_event_modal(first_view, state, guard=guard):
                        opening = "verified_full_hp_modal"
                elif opening_info.modal_title == legend_reward.MODAL:
                    try:
                        campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                        return f"stopped safely: campaign verification failed ({exc})"
                    campaign_restored = True
                    if legend_reward.verify_pending_confirm(first_view, state):
                        opening = "verified_legend_confirm_modal"
                elif "owned_inventory_overlay" in opening_info.cues:
                    try:
                        campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                        return f"stopped safely: campaign verification failed ({exc})"
                    campaign_restored = True
                    last_prior = (state.prior_history or [{}])[-1]
                    if last_prior.get("screen") != "lesson_or_exam":
                        opening = "verified_owned_inventory_overlay"
                elif (
                    opening_info.modal_title == "スキルカード削除確認"
                    and any("スキルカードを削除しますか" in _clean(e.text) for e in first_view.elements)
                ):
                    try:
                        campaign_state.restore(data_dir, state, expected_id=campaign_id)
                    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                        return f"stopped safely: campaign verification failed ({exc})"
                    campaign_restored = True
                    try:
                        recovered_payment = await _recover_paid_delete_payment(r, guard, state, first_view, data_dir=data_dir)
                    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                        return f"stopped safely: unverified paid delete payment ({exc})"
                    if recovered_payment is not None:
                        first_view, opening = recovered_payment, "recovered_shop"
            restored = opening in (
                "recovered_shop",
                "recovered_setup",
                "verified_receipt",
                "verified_battle_entry",
                "verified_full_hp_modal",
                "verified_legend_confirm_modal",
                "verified_owned_inventory_overlay",
            )
            if not restored and (opening not in campaign_state.DIRECT_SCREENS or opening == "lesson_or_exam"):
                return "stopped safely: expected an in-Produce map or reward"
            try:
                if not restored and not campaign_restored:
                    campaign_state.restore(data_dir, state, expected_id=campaign_id)
            except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                return f"stopped safely: campaign verification failed ({exc})"
            if not _campaign_week_matches(first_view, opening, state):
                return "stopped safely: observed week disagrees with campaign checkpoint"
            if opening=="exam_ranking" and not dry_run:
                from gk.agent import review_resume
                try:
                    first_view=await review_resume.recover(r,data_dir,state,campaign_id,first_view,guard)
                except (KeyError,TypeError,ValueError,OSError) as exc:
                    return f"stopped safely: unable to verify final review ({exc})"
            if dry_run:
                return "dry_run: matching campaign checkpoint"
            resume_id = "" if opening == "recovered_setup" else campaign_id
        elif opening in campaign_state.DIRECT_SCREENS and verify_entry:
            if not exact_idol(state.idol):
                return "stopped safely: direct continuation requires an exact idol card"
            if not _resume_challenge(data_dir, state, opening) and not state.campaign_origin:
                return "stopped safely: verify the latest exact resume ID and use the dedicated mode for a battle"
        elif verify_entry and opening in ("unknown", "setup_modal", "danger", "delete_pick"):
            return "stopped safely: ambiguous entry, preserving the previous checkpoint"
        if not campaign_id and state.campaign_parent and not _campaign_week_matches(first_view, opening, state):
            return "stopped safely: observed week disagrees with campaign checkpoint"
    else:
        first_view = None
    if (
        not state.idol
        or (state.setup_rental_target is None and not state.setup_rental_verified)
        or (not state.terminal_version and not state.campaign_origin and state.campaign_sources)
    ):
        _hydrate_state_from_loadout(state, loadout_arg, data_dir)
    if not dry_run and os.environ.get("GK_TERMINAL_ORIGIN"):
        from gk.agent import terminal
        try:
            terminal.migrate(state, os.environ["GK_TERMINAL_ORIGIN"])
        except (ValueError, RuntimeError, OSError, TypeError, KeyError, ImportError) as exc:
            return f"stopped safely: campaign evaluator migration failed ({exc})"
    run_file = save_run(data_dir, state)
    await _emit_produce_live(r, state, active=True, step=0)
    await r.step(
        f"produce-play start: scenario={scenario} difficulty={difficulty} idol={state.idol or 'auto'} "
        f"plan={state.plan} dry_run={int(dry_run)} max_steps={max_steps} log={run_file.name}"
    )

    prev_sig: tuple[float, tuple[tuple[str, str], ...]] | None = None
    recent_strict_actions: list[tuple[str, tuple[str, ...], str, tuple[int, int]]] = []
    recent_coarse_actions: list[tuple[str, str, tuple[int, int]]] = []
    recent_action_ts: list[float] = []
    unknown_streak = 0
    unknown_streak_start_ts: float | None = None
    hud_transition_streak = 0
    animation_skip_streak = 0
    loading_streak = 0
    post_skip_transition = False
    post_action_transition = False
    result_wait_streak = 0
    no_tap_streak = 0
    settling_streak = 0
    unexpected_lobby_streak = 0
    supply_gift_streak = 0
    comm_retry_streak = 0
    title_recovery_streak = 0
    pending_view: View | None = None
    post_final_mv_budget = bool(
        state.week >= state.total_weeks
        and not state.retry_context
        and not state.retry_entry
        and any(
            row.get("screen") == "exam_ranking"
            and row.get("week") == state.total_weeks
            and (row.get("recommendation") or {}).get("action") != "stop_final_retry"
            and not ((row.get("recommendation") or {}).get("failed") or (row.get("parsed") or {}).get("failed"))
            and not ((((row.get("final_retry") or {}).get("observed") or {}).get("rank") or 0) > 3)
            for row in state.prior_history
        )
    )
    mv_reveal_taps = 0
    last_mv_reveal_frame = -LANDSCAPE_MV_REVEAL_MIN_FRAME_GAP
    last_mv_reveal_ts: float | None = None
    mv_skip_taps = 0
    seen_result = False
    steps_taken = 0

    try:
        for step_idx in range(1, max_steps + 1):
            if pending_view is not None:
                v, pending_view = pending_view, None
            elif step_idx == 1 and first_view is not None:
                v = first_view
            else:
                v = await r.scene(what="produce screen", timeout=WAIT_PRODUCE_SCREEN_TIMEOUT_S)
            if supervised_live and supervised.final_setup(v):
                def fresh_recorded_setup(observation):
                    raw = getattr(r.service, "scene_raw", {}) or {}
                    receipt = raw.get("produce_frame") or {}
                    if not (observation.ts > v.ts and receipt.get("ts") == observation.ts
                            and receipt.get("run_id") == state.run_id):
                        return False
                    return (not supervised.final_setup(observation)
                            or supervised.boost_heading(observation) is not None)
                v = await r.scene(fresh_recorded_setup, "fresh recorded AP and boost evidence", timeout=20)
            if state.tokubetsu_pending_confirm:
                from gk.agent import training_debit
                if training_debit.present(v):
                    v = await training_debit.continue_review(r, state, v, deals)
            if not dry_run:
                from gk.agent import training_debit
                if training_debit.present(v) and training_debit._incomplete_debit(v) and hasattr(r, "frame"):
                    v = await training_debit.enrich_view(r, v, await r.frame())
            sig = _scene_signature(v)
            if dry_run and prev_sig is not None and sig == prev_sig:
                state.status = "dry_run_done"
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state)
                await r.step("dry_run: screen unchanged after recommendation; stopping cleanly")
                return f"dry_run complete after {steps_taken} step(s) (log: {run_file.name})"
            prev_sig = sig

            # Immediate scene-level guardrail gate before any decision.
            from gk.agent import slot20
            danger = guard.classify(slot20.sanitize_challenge_badge_view(v))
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

            if not dry_run and not v.dialog:
                _reconcile_unreceipted_training_after_reopen(data_dir, state, v)
                _reconcile_unreceipted_consult_delete_after_reopen(data_dir, state, v)

            if state.retry_entry and (any(_clean(e.text)=="再挑戦確認" for e in v.elements)
                    or inspect_produce_screen(v,guard=guard).kind=="exam_ranking") and not (
                    (state.retry_context or {}).get("pending_ticket")
                    and any(_clean(e.text)=="再挑戦確認" for e in v.elements)):
                report = {"screen":"exam_ranking", "screen_info":{"cues":["retry transition"], "summary":"retry transition"}, "parsed":{},
                          "recommendation":{"action":"wait_exam_transition"}, "planned_tap":None}
            elif (state.retry_context or {}).get("pending_ticket") and any(_clean(e.text) == "再挑戦確認" for e in v.elements):
                report = {"screen": "setup_modal", "screen_info": {"cues": ["再挑戦確認"], "summary": "再挑戦確認"},
                          "parsed": {}, "recommendation": None, "planned_tap": None}
            elif state.terminal_version:
                from gk.agent import terminal
                v, report = await terminal.scout(r, v, state, deals, guard)
                sig = _scene_signature(v)
            else:
                report = await _scout_live_scene(r, v, state, deals, guard)
            screen = report["screen"]
            if screen not in ("week_schedule", "unknown"):
                state.note_week_screen(screen)
            if screen not in ("setup_wizard", "unknown"):
                state.setup_next_pending = None
            if screen == "exam_ranking" and not dry_run:
                # The last venue can go directly to the exam without a new
                # schedule. Carry its handoff week into the observed ranking
                # and all later checkpoints, including the completion receipt.
                spec = state.last_battle_spec or {}
                exam_week = {"midterm": state.midterm_week, "final": state.total_weeks}.get(spec.get("kind"))
                last = next((row for row in reversed(state.history) if row.get("screen") != "unknown"), {})
                if (exam_week and state.week + 1 == spec.get("week") == exam_week
                        and last.get("screen") == "lesson_or_exam" and last.get("week") == exam_week):
                    state.week = exam_week
                final_retry.remember_midterm(state, v)
            if state.retry_context and (report.get("recommendation") or {}).get("action") != "wait_exam_transition":
                v = await final_retry.review(r, data_dir, state, guard, v, report)
            if screen == "exam_ranking" and not dry_run:
                rec = report.get("recommendation") or {}
                observed_rank = ((report.get("retry_review") or {}).get("observed") or {}).get("rank")
                if (
                    state.week >= state.total_weeks
                    and rec.get("action") != "stop_final_retry"
                    and not (report.get("parsed") or {}).get("failed")
                    and not rec.get("failed")
                    and not (isinstance(observed_rank, int) and observed_rank > 3)
                    and not state.retry_context
                    and not state.retry_entry
                ):
                    post_final_mv_budget = True
            post_final_mv_active = (
                not dry_run
                and not state.retry_context
                and not state.retry_entry
                and state.week >= state.total_weeks
                and (post_final_mv_budget or state.post_produce)
            )
            mv_skip = (
                _landscape_mv_skip_control(v, r, danger=danger)
                if (
                    post_final_mv_active
                    and mv_skip_taps < LANDSCAPE_MV_SKIP_MAX_TAPS
                    and screen not in ("popup_reward", "result", "exam_ranking", "lesson_or_exam")
                )
                else None
            )
            if mv_skip is not None:
                mv_action, mv_el, mv_reason, mv_allow_unknown_dlg = mv_skip
                steps_taken += 1
                await guarded_tap(
                    r,
                    guard,
                    v,
                    mv_el,
                    mv_reason,
                    allow_unknown_dialog=mv_allow_unknown_dlg,
                    state=state,
                    data_dir=data_dir,
                )
                mv_skip_taps += 1
                unknown_streak = 0
                unknown_streak_start_ts = None
                no_tap_streak = 0
                settling_streak = 0
                post_skip_transition = True
                event = {
                    "ts": time.time(),
                    "step": step_idx,
                    "screen": screen,
                    "week": state.week,
                    "stamina": state.stamina,
                    "max_stamina": state.max_stamina,
                    "p_points": state.p_points,
                    "stats": dict(state.stats),
                    "dry_run": dry_run,
                    "recommendation": {"action": mv_action, "reason": mv_reason},
                    "planned_tap": {
                        "label": mv_el.text,
                        "point": list(mv_el.centre),
                        "reason": mv_reason,
                    },
                }
                state.history.append(event)
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state, event)
                await r.step(f"step {step_idx}: {mv_action} ({mv_el.text})")
                await _emit_produce_live(
                    r,
                    state,
                    active=True,
                    screen=screen,
                    step=step_idx,
                    recommendation=event["recommendation"],
                    planned_tap=event["planned_tap"],
                )
                _apply_post_tap_settle(r, SETTLE_MODERATE_S)
                await nap(r, SETTLE_MODERATE_S)
                continue
            if screen == "setup_wizard" and (report.get("parsed") or {}).get("detected_card_id"):
                resolved = exact_idol(state.idol)
                if resolved and resolved.id == report["parsed"]["detected_card_id"]:
                    r.args["idol"] = state.idol
            if _campaign_reopen(v) and not dry_run:
                if not (state.campaign_parent or state.campaign_origin or getattr(state, "_reopened_from_title", False)):
                    return "stopped safely: missing matching campaign checkpoint"
                planned_label = str((report.get("planned_tap") or {}).get("label") or "")
                prior_tap = next((ev for ev in reversed(state.history) if ev.get("planned_tap")), {})
                waiting_reopen = (
                    report.get("planned_tap") is None
                    and (report.get("recommendation") or {}).get("action") == "wait_start"
                    and _is_reopen_label(str((prior_tap.get("planned_tap") or {}).get("label") or ""))
                )
                if not _is_reopen_label(planned_label) and not waiting_reopen:
                    return "stopped safely: ambiguous resume control"
            elif (resume_id or state.campaign_parent) and not state.post_produce and screen in (
                    "lobby", "scenario_select", "setup_wizard"):
                # A transient title during the fade out of PERFECT can look like scenario selection,
                # and Home can flicker briefly before reopening settles.
                if screen in ("lobby", "scenario_select") and unexpected_lobby_streak < 3:
                    unexpected_lobby_streak += 1
                    _align_poll_ts(r, v)
                    await nap(r, SETTLE_FAST_S)
                    continue
                state.status = "stopped"
                save_run(data_dir, state)
                return f"stopped safely: cannot resume a lesson on {screen}"
            unexpected_lobby_streak = 0
            steps_taken += 1
            if supervised_live and supervised.starts_campaign(report):
                raw = getattr(getattr(r, "service", None), "scene_raw", None)
                if reason := supervised.start_hold(v, report, recorder, raw):
                    report.update(planned_tap=None,recommendation={"action":"hold_supervised_start","reason":reason})
            if recorder and recorder.full:
                recorder.decision(step_idx, v, report)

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

            if review := report.get("retry_review"):
                event["final_retry"] = review
                if not dry_run:
                    if pt := produceweb.forecast_point_from_event(
                        event, midterm_week=state.midterm_week, total_weeks=state.total_weeks
                    ):
                        state.weekly_forecasts = produceweb.merge_weekly_forecasts(state.weekly_forecasts, [pt])
                await r.step(_retry_review_step_message(review))
            if (report.get("recommendation") or {}).get("action") in (
                    "stop_final_retry", "stop_unverified_delete", "stop_memory_overwrite", "hold_supervised_start"):
                state.status = "stopped"
                event["reason"] = report["recommendation"]["reason"]
                state.history.append(event)
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state, event)
                return "stopped safely: " + event["reason"]
            if screen == "consult" and (training := report["parsed"].get("training")):
                event["training"] = training
            parsed_report = report.get("parsed") if isinstance(report.get("parsed"), Mapping) else {}
            rec_report = report.get("recommendation") if isinstance(report.get("recommendation"), Mapping) else {}
            training_report = parsed_report.get("training") if isinstance(parsed_report.get("training"), Mapping) else {}
            raw_terminal = (
                parsed_report.get("terminal")
                or training_report.get("terminal")
                or parsed_report.get("shop_forecast")
                or rec_report.get("shop_forecast")
            )
            if isinstance(raw_terminal, Mapping):
                compact_term = produceweb.compact_terminal_report(
                    dict(raw_terminal),
                    deck=state.deck,
                    drinks=state.drinks,
                    shop_options=rec_report.get("options") if isinstance(rec_report.get("options"), list) else None,
                    training_ranked=training_report.get("ranked") if isinstance(training_report.get("ranked"), list) else None,
                )
                if compact_term is not None:
                    event["terminal"] = compact_term
                    if not dry_run:
                        if pt := produceweb.forecast_point_from_event(
                            event, midterm_week=state.midterm_week, total_weeks=state.total_weeks
                        ):
                            state.weekly_forecasts = produceweb.merge_weekly_forecasts(state.weekly_forecasts, [pt])
            if exam_id and step_idx == 1:
                event["resume_exam"] = exam_id
                if screen != "lesson_or_exam":
                    return "stopped safely: lost verified exam HUD"
            if lesson_id and step_idx == 1:
                event["resume_lesson"] = lesson_id
            if shop_id and step_idx == 1:
                event["resume_shop"] = {"receipt": shop_id, "sources": shop_evidence["sources"],
                                        "excluded_cards": shop_evidence["excluded_cards"]}
            if screen == "card_pick":
                event["offer_deck"] = list(state.deck)
                event["rerolls_left"] = report["parsed"].get("rerolls_left")
            if screen == "setup_wizard":
                try:
                    acted = await _slot20_hook(r, guard, state, report, v, loadout_arg, data_dir, dry_run)
                except slot20.Stop as e:
                    msg = f"stopped safely: slot 20 setup: {e}"
                    event["slot20_stop"] = str(e)
                    state.status = "stopped"
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await r.step(f"step {step_idx}: {msg}", "error")
                    return msg
                if acted:
                    loading_streak = 0
                    post_skip_transition = False
                    post_action_transition = False
                    event["slot20"] = acted
                    state.history.append(event)
                    save_run(data_dir, state, event)
                    prev_sig = None
                    continue

            if screen == "unknown":
                if (
                    not dry_run
                    and not danger.dangerous
                    and not state.post_produce
                    and title_recovery_streak < 2
                ):
                    from gk.agent import day_reset
                    interrupt_btn = day_reset.interruption(v)
                    if interrupt_btn is None:
                        login_ev = day_reset.step(v)
                        if login_ev is not None and login_ev[0] == "login":
                            interrupt_btn = login_ev[1]
                    if interrupt_btn is not None:
                        title_recovery_streak += 1
                        unknown_streak = 0
                        unknown_streak_start_ts = None
                        loading_streak = 0
                        post_skip_transition = False
                        post_action_transition = False
                        try:
                            recovered_view = await day_reset.recover(r, data_dir, state, guard, None, v)
                        except (KeyError, TypeError, ValueError, OSError) as exc:
                            state.status = "stopped"
                            state.guard_audit = list(guard.audit_log)
                            event["reason"] = f"return-to-title recovery failed: {exc}"
                            state.history.append(event)
                            save_run(data_dir, state, event)
                            return f"stopped safely: return-to-title recovery ({exc})"
                        # Clear any stale in-flight training/consult/schedule pending state so
                        # resuming back into Produce never treats an uncommitted tap as settled.
                        state.tokubetsu_pending_confirm = None
                        state.training_authorization = None
                        state.training_execution = None
                        state.tokubetsu_selected_slot = None
                        state.tokubetsu_target_card = None
                        state.tokubetsu_target_option = None
                        state.tokubetsu_pending_variant = None
                        state.tokubetsu_pending_cost = None
                        state.consult_pending_confirm = None
                        state.consult_selected_target = None
                        state.clear_week_confirm_pending()
                        state.pending_drink_replace = None
                        state.pending_reroll = None
                        if state.campaign_origin or state.campaign_parent or state.week >= 1:
                            state._reopened_from_title = True
                        event["recommendation"] = {
                            "action": "recover_title_interruption",
                            "reason": "return to Home after interruption",
                        }
                        event["planned_tap"] = {
                            "label": interrupt_btn.text,
                            "point": list(interrupt_btn.centre),
                            "reason": "return to Home after interruption",
                        }
                        state.history.append(event)
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state, event)
                        await _emit_produce_live(
                            r,
                            state,
                            active=True,
                            screen=screen,
                            step=step_idx,
                            recommendation=event["recommendation"],
                            planned_tap=event["planned_tap"],
                        )
                        _align_poll_ts(r, recovered_view)
                        prev_sig = None
                        recent_strict_actions.clear()
                        recent_coarse_actions.clear()
                        recent_action_ts.clear()
                        pending_view = recovered_view
                        continue
                retry_btn = None if (dry_run or danger.dangerous) else await _resolve_retryable_comm_error_btn(r, v)
                if retry_btn is not None and comm_retry_streak < 3:
                    comm_retry_streak += 1
                    unknown_streak = 0
                    unknown_streak_start_ts = None
                    post_skip_transition = False
                    post_action_transition = False
                    await guarded_tap(
                        r,
                        guard,
                        v,
                        retry_btn,
                        "retry transient network error",
                        state=state,
                        data_dir=data_dir,
                    )
                    event["recommendation"] = {"action": "retry_comm_error", "reason": "transient network error"}
                    event["planned_tap"] = {
                        "label": retry_btn.text,
                        "point": list(retry_btn.centre),
                        "reason": "retry transient network error",
                    }
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=event["recommendation"],
                        planned_tap=event["planned_tap"],
                    )
                    _align_poll_ts(r, v)
                    await nap(r, 2.0)
                    continue
                if retry_btn is None:
                    comm_retry_streak = 0
                if hints := _lesson_intro_hint(v):
                    event["lesson_clear_hints"] = hints
                result_wait_streak = 0
                no_tap_streak = 0
                settling_streak = 0
                is_post_produce_reveal = state.post_produce and not dry_run
                is_landscape_mv = (
                    not dry_run
                    and (
                        state.post_produce
                        or post_final_mv_budget
                        or (
                            state.week >= state.total_weeks
                            and not state.retry_context
                            and not state.retry_entry
                        )
                    )
                    and _is_landscape_mv_scene(v, r, danger=danger)
                )
                is_blank_or_loading = _is_loading_or_transition_scene(
                    v,
                    include_loading_text=hasattr(r, "tapped_at"),
                )
                is_hud_transition = (
                    not is_post_produce_reveal
                    and not is_landscape_mv
                    and not is_blank_or_loading
                    and (
                        _is_produce_hud_transition(v)
                        or _is_battle_entry_transition(v, state, danger=danger)
                        or "in_produce_transition" in ((report.get("screen_info") or {}).get("cues") or ())
                    )
                )
                sleep_s = UNKNOWN_RETRY_SLEEP_S
                did_skip_tap = False
                if (is_post_produce_reveal or is_landscape_mv or is_blank_or_loading) and not dry_run:
                    unknown_streak = 0
                    unknown_streak_start_ts = None
                    hud_transition_streak = 0
                    animation_skip_streak = 0
                    loading_streak += 1
                    attempts = loading_streak
                    limit = (
                        UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES
                        if (state.post_produce or post_final_mv_budget or is_landscape_mv)
                        else UNKNOWN_LOADING_MAX_RETRIES
                    )
                    wait_kind = (
                        "post-produce reveal/transition"
                        if is_post_produce_reveal and not is_blank_or_loading and not is_landscape_mv
                        else "loading/transition"
                    )
                    sleep_s = UNKNOWN_LOADING_RETRY_SLEEP_S
                    reached_limit = attempts >= limit
                elif is_hud_transition:
                    hud_transition_streak += 1
                    attempts, limit = hud_transition_streak, IN_PRODUCE_TRANSITION_MAX_RETRIES
                    wait_kind = "in-produce transition"
                    reached_limit = attempts >= limit
                else:
                    animation_skip_streak = 0
                    if unknown_streak == 0:
                        unknown_streak_start_ts = v.ts
                    unknown_streak += 1
                    unknown_elapsed_s = (
                        max(0.0, v.ts - unknown_streak_start_ts)
                        if unknown_streak_start_ts is not None
                        else 0.0
                    )
                    has_interactive_controls = (
                        any(e.kind in ("button", "tile") for e in v.elements)
                        or _has_system_interrupt_text(v)
                    )
                    if (
                        not dry_run
                        and (report.get("recommendation") or {}).get("action") == "wait_offer_changed"
                    ):
                        post_action_transition = True
                    post_buttonless_transition = (
                        (post_action_transition or hud_transition_streak > 0)
                        and not has_interactive_controls
                    )
                    post_transition_grace = (
                        (loading_streak > 0 or post_skip_transition or post_buttonless_transition)
                        and not dry_run
                        and not danger.dangerous
                        and v.dialog is None
                        and (
                            unknown_streak < UNKNOWN_STRICT_MAX_RETRIES
                            or unknown_elapsed_s > 0.0
                        )
                    )
                    if post_transition_grace:
                        attempts, limit = unknown_streak, UNKNOWN_POST_LOADING_MAX_RETRIES
                        wait_kind = (
                            "post-loading transition"
                            if loading_streak > 0
                            else "post-skip transition"
                            if post_skip_transition
                            else "post-action transition"
                        )
                        reached_limit = (
                            unknown_streak >= UNKNOWN_POST_LOADING_MAX_RETRIES
                            or (
                                unknown_streak >= UNKNOWN_STRICT_MAX_RETRIES
                                and unknown_elapsed_s >= UNKNOWN_POST_LOADING_MIN_ELAPSED_S
                            )
                        )
                    else:
                        attempts, limit = unknown_streak, UNKNOWN_STRICT_MAX_RETRIES
                        wait_kind = "unknown screen"
                        reached_limit = attempts >= limit

                event["wait_kind"] = wait_kind
                summary = str((report.get("screen_info") or {}).get("summary") or ((report.get("recommendation") or {}).get("best") or {}).get("reason") or screen)
                if reached_limit:
                    state.status = "stopped"
                    state.guard_audit = list(guard.audit_log)
                    event["reason"] = f"{wait_kind.capitalize()} limit reached ({attempts}/{limit}) · {summary}"
                can_reveal_mv = (
                    not reached_limit
                    and is_landscape_mv
                    and post_final_mv_active
                    and mv_reveal_taps < LANDSCAPE_MV_REVEAL_MAX_TAPS
                    and (
                        mv_reveal_taps == 0
                        or (
                            (loading_streak - last_mv_reveal_frame) >= LANDSCAPE_MV_REVEAL_MIN_FRAME_GAP
                            and last_mv_reveal_ts is not None
                            and (v.ts - last_mv_reveal_ts) >= LANDSCAPE_MV_REVEAL_MIN_ELAPSED_S
                        )
                    )
                    and _is_landscape_mv_reveal_candidate(v, r, danger=danger)
                )
                if can_reveal_mv:
                    reveal_el = El("button", (0.5, 0.5, 0.0, 0.0), "MV画面", state="primary")
                    reveal_reason = "reveal post-final landscape MV skip control"
                    await guarded_tap(
                        r,
                        guard,
                        v,
                        reveal_el,
                        reveal_reason,
                        point=reveal_el.centre,
                        state=state,
                        data_dir=data_dir,
                    )
                    mv_reveal_taps += 1
                    last_mv_reveal_frame = loading_streak
                    last_mv_reveal_ts = v.ts
                    event["recommendation"] = {
                        "action": "reveal_landscape_mv_skip",
                        "attempt": mv_reveal_taps,
                        "reason": reveal_reason,
                    }
                    event["planned_tap"] = {
                        "label": reveal_el.text,
                        "point": list(reveal_el.centre),
                        "reason": reveal_reason,
                    }
                    state.guard_audit = list(guard.audit_log)
                    _apply_post_tap_settle(r, SETTLE_MODERATE_S)
                    did_skip_tap = True
                state.history.append(event)
                save_run(data_dir, state, event)
                await r.step(f"step {step_idx}: {wait_kind} ({attempts}/{limit}): {summary}")
                if reached_limit:
                    return f"stopped safely on unknown screen after {steps_taken} step(s)"
                await _emit_produce_live(
                    r,
                    state,
                    active=True,
                    screen=screen,
                    step=step_idx,
                    recommendation=event["recommendation"],
                    planned_tap=event["planned_tap"],
                )
                if is_hud_transition and not dry_run and animation_skip_streak < ANIMATION_SKIP_MAX_STREAK:
                    skip = _animation_control(v, danger=danger, post_produce=state.post_produce)
                    if skip is not None:
                        await guarded_tap(r, guard, v, skip, "skip via detected animation control",
                                          state=state, data_dir=data_dir)
                        animation_skip_streak += 1
                        if _is_skip_control_text(skip.text):
                            post_skip_transition = True
                        _apply_post_tap_settle(r, ANIMATION_SKIP_SLEEP_S)
                        sleep_s = ANIMATION_SKIP_SLEEP_S
                        did_skip_tap = True
                if not dry_run:
                    if not did_skip_tap:
                        _align_poll_ts(r, v)
                    if not did_skip_tap and wait_kind in _FRAME_GATED_UNKNOWN_WAIT_KINDS:
                        if await _wait_frame_change_or_settle(r, require_still=(attempts >= 2)) is None:
                            await nap(r, sleep_s)
                    else:
                        await nap(r, sleep_s)
                continue

            unknown_streak = 0
            unknown_streak_start_ts = None
            comm_retry_streak = 0
            hud_transition_streak = 0
            animation_skip_streak = 0
            if not (
                report.get("planned_tap") is None
                and str((report.get("recommendation") or {}).get("action") or "")
                in _SETTLING_WAIT_ACTIONS
            ):
                post_skip_transition = False
                post_action_transition = False

            if screen == "lesson_or_exam":
                loading_streak = 0
                no_tap_streak = 0
                settling_streak = 0
                supply_gift_streak = 0
                recent_strict_actions.clear()
                recent_coarse_actions.clear()
                recent_action_ts.clear()
                state.history.append(event)
                # The JSON snapshot shows a handoff immediately. Append exactly one JSONL
                # row when it resolves, including the forecast used by the saved Decisions panel.
                save_run(data_dir, state, event if dry_run else None)
                if dry_run:
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=report["recommendation"],
                        planned_tap=report["planned_tap"],
                    )
                    await r.step(f"[dry_run] step {step_idx}: lesson_or_exam detected -> would hand off to battle loop")
                else:
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=report["recommendation"],
                        planned_tap=report["planned_tap"],
                        in_battle=True,
                    )
                    if state.retry_entry is not None:
                        if _parse_battle_mode(v, state)[0] or _infer_exam_kind(v, state) != "final":
                            state.status = "stopped"
                            save_run(data_dir, state)
                            return "stopped safely: expected the repeated final"
                        state.post_produce = False
                        post_final_mv_budget = False
                        mv_reveal_taps = 0
                        last_mv_reveal_frame = -LANDSCAPE_MV_REVEAL_MIN_FRAME_GAP
                        last_mv_reveal_ts = None
                        mv_skip_taps = 0
                        state.retry_context = None
                        reference = getattr(state, "_retry_roster", None)
                        if reference and reference[:2] == (state.campaign_origin, state.idol):
                            r.retry_roster = reference[2]
                        state._retry_roster = None
                        state.stamina = state.retry_entry["stamina"]
                        state.drinks = state.retry_entry["drinks"]
                        state.retry_entry = None
                    state.last_battle_spec = None
                    try:
                        outcome = await _run_battle_handoff(r, state, think=think, guard=guard, view=v)
                    finally:
                        event["week"] = (state.last_battle_spec or {}).get("week", state.week)
                        if reserve := (state.last_battle_spec or {}).get("drink_reserve"):
                            event["drink_reserve"] = reserve
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state, event)
                    post_action_transition = True
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=report["recommendation"],
                        planned_tap=report["planned_tap"],
                        in_battle=False,
                    )
                    await r.step(f"step {step_idx}: battle finished ({outcome})")
                continue

            if not dry_run and screen in ("result", "setup_modal") and _is_post_produce_memory_screen(v, report):
                no_tap_streak = 0
                settling_streak = 0
                supply_gift_streak = 0
                result_wait_streak = 0
                state.clear_consult_visit()
                state.post_produce = True
                if screen == "result":
                    parsed = report["parsed"]
                    if parsed.get("rank") is not None:
                        state.final_rank = parsed["rank"]
                    if parsed.get("score") is not None:
                        state.final_score = parsed["score"]
                    if parsed.get("memory_receipt"):
                        state.memory_generated = True
                rank_str = state.final_rank or "?"
                score_str = f"{state.final_score:,}" if state.final_score is not None else "?"
                if memory_mode == "pause":
                    state.status = "memory_pending"
                    event["recommendation"] = {
                        "action": "memory_pending",
                        "memory_mode": "pause",
                        "rank": state.final_rank,
                        "score": state.final_score,
                        "memory_generated": state.memory_generated,
                    }
                    event["planned_tap"] = None
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=event["recommendation"],
                        planned_tap=None,
                    )
                    await r.step(
                        f"step {step_idx}: paused cleanly on post-produce memory flow (memory=pause)"
                    )
                    return f"produce complete (memory pending): rank {rank_str}, score {score_str} ({steps_taken} steps)"

                from gk.agent import memory_finish
                from gk.agent.actions import Failed

                await r.step(f"step {step_idx}: auto-chaining produce-memory (mode={memory_mode})")
                try:
                    mem_outcome = await memory_finish.run_auto_memory(
                        r,
                        initial_view=v,
                        mode=memory_mode,
                        photo_index=6,
                        guard=guard,
                        state=state,
                        data_dir=data_dir,
                    )
                except Failed as exc:
                    if "no way home from" not in str(exc):
                        raise
                    mem_outcome = await _recover_post_produce_commu_to_home(
                        r,
                        guard=guard,
                        state=state,
                        data_dir=data_dir,
                        step_idx=step_idx,
                        exc=exc,
                    )
                if mem_outcome.get("memory_generated"):
                    state.memory_generated = True
                state.status = "done"
                event["recommendation"] = {
                    "action": "auto_memory_finish",
                    "memory_mode": memory_mode,
                    "picked": mem_outcome.get("picked"),
                    "rerolled": bool(mem_outcome.get("rerolled")),
                    "cost": mem_outcome.get("cost"),
                    "skipped_reroll": mem_outcome.get("skipped_reroll"),
                    "comparison": mem_outcome.get("comparison"),
                    "rank": state.final_rank,
                    "score": state.final_score,
                    "memory_generated": state.memory_generated,
                }
                event["memory_outcome"] = mem_outcome
                state.history.append(event)
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state, event)
                await _emit_produce_live(
                    r,
                    state,
                    active=True,
                    screen="lobby",
                    step=step_idx,
                    recommendation=event["recommendation"],
                    planned_tap=None,
                )
                mem_summary = str(mem_outcome.get("summary") or "memory finished")
                await r.step(f"step {step_idx}: produce-memory finished ({mem_summary})")
                return f"produce complete: rank {rank_str}, score {score_str} ({steps_taken} steps); {mem_summary}"

            if screen == "result":
                loading_streak = 0
                no_tap_streak = 0
                settling_streak = 0
                supply_gift_streak = 0
                state.clear_consult_visit()
                state.post_produce = True
                parsed = report["parsed"]
                if parsed.get("rank") is not None:
                    state.final_rank = parsed["rank"]
                if parsed.get("score") is not None:
                    state.final_score = parsed["score"]
                if parsed.get("memory_receipt"):
                    state.memory_generated = True
                seen_result = True
                rec = report["recommendation"] or {}
                rec_action = str(rec.get("action") or "")
                planned = report["planned_tap"]
                if planned is None and rec_action in ("wait_result", "wait_offer_changed"):
                    state.history.append(event)
                    save_run(data_dir, state, event)
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=report["recommendation"],
                        planned_tap=report["planned_tap"],
                    )
                    if not dry_run:
                        result_wait_streak += 1
                        result_wait_limit = (
                            UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES
                            if (state.post_produce or post_final_mv_budget)
                            else UNKNOWN_LOADING_MAX_RETRIES
                        )
                        summary = str((report.get("screen_info") or {}).get("summary") or ((report.get("recommendation") or {}).get("best") or {}).get("reason") or screen)
                        await r.step(
                            f"step {step_idx}: waiting for post-produce result transition "
                            f"({result_wait_streak}/{result_wait_limit}): "
                            f"{summary}"
                        )
                        if result_wait_streak >= result_wait_limit:
                            state.status = "stopped"
                            state.guard_audit = list(guard.audit_log)
                            save_run(data_dir, state)
                            return f"stopped safely on unknown screen after {steps_taken} step(s)"
                        _align_poll_ts(r, v)
                        if await _wait_frame_change_or_settle(r) is None:
                            await nap(r, UNKNOWN_LOADING_RETRY_SLEEP_S)
                    else:
                        await r.step(f"[dry_run] step {step_idx}: waiting for post-produce result transition")
                    continue
                result_wait_streak = 0
                from gk.agent import day_reset
                # A full 次へ and a clipped 次 leave the same verified summary.
                # Never feed a repeated summary to the planner after this tap.
                exiting = bool(not dry_run and planned and state.memory_generated and state.final_score
                               and _clean(planned.get("label", "")) in ("次", "次へ")
                               and day_reset.completed(v))
                is_intermediate_advance = (
                    not dry_run
                    and not exiting
                    and planned is not None
                    and (
                        rec_action in ("generate_memory", "advance_result")
                        or _is_result_advance_label(str(planned.get("label") or ""))
                    )
                )
                if planned is not None:
                    benign_settle_grace = False
                    if is_intermediate_advance:
                        pt = planned.get("point") or [0.5, 0.5]
                        label_raw = str(planned.get("label") or "")
                        label_clean = _clean(label_raw)
                        coarse_pt = (round(float(pt[0]) * 20), round(float(pt[1]) * 20))
                        cues = tuple(str(c) for c in ((report.get("screen_info") or {}).get("cues") or ()))
                        res_tag = _result_advance_progress_tag(v)
                        cues_with_progress = (*cues, f"res:{res_tag}")
                        coarse_label = f"{label_clean}@{res_tag}"
                        recent_strict_actions.append((screen, cues_with_progress, label_clean, coarse_pt))
                        recent_coarse_actions.append((screen, coarse_label, coarse_pt))
                        recent_action_ts.append(float(getattr(v, "ts", 0.0) or time.monotonic()))
                        if len(recent_strict_actions) > 12:
                            recent_strict_actions.pop(0)
                        if len(recent_coarse_actions) > 12:
                            recent_coarse_actions.pop(0)
                        if len(recent_action_ts) > 12:
                            recent_action_ts.pop(0)
                        loop_kind = _detect_action_loop(recent_strict_actions, recent_coarse_actions)
                        loop_kind, benign_settle_grace, benign_extra_nap = _benign_repeat_grace(
                            loop_kind,
                            label_raw,
                            recent_strict_actions,
                            recent_coarse_actions,
                            recent_action_ts,
                            screen=screen,
                            rec_action=rec_action,
                        )
                        if loop_kind is not None:
                            can_mark_done = bool(state.final_rank) and (
                                memory_mode == "off" or state.memory_generated
                            )
                            state.status = "done" if can_mark_done else "stopped"
                            if state.status == "stopped":
                                if state.final_rank and memory_mode != "off" and not state.memory_generated:
                                    event["reason"] = (
                                        f"Repeated {loop_kind} result sequence ending at 「{label_raw}」 "
                                        f"before produce-memory completed"
                                    )
                                else:
                                    event["reason"] = f"Repeated {loop_kind} result sequence ending at 「{label_raw}」"
                            state.history.append(event)
                            state.guard_audit = list(guard.audit_log)
                            save_run(data_dir, state, event)
                            await r.step(
                                f"step {step_idx}: detected repeated result advance loop ({loop_kind}) "
                                f"(「{label_raw}」); {'finishing cleanly' if state.status == 'done' else 'stopping safely'}",
                                "info" if state.status == "done" else "error",
                            )
                            if state.status == "done":
                                rank_str = state.final_rank or "?"
                                score_str = f"{state.final_score:,}" if state.final_score is not None else "?"
                                return f"produce complete: rank {rank_str}, score {score_str} ({steps_taken} steps)"
                            return f"stopped safely on repeated screen loop after {steps_taken} step(s)"
                        if benign_extra_nap and BENIGN_REPEAT_SETTLE_S > 0:
                            await nap(r, BENIGN_REPEAT_SETTLE_S)
                    el = _el_for_planned_tap(v, planned)
                    tap_hold = planned.get("hold")
                    tap_point = tuple(planned["point"])
                    if (
                        rec_action == "generate_memory"
                        and len(recent_coarse_actions) >= 2
                        and recent_coarse_actions[-1] == recent_coarse_actions[-2]
                    ):
                        tap_hold = MEMORY_GENERATE_RETRY_HOLD_S
                        retry_pt = planned.get("retry_point")
                        if retry_pt is not None:
                            tap_point = tuple(retry_pt)
                    await guarded_tap(
                        r,
                        guard,
                        v,
                        el,
                        str(planned.get("reason") or "finish produce result"),
                        dry_run=dry_run,
                        point=tap_point,
                        hold=float(tap_hold) if tap_hold is not None else None,
                        state=state,
                        data_dir=data_dir,
                    )
                    if not dry_run:
                        settle_s = _post_tap_settle_s(screen, rec, planned, post_produce=state.post_produce)
                        if benign_settle_grace:
                            settle_s = max(settle_s, BENIGN_REPEAT_SETTLE_S)
                        _apply_post_tap_settle(r, settle_s)
                    if (report.get("recommendation") or {}).get("action") == "confirm_delete" and hasattr(r, "_pre_tap_thumb"):
                        r._pre_tap_thumb = None
                if is_intermediate_advance:
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=report["recommendation"],
                        planned_tap=report["planned_tap"],
                    )
                    continue
                state.status = "done"
                state.history.append(event)
                state.guard_audit = list(guard.audit_log)
                save_run(data_dir, state, event)
                if exiting:
                    # Persist completion before the read. A timeout cannot undo
                    # the result or authorize a second exit / another Produce.
                    observation = await day_reset.observe_exit(r, v.ts)
                    evidence = dict(event, ts=time.time(), step=step_idx + 1, planned_tap=None,
                                    screen="lobby" if observation["observed"] else "unknown",
                                    recommendation={"action": "observe_home"}, home_after_exit=observation)
                    state.history.append(evidence)
                    save_run(data_dir, state, evidence)
                    await r.step("Home observed after Produce" if observation["observed"]
                                 else "Produce completed, Home unverified")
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
                loading_streak = 0
                no_tap_streak = 0
                settling_streak = 0
                benign_settle_grace = False
                if not dry_run:
                    pt = planned.get("point") or [0.5, 0.5]
                    label_raw = str(planned.get("label") or "")
                    label_clean = _clean(label_raw)
                    coarse_pt = (round(float(pt[0]) * 20), round(float(pt[1]) * 20))
                    cues = tuple(str(c) for c in ((report.get("screen_info") or {}).get("cues") or ()))
                    rec = report.get("recommendation") or {}
                    parsed = report.get("parsed") or {}
                    rec_action = str(rec.get("action") or "")
                    preset_tag = str(parsed.get("preset") or "")
                    idol_tag = str(
                        parsed.get("detected_card_id")
                        or parsed.get("detected_card")
                        or rec.get("current_idol")
                        or ""
                    )
                    memory_card_tag = str(rec.get("memory_card") or parsed.get("acquired_card") or "").strip()
                    is_supply_gift = screen == "popup_reward" and bool(cues) and cues[0] in _SUPPLY_GIFT_CUES
                    if is_supply_gift:
                        supply_gift_streak += 1
                    else:
                        supply_gift_streak = 0
                    if screen == "setup_wizard" and rec_action in ("next_setup_preset", "prev_setup_preset") and preset_tag:
                        cues = (*cues, f"preset:{preset_tag}")
                        coarse_label = f"{label_clean}@{preset_tag}"
                    elif screen == "setup_wizard" and rec_action in ("next_idol", "prev_idol") and idol_tag:
                        cues = (*cues, f"idol:{idol_tag}")
                        coarse_label = f"{label_clean}@{idol_tag}"
                    elif screen == "setup_wizard" and rec_action in ("scroll_support_picker", "scroll_memory_picker", "scroll_rental_picker"):
                        scroll_tag = str(rec.get("scroll") or "")
                        refresh_num = int(rec.get("refresh") or 0)
                        if refresh_num > 0:
                            scroll_tag = f"r{refresh_num}-{scroll_tag}"
                        if rec.get("direction") == "up":
                            scroll_tag = f"up-{scroll_tag}"
                        cues = (*cues, f"scroll:{scroll_tag}")
                        coarse_label = f"{label_clean}@{scroll_tag}"
                    elif screen == "setup_wizard" and rec_action == "refresh_rental_picker":
                        refresh_tag = str(rec.get("refresh") or "")
                        cues = (*cues, f"refresh:{refresh_tag}")
                        coarse_label = f"{label_clean}@{refresh_tag}"
                    elif is_supply_gift:
                        supply_tag = _supply_gift_progress_tag(v)
                        cues = (*cues, f"supply:{supply_tag}")
                        coarse_label = f"{label_clean}@{supply_tag}"
                    elif screen == "popup_reward" and memory_card_tag:
                        cues = (*cues, f"memory_card:{memory_card_tag}")
                        coarse_label = f"{label_clean}@{memory_card_tag}"
                    elif screen == "event_choice" and rec_action in ("advance", "skip", "fast_forward"):
                        dlg_tag = _event_dialogue_progress_tag(v)
                        cues = (*cues, f"dlg:{dlg_tag}")
                        coarse_label = f"{label_clean}@{dlg_tag}"
                    elif screen == "consult" and (training_tag := _consult_training_progress_tag(rec, state)):
                        cues = (*cues, f"training:{training_tag}")
                        coarse_label = f"{label_clean}@{training_tag}"
                    else:
                        coarse_label = label_clean
                    recent_strict_actions.append((screen, cues, label_clean, coarse_pt))
                    recent_coarse_actions.append((screen, coarse_label, coarse_pt))
                    recent_action_ts.append(float(getattr(v, "ts", 0.0) or time.monotonic()))
                    if len(recent_strict_actions) > 12:
                        recent_strict_actions.pop(0)
                    if len(recent_coarse_actions) > 12:
                        recent_coarse_actions.pop(0)
                    if len(recent_action_ts) > 12:
                        recent_action_ts.pop(0)
                    loop_kind = _detect_action_loop(recent_strict_actions, recent_coarse_actions)
                    loop_kind, benign_settle_grace, benign_extra_nap = _benign_repeat_grace(
                        loop_kind,
                        label_raw,
                        recent_strict_actions,
                        recent_coarse_actions,
                        recent_action_ts,
                        screen=screen,
                        rec_action=rec_action,
                    )
                    if loop_kind is None and supply_gift_streak > SUPPLY_GIFT_MAX_STREAK:
                        loop_kind = "supply-cap"
                    if loop_kind is not None:
                        state.status = "stopped"
                        if loop_kind == "supply-cap":
                            event["reason"] = f"Supply gift limit reached ({SUPPLY_GIFT_MAX_STREAK})"
                        elif loop_kind == "1-step":
                            event["reason"] = f"Repeated plan for 「{label_raw}」"
                        else:
                            event["reason"] = f"Repeated {loop_kind} sequence ending at 「{label_raw}」"
                        state.history.append(event)
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state, event)
                        await r.step(
                            f"step {step_idx}: detected repeated screen/tap loop ({loop_kind}) on {screen} "
                            f"(「{label_raw}」); stopping safely",
                            "error",
                        )
                        return f"stopped safely on repeated screen loop after {steps_taken} step(s)"
                    if benign_extra_nap and BENIGN_REPEAT_SETTLE_S > 0:
                        await nap(r, BENIGN_REPEAT_SETTLE_S)
                el = _el_for_planned_tap(v, planned)
                drag_to_raw = planned.get("drag_to")
                drag_to = (float(drag_to_raw[0]), float(drag_to_raw[1])) if drag_to_raw else None
                wants_post_tap_frame_gate = _wants_post_tap_frame_gate(
                    screen,
                    report.get("recommendation"),
                    dry_run=dry_run,
                    drag_to=drag_to,
                )
                pre_tap_thumb = (
                    await _grab_frame_thumb(r)
                    if wants_post_tap_frame_gate and not hasattr(r, "_pre_tap_thumb")
                    else None
                )
                await guarded_tap(
                    r,
                    guard,
                    v,
                    el,
                    str(planned.get("reason") or f"handle {screen}"),
                    dry_run=dry_run,
                    point=tuple(planned["point"]),
                    drag_to=drag_to,
                    state=state,
                    data_dir=data_dir,
                    allow_cancel=bool(planned.get("missing_delete_target") or planned.get("missing_upgrade_target") or planned.get("allow_cancel")),
                    card_reroll=bool(planned.get("card_reroll")),
                    prior_count=planned.get("prior_count"),
                    verified_retry=bool(planned.get("final_retry")),
                )
                # Update running deck/drink/consult state after live picks.
                if not dry_run:
                    tap_ts = float(getattr(r, "tapped_at", 0.0) or 0.0) if hasattr(r, "tapped_at") else 0.0
                    action_ts = _post_tap_ts(v.ts, tap_ts)
                    settle_s = _post_tap_settle_s(screen, report["recommendation"], planned, post_produce=state.post_produce)
                    if benign_settle_grace:
                        settle_s = max(settle_s, BENIGN_REPEAT_SETTLE_S)
                    _apply_post_tap_settle(r, settle_s)
                    if (report.get("recommendation") or {}).get("action") == "confirm_delete" and hasattr(r, "_pre_tap_thumb"):
                        r._pre_tap_thumb = None
                    if wants_post_tap_frame_gate:
                        ref_thumb = getattr(r, "_pre_tap_thumb", None)
                        if ref_thumb is None:
                            ref_thumb = pre_tap_thumb
                        gate_res = await _wait_frame_change_or_settle(
                            r,
                            ref_thumb=ref_thumb,
                            max_wait_s=FRAME_GATE_POST_TAP_MAX_S,
                            post_tap=True,
                        )
                        if gate_res is not None and hasattr(r, "_pre_tap_thumb"):
                            r._pre_tap_thumb = None
                    rec = report["recommendation"] or {}
                    rec_best = rec.get("best") if isinstance(rec.get("best"), dict) else {}
                    if screen == "event_choice" and (
                        rec.get("action") == "skip"
                        or _is_skip_control_text(str(planned.get("label") or ""))
                    ):
                        post_skip_transition = True
                    elif (
                        screen in ("popup_reward", "card_pick", "drink_pick", "upgrade_pick", "delete_pick", "event_choice")
                        or (
                            screen == "consult"
                            and (
                                rec.get("action") == "exit"
                                or rec_best.get("kind") in ("exit", "confirm_exit")
                            )
                        )
                        or (
                            screen == "setup_modal"
                            and rec.get("modal") in ("休み確認", "相談終了", "相談終了確認", "特別指導終了", "特別指導終了確認")
                        )
                    ):
                        post_action_transition = True
                    if screen == "popup_reward" and rec.get("action") == "start_victory_live":
                        post_final_mv_budget = True
                        state.post_produce = True
                    if screen == "week_schedule" and rec.get("activity"):
                        activity_schedule.sent(state, rec, action_ts)
                    if screen == "week_schedule" and rec.get("kind") in ("confirm_selected", "exam"):
                        state.week_confirm_pending = {"week": state.week, "ts": action_ts}
                        state._week_confirm_select_frames = 0
                    if (screen == "setup_wizard" and rec.get("action") == "start_produce"
                            and exact_idol(state.idol) and not state.campaign_origin):
                        state.campaign_origin = state.run_id
                        state.terminal_version = 1
                        setup_file = _loadout_path(loadout_arg, data_dir, idol=state.idol)
                        if setup_file:
                            try:
                                loaded_setup = json.loads(setup_file.read_text())
                                if isinstance(loaded_setup, dict) and state.setup_rental_verified:
                                    loaded_setup["rental_support"] = (
                                        dict(state.setup_rental_actual)
                                        if isinstance(state.setup_rental_actual, Mapping)
                                        else None
                                    )
                                state.terminal_setup = loaded_setup
                            except (OSError, ValueError):
                                state.terminal_setup = None
                    if screen == "setup_modal" and rec.get("modal") == "休み確認" and _clean(el.text) == "休む":
                        state.note_rest("rest")
                        state.week_completed = state.week
                    # Re-entry at SELECT has no prior pick. Only infer a class on an
                    # explicitly read, school-only week after a successful confirmation.
                    if (step_idx == 1 and screen == "week_schedule" and rec.get("kind") == "confirm_selected"
                            and state.difficulty == "legend" and report["parsed"].get("week") == state.week
                            and (produce_master.week_schedule(state.week) or {}).get("steps") == ["school"]):
                        state.note_school_week()
                    if (
                        screen == "setup_wizard"
                        and rec.get("action") == "setup_next"
                        and rec.get("step") in _SETUP_WIZARD_ADVANCE_STEPS
                    ):
                        state.setup_next_pending = (str(rec["step"]), action_ts)
                    elif screen == "setup_modal":
                        advancing_step = _setup_modal_advancing_step(rec, planned, state)
                        if advancing_step is not None:
                            state.setup_next_pending = (advancing_step, action_ts)
                    if (
                        screen == "setup_wizard"
                        and rec.get("action") == "setup_next"
                        and rec.get("step") in ("step2_support", "step3_memory")
                        and (report.get("parsed") or {}).get("preset")
                    ):
                        state.setup_next_stuck_on_preset[str(rec["step"])] = str(report["parsed"]["preset"])
                    elif screen == "setup_wizard" and (report.get("parsed") or {}).get("step") not in (
                        "step2_support",
                        "step3_memory",
                    ):
                        state.setup_next_stuck_on_preset.clear()
                    if screen not in ("consult", "drink_pick"):
                        state.pending_drink_replace = None
                    if screen != "drink_pick":
                        state.drink_cap_skip_pending = False
                    if screen == "card_pick" and rec.get("action") == "reroll_offer":
                        state.offer_rerolls_page += 1
                        state.pending_reroll = (action_ts, report["parsed"].get("rerolls_left"))
                        # Reserve the unknown-count budget until a known cancellation.
                        state.offer_rerolls_used += 1
                        await r.step(f"requested reroll ({(rec.get('reroll') or {}).get('reason', '')})")
                    elif screen == "card_pick" and rec.get("action") == "cancel_reroll":
                        state.offer_rerolls_used = max(0, state.offer_rerolls_used - 1)
                        await r.step("cancelled unverified reroll, keeping original offers")
                    elif screen == "card_pick" and rec.get("action") == "skip_card":
                        state.offer_rerolls_page = 0
                    elif screen == "card_pick" and rec.get("pick"):
                        act = rec.get("action")
                        tap_lbl = _clean(str((planned or {}).get("label") or ""))
                        is_confirm_tap = (
                            act == "confirm_card"
                            or _is_acquire_confirm_text(tap_lbl)
                            or any(tok in tap_lbl for tok in ("決定", "獲得する", "受け取る"))
                        )
                        if is_confirm_tap and not rec.get("legend"):
                            state.add_card(str(rec["pick"]))
                            state.offer_rerolls_page = 0
                    elif screen == "setup_modal" and rec.get("action") == "receive_legend":
                        if not legend_reward.already_received(state, str(rec["pick"])):
                            state.add_card(str(rec["pick"]))
                        state.offer_rerolls_page = 0
                    elif screen == "drink_pick":
                        act = rec.get("action")
                        if act in ("select_drink", "confirm_drink") or (not act and rec.get("replace_slot") is not None):
                            _remember_replacement(state, rec)
                        elif act in ("confirm_overflow", "replace_drink", "skip_drink", "confirm_skip_drink"):
                            state.pending_drink_replace = None
                        if act == "confirm_pitem" and rec.get("pick"):
                            state.add_item(rec["pick"])
                        if act == "skip_drink" and rec.get("reason") == "receive_blocked_by_cap":
                            state.drink_cap_skip_pending = True
                        elif act in ("confirm_skip_drink", "confirm_drink", "confirm_pitem", "confirm_overflow"):
                            state.drink_cap_skip_pending = False
                        if (
                            rec.get("resulting_drinks") is not None and rec.get("replace_slot") is None
                            and act not in (
                                "select_drink",
                                "select_drink_slot",
                                "select_overflow_drink",
                                "skip_drink",
                                "confirm_skip_drink",
                            )
                        ):
                            state.drinks = resolve.canonical_list(
                                "drink", [str(d) for d in rec["resulting_drinks"]], plan=state.resolve_plan(),
                            )[:produce_pick.DEFAULT_MAX_DRINK_SLOTS]
                    elif screen == "consult":
                        best_c = rec.get("best") or {}
                        bkind = best_c.get("kind")
                        if receipt := report["parsed"].get("training"):
                            if bkind in ("exit", "tap_customize_confirm"):
                                proof = "exit_scored" if bkind == "exit" and best_c.get("scored") else bkind
                                state.tokubetsu_pending_confirm = (proof, action_ts, state.p_points)
                            if bkind in ("select_custom_card", "tap_customize") and receipt.get("deck"):
                                state.deck = list(receipt["deck"])
                        if bkind in ("buy_card", "buy_drink", "tap_exchange", "confirm_exchange", "exit"):
                            _remember_replacement(state, best_c)
                        if bkind in ("buy_card", "buy_drink"):
                            state.consult_selected_target = dict(best_c, ts=action_ts, wait_frames=0)
                        elif bkind == "tap_exchange":
                            state.consult_pending_confirm = dict(best_c, ts=action_ts)
                            state.consult_selected_target = None
                        elif bkind == "confirm_exchange":
                            state.mark_consult_slot_bought(best_c.get("slot"))
                            if best_c.get("item_kind") == "buy_card" and best_c.get("target"):
                                state.add_card(str(best_c["target"]))
                            elif best_c.get("item_kind") == "buy_drink" and best_c.get("target"):
                                if len(state.drinks) < produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                                    state.drinks.append(
                                        resolve.canonical("drink", str(best_c["target"]), plan=state.resolve_plan()))
                            if isinstance(best_c.get("price"), int):
                                state.p_points = max(0, state.p_points - int(best_c["price"]))
                            state.consult_pending_confirm = None
                            state.consult_selected_target = None
                        elif bkind == "confirm_exit":
                            state.clear_consult_visit()
                        elif bkind == "cancel_exit_confirm":
                            state.tokubetsu_pending_confirm = None
                        elif bkind == "select_custom_card":
                            slot = best_c.get("slot")
                            state.tokubetsu_selected_slot = list(slot) if slot is not None else None
                            state.tokubetsu_target_card = (
                                str(best_c["target"]) if best_c.get("target") else None
                            )
                            state.tokubetsu_target_option = None
                            state.tokubetsu_pending_variant = None
                            state.tokubetsu_pending_cost = None
                            state.tokubetsu_stale_preview = False
                        elif bkind == "tap_customize":
                            if best_c.get("target"):
                                state.tokubetsu_target_card = str(best_c["target"])
                        elif bkind in ("select_custom_option", "tap_customize_confirm"):
                            if best_c.get("target"):
                                state.tokubetsu_target_card = str(best_c["target"])
                            state.tokubetsu_target_option = (
                                str(best_c["option"]) if best_c.get("option") else None
                            )
                            variant = best_c.get("variant")
                            state.tokubetsu_pending_variant = (
                                dict(variant) if isinstance(variant, Mapping) else None
                            )
                            cost = best_c.get("cost")
                            state.tokubetsu_pending_cost = (
                                int(cost) if isinstance(cost, int) else None
                            )
                            state.tokubetsu_stale_preview = False
                        elif bkind in ("cancel_unprovable_training", "cancel_superseded_training"):
                            state.tokubetsu_target_option = None
                            state.tokubetsu_pending_variant = None
                            state.tokubetsu_pending_cost = None
                            state.tokubetsu_stale_preview = False
                            state.tokubetsu_pending_confirm = None
                            state.training_authorization = None
                            state.training_cancel_authorization = None
                            state.training_execution = None
                        elif bkind == "cancel_custom_picker":
                            if (
                                not best_c.get("re_evaluate")
                                and state.tokubetsu_selected_slot is not None
                                and state.tokubetsu_selected_slot not in state.tokubetsu_tried_slots
                            ):
                                state.tokubetsu_tried_slots.append(list(state.tokubetsu_selected_slot))
                            state.tokubetsu_selected_slot = None
                            state.tokubetsu_target_card = None
                            state.tokubetsu_target_option = None
                            state.tokubetsu_pending_variant = None
                            state.tokubetsu_pending_cost = None
                            state.tokubetsu_stale_preview = False
                        elif bkind == "confirm_customize":
                            target_card = best_c.get("target") or state.tokubetsu_target_card
                            variant = best_c.get("variant") or state.tokubetsu_pending_variant
                            state._unreceipted_confirm_snap = {
                                "week": state.week,
                                "name": str(target_card) if target_card else "",
                                "p_points": state.p_points,
                                "custom_cards": {k: dict(v) for k, v in state.custom_cards.items()},
                                "custom_card_slots": {k: list(v) for k, v in state.custom_card_slots.items()},
                                "tokubetsu_customize_count": state.tokubetsu_customize_count,
                            }
                            if target_card and isinstance(variant, Mapping):
                                slot = state.tokubetsu_selected_slot
                                if slot and state.custom_card_slots.get(str(target_card)) != slot:
                                    state.custom_card_slots[str(target_card)] = list(slot)
                                    state.tokubetsu_customize_count += 1
                                elif not slot:
                                    state.tokubetsu_customize_count += 1
                                state.custom_cards[str(target_card)] = dict(variant)
                            cost = best_c.get("cost")
                            if not isinstance(cost, int):
                                cost = state.tokubetsu_pending_cost
                            if isinstance(cost, int):
                                state.p_points = max(0, state.p_points - int(cost))
                            state.tokubetsu_selected_slot = None
                            state.tokubetsu_target_card = None
                            state.tokubetsu_target_option = None
                            state.tokubetsu_pending_variant = None
                            state.tokubetsu_pending_cost = None
                        elif bkind in ("upgrade", "delete", "exit"):
                            state.consult_upgrade_request = dict(best_c, ts=action_ts) if bkind == "upgrade" else None
                            state.consult_delete_request = dict(best_c) if bkind == "delete" else None
                            state.consult_pending_confirm = None
                            state.consult_selected_target = None
                            state.tokubetsu_selected_slot = None
                            state.tokubetsu_target_card = None
                            state.tokubetsu_target_option = None
                            state.tokubetsu_pending_variant = None
                            state.tokubetsu_pending_cost = None
                    elif screen == "upgrade_pick":
                        record_picker_tap(state, screen, rec, planned)
                        if state.consult_upgrade_request:
                            from gk.agent import upgrade_receipt
                            upgrade_receipt.record(state, rec, action_ts)
                        elif rec.get("action") == "confirm_upgrade" and rec.get("upgrade"):
                            _reconcile_confirmed_upgrade(state, str(rec["upgrade"]))
                            state.consult_last_upgrade_slot = None
                        elif rec.get("slot") is not None:
                            state.consult_last_upgrade_slot = list(rec["slot"])
                        elif rec.get("action") == "cancel_upgrade":
                            state.consult_last_upgrade_slot = None
                            state.consult_skip_actions.add("upgrade")
                    elif screen == "delete_pick":
                        record_picker_tap(state, screen, rec, planned)
                        if rec.get("delete"):
                            phase = "modal" if rec.get("action") == "confirm_delete" else "preview"
                            state.pending_delete = (str(rec["delete"]), phase, action_ts)
                        elif rec.get("action") == "cancel_delete":
                            target = rec.get("target") or (state.consult_delete_request or {}).get("target")
                            had_request = state.consult_delete_request is not None
                            state.consult_delete_request = None
                            if had_request and target and rec.get("missing_target"):
                                state.mark_consult_target_unavailable("delete", target)
                            else:
                                state.consult_skip_actions.add("delete")
                    elif screen == "setup_modal" and rec.get("modal") == "スキルカード削除確認" and rec.get("delete"):
                        state.consult_delete_request = None
                        if state.delete_card(str(rec["delete"])):
                            state.consult_delete_count += 1
                            state.p_points -= rec["delete_cost"]
                    elif screen == "change_pick":
                        record_picker_tap(state, screen, rec, planned)
                        from gk.agent import card_change
                        card_change.remember(state, v, rec, ts=action_ts)
            else:
                if (
                    not dry_run
                    and screen not in ("unknown", "lesson_or_exam")
                    and hasattr(r, "tapped_at")
                    and not danger.dangerous
                    and not v.dialog
                    and not _has_system_interrupt_text(v)
                    and _has_loading_text(v)
                ):
                    no_tap_streak = 0
                    settling_streak = 0
                    loading_streak += 1
                    limit = (
                        UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES
                        if (state.post_produce or post_final_mv_budget)
                        else UNKNOWN_LOADING_MAX_RETRIES
                    )
                    event["wait_kind"] = "loading_overlay"
                    summary = str((report.get("screen_info") or {}).get("summary") or ((report.get("recommendation") or {}).get("best") or {}).get("reason") or screen)
                    if loading_streak >= limit:
                        state.status = "stopped"
                        state.guard_audit = list(guard.audit_log)
                        event["reason"] = f"Loading overlay limit reached ({loading_streak}/{limit}) · {summary}"
                    state.history.append(event)
                    save_run(data_dir, state, event)
                    await r.step(
                        f"step {step_idx}: waiting for loading overlay on {screen} "
                        f"({loading_streak}/{limit}): {summary}"
                    )
                    if loading_streak >= limit:
                        return f"stopped safely on loading overlay after {steps_taken} step(s)"
                    await _emit_produce_live(
                        r,
                        state,
                        active=True,
                        screen=screen,
                        step=step_idx,
                        recommendation=report["recommendation"],
                        planned_tap=report["planned_tap"],
                    )
                    _align_poll_ts(r, v)
                    if await _wait_frame_change_or_settle(r) is None:
                        await nap(r, UNKNOWN_LOADING_RETRY_SLEEP_S)
                    continue
                loading_streak = 0
                rec = report["recommendation"] or {}
                rec_action = str(rec.get("action") or "")
                if rec_action == "stop_idol_not_found":
                    req_idol = str(rec.get("requested_idol") or state.idol or "unknown")
                    req_plan = str(rec.get("requested_plan") or "")
                    stop_reason = str(rec.get("reason") or "not_found")
                    seen = [str(x) for x in (rec.get("seen_idols") or ())]
                    plan_suffix = f" ({req_plan})" if req_plan else ""
                    msg = (
                        f"stopped safely: requested idol 「{req_idol}」{plan_suffix} not found on step1_idol "
                        f"({stop_reason}; checked {len(seen)} idol(s))"
                    )
                    state.status = "stopped"
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await r.step(f"step {step_idx}: {msg}", "error")
                    return msg
                if rec_action == "stop_no_matching_preset":
                    step_name = str(rec.get("step") or screen)
                    stop_reason = str(rec.get("reason") or "no_valid_preset")
                    plan_name = str(rec.get("plan") or state.plan or "unknown")
                    checked = [str(p) for p in (rec.get("checked_presets") or ())]
                    checked_str = ", ".join(checked) if checked else str(rec.get("preset") or "none")
                    msg = (
                        f"stopped safely: no matching {plan_name} preset on {step_name} "
                        f"({stop_reason}); checked {len(checked) or 1} preset(s): {checked_str}"
                    )
                    state.status = "stopped"
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await r.step(f"step {step_idx}: {msg}", "error")
                    return msg
                if rec_action in ("stop_rental_target_not_found", "stop_rental_unverified"):
                    msg = f"stopped safely: {rec.get('reason') or rec_action}"
                    state.status = "stopped"
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await r.step(f"step {step_idx}: {msg}", "error")
                    return msg
                if rec_action in ("stop_challenge_items_missing", "stop_no_rental_card", "stop_unexpected_picker"):
                    msg = f"stopped safely on {rec.get('step') or screen}: {rec.get('reason') or rec_action}"
                    state.status = "stopped"
                    state.history.append(event)
                    state.guard_audit = list(guard.audit_log)
                    save_run(data_dir, state, event)
                    await r.step(f"step {step_idx}: {msg}", "error")
                    return msg
                if rec_action in _NO_TAP_INTENTIONAL_ACTIONS:
                    no_tap_streak = 0
                    settling_streak = 0
                    await r.step(f"step {step_idx}: screen={screen} has no planned tap ({rec_action})")
                else:
                    activity_wait = screen == "week_schedule" and rec.get("kind") == "wait_activity"
                    # A submitted action that is still settling is not a new
                    # decision. Re-read without reissuing its input.
                    settling = rec_action in _SETTLING_WAIT_ACTIONS
                    supply_entry_wait = (
                        screen == "popup_reward"
                        and any(c in _SUPPLY_GIFT_CUES for c in ((report.get("screen_info") or {}).get("cues") or ()))
                    )
                    passive_toast_wait = (
                        rec_action == "wait_reward_transition"
                        and rec.get("reason") in (
                            "passive P-item trigger toast",
                            "end-of-lesson support stat-up banner",
                            "support passive trigger toast",
                        )
                    )
                    is_wait_no_tap = activity_wait or settling or supply_entry_wait
                    if is_wait_no_tap:
                        settling_streak += 1
                        streak = settling_streak
                        limit = (
                            IN_PRODUCE_TRANSITION_MAX_RETRIES
                            if passive_toast_wait
                            else UNKNOWN_HUD_MAX_RETRIES
                        )
                    else:
                        no_tap_streak += 1
                        streak = no_tap_streak
                        limit = NO_PLANNED_TAP_MAX_STREAK
                    await r.step(
                        f"step {step_idx}: screen={screen} has no planned tap "
                        f"({streak}/{limit})"
                    )
                    if streak >= limit:
                        state.status = "stopped"
                        state.history.append(event)
                        state.guard_audit = list(guard.audit_log)
                        save_run(data_dir, state, event)
                        await r.step(
                            f"step {step_idx}: stopped safely: screen={screen} had no planned tap "
                            f"{limit} times",
                            "error",
                        )
                        return (
                            f"stopped safely: screen={screen} had no planned tap "
                            f"{limit} times"
                        )
                if not dry_run:
                    _align_poll_ts(r, v)
                    if rec_action == "wait_reward_transition":
                        if await _wait_frame_change_or_settle(r) is None:
                            await nap(r, SETTLE_FAST_S)
                    else:
                        await nap(
                            r,
                            SETTLE_MODERATE_S
                            if rec_action in ("wait_setup_transition", "wait_step4_challenge_panel")
                            else SETTLE_FAST_S,
                        )

            state.history.append(event)
            state.guard_audit = list(guard.audit_log)
            save_run(data_dir, state, event)
            await _emit_produce_live(
                r,
                state,
                active=True,
                screen=screen,
                step=step_idx,
                recommendation=report["recommendation"],
                planned_tap=report["planned_tap"],
            )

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
        if getattr(r, "clock", None) is not None:
            log.info("timing produce tail: %s", clock(r).line())
        try:
            await _emit_produce_live(r, state, active=False)
        except BaseException:
            pass


_ABANDON_NON_ABANDON_DESTRUCTIVE: tuple[str, ...] = (
    "メモリー削除",
    "メモリー変換",
    "メモリー売却",
    "メモリー破棄",
    "メモリーを破棄",
    "メモリーを変換",
    "メモリーを削除",
    "サポート変換",
    "サポートカード変換",
    "ピース変換",
    "アイテム売却",
    "一括変換",
    "一括削除",
    "アカウント削除",
    "データ削除",
    "データ初期化",
    "引き継ぎ解除",
    "おまかせ編成",
    "お仕事短縮",
)
_ABANDON_DISALLOWED_VERBS: tuple[str, ...] = ("削除", "変換", "売却", "初期化")
_ABANDON_SPEND_OR_CURRENCY_TERMS: tuple[str, ...] = (
    "ジュエル",
    "無償",
    "有償",
    "課金",
    "DMMポイント",
    "DMMPOINT",
    "決済",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "購入",
    "交換所",
    "AP回復",
    "APドリンク",
    "AP不足",
    "APが不足",
    "回復薬",
    "スタミナ回復",
    "行動力回復",
    "ガシャ",
    "ガチャ",
    "マニー",
    "コイン",
    "獲得量上昇",
    "短縮",
    "石消費",
    "石を消費",
    "石を使用",
    "石で",
    "￥",
    "¥",
)
_ABANDON_ACTIVE_SPEND_PHRASES: tuple[str, ...] = (
    "を消費",
    "消費して",
    "消費数",
    "消費量",
    "消費します",
    "チケット消費",
)
_ABANDON_PRICE_RE = re.compile(r"(?:\d[\d,]*\s*円|[¥￥]\s*\d)")
_ABANDON_STANDALONE_STONE_RE = re.compile(r"(?<![原宝])石(?![0-9])")


@lru_cache(maxsize=1)
def _menu_template_gray() -> Any:
    import cv2

    ref_path = Path(__file__).with_name("refs") / "menu.png"
    img = cv2.imread(str(ref_path), cv2.IMREAD_GRAYSCALE)
    return img


def _find_menu_icon_in_frame(frame: Any) -> El | None:
    """Locate the `menu` (`≡`) icon anywhere on `frame` via grayscale scaled template match."""
    import cv2

    tmpl = _menu_template_gray()
    if frame is None or tmpl is None or getattr(frame, "size", 0) == 0:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    h, w = gray.shape[:2]
    base_scale = w / 540.0
    best_score = 0.0
    best_box: tuple[float, float, float, float] | None = None
    for s in (0.95, 1.0, 1.05, 1.1, 1.15, 1.2):
        scale = base_scale * s
        mw = max(8, int(round(tmpl.shape[1] * scale)))
        mh = max(8, int(round(tmpl.shape[0] * scale)))
        if mw >= w or mh >= h:
            continue
        scaled = cv2.resize(tmpl, (mw, mh), interpolation=cv2.INTER_AREA)
        res = cv2.matchTemplate(gray, scaled, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        if score > best_score:
            best_score = float(score)
            best_box = (loc[0] / w, loc[1] / h, mw / w, mh / h)
    if best_score < 0.80 or best_box is None:
        return None
    return El("icon", best_box, "menu", score=round(best_score, 3)) if "score" in El.__dataclass_fields__ else El(
        "icon", best_box, "menu"
    )


def _joined_clean_text(v: View) -> str:
    return " ".join(_clean(e.text) for e in v.elements if _clean(e.text))


def _joined_compact_text(v: View) -> str:
    return re.sub(r"\s+", "", _joined_clean_text(v))


def _has_abandon_wording(v: View) -> bool:
    compact = _joined_compact_text(v)
    has_abandon = any(tok in compact for tok in ("あきらめ", "プロデュース中断", "リタイア")) or bool(
        re.search(r"中断しますか|中断する$", compact)
    )
    has_produce = ("プロデュース" in compact) or ("プロデュス" in compact) or ("進行中" in compact) or ("あきらめ" in compact)
    return has_abandon and has_produce


def _has_other_device_discard_confirm(v: View) -> El | None:
    """Match the cross-device active campaign discard dialog (`プロデュースデータの破棄` -> `開始する`)."""
    compact = _joined_compact_text(v)
    if (
        "プロデュースデータの破棄" not in compact
        or "他の端末でプレイ中のプロデュースデータ" not in compact
        or "破棄してプロデュースを開始しますか" not in compact
    ):
        return None
    if _has_spend_or_currency_terms(v) is not None:
        return None
    has_cancel = any(
        e.kind == "button" and any(c in _clean(e.text) for c in ("キャンセル", "いいえ"))
        for e in v.elements
    )
    if not has_cancel:
        return None
    return next(
        (
            e
            for e in v.elements
            if e.kind == "button" and e.state != "dim" and _clean(e.text) == "開始する"
        ),
        None,
    )


def _has_spend_or_currency_terms(v: View) -> str | None:
    """Return the matched spend/currency/non-abandon-destructive token on `v`, or None when clean."""
    for e in v.elements:
        raw = e.text or ""
        ct = _clean(raw)
        if not ct:
            continue
        for tok in _ABANDON_SPEND_OR_CURRENCY_TERMS:
            if tok in ct:
                return f"{tok} ({raw!r})"
        if _ABANDON_PRICE_RE.search(raw):
            return f"price ({raw!r})"
        for tok in _ABANDON_ACTIVE_SPEND_PHRASES:
            if tok in ct:
                return f"{tok} ({raw!r})"
        if _ABANDON_STANDALONE_STONE_RE.search(ct):
            return f"石 ({raw!r})"
        for tok in _ABANDON_NON_ABANDON_DESTRUCTIVE:
            if tok in ct:
                return f"{tok} ({raw!r})"
        for verb in _ABANDON_DISALLOWED_VERBS:
            if verb in ct:
                return f"{verb} ({raw!r})"
    return None


def _check_abandon_frame_safety(v: View) -> DangerReport:
    """Run `produce_guard.classify_danger(v)` and abort on any non-abandon danger."""
    from gk.agent import produce_guard
    from gk.agent.actions import Failed

    joined = _joined_clean_text(v)
    if "獲得量上昇" in joined:
        raise Failed("produce-abandon aborted: boost_item (獲得量上昇) detected on screen")
    compact = _joined_compact_text(v)
    for bad in _ABANDON_NON_ABANDON_DESTRUCTIVE:
        if bad in compact:
            raise Failed(f"produce-abandon aborted on non-abandon destructive screen ({bad})")

    report = produce_guard.classify_danger(v)
    if not report.dangerous:
        return report

    non_abandon_cats = [c for c in report.categories if c != "destructive_action"]
    if non_abandon_cats:
        raise Failed(
            f"produce-abandon aborted on dangerous screen ({', '.join(report.categories)}): "
            f"{report.screen_summary}"
        )

    for m in report.matches:
        combined = _clean(f"{m.pattern} {m.matched_text}")
        if any(bad in combined for bad in (*_ABANDON_NON_ABANDON_DESTRUCTIVE, *_ABANDON_DISALLOWED_VERBS)):
            raise Failed(
                f"produce-abandon aborted on non-abandon destructive action "
                f"({m.pattern}: {m.matched_text!r})"
            )
        if any(subj in combined for subj in ("サポート", "ピース", "アカウント")):
            raise Failed(
                f"produce-abandon aborted on destructive account/inventory match "
                f"({m.pattern}: {m.matched_text!r})"
            )

    if not (_has_abandon_wording(v) or _has_other_device_discard_confirm(v) is not None):
        raise Failed(
            f"produce-abandon aborted on destructive_action without explicit abandon wording: "
            f"{report.screen_summary}"
        )
    if bad := _has_spend_or_currency_terms(v):
        raise Failed(f"produce-abandon aborted due to spend/currency term {bad} on abandon screen")
    return report


def _find_home_produce_controls(v: View) -> tuple[El | None, El | None]:
    """Return `(active_produce_el, plain_produce_el)` on Home without hardcoded tap coordinates."""
    candidates = [
        e
        for e in v.elements
        if e.kind in ("button", "text")
        and 0.20 <= e.centre[0] <= 0.80
        and 0.65 <= e.centre[1] <= 0.90
        and like(e.text, "プロデュース")
    ]
    if not candidates:
        return None, None
    # Prefer button over text if both match at the same spot.
    candidates.sort(key=lambda e: (e.kind != "button", -len(_clean(e.text))))
    main_el = candidates[0]
    mc = _clean(main_el.text)
    week_nearby = any(
        (re.search(r"\d+(?:/\d+)?週目", _clean(el.text)) or "プロデュース中" in _clean(el.text) or "プロデュス中" in _clean(el.text))
        and abs(el.centre[0] - main_el.centre[0]) < 0.28
        and abs(el.centre[1] - main_el.centre[1]) < 0.16
        for el in v.elements
        if el.kind in ("button", "text")
    )
    if "中" in mc or week_nearby:
        return main_el, None
    return None, main_el


def _is_bare_home_for_abandon(v: View) -> bool:
    if not v.is_home:
        return False
    return not any(
        _clean(e.text) in ("再開する", "あきらめる", "プロデュースをあきらめる", "プロデュース再開")
        for e in v.elements
        if e.kind == "button"
    )


def _find_abandon_action_button(v: View) -> El | None:
    """Find an explicit abandon button (`あきらめる` / `プロデュースをあきらめる` / `中断する` / `リタイア`)."""
    exact_labels = ("プロデュースをあきらめる", "あきらめる", "中断する", "リタイア")
    for el in v.elements:
        if el.kind != "button" or el.state == "dim":
            continue
        ct = _clean(el.text)
        if not ct or "ますか" in ct or "?" in el.text or "？" in el.text:
            continue
        if any(lbl in ct for lbl in exact_labels):
            return el
    for el in v.elements:
        if el.kind != "button" or el.state == "dim":
            continue
        ct = _clean(el.text)
        if not ct or "ますか" in ct or "?" in el.text or "？" in el.text:
            continue
        if like(el.text, "あきらめる"):
            return el
    for el in v.elements:
        if el.kind != "text":
            continue
        ct = _clean(el.text)
        if ct in exact_labels:
            return el
    return None


def _find_resume_button(v: View) -> El | None:
    for el in v.elements:
        if el.kind != "button" or el.state == "dim":
            continue
        ct = _clean(el.text)
        if ct in ("再開する", "再開") or ("再開" in ct and "プロデュース再開" not in ct):
            return el
    return None


def _find_abandon_confirm_button(v: View) -> El | None:
    """Return the confirm button ONLY when an explicit abandon confirmation dialog is open and clean."""
    if _find_resume_button(v) is not None:
        return None
    if _has_spend_or_currency_terms(v) is not None:
        return None
    if discard_start := _has_other_device_discard_confirm(v):
        return discard_start
    compact = _joined_compact_text(v)
    has_abandon = any(tok in compact for tok in ("あきらめ", "プロデュース中断", "リタイア")) or bool(
        re.search(r"中断しますか|中断する$", compact)
    )
    has_produce = ("プロデュース" in compact) or ("プロデュス" in compact) or ("進行中" in compact)
    if not (has_abandon and has_produce):
        return None
    has_cancel = any(
        e.kind == "button" and any(c in _clean(e.text) for c in ("キャンセル", "いいえ"))
        for e in v.elements
    )
    dlg_title = _clean(v.dialog.text) if v.dialog else ""
    if v.dialog and ("メニュー" in dlg_title or "MENU" in dlg_title.upper()):
        return None
    is_non_menu_dialog = bool(v.dialog)
    has_prompt = is_non_menu_dialog or has_cancel or any(
        tok in compact for tok in ("ますか", "よろしいですか", "中断確認", "あきらめる確認", "破棄確認")
    )
    if not has_prompt:
        return None

    # Explicit abandon confirm buttons first, then OK/はい/決定 ONLY under all checks above.
    if btn := _find_abandon_action_button(v):
        if v.dialog and btn.box[1] < v.dialog.box[1]:
            pass
        elif has_cancel or is_non_menu_dialog or any(tok in compact for tok in ("ますか", "よろしいですか", "破棄")):
            return btn
    if btn := next(
        (
            e
            for e in v.elements
            if e.kind == "button"
            and e.state != "dim"
            and _clean(e.text) == "破棄する"
        ),
        None,
    ):
        return btn
    for target in ("OK", "はい", "決定する", "決定"):
        for el in v.elements:
            if el.kind != "button" or el.state == "dim":
                continue
            ct = _clean(el.text)
            if ct.upper() == target:
                if v.dialog and el.box[1] < v.dialog.box[1]:
                    continue
                return el
    return None


async def produce_abandon(r: Run) -> str:
    """Opt-in (`confirm=1`) guarded flow to abandon an active produce campaign and return to Home."""
    from gk.agent.actions import Failed, _is_completion_screen, _is_waiting_screen

    confirm = str(r.args.get("confirm", "0"))
    if confirm != "1":
        await r.step("refused produce-abandon: confirm!=1 (no taps sent)", "error")
        raise Failed("produce-abandon refused: pass confirm=1 to abandon an active produce campaign")

    confirmed_abandon = False
    confirm_retries = 0
    no_action_streak = 0
    wait_streak = 0

    for step_idx in range(1, 35):
        v = await r.scene(what="screen for produce-abandon")
        if _is_loading_or_transition_scene(v) or _is_waiting_screen(v):
            wait_streak += 1
            if wait_streak > 25:
                raise Failed(f"produce-abandon timed out waiting on transition/loading ({v.name})")
            _align_poll_ts(r, v)
            await asyncio.sleep(0.8)
            continue
        wait_streak = 0

        _check_abandon_frame_safety(v)

        if confirm_btn := _find_abandon_confirm_button(v):
            if confirmed_abandon and confirm_retries >= 2:
                raise Failed(f"produce-abandon confirmation did not leave dialog ({v.name})")
            if bad := _has_spend_or_currency_terms(v):
                raise Failed(f"produce-abandon refused confirmation due to spend/currency term {bad}")
            no_action_streak = 0
            if confirmed_abandon:
                confirm_retries += 1
            confirmed_abandon = True
            await r.step(f"step {step_idx}: verified explicit abandon confirmation dialog ({v.name})")
            await r.tap(confirm_btn, "confirm abandoning active produce campaign")
            continue

        if confirmed_abandon:
            if not _is_bare_home_for_abandon(v):
                await r.step(f"step {step_idx}: clearing post-abandon screen via home() ({v.name})")
                v = await r.home()
                _check_abandon_frame_safety(v)
            active_btn, plain_btn = _find_home_produce_controls(v)
            if active_btn is not None or any(
                re.search(r"\d+(?:/\d+)?週目", _clean(el.text))
                or "プロデュース中" in _clean(el.text)
                or "プロデュス中" in _clean(el.text)
                for el in v.elements
            ):
                raise Failed(f"produce-abandon returned to Home, but active produce still appears ({v.name})")
            if not v.is_home or plain_btn is None:
                raise Failed(f"produce-abandon could not verify plain プロデュース on Home ({v.name})")
            return f"abandoned active produce; verified Home shows {plain_btn.text!r}"

        if resume_btn := _find_resume_button(v):
            no_action_streak = 0
            if abandon_btn := _find_abandon_action_button(v):
                if bad := _has_spend_or_currency_terms(v):
                    raise Failed(f"produce-abandon aborted on resume modal due to {bad}")
                await r.tap(abandon_btn, "abandon active produce from resume modal")
            else:
                await r.tap(resume_btn, "resume active produce to access in-produce menu")
            continue

        if abandon_btn := _find_abandon_action_button(v):
            no_action_streak = 0
            if bad := _has_spend_or_currency_terms(v):
                raise Failed(f"produce-abandon aborted on menu due to {bad}")
            await r.tap(abandon_btn, "select abandon in produce menu")
            continue

        if _is_bare_home_for_abandon(v):
            no_action_streak = 0
            active_btn, plain_btn = _find_home_produce_controls(v)
            if active_btn is not None:
                await r.tap(active_btn, "open active produce campaign on Home")
                await asyncio.sleep(0.8)
                continue
            if plain_btn is not None and not any(
                re.search(r"\d+(?:/\d+)?週目", _clean(el.text)) for el in v.elements
            ):
                return f"no active produce on Home (plain {plain_btn.text!r})"
            raise Failed("on Home, but could not find プロデュース or プロデュース中 control")

        if _is_completion_screen(v) or (
            not v.dialog and inspect_produce_screen(v).kind in ("scenario_select", "setup_wizard")
        ):
            await r.step(f"step {step_idx}: returning to Home via home() ({v.name})")
            v = await r.home()
            _check_abandon_frame_safety(v)
            active_btn, plain_btn = _find_home_produce_controls(v)
            if active_btn is None and plain_btn is not None:
                return f"returned to Home; verified Home shows {plain_btn.text!r}"
            continue

        menu_el = v.find("menu", ("icon",))
        if menu_el is None and hasattr(r, "frame"):
            menu_el = _find_menu_icon_in_frame(await r.frame())
        if menu_el is not None:
            no_action_streak = 0
            await r.tap(menu_el, "open in-produce menu")
            continue

        if tap_next := _find_tap_to_next_el(v):
            no_action_streak = 0
            await r.tap(tap_next, "advance produce prompt toward schedule/menu")
            continue

        if v.dialog and not (_has_abandon_wording(v) or _has_other_device_discard_confirm(v) is not None):
            close_btn = next(
                (b for b in v.dialog_buttons() if like(b.text, "閉じる") or like(b.text, "キャンセル")),
                None,
            )
            if close_btn is not None:
                no_action_streak = 0
                await r.tap(close_btn, f"close non-abandon dialog 「{v.dialog.text}」")
                continue

        no_action_streak += 1
        if no_action_streak >= 4:
            raise Failed(f"produce-abandon stopped: no recognized abandon/menu/home control on {v.name}")
        _align_poll_ts(r, v)
        await asyncio.sleep(0.8)

    raise Failed("produce-abandon exceeded maximum steps without reaching Home")


def procedures(make, param) -> list:
    """Register `produce-scout`, `produce-play`, `produce-abandon`, and `produce-memory` with `gk-actions`."""
    from gk.agent import memory_finish

    return [
        make(
            "produce-scout",
            "Scout current produce screen (read-only)",
            produce_scout,
            (
                param("deals", "Coupled deals for card/drink ranking", "16", ("8", "16", "32")),
                param("idol", "Idol (auto-detects plan & stat bias)", "", options=road.known_idols),
                param("plan", "Plan override (blank: auto from idol or センス)", "", ("", *PLANS)),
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
                param("plan", "Plan override (blank: auto from idol or センス)", "", ("", *PLANS)),
                param("max_steps", "Maximum state-machine steps", str(DEFAULT_PRODUCE_STEPS)),
                param("deals", "Coupled deals for card/drink ranking", "16", ("8", "16", "32")),
                param("think", "Battle search seconds per play", "1", ("0.5", "1", "2")),
                param("resume_campaign", "Verify the latest map or reward by exact run ID (optional)", ""),
                param("resume_shop", "Verify a saved shop receipt in produce/reviews (optional)", ""),
                param("resume_exam", "Verify the latest interrupted exam by exact run ID (optional)", ""),
                param("resume_lesson", "Continue the latest interrupted lesson by exact run ID (optional)", ""),
                param("target_preset", "The one formation it edits", "20", ("20",)),
                param("loadout", "Slot 20: auto (newest matching $GK_DATA/produce/loadout*.json), a report path, or keep",
                      "auto"),
                param(
                    "memory",
                    "Post-produce memory flow: reroll (auto 再生成+compare+Home), finish (keep Memory A & Home), pause (stop on memory flow)",
                    "reroll",
                    ("reroll", "finish", "pause"),
                ),
            ),
        ),
        make(
            "produce-abandon",
            "Abandon an active produce campaign (opt-in confirm=1)",
            produce_abandon,
            (
                param("confirm", "1: confirm abandoning active produce; 0: refuse without tapping", "0", ("0", "1")),
            ),
        ),
        make(
            "produce-memory",
            "Finish produce memory selection, guarded 再生成 reroll, and return Home",
            memory_finish.produce_memory,
            (
                param(
                    "mode",
                    "reroll: photo→Memory A→guarded 再生成→pause; choose: lock choice & return Home; auto: full reroll+compare+Home; finish: keep Memory A & Home",
                    "reroll",
                    ("reroll", "choose", "auto", "finish"),
                ),
                param(
                    "pick",
                    "For mode=choose: auto (EV + ステージ tiebreaker), before (再生成前), after (再生成後), or current",
                    "current",
                    ("current", "auto", "before", "after"),
                ),
                param("photo_index", "1-based sorted 自動撮影 cell to select", "6"),
                param("plan", "Optional produce plan for EV scoring (センス/ロジック/アノマリー)", ""),
                param("idol", "Optional idol name for EV scoring (e.g. 葛城リーリヤ【白線】)", ""),
            ),
        ),
    ]
