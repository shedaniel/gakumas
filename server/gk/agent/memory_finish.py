"""Guarded end-of-produce memory photo selection, reroll (再生成), and finish flow.

Handles the post-final-exam Memory pipeline without hardcoded pixel coordinates:
- `mode=reroll`: picks a sorted `自動撮影` thumbnail, confirms `メモリーフォト保存確認`,
  recovers via `r.home()` + re-entering `プロデュース中` if a daily reset (`日付変更`)
  triggers, generates Memory A, captures `/tmp/memory_a.jpg` + OCR dump (including
  scrolled `アビリティ` and optional `ステージ` tab), opens `再生成`, runs a strict
  spend/danger guard on the confirmation modal (allowing ONLY `無料`, `マニー`, or
  `メモリー再抽選/再生成チケット` with zero `ジュエル`/real-money/AP/destructive cues;
  cancelling & aborting immediately otherwise), captures Memory B (`/tmp/memory_b.jpg`
  + OCR dump), and pauses cleanly on the `再生成前`/`再生成後` selection screen (or
  post-reroll detail screen) for quantitative evaluation.
- `mode=choose`: selects `before` (`再生成前`), `after` (`再生成後`), or `current`
  with full spend/danger verification, advances through `獲得アイテム`/`プロデュース完了`
  to Home (`r.home()`), and verifies plain `プロデュース` (no `プロデュース中`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2

from gk.agent import account_guard, contest, day_reset, farm, produce_guard, road
from gk.agent.scene import El, View, fix_ocr, like, norm

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.agent.memory_finish")

ARTIFACT_DIR = Path("/tmp")

_PHOTO_BADGE_TOKENS: tuple[str, ...] = ("自動撮影", "自動摄影", "自動撮景", "自動摄量")
_HARD_FORBIDDEN_REROLL_TOKENS: tuple[str, ...] = (
    "ジュエル",
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "課金",
    "有償",
    "DMM",
    "決済",
    "AP回復",
    "APドリンク",
    "回復薬",
    "スタミナ回復",
    "ガシャ",
    "ガチャ",
    "ショップ",
    "購入",
    "交換所",
    "メモリー変換",
    "メモリー削除",
    "メモリー売却",
    "サポート変換",
    "一括変換",
    "一括削除",
    "破棄",
    "削除",
    "変換",
    "売却",
    "初期化",
)
_CONFIRM_FORBIDDEN_TOKENS: tuple[str, ...] = (
    "無償",
    "チケット",
)
_HARD_FORBIDDEN_CATEGORIES: frozenset[str] = frozenset({
    "jewel_spend",
    "ap_refill",
    "real_money",
    "gacha",
    "destructive_action",
    "boost_item",
})
_PRICE_RE = re.compile(r"(?:[¥￥$]\s*[1-9]\d{0,5}|[1-9]\d{0,5}\s*円|\b(?:JPY|USD)\s*[1-9]\d*)", re.IGNORECASE)
_STANDALONE_STONE_RE = re.compile(r"(?:^|[^\u4E00-\u9FFF])石(?:$|[^\u4E00-\u9FFF%％/／])")
_STANDALONE_AP_RE = re.compile(r"(?<![A-Za-z])AP(?![A-Za-z])")
_TAP_NEXT_TOKENS: tuple[str, ...] = ("TAPで次", "タップで次", "タップして次", "TAPTONEXT")


_OCR_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("変换", "変換"),
    ("ー覧", "一覧"),
)
# Normalize PaddleOCR confusions on `体力` (`体`↔`休`, kanji `力`↔katakana `カ`)
# only in stamina-specific battle/ability phrases (never touching e.g. `全体カード`).
_STAMINA_OCR_RE = re.compile(
    r"(?<=消費)[体休][力カ]"
    r"|[体休][力カ](?=を?消費|回復)"
    r"|(?<=最大)[体休][力カ]"
)
_EXPLICIT_CARD_EFFECT_COST_RE = re.compile(
    r"(?:消費[体休][力カ]?"
    r"|(?:固定[体休][力カ]|[体休][力カ]|元気|やる気|好印象|集中|絶?好調|全力値|指針)を?消費(?:\s*\d+)?)"
)
_GARBLED_CARD_COST_RE = re.compile(
    r"(?<![0-9])(?![を石枚個円トルー])[\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FF]消費\s*\d{1,2}"
    r"(?!\d|個|円|枚|して|します|する|で|に|の|[pP][tT]?)"
)
_BARE_CARD_AREA_COST_RE = re.compile(
    r"(?<![0-9A-Za-z\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FFー])消費\s*\d{1,2}"
    r"(?!\d|個|円|枚|して|します|する|で|に|の|[pP][tT]?)"
)
_SPEND_VERB_TOKENS: tuple[str, ...] = ("消費して", "消費します", "消費する")


def _clean(text: str) -> str:
    cleaned = norm(fix_ocr(text or ""))
    for src, dst in _OCR_REPLACEMENTS:
        if src in cleaned:
            cleaned = cleaned.replace(src, dst)
    return _STAMINA_OCR_RE.sub("体力", cleaned)


def _strip_card_effect_cost_cues(comp: str) -> str:
    """Strip in-battle skill-card cost text (e.g. `消費体力`, `やる気消費4`, `书消費3`) before modal-cue checks."""
    out = _EXPLICIT_CARD_EFFECT_COST_RE.sub("", comp)
    return _GARBLED_CARD_COST_RE.sub("", out)


def _strip_confirm_card_area_cost_cues(comp: str) -> str:
    """Strip skill-card cost text inside the dimmed card-description area above `メモリー確定確認`."""
    out = _strip_card_effect_cost_cues(comp)
    return _BARE_CARD_AREA_COST_RE.sub("", out)


def _all_texts(v: View) -> list[str]:
    return [_clean(e.text) for e in v.elements if _clean(e.text)]


def _joined(v: View) -> str:
    return " ".join(_all_texts(v))


def _compact(v: View) -> str:
    return re.sub(r"\s+", "", _joined(v))


def _is_loading_or_waiting(v: View) -> bool:
    from gk.agent.actions import _is_waiting_screen

    if _is_waiting_screen(v):
        return True
    comp = _compact(v).upper()
    if any(tok in comp for tok in ("LOADING", "CONNECTING", "メモリー生成中", "生成中")):
        if not any(b.state == "primary" for b in v.all("button")):
            return True
    return False


def _is_daily_reset_or_title(v: View) -> bool:
    if day_reset.interruption(v) or day_reset.is_title(v):
        return True
    comp = _compact(v).upper()
    if v.find("タイトルへ", ("button", "text")):
        return True
    return any(
        tok in comp
        for tok in (
            "日付変更",
            "日付が変わりました",
            "データ更新",
            "デタ更新",
            "通信エラー",
            "ログインボーナス",
            "LOGINBONUS",
            "TAPTOSTART",
            "タップしてスタート",
            "タップでスタート",
        )
    )


def is_photo_select_screen(v: View) -> bool:
    if v.dialog:
        return False
    comp = _compact(v)
    if "メモリーにするフォト" in comp or "このフォトをアルバムに保存" in comp:
        return True
    return len(find_photo_cells(v)) >= 2 and ("端末保存" in comp or "アルバム保存" in comp)


def _photo_grid_y_bounds(v: View) -> tuple[float, float]:
    """Derive vertical bounds of the photo thumbnail grid from detected header/footer anchors."""
    top_anchors = [
        e.box[1] + e.box[3]
        for e in v.elements
        if any(tok in _clean(e.text) for tok in ("メモリーにするフォト", "このフォトをアルバムに保存"))
    ]
    bot_anchors = [
        e.box[1]
        for e in v.elements
        if _clean(e.text) in ("端末保存", "アルバム保存", "次へ", "決定", "決定する")
    ]
    y_min = max(top_anchors) if top_anchors else 0.0
    y_max = min(bot_anchors) if bot_anchors else 1.0
    if y_max <= y_min:
        return 0.0, 1.0
    return y_min, y_max


def find_photo_cells(v: View) -> list[tuple[El, tuple[float, float]]]:
    """Locate sorted `(badge_el, tap_point)` pairs for `自動撮影` photo thumbnails without fixed coords."""
    y_min, y_max = _photo_grid_y_bounds(v)
    raw: list[El] = []
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        ct = _clean(e.text)
        if not ct:
            continue
        if any(tok in ct for tok in _PHOTO_BADGE_TOKENS) or (
            ("自動撮" in ct or "自動摄" in ct) and y_min <= e.centre[1] <= y_max
        ):
            raw.append(e)

    # Deduplicate overlapping button+text detections on the same corner pill.
    deduped: list[El] = []
    for e in sorted(raw, key=lambda el: (el.kind != "text", el.box[1], el.box[0])):
        if any(
            abs(e.centre[0] - kept.centre[0]) < 0.08 and abs(e.centre[1] - kept.centre[1]) < 0.04
            for kept in deduped
        ):
            continue
        deduped.append(e)

    if not deduped:
        return []

    # Group into visual rows using y-proximity so slight OCR y jitter stays in row order.
    by_y = sorted(deduped, key=lambda el: (el.box[1], el.box[0]))
    rows: list[list[El]] = []
    for e in by_y:
        if not rows or abs(e.box[1] - rows[-1][0].box[1]) > 0.045:
            rows.append([e])
        else:
            rows[-1].append(e)
    for row in rows:
        row.sort(key=lambda el: el.box[0])
    ordered = [e for row in rows for e in row]

    # Derive grid column/row pitches from detected badge anchors.
    dxs = [
        b.box[0] - a.box[0]
        for row in rows
        for a, b in zip(row, row[1:])
        if b.box[0] - a.box[0] > 0.12
    ]
    dys = [
        r2[0].box[1] - r1[0].box[1]
        for r1, r2 in zip(rows, rows[1:])
        if r2[0].box[1] - r1[0].box[1] > 0.04
    ]
    dx = sorted(dxs)[len(dxs) // 2] if dxs else None
    dy = sorted(dys)[len(dys) // 2] if dys else None

    out: list[tuple[El, tuple[float, float]]] = []
    for badge in ordered:
        bx, by, bw, bh = badge.box
        if dx is not None and dy is not None:
            tx = bx + bw - 0.45 * dx
            ty = by + 0.45 * dy
        else:
            tx = bx - 0.30 * bw
            ty = by + 1.60 * bh
        tx = round(max(0.03, min(0.97, tx)), 4)
        ty = round(max(0.03, min(0.97, ty)), 4)
        out.append((badge, (tx, ty)))
    return out


def is_photo_save_confirm(v: View) -> bool:
    comp = _compact(v)
    return (
        produce_guard.has_memory_photo_save_prompt(comp)
        and _find_button(v, ("決定", "決定する")) is not None
    )


def is_memory_generate_screen(v: View) -> bool:
    if v.dialog or _is_memory_confirm_modal(v) or _find_cancel_button(v) is not None:
        return False
    joined = _joined(v)
    comp = _compact(v)
    if any(tok in _strip_card_effect_cost_cues(comp) for tok in _MODAL_CUE_TOKENS):
        return False
    if any(tok in comp for tok in _HARD_FORBIDDEN_REROLL_TOKENS):
        return False
    if _PRICE_RE.search(joined) or _STANDALONE_STONE_RE.search(comp) or _STANDALONE_AP_RE.search(comp):
        return False
    if produce_guard.classify_danger(v).dangerous:
        return False
    gen = _find_generate_control(v)
    return gen is not None and ("メモリー生成" in comp or "MEMORY" in comp.upper() or "メモリー" in comp)


_PASSIVE_MEMORY_CONVERT_SUBSTR_DISQUALIFIERS: tuple[str, ...] = (
    "変換確認",
    "メモリー変換確認",
    "変換しますか",
    "変換する",
    "変換して",
    "確認",
    "ますか",
    "一括変換",
    "一括削除",
    "削除",
    "売却",
    "破棄",
    "初期化",
    "キャンセル",
    "いいえ",
    "閉じる",
    "戻る",
    "決定",
    "購入",
    "ジュエル",
    "ガシャ",
    "ガチャ",
    "AP回復",
    "課金",
    "有償",
    "決済",
    "ショップ",
    "交換所",
    "リタイア",
    "あきらめる",
    "諦める",
    *_SPEND_VERB_TOKENS,
)
_PASSIVE_MEMORY_CONVERT_EXACT_DISQUALIFIERS: frozenset[str] = frozenset({
    "OK",
    "はい",
    "実行",
})


def _is_pixel_box(box: tuple[float, float, float, float]) -> bool:
    return max(abs(c) for c in box) > 1.5


def _is_passive_memory_convert_item(
    text: str,
    kind: str,
    state: str,
    box: tuple[float, float, float, float] | None,
) -> bool:
    """True only for the passive non-primary `メモリー変換` pill below the top bar."""
    if _clean(text) != "メモリー変換":
        return False
    if kind not in ("button", "text") or state == "primary":
        return False
    if box is None:
        return False
    return box[1] >= (115.0 if _is_pixel_box(box) else 0.12)


def _is_verified_memory_result_items(
    items: Sequence[tuple[str, str, str, tuple[float, float, float, float] | None]],
) -> bool:
    """True only on a verified, dialogless generated-memory result screen with safe anchors.

    Requires:
    - Zero dialog items and zero modal/confirm/cancel/danger/destructive disqualifiers.
    - Every `メモリー変換` / `変換` item on screen is strictly passive (non-primary `button`/`text`
      below the top bar and strictly above the `プロデュース`/`ステージ` tab row).
    - Both `プロデュース` and `ステージ` tabs on the same horizontal row.
    - At least one bottom footer anchor (`次へ`/`次`/`次ヘ` or `再生成` below the tab row, or
      `メモリー一覧` normalized from `メモリーー覧`).
    """
    prod_ys: list[tuple[float, bool]] = []
    stage_ys: list[tuple[float, bool]] = []
    convert_ys: list[tuple[float, bool]] = []
    footer_candidates: list[tuple[str, tuple[float, float, float, float] | None]] = []
    has_memory_list = False

    for text, kind, state, box in items:
        if kind == "dialog":
            return False
        ct = _clean(text)
        if not ct:
            continue
        ct_upper = ct.upper()
        if ct_upper in _PASSIVE_MEMORY_CONVERT_EXACT_DISQUALIFIERS:
            return False
        if any(bad in ct_upper for bad in _PASSIVE_MEMORY_CONVERT_SUBSTR_DISQUALIFIERS):
            return False
        if "変換" in ct:
            if not _is_passive_memory_convert_item(text, kind, state, box):
                return False
            assert box is not None
            convert_ys.append((box[1], _is_pixel_box(box)))
            continue
        if kind in ("button", "text") and box is not None:
            if ct == "プロデュース":
                prod_ys.append((box[1], _is_pixel_box(box)))
            elif ct == "ステージ":
                stage_ys.append((box[1], _is_pixel_box(box)))
        if "メモリー一覧" in ct:
            has_memory_list = True
        if ct in ("次へ", "次", "次ヘ", "再生成"):
            footer_candidates.append((ct, box))

    if not prod_ys or not stage_ys:
        return False

    tab_pair: tuple[float, bool] | None = None
    for py, p_px in prod_ys:
        for sy, s_px in stage_ys:
            if p_px != s_px:
                continue
            tol = 60.0 if p_px else 0.06
            if abs(py - sy) <= tol:
                tab_pair = (min(py, sy), p_px)
                break
        if tab_pair is not None:
            break
    if tab_pair is None:
        return False

    tab_y, tab_is_px = tab_pair
    for cy, c_px in convert_ys:
        if c_px != tab_is_px or cy >= tab_y:
            return False

    return has_memory_list or any(
        box is not None and _is_pixel_box(box) == tab_is_px and box[1] > tab_y
        for _ct, box in footer_candidates
    )


def is_memory_result_screen(v: View) -> bool:
    """True on a verified, dialogless generated-memory result screen."""
    if v.dialog:
        return False
    items = [(e.text or "", e.kind, e.state or "", e.box) for e in v.elements]
    return _is_verified_memory_result_items(items)


def sanitize_passive_memory_convert_items(
    items: list[tuple[str, str, str, tuple[float, float, float, float] | None]],
) -> list[tuple[str, str, str, tuple[float, float, float, float] | None]]:
    """Omit passive `メモリー変換` items on a verified generated-memory result screen before Rust guard checks.

    Strictly fail-closed: returns `items` unchanged if any dialog, confirm/cancel control,
    active/primary/top-bar `メモリー変換`, or missing generated-memory structural anchor is present.
    Never called on `label_raw` in `produce_guard.check_tap`.
    """
    if not any("メモリー変換" in _clean(text) for text, _kind, _state, _box in items):
        return items
    if not _is_verified_memory_result_items(items):
        return items
    return [
        item
        for item in items
        if not _is_passive_memory_convert_item(item[0], item[1], item[2], item[3])
    ]


def _has_active_memory_convert_prompt(v: View) -> bool:
    """True when `メモリー変換` appears as a primary action, dialog, or top-bar screen title."""
    for e in v.elements:
        if "メモリー変換" in _clean(e.text) and not _is_passive_memory_convert_item(
            e.text, e.kind, e.state or "", e.box
        ):
            return True
    return False


def is_generated_memory_detail(v: View) -> bool:
    if (
        v.dialog
        or has_reroll_comparison(v)
        or _find_cancel_button(v) is not None
        or _has_active_memory_convert_prompt(v)
    ):
        return False
    comp = _compact(v)
    if any(tok in _strip_card_effect_cost_cues(comp) for tok in _MODAL_CUE_TOKENS):
        return False
    if "獲得可能スキルカード" in comp:
        return True
    has_memory_footer = (
        _find_reroll_button(v) is not None
        or any(tok in comp for tok in ("再生成", "メモリー一覧"))
    )
    has_history = any(tok in comp for tok in ("プロデュース履歴", "プロデース履歴", "プロデユース履歴"))
    has_detail_tabs = (
        _find_button(v, ("プロデュース",)) is not None
        and _find_button(v, ("ステージ",)) is not None
    )
    if "アビリティ" in comp and (has_memory_footer or has_history):
        return True
    return has_memory_footer and (has_detail_tabs or has_history)


def _reroll_carousel_anchor(v: View) -> El | None:
    for e in v.elements:
        ct = _clean(e.text)
        if re.search(r"再生成\d+回目", ct):
            return e
    return None


def _carousel_selected_side(frame: Any, anchor: El) -> str | None:
    """Detect whether the left (`before`) or right (`after`) carousel dot under `再生成N回目` is orange."""
    if frame is None or not hasattr(frame, "shape"):
        return None
    h, w = frame.shape[:2]
    ax, ay, aw, ah = anchor.box
    x0 = max(0, int((ax - 0.1 * aw) * w))
    x1 = min(w, int((ax + 1.1 * aw) * w))
    y0 = max(0, int((ay + ah) * h))
    y1 = min(h, int((ay + 2.8 * ah) * h))
    if x1 <= x0 + 4 or y1 <= y0 + 2:
        return None
    patch = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    orange = (hsv[:, :, 0] >= 4) & (hsv[:, :, 0] <= 24) & (hsv[:, :, 1] > 140) & (hsv[:, :, 2] > 190)
    ys, xs = orange.nonzero()
    if len(xs) < 4:
        return None
    dot_cx = (x0 + float(xs.mean())) / w
    anchor_cx = ax + 0.5 * aw
    return "after" if dot_cx >= anchor_cx else "before"


def _carousel_arrow_target(v: View, anchor: El, side: str) -> El:
    """Locate `<` (`before`) or `>` (`after`) carousel button relative to `再生成N回目` anchor."""
    want = ("<", "＜", "◀", "←") if side == "before" else (">", "＞", "▶", "→")
    ay_c = anchor.centre[1]
    for e in v.elements:
        if e.kind in ("button", "text") and _clean(e.text) in want and abs(e.centre[1] - ay_c) < 0.08:
            return e
    ax, ay, aw, ah = anchor.box
    offset = -0.65 * aw if side == "before" else 1.65 * aw
    cx = max(0.05, min(0.95, ax + offset))
    cy = max(0.05, min(0.95, ay + ah * 1.0))
    bw = max(0.08, 0.45 * aw)
    bh = max(0.05, 2.2 * ah)
    return El("button", (cx - bw / 2, cy - bh / 2, bw, bh), "<" if side == "before" else ">")


def has_reroll_comparison(v: View) -> bool:
    if v.dialog:
        return False
    comp = _compact(v)
    if any(
        tok in comp
        for tok in ("再生成確認", "再生成しますか", "再生成する", "メモリー再生成チケット", "メモリー確定確認", "メモリー確定")
    ):
        return False
    if "獲得するメモリーを選択" in comp or _reroll_carousel_anchor(v) is not None:
        return True
    has_before = any(_clean(e.text) == "再生成前" or "再生成前" in _clean(e.text) for e in v.elements if len(_clean(e.text)) <= 12)
    has_after = any(_clean(e.text) == "再生成後" or "再生成後" in _clean(e.text) for e in v.elements if len(_clean(e.text)) <= 12)
    return has_before and has_after


def is_post_memory_completion(v: View) -> bool:
    from gk.agent.actions import (
        _is_achievement_unlock_screen,
        _is_completion_screen,
        _is_ranking_pt_update_screen,
        _is_scenario_event_pt_summary,
    )

    if _is_memory_confirm_modal(v) or is_generated_memory_detail(v) or has_reroll_comparison(v):
        return False
    if _is_scenario_event_pt_summary(v):
        return True
    if v.dialog:
        return False
    if (
        _is_completion_screen(v)
        or _is_ranking_pt_update_screen(v)
        or _is_achievement_unlock_screen(v)
    ):
        return True
    comp = _compact(v)
    return any(tok in comp for tok in ("獲得アイテム", "ファン数", "親愛度", "プロデューサーLv", "ミッション達成"))


def _find_button(
    v: View,
    labels: tuple[str, ...],
    *,
    kinds: tuple[str, ...] = ("button", "text"),
    min_y: float = 0.0,
) -> El | None:
    clean_targets = tuple(_clean(lbl) for lbl in labels)
    cands: list[tuple[int, int, El]] = []
    for e in v.elements:
        if e.kind not in kinds or e.state == "dim":
            continue
        if e.centre[1] < min_y:
            continue
        ct = _clean(e.text).lstrip("→>＞ ")
        if not ct:
            continue
        for idx, target in enumerate(clean_targets):
            if ct == target:
                cands.append((0 if e.kind == "button" else 1, idx, e))
                break
    if not cands:
        return None
    cands.sort(key=lambda item: (item[0], item[1], -item[2].centre[1]))
    return cands[0][2]


def _is_vivid_generate_fill(fill: tuple[int, int, int] | None) -> bool:
    """True for active non-orange vivid fills of the circular `生成` button tagged `dim` by vision.

    `vision._button_fill_and_state` requires HSV `V > 220` for `"primary"` (tuned for bright orange
    buttons), so active circular `生成` buttons in non-orange rarity palettes — e.g. mint-green
    `[44, 192, 136]` (`V=192`) or S-rank iridescent magenta-purple `[205, 108, 194]` (`V=205`) —
    are tagged `"dim"`. Require bright, vivid cool/magenta RGB so disabled gray, desaturated, dark,
    and dimmed-orange/red/yellow (`r >= g >= b`) buttons remain strictly rejected.
    """
    if fill is None or len(fill) != 3:
        return False
    r, g, b = fill
    max_c = max(r, g, b)
    min_c = min(r, g, b)
    chroma = max_c - min_c
    if max_c < 140 or chroma < 60 or (chroma / max_c) < 0.40:
        return False
    return (
        (g == max_c and (g - r) >= 40)
        or b == max_c
        or (r == max_c and (b - g) >= 40)
    )


def is_active_generate_control(e: El) -> bool:
    """True when `e` is an enabled `生成`/`生成する` control (including vivid non-orange `dim` button)."""
    if e.kind not in ("button", "text") or _clean(e.text) not in ("生成", "生成する"):
        return False
    if e.state not in ("dim", "disabled"):
        return True
    return e.kind == "button" and e.state == "dim" and _is_vivid_generate_fill(e.fill)


def _find_generate_control(v: View) -> El | None:
    for kind in ("button", "text"):
        matches = [
            e for e in v.elements
            if e.kind == kind and is_active_generate_control(e)
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return None
    return None


def _find_tap_advance(v: View) -> El | None:
    if v.dialog:
        return None
    for e in v.elements:
        if e.kind not in ("button", "text") or e.state == "dim":
            continue
        ct = _clean(e.text).upper()
        if ct == "TAP" or any(tok in ct for tok in _TAP_NEXT_TOKENS):
            return e
    return None


def _find_reroll_button(v: View) -> El | None:
    cands = [
        e for e in v.elements
        if e.kind in ("button", "icon", "text")
        and _clean(e.text) in ("再生成", "メモリー再生成")
    ]
    if not cands:
        cands = [
            e for e in v.elements
            if e.kind in ("button", "icon", "text")
            and "再生成" in _clean(e.text)
            and not any(bad in _clean(e.text) for bad in ("再生成前", "再生成後", "確認", "ますか", "あと", "回数"))
        ]
    if not cands:
        return None
    cands.sort(key=lambda e: (0 if e.kind == "button" else 1 if e.kind == "icon" else 2, -e.centre[1]))
    return cands[0]


def _reroll_remaining_count(v: View) -> int | None:
    for e in v.elements:
        ct = _clean(e.text)
        m = re.search(r"あと\s*(\d+)\s*回", ct)
        if m:
            return int(m.group(1))
    return None


def _is_reroll_confirm_modal(v: View) -> bool:
    comp = _compact(v)
    if has_reroll_comparison(v):
        return False
    has_reroll = "再生成確認" in comp or "再生成しますか" in comp or ("再生成" in comp and bool(v.dialog))
    has_prompt = bool(v.dialog) or "確認" in comp or "ますか" in comp or "消費" in comp or "無料" in comp
    has_cancel = _find_cancel_button(v) is not None
    has_confirm = _find_reroll_confirm_button(v) is not None
    return has_reroll and has_prompt and has_cancel and has_confirm


def _is_memory_confirm_modal(v: View) -> bool:
    """True on the final `メモリー確定確認` modal (whether parsed as `v.dialog`, `button`, or `text`)."""
    if _is_reroll_confirm_modal(v):
        return False
    comp = _compact(v)
    return "メモリー確定確認" in comp or (
        v.dialog is not None and "メモリー確定" in _clean(v.dialog.text)
    )


def _memory_confirm_header(v: View) -> El | None:
    """Return the `メモリー確定確認` title element (anchor separating background card text from modal body)."""
    for e in v.elements:
        if "メモリー確定確認" in _clean(e.text):
            return e
    if v.dialog is not None and "メモリー確定" in _clean(v.dialog.text):
        return v.dialog
    return None


def _has_memory_confirm_spend_cue(v: View, comp: str) -> bool:
    """True when `v` contains any non-card-effect `消費` spend cue on `メモリー確定確認`.

    Whole-screen spend verbs (`消費して`/`消費します`/`消費する`) and non-battle-stat `を消費`
    always block. Inside the `メモリー確定確認` modal body (at or below the detected header
    anchor), any bare `消費` blocks with zero stripping; only elements strictly above the
    header anchor (dimmed background card description) allow battle card-cost phrases.
    """
    if any(tok in comp for tok in _SPEND_VERB_TOKENS):
        return True
    if "を消費" in _EXPLICIT_CARD_EFFECT_COST_RE.sub("", comp):
        return True

    header = _memory_confirm_header(v)
    if header is None:
        return "消費" in _strip_card_effect_cost_cues(comp)

    header_top = header.box[1]
    for e in v.elements:
        el_comp = re.sub(r"\s+", "", _clean(e.text))
        if "消費" not in el_comp:
            continue
        is_card_area = e is not header and (e.box[1] + e.box[3]) <= header_top + 0.01
        if is_card_area:
            if "消費" in _strip_confirm_card_area_cost_cues(el_comp):
                return True
        else:
            return True
    return False


def _assess_memory_confirm_safety(
    v: View,
    *,
    pick: str | None = None,
) -> tuple[bool, El | None, str]:
    """Verify a memory-choice confirmation modal (`メモリー確定確認` or clean choice dialog) is safe.

    Returns `(safe, confirm_button, reason)`.
    Hard-blocks any jewel, ticket, real-money, AP, spend (`消費`), shop, or destructive cue.
    Requires explicit `メモリー確定確認` + safe choice cues (`再生成前`/`再生成後`/`再生成N回目`) or a clean
    `v.dialog` choice confirmation modal.
    """
    joined = _joined(v)
    comp = _compact(v)

    for tok in _HARD_FORBIDDEN_REROLL_TOKENS + _CONFIRM_FORBIDDEN_TOKENS:
        if tok in comp:
            return False, None, f"forbidden token {tok!r}"
    if _PRICE_RE.search(joined):
        return False, None, "real-currency price cue"
    if _STANDALONE_STONE_RE.search(comp):
        return False, None, "stone/jewel cue"
    if _STANDALONE_AP_RE.search(comp):
        return False, None, "AP cue"
    if _has_memory_confirm_spend_cue(v, comp):
        return False, None, "spend/cost cue (消費)"
    report = produce_guard.classify_danger(v)
    if report.dangerous:
        return False, None, f"guard danger ({', '.join(report.categories)})"

    if _is_memory_confirm_modal(v):
        has_before = "再生成前" in comp
        has_after = "再生成後" in comp or bool(re.search(r"再生成\d+回目", comp))
        if not (has_before or has_after):
            return False, None, "missing 再生成前/再生成後 cue on メモリー確定確認"
        if pick == "before" and has_after and not has_before:
            return False, None, "modal says 再生成後/再生成N回目 but requested pick=before"
        if pick == "after" and has_before and not has_after:
            return False, None, "modal says 再生成前 but requested pick=after"
    elif not (v.dialog and any(tok in comp for tok in ("獲得", "選択", "メモリー"))):
        return False, None, "missing expected memory confirmation cues"

    confirm_btn = _find_button(
        v,
        ("生成する", "決定", "決定する", "選択する", "OK", "はい"),
        kinds=("button",),
    )
    if confirm_btn is None:
        return True, None, "confirm button not currently active"
    return True, confirm_btn, "verified safe memory confirm modal"


_MODAL_CUE_TOKENS = ("確認", "ますか", "消費", "ジュエル", "破棄", "削除", "購入", "不足")


def _has_unverified_modal_cues(v: View) -> bool:
    """True when `v` shows a dialog, cancel control, or unverified confirmation/spend prompt."""
    if v.dialog or _find_cancel_button(v) is not None:
        return True
    comp = _strip_card_effect_cost_cues(_compact(v))
    return any(tok in comp for tok in _MODAL_CUE_TOKENS)


def _is_unexpected_modal(v: View) -> bool:
    """True when `v` is an unhandled dialog or an action prompt carrying unverified modal cues."""
    if v.dialog:
        return True
    return (
        _find_button(v, ("完了", "OK", "終了", "次へ")) is not None
        and _has_unverified_modal_cues(v)
    )


def _find_cancel_button(v: View) -> El | None:
    for e in v.elements:
        if e.kind != "button" or e.state == "dim":
            continue
        ct = _clean(e.text).lstrip("×✕Xx ")
        if ct in ("キャンセル", "いいえ", "閉じる", "戻る"):
            return e
    return None


def _find_reroll_confirm_button(v: View) -> El | None:
    cancel_btn = _find_cancel_button(v)
    for target in ("再生成する", "再生成", "決定する", "決定", "はい", "OK"):
        for e in v.elements:
            if e.kind != "button" or e.state == "dim":
                continue
            ct = _clean(e.text)
            if ct == target:
                if v.dialog and e.box[1] < v.dialog.box[1]:
                    continue
                if cancel_btn is not None:
                    if e.centre[0] <= cancel_btn.centre[0]:
                        continue
                    if abs(e.centre[1] - cancel_btn.centre[1]) > 0.08:
                        continue
                elif target == "再生成" and "再生成確認" in _compact(v) and e.centre[0] < 0.45:
                    continue
                return e
    return None


def assess_reroll_confirm_safety(v: View) -> tuple[bool, str, str]:
    """Verify the `再生成` confirmation modal cost is safe (無料 / マニー / 再生成チケット only).

    Returns `(allowed, cost_summary, reason)`.
    Never allows ジュエル / real-money / AP / gacha / shop-purchase / destructive memory signals.
    """
    texts = _all_texts(v)
    joined = " ".join(texts)
    comp = re.sub(r"\s+", "", joined)
    report = produce_guard.classify_danger(v)

    # 1. Explicit hard-forbidden substrings & regex checks (defense in depth alongside Rust guard).
    for e in v.elements:
        raw = e.text or ""
        ct = _clean(raw)
        if not ct:
            continue
        for tok in _HARD_FORBIDDEN_REROLL_TOKENS:
            if tok in ct:
                return False, "", f"forbidden token {tok!r} in {raw!r}"
        if _PRICE_RE.search(raw):
            return False, "", f"real-currency price {raw!r}"
        if _STANDALONE_STONE_RE.search(ct):
            return False, "", f"stone/jewel token in {raw!r}"
        if _STANDALONE_AP_RE.search(ct):
            return False, "", f"AP token in {raw!r}"

    # 2. Check Rust guard DangerReport: ONLY allow `premium_shop` with pattern `マニー`
    #    when zero shop/purchase/exchange/forbidden words are present.
    for m in report.matches:
        if m.category in _HARD_FORBIDDEN_CATEGORIES:
            return False, "", f"guard danger [{m.category}]: {m.pattern} ({m.matched_text!r})"
        if not (m.category == "premium_shop" and m.pattern == "マニー"):
            return False, "", f"guard danger [{m.category}]: {m.pattern} ({m.matched_text!r})"

    if not ("再生成" in comp and ("ますか" in comp or "確認" in comp or v.dialog is not None)):
        return False, "", f"not a verified 再生成 confirmation modal ({report.screen_summary})"

    if _find_cancel_button(v) is None or _find_reroll_confirm_button(v) is None:
        return False, "", "missing explicit cancel/confirm controls on 再生成 modal"

    if "不足" in comp or "足り" in comp:
        return False, "", f"insufficient balance/resource prompt on 再生成 modal: {joined[:160]!r}"

    # 3. Require explicit safe cost evidence: 無料, マニー, コイン, チケット, 再生成 material, or free count.
    if "無料" in comp or "消費なし" in comp:
        return True, "無料", "explicitly free (無料)"
    if m := re.search(r"([1-9][\d,]*\s*マニー|マニー\s*[0-9,]+)", joined):
        return True, m.group(1).strip(), f"verified money cost ({m.group(1).strip()})"
    if "マニー" in comp:
        return True, "マニー", "verified money cost (マニー)"
    if m := re.search(r"([1-9][\d,]*\s*コイン|コイン\s*[0-9,]+)", joined):
        return True, m.group(1).strip(), f"verified coin cost ({m.group(1).strip()})"
    if "コイン" in comp:
        return True, "コイン", "verified coin cost (コイン)"
    if m := re.search(r"([^\s]*(?:再抽選|再生成)?チケット[^\s]*)", joined):
        return True, m.group(1), f"verified ticket cost ({m.group(1)})"
    if "チケット" in comp:
        return True, "チケット", "verified ticket cost (チケット)"
    if m := re.search(r"([^\s]*(?:フラワー|メダル|かけら|フラグメント|結晶|アイテム|素材)[^\s]*)", joined):
        return True, m.group(1), f"verified in-game material cost ({m.group(1)})"
    # Standard reroll material dialog (e.g. `メモリー再生成` material with count/balance `N→M`, no jewel/¥/AP):
    if m := re.search(r"(?:メモリー再生成|再生成)[^\n]*?(\d+\s*[→\-ー>]+\s*\d+)", joined):
        return True, m.group(1), f"verified reroll material transition ({m.group(1)})"
    if "所持" in comp and re.search(r"\d+\s*[→\-ー>]+\s*\d+", comp):
        m = re.search(r"(\d+\s*[→\-ー>]+\s*\d+)", comp)
        return True, f"material ({m.group(1)})", f"verified in-game material balance transition ({m.group(1)})"

    # Free per-run count without any spend/amount prompt (e.g. `あと1回可能`, `残り1回`, `1→0`).
    has_free_count = bool(re.search(r"(?:あと|残り)\s*\d+\s*回|再生成回数|1\s*[→\-ー>]+\s*0", comp))
    has_ambiguous_spend = any(tok in comp for tok in ("消費", "必要", "所持"))
    if has_free_count and not has_ambiguous_spend and not report.dangerous:
        m = re.search(r"(?:あと|残り)\s*\d+\s*回(?:可能)?|1\s*[→\-ー>]+\s*0", comp)
        cost_txt = m.group(0) if m else "無料回数"
        return True, cost_txt, f"verified free per-run reroll count ({cost_txt})"

    return False, "", f"unrecognized or unverified cost on 再生成 modal: {joined[:160]!r}"


_BOTTOM_FOOTER_LABELS: tuple[str, ...] = (
    "次へ",
    "決定",
    "決定する",
    "終了",
    "完了",
    "再生成",
    "メモリー再生成",
    "メモリー一覧",
    "メモリーー覧",
)


def _content_anchor_floor_y(v: View) -> float | None:
    """Derive the lowest bottom edge of detected header/tab/content anchors above bottom action controls."""
    anchors: list[float] = []
    for e in v.elements:
        ct = _clean(e.text)
        if not ct:
            continue
        if (
            any(
                tok in ct
                for tok in (
                    "メモリーにするフォト",
                    "このフォトをアルバムに保存",
                    "獲得可能スキルカード",
                    "アビリティ",
                    "再生成前",
                    "再生成後",
                    "獲得するメモリーを選択",
                )
            )
            or ct in ("プロデュース", "ステージ")
            or any(tok in ct for tok in _PHOTO_BADGE_TOKENS)
            or re.search(r"再生成\d+回目", ct)
        ):
            anchors.append(e.box[1] + e.box[3])
    return max(anchors) if anchors else None


def _bottom_action_top_y(v: View, *, upper_anchor: El | None = None) -> float:
    """Derive the top edge of bottom footer controls relative to detected buttons/carousel anchors."""
    upper_y = (upper_anchor.box[1] + upper_anchor.box[3]) if upper_anchor is not None else 0.0
    footer_tops: list[float] = []
    carousel = _reroll_carousel_anchor(v)
    if carousel is not None and carousel.box[1] > upper_y:
        footer_tops.append(carousel.box[1])
    for e in v.elements:
        if e.box[1] <= upper_y:
            continue
        ct = _clean(e.text).lstrip("→>＞ ")
        if not ct:
            continue
        if ct in _BOTTOM_FOOTER_LABELS or "メモリー一覧" in ct or re.search(r"あと\s*\d+\s*回", ct):
            footer_tops.append(e.box[1])
    if footer_tops:
        return min(footer_tops)
    fallback = [
        e.box[1]
        for e in v.elements
        if e.kind in ("button", "icon") and e.box[1] > upper_y
    ]
    return max(fallback) if fallback else 1.0


async def _next_button(r: Run, v: View) -> El | None:
    btn = _find_button(v, ("次へ", "終了", "完了", "次"))
    if btn is not None and "履歴" not in _clean(btn.text):
        floor_y = _content_anchor_floor_y(v)
        if floor_y is None or btn.centre[1] >= floor_y:
            return btn
    if hasattr(r, "frame") and not v.dialog:
        box = contest.orange_button(await r.frame())
        if box is not None:
            return El("button", box, "次へ", "primary")
    return None


def view_to_payload(v: View, stem: str = "memory") -> dict[str, Any]:
    """Serialize a `View` into the standard memory dump payload shape."""
    return {
        "stem": stem,
        "ts": v.ts,
        "elements": [
            {
                "kind": e.kind,
                "text": e.text,
                "clean": _clean(e.text),
                "box": list(e.box),
                "state": e.state,
            }
            for e in v.elements
        ],
        "texts": _all_texts(v),
    }


async def _dump_scene_and_frame(
    r: Run,
    v: View,
    stem: str,
    *,
    extra: dict[str, Any] | None = None,
) -> Path:
    img_path = ARTIFACT_DIR / f"{stem}.jpg"
    json_path = ARTIFACT_DIR / f"{stem}.json"
    frame = await r.frame() if hasattr(r, "frame") else None
    if frame is not None:
        cv2.imwrite(str(img_path), frame)
    payload = view_to_payload(v, stem=stem)
    if frame is not None and getattr(getattr(r, "service", None), "reader", None) is not None:
        h, w = frame.shape[:2]
        # Re-OCR upper header, card detail, and ability list using anchor bounds if available.
        tab_el = _find_button(v, ("プロデュース", "ステージ"))
        ab_el = next((e for e in v.elements if "アビリティ" in _clean(e.text)), None)
        bot_y = _bottom_action_top_y(v, upper_anchor=ab_el or tab_el)
        regions: dict[str, tuple[int, int, int, int, int]] = {}
        if tab_el is not None:
            above_tab = [
                e for e in v.elements
                if e.box[1] + e.box[3] <= tab_el.box[1] + 0.005 and _clean(e.text)
            ]
            if above_tab:
                hy0_norm = min(e.box[1] for e in above_tab)
                hy0_norm = max(hy0_norm, tab_el.box[1] - max(3.0 * tab_el.box[3], 0.11))
            else:
                hy0_norm = max(0.0, tab_el.box[1] - 3.0 * tab_el.box[3])
            hy = max(0, int(hy0_norm * h))
            hh = max(24, int((tab_el.box[1] - hy0_norm) * h))
            regions["header"] = (0, hy, w, hh, 2)
            cy0 = int((tab_el.box[1] + tab_el.box[3]) * h)
            cy1 = int((ab_el.box[1] if ab_el is not None else bot_y) * h)
            if cy1 > cy0 + 20:
                regions["card"] = (0, cy0, w, cy1 - cy0, 2)
        if ab_el is not None:
            ay0 = int(ab_el.box[1] * h)
            ay1 = int(bot_y * h)
            if ay1 > ay0 + 20:
                regions["abilities"] = (0, ay0, w, ay1 - ay0, 2)
        if regions:
            try:
                ocr_out = await road.ocr_regions(r, frame, regions)
                payload["regions_ocr"] = {
                    k: [item["text"] for item in items if item.get("text")]
                    for k, items in ocr_out.items()
                }
            except Exception as exc:  # pragma: no cover - defensive fallback
                payload["regions_ocr_error"] = str(exc)
    if extra:
        payload.update(extra)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return json_path


def _load_dumped_or_view(stem: str, v: View) -> dict[str, Any]:
    path = ARTIFACT_DIR / f"{stem}.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("ts") == v.ts:
                return data
        except (OSError, ValueError):
            pass
    return view_to_payload(v, stem=stem)


async def _capture_memory_bundle(
    r: Run,
    v: View,
    prefix: str,
    *,
    guard: produce_guard.ProduceGuard | None = None,
    bundle_out: dict[str, dict[str, Any]] | None = None,
) -> View:
    """Save primary screenshot + OCR dump, scrolled ability list, and ステージ tab (including on comparison)."""
    ab_el = next((e for e in v.elements if "アビリティ" in _clean(e.text)), None)
    if (
        ab_el is None
        and "獲得可能スキルカード" not in _compact(v)
        and hasattr(r, "frame")
        and hasattr(r, "wheel")
    ):
        prod_tab = _find_button(v, ("プロデュース",))
        stage_tab = _find_button(v, ("ステージ",))
        if prod_tab is not None and stage_tab is not None:
            frame = await r.frame()
            h, w = frame.shape[:2]
            top_y = max(prod_tab.box[1] + prod_tab.box[3], stage_tab.box[1] + stage_tab.box[3])
            bot_y = _bottom_action_top_y(v, upper_anchor=prod_tab)
            px_norm = 0.5 * (
                min(prod_tab.box[0], stage_tab.box[0])
                + max(prod_tab.box[0] + prod_tab.box[2], stage_tab.box[0] + stage_tab.box[2])
            )
            py_norm = top_y + 0.45 * (bot_y - top_y) if bot_y > top_y + 0.02 else min(0.95, top_y + 0.1)
            await r.wheel(w * max(0.1, min(0.9, px_norm)), h * max(0.05, min(0.95, py_norm)), -8)
            await asyncio.sleep(0.5)
            v_top = await r.scene(what=f"top of {prefix} abilities")
            if produce_guard.classify_danger(v_top).dangerous:
                raise produce_guard.GuardBlocked(
                    "danger appeared while restoring top of memory abilities",
                    report=produce_guard.classify_danger(v_top),
                )
            v = v_top
            ab_el = next((e for e in v.elements if "アビリティ" in _clean(e.text)), None)

    await _dump_scene_and_frame(r, v, prefix)
    if bundle_out is not None:
        bundle_out["main"] = _load_dumped_or_view(prefix, v)
    if ab_el is not None and hasattr(r, "frame") and hasattr(r, "wheel"):
        frame = await r.frame()
        h, w = frame.shape[:2]
        bot_y = _bottom_action_top_y(v, upper_anchor=ab_el)
        ab_bottom = ab_el.box[1] + ab_el.box[3]
        prod_tab = _find_button(v, ("プロデュース",))
        stage_tab = _find_button(v, ("ステージ",))
        if prod_tab is not None and stage_tab is not None:
            px_norm = 0.5 * (
                min(prod_tab.box[0], stage_tab.box[0])
                + max(prod_tab.box[0] + prod_tab.box[2], stage_tab.box[0] + stage_tab.box[2])
            )
        else:
            row_xs = [
                e.centre[0]
                for e in v.elements
                if ab_bottom <= e.centre[1] < bot_y and e.box[2] >= 0.4
            ]
            px_norm = row_xs[0] if row_xs else 0.5
        if bot_y > ab_bottom + 0.02:
            py_norm = ab_bottom + 0.45 * (bot_y - ab_bottom)
        else:
            py_norm = min(0.95, ab_bottom + ab_el.box[3])
        px = w * max(0.1, min(0.9, px_norm))
        py = h * max(0.05, min(0.95, py_norm))
        await r.wheel(px, py, 6)
        await asyncio.sleep(0.5)
        v_scroll = await r.scene(what=f"scrolled {prefix} abilities")
        if produce_guard.classify_danger(v_scroll).dangerous:
            raise produce_guard.GuardBlocked(
                "danger appeared while reading scrolled memory abilities",
                report=produce_guard.classify_danger(v_scroll),
            )
        await _dump_scene_and_frame(r, v_scroll, f"{prefix}_scroll")
        if bundle_out is not None:
            bundle_out["scroll"] = _load_dumped_or_view(f"{prefix}_scroll", v_scroll)
        await r.wheel(px, py, -8)
        await asyncio.sleep(0.5)
        v = await r.scene(what=f"restored {prefix} view")

    stage_tab = _find_button(v, ("ステージ",))
    prod_tab = _find_button(v, ("プロデュース",))
    if (
        stage_tab is not None
        and prod_tab is not None
        and not v.dialog
        and abs(stage_tab.centre[1] - prod_tab.centre[1]) <= 0.05
        and not produce_guard.classify_danger(v).dangerous
    ):
        await _guarded_tap(r, v, stage_tab, f"inspect {prefix} ステージ tab", guard=guard)
        v_stage = await r.scene(
            lambda nv: nv.ts > v.ts and not _is_loading_or_waiting(nv),
            what=f"{prefix} ステージ tab",
        )
        if not produce_guard.classify_danger(v_stage).dangerous:
            await _dump_scene_and_frame(r, v_stage, f"{prefix}_stage")
            if bundle_out is not None:
                bundle_out["stage"] = _load_dumped_or_view(f"{prefix}_stage", v_stage)
        prod_back = _find_button(v_stage, ("プロデュース",))
        if (
            prod_back is not None
            and not v_stage.dialog
            and not produce_guard.classify_danger(v_stage).dangerous
        ):
            await _guarded_tap(r, v_stage, prod_back, f"return to {prefix} プロデュース tab", guard=guard)
            v = await r.scene(
                lambda nv: nv.ts > v_stage.ts and not _is_loading_or_waiting(nv),
                what=f"{prefix} プロデュース tab",
            )
    return v


async def _guarded_tap(
    r: Run,
    v: View,
    el: El,
    reason: str,
    *,
    guard: produce_guard.ProduceGuard | None = None,
    point: tuple[float, float] | None = None,
    hold: float | None = None,
    allow_cancel: bool = False,
    allow_unknown_dialog: bool = False,
) -> None:
    report = produce_guard.classify_danger(v)
    if report.dangerous and not allow_cancel:
        raise produce_guard.GuardBlocked(
            f"aborted before tapping {el.text!r}: {report.screen_summary}",
            category=report.categories[0] if report.categories else "danger",
            label=el.text,
            tap_reason=reason,
            report=report,
        )
    guard = guard or produce_guard.ProduceGuard()
    audit = guard.check_tap(
        v,
        el.text,
        reason,
        allow_cancel=allow_cancel,
        allow_unknown_dialog=allow_unknown_dialog,
    )
    capability = {"kind": "cancel" if allow_cancel else "finish_memory"}
    account_guard.check(v, el, point or el.centre, None, capability, "post_produce", guard.audit_log, audit)
    if hold is not None:
        try:
            await r.tap(el, reason, point=point, hold=hold)
            return
        except TypeError:
            pass
    await r.tap(el, reason, point=point)


async def _safe_home(r: Run) -> View:
    """Call `r.home()` while tolerating transient post-login-bonus fade-in frames on Home."""
    from gk.agent.actions import Failed

    last_err: Exception | None = None
    for attempt in range(4):
        try:
            return await r.home()
        except Failed as exc:
            last_err = exc
            await asyncio.sleep(1.0)
            v = await r.scene(what="check Home after fade-in")
            if v.is_home:
                return v
    assert last_err is not None
    raise last_err


async def _resume_from_home(r: Run, home_v: View) -> View:
    from gk.agent.produce import _find_home_produce_controls, _find_resume_button

    report = produce_guard.classify_danger(home_v)
    if report.dangerous:
        raise produce_guard.GuardBlocked(
            f"danger on Home: {report.screen_summary}",
            category=report.categories[0] if report.categories else "danger",
            report=report,
        )
    active_btn, plain_btn = _find_home_produce_controls(home_v)
    if active_btn is None:
        if plain_btn is not None:
            raise RuntimeError("on Home, but no active プロデュース中 campaign to resume")
        raise RuntimeError(f"could not locate プロデュース中 on Home ({home_v.name})")
    await _guarded_tap(r, home_v, active_btn, "re-enter active produce campaign")
    for _ in range(16):
        v = await r.scene(what="resume produce campaign")
        if _is_loading_or_waiting(v):
            r.tapped_at = v.ts
            await asyncio.sleep(0.8)
            continue
        if produce_guard.classify_danger(v).dangerous:
            raise produce_guard.GuardBlocked(
                f"danger resuming produce: {v.name}",
                report=produce_guard.classify_danger(v),
            )
        if resume_btn := _find_resume_button(v):
            await _guarded_tap(r, v, resume_btn, "confirm resuming produce campaign")
            continue
        if (
            is_photo_select_screen(v)
            or is_photo_save_confirm(v)
            or is_memory_generate_screen(v)
            or is_generated_memory_detail(v)
            or has_reroll_comparison(v)
            or _find_tap_advance(v) is not None
        ):
            return v
        r.tapped_at = v.ts
        await asyncio.sleep(0.8)
    raise RuntimeError("timed out re-entering memory screen from Home")


async def _recover_after_daily_reset(r: Run) -> View:
    await r.step("daily reset / title screen detected; returning cleanly via home()")
    home_v = await _safe_home(r)
    return await _resume_from_home(r, home_v)


async def _run_reroll(r: Run, photo_index: int) -> str:
    from gk.agent.actions import Failed
    from gk.agent.produce import (
        MEMORY_GENERATE_RETRY_HOLD_S,
        MEMORY_GENERATE_TAP_HOLD_S,
        _memory_generate_tap_points,
    )

    photo_picked = False
    reroll_opened = False
    reroll_confirmed = False
    reroll_confirm_wait_streak = 0
    post_reroll_gen_tapped = False
    reroll_detail_wait_streak = 0
    cost_observed = ""
    gen_attempts = 0
    wait_streak = 0
    modal_wait_streak = 0
    pending_view: View | None = None

    for _ in range(90):
        if pending_view is not None:
            v = pending_view
            pending_view = None
        else:
            v = await r.scene(what="post-produce memory flow")
        if _is_loading_or_waiting(v):
            wait_streak += 1
            if wait_streak > 45:
                raise Failed(f"timed out waiting on loading/transition ({v.name})")
            r.tapped_at = v.ts
            await asyncio.sleep(0.7)
            continue
        wait_streak = 0

        if _is_daily_reset_or_title(v):
            v = await _recover_after_daily_reset(r)
            continue

        if v.is_home:
            v = await _resume_from_home(r, v)
            continue

        # Check reroll confirmation modal BEFORE generic danger abort because valid マニー cost
        # triggers `premium_shop:マニー` in Rust classify_danger while still safe for 再生成.
        if _is_reroll_confirm_modal(v):
            if reroll_confirmed:
                reroll_confirm_wait_streak += 1
                if reroll_confirm_wait_streak >= 8:
                    raise Failed("再生成 confirmation modal persisted after confirm")
                await r.step(f"waiting for confirmed 再生成 modal to dismiss ({reroll_confirm_wait_streak}/8)")
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            await _dump_scene_and_frame(r, v, "reroll_confirm")
            allowed, cost_txt, reason = assess_reroll_confirm_safety(v)
            if not allowed:
                await r.step(f"BLOCKED 再生成 confirm: {reason}", "error")
                if cancel_btn := _find_cancel_button(v):
                    try:
                        produce_guard.check_tap(v, cancel_btn.text, "cancel unsafe 再生成 modal", allow_cancel=True)
                        await r.tap(cancel_btn, "cancel unsafe 再生成 modal")
                    except produce_guard.GuardBlocked:
                        pass
                raise Failed(f"再生成 blocked by spend/safety guard: {reason}")
            cost_observed = cost_txt
            confirm_btn = _find_reroll_confirm_button(v)
            assert confirm_btn is not None
            await r.step(f"verified 再生成 modal safe: cost={cost_observed!r} ({reason})")
            reroll_confirmed = True
            reroll_confirm_wait_streak = 0
            post_reroll_gen_tapped = False
            reroll_detail_wait_streak = 0
            gen_attempts = 0
            await r.tap(confirm_btn, f"confirm guarded 再生成 ({cost_observed})")
            continue

        report = produce_guard.classify_danger(v)
        if report.dangerous:
            raise produce_guard.GuardBlocked(
                f"produce-memory aborted on dangerous screen ({', '.join(report.categories)}): {report.screen_summary}",
                category=report.categories[0] if report.categories else "danger",
                report=report,
            )

        if has_reroll_comparison(v):
            await _dump_scene_and_frame(r, v, "memory_compare", extra={"cost": cost_observed})
            v = await _capture_memory_bundle(r, v, "memory_b")
            return f"paused on 再生成前/再生成後 choice screen (cost={cost_observed or 'free'})"

        if is_photo_save_confirm(v):
            btn = _find_button(v, ("決定", "決定する"))
            assert btn is not None
            await _guarded_tap(r, v, btn, "confirm end-of-produce memory photo save")
            continue

        if is_photo_select_screen(v):
            if not photo_picked:
                cells = find_photo_cells(v)
                if cells:
                    idx = max(0, min(photo_index - 1, len(cells) - 1))
                    badge, pt = cells[idx]
                    await r.step(f"selected 自動撮影 photo cell {idx + 1}/{len(cells)} at {pt}")
                    await _guarded_tap(r, v, badge, f"select 自動撮影 photo #{idx + 1}", point=pt)
                    photo_picked = True
                    await asyncio.sleep(0.5)
                    continue
                photo_picked = True
            next_btn = await _next_button(r, v)
            if next_btn is None:
                wait_streak += 1
                if wait_streak >= 4:
                    raise Failed(f"could not locate 次へ on photo selection ({v.name})")
                r.tapped_at = v.ts
                await asyncio.sleep(0.6)
                continue
            await _guarded_tap(r, v, next_btn, "advance selected memory photo")
            continue

        if is_memory_generate_screen(v):
            gen_el = _find_generate_control(v)
            assert gen_el is not None
            primary_pt, retry_pt = _memory_generate_tap_points(gen_el)
            pt = retry_pt if gen_attempts > 0 and retry_pt != primary_pt else primary_pt
            hold = MEMORY_GENERATE_RETRY_HOLD_S if gen_attempts > 0 else MEMORY_GENERATE_TAP_HOLD_S
            gen_attempts += 1
            if reroll_confirmed:
                post_reroll_gen_tapped = True
                reroll_detail_wait_streak = 0
            await _guarded_tap(r, v, gen_el, "generate produce memory", point=pt, hold=hold)
            await asyncio.sleep(0.8)
            continue

        if is_generated_memory_detail(v):
            if reroll_confirmed and not post_reroll_gen_tapped and reroll_detail_wait_streak < 12:
                reroll_detail_wait_streak += 1
                await r.step(f"waiting for post-再生成 MEMORY/生成 screen ({reroll_detail_wait_streak}/12)")
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            rem = _reroll_remaining_count(v)
            reroll_btn = _find_reroll_button(v)
            if reroll_confirmed or reroll_btn is None or reroll_btn.state == "dim" or rem == 0:
                if not reroll_confirmed:
                    await _capture_memory_bundle(r, v, "memory_a")
                    raise Failed("cannot reroll memory: 再生成 button unavailable or 0 remaining")
                v = await _capture_memory_bundle(r, v, "memory_b")
                if not is_generated_memory_detail(v):
                    pending_view = v
                    continue
                return f"captured Memory B after 再生成 (no comparison screen; cost={cost_observed or 'free'})"

            if not reroll_opened:
                v = await _capture_memory_bundle(r, v, "memory_a")
                reroll_btn = _find_reroll_button(v)
                if reroll_btn is None or reroll_btn.state == "dim":
                    raise Failed("再生成 button disappeared after inspecting Memory A")
                rem = _reroll_remaining_count(v)
                if rem == 0:
                    raise Failed("memory reroll count is 0")
                reroll_opened = True
                await r.step(f"Memory A captured; tapping 再生成 (remaining={rem})")
                await r.tap(reroll_btn, "open memory 再生成 confirmation")
                continue

            modal_wait_streak += 1
            if modal_wait_streak >= 8:
                raise Failed("timed out waiting for 再生成 confirmation modal after tapping 再生成")
            await r.step(f"waiting for 再生成 confirmation modal ({modal_wait_streak}/8)")
            r.tapped_at = v.ts
            await asyncio.sleep(0.7)
            continue

        if tap_el := _find_tap_advance(v):
            await _guarded_tap(r, v, tap_el, "advance memory reveal")
            continue

        if _is_unexpected_modal(v):
            if cancel_btn := _find_cancel_button(v):
                await _guarded_tap(
                    r,
                    v,
                    cancel_btn,
                    "cancel unexpected modal during reroll",
                    allow_cancel=True,
                )
            raise Failed(f"aborted produce-memory reroll on unexpected modal: {_joined(v)[:140]!r}")

        r.tapped_at = v.ts
        await asyncio.sleep(0.7)

    raise Failed("produce-memory reroll exceeded step budget")


def _find_choice_option(v: View, target_label: str) -> El | None:
    target_clean = _clean(target_label)
    cands = [
        e for e in v.elements
        if e.kind in ("button", "text") and e.state != "dim" and target_clean in _clean(e.text)
    ]
    if not cands:
        return None
    cands.sort(key=lambda e: (e.kind != "button", len(_clean(e.text))))
    return cands[0]


PRODUCE_EV_TIE_Z = 1.645
MEMORY_EVAL_DEFAULT_DEALS = 24
MEMORY_EVAL_DEFAULT_SEED0 = 5000

_RARITY_STAGE_SCORE: dict[str, float] = {
    "SSR": 60.0,
    "SR": 35.0,
    "R": 15.0,
    "N": 5.0,
    "": 5.0,
}
_ABILITY_NOISE_TOKENS: frozenset[str] = frozenset({
    "アビリティ",
    "プロデュース",
    "ステージ",
    "次へ",
    "決定",
    "再生成",
    "メモリー一覧",
    "メモリーー覧",
    "メモリー変換",
    "プロデュース履歴",
    "プロデース履歴",
    "プロデユース履歴",
})


def _card_db_safe() -> dict[str, dict[str, Any]]:
    try:
        from gk.exam import rulelang

        return rulelang.card_db()
    except Exception:
        return {}


def _canonical_card_info(raw_name: str, *, plan: str = "") -> tuple[str, str, bool, bool]:
    """Return `(canonical_name, rarity, upgraded, is_basic_or_trouble)` for an OCR card label."""
    cleaned = _clean(raw_name).replace("＋", "+").strip()
    if not cleaned:
        return "", "", False, False
    upgraded = "+" in cleaned
    db = _card_db_safe()
    canon = cleaned
    try:
        from gk.exam import resolve

        snapped = resolve.rules_canonical("card", cleaned)
        if snapped:
            canon = snapped
            upgraded = upgraded or canon.endswith("+")
    except Exception:
        pass
    entry = db.get(canon) or db.get(canon.rstrip("+")) or db.get(cleaned) or db.get(cleaned.rstrip("+")) or {}
    rarity = str(entry.get("rarity") or "").upper()
    card_type = str(entry.get("type") or "").lower()
    is_basic_or_trouble = (
        card_type == "trouble"
        or "の基本" in canon
        or "眠気" in canon
        or "トラブル" in canon
    )
    return canon, rarity, upgraded, is_basic_or_trouble


def load_artifact_bundle(prefix: str, *, artifact_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load dumped `{prefix}.json`, `{prefix}_scroll.json`, and `{prefix}_stage.json` if present."""
    root = artifact_dir or ARTIFACT_DIR
    out: dict[str, dict[str, Any]] = {}
    for key, suffix in (("main", ""), ("scroll", "_scroll"), ("stage", "_stage")):
        path = root / f"{prefix}{suffix}.json"
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    out[key] = data
            except (OSError, ValueError):
                pass
    return out


def _payload_elements(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, View):
        return view_to_payload(payload)["elements"]
    if isinstance(payload, Mapping):
        els = payload.get("elements")
        if isinstance(els, list):
            return [e for e in els if isinstance(e, Mapping)]
    return []


def _payload_regions_ocr(payload: Any) -> dict[str, list[str]]:
    if isinstance(payload, Mapping):
        raw = payload.get("regions_ocr")
        if isinstance(raw, Mapping):
            return {
                str(k): [_clean(str(item)) for item in v if _clean(str(item))]
                for k, v in raw.items()
                if isinstance(v, list)
            }
    return {}


def _extract_produce_card(main_payload: Any, *, plan: str = "") -> tuple[str, str, bool, str]:
    """Extract `(produce_card_name, rarity, upgraded, phase)` from a memory プロデュース tab."""
    # Card titles can contain effect words. Only accept those lines on an exact rules hit.
    db = _card_db_safe()

    def is_effect_line(text: str) -> bool:
        markers = ("獲得可能", "のみ", "レッスン中", "中間", "後に獲得", "開始時", "重複", "消費",
                   "ターン", "元気", "集中", "好調", "好印象", "やる気", "パラメータ")
        return text not in db and any(marker in text for marker in markers)

    els = _payload_elements(main_payload)
    head = next((e for e in els if "獲得可能" in _clean(str(e.get("text") or ""))), None)
    ab = next((e for e in els if "アビリティ" in _clean(str(e.get("text") or ""))), None)
    phase = ""
    card_name = ""
    if head is not None:
        hb = head.get("box") or [0.0, 0.0, 0.0, 0.0]
        hy = float(hb[1])
        hh = float(hb[3])
        ab_y = float((ab.get("box") or [0.0, 1.0, 0.0, 0.0])[1]) if ab is not None else hy + 0.30
        for e in els:
            ct = _clean(str(e.get("text") or ""))
            eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
            ey = float(eb[1])
            if abs(ey - hy) <= max(0.04, 2.0 * hh):
                if "開始時" in ct:
                    phase = "start"
                elif "中間" in ct or "後に獲得" in ct or "オーディション" in ct:
                    phase = "midterm"
        # Within the section bounded by the header and abilities, prefer the
        # catalogue title over free text or a card icon's inferred label.
        candidates: list[tuple[bool, bool, float, str]] = []
        for e in els:
            kind = str(e.get("kind") or "")
            ct = _clean(str(e.get("text") or ""))
            if not ct:
                continue
            eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
            ey = float(eb[1])
            if not (hy < ey < ab_y):
                continue
            if kind in ("text", "button"):
                if is_effect_line(ct) or len(ct) < 2 or re.fullmatch(r"[A-Za-z0-9←→+\-]+", ct):
                    continue
            elif kind != "tile":
                continue
            candidates.append((ct not in db, kind == "tile", ey, ct))
        if candidates:
            card_name = min(candidates)[-1]

    if not card_name:
        regions = _payload_regions_ocr(main_payload)
        for line in regions.get("card") or ():
            if is_effect_line(line):
                continue
            if len(line) >= 2:
                card_name = line
                break
        for line in regions.get("card") or ():
            if not phase:
                if "開始時" in line:
                    phase = "start"
                elif "中間" in line or "後に獲得" in line:
                    phase = "midterm"

    canon, rarity, upgraded, _ = _canonical_card_info(card_name, plan=plan)
    return canon, rarity, upgraded, phase


def _collect_ability_texts(payload: Any) -> list[str]:
    """Collect cleaned ability text lines below `アビリティ` (and `regions_ocr['abilities']`)."""
    els = _payload_elements(payload)
    ab = next((e for e in els if "アビリティ" in _clean(str(e.get("text") or ""))), None)
    tab = next((e for e in els if _clean(str(e.get("text") or "")) in ("プロデュース", "ステージ")), None)
    upper_y = (
        float(ab["box"][1]) + float(ab["box"][3])
        if ab is not None and isinstance(ab.get("box"), list) and len(ab["box"]) >= 4
        else (
            float(tab["box"][1]) + float(tab["box"][3])
            if tab is not None and isinstance(tab.get("box"), list) and len(tab["box"]) >= 4
            else 0.0
        )
    )
    footer_y = 1.0
    for e in els:
        ct = _clean(str(e.get("text") or "")).lstrip("→>＞ ")
        eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
        ey = float(eb[1])
        if ey <= upper_y:
            continue
        if ct in ("次へ", "決定", "決定する", "終了", "完了") or re.search(r"再生成\d+回目", ct):
            footer_y = min(footer_y, ey)

    rows: list[tuple[float, float, str]] = []
    for e in els:
        kind = str(e.get("kind") or "")
        if kind not in ("text", "button", "icon"):
            continue
        ct = _clean(str(e.get("text") or ""))
        if (
            not ct
            or ct in _ABILITY_NOISE_TOKENS
            or any(tok in ct for tok in ("メモリー一覧", "メモリー変換"))
            or re.search(r"再生成\d+回目|あと\s*\d+\s*回", ct)
        ):
            continue
        eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
        ex, ey = float(eb[0]), float(eb[1])
        if upper_y - 0.005 <= ey < footer_y - 0.005:
            rows.append((ey, ex, ct))
    rows.sort(key=lambda item: (round(item[0] / 0.025), item[1]))
    lines: list[str] = []
    cur_y: float | None = None
    cur_parts: list[str] = []
    for ey, _ex, ct in rows:
        if cur_y is None or abs(ey - cur_y) <= 0.022:
            cur_parts.append(ct)
            cur_y = ey if cur_y is None else cur_y
        else:
            lines.append("".join(cur_parts))
            cur_parts = [ct]
            cur_y = ey
    if cur_parts:
        lines.append("".join(cur_parts))

    # Stitch wrapped continuation lines (e.g. `...開始` + `時、40%の確率で` + `集中+1`).
    stitched: list[str] = []
    for line in lines:
        if stitched and (
            line.startswith(("時、", "時,", "確率で", "元気+", "集中+", "好調", "好印象", "やる気", "体力", "パラメータ"))
            or stitched[-1].endswith(("開始", "終了", "確率で", "の確率"))
        ):
            stitched[-1] = stitched[-1] + line
        else:
            stitched.append(line)

    for reg_line in _payload_regions_ocr(payload).get("abilities") or ():
        if reg_line in _ABILITY_NOISE_TOKENS or re.search(r"再生成\d+回目|あと\s*\d+\s*回", reg_line):
            continue
        if reg_line not in stitched:
            stitched.append(reg_line)
    return stitched


def _extract_stage_info(stage_payload: Any, *, plan: str = "") -> dict[str, Any]:
    """Extract stage skill cards, upgraded/custom counts, power, and stats from a ステージ tab dump."""
    els = _payload_elements(stage_payload)
    if not els:
        return {"cards": [], "power": None, "stats": {}}

    card_head = next((e for e in els if "スキルカード" in _clean(str(e.get("text") or ""))), None)
    item_head = next((e for e in els if "Pアイテム" in _clean(str(e.get("text") or ""))), None)
    power: int | None = None
    stats: dict[str, int] = {}

    # Stage total power (4-6 digits above tabs/stats).
    tab = next((e for e in els if _clean(str(e.get("text") or "")) in ("プロデュース", "ステージ")), None)
    tab_y = float((tab.get("box") or [0.0, 0.5, 0.0, 0.0])[1]) if tab is not None else 0.5
    for e in els:
        ct = _clean(str(e.get("text") or "")).replace(",", "")
        eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
        if float(eb[1]) < tab_y and re.fullmatch(r"\d{4,6}", ct):
            power = int(ct)
            break

    # Stage stats (ボーカル / ダンス / ビジュアル / 体力) positioned below their labels.
    stat_labels = {
        "vo": ("ボーカル",),
        "da": ("ダンス",),
        "vi": ("ビジュアル",),
        "stamina": ("体力",),
    }
    label_boxes: dict[str, list[float]] = {}
    for key, toks in stat_labels.items():
        for e in els:
            ct = _clean(str(e.get("text") or ""))
            eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
            if any(t in ct for t in toks) and float(eb[1]) > tab_y:
                if item_head is None or float(eb[1]) < float((item_head.get("box") or [0.0, 1.0, 0.0, 0.0])[1]):
                    label_boxes[key] = [float(x) for x in eb]
                    break
    for key, lb in label_boxes.items():
        lcx = lb[0] + 0.5 * lb[2]
        ly_bot = lb[1] + lb[3]
        best_val: tuple[float, int] | None = None
        for e in els:
            ct = _clean(str(e.get("text") or "")).replace(",", "")
            if not re.fullmatch(r"\d{1,5}", ct):
                continue
            eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
            ecx = float(eb[0]) + 0.5 * float(eb[2])
            ecy = float(eb[1]) + 0.5 * float(eb[3])
            if abs(ecx - lcx) <= 0.12 and lb[1] - 0.01 <= ecy <= ly_bot + 0.06:
                dist = abs(ecx - lcx) + abs(ecy - ly_bot)
                if best_val is None or dist < best_val[0]:
                    best_val = (dist, int(ct))
        if best_val is not None:
            stats[key] = best_val[1]

    cards: list[dict[str, Any]] = []
    if card_head is not None:
        ch_box = card_head.get("box") or [0.0, 0.0, 0.0, 0.0]
        cy0 = float(ch_box[1]) + float(ch_box[3])
        footer_y = 1.0
        for e in els:
            ct = _clean(str(e.get("text") or "")).lstrip("→>＞ ")
            eb = e.get("box") or [0.0, 0.0, 0.0, 0.0]
            if float(eb[1]) > cy0 and (ct in _BOTTOM_FOOTER_LABELS or re.search(r"再生成\d+回目|あと\s*\d+\s*回", ct)):
                footer_y = min(footer_y, float(eb[1]))

        real_tiles = [
            e
            for e in els
            if str(e.get("kind") or "") == "tile"
            and str(e.get("state") or "") != "inferred"
            and isinstance(e.get("box"), list)
            and len(e["box"]) >= 4
            and float(e["box"][1]) >= cy0 - 0.01
            and float(e["box"][1]) < footer_y
            and float(e["box"][2]) >= 0.14
        ]
        labels = [
            e
            for e in els
            if str(e.get("kind") or "") in ("text", "button", "icon")
            and isinstance(e.get("box"), list)
            and len(e["box"]) >= 4
            and float(e["box"][1]) >= cy0 - 0.01
            and float(e["box"][1]) < footer_y
            and _clean(str(e.get("text") or "")) not in _ABILITY_NOISE_TOKENS
            and not re.search(r"再生成\d+回目|あと\s*\d+\s*回", _clean(str(e.get("text") or "")))
        ]
        badges = [
            e
            for e in els
            if str(e.get("kind") or "") == "badge"
            and isinstance(e.get("box"), list)
            and len(e["box"]) >= 4
            and float(e["box"][1]) >= cy0 - 0.01
        ]

        # Match each real tile to its printed label (splitting merged `A+B+` labels across adjacent tiles).
        for tile in sorted(real_tiles, key=lambda t: (round(float(t["box"][1]) / 0.06), float(t["box"][0]))):
            tx, ty, tw, th = (float(x) for x in tile["box"][:4])
            tcx = tx + 0.5 * tw
            tile_text = _clean(str(tile.get("text") or ""))
            matched_label = ""
            upgraded = "+" in tile_text
            for lbl in labels:
                lx, ly, lw, lh = (float(x) for x in lbl["box"][:4])
                ltext = _clean(str(lbl.get("text") or "")).replace("＋", "+")
                if not ltext or ltext.isdigit():
                    continue
                is_below = (ty + th - 0.015) <= ly <= (ty + th + 0.055)
                is_icon_on = str(lbl.get("kind") or "") == "icon" and (ty - 0.02 <= ly <= ty + th + 0.02) and abs((lx + 0.5 * lw) - tcx) <= 0.08
                if not (is_below or is_icon_on):
                    continue
                if len(ltext.rstrip("+")) < 2:
                    if "+" in ltext and tx - 0.04 <= lx + 0.5 * lw <= tx + tw + 0.04:
                        upgraded = True
                    continue
                if lw <= 1.35 * tw:
                    if tx - 0.04 <= lx + 0.5 * lw <= tx + tw + 0.04:
                        matched_label = ltext
                        break
                else:
                    if lx - 0.04 <= tcx <= lx + lw + 0.04:
                        parts = [p.strip() for p in re.split(r"(?<=\+)", ltext) if p.strip()]
                        if len(parts) > 1:
                            idx = min(len(parts) - 1, max(0, int((tcx - lx) / max(1e-6, lw / len(parts)))))
                            matched_label = parts[idx]
                        else:
                            matched_label = ltext
                        break

            raw_name = matched_label or tile_text
            if "+" in matched_label:
                upgraded = True
            canon, rarity, canon_up, is_basic = _canonical_card_info(raw_name, plan=plan)
            upgraded = upgraded or canon_up
            # Detect customization badge in top-right quadrant of the tile or explicit custom text/badge.
            customized = bool(tile.get("customized")) or any(
                (tx + 0.50 * tw) <= (float(b["box"][0]) + 0.5 * float(b["box"][2])) <= (tx + tw + 0.03)
                and (ty - 0.01) <= (float(b["box"][1]) + 0.5 * float(b["box"][3])) <= (ty + 0.45 * th)
                for b in badges
            )
            cards.append({
                "name": canon or raw_name,
                "rarity": rarity,
                "upgraded": upgraded,
                "customized": customized,
                "is_basic_or_trouble": is_basic,
            })

        # Fallback when stage screenshot has OCR card labels but no tile detections (e.g. lightweight synthetic tests).
        if not cards:
            for lbl in labels:
                ltext = _clean(str(lbl.get("text") or "")).replace("＋", "+")
                if not ltext or len(ltext.rstrip("+")) < 2 or ltext.isdigit():
                    continue
                for part in [p.strip() for p in re.split(r"(?<=\+)", ltext) if p.strip()]:
                    canon, rarity, up, is_basic = _canonical_card_info(part, plan=plan)
                    if canon:
                        cards.append({
                            "name": canon,
                            "rarity": rarity,
                            "upgraded": up or ("+" in part),
                            "customized": False,
                            "is_basic_or_trouble": is_basic,
                        })

    return {"cards": cards, "power": power, "stats": stats}


def extract_memory_profile(bundle: Mapping[str, Any], *, plan: str = "") -> dict[str, Any]:
    """Extract structured Produce & ステージ profile from a captured memory bundle (`main`, `scroll`, `stage`)."""
    main_payload = bundle.get("main") if "main" in bundle else bundle
    scroll_payload = bundle.get("scroll")
    stage_payload = bundle.get("stage")

    produce_card, produce_rarity, produce_upgraded, phase = _extract_produce_card(main_payload, plan=plan)
    ability_lines: list[str] = []
    for src in (main_payload, scroll_payload):
        if src is None:
            continue
        for line in _collect_ability_texts(src):
            if line not in ability_lines:
                ability_lines.append(line)
    # Drop truncated lines that are strict prefixes of a fuller scrolled reading.
    ability_lines = [
        line
        for line in ability_lines
        if not any(other != line and other.startswith(line) for other in ability_lines)
    ]

    joined_ab = "\n".join(ability_lines)
    init_p_points = 0
    for m in re.finditer(r"初期Pポイント\+(\d+)", joined_ab):
        init_p_points = max(init_p_points, int(m.group(1)))

    param_bonuses: dict[tuple[str, float], float] = {}
    for m in re.finditer(r"(ボーカル|ダンス|ビジュアル)?パラメータボーナス\+(\d+(?:\.\d+)?)%", joined_ab):
        stat = m.group(1) or "all"
        val = float(m.group(2))
        param_bonuses[(stat, val)] = val

    sp_rates: dict[tuple[str, float], float] = {}
    for m in re.finditer(r"(ボーカル|ダンス|ビジュアル)?SPレッスン発生率\+(\d+(?:\.\d+)?)%", joined_ab):
        stat = m.group(1) or "all"
        val = float(m.group(2))
        sp_rates[(stat, val)] = val

    init_stats: dict[tuple[str, int], int] = {}
    for m in re.finditer(r"初期(ボーカル|ダンス|ビジュアル)上昇\+(\d+)", joined_ab):
        stat = m.group(1)
        val = int(m.group(2))
        init_stats[(stat, val)] = val

    triggers: list[dict[str, Any]] = []
    seen_triggers: set[tuple[str, int, str]] = set()
    for line in ability_lines:
        m = re.search(r"(\d+)%の確率", line)
        if not m:
            continue
        prob = int(m.group(1))
        kind = "sp" if "SPレッスン" in line else ("exam" if "試験" in line else "lesson")
        eff = next(
            (e for e in ("好調", "集中", "好印象", "やる気", "元気", "体力", "パラメータ") if e in line),
            "other",
        )
        key = (kind, prob, eff)
        if key not in seen_triggers:
            seen_triggers.add(key)
            triggers.append({"kind": kind, "prob": prob, "effect": eff, "text": line})

    max_stamina_bonus = sum(int(m.group(1)) for m in re.finditer(r"最大体力上昇\+(\d+)", joined_ab))
    hp_recovery_bonus = sum(int(m.group(1)) for m in re.finditer(r"体力回復\+(\d+)", joined_ab))
    hp_bonuses = len(re.findall(r"(?:最大体力上昇|体力回復)\+\d+", joined_ab))
    stage_info = _extract_stage_info(stage_payload, plan=plan) if stage_payload is not None else {
        "cards": [],
        "power": None,
        "stats": {},
    }

    return {
        "produce_card": produce_card,
        "produce_card_rarity": produce_rarity,
        "produce_card_upgraded": produce_upgraded,
        "phase": phase,
        "abilities": ability_lines,
        "init_p_points": init_p_points,
        "param_bonuses": sorted(param_bonuses.keys()),
        "sp_lesson_rates": sorted(sp_rates.keys()),
        "init_stats": sorted(init_stats.keys()),
        "triggers": triggers,
        "hp_bonuses": hp_bonuses,
        "max_stamina_bonus": max_stamina_bonus,
        "hp_recovery_bonus": hp_recovery_bonus,
        "stage": stage_info,
    }


_STAT_NAME_TO_IDX: dict[str, int] = {
    "ボーカル": 0,
    "vo": 0,
    "ダンス": 1,
    "da": 1,
    "ビジュアル": 2,
    "vi": 2,
}


def _profile_to_eval_candidate(profile: Mapping[str, Any]) -> dict[str, Any]:
    """Convert an extracted memory profile into the JSON payload for `gk_produce::MemoryEvalCandidate`."""
    param_pct = [0.0, 0.0, 0.0]
    for stat, pct in profile.get("param_bonuses") or ():
        pct_f = float(pct)
        key = str(stat or "all").strip().lower()
        idx = _STAT_NAME_TO_IDX.get(str(stat)) if str(stat) in _STAT_NAME_TO_IDX else _STAT_NAME_TO_IDX.get(key)
        if idx is not None:
            param_pct[idx] += pct_f
        else:
            for i in range(3):
                param_pct[i] += pct_f

    sp_pct = [0.0, 0.0, 0.0]
    for stat, pct in profile.get("sp_lesson_rates") or ():
        pct_f = float(pct)
        key = str(stat or "all").strip().lower()
        idx = _STAT_NAME_TO_IDX.get(str(stat)) if str(stat) in _STAT_NAME_TO_IDX else _STAT_NAME_TO_IDX.get(key)
        if idx is not None:
            sp_pct[idx] += pct_f
        else:
            for i in range(3):
                sp_pct[i] += pct_f

    init_stats = [0, 0, 0]
    for stat, val in profile.get("init_stats") or ():
        val_i = int(val)
        key = str(stat or "").strip().lower()
        idx = _STAT_NAME_TO_IDX.get(str(stat)) if str(stat) in _STAT_NAME_TO_IDX else _STAT_NAME_TO_IDX.get(key)
        if idx is not None:
            init_stats[idx] += val_i

    abilities = [str(line) for line in (profile.get("abilities") or ()) if str(line).strip()]
    joined_ab = "\n".join(abilities)
    max_stamina = int(profile.get("max_stamina_bonus") or 0)
    if max_stamina == 0 and joined_ab:
        max_stamina = sum(int(m.group(1)) for m in re.finditer(r"最大体力上昇\+(\d+)", joined_ab))
    hp_recovery = int(profile.get("hp_recovery_bonus") or 0)
    if hp_recovery == 0 and joined_ab:
        hp_recovery = sum(int(m.group(1)) for m in re.finditer(r"体力回復\+(\d+)", joined_ab))
    if max_stamina == 0 and hp_recovery == 0 and int(profile.get("hp_bonuses") or 0) > 0:
        max_stamina = int(profile.get("hp_bonuses") or 0) * 2

    return {
        "produce_card": str(profile.get("produce_card") or ""),
        "phase": str(profile.get("phase") or ""),
        "init_p_points": int(profile.get("init_p_points") or 0),
        "param_bonus_pct": param_pct,
        "sp_rate_bonus_pct": sp_pct,
        "init_stats": init_stats,
        "max_stamina_bonus": max_stamina,
        "hp_recovery_bonus": hp_recovery,
        "abilities": abilities,
    }


def _memory_target_bonuses(r: Run, data_dir: Path | None = None) -> dict[str, int]:
    """Read optional account preferences and exclude already owned Produce cards."""
    from gk.agent.slot20 import memory_card

    root = data_dir or getattr(getattr(getattr(r, "service", None), "cfg", None), "data", None)
    if root is None:
        return {}
    path = Path(root) / "produce" / "memory_targets.json"
    if not path.is_file():
        return {}
    try:
        targets = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(targets, dict) or any(
            not name or type(value) is not int or not 0 < value <= 0xFFFFFFFF
            for name, value in targets.items()
        ):
            raise ValueError("expected a card name to positive integer bonus map")
        inventory = json.loads((Path(root) / "inventory" / "memories.json").read_text(encoding="utf-8"))
        memories = inventory["memories"]
        if not isinstance(memories, list):
            raise ValueError("expected a memories list")
        owned = {card.get("name") for m in memories if (card := memory_card(m)).get("produce") is True}
        return {name: value for name, value in targets.items() if name not in owned}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        log.warning("Memory target bonuses disabled for %s: %s", path, exc)
        return {}


def _eval_memory_pair_rust(
    prof_a: Mapping[str, Any],
    prof_b: Mapping[str, Any],
    *,
    plan: str = "",
    idol: str = "",
    deals: int = MEMORY_EVAL_DEFAULT_DEALS,
    seed0: int = MEMORY_EVAL_DEFAULT_SEED0,
    target_bonuses: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Run Rust `gk-produce` paired CRN `E[Eval]` evaluation for two candidate memories."""
    from gk.exam import _rust, produce_master

    mod = _rust.load()
    lib = _rust.library()
    master = produce_master._rust_master(None)
    model = None
    try:
        model = _rust.load_distill_model()
    except Exception:
        model = None

    cand_a_json = json.dumps(_profile_to_eval_candidate(prof_a), ensure_ascii=False)
    cand_b_json = json.dumps(_profile_to_eval_candidate(prof_b), ensure_ascii=False)
    return dict(
        mod.PyProduceMaster.eval_memories(
            lib,
            cand_a_json,
            cand_b_json,
            plan=str(plan or ""),
            idol=str(idol or ""),
            deals=max(1, int(deals)),
            seed0=int(seed0),
            workers=_rust.rust_workers(),
            model=model,
            master=master,
            **({"target_bonuses": dict(target_bonuses)} if target_bonuses else {}),
        )
    )


def _format_produce_detail(profile: Mapping[str, Any], breakdown: Mapping[str, Any], *, plan: str, idol: str) -> dict[str, Any]:
    return {
        "total": float(breakdown.get("total_eval", 0.0)),
        "base_eval": float(breakdown.get("base_eval", 0.0)),
        "exam_eval": float(breakdown.get("exam_eval", 0.0)),
        "exam_pt_mean": float(breakdown.get("exam_pt_mean", 0.0)),
        "stat_eval": float(breakdown.get("stat_eval", 0.0)),
        "resource_eval": float(breakdown.get("resource_eval", 0.0)),
        **({"target_bonus": breakdown["target_bonus"]} if "target_bonus" in breakdown else {}),
        "plan": plan,
        "idol": idol,
        "produce_card": str(breakdown.get("resolved_card") or profile.get("produce_card") or ""),
        "produce_card_rarity": str(profile.get("produce_card_rarity") or "").upper(),
        "produce_card_upgraded": bool(profile.get("produce_card_upgraded")),
        "card_in_plan": bool(breakdown.get("card_in_plan", False)),
        "card_resolved": bool(breakdown.get("card_resolved", False)),
        "phase": str(profile.get("phase") or ""),
        "init_p_points": int(profile.get("init_p_points") or 0),
    }


def score_memory_produce(
    profile: Mapping[str, Any],
    *,
    plan: str = "",
    idol: str = "",
    deals: int = MEMORY_EVAL_DEFAULT_DEALS,
    seed0: int = MEMORY_EVAL_DEFAULT_SEED0,
) -> tuple[float, dict[str, Any]]:
    """Score a memory's expected Produce `評価値` (`E[Eval]`) via the Rust simulator."""
    pair = _eval_memory_pair_rust(profile, {}, plan=plan, idol=idol, deals=deals, seed0=seed0)
    cand_a = pair["cand_a"]
    resolved_plan = str(pair.get("plan") or plan)
    resolved_idol = str(pair.get("idol") or idol)
    detail = _format_produce_detail(profile, cand_a, plan=resolved_plan, idol=resolved_idol)
    return float(detail["total"]), detail


def score_memory_stage(profile: Mapping[str, Any]) -> tuple[float, dict[str, Any]]:
    """Score a memory's ステージ tab (Idol Road) utility: upgraded `+`, customized, and rare cards."""
    stage = profile.get("stage") if isinstance(profile.get("stage"), Mapping) else {}
    cards = list(stage.get("cards") or ())
    card_score = 0.0
    upgraded_count = 0
    custom_count = 0
    ssr_count = 0
    sr_count = 0
    for c in cards:
        rarity = str(c.get("rarity") or "").upper()
        card_score += _RARITY_STAGE_SCORE.get(rarity, 5.0)
        if rarity == "SSR":
            ssr_count += 1
        elif rarity == "SR":
            sr_count += 1
        if c.get("upgraded"):
            upgraded_count += 1
            card_score += 45.0
        if c.get("customized"):
            custom_count += 1
            card_score += 70.0
        if c.get("is_basic_or_trouble"):
            card_score -= 15.0

    stats = stage.get("stats") if isinstance(stage.get("stats"), Mapping) else {}
    stat_sum = sum(int(stats.get(k) or 0) for k in ("vo", "da", "vi"))
    power = int(stage.get("power") or 0)
    stat_tie = stat_sum * 0.01 + power * 0.002
    total = round(card_score + stat_tie, 2)
    return total, {
        "total": total,
        "card_count": len(cards),
        "upgraded_count": upgraded_count,
        "custom_count": custom_count,
        "ssr_count": ssr_count,
        "sr_count": sr_count,
        "cards": [c.get("name", "") for c in cards],
        "stat_sum": stat_sum,
        "power": power,
    }


def compare_memories(
    bundle_or_profile_a: Mapping[str, Any],
    bundle_or_profile_b: Mapping[str, Any],
    *,
    plan: str = "",
    idol: str = "",
    tie_margin: float | None = None,
    deals: int = MEMORY_EVAL_DEFAULT_DEALS,
    seed0: int = MEMORY_EVAL_DEFAULT_SEED0,
    target_bonuses: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Deterministically pick `'before'` (Memory A) or `'after'` (Memory B).

    1. Compare plan/idol-aware simulated Produce `E[Eval]` via Rust `gk-produce`
       paired CRN exam rollouts + `StatPlanner` stat trajectory + resource valuation.
    2. When `abs(delta_eval) <= tie_band` (where `tie_band = max(1.645 * paired_se, 1.0)`
       unless overridden via `tie_margin`), break the tie using the captured `ステージ`
       tab Idol Road score (`score_memory_stage`).
    """
    prof_a = (
        bundle_or_profile_a
        if "produce_card" in bundle_or_profile_a and "stage" in bundle_or_profile_a
        else extract_memory_profile(bundle_or_profile_a, plan=plan)
    )
    prof_b = (
        bundle_or_profile_b
        if "produce_card" in bundle_or_profile_b and "stage" in bundle_or_profile_b
        else extract_memory_profile(bundle_or_profile_b, plan=plan)
    )

    pair = _eval_memory_pair_rust(
        prof_a, prof_b, plan=plan, idol=idol, deals=deals, seed0=seed0, target_bonuses=target_bonuses,
    )
    resolved_plan = str(pair.get("plan") or plan)
    resolved_idol = str(pair.get("idol") or idol)
    prod_detail_a = _format_produce_detail(prof_a, pair["cand_a"], plan=resolved_plan, idol=resolved_idol)
    prod_detail_b = _format_produce_detail(prof_b, pair["cand_b"], plan=resolved_plan, idol=resolved_idol)
    prod_a = float(prod_detail_a["total"])
    prod_b = float(prod_detail_b["total"])
    prod_diff = float(pair["delta_eval"])
    paired_se = float(pair["paired_se"])
    tie_band = float(pair["tie_band"])
    win_rate_b = float(pair["win_rate_b"])
    eff_tie_margin = round(float(tie_margin), 2) if tie_margin is not None else tie_band
    within_noise_band = abs(prod_diff) <= eff_tie_margin

    stage_a, stage_detail_a = score_memory_stage(prof_a)
    stage_b, stage_detail_b = score_memory_stage(prof_b)
    stage_diff = round(stage_b - stage_a, 2)

    if prod_diff > eff_tie_margin:
        pick = "after"
        decided_by = "produce_ev"
        reason = (
            f"Memory B leads Produce E[Eval] ({prod_b:.1f} vs {prod_a:.1f}, "
            f"+{prod_diff:.1f} ± {paired_se:.1f} SE, band ±{eff_tie_margin:.1f})"
        )
    elif -prod_diff > eff_tie_margin:
        pick = "before"
        decided_by = "produce_ev"
        reason = (
            f"Memory A leads Produce E[Eval] ({prod_a:.1f} vs {prod_b:.1f}, "
            f"+{-prod_diff:.1f} ± {paired_se:.1f} SE, band ±{eff_tie_margin:.1f})"
        )
    elif stage_diff > 0:
        pick = "after"
        decided_by = "stage_tiebreaker"
        reason = (
            f"Produce E[Eval] within ±{eff_tie_margin:.1f} noise band "
            f"({prod_a:.1f} vs {prod_b:.1f}, SE {paired_se:.1f}); "
            f"Memory B wins ステージ tiebreaker ({stage_b:.1f} vs {stage_a:.1f})"
        )
    elif stage_diff < 0:
        pick = "before"
        decided_by = "stage_tiebreaker"
        reason = (
            f"Produce E[Eval] within ±{eff_tie_margin:.1f} noise band "
            f"({prod_a:.1f} vs {prod_b:.1f}, SE {paired_se:.1f}); "
            f"Memory A wins ステージ tiebreaker ({stage_a:.1f} vs {stage_b:.1f})"
        )
    else:
        pick = "after" if prod_diff >= 0 else "before"
        decided_by = "default_after"
        reason = f"Produce E[Eval] and ステージ tied ({prod_a:.1f} vs {prod_b:.1f}); keeping {pick}"

    return {
        "pick": pick,
        "decided_by": decided_by,
        "plan": resolved_plan,
        "idol": resolved_idol,
        "deals": int(pair.get("deals", deals)),
        "produce_score_a": prod_a,
        "produce_score_b": prod_b,
        "produce_diff": prod_diff,
        "paired_se": paired_se,
        "tie_band": tie_band,
        "tie_margin": eff_tie_margin,
        "win_rate_b": win_rate_b,
        "within_noise_band": within_noise_band,
        "stage_score_a": stage_a,
        "stage_score_b": stage_b,
        "stage_diff": stage_diff,
        "produce_detail_a": prod_detail_a,
        "produce_detail_b": prod_detail_b,
        "stage_detail_a": stage_detail_a,
        "stage_detail_b": stage_detail_b,
        "reason": reason,
    }


def _is_verified_plain_home(v: View) -> tuple[bool, El | None]:
    """Return `(is_plain_home, plain_produce_el)` when `v` is Home/lobby without `プロデュース中`."""
    from gk.agent.produce import _find_home_produce_controls

    active_btn, plain_btn = _find_home_produce_controls(v)
    if active_btn is not None:
        return False, None
    if plain_btn is None:
        return False, None
    if v.is_home:
        return True, plain_btn
    # Lightweight lobby/scenario views (e.g. unit-test fixtures with プロデュース + ミッション/プレゼント).
    has_lobby_chrome = any(
        _clean(e.text) in ("ミッション", "プレゼント", "活動費", "ホーム", "コンテスト")
        for e in v.elements
    )
    return has_lobby_chrome and not v.dialog, plain_btn if has_lobby_chrome else None


def _is_post_produce_scenario_exit(v: View) -> bool:
    """True when `v` has exited to `scenario_select` (e.g. `定期公演『初』` + `プロデュース開始`)."""
    if v.dialog:
        return False
    comp = _compact(v)
    return "プロデュース開始" in comp and ("定期公演" in comp or "シナリオ" in comp)


def _is_memory_reveal_screen(v: View) -> bool:
    """True on the post-generate memory ability reveal screen (ability rows + TAP prompt)."""
    if v.dialog or has_reroll_comparison(v) or is_generated_memory_detail(v):
        return False
    if _find_tap_advance(v) is None:
        return False
    comp = _compact(v)
    return any(tok in comp for tok in ("パラメータボーナス", "レッスン開始", "SPレッスン", "初期", "確率で"))


async def _ensure_comparison_bundles(
    r: Run,
    v: View,
    bundle_a: dict[str, dict[str, Any]],
    bundle_b: dict[str, dict[str, Any]],
    *,
    guard: produce_guard.ProduceGuard | None = None,
) -> tuple[View, dict[str, dict[str, Any]], dict[str, dict[str, Any]], str | None]:
    """Ensure both Memory A and Memory B (with `ステージ` tabs when available) are captured on comparison,
    returning `(view, bundle_a, bundle_b, known_carousel_side)`."""
    anchor = _reroll_carousel_anchor(v)
    cur_side: str | None = None
    if anchor is not None and hasattr(r, "frame"):
        cur_side = _carousel_selected_side(await r.frame(), anchor)
    known_side: str | None = cur_side

    if cur_side == "before":
        if not bundle_a or "stage" not in bundle_a:
            v = await _capture_memory_bundle(r, v, "memory_a", guard=guard, bundle_out=bundle_a)
        if not bundle_b:
            loaded_b = load_artifact_bundle("memory_b")
            if loaded_b:
                bundle_b.update(loaded_b)
        if (not bundle_b or "stage" not in bundle_b) and anchor is not None:
            arrow = _carousel_arrow_target(v, anchor, "after")
            await _guarded_tap(r, v, arrow, "inspect Memory B on carousel", guard=guard)
            await asyncio.sleep(0.4)
            v = await r.scene(what="Memory B comparison view")
            if has_reroll_comparison(v):
                known_side = "after"
                v = await _capture_memory_bundle(r, v, "memory_b", guard=guard, bundle_out=bundle_b)
    else:
        if not bundle_b or "stage" not in bundle_b:
            v = await _capture_memory_bundle(r, v, "memory_b", guard=guard, bundle_out=bundle_b)
        if not bundle_a:
            loaded_a = load_artifact_bundle("memory_a")
            if loaded_a:
                bundle_a.update(loaded_a)
        if (not bundle_a or "stage" not in bundle_a) and anchor is not None:
            arrow = _carousel_arrow_target(v, anchor, "before")
            await _guarded_tap(r, v, arrow, "inspect Memory A on carousel", guard=guard)
            await asyncio.sleep(0.4)
            v = await r.scene(what="Memory A comparison view")
            if has_reroll_comparison(v):
                known_side = "before"
                v = await _capture_memory_bundle(r, v, "memory_a", guard=guard, bundle_out=bundle_a)
    return v, bundle_a, bundle_b, known_side


_POST_MEMORY_ACTION_MIN_Y = 0.70
_SUMMARY_UPPER_TOKENS: tuple[str, ...] = (
    "獲得アイテム",
    "ファン数",
    "親愛度",
    "プロデューサーLV",
    "PLV",
    "ミッション達成",
)
_SUMMARY_HISTORY_TOKENS: tuple[str, ...] = (
    "プロデュース履歴",
    "プロデース履歴",
    "プロデユース履歴",
    "プース履歴",
)
_MAX_UNCHANGED_TAP_STREAK = 4
_MAX_REPEATED_TAP_STREAK = 8


def _is_produce_summary_screen(v: View) -> bool:
    """True on the post-memory `プロデュース 完了` summary screen (non-modal, non-detail)."""
    if (
        v.dialog
        or _has_unverified_modal_cues(v)
        or is_generated_memory_detail(v)
        or has_reroll_comparison(v)
    ):
        return False
    if is_post_memory_completion(v):
        return True
    comp_upper = _compact(v).upper()
    return any(tok in comp_upper for tok in _SUMMARY_UPPER_TOKENS) or any(
        tok in comp_upper for tok in _SUMMARY_HISTORY_TOKENS
    )


async def _find_summary_next_pill(r: Run, v: View) -> El | None:
    """Dynamically locate the orange `次へ` pill on `プロデュース 完了` when OCR drops it."""
    if not _is_produce_summary_screen(v) or not hasattr(r, "frame"):
        return None
    from gk.agent import produce

    upper_bottoms: list[float] = []
    history_tops: list[float] = []
    for e in v.elements:
        ct = _clean(e.text)
        ct_upper = ct.upper()
        if not ct:
            continue
        if any(tok in ct_upper for tok in _SUMMARY_UPPER_TOKENS) and e.box[1] + e.box[3] < 0.75:
            upper_bottoms.append(e.box[1] + e.box[3])
        elif any(tok in ct for tok in _SUMMARY_HISTORY_TOKENS):
            history_tops.append(max(0.0, e.box[1] - 2.0 * e.box[3]))
    if upper_bottoms:
        below = max(upper_bottoms)
    elif history_tops:
        below = min(history_tops)
    else:
        return None
    return await produce._next_pill(r, v, below)


def _view_signature(v: View) -> tuple[tuple[str, str, float, float], ...]:
    """Compact screen fingerprint for detecting repeated taps that make no progress."""
    sig = tuple(
        (e.kind, _clean(e.text), round(e.box[0], 2), round(e.box[1], 2))
        for e in v.elements
        if _clean(e.text)
    )
    if sig:
        return sig
    return tuple((e.kind, "", round(e.box[0], 2), round(e.box[1], 2)) for e in v.elements)


async def run_auto_memory(
    r: Run,
    *,
    initial_view: View | None = None,
    mode: str = "reroll",
    photo_index: int = 6,
    guard: produce_guard.ProduceGuard | None = None,
    state: Any = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Run the full guarded post-produce memory pipeline (photo -> generate -> optional 再生成 ->
    automated Produce EV + ステージ tiebreaker choice -> confirm -> verified return to Home).

    Preserves every spend/safety guard:
    - NEVER spends ジュエル, AP, or real money; NEVER deletes/converts memories.
    - If `再生成` is dimmed, 0 remaining, or opens a modal requiring ジュエル/unsafe cost,
      cancels safely and keeps Memory A cleanly back to Home.
    """
    from gk.agent.actions import Failed
    from gk.agent.produce import (
        MEMORY_GENERATE_RETRY_HOLD_S,
        MEMORY_GENERATE_TAP_HOLD_S,
        _memory_generate_tap_points,
    )

    mode = farm.memory_mode(state, mode)
    want_reroll = mode == "reroll"
    r_args = getattr(r, "args", None) or {}
    plan = str(getattr(state, "plan", "") or r_args.get("plan", "") or "")
    idol = str(getattr(state, "idol", "") or r_args.get("idol", "") or "")

    photo_picked = False
    reroll_opened = False
    reroll_confirmed = False
    skip_reroll_reason: str | None = None if want_reroll else "mode=finish"
    cost_observed = ""
    gen_attempts = 0
    wait_streak = 0
    modal_wait_streak = 0
    memory_generated = bool(getattr(state, "memory_generated", False))
    bundle_a: dict[str, dict[str, Any]] = {}
    bundle_b: dict[str, dict[str, Any]] = {}
    comparison: dict[str, Any] | None = None
    chosen_pick: str | None = None
    chosen_tab_tapped = False
    carousel_known_side: str | None = None
    confirmed_choice = False
    memory_confirm_tapped = False
    memory_confirm_wait_streak = 0
    left_memory_detail = False
    pending_view: View | None = initial_view
    reroll_confirm_wait_streak = 0
    post_reroll_gen_tapped = False
    reroll_detail_wait_streak = 0
    last_tap_target: tuple[str, str, float, float] | None = None
    last_tap_screen: tuple[tuple[str, str, float, float], ...] | None = None
    same_target_streak = 0
    same_screen_tap_streak = 0

    async def _tap(
        v_cur: View,
        el: El,
        reason: str,
        *,
        point: tuple[float, float] | None = None,
        hold: float | None = None,
        allow_cancel: bool = False,
        allow_unknown_dialog: bool = False,
    ) -> None:
        nonlocal last_tap_target, last_tap_screen, same_target_streak, same_screen_tap_streak
        pt = point or el.centre
        target_key = (reason, _clean(el.text), round(pt[0], 2), round(pt[1], 2))
        screen_sig = _view_signature(v_cur)
        if target_key == last_tap_target:
            same_target_streak += 1
            if screen_sig == last_tap_screen:
                same_screen_tap_streak += 1
            else:
                same_screen_tap_streak = 1
                last_tap_screen = screen_sig
        else:
            last_tap_target = target_key
            last_tap_screen = screen_sig
            same_target_streak = 1
            same_screen_tap_streak = 1
        if same_screen_tap_streak > _MAX_UNCHANGED_TAP_STREAK:
            raise Failed(
                f"auto produce-memory aborted: repeated tap {el.text!r} ({reason}) "
                f"made no progress on unchanged screen ({same_screen_tap_streak - 1}x)"
            )
        if same_target_streak > _MAX_REPEATED_TAP_STREAK:
            raise Failed(
                f"auto produce-memory aborted: repeated tap {el.text!r} ({reason}) "
                f"looped without progress ({same_target_streak - 1}x)"
            )
        await _guarded_tap(
            r,
            v_cur,
            el,
            reason,
            guard=guard,
            point=point,
            hold=hold,
            allow_cancel=allow_cancel,
            allow_unknown_dialog=allow_unknown_dialog,
        )

    def _result(summary: str) -> dict[str, Any]:
        return {
            "summary": summary,
            **({"produce_card": _extract_produce_card(bundle_a["main"], plan=plan)[0] or None}
               if mode == "finish" and bundle_a.get("main") else {}),
            "picked": chosen_pick or ("after" if reroll_confirmed else "before"),
            "rerolled": bool(reroll_confirmed),
            "cost": cost_observed or None,
            "skipped_reroll": skip_reroll_reason,
            "comparison": comparison,
            "memory_generated": memory_generated,
        }

    for _ in range(140):
        if pending_view is not None:
            v = pending_view
            pending_view = None
        else:
            v = await r.scene(what="auto post-produce memory flow")

        if _is_loading_or_waiting(v):
            wait_streak += 1
            if wait_streak > 45:
                raise Failed(f"timed out waiting on loading/transition ({v.name})")
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if _is_daily_reset_or_title(v):
            wait_streak = 0
            if hasattr(r, "home"):
                home_v = await _safe_home(r)
                plain_ok, plain_btn = _is_verified_plain_home(home_v)
                if plain_ok and plain_btn is not None:
                    return _result(f"returned cleanly to Home ({plain_btn.text!r})")
                pending_view = await _resume_from_home(r, home_v)
                continue
            raise Failed(f"daily reset / title screen without home() recovery ({v.name})")

        plain_ok, plain_btn = _is_verified_plain_home(v)
        if plain_ok and plain_btn is not None and (left_memory_detail or memory_generated or photo_picked or confirmed_choice):
            return _result(f"finished produce-memory ({chosen_pick or 'current'}); Home verified ({plain_btn.text!r})")
        if not hasattr(r, "home") and (gen_attempts > 0 or left_memory_detail or memory_generated) and _is_post_produce_scenario_exit(v):
            return _result(f"finished produce-memory ({chosen_pick or 'current'})")
        if v.is_home and not (left_memory_detail or confirmed_choice):
            pending_view = await _resume_from_home(r, v)
            continue

        # Check reroll confirmation modal BEFORE generic danger abort because valid マニー cost
        # triggers `premium_shop:マニー` in Rust classify_danger while still safe for 再生成.
        if _is_reroll_confirm_modal(v):
            wait_streak = 0
            if not want_reroll or skip_reroll_reason is not None or not reroll_opened:
                reason = skip_reroll_reason or (
                    "mode=finish" if not want_reroll else "unexpected_reroll_confirm_modal"
                )
                await r.step(f"SKIPPED unexpected/disallowed 再生成 modal ({reason}); cancelling")
                skip_reroll_reason = reason
                reroll_opened = False
                if cancel_btn := _find_cancel_button(v):
                    await _tap(
                        v, cancel_btn, "cancel disallowed 再生成 modal", allow_cancel=True
                    )
                    continue
                raise Failed(f"disallowed 再生成 modal without cancel control: {_joined(v)[:140]!r}")
            if reroll_confirmed:
                reroll_confirm_wait_streak += 1
                if reroll_confirm_wait_streak >= 8:
                    raise Failed("再生成 confirmation modal persisted after confirm")
                await r.step(f"waiting for confirmed 再生成 modal to dismiss ({reroll_confirm_wait_streak}/8)")
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            await _dump_scene_and_frame(r, v, "reroll_confirm")
            allowed, cost_txt, reason = assess_reroll_confirm_safety(v)
            if not allowed:
                await r.step(f"SKIPPED 再生成 safely ({reason}); keeping Memory A")
                skip_reroll_reason = reason
                reroll_opened = False
                if cancel_btn := _find_cancel_button(v):
                    await _tap(v, cancel_btn, "cancel unsafe 再生成 modal", allow_cancel=True)
                continue
            cost_observed = cost_txt
            confirm_btn = _find_reroll_confirm_button(v)
            assert confirm_btn is not None
            await r.step(f"verified 再生成 modal safe: cost={cost_observed!r} ({reason})")
            reroll_confirmed = True
            reroll_confirm_wait_streak = 0
            post_reroll_gen_tapped = False
            reroll_detail_wait_streak = 0
            gen_attempts = 0
            await r.tap(confirm_btn, f"confirm guarded 再生成 ({cost_observed})")
            continue

        report = produce_guard.classify_danger(v)
        if report.dangerous:
            raise produce_guard.GuardBlocked(
                f"produce-memory aborted on dangerous screen ({', '.join(report.categories)}): {report.screen_summary}",
                category=report.categories[0] if report.categories else "danger",
                report=report,
            )

        from gk.agent import actions as _actions

        is_post_choice_event_or_reward = (
            _actions._is_scenario_event_pt_summary(v)
            or _actions._reward_received_close_button(v) is not None
            or _actions._produce_finish_summary_button(v) is not None
        )
        if _is_memory_confirm_modal(v) or (
            v.dialog and confirmed_choice and not is_post_choice_event_or_reward
        ):
            wait_streak = 0
            if memory_confirm_tapped:
                memory_confirm_wait_streak += 1
                if memory_confirm_wait_streak >= 10:
                    raise Failed("メモリー確定確認 modal persisted after confirm")
                await r.step(
                    f"waiting for メモリー確定確認 modal to clear ({memory_confirm_wait_streak}/10)"
                )
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            await _dump_scene_and_frame(r, v, "choose_confirm")
            safe, dlg_confirm, reason = _assess_memory_confirm_safety(v, pick=chosen_pick)
            if not safe:
                if cbtn := _find_cancel_button(v):
                    await _tap(v, cbtn, "cancel unsafe choose modal", allow_cancel=True)
                raise Failed(f"aborted choose modal ({reason}): {_joined(v)[:140]!r}")
            if dlg_confirm is not None:
                await r.step(f"verified memory selection modal: {_joined(v)[:120]}")
                confirmed_choice = True
                memory_confirm_tapped = True
                memory_confirm_wait_streak = 0
                await _tap(
                    v,
                    dlg_confirm,
                    f"confirm {chosen_pick or 'selected'} memory selection modal",
                    allow_unknown_dialog=True,
                )
                continue
            memory_confirm_wait_streak += 1
            if memory_confirm_wait_streak >= 6:
                raise Failed(f"memory confirm modal missing active confirm button: {_joined(v)[:140]!r}")
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if has_reroll_comparison(v):
            wait_streak = 0
            memory_generated = True
            reroll_confirmed = True
            post_reroll_gen_tapped = True
            if comparison is None:
                await _dump_scene_and_frame(r, v, "memory_compare", extra={"cost": cost_observed})
                v, bundle_a, bundle_b, carousel_known_side = await _ensure_comparison_bundles(
                    r, v, bundle_a, bundle_b, guard=guard
                )
                comparison = compare_memories(
                    bundle_a, bundle_b, plan=plan, idol=idol,
                    target_bonuses=_memory_target_bonuses(r, data_dir) if want_reroll else None,
                )
                chosen_pick = str(comparison["pick"])
                await r.step(f"auto memory compare picked {chosen_pick}: {comparison['reason']}")

            pick = chosen_pick or "after"
            # Case A: Carousel (`獲得するメモリーを選択してください` / `再生成N回目` + `<` `>` + `決定`).
            if (anchor := _reroll_carousel_anchor(v)) is not None or "獲得するメモリーを選択" in _compact(v):
                confirm_btn = _find_button(v, ("このメモリーにする", "選択する", "決定する", "決定", "次へ"))
                if confirm_btn is None and hasattr(r, "frame") and not v.dialog:
                    if box := contest.orange_button(await r.frame()):
                        confirm_btn = El("button", box, "決定", "primary")
                if anchor is not None and (hasattr(r, "frame") or carousel_known_side is not None):
                    side = _carousel_selected_side(await r.frame(), anchor) if hasattr(r, "frame") else None
                    effective_side = side if side is not None else carousel_known_side
                    if effective_side is not None and effective_side != pick:
                        arrow = _carousel_arrow_target(v, anchor, pick)
                        await _tap(
                            v, arrow, f"switch memory carousel from {effective_side} to {pick}"
                        )
                        carousel_known_side = pick
                        chosen_tab_tapped = True
                        await asyncio.sleep(0.4)
                        continue
                    if effective_side is None and not chosen_tab_tapped and pick == "before":
                        arrow = _carousel_arrow_target(v, anchor, "before")
                        await _tap(v, arrow, "switch memory carousel to before")
                        carousel_known_side = "before"
                        chosen_tab_tapped = True
                        await asyncio.sleep(0.4)
                        continue
                if confirm_btn is None:
                    raise Failed("could not find 決定 button on memory comparison screen")
                await r.step(f"verified {pick} memory selected; tapping 「{confirm_btn.text}」")
                await _tap(v, confirm_btn, f"confirm {pick} memory choice")
                confirmed_choice = True
                memory_confirm_tapped = False
                memory_confirm_wait_streak = 0
                continue

            # Case B: Tabbed `再生成前` / `再生成後` comparison screen.
            target_text = "再生成前" if pick == "before" else "再生成後"
            target_el = _find_choice_option(v, target_text)
            if target_el is None:
                raise Failed(f"could not locate {target_text!r} on comparison screen")
            confirm_btn = _find_button(v, ("このメモリーにする", "選択する", "決定する", "決定", "次へ"))
            if not chosen_tab_tapped and target_el.state != "selected":
                await _tap(v, target_el, f"select {target_text}")
                chosen_tab_tapped = True
                await asyncio.sleep(0.4)
                continue
            if confirm_btn is None:
                raise Failed(f"could not find confirm/次へ button for {target_text} on comparison screen")
            await _tap(v, confirm_btn, f"confirm {target_text}")
            confirmed_choice = True
            memory_confirm_tapped = False
            memory_confirm_wait_streak = 0
            continue

        if is_photo_save_confirm(v):
            wait_streak = 0
            btn = _find_button(v, ("決定", "決定する"))
            assert btn is not None
            await _tap(v, btn, "confirm end-of-produce memory photo save")
            continue

        if is_photo_select_screen(v):
            wait_streak = 0
            if not photo_picked:
                cells = find_photo_cells(v)
                if len(cells) >= 2:
                    idx = max(0, min(photo_index - 1, len(cells) - 1))
                    badge, pt = cells[idx]
                    await r.step(f"selected 自動撮影 photo cell {idx + 1}/{len(cells)} at {pt}")
                    await _tap(v, badge, f"select 自動撮影 photo #{idx + 1}", point=pt)
                    photo_picked = True
                    await asyncio.sleep(0.4)
                    continue
                photo_picked = True
            next_btn = await _next_button(r, v)
            if next_btn is None:
                wait_streak += 1
                if wait_streak >= 4:
                    raise Failed(f"could not locate 次へ on photo selection ({v.name})")
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            await _tap(v, next_btn, "advance selected memory photo")
            continue

        if is_memory_generate_screen(v):
            wait_streak = 0
            gen_el = _find_generate_control(v)
            assert gen_el is not None
            primary_pt, retry_pt = _memory_generate_tap_points(gen_el)
            pt = retry_pt if gen_attempts > 0 and retry_pt != primary_pt else primary_pt
            hold = MEMORY_GENERATE_RETRY_HOLD_S if gen_attempts > 0 else MEMORY_GENERATE_TAP_HOLD_S
            gen_attempts += 1
            if reroll_confirmed:
                post_reroll_gen_tapped = True
                reroll_detail_wait_streak = 0
                bundle_b.clear()
            await _tap(v, gen_el, "generate produce memory", point=pt, hold=hold)
            await asyncio.sleep(0.6)
            continue

        if is_generated_memory_detail(v):
            wait_streak = 0
            memory_generated = True
            if (
                reroll_confirmed
                and not post_reroll_gen_tapped
                and not confirmed_choice
                and reroll_detail_wait_streak < 12
            ):
                reroll_detail_wait_streak += 1
                await r.step(f"waiting for post-再生成 MEMORY/生成 screen ({reroll_detail_wait_streak}/12)")
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            rem = _reroll_remaining_count(v)
            reroll_btn = _find_reroll_button(v)
            can_reroll = (
                want_reroll
                and skip_reroll_reason is None
                and not reroll_confirmed
                and reroll_btn is not None
                and reroll_btn.state != "dim"
                and rem != 0
            )
            if not can_reroll:
                if want_reroll and not reroll_confirmed and skip_reroll_reason is None:
                    skip_reroll_reason = "再生成 unavailable or 0 remaining"
                    await r.step("再生成 unavailable or 0 remaining; keeping Memory A")
                if not bundle_a and not reroll_confirmed:
                    v = await _capture_memory_bundle(r, v, "memory_a", guard=guard, bundle_out=bundle_a)
                elif reroll_confirmed and not bundle_b:
                    v = await _capture_memory_bundle(r, v, "memory_b", guard=guard, bundle_out=bundle_b)
                if not is_generated_memory_detail(v):
                    pending_view = v
                    continue
                # A reroll creates B, but the final detail can show either comparison winner.
                if chosen_pick is None:
                    chosen_pick = "after" if reroll_confirmed else "before"
                next_btn = await _next_button(r, v)
                if next_btn is None:
                    raise Failed(f"could not find 次へ on generated memory detail ({v.name})")
                await _tap(v, next_btn, f"keep {chosen_pick} memory and continue")
                left_memory_detail = True
                continue

            if not reroll_opened:
                v = await _capture_memory_bundle(r, v, "memory_a", guard=guard, bundle_out=bundle_a)
                reroll_btn = _find_reroll_button(v)
                rem = _reroll_remaining_count(v)
                if reroll_btn is None or reroll_btn.state == "dim" or rem == 0:
                    skip_reroll_reason = "再生成 unavailable after inspecting Memory A"
                    await r.step(f"{skip_reroll_reason}; keeping Memory A")
                    pending_view = v
                    continue
                reroll_opened = True
                await r.step(f"Memory A captured; tapping 再生成 (remaining={rem})")
                # `再生成` opens the confirmation modal guarded by `assess_reroll_confirm_safety`;
                # screen danger was already verified clean above.
                await r.tap(reroll_btn, "open memory 再生成 confirmation")
                continue

            modal_wait_streak += 1
            if modal_wait_streak >= 8:
                skip_reroll_reason = "timed out waiting for 再生成 confirmation modal"
                await r.step(f"{skip_reroll_reason}; keeping Memory A")
                reroll_opened = False
                pending_view = v
                continue
            await r.step(f"waiting for 再生成 confirmation modal ({modal_wait_streak}/8)")
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if _is_memory_reveal_screen(v):
            wait_streak = 0
            memory_generated = True
            tap_el = _find_tap_advance(v)
            assert tap_el is not None
            await _tap(v, tap_el, "advance memory reveal")
            continue

        if not v.dialog and (tap_el := _find_tap_advance(v)):
            wait_streak = 0
            await _tap(v, tap_el, "advance post-memory screen")
            continue

        if _actions._is_scenario_event_pt_summary(v):
            target = await _actions._scenario_event_pt_target(r, v)
            if target is not None:
                wait_streak = 0
                await _tap(v, target, "dismiss scenario event Pt summary")
                left_memory_detail = True
                continue
            wait_streak += 1
            if wait_streak > 45:
                raise Failed(f"auto produce-memory stalled on scenario event Pt summary ({v.name})")
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if close_btn := _actions._reward_received_close_button(v):
            wait_streak = 0
            is_close = like(close_btn.text, "閉じる")
            await _tap(
                v,
                close_btn,
                "close post-produce reward popup",
                allow_cancel=is_close,
                allow_unknown_dialog=not is_close,
            )
            left_memory_detail = True
            continue

        if ok_btn := _actions._ranking_pt_update_ok_button(v):
            wait_streak = 0
            await _tap(v, ok_btn, "dismiss プロデューサーランキングPt更新")
            left_memory_detail = True
            continue

        if dismiss_el := _actions._achievement_unlock_dismiss_target(v):
            wait_streak = 0
            is_close = like(dismiss_el.text, "閉じる")
            await _tap(
                v,
                dismiss_el,
                "dismiss post-produce achievement/title screen",
                allow_cancel=is_close,
            )
            left_memory_detail = True
            continue

        if finish_btn := _actions._produce_finish_summary_button(v):
            wait_streak = 0
            await _tap(
                v,
                finish_btn,
                "finish post-produce summary",
                allow_unknown_dialog=bool(v.dialog),
            )
            left_memory_detail = True
            if not hasattr(r, "home"):
                return _result(f"finished produce-memory ({chosen_pick or 'current'})")
            continue

        if cancel_btn := _actions._follow_confirm_cancel_button(v):
            wait_streak = 0
            await _tap(
                v,
                cancel_btn,
                "decline rental follow (フォロー確認 -> キャンセル)",
                allow_cancel=True,
            )
            left_memory_detail = True
            continue

        if _is_unexpected_modal(v):
            wait_streak = 0
            if cancel_btn := _find_cancel_button(v):
                await _tap(
                    v,
                    cancel_btn,
                    "cancel unexpected modal during auto memory",
                    allow_cancel=True,
                )
            raise Failed(f"aborted auto produce-memory on unexpected modal: {_joined(v)[:140]!r}")

        ok_btn = _find_button(v, ("完了", "OK", "終了", "次へ"), min_y=_POST_MEMORY_ACTION_MIN_Y)
        if ok_btn is None and not _has_unverified_modal_cues(v):
            ok_btn = await _find_summary_next_pill(r, v)

        if ok_btn is not None and not _has_unverified_modal_cues(v):
            if "履歴" not in _clean(ok_btn.text):
                wait_streak = 0
                is_terminal_btn = _clean(ok_btn.text) in ("完了", "終了")
                await _tap(v, ok_btn, "advance post-memory result")
                left_memory_detail = True
                if is_terminal_btn and not hasattr(r, "home"):
                    return _result(f"finished produce-memory ({chosen_pick or 'current'})")
                continue

        if is_post_memory_completion(v):
            wait_streak = 0
            left_memory_detail = True
            if hasattr(r, "home"):
                home_v = await _safe_home(r)
                plain_ok, plain_btn = _is_verified_plain_home(home_v)
                if not plain_ok or plain_btn is None:
                    raise Failed(f"returned to Home, but plain プロデュース not verified ({home_v.name})")
                return _result(f"finished produce-memory ({chosen_pick or 'current'}); Home verified ({plain_btn.text!r})")
            return _result(f"finished produce-memory ({chosen_pick or 'current'})")

        if (
            left_memory_detail
            and hasattr(r, "home")
            and not _is_memory_confirm_modal(v)
            and not _has_unverified_modal_cues(v)
        ):
            home_v = await _safe_home(r)
            plain_ok, plain_btn = _is_verified_plain_home(home_v)
            if plain_ok and plain_btn is not None:
                return _result(f"finished produce-memory ({chosen_pick or 'current'}); Home verified ({plain_btn.text!r})")

        # Tolerate post-generate memory reveal animations (blank / glyph / stat roll frames).
        wait_streak += 1
        if wait_streak > 45:
            raise Failed(f"auto produce-memory stalled on unrecognized screen ({v.name})")
        r.tapped_at = v.ts
        await asyncio.sleep(0.5)

    raise Failed("auto produce-memory exceeded step budget")


async def _run_choose(r: Run, pick: str) -> str:
    from gk.agent.actions import Failed
    from gk.agent.produce import (
        MEMORY_GENERATE_RETRY_HOLD_S,
        MEMORY_GENERATE_TAP_HOLD_S,
        _memory_generate_tap_points,
    )

    chosen_tab_tapped = False
    carousel_known_side: str | None = None
    confirmed_choice = False
    memory_confirm_tapped = False
    memory_confirm_wait_streak = 0
    left_memory_detail = False
    gen_attempts = 0
    auto_comparison: dict[str, Any] | None = None
    bundle_a: dict[str, dict[str, Any]] = {}
    bundle_b: dict[str, dict[str, Any]] = {}

    for _ in range(70):
        v = await r.scene(what="memory choice / completion flow")
        if _is_loading_or_waiting(v):
            r.tapped_at = v.ts
            await asyncio.sleep(0.7)
            continue

        if _is_daily_reset_or_title(v):
            home_v = await _safe_home(r)
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(home_v)
            if active_btn is None and plain_btn is not None:
                return f"returned cleanly to Home ({plain_btn.text!r})"
            v = await _resume_from_home(r, home_v)
            continue

        if v.is_home and (left_memory_detail or confirmed_choice):
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(v)
            if active_btn is not None:
                raise Failed(f"returned to Home, but プロデュース中 still active ({active_btn.text!r})")
            if plain_btn is None:
                raise Failed(f"on Home without プロデュース button ({v.name})")
            return f"finished produce-memory ({pick}); Home verified ({plain_btn.text!r})"

        report = produce_guard.classify_danger(v)
        if report.dangerous:
            raise produce_guard.GuardBlocked(
                f"produce-memory choose aborted on danger ({', '.join(report.categories)}): {report.screen_summary}",
                category=report.categories[0] if report.categories else "danger",
                report=report,
            )

        from gk.agent import actions as _actions

        is_post_choice_event_or_reward = (
            _actions._is_scenario_event_pt_summary(v)
            or _actions._reward_received_close_button(v) is not None
            or _actions._produce_finish_summary_button(v) is not None
        )
        if _is_memory_confirm_modal(v) or (
            v.dialog and confirmed_choice and not is_post_choice_event_or_reward
        ):
            if memory_confirm_tapped:
                memory_confirm_wait_streak += 1
                if memory_confirm_wait_streak >= 10:
                    raise Failed("メモリー確定確認 modal persisted after confirm")
                await r.step(
                    f"waiting for メモリー確定確認 modal to clear ({memory_confirm_wait_streak}/10)"
                )
                r.tapped_at = v.ts
                await asyncio.sleep(0.5)
                continue
            await _dump_scene_and_frame(r, v, "choose_confirm")
            safe, dlg_confirm, reason = _assess_memory_confirm_safety(v, pick=pick)
            if not safe:
                if cbtn := _find_cancel_button(v):
                    await _guarded_tap(r, v, cbtn, "cancel unsafe choose modal", allow_cancel=True)
                raise Failed(f"aborted choose modal ({reason}): {_joined(v)[:140]!r}")
            if dlg_confirm is not None:
                await r.step(f"verified memory selection modal: {_joined(v)[:120]}")
                confirmed_choice = True
                memory_confirm_tapped = True
                memory_confirm_wait_streak = 0
                await _guarded_tap(
                    r,
                    v,
                    dlg_confirm,
                    f"confirm {pick} memory selection modal",
                    allow_unknown_dialog=True,
                )
                continue
            memory_confirm_wait_streak += 1
            if memory_confirm_wait_streak >= 6:
                raise Failed(f"memory confirm modal missing active confirm button: {_joined(v)[:140]!r}")
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if has_reroll_comparison(v):
            if pick == "current":
                raise Failed("on memory selection comparison screen; pass pick=before, pick=after, or pick=auto")
            if pick == "auto":
                if auto_comparison is None:
                    v, bundle_a, bundle_b, carousel_known_side = await _ensure_comparison_bundles(r, v, bundle_a, bundle_b)
                    auto_comparison = compare_memories(
                        bundle_a,
                        bundle_b,
                        plan=str(r.args.get("plan", "")),
                        idol=str(r.args.get("idol", "")),
                        target_bonuses=_memory_target_bonuses(r),
                    )
                    pick = str(auto_comparison["pick"])
                    await r.step(f"auto memory compare picked {pick}: {auto_comparison['reason']}")

            # Case A: Live carousel screen (`獲得するメモリーを選択してください` / `再生成1回目` + `<` `>` + `決定`).
            if (anchor := _reroll_carousel_anchor(v)) is not None or "獲得するメモリーを選択" in _compact(v):
                confirm_btn = _find_button(v, ("このメモリーにする", "選択する", "決定する", "決定", "次へ"))
                if confirm_btn is None and hasattr(r, "frame") and not v.dialog:
                    if box := contest.orange_button(await r.frame()):
                        confirm_btn = El("button", box, "決定", "primary")
                if anchor is not None and (hasattr(r, "frame") or carousel_known_side is not None):
                    side = _carousel_selected_side(await r.frame(), anchor) if hasattr(r, "frame") else None
                    effective_side = side if side is not None else carousel_known_side
                    if effective_side is not None and effective_side != pick:
                        arrow = _carousel_arrow_target(v, anchor, pick)
                        await _guarded_tap(r, v, arrow, f"switch memory carousel from {effective_side} to {pick}")
                        carousel_known_side = pick
                        chosen_tab_tapped = True
                        await asyncio.sleep(0.5)
                        continue
                    if effective_side is None and not chosen_tab_tapped and pick == "before":
                        arrow = _carousel_arrow_target(v, anchor, "before")
                        await _guarded_tap(r, v, arrow, "switch memory carousel to before")
                        carousel_known_side = "before"
                        chosen_tab_tapped = True
                        await asyncio.sleep(0.5)
                        continue
                if confirm_btn is None:
                    raise Failed("could not find 決定 button on memory comparison screen")
                await r.step(f"verified {pick} memory selected on carousel; tapping 「{confirm_btn.text}」")
                await _guarded_tap(r, v, confirm_btn, f"confirm {pick} memory choice")
                confirmed_choice = True
                memory_confirm_tapped = False
                memory_confirm_wait_streak = 0
                continue

            # Case B: Tabbed `再生成前` / `再生成後` comparison screen.
            target_text = "再生成前" if pick == "before" else "再生成後"
            target_el = _find_choice_option(v, target_text)
            if target_el is None:
                raise Failed(f"could not locate {target_text!r} on comparison screen")

            confirm_btn = _find_button(v, ("このメモリーにする", "選択する", "決定する", "決定", "次へ"))
            if v.dialog and confirm_btn is not None:
                await _guarded_tap(r, v, confirm_btn, f"confirm {target_text} choice")
                confirmed_choice = True
                memory_confirm_tapped = False
                memory_confirm_wait_streak = 0
                continue
            if not chosen_tab_tapped or target_el.state != "selected":
                await _guarded_tap(r, v, target_el, f"select {target_text}")
                chosen_tab_tapped = True
                await asyncio.sleep(0.5)
                continue
            if confirm_btn is not None:
                await _guarded_tap(r, v, confirm_btn, f"confirm {target_text}")
                confirmed_choice = True
                memory_confirm_tapped = False
                memory_confirm_wait_streak = 0
                continue
            raise Failed(f"could not find confirm/次へ button for {target_text} on comparison screen")

        if is_memory_generate_screen(v):
            gen_el = _find_generate_control(v)
            assert gen_el is not None
            primary_pt, retry_pt = _memory_generate_tap_points(gen_el)
            pt = retry_pt if gen_attempts > 0 and retry_pt != primary_pt else primary_pt
            hold = MEMORY_GENERATE_RETRY_HOLD_S if gen_attempts > 0 else MEMORY_GENERATE_TAP_HOLD_S
            gen_attempts += 1
            await _guarded_tap(r, v, gen_el, "generate produce memory", point=pt, hold=hold)
            await asyncio.sleep(0.6)
            continue

        if is_generated_memory_detail(v):
            if pick == "before" and not confirmed_choice:
                raise Failed("requested pick=before, but no 再生成前/再生成後 comparison screen is visible")
            if pick == "auto":
                pick = "current"
            next_btn = await _next_button(r, v)
            if next_btn is None:
                raise Failed(f"could not find 次へ on generated memory detail ({v.name})")
            await _guarded_tap(r, v, next_btn, f"confirm {pick} memory and continue")
            left_memory_detail = True
            continue

        if not v.dialog and (tap_el := _find_tap_advance(v)):
            await _guarded_tap(r, v, tap_el, "advance post-memory screen")
            continue

        if _actions._is_scenario_event_pt_summary(v):
            target = await _actions._scenario_event_pt_target(r, v)
            if target is not None:
                await _guarded_tap(r, v, target, "dismiss scenario event Pt summary")
                left_memory_detail = True
                continue
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if close_btn := _actions._reward_received_close_button(v):
            is_close = like(close_btn.text, "閉じる")
            await _guarded_tap(
                r,
                v,
                close_btn,
                "close post-produce reward popup",
                allow_cancel=is_close,
                allow_unknown_dialog=not is_close,
            )
            left_memory_detail = True
            continue

        if ok_btn := _actions._ranking_pt_update_ok_button(v):
            await _guarded_tap(r, v, ok_btn, "dismiss プロデューサーランキングPt更新")
            left_memory_detail = True
            continue

        if dismiss_el := _actions._achievement_unlock_dismiss_target(v):
            is_close = like(dismiss_el.text, "閉じる")
            await _guarded_tap(
                r,
                v,
                dismiss_el,
                "dismiss post-produce achievement/title screen",
                allow_cancel=is_close,
            )
            left_memory_detail = True
            continue

        if finish_btn := _actions._produce_finish_summary_button(v):
            await _guarded_tap(
                r,
                v,
                finish_btn,
                "finish post-produce summary",
                allow_unknown_dialog=bool(v.dialog),
            )
            left_memory_detail = True
            continue

        if cancel_btn := _actions._follow_confirm_cancel_button(v):
            await _guarded_tap(
                r,
                v,
                cancel_btn,
                "decline rental follow (フォロー確認 -> キャンセル)",
                allow_cancel=True,
            )
            left_memory_detail = True
            continue

        if _is_unexpected_modal(v):
            if cbtn := _find_cancel_button(v):
                await _guarded_tap(r, v, cbtn, "cancel unexpected modal during choose", allow_cancel=True)
            raise Failed(f"aborted choose on unexpected modal: {_joined(v)[:140]!r}")

        ok_btn = _find_button(v, ("完了", "OK", "終了", "次へ"), min_y=_POST_MEMORY_ACTION_MIN_Y)
        if ok_btn is None and not _has_unverified_modal_cues(v):
            ok_btn = await _find_summary_next_pill(r, v)

        if ok_btn is not None and not _has_unverified_modal_cues(v):
            if "履歴" not in _clean(ok_btn.text):
                await _guarded_tap(r, v, ok_btn, "advance post-memory result")
                left_memory_detail = True
                continue

        if is_post_memory_completion(v):
            left_memory_detail = True
            if hasattr(r, "home"):
                home_v = await _safe_home(r)
                from gk.agent.produce import _find_home_produce_controls
                active_btn, plain_btn = _find_home_produce_controls(home_v)
                if active_btn is not None:
                    raise Failed(f"returned to Home, but プロデュース中 still active ({active_btn.text!r})")
                if plain_btn is None:
                    raise Failed(f"on Home without プロデュース button ({home_v.name})")
                return f"finished produce-memory ({pick}); Home verified ({plain_btn.text!r})"
            r.tapped_at = v.ts
            await asyncio.sleep(0.5)
            continue

        if (
            left_memory_detail
            and hasattr(r, "home")
            and not _is_memory_confirm_modal(v)
            and not _has_unverified_modal_cues(v)
        ):
            home_v = await _safe_home(r)
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(home_v)
            if active_btn is None and plain_btn is not None:
                return f"finished produce-memory ({pick}); Home verified ({plain_btn.text!r})"

        r.tapped_at = v.ts
        await asyncio.sleep(0.7)

    raise Failed("produce-memory choose exceeded step budget")


async def produce_memory(r: Run) -> str:
    """Guarded memory photo selection, optional 再生成 reroll, and completion to Home."""
    mode = str(r.args.get("mode", "reroll"))
    pick = str(r.args.get("pick", "current"))
    try:
        photo_index = max(1, int(str(r.args.get("photo_index", "6"))))
    except ValueError:
        photo_index = 6

    if mode == "reroll":
        return await _run_reroll(r, photo_index=photo_index)
    if mode == "choose":
        return await _run_choose(r, pick=pick)
    if mode == "auto":
        return str((await run_auto_memory(r, mode="reroll", photo_index=photo_index))["summary"])
    if mode == "finish":
        return str((await run_auto_memory(r, mode="finish", photo_index=photo_index))["summary"])
    raise ValueError(f"unsupported produce-memory mode {mode!r}")
