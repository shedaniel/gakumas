"""アイドルへの道: read a stage battle off the screen and play it with the exam engine (gk.exam).

The battle screen (docs/screens.md, アイドルへの道) is read in pieces, each OCR'd in one call by pasting
the regions onto a blank canvas, spaced apart so neighbours do not merge:

- the HUD: turns left (the dial top left), this turn's multiplier, 体力 and 元気 (by the bar top right),
  our score (the biggest number in the ranking row), and the hand's name labels along the bottom;
- the status list, which a tap on any status icon (the left column) opens: every status by name with
  its value (好印象 33ターン, パラメータ上昇量減少 20% 1ターン, …);
- the turn schedule, which a tap on the event icon (or the dial) opens: each later turn's parameter
  (ボーカル/ダンス/ビジュアル), the three multipliers, the 応援/トラブル events, and 「N位以上で合格」;
- the deck, from 所持スキルカード (the cards button by the menu) in its list mode: every card's name
  under its pile (手札, 山札, 捨札, 除外).

The exam engine keeps a mirror of the battle: the deck's cards from the P図鑑 catalogue by name, the
turn multipliers from the schedule. Before each decision the mirror takes what is on screen (hand,
体力, 元気, statuses, turn), the search picks a card or SKIP, and the card is tapped twice (once shows
its preview, the second plays it).
"""
from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import math
import os
import random
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Mapping
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from gk.agent import battle_targets, doom, exam_observation, ocr_norm, pile_scan, supply
from gk.agent.ahead import Ahead, search_key
from gk.agent.lesson_hud import lesson_boxes, lesson_hp, lesson_meter, lesson_turn, lesson_turn_extra
from gk.agent.scene import El, View, fix_ocr, like, norm
from gk.agent.timing import clock, nap
from gk.exam import deals, resolve, search, sim, traces
from gk.exam.effects import Zone, load_cards, normalise

if TYPE_CHECKING:
    from gk.agent.actions import Run
    from gk.agent.produce_guard import ProduceGuard

log = logging.getLogger("gk.road")

W, H = 540, 960
# Regions of the battle HUD (x, y, w, h) in 540x960 frame pixels.
HUD = {
    "mult": (84, 38, 92, 100),
    "score": (160, 96, 380, 30),
    "hand": (0, 818, 540, 42),
    "skip": (468, 584, 64, 50),
}
# Lone digits get lost on a busy canvas: these go in a read of their own, enlarged (the dial inverted).
DIGITS = {
    "turn": (18, 42, 50, 72, 3, 1),
    "hp": (431, 156, 48, 28, 3),  # fallback when hp_box() does not find the green heart
}
AHEAD_AFTER_PLAY = 3.0
MAX_SCORE_STAGES = {24}  # stages scored for points, not rank (docs/roadmap: road solver objectives)
_DRINK_MATCH_SIZE = 50
_DRINK_SEARCH_DX = 12
_DRINK_SEARCH_DY = 8
_DRINK_MASK_RADIUS = 0.36
_DRINK_MATCH_MIN = 0.55
_DRINK_ICON_CACHE: dict[Path, list[tuple[str, np.ndarray]]] = {}
_DRINK_CIRCLE_MASK: np.ndarray | None = None
LESSON_OVER_MARKERS: tuple[str, ...] = (
    "レッスン終了",
    "試験終了",
    "獲得パラメータ",
    "上昇した",
    "UP!",
    "合格",
    "不合格",
    "順位",
)
_LESSON_TARGET_HUD_RE = re.compile(
    r"(?:\d+\s*(?:CLEAR|PERFECT)|(?:CLEAR|PERFECT)\s*\d+|(?:CLEAR|PERFECT).{0,3}で)",
    re.IGNORECASE,
)
_TURN_END_CONFIRM_PHRASES: tuple[str, ...] = (
    "本当にターン終了しますか",
    "まだスキルカードを使用",
)
TYPES = {"ボーカル": "vo", "ダンス": "da", "ビジュアル": "vi"}
NUM = re.compile(r"\d+")
MIN_SANE_MULT = 0.5
MAX_SANE_MULT = 50.0


def _sane_mult(value: float | None) -> bool:
    """True when a battle parameter multiplier is finite and within [0.5, 50.0]
    (covers Produce lessons/exams and high Road stages up to ~47×, while rejecting
    stray-digit OCR reads like 98.84 from 9884%)."""
    return isinstance(value, (int, float)) and math.isfinite(value) and MIN_SANE_MULT <= float(value) <= MAX_SANE_MULT


def sanitize_setup_mults(
    known: dict[str, float],
    spec_mults: Mapping[str, float] | None = None,
) -> tuple[dict[str, float], list[str]]:
    """Repair or drop impossible schedule multipliers at battle setup (e.g. Visual icon OCR'd
    as a leading '9' turning 884% into 9884% = 98.84). Returns `(cleaned, warnings)`."""
    cleaned: dict[str, float] = {}
    notes: list[str] = []
    for k, v in known.items():
        if not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            notes.append(f"{k} ×{v} invalid: dropped")
            continue
        val = float(v)
        spec_v = (
            float(spec_mults[k])
            if spec_mults and _sane_mult(spec_mults.get(k))
            else None
        )
        bad_abs = not _sane_mult(val)
        bad_spec = spec_v is not None and abs(val / spec_v - 1.0) > 0.5
        if not bad_abs and not bad_spec:
            cleaned[k] = val
            continue
        digits = str(round(val * 100))
        stripped = int(digits[1:]) / 100.0 if len(digits) >= 4 else None
        if stripped is not None and _sane_mult(stripped) and (
            spec_v is None or abs(stripped / spec_v - 1.0) <= 0.25
        ):
            cleaned[k] = stripped
            notes.append(f"{k} ×{val:g} repaired to ×{stripped:g} (stripped stray leading digit)")
        elif spec_v is not None:
            cleaned[k] = spec_v
            notes.append(f"{k} ×{val:g} far from spec ×{spec_v:g}: used spec")
        else:
            notes.append(f"{k} ×{val:g} out of sane range [{MIN_SANE_MULT:g}, {MAX_SANE_MULT:g}]: dropped")
    if spec_mults:
        for k, v in spec_mults.items():
            if k not in cleaned and _sane_mult(v):
                cleaned[k] = float(v)
    return cleaned, notes


def reconcile_hud_mult(
    read: float | None,
    stored: float | None,
    kind: str,
) -> tuple[float | None, str | None]:
    """Decide whether a live HUD multiplier `read` should replace `stored` for turn type `kind`.

    - Rejects any non-sane HUD read (e.g. 98.84 when stored is 8.84).
    - Unconditionally adopts a sane HUD read whenever `stored` is missing or non-sane
      (e.g. stored 98.84 or <= 0 replaced by HUD 8.84).
    - Otherwise requires `stage.plausible(read, stored)` (±20%) so stray HUD digits are kept out.
    """
    from gk.exam.stage import plausible

    if read is None:
        return None, None
    if not _sane_mult(read):
        if stored is not None:
            return None, f"HUD {kind} ×{read:g} far from ×{stored:g}: kept"
        return None, f"HUD {kind} ×{read:g} out of sane range: ignored"
    if stored is None:
        return float(read), None
    if not _sane_mult(stored):
        return float(read), f"HUD {kind} ×{read:g} replaced impossible ×{stored:g}"
    if plausible(read, stored):
        return float(read), None
    return None, f"HUD {kind} ×{read:g} far from ×{stored:g}: kept"


# ───────────────────────────── OCR on regions ─────────────────────────────

def _read_ocr_only(reader, img) -> dict:
    """Call `reader(img, ocr_only=True)` when supported (skipping YOLO), else fall back to `reader(img)`."""
    try:
        return reader(img, ocr_only=True)
    except TypeError as exc:
        if "ocr_only" not in str(exc) and "keyword" not in str(exc):
            raise
        return reader(img)


def _pack_ocr_shelves(
    items: list[tuple[str, np.ndarray, int, int, int]],
    max_w: int,
    margin: int,
    gap: int,
    vgap: int | None = None,
) -> tuple[list[dict], int, int]:
    """First-Fit Decreasing Height 2D shelf packing with clean white padding between cells and borders."""
    vgap = max(gap, 24) if vgap is None else vgap
    inner_w = max(0, max_w - 2 * margin)
    shelves: list[dict] = []
    for name, img, x, y0, k in items:
        ch_, cw_ = img.shape[:2]
        if cw_ > inner_w:
            shelves.append({"h": ch_, "x": cw_, "full": True, "entries": [(name, img, 0, x, y0, k)]})
            continue
        target = None
        target_hgap = gap
        for shelf in shelves:
            hgap = max(gap, 48, round(3.0 * max(shelf["h"], ch_)))
            if not shelf["full"] and shelf["x"] + hgap + cw_ <= max_w - margin:
                target = shelf
                target_hgap = hgap
                break
        if target is not None:
            px = target["x"] + target_hgap
            target["h"] = max(target["h"], ch_)
            target["entries"].append((name, img, px, x, y0, k))
            target["x"] = px + cw_
        else:
            shelves.append({"h": ch_, "x": margin + cw_, "full": False,
                            "entries": [(name, img, margin, x, y0, k)]})
    canvas_h = margin + sum(s["h"] for s in shelves) + vgap * max(0, len(shelves) - 1) + margin
    canvas_w = max(
        (px + img.shape[1] + (0 if s["full"] else margin))
        for s in shelves for _, img, px, *_ in s["entries"]
    )
    return shelves, canvas_w, canvas_h


def _build_ocr_canvas(
    crops: dict[str, tuple[np.ndarray, int, int, int]],
    *,
    margin: int = 12,
    gap: int = 16,
) -> tuple[np.ndarray, dict[str, tuple[int, int, int, int, int, int, int]]]:
    """Pack region crops into a compact 2D white canvas, keeping both sides <= 960 px whenever possible."""
    items = [
        (name, c, x, y0, k)
        for name, (c, x, y0, k) in crops.items()
        if isinstance(c, np.ndarray) and c.size > 0
    ]
    if not items:
        return np.full((margin * 2, margin * 2, 3), 255, np.uint8), {}
    items.sort(key=lambda item: (-item[1].shape[0], -item[1].shape[1]))
    max_cw = max(item[1].shape[1] for item in items)
    if max_cw > 960:
        widths = [max_cw]
    elif max_cw > W:
        first_w = min(768, max_cw + 2 * margin) if max_cw + 2 * margin <= 768 else max_cw
        widths = list(dict.fromkeys(w for w in (first_w, 768, 960) if w >= max_cw))
    else:
        widths = [W, 768, 960]
    vgap = max(gap, 24)
    chosen = None
    for limit_w in widths:
        cand = _pack_ocr_shelves(items, limit_w, margin, gap, vgap=vgap)
        chosen = cand
        if cand[2] <= H:
            break
    assert chosen is not None
    shelves, canvas_w, canvas_h = chosen
    canvas = np.full((canvas_h, canvas_w, 3), 255, np.uint8)
    placed: dict[str, tuple[int, int, int, int, int, int, int]] = {}
    y = margin
    for shelf in shelves:
        for name, c, px, x, y0, k in shelf["entries"]:
            ch_, cw_ = c.shape[:2]
            if shelf["full"] and canvas_w > cw_:
                px = (canvas_w - cw_) // 2
            canvas[y:y + ch_, px:px + cw_] = c
            placed[name] = (px, y, cw_, ch_, x, y0, k)
        y += shelf["h"] + vgap
    return canvas, placed


def _nonuniform_crop(frame: np.ndarray, reg: tuple[int, ...]) -> bool:
    """True when `reg[:4]` selects a non-empty crop whose pixel intensities vary."""
    x, y0, w, h = reg[:4]
    if x < 0 or y0 < 0 or w <= 0 or h <= 0:
        return False
    crop = frame[y0:y0 + h, x:x + w]
    return crop.size > 0 and int(crop.max()) != int(crop.min())


async def _ocr_single_region(
    r: Run,
    frame: np.ndarray,
    reg: tuple[int, ...],
    *,
    min_rgb: bool = False,
    scale: int | None = None,
    pad: int = 24,
) -> list[dict]:
    """OCR one region in isolation with white border padding when composite packing drops a small glyph."""
    x, y0, w, h = reg[:4]
    if x < 0 or y0 < 0 or w <= 0 or h <= 0:
        return []
    c = frame[y0:y0 + h, x:x + w]
    if c.size == 0:
        return []
    if min_rgb:
        c = cv2.cvtColor(np.min(c, axis=2), cv2.COLOR_GRAY2BGR)
    k = scale or (reg[4] if len(reg) > 4 else 1) or 1
    if k != 1:
        c = cv2.resize(c, (c.shape[1] * k, c.shape[0] * k), interpolation=cv2.INTER_CUBIC)
    ch_, cw_ = c.shape[:2]
    padded = np.full((ch_ + 2 * pad, cw_ + 2 * pad, 3), 255, np.uint8)
    padded[pad:pad + ch_, pad:pad + cw_] = c
    with clock(r).span("ocr"):
        scene = await asyncio.to_thread(_read_ocr_only, r.service.reader, padded)
    ph, pw = padded.shape[:2]
    out = []
    for e in scene.get("elements", []):
        if not e.get("text"):
            continue
        if e.get("box"):
            bx, by, bw, bh = e["box"][0] * pw, e["box"][1] * ph, e["box"][2] * pw, e["box"][3] * ph
            x1, y1 = max(bx, pad), max(by, pad)
            x2, y2 = min(bx + bw, pad + cw_), min(by + bh, pad + ch_)
            if x2 <= x1 or y2 <= y1:
                x1, y1, x2, y2 = bx, by, bx + bw, by + bh
            out.append({
                "text": e["text"],
                "box": ((x1 - pad) / k + x, (y1 - pad) / k + y0, (x2 - x1) / k, (y2 - y1) / k),
            })
        else:
            out.append({"text": e["text"]})
    out.sort(key=lambda e: e.get("box", (0,))[0])
    return out


def _shield_bright_mask(crop: np.ndarray, level: int = 195) -> np.ndarray:
    """Foreground mask for white shield digits using achromatic min(B, G, R),
    rejecting both the cyan gauge and warm/sunset stage backgrounds."""
    luminance = crop.min(axis=2) if crop.ndim == 3 else crop
    return (luminance > level).astype(np.uint8)


def _shield_digit_components(crop: np.ndarray, level: int = 195) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    """Return `(labels, glyphs)` for interior digit-sized white components in a shield crop.

    Each entry in `glyphs` is `(label_id, x, width)`, sorted left-to-right. Filtering by
    interior bounds and digit geometry (`.4*h < height < .8*h` and `area > .025*h*w`)
    excludes both border-connected background and sub-digit shield-emblem specular highlights
    that otherwise OCR as `.` or `,` between digits (e.g. `872` → `8.72`).
    """
    h, w = crop.shape[:2]
    _, labels, parts, _ = cv2.connectedComponentsWithStats(_shield_bright_mask(crop, level))
    glyphs = [
        (idx, int(a), int(width))
        for idx, (a, b, width, height, area) in enumerate(parts[1:], start=1)
        if 0 < a and a + width < w and 0 < b and b + height < h
        and 0.4 * h < height < 0.8 * h and area > 0.025 * h * w
    ]
    glyphs.sort(key=lambda item: (item[1], item[2]))
    return labels, glyphs


async def ocr_regions(r: Run, frame: np.ndarray, regions: dict[str, tuple[int, ...]]) -> dict[str, list[dict]]:
    """OCR several regions of `frame` in one read: crops are 2D shelf-packed onto a compact white canvas
    (padded between cells so neighbours never merge, without inflating to 540x960). A fifth number in a
    region enlarges it by that factor (a lone digit is often missed at its own size). Elements come back per
    region, boxes in frame pixels."""
    if not regions:
        return {}
    crops = {}
    for name, reg in regions.items():
        x, y0, w, h = reg[:4]
        k = reg[4] if len(reg) > 4 else 1
        c = frame[y0:y0 + h, x:x + w]
        if c.size == 0:
            continue
        if len(reg) > 5 and reg[5]:  # white digits on colour: make them black on white
            if reg[5] == 2:  # white digits inside cyan shield (keep only interior digit glyphs)
                labels, glyphs = _shield_digit_components(c, 195)
                keep = [idx for idx, _, _ in glyphs]
                mask = np.isin(labels, keep) if keep else np.zeros(labels.shape, dtype=bool)
            else:
                mask = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY) > 200
            c = cv2.cvtColor(np.where(mask, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
        crops[name] = (cv2.resize(c, (w * k, h * k), interpolation=cv2.INTER_CUBIC) if k != 1 else c, x, y0, k)
    if not crops:
        return {k: [] for k in regions}
    canvas, placed = _build_ocr_canvas(crops)
    with clock(r).span("ocr"):
        scene = await asyncio.to_thread(_read_ocr_only, r.service.reader, canvas)
    ch, cw = canvas.shape[:2]
    out: dict[str, list[dict]] = {k: [] for k in regions}
    for e in scene["elements"]:
        if not e.get("text"):
            continue
        bx, by, bw, bh = e["box"][0] * cw, e["box"][1] * ch, e["box"][2] * cw, e["box"][3] * ch
        cx, cy = bx + bw / 2, by + bh / 2
        matched = None
        for name, rect in placed.items():
            px, py, rw, rh, *_ = rect
            if px <= cx <= px + rw and py <= cy <= py + rh:
                matched = (name, rect)
                break
        if matched is None:
            best_area = 0.0
            for name, rect in placed.items():
                px, py, rw, rh, *_ = rect
                iw = min(bx + bw, px + rw) - max(bx, px)
                ih = min(by + bh, py + rh) - max(by, py)
                if iw > 0 and ih > 0 and iw * ih > best_area:
                    best_area = iw * ih
                    matched = (name, rect)
        if matched is None:
            continue
        name, (px, py, rw, rh, x, y0, k) = matched
        x1, y1 = max(bx, px), max(by, py)
        x2, y2 = min(bx + bw, px + rw), min(by + bh, py + rh)
        if x2 <= x1 or y2 <= y1:
            x1, y1, x2, y2 = bx, by, bx + bw, by + bh
        out[name].append({
            "text": e["text"],
            "box": ((x1 - px) / k + x, (y1 - py) / k + y0, (x2 - x1) / k, (y2 - y1) / k),
        })
    for v in out.values():
        v.sort(key=lambda e: e["box"][0])
    return out


def number(els: list[dict]) -> int | None:
    m = NUM.findall("".join(norm(e["text"]) for e in els))
    return int(m[0]) if m else None


_LESSON_DIAL_NOISE = (
    "-‐‑‒–—―−─━"
    "_.·・‧•、。,"
    "'\"`‘’“”′″"
    "|¦│┃/\\~〜"
)
_LESSON_SCALAR_RE = re.compile(
    rf"[{re.escape(_LESSON_DIAL_NOISE)}\s]*([0-9]{{1,3}})[{re.escape(_LESSON_DIAL_NOISE)}\s]*"
)


def _lesson_scalar(els: list[dict]) -> int | None:
    """Parse a non-negative 1-3 digit lesson HUD scalar, ignoring leading/trailing dial-arc punctuation."""
    parts = [
        unicodedata.normalize("NFKC", e.get("text", "")).strip()
        for e in els
        if e.get("text")
    ]
    raw = " ".join(p for p in parts if p)
    m = _LESSON_SCALAR_RE.fullmatch(raw)
    return int(m.group(1)) if m else None


# ───────────────────────────── card names ─────────────────────────────

def exam_score_number(els):
    """An isolated player score can contain either OCR thousands separator."""
    text="".join(norm(e["text"]) for e in els)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+",text):
        return int(re.sub(r"[.,]","",text))
    if ("," in text or "." in text) and len(NUM.findall(text))>1:
        return None
    return number(els)


def name_key(text: str) -> str:
    """A name to compare: the kanji 一 after katakana is the long-vowel ー (P図鑑's OCR named the base cards
    スタンドプレ一 and 虹色ドリーマ一, so the battle's 「スタンドプレー」 matched the + card closer)."""
    t = norm(text).replace("！", "!").replace("＋", "+").upper()
    return re.sub(r"(?<=[ァ-ヶ])[一—―−]", "ー", t)


@lru_cache(maxsize=8)
def _catalogue_keys(names: tuple[str, ...]):
    """Cache only normalized catalogue strings. Preserve the first alias on ties."""
    exact = {}
    for n in names:
        exact.setdefault(name_key(n), n)
    return exact


def best_name(text: str, names: list[str], least: float = 0.6) -> tuple[str | None, float]:
    t = name_key(text)
    keys = _catalogue_keys(tuple(names))
    if t in keys:
        return (keys[t] if least <= 1.0 else None), 1.0
    best, score = None, 0.0
    chars = set(t)
    for k, n in keys.items():
        # Each matched character must belong to both strings. A tie cannot
        # replace the first match. Return the exact best score even below least.
        if chars.isdisjoint(k):
            continue
        bound = min(len(t), sum(c in chars for c in k))
        if 2 * bound / (len(t) + len(k)) <= score:
            continue
        s = SequenceMatcher(None, t, k).ratio()
        if s > score:
            best, score = n, s
    return (best, score) if score >= least else (None, score)


def split_names(text: str, names: list[str]) -> list[str]:
    """One OCR box can hold neighbouring labels run together: split it into known names, greedily taking the
    best-matching name at the front."""
    return [n for n, _ in split_labels(text, names)]


@lru_cache(maxsize=4)
def _whole_labels(names: tuple[str, ...]):
    """Exact full-width matches in the same order as the fuzzy splitter.

    A complete match scores one and consumes every character. No later
    candidate can improve either criterion. Include the existing clipped
    prefixes to preserve the first match even for upgraded variants.
    """
    exact = {}
    for name in names:
        key = name_key(name)
        if len(key) >= 2:
            exact.setdefault(key, name)
        for size in range(max(3, min(4, len(key)-1)), len(key)):
            exact.setdefault(key[:size], name)
    return exact


_DECORATIVE_TITLE_SYMBOLS_RE = re.compile(r"[♡♥♪♫☆★❤❣💕💖]")


def _norm_card_key(text: str) -> str:
    """Resolve `card_key` while collapsing battle-OCR double-plus (`アドリブ++`) to `+`."""
    folded = ocr_norm.collapse_double_plus(resolve.card_key(text))
    return resolve.card_key(folded)


def _card_titles_match(observed: str | None, expected: str) -> bool:
    """Exact card-title match tolerant of `++`/`+++` custom-plus markers on upgraded cards
    and dropped/misread decorative symbols.

    Strictly fail-closed on upgrade status (`+` vs non-`+`), 4+ trailing pluses, `+++`
    combined with dropped decorative symbols, and distinct canonical cards whose names
    differ only by a decorative symbol.
    """
    obs_key = _norm_card_key(observed or "")
    exp_key = _norm_card_key(expected)
    if not obs_key or not exp_key:
        return False
    if obs_key == exp_key:
        return True
    # Upgraded cards with two custom/support-card `+` markers display as `Name+++`
    # (`+` upgrade + two blue/orange `+` badges). Accept exact `exp_key + "++"` only
    # when `exp_key` is already upgraded (`+`) and `obs_key` is not another canonical card.
    if (exp_key.endswith("+") and not exp_key.endswith("++")
            and bool(exp_key.removesuffix("+"))
            and obs_key == exp_key + "++"
            and resolve.rules_canonical("card", obs_key) is None):
        return True
    if obs_key.endswith("+") != exp_key.endswith("+"):
        return False
    if obs_key.endswith("++") or exp_key.endswith("++"):
        return False
    obs_canon = resolve.rules_canonical("card", obs_key)
    if obs_canon is not None and obs_canon != exp_key:
        return False
    obs_stripped = _DECORATIVE_TITLE_SYMBOLS_RE.sub("", obs_key)
    exp_stripped = _DECORATIVE_TITLE_SYMBOLS_RE.sub("", exp_key)
    return bool(obs_stripped.removesuffix("+")) and obs_stripped == exp_stripped


def split_labels(text: str, names: list[str]) -> list[tuple[str, int]]:
    """split_names with each label's length in the box. A crowded hand cuts each label off at the next card
    (「シプレヒリクションスリリン花萌季…」), so a name's prefix (4+ characters, or 3 for a short name) counts
    too; the lengths then give the labels' widths."""
    t = name_key(text)
    out = []
    while len(t) >= 2:
        if found := _whole_labels(tuple(names)).get(t):
            out.append((found, len(t)))
            break
        best, score, used = None, 0.0, 0
        chars = set(t)
        for k, n in _catalogue_keys(tuple(names)).items():
            if chars.isdisjoint(k):
                continue
            # A candidate must share enough characters even with perfect
            # ordering. The denominator increases with each longer cut.
            common = sum(c in chars for c in k)
            for cut in range(max(2, len(k) - 2), min(len(t), len(k) + 2) + 1):
                if 2 * common / (cut + len(k)) < max(0.6, score):
                    break
                s = SequenceMatcher(None, t[:cut], k).ratio()
                if s > score or (s == score and cut > used):
                    best, score, used = n, s, cut
            for size in range(max(3, min(4, len(k) - 1)), len(k)):
                for cut in range(max(2, size - 2), min(len(t), size + 1) + 1):
                    if 2 * common / (cut + size) < max(0.75, score):
                        break
                    s = SequenceMatcher(None, t[:cut], k[:size]).ratio()
                    if s >= 0.75 and (s > score or (s == score and cut > used)):
                        best, score, used = n, s, cut
        if score < 0.6:
            break
        out.append((best, used))
        t = t[used:]
    return out


def _split_hand_labels(text: str, names: list[str]) -> list[tuple[str, int]]:
    """Merged hand-strip splitter tolerating battle OCR `++` and dakuten/handakuten slips
    while preferring full matches over clipped prefixes."""
    t = re.sub(r"(?<!\+)\+\+(?!\+)", "+", name_key(text))
    keys = _catalogue_keys(tuple(names))
    out = []
    while len(t) >= 2:
        if found := keys.get(t):
            out.append((found, len(t)))
            break
        best, score, used = None, 0.0, 0
        t_folded = ocr_norm.fold_jp_ocr(t).upper()
        chars = set(t_folded)
        for k, n in keys.items():
            k_base = ocr_norm.fold_jp_ocr(k).upper()
            if chars.isdisjoint(k_base):
                continue
            common = sum(c in chars for c in k_base)
            for cut in range(max(2, len(k) - 2), min(len(t), len(k) + 2) + 1):
                if 2 * common / (cut + len(k_base)) < max(0.6, score):
                    break
                raw_s = SequenceMatcher(None, t[:cut], k).ratio()
                base_s = SequenceMatcher(None, t_folded[:cut], k_base).ratio()
                s = 0.95 * base_s + 0.05 * raw_s if base_s > raw_s else raw_s
                if s > score or (s == score and cut > used):
                    best, score, used = n, s, cut
            for size in range(max(3, min(4, len(k) - 1)), len(k)):
                sub = k[:size]
                sub_base = k_base[:size]
                for cut in range(max(2, size - 2), min(len(t), size + 1) + 1):
                    if 2 * common / (cut + len(sub_base)) < max(0.75, score):
                        break
                    raw_s = SequenceMatcher(None, t[:cut], sub).ratio()
                    base_s = SequenceMatcher(None, t_folded[:cut], sub_base).ratio()
                    cand_s = 0.95 * base_s + 0.05 * raw_s if base_s > raw_s else raw_s
                    s = cand_s - 0.02
                    if cand_s >= 0.75 and (s > score or (s == score and cut > used)):
                        best, score, used = n, s, cut
        if score < 0.6:
            break
        out.append((best, used))
        t = t[used:]
    return out


CATALOGUE: list[str] = []  # every card name, for a hand card the deck read missed


def card_bands(frame: np.ndarray, y0: int = 824, y1: int = 858) -> list[float]:
    """The hand's card centres from the label strips: columns of the label row that are mostly light with some
    dark (the label's text and the strip's frame), or a dimmed/unplayable card's low-saturation grey strip with
    dark text, in runs at least 60 px wide. Overlapping cards (a crowded 4–5 card hand) merge into a wide run
    (> 170 px), which is split into evenly spaced card centres; a selected card sits higher, out of the row."""
    strip = frame[y0:y1]
    g = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    bright = (g < 120).any(0) & ((g > 200).mean(0) > 0.45)
    sat = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)[:, :, 1]
    dimmed = (g < 60).any(0) & (((g >= 100) & (g <= 145) & (sat < 25)).mean(0) > 0.45)
    cols = np.where(bright | dimmed)[0]
    out, start, prev = [], None, None
    for c in cols:
        if start is None:
            start = prev = c
        elif c - prev > 14:
            out.append((start, prev))
            start = c
        prev = c
    if start is not None:
        out.append((start, prev))
    centres: list[float] = []
    for a, b in out:
        w = int(b - a)
        if 60 <= w <= 170:
            centres.append(float(a + b) / 2)
        elif w > 170:
            k = max(2, min(5, round(w / 100)))
            step = w / k
            centres.extend(float(a) + (i + 0.5) * step for i in range(k))
    return centres


def card_slots(frame: np.ndarray, hand_box: tuple[int, ...]) -> list[tuple[int, int]]:
    """Detect `(x0, x1)` horizontal bounds of each card in `hand_box` from the dark vertical card borders
    spanning the card body down through the label strip. Works for 1–5 cards, dimmed/trouble cards, and
    crowded hands where adjacent label strips touch."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or len(hand_box) < 4:
        return []
    hx, hy, hw, hh = (int(v) for v in hand_box[:4])
    if hh < 20 or hw <= 0 or hx < 0 or hx + hw > frame.shape[1]:
        return []
    body_y0 = max(0, hy - round(2.0 * hh))
    body_y1 = min(frame.shape[0], hy + round(0.9 * hh))
    if body_y1 - body_y0 < hh:
        return []
    body = cv2.cvtColor(frame[body_y0:body_y1, hx:hx + hw], cv2.COLOR_BGR2GRAY)
    xs = np.where((body < 120).mean(0) > 0.80)[0]
    if xs.size < 2:
        return []
    runs: list[list[int]] = []
    for x in xs:
        ix = int(x)
        if not runs or ix - runs[-1][-1] > 8:
            runs.append([ix])
        else:
            runs[-1].append(ix)
    max_border = max(10, round(0.18 * hh))
    edges: list[int] = []
    for g in runs:
        if g[-1] - g[0] <= max_border:
            edges.append(hx + round((g[0] + g[-1]) / 2))
        else:
            if g[0] > 0:
                edges.append(hx + g[0])
            if g[-1] < hw - 1:
                edges.append(hx + g[-1])
    min_w = round(1.1 * hh)
    max_w = min(round(4.2 * hh), round(0.32 * hw))
    slots: list[tuple[int, int]] = []
    for a, b in zip(edges, edges[1:]):
        w = b - a
        if not (min_w <= w <= max_w):
            continue
        inner = body[:, (a - hx) + 4:(b - hx) - 4]
        if inner.size == 0 or float(inner.mean()) <= 40.0 or float(inner.std()) <= 10.0:
            continue
        slots.append((a, b))
    return slots if 1 <= len(slots) <= 5 else []


def _hand_card_spans(
    frame: np.ndarray,
    hand: list[tuple[str, float]],
    hand_box: tuple[int, ...],
) -> list[tuple[int, int]]:
    """Horizontal `(x0, x1)` spans for each card in `hand`, including full-width rightmost/unoccluded cards
    (up to `4.2 * hh` wide) so crowded 5-card hands align each card with its own exposed strip."""
    if not hand or not isinstance(frame, np.ndarray) or frame.ndim != 3 or len(hand_box) < 4:
        return []
    hx, hy, hw, hh = (int(v) for v in hand_box[:4])
    if hh < 20 or hw <= 0 or hx < 0 or hx + hw > frame.shape[1]:
        return []
    body_y0 = max(0, hy - round(2.0 * hh))
    body_y1 = min(frame.shape[0], hy + round(0.9 * hh))
    if body_y1 - body_y0 < hh:
        return []
    body = cv2.cvtColor(frame[body_y0:body_y1, hx:hx + hw], cv2.COLOR_BGR2GRAY)
    xs = np.where((body < 120).mean(0) > 0.80)[0]
    runs: list[list[int]] = []
    for x in xs:
        ix = int(x)
        if not runs or ix - runs[-1][-1] > 8:
            runs.append([ix])
        else:
            runs[-1].append(ix)
    max_border = max(10, round(0.18 * hh))
    edges: list[int] = []
    for g in runs:
        if g[-1] - g[0] <= max_border:
            edges.append(hx + round((g[0] + g[-1]) / 2))
        else:
            if g[0] > 0:
                edges.append(hx + g[0])
            if g[-1] < hw - 1:
                edges.append(hx + g[-1])
    min_w, max_w = round(1.1 * hh), round(4.2 * hh)
    slots: list[tuple[int, int]] = []
    for a, b in zip(edges, edges[1:]):
        w = b - a
        if not (min_w <= w <= max_w):
            continue
        inner = body[:, (a - hx) + 4:(b - hx) - 4]
        if inner.size == 0 or float(inner.mean()) <= 40.0 or float(inner.std()) <= 10.0:
            continue
        slots.append((a, b))
    if len(slots) == len(hand):
        return slots
    spans: list[tuple[int, int]] = []
    for i, (_, cx) in enumerate(hand):
        matched = next(((a, b) for a, b in slots if a - 12 <= cx <= b + 12), None)
        if matched is None:
            left = max(hx, round((hand[i - 1][1] + cx) / 2)) if i > 0 else max(hx, round(cx - 45))
            right = (
                min(hx + hw, round((cx + hand[i + 1][1]) / 2))
                if i + 1 < len(hand)
                else min(hx + hw, round(cx + 45))
            )
            matched = (max(left, round(cx - 45)), min(right, round(cx + 45)))
        spans.append(matched)
    return spans


def detect_dimmed_hand(
    frame: np.ndarray | None,
    hand: list[tuple[str, float]],
    hand_box: tuple[int, ...] | None = None,
) -> list[bool]:
    """Return a per-card boolean list marking visually dimmed/unplayable cards in an unselected hand.

    Uses the same bright-white vs low-saturation-grey label strip separation as `card_bands`, evaluated
    strictly inside each card's own exposed horizontal span so crowded 5-card overlaps cannot bleed."""
    if not hand or frame is None or not isinstance(frame, np.ndarray) or frame.ndim != 3:
        return [False] * len(hand)
    if hand_box is None:
        regions = battle_targets.hand_and_skip(frame)
        hand_box = regions.get("hand") if regions else None
    if not hand_box or len(hand_box) < 4:
        return [False] * len(hand)
    _, hy, _, hh = (int(v) for v in hand_box[:4])
    y0, y1 = hy + round(0.43 * hh), hy + round(0.94 * hh)
    if y0 < 0 or y1 > frame.shape[0] or y1 - y0 < 8:
        return [False] * len(hand)
    strip = frame[y0:y1]
    g = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    sat = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)[:, :, 1]
    bright_cols = (g < 120).any(0) & ((g > 200).mean(0) > 0.45)
    dim_cols = (g < 60).any(0) & (((g >= 90) & (g <= 155) & (sat < 30)).mean(0) > 0.45)
    spans = _hand_card_spans(frame, hand, hand_box)
    if len(spans) != len(hand):
        return [False] * len(hand)
    out: list[bool] = []
    for a, b in spans:
        x0, x1 = max(0, a + 4), min(frame.shape[1], b - 4)
        if x1 - x0 < 12:
            out.append(False)
            continue
        bf = float(bright_cols[x0:x1].mean())
        df = float(dim_cols[x0:x1].mean())
        sg = g[:, x0:x1]
        ss = sat[:, x0:x1]
        wh = float((sg > 200).mean())
        gr = float(((sg >= 90) & (sg <= 155) & (ss < 30)).mean())
        out.append(bool(df >= 0.30 and bf <= 0.15 and gr >= 0.30 and wh <= 0.25))
    return out


def apply_dimmed_hand_guards(
    m: Mirror,
    hand: list[tuple[str, float]],
    inst: list[int],
    dimmed: list[bool],
    refused: dict[str, str],
) -> tuple[list[str], list[str]]:
    """Sync visually dimmed/locked hand cards into `m.s.tbuff` (when an active/mental seal is evident)
    and `refused` so the solver never picks an unplayable dimmed card, including on cold mid-battle resume.

    Returns `(bans_applied, newly_refused_names)`."""
    if not hand or len(dimmed) != len(hand) or len(inst) != len(hand) or not any(dimmed):
        return [], []
    bans: list[str] = []
    for ctype, ban_key in (("active", "no_active"), ("mental", "no_mental")):
        if m.s.tbuff.get(ban_key):
            continue
        type_slots = [(i, idx) for i, idx in enumerate(inst) if m.s.cards[idx].card_type == ctype]
        if not type_slots:
            continue
        if any(not dimmed[i] for i, _ in type_slots):
            continue
        other_bright = any(
            not dimmed[i] and m.s.cards[idx].card_type != ctype
            for i, idx in enumerate(inst)
        )
        playable_dimmed = [idx for i, idx in type_slots if dimmed[i] and sim.playable(m.s, idx)]
        unconditional_dimmed = [idx for idx in playable_dimmed if not m.s.cards[idx].conds]
        if len(playable_dimmed) >= 2 or (unconditional_dimmed and other_bright):
            m.s.tbuff[ban_key] = 1
            bans.append(ban_key)
    newly_refused: list[str] = []
    for (name, _), idx, is_dim in zip(hand, inst, dimmed):
        if is_dim and sim.playable(m.s, idx) and name not in refused:
            refused[name] = "dimmed in hand"
            newly_refused.append(name)
    return bans, newly_refused


def _clipped_slot_matches(text: str, names: list[str]) -> list[tuple[float, str]]:
    """Candidate `(score, key)` matches for a right-clipped card title inside an occluded slot."""
    q = name_key(text)
    if len(q) < 3 or "+" in q or not names:
        return []
    q_fold = ocr_norm.fold_jp_ocr(q).upper()
    deck_keys = {resolve.card_key(d) for d in names if resolve.card_key(d)}
    scored: list[tuple[float, str]] = []
    for dk in deck_keys:
        base = name_key(dk)
        if len(base) <= len(q):
            continue
        sub = base[:len(q)]
        sub_fold = ocr_norm.fold_jp_ocr(sub).upper()
        if q_fold[:3] != sub_fold[:3]:
            continue
        if len(q) == 3:
            if q_fold != sub_fold:
                continue
            scored.append((1.0, dk))
            continue
        raw_s = SequenceMatcher(None, q, sub).ratio()
        fold_s = SequenceMatcher(None, q_fold, sub_fold).ratio()
        s = 0.95 * fold_s + 0.05 * raw_s if fold_s > raw_s else raw_s
        if s >= 0.75:
            scored.append((s, dk))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def _match_clipped_slot_card(text: str, names: list[str]) -> str | None:
    """Resolve a right-clipped card title inside an occluded slot against unique deck keys.

    In crowded 4–5 card hands, cards 0..N-2 are physically overlapped on the right by the next
    card, truncating long titles and any trailing `+` (e.g. `立ち位置チェック+` -> `立ち位置千`,
    `バズワード+` -> `バズワー`/`バズワ`). Returns a canonical key only when one distinct card
    uniquely matches the leading prefix with >= 0.08 margin (refusing to guess when both `X` and
    `X+` are in `names`, or when a 3-char prefix is not an exact folded prefix)."""
    scored = _clipped_slot_matches(text, names)
    if not scored:
        return None
    best_s, best_key = scored[0]
    if any(k != best_key and best_s - s < 0.08 for s, k in scored[1:]):
        return None
    return best_key


def _plus_strictly_higher_score(base: str, plus: str) -> bool:
    """Return True iff `base` and `plus` are active card variants in `card_db` where `plus`
    unconditionally yields strictly higher direct score than `base` in any battle state."""
    from gk.exam import rulelang

    if not base or plus != f"{base}+":
        return False
    db = rulelang.card_db()
    b_info = db.get(base)
    p_info = db.get(plus)
    if (not b_info or not p_info
            or b_info.get("type") != "active" or p_info.get("type") != "active"
            or b_info.get("upgraded") or not p_info.get("upgraded")):
        return False

    safe_passive = {
        "draw", "extra_play", "extra_turn", "heal",
        "lose_stamina", "next_cost", "delayed", "trigger", "zone",
    }
    score_keys = {"do", "value", "times"}
    score_pct_keys = {"do", "res", "pct", "times"}
    gain_keys = {"do", "res", "amount", "fixed"}

    def _score_profile(
        rules: list[dict],
    ) -> tuple[dict[tuple, float], int, dict[str, float], tuple[str | None, ...]] | None:
        scores: dict[tuple, float] = {}
        score_times = 0
        gains: dict[str, float] = {}
        stances: list[str | None] = []
        for rule in rules:
            if not isinstance(rule, dict):
                return None
            action = rule.get("do")
            if action == "score":
                if set(rule) - score_keys:
                    return None
                val = float(rule.get("value", 0.0))
                times = int(rule.get("times", 1) or 1)
                if val <= 0.0 or times < 1:
                    return None
                scores[("score",)] = scores.get(("score",), 0.0) + val * times
                score_times += times
            elif action == "score_pct":
                if set(rule) - score_pct_keys:
                    return None
                res = str(rule.get("res") or "")
                pct = float(rule.get("pct", 0.0))
                times = int(rule.get("times", 1) or 1)
                if not res or pct <= 0.0 or times < 1:
                    return None
                scores[("score_pct", res)] = scores.get(("score_pct", res), 0.0) + pct * times
            elif action == "gain":
                if set(rule) - gain_keys:
                    return None
                res = str(rule.get("res") or "")
                gains[res] = gains.get(res, 0.0) + float(rule.get("amount", 0.0))
            elif action == "stance":
                stances.append(rule.get("kind"))
            elif action == "if":
                for branch in (rule.get("then") or (), rule.get("else") or ()):
                    if any(
                        not isinstance(sub, dict) or sub.get("do") not in safe_passive
                        for sub in branch
                    ):
                        return None
            elif action in safe_passive:
                continue
            else:
                # Fail closed on growth, card_mod, buff, mul_res, set_res, convert,
                # replay, repeat_next, unknown, or any unrecognized score-modifying action.
                return None
        return (scores, score_times, gains, tuple(stances)) if scores else None

    b_prof = _score_profile(b_info.get("rules") or [])
    p_prof = _score_profile(p_info.get("rules") or [])
    if not b_prof or not p_prof:
        return False
    b_scores, b_times, b_gains, b_stances = b_prof
    p_scores, p_times, p_gains, p_stances = p_prof
    if b_stances != p_stances or p_times < b_times:
        return False
    if not set(b_scores).issubset(p_scores):
        return False
    if any(p_scores[k] < b_scores[k] for k in b_scores):
        return False
    if not any(p_scores[k] > b_scores.get(k, 0.0) for k in p_scores):
        return False
    for res in ("focus", "good", "enthusiasm"):
        if p_gains.get(res, 0.0) < b_gains.get(res, 0.0):
            return False
    for kind, *rest in p_scores:
        if kind == "score_pct" and rest and p_gains.get(rest[0], 0.0) < b_gains.get(rest[0], 0.0):
            return False
    return True


def _single_slot_score(els: list[dict]) -> int | None:
    """Extract a single positive integer predicted-score badge from a card's top-left score crop."""
    vals: list[int] = []
    for e in els:
        tok = norm(e.get("text") or "")
        if not tok:
            continue
        if not re.fullmatch(r"\d+", tok):
            return None
        val = int(tok)
        if val <= 0:
            return None
        vals.append(val)
    return vals[0] if len(vals) == 1 else None


async def _read_hand_slots(
    r: Run,
    frame: np.ndarray,
    hand_box: tuple[int, ...],
    names: list[str],
) -> tuple[list[dict], list[tuple[str, float]]]:
    """OCR each detected card slot's label strip independently in one batched `ocr_regions` call so
    adjacent card titles in crowded 4–5 card hands cannot merge."""
    slots = card_slots(frame, hand_box)
    if not slots:
        return [], []
    hx, hy, hw, hh = (int(v) for v in hand_box[:4])
    if hh > round(0.095 * hw):
        ly0 = hy + round(0.43 * hh)
        lh = round(0.54 * hh)
    else:
        ly0 = hy
        lh = hh
    if lh <= 0 or ly0 + lh > frame.shape[0]:
        return [], []
    slot_regs = {
        f"slot{i}": (x0 + 2, ly0, (x1 - x0) - 4, lh, 2)
        for i, (x0, x1) in enumerate(slots)
        if x1 - x0 > 8
    }
    if len(slot_regs) != len(slots):
        return [], []
    got = await ocr_regions(r, frame, slot_regs)
    tracked = getattr(r, "road_tracked_deck", None)
    use_tracked = bool(tracked) and (
        (bool(CATALOGUE) and (names is CATALOGUE or len(names) >= len(CATALOGUE)))
        or (not CATALOGUE and len(names) > max(len(tracked), 100))
    )
    narrow = list(tracked) if use_tracked else names
    deck_keys = {resolve.card_key(d) for d in narrow if resolve.card_key(d)} if narrow else set()
    narrow_is_deck = bool(deck_keys) and narrow is not CATALOGUE and (
        len(narrow) < len(CATALOGUE) if CATALOGUE else len(narrow) <= 100
    )
    cat_bases: list[str] | None = None
    slot_els: list[dict] = []
    slot_labels: list[tuple[str, float]] = []
    pending_pairs: dict[str, list[int]] = {}
    for i, (x0, x1) in enumerate(slots):
        raw_els = [e for e in got.get(f"slot{i}", ()) if e.get("box") and e.get("text")]
        if any("SELEC" in norm(e["text"]).upper() for e in raw_els):
            return [], []
        els = [e for e in raw_els if not norm(e["text"]).isdigit()]
        if not els:
            return [], []
        els.sort(key=lambda e: e["box"][0])
        txt = "".join(e["text"] for e in els)
        occluded_right = i + 1 < len(slots) and slots[i + 1][0] - x1 <= max(12, round(0.25 * hh))
        norm_txt = norm(txt)
        exact_canon = resolve.rules_canonical("card", norm_txt.replace("！", "!").replace("＋", "+"))
        pending_base: str | None = None
        if exact_canon is not None:
            canon = exact_canon
            if (not canon.endswith("+") and deck_keys and "+" not in norm_txt
                    and canon not in deck_keys and f"{canon}+" in deck_keys):
                canon = f"{canon}+"
        elif occluded_right and "+" not in norm_txt and narrow:
            narrow_hits = _clipped_slot_matches(txt, narrow)
            if narrow_hits:
                best_s, best_key = narrow_hits[0]
                tied = sorted({k for s, k in narrow_hits if best_s - s < 0.08})
                if len(tied) == 1:
                    canon = best_key
                elif (len(tied) == 2 and narrow_is_deck
                      and not tied[0].endswith("+") and tied[1] == f"{tied[0]}+"):
                    canon = None
                    pending_base = tied[0]
                else:
                    canon = None
            else:
                canon = _canonical_hand_card(txt, candidates=narrow)
                if canon is None and deck_keys:
                    plus_canon = _canonical_hand_card(norm_txt + "+", candidates=narrow)
                    if plus_canon and plus_canon.endswith("+") and plus_canon[:-1] not in deck_keys:
                        canon = plus_canon
                elif (canon is not None and not canon.endswith("+") and deck_keys
                      and canon not in deck_keys and f"{canon}+" in deck_keys):
                    canon = f"{canon}+"
                if canon is None and narrow_is_deck:
                    if cat_bases is None:
                        cat_bases = sorted({resolve.card_key(c).rstrip("+") for c in CATALOGUE if resolve.card_key(c)})
                    canon = _match_clipped_slot_card(txt, cat_bases)
        else:
            canon = _canonical_hand_card(txt, candidates=names)
            if canon is None and deck_keys and "+" not in norm_txt:
                plus_canon = _canonical_hand_card(norm_txt + "+", candidates=narrow)
                if plus_canon and plus_canon.endswith("+") and plus_canon[:-1] not in deck_keys:
                    canon = plus_canon
            elif (canon is not None and not canon.endswith("+") and deck_keys
                  and "+" not in norm_txt and canon not in deck_keys and f"{canon}+" in deck_keys):
                canon = f"{canon}+"
        if canon is None and pending_base is None:
            return [], []
        bx0 = min(e["box"][0] for e in els)
        by0 = min(e["box"][1] for e in els)
        bx1 = max(e["box"][0] + e["box"][2] for e in els)
        by1 = max(e["box"][1] + e["box"][3] for e in els)
        if (bx0 < hx or bx1 > hx + hw or bx1 <= bx0 or by1 <= by0
                or not hy <= (by0 + by1) / 2 <= hy + hh):
            return [], []
        cx = (x0 + x1) / 2
        if slot_labels and cx - slot_labels[-1][1] <= hh:
            return [], []
        if pending_base is not None:
            pending_pairs.setdefault(pending_base, []).append(i)
            slot_els.append({"text": "", "box": (bx0, by0, bx1 - bx0, by1 - by0)})
            slot_labels.append(("", cx))
        else:
            slot_els.append({"text": canon, "box": (bx0, by0, bx1 - bx0, by1 - by0)})
            slot_labels.append((canon, cx))
    if pending_pairs:
        if not tracked:
            return [], []
        count_source = list(tracked)
        score_y0 = max(0, hy - round(3.85 * hh))
        score_h = min(frame.shape[0] - score_y0, round(1.25 * hh))
        if score_h < 12:
            return [], []
        score_regs: dict[str, tuple[int, ...]] = {}
        for base, idxs in pending_pairs.items():
            plus = f"{base}+"
            n_base = sum(1 for d in count_source if resolve.card_key(d) == base)
            n_plus = sum(1 for d in count_source if resolve.card_key(d) == plus)
            if (len(idxs) != 2 or n_base != 1 or n_plus != 1
                    or not _plus_strictly_higher_score(base, plus)):
                return [], []
            for idx in idxs:
                sx0, sx1 = slots[idx]
                score_regs[f"score{idx}"] = (sx0 + 2, score_y0, (sx1 - sx0) - 4, score_h, 2)
        score_got = await ocr_regions(r, frame, score_regs)
        for base, (ia, ib) in pending_pairs.items():
            sa = _single_slot_score(score_got.get(f"score{ia}", []))
            sb = _single_slot_score(score_got.get(f"score{ib}", []))
            if sa is None or sb is None or sa == sb:
                return [], []
            hi, lo = (ia, ib) if sa > sb else (ib, ia)
            slot_els[hi]["text"] = f"{base}+"
            slot_labels[hi] = (f"{base}+", slot_labels[hi][1])
            slot_els[lo]["text"] = base
            slot_labels[lo] = (base, slot_labels[lo][1])
    return slot_els, slot_labels


def snap_hand(hand: list[tuple[str, float]], bands: list[float]) -> list[tuple[str, float]]:
    """Each card at its label strip: in order when the counts match (labels' boxes can run into neighbours or
    blank space, and Android SafeArea narrows the 3-card spacing from 163 px to ~154 px), else to the
    nearest detected strip within 80 px."""
    if not bands or not hand:
        return hand
    if len(bands) == len(hand):
        return [(n, b) for (n, _), b in zip(hand, bands)]
    out = []
    for n, x in hand:
        b = min(bands, key=lambda b: abs(b - x))
        out.append((n, b if abs(b - x) <= 80 else x))
    return out


def read_hand(els: list[dict], names: list[str]) -> list[tuple[str, float]]:
    """The hand from the label row's OCR: (name, x centre) left to right. A box with two names is split
    in proportion to their lengths. A label matching no deck card is looked up in the whole catalogue."""
    by_key = {}
    for n in names:
        by_key.setdefault(resolve.card_key(n), n)
    hand = []
    for e in els:
        x, _, w, _ = e["box"]
        whole = exam_observation.canonical_card(e["text"], candidates=names) if names else None
        if whole and whole in by_key:
            parts = [(by_key[whole], len(name_key(e["text"])))]
        elif whole and (whole.endswith("+") or name_key(e["text"]).endswith("++")) and resolve.card_key(whole.rstrip("+")) in by_key:
            parts = [(whole, len(name_key(e["text"])))]
        else:
            parts = _split_hand_labels(e["text"], names)
            if not parts and CATALOGUE:
                n, _ = best_name(e["text"], CATALOGUE, 0.75)
                parts = [(n, len(n))] if n else []
        if not parts:
            continue
        next_xs = [other["box"][0] for other in els if other["box"][0] > x + 20]
        if next_xs:
            min_w = 18 * len(name_key(parts[0][0])) if len(parts) == 1 else 40.0
            w = min(w, max(min_w, min(next_xs) - x))
        if len(parts) == 1:  # a lone label whose box ran left into the neighbour (SELECT, a cut-off label):
            est = 18 * len(name_key(parts[0][0]))  # its right edge holds; ~18 px a character
            if w > est + 20:
                hand.append((parts[0][0], x + w - est / 2))
                continue
        total = sum(k for _, k in parts)
        at = x
        for p, k in parts:
            pw = w * k / total
            hand.append((p, at + pw / 2))
            at += pw
    return hand


# ───────────────────────────── the HUD ─────────────────────────────

def _our_column_band(frame: np.ndarray) -> tuple[int, int, int, int, int] | None:
    """Our column in the ranking row: `(x0, x1, y0, y1, score_y)`, where `(x0, x1)` are the two white vertical
    frame lines ~84–96 px apart. Checks DMM PC's band (`y=32..118`, score at `y=94`) first, then Android
    SafeArea's shifted exam ranking band (`y=55..160`, score at `y=136`)."""
    for y0, y1, score_y, thresh in ((32, 118, 94, 0.85), (55, 160, 136, 0.80)):
        g = cv2.cvtColor(frame[y0:y1, 160:540], cv2.COLOR_BGR2GRAY)
        xs = [int(x) + 160 for x in np.where((g > 235).mean(0) > thresh)[0]]
        for a in xs:
            for b in xs:
                if 84 <= b - a <= 96:
                    return a, b, y0, y1, score_y
    return None


def our_column(frame: np.ndarray) -> tuple[int, int] | None:
    """Our column in the ranking row: the one framed by two white lines ~90 px apart."""
    band = _our_column_band(frame)
    return (band[0], band[1]) if band else None


def rival_columns(frame: np.ndarray) -> list[tuple[int, int]]:
    """The other five columns of the ranking row, left to right (1st place first): (x0, x1). Ours is framed by
    two white lines; a lone white line splits 1st–3rd from 4th–6th. Each stretch between them holds as many
    ~54 px columns as fit."""
    band = _our_column_band(frame)
    y0, y1, thresh = (band[2], band[3], 0.80 if band[2] > 32 else 0.85) if band else (32, 118, 0.85)
    g = cv2.cvtColor(frame[y0:y1, 160:540], cv2.COLOR_BGR2GRAY)
    xs = [int(x) + 160 for x in np.where((g > 235).mean(0) > thresh)[0]]
    ours = (band[0], band[1]) if band else None
    cuts = [(ours[0] - 2, ours[1] + 3)] if ours else []
    for x in xs:
        if (not ours or not ours[0] - 3 <= x <= ours[1] + 3) and not any(a - 4 <= x <= b + 4 for a, b in cuts):
            cuts.append((x - 3, x + 4))
    out, at = [], 166
    for a, b in sorted(cuts) + [(538, 538)]:
        n = round((a - at) / 53.5)
        out += [(round(at + i * (a - at) / n), round(at + (i + 1) * (a - at) / n)) for i in range(n)] if n > 0 else []
        at = max(at, b)
    return out


def turn_dial_box(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """Inner digit crop of the dark-blue circular 残りターン dial (exam / road battles), or None on lessons.

    DMM PC places the dial around (x=15..78, y=38..105); Android display-cutout SafeArea shifts it down and
    inward to (x=23..93, y=56..147) where the static `DIGITS["turn"]` crop (18, 42, 50, 72) clipped the digit.
    Anchoring on the dark-blue circle centres a clean 48x52 digit crop on both platforms while excluding the
    `残りターン` header and progress rim."""
    x0, y0 = 10, 35
    hsv = cv2.cvtColor(frame[y0:165, x0:110], cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 0] >= 100) & (hsv[:, :, 0] <= 135) & (hsv[:, :, 1] > 60) & (hsv[:, :, 2] < 130)).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    dials = [st[i] for i in range(1, n) if 45 <= st[i][2] <= 95 and 45 <= st[i][3] <= 105]
    if not dials:
        return None
    x, y, w, h, _ = max(dials, key=lambda b: b[4])
    cx = int(x0 + x + w // 2)
    cy = int(y0 + y + h // 2)
    return max(0, cx - 24), max(0, cy - 26), 48, 52


def shield_box(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """The 元気 shield (cyan, at the stamina bar's right end; where depends on the bar's length).

    Two-digit numbers (13, 17, 20, 32) span the shield and split its cyan fill horizontally into a 6–17 px
    top cap and a bottom tip: requiring h ≥ 14 missed `20` completely and returning `h + 4` (21 px) clipped
    the digits' bottom edge, while searching y 122–168 let cyan stage background merge past the shield. The
    shield's top edge sits at y ≈ 133–134 on DMM PC, shifts down to y ≈ 148 on Android lessons, and to
    y ≈ 175–176 on Android exams under display-cutout SafeArea (full height 21–24 px, w ≈ 24–28), so anchoring
    on the top cyan band within y 130–215 (top in 131..192) and always returning a 28 px tall box keeps the
    full digits and excludes both the ranking row above and card-preview +N bubbles below."""
    x0, y0 = 460, 130
    hsv = cv2.cvtColor(frame[y0:215, x0:540], cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 0] >= 80) & (hsv[:, :, 0] <= 105) & (hsv[:, :, 1] > 80) & (hsv[:, :, 2] > 170)).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    shields = [st[i] for i in range(1, n)
               if 22 <= st[i][2] <= 32 and 4 <= st[i][3] <= 28 and 131 <= y0 + st[i][1] <= 192]
    if not shields:
        return None
    x, y, w, _, _ = max(shields, key=lambda b: b[4])
    rx0 = max(0, int(x0 + x - 3))
    rx1 = min(W, int(x0 + x + w + 3))
    return rx0, int(y0 + y - 2), rx1 - rx0, 28


def hp_box(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """The 体力 digits right of the yellow-green heart under the stamina bar. The ♥ + number group is
    centre-aligned around x ≈ 433.5: a 1-digit HP shifts the heart right to x ≈ 412..437 (a fixed x=425 crop
    sliced half the heart and read it as a leading 2, turning 0/5 into 20/25; at 2 digits the heart's right
    edge read as a leading 1, turning 35 into 135). Cropping from heart_right + 2 to 871 - heart_left excludes
    both the heart and background stage lights, and deriving y dynamically from the heart (`heart_y - 4`,
    height 28) handles DMM PC (y 156..184), Android lessons (y 172..200), and Android exams (y 200..228) while
    excluding preview -N cost bubbles."""
    x0, y0 = 390, 155
    hsv = cv2.cvtColor(frame[y0:235, x0:445], cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 0] >= 25) & (hsv[:, :, 0] <= 95) & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 120)).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    hearts = [st[i] for i in range(1, n) if 12 <= st[i][2] <= 32 and 12 <= st[i][3] <= 30]
    if not hearts:
        return None
    x, y, w, _, _ = max(hearts, key=lambda b: b[4])
    hx0 = x0 + x
    hx1 = x0 + x + w + 2
    rx = min(482, max(hx1 + 20, 871 - hx0))
    ry = max(0, int(y0 + y - 4))
    return int(hx1), ry, int(rx - hx1), 28


def type_by_colour(frame: np.ndarray, anchor=None) -> str | None:
    """This turn's parameter from the colour of its multiplier: Vo pink, Da blue, Vi orange."""
    tb = None if anchor else turn_dial_box(frame)
    if anchor:
        x, y, w, h = anchor
    elif tb is not None and frame.shape[1] >= 200:
        # Android SafeArea shifts the dark-blue turn dial to x≈23..93, overlapping x=84..93 of the legacy
        # crop; shift right of the dial so only the turn-type pill/multiplier badge is sampled.
        x = min(frame.shape[1] - 78, max(92, tb[0] + tb[2] + 6))
        y = max(48, tb[1] + 6)
        w, h = 78, 56
    else:
        x, y, w, h = 84, 62, 86, 72
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    m = (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 150)
    if m.sum() < 30:
        return None
    hue = np.median(hsv[:, :, 0][m])
    return "vi" if 8 <= hue <= 30 else "da" if 90 <= hue <= 125 else "vo" if hue >= 140 or hue < 8 else None


def lesson_position(remaining: int | None, total: int, previous: int | None = None) -> int:
    """Count backwards from the master schedule. Do not manufacture extra turns from a stuck counter."""
    from gk.agent.actions import Failed

    if not remaining or not 1 <= remaining <= total or (
            previous is not None and remaining not in (previous, previous - 1)):
        raise Failed(f"lesson counter inconsistent: {remaining} left of {total}, previous {previous}")
    return total - remaining + 1


def lesson_trace_fits(path: Path, now: int, total: int, spec: dict) -> bool:
    """Only replay a matching, unfinished lesson that has not run ahead of the verified dial."""
    try:
        rows, marks = traces.read_file(path) if path.is_file() else ([], [])
        if traces.final_mark(marks):
            return False
        if not rows:
            if now != 1:
                return False
            snap_meta = json.loads(traces.state_snapshot_path(path).read_text())
            state = snap_meta.get("state") if isinstance(snap_meta, dict) else None
            return bool(
                isinstance(state, dict)
                and snap_meta.get("turn") == 1
                and snap_meta.get("last_row_t") is None
                and state.get("is_lesson")
                and state.get("max_turns") == total
                and all(state.get(k) == spec.get(k) for k in ("clear_score", "perfect_score"))
            )
        snapshot = json.loads(traces.snapshot_path(path).read_text())
        return bool(snapshot.get("is_lesson")
                    and len(snapshot["turns"]) == total
                    and all(snapshot.get(k) == spec.get(k) for k in ("clear_score", "perfect_score"))
                    and all(1 <= row["turn"] <= now and row["turn"] + row["turns_left"] == total + 1
                            for row in rows))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def exam_trace_fits(path: Path, now: int, total: int, spec: dict) -> bool:
    """Only replay a matching, unfinished Produce exam that has not run ahead of the verified dial."""
    try:
        kind = spec.get("kind") if isinstance(spec, dict) else None
        if kind not in ("midterm", "final"):
            return False
        expected_stage_key = f"produce-{kind}"
        rows, marks = traces.read_file(path) if path.is_file() else ([], [])
        if traces.final_mark(marks):
            return False
        snap_path = traces.snapshot_path(path)
        if not rows:
            if now != 1:
                return False
            snap_meta = json.loads(traces.state_snapshot_path(path).read_text())
            state = snap_meta.get("state") if isinstance(snap_meta, dict) else None
            if not (
                isinstance(state, dict)
                and snap_meta.get("turn") == 1
                and snap_meta.get("last_row_t") is None
                and not state.get("is_lesson")
                and state.get("max_turns") == total
            ):
                return False
            if snap_path.is_file():
                snapshot = json.loads(snap_path.read_text())
                if (
                    snapshot.get("is_lesson")
                    or snapshot.get("stage_key") != expected_stage_key
                    or len(snapshot.get("turns") or ()) != total
                ):
                    return False
            return True
        snapshot = json.loads(snap_path.read_text())
        return bool(
            not snapshot.get("is_lesson")
            and snapshot.get("stage_key") == expected_stage_key
            and len(snapshot["turns"]) == total
            and all(
                1 <= row["turn"] <= now and row["turn"] + row["turns_left"] == total + 1
                for row in rows
            )
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


def lesson_label_x(view: View, frame: np.ndarray, hand: list[tuple[str, float]], index: int) -> float | None:
    """Resolve the ranked copy by label order. A dark title strip says nothing about playability."""
    row = lesson_boxes(frame).get("hand")
    if (not row or not battle_skip_button(view) or view.find("SELEC") or battle_targets.tooltip(frame)
            or not 0 <= index < len(hand)):
        return None
    _, top, _, height = row[:4]
    keys = [resolve.card_key(n) for n, _ in hand]
    key = keys[index]
    matches = sorted(e.centre[0] * frame.shape[1] for e in view.elements
                     if e.kind in ("button", "text", "icon") and e.box[2] > 0 and e.box[3] > 0
                     and top <= e.centre[1]*frame.shape[0] < top + height
                     and exam_observation.canonical_card(e.text, candidates=keys) == key)
    if len(matches) != keys.count(key) or any(b-a <= height*.6 for a, b in zip(matches, matches[1:])):
        return None
    return matches[keys[:index].count(key)]


async def _verified_lesson_x(r: Run, s: sim.State, index: int, hud: dict,
                             hand: list[tuple[str, float]], names: list[str]) -> float:
    """Before lifting an ambiguous card, recheck the hand and the resources used for the search."""
    from gk.agent.actions import Failed

    fresh = await read_hud(r, names)
    if (not fresh.get("lesson_dial") or not fresh.get("skip") or fresh.get("select")
            or s.done or s.turn_over or s.plays_left < 1 or not sim.playable(s, s.hand[index])
            or hud.get("hand_partial") or fresh.get("hand_partial")
            or any(hud.get(k) is None or hud[k] != fresh.get(k) for k in ("turns_left", "hp", "score", "genki"))
            or (fresh["hp"], fresh["genki"], fresh["score"]) != (s.stamina, s.genki, s.score)
            or [resolve.card_key(n) for n, _ in fresh["hand"]] != [resolve.card_key(n) for n, _ in hand]):
        from gk.agent.trained_hand import CardReadMismatch
        raise CardReadMismatch(*hand[index],"lesson changed or incomplete before card preview")
    frame = fresh["frame"]
    with clock(r).span("ocr"):
        raw = await asyncio.to_thread(r.service.reader, frame)
    x = lesson_label_x(View.parse({"ts": time.time(), **raw}), frame, hand, index)
    if x is None:
        from gk.agent.trained_hand import CardReadMismatch
        raise CardReadMismatch(*hand[index],"cannot verify all matching lesson card labels")
    return x


def visible_exam_slots(view, frame, labels, *, lesson_row=None, deck=None):
    """A full OCR row may read dark labels more accurately than the grouped strips."""
    row = lesson_row or battle_targets.hand_and_skip(frame).get("hand")
    if not row or not battle_skip_button(view) or view.find("SELEC"):
        return []
    _, top, _, height = row
    keys = {resolve.card_key(n): n for n, _ in labels}
    def variant(text):
        label = norm(text)
        if label.endswith("ー") and label not in keys and not resolve.rules_canonical("card", label):
            base = label.removesuffix("ー")
            possible = [k for k in keys if k.rstrip("+") == base]
            if len(possible) == 1:
                return possible[0]
        if label not in keys and deck and label not in deck and label+"+" in deck and label+"+" in keys:
            return label+"+"
        collapsed = ocr_norm.collapse_double_plus(label)
        if (collapsed != label and not resolve.rules_canonical("card", label)
                and resolve.rules_canonical("card", collapsed)):
            label = collapsed
        matched = exam_observation.canonical_card(label, candidates=keys)
        if matched is not None:
            return matched
        if deck and "+" not in label:
            deck_keys = {resolve.card_key(d) for d in deck if resolve.card_key(d)}
            plus_matched = exam_observation.canonical_card(label + "+", candidates=keys)
            if plus_matched and plus_matched.endswith("+") and plus_matched[:-1] not in deck_keys:
                return plus_matched
        if deck and not lesson_row:
            q = name_key(label)
            if len(q) >= 4 and "+" not in q:
                q_fold = ocr_norm.fold_jp_ocr(q).upper()
                deck_keys = {resolve.card_key(d) for d in deck if resolve.card_key(d)}
                scored: list[tuple[float, str]] = []
                for dk in deck_keys:
                    base = name_key(dk)
                    if len(base) < len(q):
                        continue
                    sub = base[:len(q)]
                    sub_fold = ocr_norm.fold_jp_ocr(sub).upper()
                    raw_s = SequenceMatcher(None, q, sub).ratio()
                    fold_s = SequenceMatcher(None, q_fold, sub_fold).ratio()
                    s = 0.95 * fold_s + 0.05 * raw_s if fold_s > raw_s else raw_s
                    if s >= 0.75 and q_fold[:3] == sub_fold[:3]:
                        scored.append((s, dk))
                if scored:
                    scored.sort(key=lambda item: item[0], reverse=True)
                    best_s, best_key = scored[0]
                    if not any(k != best_key and best_s - s < 0.08 for s, k in scored[1:]) and best_key in keys:
                        return best_key
        q = name_key(label)
        if len(q) >= 4 and not resolve.rules_canonical("card", label):
            q_fold = ocr_norm.fold_jp_ocr(q).upper()
            scored_keys = []
            for k in keys:
                base = name_key(k)
                sub = base[:len(q)] if len(base) > len(q) else base
                sub_fold = ocr_norm.fold_jp_ocr(sub).upper()
                raw_s = max(SequenceMatcher(None, q, base).ratio(), SequenceMatcher(None, q, sub).ratio())
                fold_s = max(
                    SequenceMatcher(None, q_fold, ocr_norm.fold_jp_ocr(base).upper()).ratio(),
                    SequenceMatcher(None, q_fold, sub_fold).ratio(),
                )
                s = 0.95 * fold_s + 0.05 * raw_s if fold_s > raw_s else raw_s
                if s >= 0.78:
                    scored_keys.append((s, k))
            if scored_keys:
                scored_keys.sort(key=lambda item: item[0], reverse=True)
                best_s, best_key = scored_keys[0]
                if not any(k != best_key and best_s - s < 0.08 for s, k in scored_keys[1:]):
                    return best_key
        return resolve.card_key(label)

    if lesson_row and any(e.kind in ("text", "button", "icon")
                          and top <= e.centre[1]*frame.shape[0] <= top+height
                          and resolve.rules_canonical("card", e.text) and variant(e.text) not in keys
                          for e in view.elements):
        return []
    def in_row(e):
        if top <= e.centre[1]*frame.shape[0] <= top+height:
            return True
        bottom = e.box[1] + e.box[3]
        if lesson_row or e.kind != "icon" or not top < bottom*frame.shape[0] <= top+height:
            return False
        for t in view.elements:
            dx = abs(t.centre[0] - e.centre[0])
            if t.kind == "tile" and t.tile_class == "card" and t.text and dx < t.box[2]/4:
                if variant(t.text) == variant(e.text):
                    return True
            if (t.kind in ("text", "button") and variant(t.text) in keys
                    and top <= t.centre[1]*frame.shape[0] <= top+height
                    and abs(t.box[1]+t.box[3]-bottom) < t.box[3]/3
                    and .8 < dx/e.box[2] < 1.3):
                return True
        return False

    visible = sorted((e.centre[0]*frame.shape[1], keys[variant(e.text)])
                     for e in view.elements if e.kind in ("text", "button", "icon")
                     and e.box[2] > 0 and in_row(e)
                     and variant(e.text) in keys)
    if (Counter(n for _, n in visible) != Counter(n for n, _ in labels)
            or any(b[0] - a[0] <= height for a, b in zip(visible, visible[1:]))):
        return []
    return [(n, x) for x, n in visible]


def _canonical_hand_card(text: str, candidates=()) -> str | None:
    """Canonical playable card name, folding temporary ++ to + and tolerating minor OCR slips on candidates."""
    return exam_observation.canonical_card(text, candidates=candidates)


def aligned_hand_labels(view: View, frame_width: int, row: tuple, bands: list[float],
                        labels: list[tuple[str, float]], *, raw_labels=()) -> list[tuple[str, float]]:
    """Ground each exact variant independently, since merged OCR can reverse the two labels."""
    _, top, _, height = row[:4]
    base_cands = tuple(dict.fromkeys(
        k for n, _ in labels for base in (resolve.card_key(n).rstrip("+"),) for k in (base, f"{base}+")
    ))
    ordered = []
    for band in bands:
        visible = [norm(e.text) for e in view.elements if e.kind in ("text", "icon", "button")
                   and top <= e.centre[1] * row[4] < top + height
                   and abs(e.centre[0]*frame_width - band) < height*.55 and e.text]
        keys = set()
        for name in visible:
            exact = _canonical_hand_card(name, candidates=base_cands)
            if exact:
                keys.add(exact)
        if len(keys) != 1:
            return []
        ordered.append((keys.pop(), band))
    # The rack read is biased toward the pre-lesson deck and can lose upgrades.
    # Full-frame labels can recover a + but must agree on all base identities.
    found = Counter(n for n, _ in ordered)
    separate = Counter()
    for e in raw_labels:
        exact = _canonical_hand_card(e["text"], candidates=base_cands)
        if exact:
            separate[exact] += 1
    bases = Counter(resolve.card_key(n).rstrip("+") for n, _ in labels)
    if separate and Counter(n.rstrip("+") for n in separate.elements()) == bases and separate != found:
        return []
    if found == Counter(resolve.card_key(n) for n, _ in labels):
        return ordered
    return ordered if found == separate and Counter(n.rstrip("+") for n, _ in ordered) == bases else []


async def _read_lesson_hud(r: Run, f: np.ndarray, names: list[str], spec: dict) -> dict:
    """A lesson has a count of turns left and a goal countdown, never ranking columns."""
    hud = dict(turns_left=None, mult=None, type=None, hp=None, genki=None, score=None,
               hand=[], select=False, skip=False, rivals=[], frame=f, lesson_dial=True)
    regions = lesson_boxes(f)
    if not regions:
        return hud
    got = await ocr_regions(r, f, regions)

    def text(key):
        return "".join(norm(e["text"]) for e in got.get(key, ())).upper()

    def scalar(key):
        return _lesson_scalar(got.get(key, ()))

    x, y, w, h = regions["meter"][:4]
    raw_hand = [e for e in got.get("hand", ()) if not norm(e["text"]).isdigit()]
    selected = "SELEC" in text("hand") or battle_targets.selected_card(f, None) is not None
    if "hand" in regions:
        hand_top, hand_h = regions["hand"][1], regions["hand"][3]
        title_hand = [
            e for e in raw_hand
            if e.get("box") and e["box"][1] + e["box"][3] / 2 >= hand_top + .35 * hand_h
        ]
        hand = title_hand or raw_hand
    else:
        hand = raw_hand
    label = text("goal")
    target = spec.get("perfect_score") if "PERFECT" in label else spec.get("clear_score") if "CLEAR" in label else None
    left = lesson_meter(f, regions, scalar("meter"))
    _has_alnum = lambda els: any(ch.isalnum() for e in els for ch in e.get("text", ""))
    reader = getattr(getattr(r, "service", None), "reader", None)
    if (left is None and reader is not None and not _has_alnum(got.get("meter", ()))
            and _nonuniform_crop(f, regions["meter"])):
        meter_els = await _ocr_single_region(r, f, regions["meter"], min_rgb=True, scale=2, pad=24)
        left = _lesson_scalar(meter_els)
    # With a card lifted the large number is a preview of how much will remain after playing it.
    if selected:
        target = spec.get("perfect_score") if "CLEAR" in text("cleared") else spec.get("clear_score")
        before = scalar("before")
        hud["preview_left"] = left
        hud["before_left"] = before
        left = before if before is not None and left is not None and before >= left else None
    if target and left is not None and 0 <= left <= target:
        current = int(target - left)
        if target != spec.get("perfect_score") or current >= (spec.get("clear_score") or 0):
            hud["score"] = current
    hp_val = None if selected else lesson_hp(f, regions, scalar("hp"))
    if (not selected and hp_val is None and reader is not None and "hp" in regions
            and not _has_alnum(got.get("hp", ())) and _nonuniform_crop(f, regions["hp"])):
        hp_els = await _ocr_single_region(r, f, regions["hp"], min_rgb=False, pad=24)
        hp_val = _lesson_scalar(hp_els)
    # The heart and shield already include costs while a card is lifted.
    if selected:
        hud["preview_hp"] = scalar("hp")
    tracked = getattr(r, "road_tracked_deck", None)
    deck_for_match = (
        list(tracked)
        if tracked and CATALOGUE and (names is CATALOGUE or len(names) >= len(CATALOGUE))
        else names
    )
    deck_keys = {resolve.card_key(d) for d in deck_for_match if resolve.card_key(d)} if deck_for_match else set()
    labels = read_hand(hand, names)
    slot_exact: list[tuple[str, float]] = []
    if not selected and "hand" in regions:
        iso = exam_observation.isolated_labels(hand, labels, regions["hand"], deck=deck_for_match)
        if iso:
            labels, slot_exact = iso, iso
        else:
            slot_els, slot_labels = await _read_hand_slots(r, f, regions["hand"], names)
            if slot_labels:
                hand, labels, slot_exact = slot_els, slot_labels, slot_labels
    if not selected and labels and not slot_exact and "hand" in regions:
        _, top, _, height = regions["hand"][:4]
        bands = card_bands(f, top + round(.43 * height), top + round(.94 * height))
        # An OCR line can be wider than the strip or even reverse card names.
        # Re-read the full scene and match exact variants, never zip by counts.
        if bands and len(bands) == len(labels):
            by_band = [[n for n, cx in labels if abs(cx - band) < .65*w] for band in bands]
            if all(len(pair) == 1 for pair in by_band) and Counter(pair[0] for pair in by_band) == Counter(
                    n for n, _ in labels):
                labels = [(pair[0], band) for pair, band in zip(by_band, bands)]
            else:
                with clock(r).span("ocr"):
                    raw = await asyncio.to_thread(r.service.reader, f)
                view = View.parse({"ts": time.time(), **raw})
                if _battle_recorder(r) is not None:
                    hud["evidence_obstructed"] = _obstructed_scene(view)
                aligned = aligned_hand_labels(view, f.shape[1],
                                              (*regions["hand"][:4], f.shape[0]), bands, labels, raw_labels=hand)
                # The narrowed deck can force a clipped title into the wrong upgrade.
                # Require both OCR passes to agree before using the printed variant.
                if not aligned:
                    printed = [(_canonical_hand_card(e["text"], candidates=names), e["box"][0]+e["box"][2]/2)
                               for e in hand]
                    if (all(n for n, _ in printed) and Counter(n.removesuffix("+") for n, _ in printed)
                            == Counter(resolve.card_key(n).removesuffix("+") for n, _ in labels)):
                        aligned = visible_exam_slots(view, f, printed, lesson_row=regions["hand"][:4])
                aligned = aligned or visible_exam_slots(view, f, labels, lesson_row=regions["hand"][:4], deck=deck_for_match)
                if not aligned or not exam_observation.isolated_labels(hand, aligned, regions["hand"], deck=deck_for_match):
                    prev_aligned = aligned
                    aligned = []
                    disagreed = False
                    enlarged = await ocr_regions(r, f, {str(k): (*regions["hand"][:4], k) for k in (3, 2)})
                    for readings in enlarged.values():
                        cand = aligned_hand_labels(view, f.shape[1], (*regions["hand"][:4], f.shape[0]),
                                                   bands, labels, raw_labels=readings)
                        if cand:
                            aligned = cand
                            title_els = [e for e in readings if e["box"][1] + e["box"][3] / 2 >= top + .35 * height]
                            if exam_observation.isolated_labels(title_els, aligned, regions["hand"], deck=deck_for_match):
                                hand = title_els
                                break
                            continue
                        if prev_aligned:
                            base_cands = {n.rstrip("+") for n, _ in prev_aligned} | {f"{n.rstrip('+')}+" for n, _ in prev_aligned}
                            seen = Counter(
                                f"{c}+" if (not c.endswith("+") and deck_keys and c not in deck_keys and f"{c}+" in deck_keys) else c
                                for e in readings if (c := _canonical_hand_card(e["text"], candidates=base_cands))
                            )
                            prev_counts = Counter(n for n, _ in prev_aligned)
                            if (seen and Counter(n.rstrip("+") for n in seen.elements()) == Counter(n.rstrip("+") for n in prev_counts.elements())
                                    and seen != prev_counts):
                                disagreed = True
                        if not aligned:
                            printed = [(_canonical_hand_card(word, candidates=names), e["box"][0]+e["box"][2]/2)
                                       for e in readings for word in e["text"].split() if not word.isdigit()]
                            if (all(n for n, _ in printed) and Counter(n.removesuffix("+") for n, _ in printed)
                                    == Counter(resolve.card_key(n).removesuffix("+") for n, _ in labels)):
                                aligned = visible_exam_slots(view, f, printed, lesson_row=regions["hand"][:4])
                                if aligned:
                                    break
                    if not aligned and prev_aligned and not disagreed:
                        aligned = prev_aligned
                labels = aligned
        else:
            # A dark card or 眠気 label can be invisible to the band detector;
            # recover exact slot centres from full-frame OCR before falling back to linear split.
            aligned = []
            if not exam_observation.isolated_labels(hand, labels, regions["hand"], deck=deck_for_match):
                with clock(r).span("ocr"):
                    raw = await asyncio.to_thread(r.service.reader, f)
                view = View.parse({"ts": time.time(), **raw})
                if _battle_recorder(r) is not None:
                    hud["evidence_obstructed"] = _obstructed_scene(view)
                aligned = visible_exam_slots(view, f, labels, lesson_row=regions["hand"][:4], deck=deck_for_match)
                if aligned:
                    labels = aligned
                    keys = {resolve.card_key(n) for n, _ in aligned}
                    view_hand = sorted(
                        [
                            {
                                "box": [
                                    round(e.box[0] * f.shape[1]),
                                    round(e.box[1] * f.shape[0]),
                                    round(e.box[2] * f.shape[1]),
                                    round(e.box[3] * f.shape[0]),
                                ],
                                "text": e.text,
                            }
                            for e in view.elements
                            if e.kind in ("text", "button", "icon")
                            and e.box[2] > 0
                            and top <= e.centre[1] * f.shape[0] <= top + height
                            and _canonical_hand_card(e.text, candidates=keys)
                        ],
                        key=lambda item: item["box"][0],
                    )
                    if exam_observation.isolated_labels(view_hand, labels, regions["hand"], deck=deck_for_match):
                        hand = view_hand
            if not aligned:
                # A dark 眠気 label can be invisible to the band detector.
                for band in bands:
                    near = [i for i, (_, cx) in enumerate(labels) if abs(cx - band) < .65 * w]
                    if len(near) == 1:
                        labels[near[0]] = (labels[near[0]][0], band)
    exact = (slot_exact or exam_observation.isolated_labels(hand, labels, regions["hand"], deck=deck_for_match)
             if labels and not selected and "hand" in regions else [])
    if not selected:
        hud.update(_shield_fields(got, shield_digits(f, regions.get("genki"))))
    turns_left, extra_turns = lesson_turn_extra(f, regions, scalar("turn"))
    hud.update(exact_slots=bool(exact), turns_left=turns_left,
               **({"lesson_extra_turns": extra_turns} if extra_turns else {}),
               hp=None if selected else hp_val,
               hand=labels, select=selected, skip="SKIP" in text("skip"),
               deselect=_stage_deselect(
                   f,
                   hud_bottom=y + h + round(.45 * w),
                   default_x=x + w // 2,
                   default_y=y + h + round(.65 * w),
               ))
    _remember_hud_rois(r, f, regions, skip_seen=hud["skip"])
    return hud


def _stage_deselect(
    frame: np.ndarray,
    *,
    hud_bottom: float,
    default_x: int,
    default_y: int,
    panel: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    """Safe stage tap point outside the top HUD and above any lifted card tooltip (including tall 成長効果 popups)."""
    if panel is None and isinstance(frame, np.ndarray) and frame.ndim == 3:
        panel = battle_targets.tooltip(frame)
    if panel is not None:
        px, py, pw, ph = panel
        margin = max(16, round(0.04 * pw))
        if py - hud_bottom >= margin:
            return px + pw // 2, round((hud_bottom + py) / 2)
        if py >= margin * 2:
            return px + pw // 2, py - margin
        right_gap = frame.shape[1] - (px + pw)
        if right_gap >= margin:
            return px + pw + right_gap // 2, py + ph // 2
    return default_x, default_y


def _remember_hud_rois(r, frame: np.ndarray, regions: dict[str, tuple[int, ...]], *, skip_seen: bool) -> None:
    """Cache dynamic ROI bounds and local SKIP-detector trust on `r` for pixel-gated settle/landed."""
    try:
        r._hud_rois = (id(frame), {k: tuple(reg[:4]) for k, reg in regions.items()})
        if skip_seen and isinstance(frame, np.ndarray) and frame.ndim == 3:
            r._skip_local_trusted = _skip_visible(r, frame)
    except AttributeError:
        pass


def _shield_digit_counts(frame, box):
    """Count complete, separated foreground digits at both brightness thresholds."""
    if not box:
        return ()
    x, y, w, h = box[:4]
    crop = frame[y:y+h, x:x+w]
    if crop.shape[:2] != (h, w):
        return ()
    counts = []
    for level in (195, 210):
        _, glyphs = _shield_digit_components(crop, level)
        counts.append(0 if any(a + width > b for (_, a, width), (_, b, _) in zip(glyphs, glyphs[1:])) else len(glyphs))
    return counts


def shield_digits(frame, box):
    counts = _shield_digit_counts(frame, box)
    return counts[0] if counts and counts[0] and counts[0] == counts[1] else None


_SHIELD_COUNT_CONFLICT = object()


def _exam_shield_region(frame, box):
    """Large values extend past the cyan badge. Never fall back to just the middle digits."""
    if not box:
        return None, None
    x, y, w, h = box[:4]
    pad = min(w // 2, x, frame.shape[1] - x - w)
    wide = (x - pad, y, w + 2 * pad, h)
    counts = _shield_digit_counts(frame, wide)
    if max(counts, default=0) > 2:
        return wide, counts[0] if counts[0] == counts[1] else _SHIELD_COUNT_CONFLICT
    return box[:4], shield_digits(frame, box)


_SHIELD_KEYS = ("genki", "genki_inv", "genki_alt")


def shield_value(got, count, *, min_reads=1):
    """Require unanimity across numeric crops and any reliable foreground count."""
    reads = [v for k in _SHIELD_KEYS if (v := number(got.get(k, ()))) is not None]
    if len(reads) < min_reads or len(set(reads)) != 1:
        return None
    value = reads[0]
    return value if count is None or len(str(value)) == count else None


def _shield_fields(got, count):
    value = shield_value(got, count)
    if count is _SHIELD_COUNT_CONFLICT or (
            value is None and any(number(got.get(k, ())) is not None for k in _SHIELD_KEYS)):
        return {"genki": None, "genki_conflict": True}
    return {"genki": value}


_SHARP_GENKI_DROP_MIN = 20


def _short_shield(value: int | None, expected: int) -> bool:
    if value is None or value < 0:
        return False
    digits, full = str(value), str(expected)
    return len(digits) < len(full) and digits in full


def _sharp_genki_drop(value: int | None, expected: int) -> bool:
    """Whether a HUD 元気 read drops >50% below a high mirror prediction."""
    return (
        value is not None
        and value >= 0
        and expected >= _SHARP_GENKI_DROP_MIN
        and value < expected / 2
    )


def _needs_shield_verify(value: int | None, expected: int) -> bool:
    """A clipped-digit read or >50% downward drop from high shield requires corroboration."""
    return _short_shield(value, expected) or _sharp_genki_drop(value, expected)


def _status_corroborates_genki(st: dict[str, dict] | None, genki: int | None) -> bool:
    """Whether an authoritative status-panel reading explicitly confirms `genki`."""
    if not isinstance(st, dict) or genki is None:
        return False
    entry = st.get("元気")
    return isinstance(entry, dict) and type(entry.get("n")) is int and entry.get("n") == genki


def _accept_genki_sync(genki: int | None, s: sim.State, *, genki_verified: bool = False,
                       st: dict[str, dict] | None = None) -> bool:
    """Whether HUD `genki` may overwrite `s.genki`.

    Allows plausible gains, ordinary shield consumption (<=50% or low shield), and drops
    already simulated in `s.genki`; requires multi-frame verification (`genki_verified`)
    or authoritative status-panel corroboration for clipped digits or >50% drops from high shield.
    """
    if not plausible_genki(genki, s):
        return False
    if not _needs_shield_verify(genki, s.genki):
        return True
    return genki_verified or _status_corroborates_genki(st, genki)


async def _read_shield_once(r, hud):
    """Grab one fresh frame and read the shield via two agreeing OCR crops (raw + masked)."""
    if not hasattr(r, "frame"):
        return None
    frame = await r.frame()
    boxes = _hud_roi_boxes(r, hud, frame)
    box = (boxes or {}).get("genki")
    if not box or battle_targets.tooltip(frame):
        return None
    # One OCR batch, two renderings of the newly located shield.
    if getattr(r, "road_produce", False) and not hud.get("lesson_dial"):
        box, count = _exam_shield_region(frame, box)
    else:
        count = shield_digits(frame, box)
    if count is _SHIELD_COUNT_CONFLICT:
        return None
    got = await ocr_regions(r, frame, {"genki": (*box, 5), "genki_inv": (*box, 5, 2)})
    return shield_value(got, count, min_reads=2)


async def _verify_shield(r, hud, expected):
    """Clipped digits need a fresh two-crop check; >50% downward drops from high shield
    require two agreeing fresh frames (multi-frame corroboration) before any mirror write."""
    if not hud.get("genki_conflict") and not _needs_shield_verify(hud.get("genki"), expected):
        return hud
    value = await _read_shield_once(r, hud)
    if value is not None and _sharp_genki_drop(value, expected):
        await nap(r, 0.15)
        second = await _read_shield_once(r, hud)
        if second != value:
            value = None
    return {**hud, "genki": value, "genki_conflict": value is None, "genki_verified": value is not None}


def _battle_recorder(r):
    if getattr(r, "road_produce", False) and getattr(getattr(r, "proc", None), "id", None) == "produce-play":
        return getattr(r, "produce_evidence", None)
    return None


def _obstructed_scene(view):
    from gk.agent.produce_evidence import has_sensitive

    return bool(view.dialog or _is_drink_modal_view(view) or pile_scan.card_panel(view)
                or has_sensitive(view.elements))


def _observed_hud(r, hud, frame, captured, scene=None):
    """Pass the exact source frame to the optional recorder once, after both OCR passes."""
    recorder = _battle_recorder(r)
    if recorder is None:
        return hud
    turn = hud.get("turns_left")
    scene = scene or hud.get("selection_view")
    if (type(turn) is not int or turn <= 0 or not hud.get("skip")
            or not (hud.get("hand") or hud.get("select"))
            or not any(type(hud.get(k)) is int and hud[k] >= 0 for k in ("hp", "score"))
            or hud.get("frame") is not frame
            or hud.get("evidence_obstructed") or (scene and _obstructed_scene(scene))):
        if getattr(recorder, "full", False) is True:
            recorder.unavailable("unverified_hud")
        return hud
    try:
        recorder.hud(hud, frame, captured)
    except Exception as exc:
        # Evidence must not affect a decision. Do not log frames, OCR text or paths.
        log.warning("battle HUD evidence unavailable (%s)", type(exc).__name__)
    return hud


async def read_hud(r: Run, names: list[str]) -> dict:
    captured = time.time()
    f = await r.frame()
    if (spec := getattr(r, "road_lesson", None)) is not None:
        hud = await _read_lesson_hud(r, f, names, spec)
        return _observed_hud(r, hud, f, captured)
    dynamic = getattr(r, "road_produce", False)
    if dynamic:
        layout = battle_targets.exam_regions(f)
        if not layout:
            return dict(turns_left=None, mult=None, type=None, hp=None, genki=None, score=None,
                        hand=[], select=False, skip=False, rivals=[], frame=f)
        regions, digit_regions = layout
        shield, shield_count = _exam_shield_region(f, digit_regions.get("genki"))
        if shield and isinstance(shield_count, int) and shield_count > 1:
            digit_regions.update(genki=(*shield, 3), genki_inv=(*shield, 3, 2), genki_alt=(*shield, 4, 2))
        col = "score" in regions
        if col:
            # The ranking portrait behind an opening zero can add a bogus extra digit.
            # Independently read only the first glyph. A nonzero score has no leading zero.
            sx, sy, _, sh = regions["score"]
            digit_regions["leading"] = (max(0, sx-round(.12*sh)), sy, round(.92*sh), sh, 3)
        rivals = [name for name in regions if name.startswith("rival")]
    else:
        regions = dict(HUD)
        band = _our_column_band(f)
        col = (band[0], band[1]) if band else None
        score_y = band[4] if band else 94
        if col:
            regions["score"] = (col[0] + 3, score_y, col[1] - col[0] + 3, 32)  # 6 digits run ~4 px past the frame line
        rivals = rival_columns(f)
        for i, (a, b) in enumerate(rivals):
            regions[f"rival{i}"] = (a, score_y + 2, b - a, 28)
        digit_regions = dict(DIGITS)
        if tb := turn_dial_box(f):
            digit_regions["turn"] = (*tb, 3, 1)
        if hb := hp_box(f):
            digit_regions["hp"] = (*hb, 3)
        if sb := shield_box(f):
            digit_regions["genki"] = (*sb, 3)
            digit_regions["genki_inv"] = (*sb, 3, 2)
    ocr_regions_in = ({**regions, **{k: (*regions[k], 2) for k in rivals if len(regions[k]) == 4}}
                      if dynamic and rivals else regions)
    combined_regions = {**ocr_regions_in, **digit_regions}
    started = time.monotonic()
    got = await ocr_regions(r, f, combined_regions)
    roi_ms = round(1000 * (time.monotonic() - started))
    got.setdefault("genki", [])
    turns_left = number(got["turn"])
    if dynamic and turns_left is None:
        # OCR can omit a clear single numeral (W10 T7). Reuse the isolated
        # glyph match on the current dial only. Never override a numeric read.
        turns_left = lesson_turn(f, digit_regions, None)
    mtext = "".join(norm(e["text"]) for e in got["mult"])
    mult = re.search(r"(\d{2,5})\s*%", mtext)
    mtype = next((TYPES[n] for n in TYPES if n in mtext.replace("ピ", "ビ")), None) or next(
        (TYPES[n] for n in TYPES if SequenceMatcher(None, re.sub(r"[\d%]", "", mtext), n).ratio() > 0.6), None)
    skip_label = next((e for e in got["skip"] if "SKIP" in norm(e["text"]).upper()), None)
    detected = read_hand(got["hand"], names)
    slots = (exam_observation.isolated_labels(got["hand"], detected, regions["hand"], deck=names)
             if dynamic and skip_label else [])
    labels = slots or snap_hand(detected, card_bands(
        f, regions["hand"][1], regions["hand"][1] + regions["hand"][3]))
    slot_source = "labels" if slots else "strips"
    scene_ms = 0
    full_view = None
    if dynamic and skip_label and not slots and "hand" in regions:
        slot_started = time.monotonic()
        _, slot_labels = await _read_hand_slots(r, f, regions["hand"], names)
        roi_ms += round(1000 * (time.monotonic() - slot_started))
        if slot_labels:
            labels = slots = slot_labels
            slot_source = "slots"
    if dynamic and labels and skip_label and not slots:
        started = time.monotonic()
        with clock(r).span("ocr"):
            raw = await asyncio.to_thread(r.service.reader, f)
        scene_ms = round(1000 * (time.monotonic() - started))
        full_view = View.parse({**raw, "ts": captured})
        slots = visible_exam_slots(full_view, f, labels, deck=names)
        if slots:
            labels = slots
            slot_source = "scene"
    hud = {
        **({"selection_view": full_view} if full_view is not None and slots else {}),
        "exact_slots": bool(slots), "slot_source": slot_source, "roi_ms": roi_ms, "scene_ms": scene_ms,
        "turns_left": turns_left,
        "deselect": (
            _stage_deselect(
                f,
                hud_bottom=(regions["score"][1] + regions["score"][3] + 12) if "score" in regions else round(skip_label["box"][1] * .25),
                default_x=f.shape[1] // 2,
                default_y=round(skip_label["box"][1] * .35),
            )
            if skip_label else None
        ),
        "mult": int(mult.group(1)) if mult else None,
        "type": mtype or type_by_colour(f, regions["mult"] if dynamic else None),
        "hp": number(got["hp"]),
        **_shield_fields(got, shield_count if dynamic else None),
        "score": (0 if col and "".join(norm(e["text"]) for e in got.get("leading", [])) == "0"
                  and (exam_score_number(got["score"]) or 0) < 10 else exam_score_number(got["score"]) if col else None),
        "hand": labels,
        "select": any("SELECT" in norm(e["text"]).upper() for e in got["hand"]),  # a card left selected
        "skip": any("SKIP" in norm(e["text"]).upper() for e in got["skip"]),
        "rivals": [number(got[f"rival{i}"]) for i in range(len(rivals))],  # their scores now, 1st place first
        "frame": f,
    }
    _remember_hud_rois(r, f, combined_regions, skip_seen=hud["skip"])
    return _observed_hud(r, hud, f, captured, full_view)


# ───────────────────────────── popups ─────────────────────────────

def find_round_x(frame: np.ndarray) -> tuple[int, int] | None:
    return battle_targets.popup_close(frame)


async def _wait_round_x(r: Run, *, shown: bool, limit: float, poll: float = 0.08) -> tuple[int, int] | None:
    """Poll `find_round_x(frame)` until the round × is `shown` (or gone), at most `limit` s."""
    end = time.monotonic() + limit
    at: tuple[int, int] | None = None
    while True:
        at = find_round_x(await r.frame())
        if bool(at) == shown:
            if shown:
                await nap(r, 0.10)  # let popup text finish fading in before OCR
            return at
        rem = end - time.monotonic()
        if rem <= 0:
            return at
        await nap(r, min(poll, rem))


async def close_popup(r: Run) -> None:
    at = find_round_x(await r.frame())
    if at:
        await r.poke(*at)
        await _wait_round_x(r, shown=False, limit=0.5)


def _is_adb(r: Run) -> bool:
    """Whether `r` is driving the Android ADB backend (where wheel events expand into multi-step touch drags)."""
    svc = getattr(r, "service", None)
    cfg = getattr(svc, "cfg", None)
    if str(getattr(cfg, "backend", "") or "").strip().lower() == "adb":
        return True
    grabber = getattr(svc, "grabber", None)
    return bool(getattr(grabber, "_use_adb", False))


def _frame_changed(
    a: np.ndarray | None,
    b: np.ndarray | None,
    region: tuple[int, int, int, int] | None = None,
    threshold: float = 1.5,
) -> bool:
    """Whether two BGR frames differ meaningfully inside `region` (x, y, w, h)."""
    diff = _frame_roi_diff(a, b, region)
    return diff is not None and diff > threshold


_X11_SCROLL_MIN_WAIT_S = 0.10
_X11_SCROLL_POLL_S = 0.04
_X11_SCROLL_STILL_THRESHOLD = 0.5
_X11_SCROLL_STILL_FRAMES = 2


def _valid_crop_region(
    frame: np.ndarray | None,
    crop_region: tuple[int, int, int, int] | None,
) -> tuple[int, int, int, int] | None:
    """Validate `(x, y, w, h)` against `frame`'s pixel bounds, returning None on invalid/empty crops."""
    if crop_region is None or not (isinstance(frame, np.ndarray) and frame.ndim == 3):
        return None
    fh, fw = frame.shape[:2]
    try:
        x, y, w, h = (int(v) for v in crop_region)
    except (TypeError, ValueError):
        return None
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > fw or y + h > fh:
        return None
    return (x, y, w, h)


def _inventory_popup_crop(view: View | None, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Derive the inventory popup list band `(0, y0, fw, y1 - y0)` strictly from detected title and tab anchors."""
    if view is None:
        return None
    fw, fh = int(size[0]), int(size[1])
    if fw <= 0 or fh <= 0:
        return None
    titles = pile_scan.card_inventory_titles(view) or pile_scan.item_inventory_titles(view)
    title = titles[0] if titles else None
    card_tab = max(
        (e for e in view.all("button") if pile_scan.card_tab_count(e.text) is not None),
        key=lambda e: e.centre[1],
        default=None,
    )
    item_tab = _find_popup_tab(view, "Pアイテム")
    tabs = [e for e in (card_tab, item_tab) if e is not None]
    if title is None or not tabs:
        return None
    top = title.box[1] + title.box[3]
    tab_top = min(e.box[1] for e in tabs)
    if not (0.0 <= top < tab_top <= 1.0):
        return None
    y0 = max(0, min(fh - 1, round(top * fh)))
    y1 = max(y0 + 1, min(fh, round(tab_top * fh)))
    if y1 - y0 < max(16, round(0.15 * fh)):
        return None
    return (0, y0, fw, y1 - y0)


def _status_popup_crop(
    frame: np.ndarray | None,
    close: tuple[int, int] | None,
) -> tuple[int, int, int, int] | None:
    """Derive the status popup vertical band `(0, 0, fw, y1)` strictly above the detected `×` close anchor."""
    if close is None or not (isinstance(frame, np.ndarray) and frame.ndim == 3):
        return None
    fh, fw = frame.shape[:2]
    if fw <= 0 or fh <= 0:
        return None
    margin = max(4, round(0.03 * fw))
    y1 = min(fh, int(close[1]) - margin)
    if y1 < max(16, round(0.15 * fh)):
        return None
    return (0, 0, fw, y1)


def _popup_crop_kwargs(crop_region: tuple[int, int, int, int] | None) -> dict[str, Any]:
    """Pass `crop_region` only when `read_popup_texts` accepts it (preserving narrow test fakes)."""
    if crop_region is None:
        return {}
    sig = inspect.signature(read_popup_texts)
    if "crop_region" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    ):
        return {"crop_region": crop_region}
    return {}


def _frame_supports_part_poll(r: Run) -> bool:
    """Whether `r.frame` explicitly declares `part` for cheap X11 sub-region polling."""
    frame_fn = getattr(r, "frame", None)
    if frame_fn is None:
        return False
    try:
        return "part" in inspect.signature(frame_fn).parameters
    except (TypeError, ValueError):
        return False


async def _wait_scroll_frame(
    r: Run,
    prev_frame: np.ndarray | None,
    *,
    notches: int,
    scroll_wait: float | None = None,
    expect_change: bool = True,
    scroll_roi: tuple[int, int, int, int] | None = None,
) -> np.ndarray:
    """Wait for a popup wheel scroll to finish and settle, returning the new frame.

    On X11 (`not _is_adb(r)`), when a valid `prev_frame` and pollable ROI (explicit `scroll_roi` or
    `r.frame(part=...)`) are available, poll `_frame_part(r, roi)` every 40 ms within
    `[min_wait=0.10s, max_wait=scroll_wait]` and return early once pixel movement (`>= 0.5`) is
    observed (when `expect_change=True`) followed by 2 consecutive still frames (`diff < 0.5`),
    otherwise falling back to `max_wait`. On Android ADB each wheel batch expands into touch-drag
    strokes (~200 ms per stroke: `-60` takes ~1.2 s and `notches=8` takes ~320 ms + deceleration),
    so wait at least `1.45 s` for top-scrolls and `>= 0.65 s` per page scroll, then poll briefly
    until the scroll region changes (when expected) and stops moving.
    """
    if not _is_adb(r):
        max_wait = 0.35 if scroll_wait is None else float(scroll_wait)
        if (
            max_wait > 0
            and isinstance(prev_frame, np.ndarray)
            and prev_frame.ndim == 3
            and hasattr(r, "frame")
            and (scroll_roi is not None or _frame_supports_part_poll(r))
        ):
            fh, fw = prev_frame.shape[:2]
            roi = _valid_crop_region(prev_frame, scroll_roi) or (0, 0, fw, fh)
            rx, ry, rw, rh = roi
            prev_patch = prev_frame[ry:ry + rh, rx:rx + rw]
            started = time.monotonic()
            waited = 0.0
            min_wait = min(_X11_SCROLL_MIN_WAIT_S, max_wait)
            if min_wait > 0:
                await nap(r, min_wait)
                waited += min_wait
            cur = await _frame_part(r, roi)
            diff_prev = _frame_roi_diff(prev_patch, cur)
            if diff_prev is None:
                rem = max_wait - max(time.monotonic() - started, waited)
                if rem > 0:
                    await nap(r, rem)
                return await r.frame()
            moved = (not expect_change) or (diff_prev >= _X11_SCROLL_STILL_THRESHOLD)
            still = 0
            last = cur
            while max(time.monotonic() - started, waited) < max_wait - 1e-9:
                rem = max_wait - max(time.monotonic() - started, waited)
                step = min(_X11_SCROLL_POLL_S, rem)
                await nap(r, step)
                waited += step
                nxt = await _frame_part(r, roi)
                if not moved:
                    from_prev = _frame_roi_diff(prev_patch, nxt)
                    if from_prev is None:
                        rem = max_wait - max(time.monotonic() - started, waited)
                        if rem > 0:
                            await nap(r, rem)
                        return await r.frame()
                    if from_prev >= _X11_SCROLL_STILL_THRESHOLD:
                        moved = True
                        still = 0
                else:
                    step_diff = _frame_roi_diff(last, nxt)
                    if step_diff is None:
                        rem = max_wait - max(time.monotonic() - started, waited)
                        if rem > 0:
                            await nap(r, rem)
                        return await r.frame()
                    if step_diff < _X11_SCROLL_STILL_THRESHOLD:
                        still += 1
                        if still >= _X11_SCROLL_STILL_FRAMES:
                            last = nxt
                            break
                    else:
                        still = 0
                last = nxt
            if roi == (0, 0, fw, fh) and last.shape == prev_frame.shape:
                return last
            return await r.frame()
        await nap(r, max_wait)
        return await r.frame()

    if scroll_wait is not None:
        min_wait = float(scroll_wait)
    elif abs(notches) >= 30:
        min_wait = max(1.45, 0.25 + (abs(notches) / 10.0) * 0.22)
    else:
        min_wait = max(0.65, 0.20 + abs(notches) * 0.06)

    await nap(r, min_wait)
    cur = await r.frame()
    if not (isinstance(cur, np.ndarray) and cur.ndim == 3):
        return cur

    moved = (not expect_change) or (prev_frame is None) or _frame_changed(prev_frame, cur)
    if expect_change and not moved:
        for _ in range(4):
            await nap(r, 0.10)
            nxt = await r.frame()
            if _frame_changed(prev_frame, nxt):
                cur, moved = nxt, True
                break
            cur = nxt

    if moved:
        for _ in range(5):
            await nap(r, 0.10)
            nxt = await r.frame()
            if not _frame_changed(cur, nxt):
                return nxt
            cur = nxt
    return cur


def _popup_scroll_texts(els: list[dict]) -> list[str]:
    mid = [norm(e["text"]) for e in els if 80 <= e["box"][1] <= 740]
    return mid if mid else [norm(e["text"]) for e in els]


def _pages_have_scroll_gap(pages: list[list[dict]]) -> bool:
    """Whether any consecutive scroll page pair has zero overlapping interior text lines.

    Guard desktop status and pile scans against jumps past unseen rows.
    """
    if len(pages) < 2:
        return False
    prev_lines: set[str] | None = None
    for page in pages:
        interior = {norm(e["text"]) for e in page if e.get("text") and 180 <= e["box"][1] <= 700}
        if not interior:
            interior = set(_popup_scroll_texts(page))
        if prev_lines and interior and prev_lines.isdisjoint(interior):
            return True
        if interior:
            prev_lines = interior
    return False


def _needs_selection_scene(hud: dict, refused: dict[str, str]) -> bool:
    """Whether `play_battle` needs a full `_selection_scene` check for a hidden SELECT banner.

    When `hud` already reports an unselected, exact/label-verified hand and we are not recovering
    from a refusal, `hud["select"]` + `_has_lifted_ui` establish the unselected state locally without
    burning a full remote OCR + YOLO `_scene` call on every move.
    """
    if hud.get("select") or _has_lifted_ui(hud.get("frame")):
        return False
    if refused or hud.get("hand_partial") or not hud.get("skip"):
        return True
    return not (hud.get("exact_slots") or hud.get("slot_source") == "labels")


async def _selection_scene(r, hud):
    """Only the same fresh full read that established the visible slots can replace this request."""
    from gk.agent.actions import SETTLE_AFTER_TAP

    view = hud.get("selection_view")
    if (view and view.ts >= getattr(r,"tapped_at",0) + SETTLE_AFTER_TAP
            and hud.get("double_checked") and hud.get("exact_slots") and hud.get("skip") and not hud.get("select")
            and not hud.get("hand_partial") and not view.dialog and battle_skip_button(view)
            and not _is_drink_modal_view(view) and not pile_scan.card_panel(view)):
        return view
    return await r._scene(lambda v: True, "the screen", 12.0)


async def read_popup_texts(r: Run, scrolls: int, at: tuple[int, int], notches: int = 6,
                           to_end: bool = False, scroll_wait: float | None = None,
                           stop_when=None,
                           crop_region: tuple[int, int, int, int] | None = None) -> list[list[dict]]:
    """The popup's OCR elements on each of `scrolls` + 1 screens, scrolling with the wheel in between.
    `to_end`: stop early once a scroll no longer changes the text (the list's foot is on screen).
    `crop_region`: optional anchor-derived `(x, y, w, h)` popup band in frame pixels; when valid, only
    that band is sent to OCR and returned boxes are translated back into full-frame `(W, H)` pixels.

    Pipelined: a page's OCR runs while the list scrolls to the next one and settles. A page costs the
    longer of the OCR (~0.35–0.6 s remote) and the scroll's settle wait instead of both. With `to_end`
    the scroll after the last page is spent (the list is at its foot, so it moves nothing)."""
    def _start_ocr(frame):
        roi = _valid_crop_region(frame, crop_region)
        if roi is not None:
            cx, cy, cw, ch = roi
            ocr_img = np.ascontiguousarray(frame[cy:cy + ch, cx:cx + cw])
            size = (frame.shape[1], frame.shape[0])
        else:
            ocr_img = frame
            size = (W, H)
        return asyncio.create_task(asyncio.to_thread(_read_ocr_only, r.service.reader, ocr_img)), roi, size

    def elements(scene: dict, job_roi: tuple[int, int, int, int] | None, job_size: tuple[int, int]) -> list[dict]:
        if job_roi is not None:
            cx, cy, cw, ch = job_roi
            fw, fh = job_size
            sx, sy = W / fw, H / fh
            return [
                {
                    "text": e["text"],
                    "box": (
                        (cx + e["box"][0] * cw) * sx,
                        (cy + e["box"][1] * ch) * sy,
                        (e["box"][2] * cw) * sx,
                        (e["box"][3] * ch) * sy,
                    ),
                }
                for e in scene["elements"]
                if e.get("text")
            ]
        return [{"text": e["text"], "box": tuple(v * s for v, s in zip(e["box"], (W, H, W, H)))}
                for e in scene["elements"] if e.get("text")]

    pages: list[list[dict]] = []
    f = await r.frame()
    # A remote helper has multiple workers. Start OCR on the newly settled
    # page while the previous one is still returning. Never advance another
    # scroll before consuming the preceding result. Local OCR has one lock.
    pipeline = to_end and getattr(r, "road_produce", False) and not _is_adb(r) and ocr_remote(r)
    job = upcoming = None
    try:
        for i in range(scrolls + 1):
            if job is None:
                job = _start_ocr(f)
            unchanged = False
            if i < scrolls:
                f_prev = f
                roi = _valid_crop_region(f_prev, crop_region)
                await r.wheel(*at, notches)
                f = await _wait_scroll_frame(
                    r, f_prev, notches=notches, scroll_wait=scroll_wait,
                    expect_change=True, scroll_roi=roi,
                )
                if to_end and isinstance(f_prev, np.ndarray) and isinstance(f, np.ndarray) and f_prev.ndim == 3 and f.shape == f_prev.shape:
                    if roi is not None:
                        region = roi
                    else:
                        h_f, w_f = f.shape[:2]
                        region = (int(0.12 * w_f), int(0.12 * h_f), int(0.76 * w_f), int(0.66 * h_f)) if (w_f >= 200 and h_f >= 200) else None
                    unchanged = not _frame_changed(f_prev, f, region=region, threshold=0.5)
                if not unchanged and pipeline and not job[0].done() and ocr_remote(r):
                    upcoming = _start_ocr(f)
            with clock(r).span("ocr"):
                task, job_roi, job_size = job
                page = elements(await task, job_roi, job_size)
            pages.append(page)
            job, upcoming = upcoming, None
            if stop_when is not None and stop_when(pages):
                break
            if unchanged:
                if not (len(pages) >= 2 and _popup_scroll_texts(pages[-1]) == _popup_scroll_texts(pages[-2])):
                    pages.append(list(page))
                break
            if to_end and i and _popup_scroll_texts(pages[-1]) == _popup_scroll_texts(pages[-2]):
                break
    finally:
        for item in (job, upcoming):
            if item is not None:
                task = item[0]
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    return pages


STATUS_NAMES = {
    "好印象": "impression", "やる気": "motivation", "集中": "focus", "絶好調": "perfect", "好調": "good",
    "消費体力減少": "half_cost", "消費体力増加": "double_cost", "消費体力削減": "cost_cut",
    "パラメータ上昇量減少": "score_down", "パラメータ上昇量増加": "score_up",
    "スキルカード使用数追加": "plays", "好印象強化": "boost_impression", "全力値": "fullpower",
    "不調": "bad", "不安": "anxiety", "低下状態無効": "debuff_immune", "応援": "support",
    "メタモルフォーゼ": "metamorphose", "元気増加無効": "no_genki", "気まぐれ": "whim", "スランプ": "slump",
    "弱気": "weak", "手札減少": "hand_down", "発動予約": "reserved", "スキルカード追加発動": "repeat",
    "メンタルスキルカード使用不可": "no_mental", "アクティブスキルカード使用不可": "no_active",
    "スキルカード使用不可": "no_card",  # the title as read (2026-12-10, stage 16 T7): which kind is not in it
}
CARD_BANS = {"メンタルスキルカード使用不可": "no_mental", "アクティブスキルカード使用不可": "no_active"}
STATUS_ALIASES = {
    "絕好調": "絶好調",  # OCR's traditional 絕
    "休力": "体力",  # PP-OCR lookalike 体 → 休 (e.g. 消費休力减少)
    "体カ": "体力",  # PP-OCR lookalike 力 → katakana カ
    "休カ": "体力",  # combined 体 → 休 and 力 → katakana カ
    "减": "減",  # simplified Chinese 减 → 減 (消費体力減少 / 消費体力削減 / パラメータ上昇量減少 / 手札減少)
    "调": "調",  # simplified Chinese 调 → 調 (好調 / 絶好調 / 不調)
    "无": "無",  # simplified Chinese 无 → 無 (低下状態無効 / 元気増加無効)
    "效": "効",  # Chinese 效 → 効 (低下状態無効 / 元気増加無効)
    "态": "態",  # simplified Chinese 态 → 態 (低下状態無効)
    "发": "発",  # simplified Chinese 发 → 発 (発動予約 / スキルカード追加発動)
    "约": "約",  # simplified Chinese 约 → 約 (発動予約)
    "应": "応",  # simplified Chinese 应 → 応 (応援)
}
STACKABLE_PCT = ("好印象強化", "パラメータ上昇量増加", "パラメータ上昇量減少")


def norm_status_text(text: str) -> str:
    """Normalize OCR text for battle status popup titles (NFKC + OCR_FIXES + status lookalikes)."""
    t = norm(text)
    for a, b in STATUS_ALIASES.items():
        t = t.replace(a, b)
    return t


def _status_title_key(text: str) -> tuple[str | None, bool]:
    """Return `(matched_key, is_known_description)` for a status popup title candidate."""
    t = norm_status_text(text)
    for k in sorted(STATUS_NAMES, key=len, reverse=True):
        if t.startswith(k):
            rest = t[len(k):]
            if rest == "" or rest.startswith("おすすめ") or re.fullmatch(r"[^\wぁ-んァ-ヶー一-龯+＋\-−]{1,2}", rest):
                return k, False
            return None, True
    return None, False


def parse_statuses(pages: list[list[dict]]) -> dict[str, dict]:
    """{status: {"n": first number, "pct": %, "turns": N ターン, "times": N 回, "stacks": [(pct, turns), ...]}}
    from the status popup. Known status names anchor the title column. Their values are on
    the next line. Stackable percentage statuses collect all distinct (pct, turns) rows into `"stacks"` while
    preserving top-level fields for backward compatibility; an unparsed entry (`"n" not in found[key]`, e.g. a
    row clipped at a scroll boundary) is overwritten if a later page reads a number for it."""
    found: dict[str, dict] = {}
    for els in pages:
        anchors = [e["box"][0] for e in els if _status_title_key(e["text"])[0] is not None]
        if not anchors:
            continue
        column = float(np.median(anchors))
        for e in els:
            x, y, w, h = e["box"]
            if abs(x-column) > h:
                continue
            t = norm_status_text(e["text"])
            key, is_desc = _status_title_key(t)
            if not key and not is_desc and len(t) >= 3 and not re.search(r"\d", t) and re.fullmatch(r"[ぁ-んァ-ヶー一-龯・（）()]+", t):
                key = "?" + t  # a title we have no name for: kept (and warned about) so its name can be learnt
            if not key:
                continue
            stackable = key in STACKABLE_PCT
            line = " ".join(norm(o["text"]) for o in sorted(els, key=lambda o: o["box"][0])
                            if x-h <= o["box"][0] <= x+9*h and .45*h < o["box"][1] - y < 1.9*h)
            line = traces.duration_line(line)
            d: dict = {"line": line}
            if m := re.search(r"(\d+)\s*%", line):
                d["pct"] = int(m.group(1))
            if m := re.search(r"(\d+)\s*タ", line):
                d["turns"] = int(m.group(1))
            if m := re.search(r"(\d+)\s*回", line):
                d["times"] = int(m.group(1))
            if m := re.search(r"\d+", line):
                d["n"] = int(m.group())
            if stackable:
                pair = (d["pct"], d.get("turns")) if "pct" in d else None
                if key not in found or ("n" not in found[key] and "n" in d):
                    if pair is not None:
                        d["stacks"] = [pair]
                    found[key] = d
                elif pair is not None:
                    stacks = found[key].setdefault("stacks", [])
                    if pair not in stacks:
                        stacks.append(pair)
            elif key not in found or ("n" not in found[key] and "n" in d):
                found[key] = d
            elif "n" in d and found[key].get("n") != d["n"]:
                found[key]["ambiguous"] = True
    return found


def _scheduled_hud(hud, turn_seen):
    """Preserve the physical dial when projecting a missing, high or bonus count onto the schedule."""
    left = hud.get("turns_left")
    return hud if left and left <= turn_seen else {**hud, "turns_left": turn_seen}


def held_dial_is_added_turn(turn_seen: int, left: int) -> bool:
    """Whether a new hand under the same scheduled count is a turn added by ターン追加. The scheduled
    count stays at one during bonus turns, even when a Produce exam displays the remaining bonus
    turns on its physical dial (docs/architecture.md, Added turns). So only a held 1 is an
    added turn; a held dial above 1 is the same turn (a missed tap, a redraw, an extra play) or a dial read
    that missed the drop, never a turn the schedule does not count. Before 2026-12-10 any held dial counted,
    and the mirror's turn ran one ahead of the game's from there (stage events a turn early)."""
    return turn_seen == 1 and left == 1


def _lesson_turn_end_advanced(
    turn_seen: int,
    new_left: int | None,
    *,
    max_turns: int,
    total: int,
    prev_extra: int = 0,
    new_extra: int = 0,
    added_since_obs: int = 0,
) -> bool:
    """Whether a settled post-turn-end lesson HUD reflects a real turn advance.

    Recognizes scheduled decrements (`new_left < turn_seen`), entry into extra turns (`1 +N → 0 +N`),
    and extra-turn decrements (`0 +3 → 0 +2`, `0 +2 → 0 +1`, or `prev_extra + added_since_obs - 1`
    when the turn-ending play itself added turns), while failing closed when `prev_extra >= 1` did
    not advance (e.g. `+2 → +2` with no added turn), even if `max_turns > total`.
    """
    if new_left is None:
        return False
    if new_left < turn_seen:
        return True
    if new_left != turn_seen or turn_seen != 1:
        return False
    if prev_extra >= 1:
        expected = prev_extra + max(0, added_since_obs) - 1
        return expected >= 1 and new_extra == expected
    if new_extra >= 1:
        return True
    return max_turns > total


def held_dial_shows_next_turn(s: sim.State, hud_type: str | None) -> bool:
    """Whether a new hand under a dial above 1 that did not drop on a re-read is still the next turn: the HUD
    shows the schedule's type for the mirror's next turn, which differs from this one's. The dial can read
    stale for a whole turn (2026-12-10: in 14 old traces the 5 → 4 drop was never read, the turn after reading
    5 up to 14 s on); a turn change whose type does not change is caught by `rivals_advanced`."""
    have, nxt = sim.turn_type(s), sim.turn_type(s, s.turn + 1)
    return hud_type in TYPES.values() and nxt == hud_type and have not in ("", "?", hud_type)


def rivals_advanced(prev: list[int | None] | None, cur: list[int | None] | None) -> bool:
    """Whether rival scores strictly increased since the previous read (evidence of a turn advance even when
    the dial stayed stale across consecutive same-type turns or held at 1 on an added turn)."""
    if not prev or not cur:
        return False
    pairs = [(a, b) for a, b in zip(prev, cur) if a is not None and b is not None]
    return bool(pairs) and all(b >= a for a, b in pairs) and any(b > a for a, b in pairs)


def plausible_hp(hp: int | None, s: sim.State) -> bool:
    """Reject obvious extra-digit 体力 misreads (37 → 137, 25 → 250) above max_stamina. A battle resumed
    without a snapshot may underestimate max_stamina, so modest increases above it stay allowed."""
    if hp is None:
        return False
    mx = getattr(s, "max_stamina", None)
    return (mx is not None and hp <= mx) or (hp < 100 and hp <= s.stamina + 20)


def plausible_genki(genki: int | None, s: sim.State) -> bool:
    """Reject extra-digit 元気 misreads (32 → 352, 37 → 357) far above the mirror's prediction while
    allowing legitimate やる気/元気 gains (including 100–999+ genki decks and multiplier events)."""
    if genki is None or genki < 0:
        return False
    mot = getattr(s, "motivation", 0) or 0
    return genki <= max(s.genki * 3 + 100, s.genki + 2 * mot + 100)


def status_check_due(s: sim.State, hud: dict, turn: int, ev_turns: set[int], last: int, misplay,
                     *, partial: bool = False) -> str:
    """Fast mode (road `fast=1`): why the status list must be read at the start of `turn`, or "" to trust the
    mirror. Read on a stage event's turn, on the turn after an event only when stage rules have `partial`
    gaps or HUD scalars cannot be verified against the mirror, after a misplay, whenever the HUD's
    体力 / 元気 / score disagree with the mirror's prediction, and every 8 turns when all three scalars match
    and stage rules have no `partial` gaps (else every 4 turns)."""
    if turn in ev_turns:
        return "stage event"
    if misplay:
        return "misplay"
    hp_ok = plausible_hp(hud.get("hp"), s)
    if hp_ok and hud["hp"] != s.stamina:
        return f"体力 {hud['hp']} vs mirror {s.stamina}"
    genki_ok = plausible_genki(hud.get("genki"), s)
    if hud.get("genki_conflict") or (hud.get("genki_verified") and not genki_ok):
        return "元気 unresolved"
    if genki_ok and hud["genki"] != s.genki:
        return f"元気 {hud['genki']} vs mirror {s.genki}"
    score = hud.get("score")
    if score is not None and s.score and abs(score - s.score) > max(50, 0.02 * s.score):
        return f"score {score} vs mirror {round(s.score)}"
    scalars_verified = hp_ok and genki_ok and score is not None
    if turn - 1 in ev_turns and (partial or not scalars_verified):
        return "stage event"
    interval = 8 if (scalars_verified and not partial) else 4
    if turn - last >= interval:
        return "periodic check"
    return ""


async def _same_turn_status(r, hud, expected):
    """A newly confirmed shield drop or inconclusive retry also needs a check mid-turn."""
    value = hud.get("genki")
    if hud.get("genki_conflict") or (value is not None and value < expected) or (
            hud.get("genki_verified") and value != expected):
        return True, await read_statuses(r)
    return False, None


async def read_statuses(r: Run) -> dict[str, dict] | None:
    """The status list; None when it does not open (no statuses yet)."""
    with clock(r).phase("statuses"):
        return await _read_statuses(r)


def status_overlay_close(v, frame):
    if v.dialog or v.find("SKIP") or v.find("決定") or v.find("キャンセル"):
        return None
    at = find_round_x(frame)
    if not at:
        return None
    # Recognition alternates between × button, text X and no label.
    # Use the unique white disc with both diagonals, independent of OCR.
    x, y = at
    h, w = frame.shape[:2]
    close = El("button", (x/w, y/h, 0, 0), "×")
    text = [norm_status_text(e.text) for e in v.elements if e.centre[1] < close.centre[1]]
    if (not any("スコア上昇量" in t or "パラメータ上昇量" in t for t in text)
            or not any(t.startswith(("好調", "集中", "やる気", "絶好調", "好印象")) for t in text)):
        return None
    return close


async def corroborate_statuses(r, frame, found):
    """Check popup readings against the visible diamond counters on the pre-popup HUD."""
    if not found:
        return
    candidates = [
        (name, data, traces.duration_line(norm(data.get("line", ""))))
        for name, data in found.items()
        if name in ("好調", "絶好調", "集中", "やる気", "好印象")
    ]
    if not any(re.fullmatch(r"\d{2,}(?:ターン)?", text) for _, _, text in candidates):
        return
    dial = battle_targets.dial(frame)
    if not dial:
        return
    x, y, size = dial
    # Read each caption separately. OCR misses the small outlined digits
    # when the entire column is passed as a single image.
    regions = {str(i): (max(0, x-round(.05*size)), round(y+(1.72+i*.62)*size),
                        round(1.12*size), round(.35*size), 3) for i in range(8)}
    labels = await ocr_regions(r, frame, regions)
    icons = Counter(traces.duration_line("".join(norm(e["text"]) for e in row)) for row in labels.values())
    rows = Counter(traces.duration_line(norm(d["line"])) for d in found.values())
    for name, data, text in candidates:
        if re.fullmatch(r"\d{2,}(?:ターン)?", text) and icons[text] == rows[text] == 1:
            data["corroborated"] = True


async def _read_statuses(r: Run) -> dict[str, dict] | None:
    from gk.agent.lesson_hud import lesson_boxes

    frame = button = None
    for attempt in range(3):
        frame = await r.frame()
        button = battle_targets.status(frame)
        if button is not None:
            break
        if lesson_boxes(frame) or battle_targets.dial(frame) is not None or attempt == 2:
            return None
        await nap(r, 0.2)
    if button is None:  # no visible status to inspect
        return None
    await r.poke(*button)
    close = await _wait_round_x(r, shown=True, limit=2.5)
    if close is None:
        return None
    scroll_at = (close[0], round(.62 * close[1]))
    # Tapping a lower status diamond (or catching a recycled ScrollRect before reset)
    # opens the list scrolled past top entries like 好調/集中; reset to top before scanning.
    is_adb = _is_adb(r)
    if hasattr(r, "wheel"):
        f_before = await r.frame() if (is_adb and hasattr(r, "frame")) else None
        await r.wheel(*scroll_at, -30)
        if is_adb and hasattr(r, "frame"):
            await _wait_scroll_frame(r, f_before, notches=-30, scroll_wait=0.85, expect_change=False)
        else:
            await nap(r, 0.25)
    # scroll to the list's foot: on stage 19 (T19–20, ~7 statuses) a fixed 2 scrolls never read 絶好調 or
    # 消費体力減少, which the score shows were on, and the mirror was synced to 0 of each.
    # Start at the overlapping 6-notch cadence on desktop too (matching Wave 75B's `read_piles` fix)
    # so scroll gaps no longer trigger full `-30` rewinds + second passes.
    notches = 6
    crop_kw = _popup_crop_kwargs(_status_popup_crop(frame, close))
    pages = await read_popup_texts(r, 6, scroll_at, notches=notches, to_end=True, **crop_kw)
    if not is_adb and _pages_have_scroll_gap(pages):
        if hasattr(r, "wheel"):
            await r.wheel(*scroll_at, -30)
            await nap(r, 0.25)
        pages = await read_popup_texts(r, 6, scroll_at, notches=6, to_end=True, **crop_kw)
    await close_popup(r)
    found = parse_statuses(pages)
    await corroborate_statuses(r, frame, found)
    for k in [k for k in found if k.startswith("?")]:
        await r.step(f"unknown status 「{k[1:]}」: {found[k].get('line', '')}", "warn")
    return found


def sequence_heads(heads: list[tuple[float, int | None]]) -> list[tuple[float, int]]:
    """The 「kターン後」 headers of one schedule page, top to bottom, with k fixed where OCR lost or misread it.
    Every later turn has a row, so a page's rows count up by one: each k is the row's index plus the offset most
    of the read numbers agree on (a lone 「1」 is often dropped, and a 2 can read as 1)."""
    from collections import Counter

    offsets = Counter(k - i for i, (_, k) in enumerate(heads) if k is not None)
    if not offsets:
        return []
    top = offsets.most_common()
    if len(top) > 1 and top[0][1] == top[1][1]:  # a tie: keep the reads, fill gaps from the first offset
        off = next(k - i for i, (_, k) in enumerate(heads) if k is not None)
    else:
        off = top[0][0]
    return [(y, i + off) for i, (y, _) in enumerate(heads) if i + off >= 1]


def parse_schedule(pages: list[list[dict]]) -> dict:
    """{"current": turn number now, "pass_rank": N, "pct": {vo, da, vi}, "later": {k: type}, "events": {k: text}}
    from the turn schedule popup, k being 「kターン後」."""
    out: dict = {"current": None, "pass_rank": None, "pct": {}, "later": {}, "events": {}}
    pct_cands: list[tuple[float, float, dict[str, int]]] = []
    for els in pages:
        rows = sorted(els, key=lambda e: e["box"][1])
        raw_pcts = []
        for e in rows:
            if 150 < e["box"][1] < 225:
                nt = norm(e["text"])
                nlen = max(len(nt), 1)
                for m in re.finditer(r"(\d{2,5})\s*%", nt):
                    # Interpolate the match's x center inside `e["box"]` so a full-width merged OCR box
                    # (e.g. `用 1245%` at x=42, w=458) sorts by the number's position, not the box left edge.
                    cx = e["box"][0] + e["box"][2] * ((m.start() + m.end()) / (2.0 * nlen))
                    raw_pcts.append((e["box"][2], cx, int(m.group(1))))
        if len(raw_pcts) == 3:
            ordered = [p for _, _, p in sorted(raw_pcts, key=lambda item: item[1])]
            pct_cands.append((
                max(w for w, _, _ in raw_pcts),
                sum(w for w, _, _ in raw_pcts),
                dict(zip(("vo", "da", "vi"), ordered)),
            ))
        for e in rows:
            t = norm(e["text"])
            if m := re.search(r"現在\s*(\d+)\s*[タ夕](?:.{0,2}目|[ー\-一]?ン)", t):
                out["current"] = int(m.group(1))
            if m := re.search(r"(\d+)\s*位以上で(?:合格|.*突破)", t):
                out["pass_rank"] = int(m.group(1))
        heads = sequence_heads([(e["box"][1], int(m.group(1)) if m.group(1) else None) for e in rows
                                for m in [re.match(r"(\d*)\s*[タ夕].{0,2}後", norm(e["text"]))] if m and e["box"][0] < 120])
        for i, (y, k) in enumerate(heads):
            typ = next((TYPES[n] for e in rows if abs(e["box"][1] - y) < 25 and e["box"][0] > 140
                        for n in TYPES if n in norm(e["text"]).replace("ピ", "ビ").replace("ヒ", "ビ")), None)
            if typ is None:
                typ = next((TYPES[n] for e in rows if abs(e["box"][1] - y) < 25 and e["box"][0] > 140
                            for n in TYPES if SequenceMatcher(None, norm(e["text"]), n).ratio() > 0.6), None)
            if typ:
                out["later"][k] = typ
            nxt = heads[i + 1][0] if i + 1 < len(heads) else y + 160
            body = sorted((e for e in rows if y + 25 < e["box"][1] < nxt - 10 and e["box"][0] > 100),
                          key=lambda e: (round(e["box"][1] / 16), e["box"][0]))
            text = event_text("".join(norm(e["text"]) for e in body))
            # a row at a page's foot is cut off; the next page shows it whole, so keep the longest reading
            if _legible(text) >= max(4, _legible(out["events"].get(k, "")) + 1):
                out["events"][k] = text
    if pct_cands:
        out["pct"] = min(pct_cands, key=lambda item: (item[0], item[1]))[2]
    for k in sorted(out["events"]):  # the same event at k and k+1 (or a cut-off copy of it): the row above took
        nxt = out["events"].get(k + 1)  # it while its own header went unseen; compared as normalised text
        a, b = (re.sub(r"[^ぁ-んァ-ヶ一-龯\d]", "", normalise(x or "")) for x in (out["events"][k], nxt))
        if nxt and (a == b or (len(a) >= 6 and b.startswith(a))):
            del out["events"][k]
    return out


def _legible(text: str) -> int:
    """How much real event text `text` holds: Japanese characters plus digits (so short real events like
    「元気1.5倍」 or 「集中2倍」 or 「元気+15」 pass the ≥ 4 floor), provided at least 2 Japanese chars appear."""
    return len(re.findall(r"[ぁ-んァ-ヶ一-龯\d]", text)) if len(re.findall(r"[ぁ-んァ-ヶ一-龯]", text)) >= 2 else 0


def event_text(text: str) -> str:
    """A schedule event's text without the turn-type word its icon reads as (「ボーカルボーカル集中が…」,
    「ビジアル集中が…」); a real 「ビジュアルターンなら」 keeps it."""
    return re.sub(r"^(?:ボーカル|ダンス|ビジュ?ア?ル)+(?!ターン)", "", text)


async def read_schedule(r: Run, turns_left: int) -> dict:
    from gk.agent.actions import Failed

    for _ in range(5):
        frame = await r.frame()
        dial = battle_targets.dial(frame)
        if dial and battle_targets.hand_and_skip(frame) and not battle_targets.tooltip(frame):
            break
        await nap(r, .16)
    else:
        raise Failed("could not locate the turn schedule dial")
    await r.poke(*dial[:2])
    # 0.9 s was too short on the loaded DMM / x11 box (2026-12-12): the popup was open a moment later
    close = await _wait_round_x(r, shown=True, limit=3.0)
    if close is None:
        raise Failed("the turn schedule did not open")
    pages = await read_popup_texts(r, max(1, (turns_left + 2) // 2), (close[0], round(.58 * close[1])), notches=5)
    await close_popup(r)
    try:  # the raw read, to debug numbering (which 「Nターン後」 a row got)
        (r.service.cfg.logs / "road-schedule.json").write_text(json.dumps(pages, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        pass
    return schedule_from_pages(pages)


def schedule_from_pages(pages):
    schedule = parse_schedule(pages)
    schedule["heading"] = " ".join(norm(e["text"]) for page in pages for e in page
                                   if "試験" in e["text"] and "突破" in e["text"])
    return schedule


JUNK = re.compile(r"[→←↓↑口吕囗]")


def clean(text: str) -> str:
    """Effect text without what the icons read as: arrows, boxes, a digit stuck after ・ or 、."""
    t = re.sub(r"([・、])\d(?=[ァ-ヶ一-龯ぁ-ん])", r"\1", JUNK.sub("", text))
    t = re.sub(r"[MA]+\)?(?=メンタル|アクティブ)", "", t)  # the M / A card-type badges
    return t


def loose_name(t: str) -> bool:
    """Shaped like an entry's name rather than effect text: no clause commas or numbers outside brackets."""
    bare = re.sub(r"[(（].*?[)）]", "", t)
    return (len(bare) >= 3 and "、" not in t and not re.search(r"\d", bare) and not t.endswith(("に", "の", "が"))
            and not re.search(r"を.*に(生成|移動)$|(生成|移動|上昇|回復|増加|減少|無効|発動|獲得)$", bare))


_EFFECT_LINE_NAME_RE = re.compile(
    r"^(?:パラメータ|元気|集中|好調|絶好調|好印象|やる気|体力|消費体力|スキルカード使用数追加|全力値)[+＋\-−]\d+"
)


def is_effect_line_name(text: str) -> bool:
    """Whether `text` is a card effect line (e.g. `パラメータ+13`, `パラメータ+6`) rather than a card title.
    Guards `page_entries` against corrupted P図鑑 entries like `パラメータ+13` matching card effect lines in
    the 所持スキルカード list (which share the same x=130..165 column as card titles)."""
    return bool(_EFFECT_LINE_NAME_RE.match(name_key(text)))


def _split_wide_entry(t: str, names: list[str], loose: bool) -> tuple[str, str] | None:
    """Recover `(name, body)` when OCR/element grouping merged a list row at x < 100 into one wide string."""
    stripped = re.sub(r"^[日口吕囗]+\s*", "", t).strip()
    if not stripped or stripped.startswith("+") or is_effect_line_name(stripped):
        return None
    nk_full = name_key(stripped)
    if names and nk_full:
        keys = _catalogue_keys(tuple(names))
        # A matching title must be a prefix. Walk longest first, retaining
        # the catalogue's first match for normalized aliases.
        for size in range(len(nk_full), 1, -1):
            ck = nk_full[:size]
            if (cand := keys.get(ck)) and not is_effect_line_name(cand):
                matched = 0
                end_pos = 0
                for idx, ch in enumerate(stripped):
                    if name_key(ch):
                        matched += 1
                    if matched >= len(ck):
                        end_pos = idx + 1
                        break
                return (cand, stripped[end_pos:].strip())
        for parts in (1, 2):
            toks = stripped.split(None, parts)
            if len(toks) >= 2:
                cand_txt = " ".join(toks[:parts])
                n, _ = best_name(cand_txt, names, 0.8)
                if n and not is_effect_line_name(n) and len(cand_txt) >= max(2, len(name_key(n)) - 2):
                    return (n, toks[parts] if len(toks) > parts else "")
    if loose:
        toks = stripped.split(None, 1)
        if len(toks) == 2 and loose_name(toks[0]) and not is_effect_line_name(toks[0]):
            return (toks[0], toks[1])
    return None


def page_entries(els: list[dict], names: list[str], loose: bool = False, bottom: int = 705) -> list[tuple]:
    """One page of a 所持スキルカード / 所持Pアイテム list, in reading order: ("pile", name, count) for a
    section header, ("entry", name, text, complete) for an entry (its text joined; complete when the next
    entry or header follows on the same page, so none of it is cut off below)."""
    rows = sorted(els, key=lambda e: (round(e["box"][1] / 14), e["box"][0]))
    out: list = []
    for e in rows:
        t = norm(e["text"])
        x, y, w = e["box"][0], e["box"][1], e["box"][2]
        if y > bottom:  # the list ends above the view toggle and the tabs
            continue
        if m := re.match(r"\+?(手札|山札|捨札|除外)\((\d+)\)", t.replace("（", "(").replace("）", ")")):
            out.append(["pile", m.group(1), int(m.group(2))])
            continue
        if 100 <= x <= 185 and not is_effect_line_name(t):
            n, _ = best_name(t, names, 0.8)
            if n and not is_effect_line_name(n) and len(t) >= max(2, len(name_key(n)) - 2):
                out.append(["entry", n, "", False])
                continue
            if loose and loose_name(t) and not (out and out[-1][0] == "entry" and not out[-1][2]):
                out.append(["entry", t, "", False])
                continue
        elif x < 100 and w >= 180:
            if wide := _split_wide_entry(t, names, loose):
                out.append(["entry", wide[0], clean(wide[1]), False])
                continue
        if out and out[-1][0] == "entry" and x >= 100:
            out[-1][2] += clean(t)
    for i, o in enumerate(out):
        if o[0] == "entry":
            o[3] = i + 1 < len(out)
    return [tuple(o) for o in out]


def join_pages(pages: list[list[tuple]]) -> list[tuple]:  # noqa: C901
    """Consecutive pages joined where their sequences of headers and names overlap most; an entry seen
    whole on any page keeps that page's text."""
    key = lambda o: (o[0], o[1])
    joined: list = []
    for seq in pages:
        best = 0
        for k in range(min(len(joined), len(seq)), 0, -1):
            if [key(o) for o in joined[-k:]] == [key(o) for o in seq[:k]]:
                best = k
                break
        for j in range(best):  # the overlap: keep the complete reading
            a, b = joined[len(joined) - best + j], seq[j]
            if a[0] == "entry" and not a[3] and b[3]:
                joined[len(joined) - best + j] = b
        joined += seq[best:]
    return joined


def _canonical_pile_entries(entries: list[tuple]) -> list[tuple]:
    """Map rule-DB OCR aliases (`届いて!+` → `届いて！+`) to canonical card names in pile reads."""
    return [
        (o[0], resolve.rules_canonical("card", o[1]) or o[1], *o[2:])
        if o[0] == "entry" else o
        for o in entries
    ]


def parse_piles(pages: list[list[dict]], names: list[str]) -> dict:
    piles: dict = {"手札": [], "山札": [], "捨札": [], "除外": [], "counts": {}, "texts": {}}
    texts = {z: [] for z in pile_scan.ZONES}
    cur = None
    for o in join_pages([_canonical_pile_entries(page_entries(p, names)) for p in pages]):
        if o[0] == "pile":
            cur = o[1]
            piles["counts"][cur] = o[2]
        elif cur:
            piles[cur].append(o[1])
            texts[cur].append(o[2])
            if o[3] or o[1] not in piles["texts"]:
                piles["texts"][o[1]] = o[2]
    for p, n in piles["counts"].items():  # overlapping pages read twice: drop repeats beyond the header count
        lst = piles[p]
        while len(lst) > n:
            dup = next((i for i in range(len(lst) - 1, -1, -1) if lst.count(lst[i]) > 1), None)
            if dup is None:
                break
            lst.pop(dup)
            texts[p].pop(dup)
        # A pile past its header count drops, from the end, cards another pile already holds: the pile above's
        # tail read again under this header (除外 0 taking 山札's last three on the page where both show).
        others = [c for q in ("手札", "山札", "捨札", "除外") if q != p for c in piles[q]]
        while len(lst) > n and (i := next((i for i in range(len(lst) - 1, -1, -1)
                                            if others.count(lst[i]) >= lst.count(lst[i])), None)) is not None:
            lst.pop(i)
            texts[p].pop(i)
        # Overlapping scroll pages can drop `+` on one read of an upgraded card (e.g. `X+` then `X`),
        # leaving excess un-upgraded duplicate(s) whose `X+` is already in this pile.
        if len(lst) > n:
            dropped_plus = [i for i, c in enumerate(lst) if not c.endswith("+") and f"{c}+" in lst]
            if len(dropped_plus) == len(lst) - n:
                for i in reversed(dropped_plus):
                    lst.pop(i)
                    texts[p].pop(i)
    piles["copy_texts"] = [t for z in pile_scan.ZONES for t in texts[z]]
    return piles


def complete_items(items: dict[str, str], master_items: Path) -> list[tuple[str, str]]:
    """Items whose text the screen cut off (it no longer compiles in full) take the master data's text for the
    same name when that text starts with what was read and every master entry of that name agrees. Changes
    `items` in place; returns (name, new text) for each. Without data/master nothing changes."""
    from gk.exam.compiler import compile_text

    try:
        table = json.loads(master_items.read_text())
    except (OSError, ValueError):
        return []
    rows = table if isinstance(table, list) else list(table.values())
    key = lambda t: re.sub(r"[()（）、,・\s]", "", norm(t).replace("試験・ステージ", "レッスン").replace("体カ", "体力"))
    out = []
    for name, text in items.items():
        if compile_text(text)[2] == "ok":
            continue
        texts = {"".join(e["lines"]) for e in rows if key(e.get("name", "")) == key(name)}
        full = {t for t in texts if key(t).startswith(key(text)) and len(key(t)) > len(key(text))}
        if len(full) == 1:
            new = full.pop().replace("レッスン", "試験・ステージ")
            items[name] = new
            out.append((name, new))
    return out


def _lookup_item_text(name: str, master_items: Path | None, zukan_items: list[dict] | None = None) -> str | None:
    """Resolve a P-item's full effect text from `master/items.json` (preferred) or `zukan['kinds']['item']`."""
    want_key = name_key(name)
    if not want_key:
        return None
    if master_items is not None:
        try:
            table = json.loads(master_items.read_text())
        except (OSError, ValueError):
            table = None
        if table is not None:
            rows = table if isinstance(table, list) else list(table.values())
            exact = ["".join(e.get("lines") or ()) for e in rows if norm(e.get("name", "")) == norm(name)]
            matches = exact or ["".join(e.get("lines") or ()) for e in rows if name_key(e.get("name", "")) == want_key]
            for txt in matches:
                if txt.strip():
                    return txt.replace("レッスン", "試験・ステージ")
    if zukan_items:
        exact = ["".join(e.get("effects") or ()) for e in zukan_items if norm(e.get("name", "")) == norm(name)]
        matches = exact or ["".join(e.get("effects") or ()) for e in zukan_items if name_key(e.get("name", "")) == want_key]
        for txt in matches:
            if txt.strip():
                return txt.replace("レッスン", "試験・ステージ")
    return None


def _collect_item_candidates(raw) -> list[tuple[str, str]]:
    """Normalize a list/dict of item specs into `[(name, text_or_empty), ...]`."""
    out: list[tuple[str, str]] = []
    if not raw:
        return out
    if isinstance(raw, dict):
        for k, v in raw.items():
            name = norm(str(k or "")).strip()
            if name:
                out.append((name, norm(str(v or "")).strip()))
    elif isinstance(raw, (list, tuple, set)):
        for entry in raw:
            if isinstance(entry, str):
                name = norm(entry).strip()
                if name:
                    out.append((name, ""))
            elif isinstance(entry, dict):
                name = norm(str(entry.get("name") or "")).strip()
                if not name:
                    continue
                txt = entry.get("text")
                if not txt and entry.get("lines"):
                    txt = "".join(str(x) for x in entry["lines"])
                elif not txt and entry.get("effects"):
                    txt = "".join(str(x) for x in entry["effects"])
                out.append((name, norm(str(txt or "")).strip()))
    return out


def merge_spec_items(
    items: dict[str, str],
    *,
    battle_spec: dict | None = None,
    passed_items: list | dict | None = None,
    idol: str | None = None,
    data_dir: Path | None = None,
    zukan_items: list[dict] | None = None,
) -> list[tuple[str, str]]:
    """Merge battle-active P-items known from `passed_items`, `battle_spec`, or the idol's master signature
    item into `items` (in place) when `read_piles` missed them on the `Pアイテム` tab.

    Non-battle produce-map items (e.g. 相談/営業/レッスン終了時 items whose compiled rules are all `unknown`)
    are skipped so they never pollute battle simulation or emit spurious `未対応` warnings.
    Returns `[(name, text), ...]` for each newly merged item.
    """
    from gk.exam.compiler import compile_text

    candidates: list[tuple[str, str, bool]] = []
    for name, txt in _collect_item_candidates(passed_items):
        candidates.append((name, txt, False))
    if isinstance(battle_spec, dict):
        for name, txt in _collect_item_candidates(battle_spec.get("items")):
            candidates.append((name, txt, False))
        for key in ("signature_item", "signature_item_upgraded_name", "signature_item_name"):
            val = battle_spec.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append((norm(val).strip(), "", False))
            elif isinstance(val, dict):
                for name, txt in _collect_item_candidates([val]):
                    candidates.append((name, txt, False))

    explicit_bases = {name_key(n).rstrip("+") for n, _, _ in candidates}
    if battle_spec is not None and idol and data_dir is not None:
        legend_path = data_dir / "master" / "produce_hajime_legend.json"
        if legend_path.is_file():
            try:
                from gk.exam import produce_master

                legend = produce_master.load_hajime_legend(legend_path)
                info = produce_master.idol_plan(idol, data=legend) if legend else None
                if info and info.signature_item_name:
                    sig_base = name_key(info.signature_item_name).rstrip("+")
                    if sig_base and sig_base not in explicit_bases:
                        candidates.append((info.signature_item_name, "", True))
            except Exception:  # noqa: BLE001 - best-effort fallback when produce master is unavailable
                pass

    master_items = (data_dir / "master" / "items.json") if data_dir is not None else None
    spec_plan = battle_plan(battle_spec)
    is_produce = battle_spec is not None
    merged: list[tuple[str, str]] = []
    for name, txt, _is_fallback in candidates:
        k = name_key(name)
        if not k:
            continue
        if is_produce and not resolve.is_produce_legal_item(name, plan=spec_plan):
            continue
        existing_by_key = {name_key(ek): ek for ek in items}
        base = k.rstrip("+")
        # Never duplicate an item family (base vs `+`) already read with non-empty text from screen.
        if any(ek.rstrip("+") == base and norm(items[orig]).strip() for ek, orig in existing_by_key.items()):
            continue
        full_text = txt or _lookup_item_text(name, master_items, zukan_items)
        if not full_text:
            continue
        rules, _, _ = compile_text(full_text)
        if not rules or not any(rule.get("do") != "unknown" for rule in rules):
            continue
        # If the screen read the title with clipped/empty text, fill it in place under the existing key.
        target_name = existing_by_key.get(k, name)
        items[target_name] = full_text
        merged.append((target_name, full_text))
    return merged


def deck_with_spec_fallback(read: list[str], battle_spec: dict | None) -> tuple[list[str], str | None]:
    """The deck the mirror plays from: the piles read, or the produce run's own deck (`battle_spec["deck"]`)
    when the read has fewer cards than that.

    On Android the produce battles' pile read came back empty or nearly so (2026-12-11: the midterm's stage
    file has `deck: []`, a lesson read 1 card of 22), so the search ran on a deck that was not there. The run
    keeps its deck from card picks, so it is the better guess whenever the read is short.
    """
    spec_deck = [str(c) for c in ((battle_spec or {}).get("deck") or []) if c]
    if not spec_deck or len(read) >= len(spec_deck):
        return read, None
    return spec_deck, (f"deck read {len(read)} cards, the produce run has {len(spec_deck)}: "
                       f"playing from the run's deck ({', '.join(spec_deck)})")


def battle_plan(battle_spec: dict | None) -> str | None:
    """The plan that narrows P item resolution: the produce battle spec's (`plan`). アイドルへの道 battles pass
    none: an idol named by character only does not pin the plan, and a wrong plan filter would snap to a
    wrong item."""
    plan = battle_spec.get("plan") if isinstance(battle_spec, dict) else None
    return str(plan) if plan else None


def _filter_produce_items(items: Mapping[str, str], *, plan: str | None = None) -> tuple[dict[str, str], list[str]]:
    """Non-mutating wrapper around `drop_non_produce_items` returning `(kept, dropped_names)`."""
    kept = dict(items)
    dropped = drop_non_produce_items(kept, plan=plan)
    return kept, list(dropped)


def split_map_items(items: dict[str, str]) -> dict[str, str]:
    """Move P items whose effect only fires on the produce map (強化時, 選択時, プロデュース中N回, …;
    `resolve.is_map_only`) out of `items` (in place) and return them: they have no battle rule, so in the
    battle list they would only show as 未対応. The produce state keeps them."""
    moved = {k: v for k, v in items.items() if resolve.is_map_only(v)}
    for k in moved:
        del items[k]
    return moved


def drop_non_produce_items(items: dict[str, str], *, plan: str | None = None) -> dict[str, str]:
    """Remove Idol Road tower and Contest stage-only P-items (e.g. `初星オブジェ（銀）`, `初星バッチ（*）`)
    that masterdata (`resolve.is_produce_legal_item`) marks as non-produce. Mutates `items` in place and
    returns the removed entries so callers can log them."""
    dropped = {k: v for k, v in items.items() if not resolve.is_produce_legal_item(k, plan=plan)}
    for k in dropped:
        del items[k]
    return dropped


def parse_items(pages: list[list[dict]], names: list[str]) -> dict[str, str]:
    # Challenge's cap summary looks like an unknown item name. Exclude the header before loose
    # name matching so it cannot collect the next row's text or trigger a low-confidence rescan.
    rows = [[e for e in page if not re.fullmatch(r"通常・?SPレッスン上限(?:合計(?:\+?\d+)?)?", norm(e["text"]))]
            for page in pages]
    out = {o[1]: clean(o[2]) for o in join_pages([page_entries(p, names, loose=True, bottom=720) for p in rows])
           if o[0] == "entry"}
    # An item's last line 「(試験・ステージ内N回)」 can be read as the first line of the next item; leaving it there
    # makes the item fire without its limit (夢へのライフログ+: every turn end instead of once)
    keys = list(out)
    for prev, k in zip(keys, keys[1:]):
        if m := re.match(r"\((?:試験・ステージ|レッスン)内\d+回\)", out[k]):
            out[prev] += m.group(0)
            out[k] = out[k][m.end():]
    return out


def customised(entry: dict, battle_text: str, cards: list[dict] = (), master: dict | None = None) -> dict | None:
    """The customisation (gk.exam.customs record) a card's in-battle text shows against its P図鑑 entry, or None.
    Numbers and clauses both count (持続効果+ adds 「・好印象+1」 to 輝くキミへ+'s trigger). `cards` are the P図鑑
    entries: the same card at its other upgrade state (or spelt with 一) reading exactly is no customisation but a
    misnamed card. `master` is customs.master_customs(): with it the text is matched against every pick of the
    card's options and the record carries master text."""
    from gk.exam import customs

    name = entry.get("name") or ""
    f = customs.fold(name).rstrip("+")
    plain = [list(c.get("effects") or []) for c in cards
             if c is not entry and customs.fold(c.get("name") or "").rstrip("+") == f]
    m = (master or {}).get(customs.fold(name))
    return customs.detect(name, list(entry.get("effects") or []), battle_text, m, plain)


def record_customs(r: Run, found: dict[str, dict], deck: list[str]) -> list[str]:
    """The customisations read in this battle into the idol's memory catalogue, per memory and card
    (customs.record_in_catalogue), when road-clear formed the set (r.road_memset)."""
    from gk.exam import customs
    from gk.exam.memsets import parse_set_key

    info = getattr(r, "road_memset", None)
    if not found or not info or not info.get("key"):
        return []
    path = r.service.cfg.data / "road" / "memories" / f"{norm(r.args.get('idol') or '')}.json"
    try:
        cat = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    # only master-rendered records: a battle-text-only one may be an OCR slip (no customs.json to check it)
    found = {n: rec for n, rec in found.items() if rec.get("source") == "master"}
    if not found:
        return []
    notes = customs.record_in_catalogue(cat, list(parse_set_key(info["key"]).members()), found, time.time())
    if any(" recorded on " in n for n in notes):
        path.write_text(json.dumps(cat, ensure_ascii=False, indent=1))
    return notes


async def read_customs(r: Run, piles: dict, deck: list[str], zukan: dict, log: bool = True) -> dict[str, dict]:
    """{card: customisation record} for each deck card whose in-battle text shows one (customised), with a
    「customised: <card>: <lines>」 step (the lines, for tools/exam/customs_from_log.py) and a 「customisation」
    step per card saying what changed and where the record came from."""
    from gk.exam import customs, rulelang

    master = customs.master_customs(r.service.cfg.data)
    zukan_cards = list((zukan or {}).get("kinds", {}).get("card") or ())
    by_name = {e["name"]: e for e in zukan_cards if e.get("name")}
    by_folded = {customs.fold(e["name"]): e for e in zukan_cards if e.get("name")}
    db: dict | None = None
    out, lines = {}, []
    for n in sorted(set(deck)):
        entry = by_name.get(n)
        cards = zukan_cards
        if entry is None:
            folded = customs.fold(n)
            m = master.get(folded)
            if db is None:
                try:
                    db = rulelang.card_db()
                except Exception:
                    db = {}
            db_row = db.get(n)
            if m and m.get("lines"):
                entry = {"name": n, "effects": list(m["lines"])}
            elif db_row and db_row.get("source_text"):
                entry = {"name": n, "effects": list(db_row["source_text"])}
            elif folded in by_folded:
                entry = {"name": n, "effects": list(by_folded[folded].get("effects") or ())}
            else:
                continue
            sibling = n[:-1] if n.endswith("+") else f"{n}+"
            sib_row = db.get(sibling)
            if sib_row and sib_row.get("source_text") and sibling not in by_name:
                cards = [*zukan_cards, {"name": sibling, "effects": list(sib_row["source_text"])}]
        text = piles["texts"].get(n, "")
        rec = customised(entry, text, cards, master)
        if rec and master.get(customs.fold(n)) and rec["source"] != "master":
            # the card has master options and none renders this text: an OCR slip, not a customisation
            if log:
                await r.step(f"customisation {n}: no master pick renders 「{text}」, not used", "warn")
            continue
        if rec:
            out[n] = rec
            lines.append(f"{n}: {' / '.join(customs.lines_of(rec, list(entry.get('effects') or []))[0])}")
            if log:
                src = rec["source"] + (f" ({' | '.join(rec['picks'])})" if rec.get("picks") else "")
                await r.step(f"customisation {n}: {customs.describe(rec)} [{src}]",
                             "warn" if rec.get("unresolved") else "info")
    if lines and log:
        await r.step("customised: " + "; ".join(lines))
    return out


async def _scroll_piles_top(r: Run, at: tuple[int, int]) -> None:
    """Scroll the 所持スキルカード list back to the top and wait for completion (ADB-safe)."""
    f_before = await r.frame() if (_is_adb(r) and hasattr(r, "frame")) else None
    await r.wheel(*at, -60)
    if _is_adb(r) and hasattr(r, "frame"):
        await _wait_scroll_frame(r, f_before, notches=-60, scroll_wait=1.45, expect_change=False)
    else:
        await nap(r, 1.45 if _is_adb(r) else 0.25)


def _find_popup_tab(v: View, label: str):
    """Prefer the lowest matching button. A 所持 header can also be detected as a button."""
    return max((e for e in v.all("button") if norm(e.text).startswith(label)),
               key=lambda e: e.centre[1], default=None)


def _item_tab_count(v: View) -> int | None:
    """Extract N from an on-screen `Pアイテム(N)` tab badge when present and unambiguous."""
    values = set()
    for e in v.elements:
        m = re.fullmatch(r"Pアイテム\((\d+)\)", norm(e.text))
        if m:
            values.add(int(m[1]))
    return values.pop() if len(values) == 1 else None


def _in_piles_grid_mode(v: View) -> bool:
    if icon := pile_scan.view_icon(v):
        return icon.text == "view-grid"
    if v.find("スキルカードが選択されていません"):
        return True
    # The grid has multiple card tiles across a row. A list has one thumbnail per row.
    tiles = v.all("tile")
    return any(sum(abs(other.centre[1] - tile.centre[1]) < tile.box[3] / 2 for other in tiles) >= 3
               for tile in tiles)


def _confirmed_pile_list(view: View, after: float, count: int | None) -> bool:
    """Require a newer read of the same inventory. Old helpers may only provide list rows."""
    if (view.ts <= after or view.dialog or (count and pile_scan.tab_count(view) != count)
            or not pile_scan.card_inventory_titles(view)):
        return False
    if icon := pile_scan.view_icon(view):
        return icon.text == "view-list"
    if _in_piles_grid_mode(view):
        return False
    # A blank panel while the toggle animates is not proof that the list arrived.
    return any(re.fullmatch(r"[+＋]?(?:手札|山札|捨札|除外)\(\d+\)", norm(e.text)) for e in view.elements)


async def _produce_inventory_list(r: Run, initial: View | None = None) -> tuple[View, int, tuple[int, int]]:
    """Resolve an already opened card tab by observation. Switch modes at most once."""
    from gk.agent.actions import Failed

    stage = "entry"
    expected = None
    after = float(getattr(r,"tapped_at",-1.))
    seen = []

    def ready(view):
        nonlocal expected
        if view.ts <= after:
            return False
        observed = pile_scan.panel_evidence(view)
        seen.append(observed)
        if view.dialog:
            raise Failed("unexpected dialog over card inventory")
        if not pile_scan.card_panel(view):
            return False
        if expected and observed["count"] != expected:
            raise Failed("inventory count changed while checking layout")
        expected = observed["count"]
        if stage == "after_toggle":
            return _confirmed_pile_list(view, after, expected)
        return _in_piles_grid_mode(view) or _confirmed_pile_list(view, after, expected)

    try:
        deadline = time.monotonic() + 20
        for _ in range(5):  # initial observation plus existing bounded grid rechecks
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Failed("inventory layout did not settle")
            v = initial if initial is not None and ready(initial) else await r.scene(
                ready, "verified inventory layout", timeout=remaining)
            initial = None
            if not pile_scan.card_panel(v) or v.ts <= after or pile_scan.tab_count(v) != expected:
                raise Failed("unverified card inventory")
            if not _in_piles_grid_mode(v):
                break
            stage = "grid"
            after = v.ts
            toggle = pile_scan.grid_toggle(await r.frame(), v)
            if toggle is None:
                continue
            stage = "after_toggle"
            await r.poke(*toggle)
            await nap(r, .45)
            v = await r.scene(ready, "confirmed inventory list after grid toggle", timeout=30)
            break
        else:
            raise Failed("inventory grid visible but no list toggle above the P-item tab")
        if not pile_scan.card_panel(v) or not _confirmed_pile_list(v, after, expected):
            raise Failed("inventory list not verified")
        at = pile_scan.scroll_anchor(v, (W, H))
        if not pile_scan.at_hand_header(v):
            stage = "rewind"
            await _scroll_piles_top(r, at)
        return v, expected, at
    except (Failed, OSError, TimeoutError) as exc:
        proof = {"stage": stage, "expected_count": expected, "after": after, "frames": seen[-8:],
                 "reason": str(exc), "trace": getattr(r, "road_trace", None)}
        log.warning("inventory verification failed: %s", json.dumps(proof, ensure_ascii=False))
        try:
            folder = r.service.cfg.data / "road" / "observations"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"inventory-{time.time_ns()}.json").write_text(json.dumps(proof, ensure_ascii=False))
        except (OSError, AttributeError):
            log.warning("could not persist inventory evidence", exc_info=True)
        raise


def _tracked_deck_matches(piles: dict, report: dict, tracked: list[str] | None) -> bool:
    """Whether an unrepeated pile pass already matched the tab count, zone counts, and tracked deck multiset."""
    if not tracked or report.get("tab_count") is None or report.get("stop") == "repeat":
        return False
    got_len = report.get("observed_count") or 0
    if got_len <= 0 or got_len != report["tab_count"] or got_len != len(tracked):
        return False
    counts = report.get("counts") or {}
    observed = report.get("observed") or {}
    if not counts or sum(counts.values()) != got_len or any(counts.get(z, 0) != n for z, n in observed.items()):
        return False
    seen = [n for z in pile_scan.ZONES for n in piles.get(z, ())]
    return Counter(resolve.card_key(n) for n in seen) == Counter(resolve.card_key(n) for n in tracked)


def _exact_zone_pile_read(report: dict) -> bool:
    """Whether a pile scan observed `tab_count` cards with 100% per-zone count parity across all zones."""
    tab_count = report.get("tab_count")
    got_len = report.get("observed_count") or 0
    counts = report.get("counts") or {}
    observed = report.get("observed") or {}
    return (
        isinstance(tab_count, int)
        and tab_count > 0
        and got_len == tab_count
        and len(counts) == len(pile_scan.ZONES)
        and all(z in counts and counts[z] == observed.get(z, -1) for z in pile_scan.ZONES)
        and sum(counts.values()) == tab_count
    )


async def read_piles(r: Run, names: list[str], item_names: list[str], *, plan: str | None = None,
                     lesson_resume=None, expected_deck: list[str] | None = None,
                     skip_items: bool = False,
                     expected_item_count: int | None = None) -> dict:
    """The piles with each card's in-battle text, and the P items (所持Pアイテム tab) with theirs.

    The P items are snapped to masterdata (gk.exam.resolve.snap_items): canonical names carrying the master
    text, description / wrapped-tail rows and second copies dropped. When a row still reads with low
    confidence the tab is read once more and the better read kept; a still-bad read is snapped anyway."""
    from gk.agent.actions import Failed

    frame = await r.frame()
    button = pile_scan.inventory_button(frame)
    if button is None:
        raise Failed("inventory bag and menu not found together")
    await r.poke(*button)
    await nap(r, 0.35)
    if getattr(r, "road_produce", False):
        panel = None
        if lesson_resume:
            hud, spec = lesson_resume
            panel = await r.scene(lambda v: v.dialog or pile_scan.card_panel(v), "lesson inventory", timeout=10)
            cached = cached_lesson_opening(r, hud, spec, grid=panel)
            if cached:
                cfg, close = cached
                await r.tap(close, "close verified current lesson inventory")
                await nap(r, .45)
                fresh = await wait_ready(r, names)
                if not fresh:
                    raise Failed("lesson ended during inventory verification")
                if not same_battle_decision(hud, fresh):
                    # Discard the shortcut. Never carry a pre-panel observation
                    # forward after a changed hand, HP, shield or countdown.
                    return await read_piles(r, names, item_names, plan=plan)
                report = cfg["deck_read"]
                return {**report["zones"], "counts": report["counts"], "deck_read": dict(report),
                        "verified_lesson": cfg, "verified_hud": fresh}
        v, tab_count, at = await _produce_inventory_list(r, panel)
    else:
        v = await r.scene(lambda v: bool(pile_scan.card_inventory_titles(v)),
                          "所持スキルカード", timeout=10)
        tab_count = pile_scan.tab_count(v)
        if tab := _find_popup_tab(v, "スキルカード("):
            await r.tap(tab, "the スキルカード tab")
            await nap(r, 0.35)
            v = await r.scene(timeout=10)
        at = pile_scan.scroll_anchor(v, (W, H))
        await _scroll_piles_top(r, at)
        v = await r.scene(timeout=10)
        tab_count = pile_scan.tab_count(v) or tab_count
        if _in_piles_grid_mode(v):
            toggle = pile_scan.grid_toggle(await r.frame(), v)
            for _ in range(4):
                if toggle is not None:
                    break
                settled = await r.scene(lambda fresh: fresh.ts > v.ts, "settled inventory grid", timeout=8)
                v = settled
                if v.dialog or (icon := pile_scan.view_icon(v)) and icon.text == "view-list":
                    break
                count = pile_scan.tab_count(v)
                if (tab_count and count and tab_count != count):
                    break
                if _in_piles_grid_mode(v) and pile_scan.card_inventory_titles(v) and count:
                    tab_count = count
                    toggle = pile_scan.grid_toggle(await r.frame(), v)
            if toggle is None:
                raise Failed("inventory grid visible but no list toggle above the P-item tab")
            await r.poke(*toggle)
            await nap(r, 0.45)
            after = v.ts
            v = await r.scene(lambda fresh: _confirmed_pile_list(fresh, after, tab_count),
                              "confirmed inventory list after grid toggle", timeout=10)
            if not _confirmed_pile_list(v, after, tab_count):
                raise Failed("inventory grid did not switch to list mode")
            at = pile_scan.scroll_anchor(v, (W, H))
            await _scroll_piles_top(r, at)
    is_adb = _is_adb(r)
    # A large deck (28+ cards, especially with multi-line custom descriptions) can take more
    # than 1 scroll per card at 6–8 notches. Give generous headroom so `to_end=True` reaches
    # the repeated footer (`stop="repeat"`, `complete=True`) instead of hitting `stop="limit"`.
    limit = min(72, max(12, int((tab_count or 24) * 1.5) + len(pile_scan.ZONES) + 4))
    # Use the overlapping, settled retry cadence from the start. At 18 notches
    # a title can leave the list between captures, even with shared effect text.
    page_notches = 6

    def _piles_complete_early(so_far: list[list[dict]]) -> bool:
        if not tab_count:
            return False
        cur = parse_piles(so_far, names)
        rep = pile_scan.evidence(cur, tab_count, len(so_far), False)
        return _exact_zone_pile_read(rep)

    frame_size = (frame.shape[1], frame.shape[0]) if (isinstance(frame, np.ndarray) and frame.ndim == 3) else (W, H)
    card_crop = _inventory_popup_crop(v, frame_size)
    card_crop_kw = _popup_crop_kwargs(card_crop)
    pages: list[list[dict]] = []
    attempts = []
    for retry in (False, True):
        if retry:
            if hasattr(r, "step"):
                await r.step(f"read_piles: read {got_len}/{want} cards; retrying one clean scroll pass", "warn")
            down_notches = max(60, max(0, len(pages) - 1) * page_notches)
            for _ in range((down_notches + 59) // 60):
                await _scroll_piles_top(r, at)
        scroll_wait = (0.85 if retry else None) if is_adb else 0.45
        pages = await read_popup_texts(
            r, limit, at, notches=page_notches, to_end=True, scroll_wait=scroll_wait,
            stop_when=_piles_complete_early if tab_count else None,
            **card_crop_kw,
        )
        piles = parse_piles(pages, names)
        repeated = bool(len(pages) > 1 and pages[-1] and
                        _popup_scroll_texts(pages[-1]) == _popup_scroll_texts(pages[-2]))
        report = pile_scan.evidence(piles, tab_count, len(pages), repeated)
        exact_zones = _exact_zone_pile_read(report)
        if not report["complete"] and exact_zones:
            report["complete"] = True
        if not is_adb and not retry and not exact_zones and _pages_have_scroll_gap(pages):
            report["complete"] = False
            report["scroll_gap"] = True
        attempts.append((piles, report))
        log.info("read_piles: %s", json.dumps(report, ensure_ascii=False))
        got_len = report["observed_count"]
        want = tab_count or sum(piles["counts"].values()) or None
        tracked_deck = expected_deck if expected_deck is not None else getattr(r, "road_tracked_deck", None)
        if report["complete"] or _tracked_deck_matches(piles, report, tracked_deck):
            break
    piles, best = max(attempts, key=lambda pair: pile_scan.quality(pair[1]))
    piles["deck_read"] = dict(best, passes=[entry for _, entry in attempts],
                              zones={z: list(piles[z]) for z in pile_scan.ZONES})
    can_skip_items = False
    if skip_items:
        item_tab_n = _item_tab_count(v)
        if item_tab_n is not None and (expected_item_count is None or item_tab_n != expected_item_count):
            if hasattr(r, "step"):
                await r.step(
                    f"read_piles: Pアイテム({item_tab_n}) badge != expected {expected_item_count}; "
                    "scanning Pアイテム tab",
                    "warn",
                )
        else:
            can_skip_items = True
    if can_skip_items:
        piles["items"] = {}
        piles["items_skipped"] = True
        piles["items_scanned"] = False
    else:
        v = await r.scene(timeout=10)
        if tab := _find_popup_tab(v, "Pアイテム"):
            at = pile_scan.scroll_anchor(v, (W, H))
            item_crop_kw = _popup_crop_kwargs(_inventory_popup_crop(v, frame_size) or card_crop)
            await r.tap(tab, "the Pアイテム tab")
            await nap(r, 0.65 if is_adb else 0.45)
            raw_items = parse_items(
                await read_popup_texts(r, 4, at, notches=6 if is_adb else 8, to_end=True, **item_crop_kw), item_names)
            snapped = resolve.snap_items(raw_items, plan=plan)
            if snapped.low:
                if hasattr(r, "step"):
                    await r.step(f"read_piles: P items read with low confidence ({', '.join(snapped.low)}); "
                                 "reading the tab again", "warn")
                await _scroll_piles_top(r, at)
                again = resolve.snap_items(parse_items(
                    await read_popup_texts(r, 4, at, notches=6 if is_adb else 8, to_end=True, **item_crop_kw), item_names),
                    plan=plan)
                if len(again.low) < len(snapped.low) or (
                        len(again.low) == len(snapped.low) and len(again.items) > len(snapped.items)):
                    snapped = again
                if snapped.low and hasattr(r, "step"):
                    await r.step("read_piles: P items still low confidence, snapped anyway: " + "; ".join(snapped.low), "warn")
            for note in snapped.notes:
                log.info("P item read: %s", note)
            piles["items"] = snapped.items
            piles["item_ids"] = {k: v.get("id") for k, v in snapped.resolutions.items()}
            piles["item_notes"] = list(snapped.notes)
            piles["items_scanned"] = True
        else:
            piles["items"] = {}
            piles["items_scanned"] = False
    close_btn = v.find("閉じる", ("button",)) if v is not None else None
    for attempt in range(5):  # closing can be swallowed while a tab is still animating: check it went
        if attempt == 0 and close_btn is not None:
            b = close_btn
        else:
            v = await r.scene(timeout=10)
            if not (b := v.find("閉じる", ("button",))):
                break
        await r.tap(b, "close 所持スキルカード")
        await nap(r, 0.45)
        if hasattr(r, "frame"):
            f_after = await r.frame()
            if (isinstance(f_after, np.ndarray) and f_after.ndim == 3
                    and _skip_visible(r, f_after) and not find_round_x(f_after)):
                break
    return piles


# ───────────────────────────── the mirror ─────────────────────────────

def trace_state(s) -> dict:
    """What the engine believes, for comparing with the next screen read (data/road/traces)."""
    return {"score": s.score, "stamina": s.stamina, "genki": s.genki, "impression": s.impression,
            "motivation": s.motivation, "focus": s.focus, "good": s.good, "perfect": s.perfect,
            "plays_left": s.plays_left, "tbuff": dict(s.tbuff), "pct": {k: list(v) for k, v in s.pct.items()}}


def stage_history_key(r: Run, battle_spec: dict | None = None, *, is_lesson: bool = False) -> str:
    """Filename key for `data/road/stages/<idol>-<key>.json` and trace names.

    Road stages keep their integer stage number (`1`..`27`). Produce battles key by stage kind
    (`produce-lesson`, `produce-midterm`, `produce-final`, or sanitized `battle_spec["stage_key"]`)
    so Midterm, Final Exam, and Lessons never share `<idol>-x.json` or cross-contaminate rivals.
    """
    road_stage = getattr(r, "road_stage", None)
    if road_stage is not None and battle_spec is None and not is_lesson:
        return str(road_stage)
    if battle_spec:
        explicit = str(battle_spec.get("stage_key") or "").strip()
        if explicit:
            clean_key = re.sub(r"[^a-zA-Z0-9_-]+", "_", explicit).strip("_")
            if clean_key:
                return clean_key if clean_key.startswith("produce-") else f"produce-{clean_key}"
        kind = str(battle_spec.get("kind") or ("lesson" if is_lesson else "exam")).strip().lower()
        clean_kind = re.sub(r"[^a-zA-Z0-9_-]+", "_", kind).strip("_") or "exam"
        return f"produce-{clean_kind}"
    if is_lesson:
        return "produce-lesson"
    return str(road_stage or getattr(r, "road_stage_key", None) or "x")


def trace_name(r: Run) -> str:
    stage = getattr(r, "road_stage", None) or getattr(r, "road_stage_key", None) or "x"
    return f"{norm(r.args.get('idol') or 'unknown')}-{stage}-{int(time.time())}.jsonl"


def _save_trace_config(r: Run, trace_path: Path) -> None:
    """Atomically persist `<trace>.config.json` from `r.road_saved` when available."""
    saved = getattr(r, "road_saved", None)
    if not saved:
        return
    try:
        cfg_path = traces.snapshot_path(trace_path)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg_path.with_name(cfg_path.name + ".tmp")
        tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=1))
        os.replace(tmp, cfg_path)
    except Exception as exc:
        log.warning("battle config snapshot save failed (%s: %s)", type(exc).__name__, exc)


def trace(r: Run, row: dict) -> None:
    """One line per play under data/road/traces/<idol>-<stage>-<start>.jsonl: the screen before (HUD,
    statuses at the turn's start), the play, and the engine's state before and after it. The next row's
    HUD is what the game actually did: the emulator's fidelity checks diff the two."""
    root = r.service.cfg.data / "road" / "traces"
    root.mkdir(parents=True, exist_ok=True)
    name = getattr(r, "road_trace", None)
    if name is None:
        name = r.road_trace = trace_name(r)
    if not (root / name).is_file():  # the battle's first row
        if getattr(r, "road_memset", None):  # the set road-clear formed (memform)
            row = {**row, "memset": r.road_memset}
        if not traces.snapshot_path(root / name).is_file():
            _save_trace_config(r, root / name)
    with open(root / name, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    recorder = _battle_recorder(r)
    if recorder is not None:
        try:
            recorder.trace(Path(name).name, row)
        except Exception as exc:
            log.warning("battle trace evidence unavailable (%s)", type(exc).__name__)


def save_battle_state(
    r: Run,
    s: sim.State,
    *,
    last_row_t: float | None = None,
    turns_left: int | None = None,
) -> None:
    """Atomically persist the full Rust `sim.State` snapshot next to the battle trace (`<trace>.state.json`)
    so mid-battle `resume_exam` / `resume_lesson` restores every field (pct buffs, triggers, delayed effects,
    card mods, piles, play counts, support upgrades, etc.) without reconstructing from a blank state."""
    name = getattr(r, "road_trace", None)
    if not name:
        return
    try:
        root = r.service.cfg.data / "road" / "traces"
        root.mkdir(parents=True, exist_ok=True)
        path = traces.state_snapshot_path(root / name)
        payload = {
            "version": 1,
            "t": time.time(),
            "turn": int(s.turn),
            "turns_left": turns_left,
            "last_row_t": last_row_t,
            "state": s.to_snapshot(),
        }
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False))
        os.replace(tmp, path)
    except Exception as exc:
        log.warning("battle state snapshot save failed (%s: %s)", type(exc).__name__, exc)


def save_stage(r: Run, fields: dict) -> None:
    """Keep the stage as read (turns, events, items, deck, customised cards) under data/road/stages/, for the
    emulator (gk.exam.stage) to rebuild it without the game. Called twice: the read, then 応援."""
    root = r.service.cfg.data / "road" / "stages"
    root.mkdir(parents=True, exist_ok=True)
    cur = getattr(r, "road_saved", None)
    if cur is None or "deck" in fields:
        cur = dict(fields)
    else:
        cur.update(fields)
    r.road_saved = cur
    idol = norm(cur.get("idol") or "unknown")
    stage = cur.get("stage_key") or cur.get("stage") or getattr(r, "road_stage", None) or getattr(r, "road_stage_key", None) or "x"
    (root / f"{idol}-{stage}.json").write_text(json.dumps(cur, ensure_ascii=False, indent=1))


def deals_root(r: Run) -> Path:
    return r.service.cfg.data / "road" / "deals"


def played_so_far(r: Run) -> list[list]:
    """This battle's plays so far, [[turn, card], ...], read back from its trace as deals.play_sequence reads
    a finished one (so a retry's plays compare with the earlier tries' exactly)."""
    name = getattr(r, "road_trace", None)
    p = r.service.cfg.data / "road" / "traces" / name if name else None
    if not p or not p.is_file():
        return []
    return deals.play_sequence(traces.read_rows(p))


async def attach_deal(r: Run, m: "Mirror", deck: list[str], hand: list[str], opening: bool) -> dict | None:
    """The deal this battle is on, from data/road/deals (docs/architecture.md, Fixed deals): its known draw
    order goes on the mirror (from the opening hand only: a resumed battle's pile is past it), and the deal
    is returned for exploring plays on a retry. None when this deck has no try on this stage yet."""
    idol, stage = r.args.get("idol"), getattr(r, "road_stage", None)
    if not idol or stage is None:
        return None
    try:
        rec = deals.load(deals_root(r), idol, stage)
    except (OSError, ValueError) as e:
        await r.step(f"deals: {e}; playing without", "warn")
        return None
    deal = deals.find(rec, (getattr(r, "road_memset", None) or {}).get("key"), deck, hand)
    if not deal:
        return None
    tries = deal.get("tries") or []
    best = max((deals.outcome(t) for t in tries), default=0)
    if opening and deal.get("order"):
        ru = deal.get("reshuffle_u") or []
        m.known = deals.Known(deal["order"], len(deck), reshuffle_u=ru)
        deals.apply(m.s, deal)
    ru_note = f", {len(deal.get('reshuffle_u') or ())} reshuffle-u" if (m.known and deal.get("reshuffle_u")) else ""
    await r.step(f"deal: {len(tries)} tries of this deck on stage {stage} (best {best:,.0f}); "
                 + (f"draw order known for {len(deal['order'])} of {len(deck)} cards{ru_note}"
                    if m.known else "order not used"))
    return deal


def record_deal(r: Run) -> None:
    """Add the battle's trace to its stage's deal file (deals.record); a failure only logs."""
    name, stage = getattr(r, "road_trace", None), getattr(r, "road_stage", None)
    if not name or stage is None or not r.args.get("idol"):
        return
    try:
        deals.record(deals_root(r), r.args["idol"], stage, r.service.cfg.data / "road" / "traces" / name)
    except Exception as e:  # noqa: BLE001 - the record is a help for later tries, never a reason to stop
        log.warning("deals: recording %s failed: %s", name, e)


def _drink_circle_mask() -> np.ndarray:
    """Circular inner mask (radius 0.36 * S) for matching circular battle P-drink icons against square P図鑑 art
    while excluding outer rarity borders (e.g. SSR rainbow rings) and circular-vs-square corners."""
    global _DRINK_CIRCLE_MASK
    if _DRINK_CIRCLE_MASK is None:
        s = _DRINK_MATCH_SIZE
        yy, xx = np.ogrid[:s, :s]
        c = (s - 1) / 2.0
        m = ((xx - c) ** 2 + (yy - c) ** 2 <= (s * _DRINK_MASK_RADIUS) ** 2).astype(np.float32)
        _DRINK_CIRCLE_MASK = cv2.merge([m] * 3)
    return _DRINK_CIRCLE_MASK


def _drink_match_key(name: str) -> str:
    """Canonical comparison key for P-drink names (e.g. `アイスコーヒ一` == `アイスコーヒー`)."""
    return supply.canonical_drink_name(name) or name_key(name)


def _canonicalize_drink_list(drinks: list | tuple) -> list:
    """Canonicalize recognized string drink names in `drinks` while preserving `None` and unknown entries."""
    return [supply.canonical_drink_name(d) or d if isinstance(d, str) else d for d in drinks]


def _load_drink_templates(zukan_root: Path) -> list[tuple[str, np.ndarray]]:
    """Cached `(canonical_drink_name, resized_icon)` list from `zukan_root/zukan.json` at `_DRINK_MATCH_SIZE`."""
    key = zukan_root.resolve()
    cached = _DRINK_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    zpath = zukan_root / "zukan.json"
    if not zpath.is_file():
        return []
    try:
        z = json.loads(zpath.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    size = _DRINK_MATCH_SIZE
    out: list[tuple[str, np.ndarray]] = []
    for entry in (z.get("kinds") or {}).get("drink") or []:
        icon = entry.get("icon")
        raw_name = entry.get("name")
        if not icon or not raw_name:
            continue
        img = cv2.imread(str(zukan_root / icon))
        if img is None:
            continue
        canon = supply.canonical_drink_name(raw_name) or raw_name
        ref = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32)
        out.append((canon, ref))
    if out:
        _DRINK_ICON_CACHE[key] = out
    return out


def read_battle_drinks(
    frame_or_scene: np.ndarray | View | dict | None,
    *,
    zukan_root: Path | None = None,
    threshold: float = _DRINK_MATCH_MIN,
    held_row: bool = False,
) -> list[tuple[int, str, tuple[int, int]]]:
    """Read held P-drinks on the live battle screen as `[(slot_idx, drink_name, (px, py)), ...]`.

    A scene supplies a row or column of detected drink tiles. On BGR frames, match detected
    icon contours against P図鑑 drink art. The returned pixels use the canonical battle frame.
    """
    if frame_or_scene is None:
        return []
    if isinstance(frame_or_scene, (View, dict)):
        v = frame_or_scene if isinstance(frame_or_scene, View) else View.parse(
            {"ts": frame_or_scene.get("ts", 0.0), "elements": frame_or_scene.get("elements", [])}
        )
        tiles = []
        for e in v.elements:
            if e.kind != "tile" or not e.text:
                continue
            if e.tile_class and e.tile_class != "drink":
                continue
            matched = supply.canonical_drink_name(e.text)
            if not matched or e.state in ("disabled", "dim"):
                continue
            cx, cy = e.centre
            coord = (round(cx * W), round(cy * H))
            tiles.append((matched, coord))
        if not tiles:
            return []
        # The closest group of up to three tiles identifies the held inventory.
        xs, ys = zip(*(coord for _, coord in tiles))
        axis = int(max(ys) - min(ys) > max(xs) - min(xs))
        tiles.sort(key=lambda tile: tile[1][axis])
        groups = [tiles[i:i + 3] for i in range(max(1, len(tiles) - 2))]
        row = min(groups, key=lambda group: group[-1][1][axis] - group[0][1][axis])
        return [(i, name, coord) for i, (name, coord) in enumerate(row)]

    if not isinstance(frame_or_scene, np.ndarray) or frame_or_scene.ndim != 3:
        return []
    if zukan_root is None:
        from gk.config import CONFIG

        zukan_root = CONFIG.data / "zukan"
    templates = _load_drink_templates(zukan_root)
    if not templates:
        return []
    frame = cv2.resize(frame_or_scene, (W, H), interpolation=cv2.INTER_AREA)
    # A shop or inventory can show other drinks anywhere. Only the visible toolbar
    # can supply current inventory for campaign recovery or a resumed battle.
    bag = pile_scan.inventory_button(frame) if held_row else None
    if held_row and not bag:
        return []
    contours, _ = cv2.findContours(cv2.Canny(frame, 35, 95), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    anchors: list[tuple[int, int]] = []
    half = _DRINK_MATCH_SIZE // 2
    for x, y, w, h in map(cv2.boundingRect, contours):
        if not (0.8 * _DRINK_MATCH_SIZE <= min(w, h) <= max(w, h) <= 1.15 * _DRINK_MATCH_SIZE):
            continue
        cx, cy = x + w // 2, y + h // 2
        if bag and (cx + half >= bag[0] or abs(cy - bag[1]) > half):
            continue
        if not any(abs(cx - ax) <= _DRINK_SEARCH_DX and abs(cy - ay) <= _DRINK_SEARCH_DY for ax, ay in anchors):
            anchors.append((cx, cy))
    if bag:
        # Stage animation can connect a bottle's rim to a background edge.
        # Find intact circular arcs even if Canny produced an oversized contour.
        size = _DRINK_MATCH_SIZE
        top = max(0, bag[1] - size)
        strip = frame[top:bag[1]+size, :max(0, bag[0]-size)]
        if strip.size:
            circles = cv2.HoughCircles(cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY), cv2.HOUGH_GRADIENT,
                                       1., .92*size, param1=95, param2=26,
                                       minRadius=round(.42*size), maxRadius=round(.56*size))
            for x, y, _ in circles[0] if circles is not None else ():
                cx, cy = round(float(x)), top + round(float(y))
                if (abs(cy - bag[1]) <= _DRINK_SEARCH_DY and not any(
                        abs(cx-ax) <= _DRINK_SEARCH_DX and abs(cy-ay) <= _DRINK_SEARCH_DY for ax, ay in anchors)):
                    anchors.append((cx, cy))
    mask = _drink_circle_mask()
    found: list[tuple[float, str, tuple[int, int]]] = []
    for cx, cy in anchors:
        rx0 = max(0, round(cx) - half - _DRINK_SEARCH_DX)
        ry0 = max(0, round(cy) - half - _DRINK_SEARCH_DY)
        rx1 = min(W, round(cx) + (_DRINK_MATCH_SIZE - half) + _DRINK_SEARCH_DX)
        ry1 = min(H, round(cy) + (_DRINK_MATCH_SIZE - half) + _DRINK_SEARCH_DY)
        roi_w, roi_h = rx1 - rx0, ry1 - ry0
        if roi_w < _DRINK_MATCH_SIZE or roi_h < _DRINK_MATCH_SIZE:
            continue
        roi = frame[ry0:ry1, rx0:rx1].astype(np.float32)
        # Shortlist by the square inside the circle. Masked correlation is much slower,
        # so only run it on the closest candidates to reject borders and empty slots.
        inset = _DRINK_MATCH_SIZE // 5
        inner = roi[inset:-inset, inset:-inset]

        def similarity(entry):
            ref = entry[1][inset:-inset, inset:-inset]
            return cv2.minMaxLoc(cv2.matchTemplate(inner, ref, cv2.TM_CCOEFF_NORMED))[1]

        best_score, best_drink, best_coord = -1.0, None, None
        for dname, ref in sorted(templates, key=similarity, reverse=True)[:3]:
            res = cv2.matchTemplate(roi, ref, cv2.TM_CCOEFF_NORMED, mask=mask)
            res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, sc, _, loc = cv2.minMaxLoc(res)
            if sc > best_score:
                best_score = float(sc)
                best_drink = dname
                best_coord = (int(rx0 + loc[0] + half), int(ry0 + loc[1] + half))
        if best_drink is not None and best_coord is not None and best_score >= threshold:
            found.append((best_score, best_drink, best_coord))
    if not found:
        return []
    # The held drinks form one horizontal row. Anchor it on the strongest icon.
    _, _, (_, row_y) = max(found)
    row = [hit for hit in found if abs(hit[2][1] - row_y) <= _DRINK_SEARCH_DY]
    row.sort(key=lambda hit: hit[2][0])
    return [(i, name, coord) for i, (_, name, coord) in enumerate(row[:3])]


def complete_drink_bar(frame: np.ndarray, icons: list) -> bool:
    """A shorter row proves consumption only when each other slot shows an empty cup."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3:
        return False
    frame = cv2.resize(frame, (W, H), interpolation=cv2.INTER_AREA)
    bag = pile_scan.inventory_button(frame)
    if not bag:
        return False
    size = _DRINK_MATCH_SIZE
    top = max(0, bag[1] - size)
    strip = frame[top:bag[1]+size, :max(0, bag[0]-size)]
    template = cv2.imread(str(Path(__file__).with_name("refs") / "inventory/empty-drink.png"), cv2.IMREAD_GRAYSCALE)
    if template is None or any(a < b for a, b in zip(strip.shape, template.shape)):
        return False
    slots = [xy for _, _, xy in icons]
    h, w = template.shape
    gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    raw = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
    sx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    sy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    tx = cv2.Sobel(template, cv2.CV_32F, 1, 0, ksize=3)
    ty = cv2.Sobel(template, cv2.CV_32F, 0, 1, ksize=3)
    edge = 0.5 * (
        cv2.matchTemplate(sx, tx, cv2.TM_CCOEFF_NORMED)
        + cv2.matchTemplate(sy, ty, cv2.TM_CCOEFF_NORMED)
    )
    # Mask Sobel matching to the cup outline (top-30% template gradients) so a
    # bright garment or clothing seam behind the translucent slot cannot dilute
    # the empty-cup correlation.
    tmag = np.hypot(tx, ty)
    tmask = (tmag > np.percentile(tmag, 70)).astype(np.uint8)
    ex_m = np.nan_to_num(
        cv2.matchTemplate(sx, tx, cv2.TM_CCOEFF_NORMED, mask=tmask),
        nan=-1.0, posinf=-1.0, neginf=-1.0,
    )
    ey_m = np.nan_to_num(
        cv2.matchTemplate(sy, ty, cv2.TM_CCOEFF_NORMED, mask=tmask),
        nan=-1.0, posinf=-1.0, neginf=-1.0,
    )
    edge_masked = 0.5 * (ex_m + ey_m)
    scores = np.maximum(np.maximum(raw - 0.66, edge - 0.45), edge_masked - 0.52)
    for _ in range(3):
        _, margin, _, (x, y) = cv2.minMaxLoc(scores)
        if margin < 0.0:
            break
        slots.append((x + w//2, top + y + h//2))
        scores[:, max(0, x-size//2):x+size//2] = -2.0
    if len(slots) != 3 or any(abs(y-bag[1]) > _DRINK_SEARCH_DY for x, y in slots):
        return False
    # The game compacts held drinks leftwards. A hole before a positive
    # detection indicates a partial read, even when the cup template fired.
    a, b, c = sorted(x for x, _ in slots)
    return (all(x == expected for (x, _), expected in zip(slots[:len(icons)], (a, b, c)))
            and .95*size < b-a < 1.6*size and abs((c-b) - (b-a)) < .12*size)


def _tiles_shadow_verified_icons(
    icons: list[tuple[int, str, tuple[int, int]]],
    tiles: list[tuple[int, str, tuple[int, int]]],
) -> bool:
    """True when every scene tile sits on an already-matched circular toolbar icon.

    `perception.py` classifies square crops without `_drink_circle_mask()`, so a slightly
    shifted toolbar box can misread look-alike circular icons (e.g. フレッシュビネガー →
    ミックススムージー) even after the masked icon reader verified all 3 toolbar slots.
    """
    if not icons or not tiles:
        return False
    tol = _DRINK_MATCH_SIZE // 2
    return all(
        any(abs(tx - ix) <= tol and abs(ty - iy) <= tol for _, _, (ix, iy) in icons)
        for _, _, (tx, ty) in tiles
    )


def battle_drink_read(hud: dict, opening: dict, zukan_root: Path) -> tuple[list, bool]:
    """The only inputs between these two hand reads are inventory inspection and closure."""
    frame = hud.get("frame")
    icons = read_battle_drinks(frame, zukan_root=zukan_root, held_row=True)
    if complete_drink_bar(frame, icons):
        return icons, True
    if (icons and opening.get("frame") is not None and opening["frame"] is not frame
            and hud.get("hand") and not hud.get("hand_partial") and not opening.get("hand_partial")
            and all(hud.get(k) is not None and hud[k] == opening.get(k) for k in ("turns_left", "hp", "score"))
            and [n for n, _ in hud["hand"]] == [n for n, _ in opening.get("hand", [])]):
        before = read_battle_drinks(opening["frame"], zukan_root=zukan_root, held_row=True)
        if (complete_drink_bar(opening["frame"], before) and all(
                any(n == prev and abs(x-px) <= _DRINK_SEARCH_DX and abs(y-py) <= _DRINK_SEARCH_DY
                    for _, prev, (px, py) in before) for _, n, (x, y) in icons)):
            return before, True
    return icons, False


def drink_screen_coord(
    drinks_slots: list | tuple,
    mirror_slot: int,
    *,
    live_drinks: list[tuple[int, str, tuple[int, int]]],
) -> tuple[int, tuple[int, int]] | None:
    """Resolve a mirror slot against current detections, accounting for duplicates and consumed slots."""
    if not 0 <= mirror_slot < len(drinks_slots) or drinks_slots[mirror_slot] is None:
        return None
    key = _drink_match_key(getattr(drinks_slots[mirror_slot], "name", str(drinks_slots[mirror_slot])))
    matches = [entry for entry in live_drinks if _drink_match_key(entry[1]) == key]
    occurrence = sum(1 for d in drinks_slots[:mirror_slot]
                     if d is not None and _drink_match_key(getattr(d, "name", str(d))) == key)
    # A missed duplicate makes even the first occurrence ambiguous.
    expected = sum(d is not None and _drink_match_key(getattr(d, "name", str(d))) == key for d in drinks_slots)
    if (len(matches) != expected or len({entry[0] for entry in live_drinks}) != len(live_drinks)
            or len({entry[2] for entry in live_drinks}) != len(live_drinks)):
        return None
    slot, _, coord = matches[occurrence]
    return slot, coord


def resolve_drinks(drinks: list | tuple | None) -> list:
    """Resolve P-drink names / Drink objects / None slots into canonical `list[Drink | None]`."""
    if not drinks:
        return []
    db = sim.load_drinks()
    out: list = []
    for entry in drinks:
        if entry is None:
            out.append(None)
        elif isinstance(entry, str):
            canon = supply.canonical_drink_name(entry)
            d = db.get(canon) if canon is not None else None
            if d is None:
                log.warning("unknown P-drink %r; leaving slot empty", entry)
            out.append(d)
        else:
            canon = supply.canonical_drink_name(getattr(entry, "name", None))
            out.append(db[canon] if canon is not None and canon in db else entry)
    return out


def action_name(s: sim.State, a: int) -> str:
    """Human-readable label for a battle action: `SKIP`, `drink:<name>`, or card name."""
    if a == sim.REST:
        return "SKIP"
    if sim.is_drink_action(a):
        slot = sim.drink_slot(a)
        d = s.drinks[slot] if 0 <= slot < len(s.drinks) else None
        return f"drink:{d.name}" if d is not None else f"drink:{slot}"
    return s.cards[a].name


class Mirror:
    """The exam engine's state kept in step with the battle on screen."""

    def __init__(
        self,
        deck: list[str],
        mults: list[float],
        stamina: int,
        lib: dict,
        cards: dict | None = None,
        *,
        instances: dict | None = None,
        drinks: list | tuple | None = None,
        is_lesson: bool = False,
        clear_score: float | None = None,
        perfect_score: float | None = None,
    ):
        self.duration_errors = {}
        self.rng = random.Random()
        self.names = deck
        cards = cards or {}
        self.s = sim.new_state(
            [(instances or {}).get(i) or cards.get(n) or lib[n] for i, n in enumerate(deck)],
            mults,
            stamina,
            self.rng,
            lib=lib,
            start=False,
            drinks=resolve_drinks(drinks) if drinks is not None else (),
            is_lesson=bool(is_lesson),
            clear_score=None if clear_score is None else int(round(clear_score)),
            perfect_score=None if perfect_score is None else int(round(perfect_score)),
        )
        self.s.max_stamina = max(stamina, self.s.max_stamina)
        self.s.deck = list(range(len(deck)))
        self.s.hand = []
        self.known: deals.Known | None = None  # a fixed deal's known draw order (play_battle sets it)

    def play_drink(self, slot: int, forced: tuple = ()) -> str:
        """Apply the ranked slot and exact option keys. Rust otherwise samples missing or stale answers."""
        from gk.agent.actions import Failed

        a = sim.drink_action(slot)
        if slot < 0 or a not in sim.legal_actions(self.s):
            raise Failed(f"illegal P-drink slot {slot}")
        d = self.s.drinks[slot]
        points = sim.choice_points(self.s, a)
        if (not isinstance(forced, tuple) or len(points) != len(forced)
                or any(key not in opts for key, (_, opts, _) in zip(forced, points))):
            raise Failed(f"{d.name} slot {slot}: missing or stale P-drink target {forced!r}")
        if not points and _pile_drink(d):
            raise Failed(f"{d.name} slot {slot}: no available pile target or destination")
        self.s.forced, self.s.chosen = forced, ()
        try:
            sim.apply(self.s, a, self.rng)
        finally:
            self.s.forced = ()
        return d.name

    def remaining_drinks(self) -> list[str]:
        """Unconsumed P-drink names remaining in `self.s.drinks`."""
        return [d.name for d in self.s.drinks if d is not None]

    def sync_hand(self, names: list[str]) -> list[int]:
        """Make the mirror's hand the cards seen, moving instances from the deck (or discard: a reshuffle)."""
        s = self.s
        # Keep a same-turn instance (including a fetched or modified copy) ahead of
        # same-named cards still in the deck. end_turn already drops speculative draws.
        previous = list(s.hand)
        s.hand = []
        out = []
        pulled_from_discard = False
        for n in names:
            pool = next((p for p in (previous, s.deck, s.discard, s.removed, s.held)
                         if any(s.cards[i].name == n for i in p)), None)
            if pool is None:
                card = s.lib.get(n)
                if card is None:
                    log.warning("hand card %s not in the mirror or the catalogue", n)
                    continue
                out.append(sim._new_card(s, card))  # a card the deck read missed, or one the battle made
                if out[-1] in s.hand:
                    s.hand.remove(out[-1])
                continue
            if pool is s.discard:
                pulled_from_discard = True
            i = next(i for i in pool if s.cards[i].name == n)
            pool.remove(i)
            out.append(i)
        s.deck += previous
        s.hand = out
        if pulled_from_discard and not s.deck and s.discard:
            s.deck, s.discard = s.discard, []
        if getattr(self, "known", None) is not None:
            self.known.align(s)
        else:
            s.known = 0
        return out

    def sync_hud(self, st, hud):
        self.sync_status(st, hud["hp"], hud["genki"], genki_verified=hud.get("genki_verified", False))

    def sync_status(self, st: dict[str, dict] | None, hp: int | None, genki: int | None,
                    *, genki_verified: bool = False) -> None:
        s = self.s
        if plausible_hp(hp, s):
            s.stamina = hp
        if _accept_genki_sync(genki, s, genki_verified=genki_verified, st=st):
            s.genki = genki
        if st is None:
            return

        def _num(k: str, f: str = "n") -> int | None:
            d = st.get(k)
            if not d:
                return None
            if f in d:
                return d[f]
            return d.get("n")

        def _pct_stacks(k: str) -> tuple[tuple[int, int | None], ...] | None:
            d = st.get(k)
            if not d:
                return None
            if stacks := d.get("stacks"):
                parsed = tuple((p, t) for p, t in stacks if p is not None)
                if parsed:
                    return parsed
            if "pct" in d and d["pct"] is not None:
                return ((d["pct"], d.get("turns")),)
            return None

        # a status missing from the list (or clipped to an empty line with no parsed number) is more often a row
        # the read lost (stage 18: 集中 98 → absent → 0; stage 24: 好印象 {'line': ''} → 0) than one that ran out:
        # the mirror spends and ticks these itself, so only overwrite when a number was actually parsed
        for name in ("好印象", "やる気", "集中", "好調", "絶好調"):
            key = STATUS_NAMES[name]
            if (value := traces.observed_buff(s, key, st.get(name, {}), pending=self.duration_errors)) is not None:
                setattr(s, key, value)
        if (v := _num("スランプ", "turns")) is not None:
            s.tbuff["slump"] = v or 1
        for k, b in (("消費体力減少", "half_cost"), ("消費体力増加", "double_cost")):
            if k in st:
                if (v := _num(k, "turns")) is not None:
                    s.tbuff[b] = v
            else:
                s.tbuff.pop(b, None)
        if "消費体力削減" in st:
            if (v := _num("消費体力削減")) is not None:
                s.cost_cut = v
        else:
            s.cost_cut = 0
        for k, key in (("パラメータ上昇量減少", "score_down"), ("パラメータ上昇量増加", "score_boost")):
            if k in st:
                if stacks := _pct_stacks(k):
                    s.pct[key] = stacks
            elif key != "score_boost" or not any(t is None for _, t in s.pct.get(key, ())):
                s.pct.pop(key, None)
        for k, attr in (("不調", "bad"), ("不安", "anxiety")):
            if k in st:
                if (v := _num(k, "turns")) is not None:
                    s.tbuff[attr] = v
            else:
                s.tbuff.pop(attr, None)
        if stacks := _pct_stacks("好印象強化"):
            s.pct["boost_impression"] = stacks
        for k, b in CARD_BANS.items():
            if (v := _num(k, "turns")) is not None:
                s.tbuff[b] = v or 1
        if (v := _num("スキルカード使用不可", "turns")) is not None:  # the kind is not in the title: keep the mirror's ban, synced in length
            for b in ("no_mental", "no_active", "no_card"):
                if s.tbuff.get(b):
                    s.tbuff[b] = v or s.tbuff[b]

    def end_turn(self) -> None:
        """The game moved to the next turn: run the engine's turn end, then drop its random draws (the
        next sync_hand puts in the real ones). When a reshuffle occurred during turn-start draw and was
        100%-pinned by `s.reshuffle_u`, extend `self.known` onto the predicted post-reshuffle deck."""
        s = self.s
        pos_before = s.reshuffle_pos
        sim.end_turn(s, self.rng)
        if s.reshuffle_pos > pos_before and s.reshuffle_u and getattr(self, "known", None) is not None:
            steps = s.reshuffle_pos - pos_before
            pinned, total = deals.reshuffle_pin_stats(s.reshuffle_u, steps + 1, pos_before)
            if total > 0 and pinned == total:
                pred_order = [s.cards[i].name for i in s.hand] + [s.cards[i].name for i in reversed(s.deck)]
                self.known.extend_reshuffle(pred_order)
        s.deck += s.hand
        s.hand = []
        s.known = 0  # the next sync_hand puts the known order back on top
        s.whim = {}  # 気まぐれ's costs were drawn for the engine's hand; the real ones are not read (normal costs)


def rollouts(stats: dict) -> int:
    """A search's rollouts in all, to compare used searches ahead with the loop's own (the same budget)."""
    return sum(int(v[1]) for v in stats.values())


def known_solver_for(s: sim.State) -> str | None:
    """Optional solver override for known-deal positions (`GK_KNOWN_SOLVER`, e.g. `beam` or `beam:mode=shared`).

    Returns `None` (default `race`) unless `GK_KNOWN_SOLVER` is set AND the state carries known
    opening draws (`s.known > 0`) or active backward-FY reshuffle intervals (`s.reshuffle_pos < len(s.reshuffle_u)`).
    """
    spec = os.environ.get("GK_KNOWN_SOLVER", "").strip()
    if not spec:
        return None
    has_ru = bool(s.reshuffle_u) and s.reshuffle_pos < len(s.reshuffle_u)
    return spec if (s.known > 0 or has_ru) else None


def rank_stats(stats: dict) -> list[tuple[int, tuple]]:
    """`stats` best first, in the same order `search.best` picks (objective value, then mean, then rollouts)."""
    val = getattr(stats, "value", None)
    if val:
        key = lambda kv: (val.get(kv[0], -math.inf), kv[1][0], kv[1][1])  # noqa: E731
    else:
        key = lambda kv: (kv[1][2] if len(kv[1]) > 2 else 0.0, kv[1][0], kv[1][1])  # noqa: E731
    return sorted(stats.items(), key=key, reverse=True)


def format_ranked(s: sim.State, stats: dict, ranked: list[tuple[int, tuple]], limit: int = 4) -> str:
    """One-line summary of the top `ranked` actions for the battle log (handles 2- and 3-tuple stats)."""
    obj = getattr(stats, "objective", "mean")
    val = getattr(stats, "value", None) or {}
    tag = {"upside": "p90", "safe": "p10"}.get(obj)
    parts = []
    for x, st in ranked[:limit]:
        name = action_name(s, x)
        mean = st[0]
        if len(st) > 2:
            parts.append(f"{name}={mean:.0f}({st[2]:.0%})")
        elif tag and (v := val.get(x)) is not None and math.isfinite(v):
            parts.append(f"{name}={mean:.0f}({tag} {v:.0f})")
        else:
            parts.append(f"{name}={mean:.0f}")
    return ", ".join(parts)


def _ranked_slots(s, ranked, limit=5):
    return [s.hand.index(i) if i in s.hand else None for i, _ in ranked[:limit]]


def trace_ranked(s: sim.State, ranked: list[tuple[int, tuple]], spread: dict, limit: int = 5) -> list[list]:
    """The trace row's `ranked` entries: [name, mean, p10, p90] (handles 2- and 3-tuple stats)."""
    return [[action_name(s, x), round(st[0]),
             *((round(sp["p10"]), round(sp["p90"])) if (sp := spread.get(x)) else (None, None))]
            for x, st in ranked[:limit]]


def _trace_rankings(s: sim.State, ranked: list[tuple[int, tuple]], spread: dict, stats: dict) -> dict:
    """Keep utility and counts aligned by rank, even for identically named cards or drinks."""
    rows = trace_ranked(s, ranked, spread)
    values = getattr(stats, "value", None) or {}
    details = []
    for action, result in ranked[:len(rows)]:
        value = values.get(action)
        details.append({"objective_value": value if value is not None and math.isfinite(value) else None,
                        "rollouts": result[1]})
    return {"ranked": rows, "ranked_stats": details}


def ocr_remote(r: Run) -> bool:
    """gk-actions' own reads (the HUD digits, the status list) go to the Mac helper: with local OCR they share
    the CPU with a search ahead, which then gets fewer rollouts than the loop's search would (ahead.py)."""
    return bool(getattr(getattr(r.service, "reader", None), "remote_up", False))


def ready_guess(s: sim.State, hud: dict, total: int, turn_seen: int,
                known: deals.Known | None = None) -> sim.State | None:
    """The state play_battle searches after a read `hud`, built on a copy of `s` the way the loop builds
    it (the score, the turn, the hand, a play asked for), for a search ahead (ahead.py). None when the read
    would take a branch the guess does not follow (a score below the mirror's, which counts toward a
    resync). A wrong guess only misses: the loop compares the state it really builds (ahead.search_key)."""
    g = s.copy()
    if hud.get("score") is not None:
        if hud["score"] < g.score * 0.9:
            return None
        if not (g.score > 2000 and hud["score"] > g.score * 2.5 + 20000):  # else a misread: the mirror's kept
            g.score = hud["score"]
    left = hud.get("turns_left")
    if not left or left > turn_seen:
        left = turn_seen
    g.turn = total - left + 1
    shim = Mirror.__new__(Mirror)
    shim.s = g
    shim.known = copy.copy(known)  # the mirror's known order, aligned the same way (its own pointer)
    shim.sync_hand([n for n, _ in hud["hand"]])
    g.turn_over, g.done = False, False
    g.plays_left = max(1, g.plays_left)
    return g


def after_play_guess(pre: sim.State, s: sim.State, total: int, turn_seen: int,
                     known: deals.Known | None = None) -> sim.State | None:
    """After the mirror played a card (`pre` → `s`) with the turn still open: the state the loop searches
    next if the game's next read shows the mirror's own score, 体力, 元気 and the cards left, in their order.
    None when the turn or battle is over or the play put a card in the hand (a draw: luck)."""
    if s.turn_over or s.done or set(s.hand) - set(pre.hand):
        return None
    hud = {"score": s.score, "turns_left": turn_seen, "hand": [(s.cards[i].name, 0) for i in s.hand]}
    return ready_guess(s, hud, total, turn_seen, known)


def turn_change_guess(s: sim.State, hud: dict, total: int, statuses: bool,
                      known: deals.Known | None = None) -> sim.State | None:
    """At a turn change, after the mirror's turn end and before the status list (`statuses`: it will be
    read) and the second wait_ready: the state the loop searches if the list shows the mirror's own
    statuses and the second read equals `hud` (the first)."""
    g = s.copy()
    if plausible_hp(hud.get("hp"), g):
        g.stamina = hud["hp"]
    if _accept_genki_sync(hud.get("genki"), g, genki_verified=hud.get("genki_verified", False)):
        g.genki = hud["genki"]
    if statuses:
        g.plays_left = 1
    return ready_guess(g, hud, total, hud["turns_left"], known)


def resume_rows(rows: list[dict], now: int, left: int | None) -> tuple[list[dict], int]:
    """The rows of a trace that lead up to a battle resumed at turn `now` with `left` turns left (the HUD's
    dial), and the game's turn at the resume. The rows are in the game's numbering (traces.game_turns), the
    same as `now` = N − dial + 1, so those up to `now` lead up to it (a prefix: the game's turn only grows).
    Except at dial 1: a ターン追加's turns are played after turn N with the dial held at 1 (docs/architecture.md,
    Added turns), so a resume there reads turn N while the rows may be past it; they all lead up to it, and
    the last of them says which added turn it is."""
    if left == 1:
        return rows, max([now] + [r["turn"] for r in rows[-1:]])
    n = 0
    while n < len(rows) and rows[n]["turn"] <= now:
        n += 1
    return rows[:n], now


def _extend_max_turns(s: sim.State, min_max_turns: int) -> None:
    """Extend `s.max_turns` (plus `mults` and `turn_types` tails) to at least `min_max_turns`."""
    if min_max_turns <= s.max_turns:
        return
    s.max_turns = min_max_turns
    if s.mults and len(s.mults) < min_max_turns:
        s.mults = list(s.mults) + [s.mults[-1]] * (min_max_turns - len(s.mults))
    if s.turn_types and len(s.turn_types) < min_max_turns:
        s.turn_types = list(s.turn_types) + [s.turn_types[-1]] * (min_max_turns - len(s.turn_types))


def _align_lesson_extra_turns(s: sim.State, hud: Mapping[str, Any]) -> None:
    """Ensure a lesson mirror knows all remaining `0 +N` extra turns read from the verified HUD."""
    if not hud.get("lesson_dial") or hud.get("turns_left") != 1:
        return
    extra = hud.get("lesson_extra_turns")
    if isinstance(extra, int) and extra > 1:
        _extend_max_turns(s, s.turn + extra - 1)


def _added_turn_target(s: sim.State, at: int, left: int | None, extra_turns: int | None = None) -> int:
    """Resolve the active turn when resuming at dial 1 (`left == 1`) with pending added turns.

    When a battle pauses right after the turn-ending play of turn `at` (`s.turn_over` is True and
    `s.turn == at < s.max_turns`), the game has already entered the next added turn even though no
    row for it was traced yet. When a lesson HUD explicitly reads `0 +N` (`extra_turns == N`), align
    `s.max_turns` if the saved trace lacked those extra turns and pin directly to
    `s.max_turns - N + 1` (if ahead of `s.turn`); otherwise advance one turn past `s.turn_over`.
    """
    if left != 1:
        return at
    if isinstance(extra_turns, int) and extra_turns >= 1:
        active = at + 1 if (s.turn == at and s.turn_over) else max(s.turn, at)
        _extend_max_turns(s, active + extra_turns - 1)
    if s.turn >= s.max_turns:
        return at
    target = at
    if isinstance(extra_turns, int) and 1 <= extra_turns <= s.max_turns - s.turn:
        target = max(target, s.max_turns - extra_turns + 1)
    elif s.turn == at and s.turn_over:
        target = at + 1
    return min(target, s.max_turns)


def resume_mirror(m: Mirror, rows: list[dict], config: dict, now: int, left: int | None = None,
                  *, extra_turns: int | None = None) -> int:
    """Rebuild `m` for a battle resumed at turn `now` with `left` turns left in a trace holding `rows` (the
    plays before the cut, in the game's numbering): the engine replays them as the mirror ran them
    (traces.resume_state, with the compiled `config` the battle started from), so what no status read shows
    (delayed effects, 「以降…」 triggers such as 輝くキミへ+'s, once-per-battle uses, the piles, the turns a
    played ターン追加 still owes) comes back. Only the rows up to the resume are replayed (resume_rows); the
    turns between the last of them and the resume are ended. The multipliers and types are the resume's own
    read (m.s as built), with the turns the replay added after them (the last turn's), and the mirror's turn is
    the resume's (resume_rows: past `now` only in an added turn; the caller takes it as the battle's turn).
    The caller then syncs the statuses and HUD as at any battle start. The rows replayed; 0 (m untouched) when
    none lead up to the resume (another battle's trace)."""
    rows, at = resume_rows(rows, now, left)
    if not rows:
        return 0
    read = m.s
    s, _ = traces.resume_state(rows, config)
    at = _added_turn_target(s, at, left, extra_turns=extra_turns)
    m.s = s
    try:
        while s.turn < at and not s.done:
            m.end_turn()
    except Exception:
        m.s = read  # untouched on a failure, as documented
        raise
    added = max(0, s.max_turns - len(traces.Mirror(config, 0).s.mults))  # the replay's ExtraTurns
    total = max(read.max_turns + added, at)
    s.mults = list(read.mults) + [read.mults[-1]] * (total - len(read.mults))
    s.turn_types = list(read.turn_types) + ([read.turn_types[-1]] * (total - len(read.turn_types))
                                            if read.turn_types else [])
    s.max_turns, s.turn, s.done, s.turn_over = total, at, False, False
    s.deck += s.hand
    s.hand = []
    return len(rows)


def restore_state_snapshot(
    m: Mirror,
    snap_meta: dict,
    rows: list[dict],
    now: int,
    left: int | None = None,
    *,
    extra_turns: int | None = None,
) -> int | None:
    """Restore the ENTIRE `sim.State` from a persisted `<trace>.state.json` snapshot if it aligns with
    `rows` up to `(now, left)`. Advances turns via `m.end_turn()` when resuming on a later turn, reconciles
    turn schedule length, and leaves HUD-observed fields for the caller to reconcile on top.
    Returns the aligned row count (`>= 0`) on success, or `None` when the snapshot is stale/mismatched."""
    if not isinstance(snap_meta, dict) or not isinstance(snap_meta.get("state"), dict):
        return None
    lead_rows, at = resume_rows(rows, now, left)
    snap_turn = snap_meta.get("turn")
    if not isinstance(snap_turn, int) or snap_turn < 1 or snap_turn > at:
        return None
    if rows:
        if len(lead_rows) != len(rows) or snap_meta.get("last_row_t") != lead_rows[-1].get("t"):
            return None
    elif snap_meta.get("last_row_t") is not None or snap_turn != at:
        return None
    read = m.s
    s = sim.State.from_snapshot(snap_meta["state"], lib=read.lib)
    at = _added_turn_target(s, at, left, extra_turns=extra_turns)
    m.s = s
    try:
        while s.turn < at and not s.done:
            m.end_turn()
    except Exception:
        m.s = read
        raise
    total = max(read.max_turns, s.max_turns, at)
    if read.mults:
        tail_mult = read.mults[-1]
        if len(s.mults) < total:
            s.mults = list(s.mults) + [tail_mult] * (total - len(s.mults))
    if read.turn_types and len(s.turn_types) < total:
        tail_type = read.turn_types[-1]
        s.turn_types = list(s.turn_types) + [tail_type] * (total - len(s.turn_types))
    s.max_turns, s.turn, s.done, s.turn_over = total, at, False, False
    return len(lead_rows)


async def resume_from_trace(r: Run, m: Mirror, config: dict, now: int, hud: dict, *, bonus=None) -> None:
    """A battle resumed in trace r.road_trace: prefer restoring the full persisted `sim.State` snapshot
    (`<trace>.state.json`) when aligned with the trace, falling back to replaying its rows into the mirror
    (`resume_mirror`, from `<trace>.config.json` or `config`), and write the trace's resume mark."""
    p = r.service.cfg.data / "road" / "traces" / r.road_trace
    rows, n, source, note, snap_meta = [], 0, None, None, None
    restored = False
    read = m.s
    try:
        rows, marks = traces.read_file(p) if p.is_file() else ([], [])
        snap = traces.snapshot_path(p)
        state_snap = traces.state_snapshot_path(p)
        if traces.final_mark(marks):
            note = "the trace has a final mark (a finished battle): not replayed"
        else:
            cfg = traces.compiled(json.loads(snap.read_text())) if snap.is_file() else config
            if config.get("max_stamina") and not cfg.get("max_stamina"):
                cfg = dict(cfg, max_stamina=config["max_stamina"])
            extra_turns = hud.get("lesson_extra_turns")
            if state_snap.is_file():
                try:
                    snap_meta = json.loads(state_snap.read_text())
                    got = restore_state_snapshot(m, snap_meta, rows, now, hud.get("turns_left"),
                                                 extra_turns=extra_turns)
                    if got is not None:
                        n = got
                        source = "state_snapshot"
                        restored = True
                except Exception as exc:
                    m.s = read
                    log.warning("state snapshot restore failed, falling back to trace replay (%s: %s)",
                                type(exc).__name__, exc)
            if not restored:
                source = "snapshot" if snap.is_file() else "read"
                n = resume_mirror(m, rows, cfg, now, hud.get("turns_left"), extra_turns=extra_turns)
                restored = bool(n)
            if restored and rows and getattr(r, "road_tracked_deck", None) is not None:
                for row in rows:
                    for card_name in row.get("hand") or ():
                        if card_name and card_name not in r.road_tracked_deck:
                            r.road_tracked_deck.append(card_name)
            if restored and snap.is_file() and (cfg.get("custom_instances") or cfg.get("custom")):
                # Replay/snapshot restored the opening cards, even when a later OCR pass
                # named one duplicate incorrectly. Require their previews too.
                from gk.agent import trained_hand
                m.replayed_training = trained_hand.lift_targets(cfg)
                m.replayed_custom = trained_hand.mixed(cfg)
                if n and n == len(rows):
                    m.last_verified_row = rows[n - 1]
            if not restored and rows:
                note = (f"the trace starts at turn {rows[0]['turn']} ({rows[0].get('turns_left')} left), "
                        f"past turn {now} ({hud.get('turns_left')} left): not replayed")
            elif restored and n < len(rows):
                note = f"{len(rows) - n} rows past the resume not replayed"
    except Exception as e:  # ordinary resumes can keep the mirror as read
        m.s, n, restored = read, 0, False
        note = f"replay failed: {type(e).__name__}: {e}"
    if bonus is not None:
        from gk.agent.actions import Failed

        reasons = []
        if not restored:
            reasons.append(f"snapshot not restored ({note or 'no matching rows'})")
        elif source != "state_snapshot":
            reasons.append(f"source={source!r}")
        if p.name != bonus.current["trace"]:
            reasons.append(f"trace {p.name!r} != {bonus.current['trace']!r}")
        if snap_meta != bonus.snapshot:
            reasons.append("state snapshot changed")
        if hud_reason := bonus.mismatch_reason(hud):
            reasons.append(f"hud {hud_reason}")
        if reasons:
            raise Failed("bonus exam checkpoint or shield changed during setup: " + "; ".join(reasons))
        # The entire action replay, independent of historical shield OCR, and
        # the settled HUDs on both sides of the schedule agree on this value.
        m.s.genki = bonus.genki
    # The trace/snapshot rebuilds delayed effects and buffs, but its drink inventory can already
    # have changed. Only the current frame supplies remaining drinks after a resume.
    if restored and "drinks" in config:
        m.s.drinks = resolve_drinks(hud.get("held_drinks") or [])
    if restored and hud.get("score") is not None:
        # the score as read, as a fresh mirror takes it on the first read (play_battle keeps a mirror score
        # more than 10% above the HUD's, and the replay can be off by more: a misplay, a turn not traced)
        m.s.score = hud["score"]
    if restored:
        verb = "restored full state snapshot" if source == "state_snapshot" else f"{n} rows replayed"
        await r.step(f"resume: {verb} for {r.road_trace} ({source} config; "
                     f"{len(m.s.triggers)} triggers, {len(m.s.delayed)} delayed effects)" + (f"; {note}" if note else ""))
    else:
        await r.step(f"resume: mirror rebuilt from the reads only ({note or 'the trace has no rows'})",
                     "warn" if note else "info")
    trace(r, {"kind": "resume", "t": time.time(), "turn": now, "turns_left": hud.get("turns_left"),
              "replayed": n, "config": source if restored else None, "note": note, "prev_landed": None})
    r._road_last_traced_t = rows[-1].get("t") if rows else None


def tap_landed(tapped: tuple[str, list[str]] | None, misplay: dict | None, hand: list[str] | None) -> bool | None:
    """Whether the last tap played the card meant, by the next read: `tapped` (the card or "SKIP", the hand
    read before), `misplay` (follow_landed's answer on that read) and `hand` (that read's hand when the turn
    went on, None when the turn changed). None with nothing tapped. Not when the tap played another card; on a
    new turn, yes (the game moved on and which_landed kept the card meant); in the same turn, when the card
    left the hand (fewer of its name than before; a SKIP always ends the turn, so never)."""
    if tapped is None:
        return None
    if misplay:
        return False
    name, before = tapped
    if hand is None:
        return True
    return name != "SKIP" and hand.count(name) < before.count(name)


def which_landed(pre: sim.State, meant: int, hud: dict, st: dict[str, dict] | None, steps: int,
                 gone: Counter | None = None) -> int:
    """The hand card whose play best explains the next read. A tap can play the card beside the one meant
    (stage 19: twice, both the turn's last play, so the hand cannot tell). `pre` is the mirror before the
    play, `hud` / `st` the next read, `steps` the turns ended since. Each playable hand card is played on a
    copy (then those turn ends) and compared on score, 体力, 元気 and, with a status read, 集中 and 好調;
    `meant` is kept unless another card fits clearly better (under half its error).

    `gone`: the names that left the hand, when the turn went on and the hand shows it. The card meant left:
    it was played, whatever the numbers say (21 of the 25 in-turn misplays the traces logged before
    2026-12-10 named a card still in the hand while the one meant had left). Otherwise only a card that left
    is a candidate."""
    if meant == sim.REST or sim.is_drink_action(meant) or (gone and pre.cards[meant].name in gone):
        return meant

    def err(x: int) -> float:
        s = pre.copy()
        rng = random.Random(0)
        sim.apply(s, x, rng)
        for _ in range(steps):
            sim.end_turn(s, rng)
        e = 0.0
        if hud.get("score") is not None and hud["score"] >= pre.score:   # a score never drops: else a misread
            e += 4 * abs(s.score - hud["score"]) / max(100, abs(hud["score"] - pre.score))
        if hud.get("hp") is not None:
            e += abs(s.stamina - hud["hp"])
        if hud.get("genki") is not None:
            e += abs(s.genki - hud["genki"]) / 2
        if st is not None:
            e += abs(s.focus - (st.get("集中", {}).get("n") or 0)) / 2
            e += abs(s.good - (st.get("好調", {}).get("turns") or st.get("好調", {}).get("n") or 0))
        return e

    names = {pre.cards[meant].name}
    cands = []
    for x in pre.hand:
        if pre.cards[x].name not in names and sim.playable(pre, x) and (not gone or pre.cards[x].name in gone):
            names.add(pre.cards[x].name)
            cands.append(x)
    if not cands:
        return meant
    base = err(meant)
    best = min(cands, key=err)
    return best if err(best) < 0.5 * base else meant


# ───────────────────────────── playing ─────────────────────────────

def battle_skip_button(v: View) -> El | None:
    """Only an unambiguous, enabled SKIP on the current battle screen can end a turn."""
    if v.dialog or is_turn_end_modal(v):
        return None
    matches = [e for e in v.elements if e.kind in ("button", "text", "icon")
               and e.state not in ("disabled", "dim") and norm(e.text).upper() == "SKIP"]
    return matches[0] if len(matches) == 1 else None


async def tap_battle_skip(r: Run) -> None:
    from gk.agent.actions import Failed

    v = await r._scene(lambda scene: battle_skip_button(scene) is not None, "a visible battle SKIP", 20.0)
    button = battle_skip_button(v)
    if button is None:
        raise Failed("battle SKIP is unavailable or ambiguous")
    # A separate ターン終了 prompt is handled by wait_ready after the screen changes.
    await r.tap(button, "end this turn (SKIP)")


def is_turn_end_modal(v: View) -> bool:
    """Whether the in-battle `ターン終了` / PP-OCR `夕ーン終了` confirm modal is open."""
    for e in v.elements:
        t = norm(fix_ocr(e.text))
        if not t:
            continue
        if t in ("ターン終了", "夕ーン終了"):
            return True
        if e.kind == "dialog" and ("ターン終了" in t or "夕ーン終了" in t):
            return True
        if any(p in t for p in _TURN_END_CONFIRM_PHRASES):
            return True
    return False


def _has_active_lesson_hud(v: View) -> bool:
    """Whether active in-lesson HUD cues (`残りターン`, `CLEARまで`, `172 CLEARIで`, top target counter) are visible."""
    for e in v.elements:
        t = norm(fix_ocr(e.text))
        if not t:
            continue
        if any(w in t for w in ("残りターン", "残ターン", "CLEARまで", "PERFECTまで")):
            return True
        if _LESSON_TARGET_HUD_RE.search(t):
            return True
        tu = t.upper()
        if ("CLEAR" in tu or "PERFECT" in tu) and e.centre[1] < 0.22:
            return True
    return False


def _has_standalone_result_banner(v: View, word: str) -> bool:
    """Whether `v` displays a standalone `PERFECT` or `CLEAR` result banner (never a top target counter
    or countdown/OCR-garbled `172 CLEARIで` / `CLEARまで`)."""
    target = word.upper()
    for e in v.elements:
        if e.kind not in ("icon", "button", "text"):
            continue
        t = norm(fix_ocr(e.text))
        if not t:
            continue
        if e.box[1] < 0.20 or e.centre[1] < 0.22:
            continue
        if _LESSON_TARGET_HUD_RE.search(t) or re.search(r"\d|まで|で", t):
            continue
        tu = t.upper()
        if target in tu and re.fullmatch(r"[A-Z!！.\s]+", tu):
            return True
    return False


def lesson_over(v: View) -> bool:
    """Whether `v` is a produce lesson or exam completion screen (explicit markers or standalone PERFECT/CLEAR)."""
    if v.find("SKIP") or is_turn_end_modal(v) or _has_active_lesson_hud(v):
        return False
    for e in v.elements:
        t = norm(fix_ocr(e.text))
        if not t:
            continue
        if any(m in t or m in t.upper() for m in LESSON_OVER_MARKERS):
            return True
    return _has_standalone_result_banner(v, "PERFECT") or _has_standalone_result_banner(v, "CLEAR")


def battle_over(v: View) -> bool:
    """The final ranking (a pass shows 「N位」 and 次へ, a fail 不合格), CLEAR/PERFECT, or lesson end screen."""
    if is_turn_end_modal(v):
        return False
    ranking = sum(bool(re.search(r"\d[\d,]*\s*[Pp]t", norm(e.text))) for e in v.elements) >= 3
    if ranking or v.find("不合格") or v.find("一覧に戻る") or v.find("再挑戦"):
        return True
    return lesson_over(v)


async def empty_hand(r: Run, *, frame=None) -> bool:
    f = frame if frame is not None else await r.frame()
    with clock(r).span("ocr"):
        scene = await asyncio.to_thread(_read_ocr_only, r.service.reader, f)
    return any("手札" in norm(e.get("text") or "") and "0枚" in norm(e["text"]) for e in scene["elements"])


TAP_GAP = 0.55  # from the tap that selects a card to the tap that plays it
LIFT_WAIT = 1.2  # the most the playing tap waits for the selected card's title read
SKIP_BACK = 2.0  # wait_ready: how long SKIP may take to come back after a normal play before full scene OCR
SKIP_BACK_CHOICE = 0.8  # faster fallback when a choice-point card, pile drink, SKIP modal, or popup tap may open a modal
SKIP_ANIMATION = 2.0  # the same after a full read that found nothing to answer
HUD_PIXEL_STABLE_THRESHOLD = 1.5  # mean abs diff/255 matching _wait_hand_still's proven stillness threshold
RESULT_FRAME_STABLE_THRESHOLD = 0.4  # mean abs diff/255 for post-battle result frame-gate stability


def _frame_roi_diff(
    prev: np.ndarray,
    cur: np.ndarray,
    roi: tuple[int, int, int, int] | None = None,
) -> float | None:
    """Mean absolute pixel diff between `prev` and `cur` (optionally cropped to `(x, y, w, h)`)."""
    if not (isinstance(prev, np.ndarray) and isinstance(cur, np.ndarray)
            and prev.ndim == 3 and prev.shape == cur.shape):
        return None
    if roi is not None:
        x, y, w, h = roi
        h_img, w_img = prev.shape[:2]
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > w_img or y + h > h_img:
            return None
        prev = prev[y:y + h, x:x + w]
        cur = cur[y:y + h, x:x + w]
    if prev.size == 0:
        return None
    if prev.dtype == np.uint8 and cur.dtype == np.uint8 and prev.shape[2] == 3:
        m = cv2.mean(cv2.absdiff(prev, cur))
        return float((m[0] + m[1] + m[2]) / 3.0)
    return float(np.abs(prev.astype(np.int16) - cur.astype(np.int16)).mean())


async def _wait_frame_stable(
    r: Run,
    *,
    limit: float = 4.0,
    poll: float = 0.2,
    threshold: float = RESULT_FRAME_STABLE_THRESHOLD,
    consecutive: int = 2,
) -> bool:
    """Poll cheap `r.frame()` until `consecutive` frame pairs have mean diff < `threshold`.

    Falls through immediately (returns False) if `r.frame` is unavailable or returns non-ndarray frames.
    """
    if not hasattr(r, "frame") or limit <= 0:
        return False
    end = time.monotonic() + limit
    prev = await r.frame()
    if not (isinstance(prev, np.ndarray) and prev.ndim == 3):
        return False
    calm = 0
    while time.monotonic() < end:
        rem = end - time.monotonic()
        await nap(r, min(poll, rem))
        cur = await r.frame()
        diff = _frame_roi_diff(prev, cur)
        if diff is None:
            return False
        if diff < threshold:
            calm += 1
            if calm >= consecutive:
                return True
        else:
            calm = 0
        prev = cur
    return False


def tooltip_box(frame: np.ndarray) -> tuple[int, int] | None:
    """Vertical extent of the detected detail panel above a lifted card."""
    panel = battle_targets.tooltip(frame)
    return (panel[1], panel[1] + panel[3] - 1) if panel else None


async def _card_motion(
    r: Run,
    x: float,
    *,
    drag_name: str | None = None,
    names: list[str] | None = None,
) -> tuple[float, float]:
    """Read the hand again before a drag, which has no intervening title confirmation."""
    from gk.agent.actions import Failed

    if drag_name is not None:
        hud = await read_hud(r, names if names is not None else CATALOGUE)
        if not hud["skip"] or hud["select"] or not any(
                name_key(n) == name_key(drag_name) and abs(cx - x) < 30 for n, cx in hud["hand"]):
            raise Failed("drag target not confirmed in current hand")
        frame = hud["frame"]
    else:
        frame = await r.frame()
    for attempt in range(4):
        row = battle_targets.card_row(frame)
        if (row and not battle_targets.tooltip(frame) and 0 <= x < frame.shape[1]
                and (battle_targets.dial(frame) or lesson_boxes(frame))):
            break
        if drag_name is not None or attempt == 3:
            raise Failed("unselected card row not located")
        # After a dismissal the old tooltip can linger on a single capture.
        # A lift still requires separate title verification before play.
        await asyncio.sleep(.15)
        frame = await r.frame()
    top, bottom = row
    return (top + bottom) / 2, top - 1.5 * (bottom - top)


_SELECT_STANDALONE_RE = re.compile(r"SELE[A-Z0-9!]{1,2}")
_SELECT_SUFFIX_RE = re.compile(r"(SELEC[T1I!])$")
_SELECT_PREFIX_RE = re.compile(r"^(SELEC[T1I!])")
_SELECT_MARKER_WIDTH_RATIO = 0.16


def _select_marker_centre(el: El, w: int, h: int, panel_width: float) -> tuple[float, float] | None:
    """Return `(cx_px, cy_px)` of the `SELECT` marker for standalone or adjacent-card-merged OCR boxes."""
    if el.kind == "tile" or not el.text:
        return None
    token = norm(el.text).upper()
    cy_px = el.centre[1] * h
    if _SELECT_STANDALONE_RE.fullmatch(token):
        return el.centre[0] * w, cy_px
    raw = unicodedata.normalize("NFKC", fix_ocr(el.text)).strip().upper()
    suffix = _SELECT_SUFFIX_RE.search(raw)
    has_suffix = bool(
        suffix
        and suffix.start() > 0
        and not (raw[suffix.start() - 1].isascii() and raw[suffix.start() - 1].isalpha())
    )
    prefix = _SELECT_PREFIX_RE.search(raw)
    has_prefix = bool(
        prefix
        and prefix.end() < len(raw)
        and not (raw[prefix.end()].isascii() and raw[prefix.end()].isalpha())
    )
    if has_suffix == has_prefix:
        return None
    bx, _, bw, _ = el.box
    left_px = bx * w
    width_px = bw * w
    marker_w = min(width_px, _SELECT_MARKER_WIDTH_RATIO * panel_width)
    cx_px = (left_px + width_px - marker_w / 2) if has_suffix else (left_px + marker_w / 2)
    return cx_px, cy_px


def selected_label(frame, view: View, x: float, meant: str) -> tuple[int, int] | None:
    """Validate SELECT and the intended title together when the marker blends into the stage."""
    panel = battle_targets.tooltip(frame)
    bag = pile_scan.inventory_button(frame)
    if not panel or not bag or view.dialog:
        return None
    left, top, width, height = panel
    h, w = frame.shape[:2]
    titles = [e for e in view.elements if _card_titles_match(e.text, meant)
              and left < e.centre[0]*w < left + width and top < e.centre[1]*h < top + .10*width]
    markers = [
        pt for e in view.elements
        if (pt := _select_marker_centre(e, w, h, width)) is not None
    ]
    if len(titles) != 1 or len(markers) != 1:
        return None
    cx_px, cy_px = markers[0]
    if abs(cx_px - x) >= .15*width or not .09*width < bag[1] - cy_px < .22*width or cy_px <= top + height:
        return None
    return round(cx_px), round((top + height + cy_px)/2)


async def _confirm_lift(r: Run, x: float, meant: str = "") -> None:
    from gk.agent.actions import Failed

    target = None
    for attempt in range(4):
        f = await r.frame()
        target = battle_targets.selected_card(f, x)
        if target:
            break
        if attempt >= 2 and meant:
            ts = time.time()
            with clock(r).span("ocr"):
                raw = await asyncio.to_thread(r.service.reader, f)
            view = View.parse({"ts": ts, **raw})
            target = selected_label(f, view, x, meant)
            if target:
                break
        if attempt < 3:
            await nap(r, 0.14)
    if not target and meant:
        f = await r.frame()
        ts = time.time()
        with clock(r).span("ocr"):
            raw = await asyncio.to_thread(r.service.reader, f)
        view = View.parse({"ts": ts, **raw})
        target = selected_label(f, view, x, meant)
    if not target:
        raise Failed("cannot confirm the selected card marker and detail panel")
    await r.poke(*target)


def _has_lifted_ui(frame) -> bool:
    """Whether `frame` shows a lifted card tooltip or orange selection marker."""
    return isinstance(frame, np.ndarray) and (
        battle_targets.tooltip(frame) is not None
        or battle_targets.selected_card(frame, None) is not None
    )


async def _deselect_lift(r: Run) -> None:
    from gk.agent.actions import Failed

    # A temporary animation can obscure the skip label on the first frame.
    # Read again before any input. A disappearing tooltip means there is no
    # longer a selected card to clear. Never repeat a sent dismissal.
    for _ in range(5):
        hud = await read_hud(r, CATALOGUE)
        if hud["skip"] and hud.get("deselect"):
            if hud.get("select") or _has_lifted_ui(hud["frame"]):
                await r.poke(*hud["deselect"])
            return
        if getattr(r,"road_produce",False) and hud.get("frame") is not None:
            stamp = time.time()
            frame = await r.frame()
            with clock(r).span("ocr"):
                raw = await asyncio.to_thread(r.service.reader, frame)
            v = View.parse({**raw, "ts":stamp})
            skip = battle_skip_button(v)
            panel = battle_targets.tooltip(frame)
            if skip and panel and not v.dialog and not is_turn_end_modal(v) and panel[1] > 0:
                center_x=panel[0]+panel[2]//2
                center_y=round(min(panel[1],skip.box[1]*frame.shape[0])*.6)
                await r.poke(center_x,center_y)
                return
        await asyncio.sleep(.15)
    raise Failed("no unobstructed battle stage for deselection")


async def drag_card(r: Run, x: float, y0: float, y1: float,
                    steps: int = 16, duration: float = 0.32,
                    press_hold: float = 0.04, release_hold: float = 0.05) -> None:
    """Play a hand card by dragging it straight up from `(x, y0)` into the stage play zone `(x, y1)`.

    Uses a brief `press_hold` after `down` (so Unity's EventSystem registers `OnPointerDown` on a rendered
    frame before `OnBeginDrag` begins), smooth interpolated `move` steps, and a brief `release_hold` before
    `up` (so the final play-zone position is processed before `OnEndDrag`/`OnPointerUp`, without triggering
    a long-hold cancel). Works identically on Android ADB (scrcpy touch drag) and DMM PC (XTest mouse drag)."""
    await r.poke(x, y0, "down")
    if press_hold > 0:
        await nap(r, press_hold)
    n = max(2, int(steps))
    dt = max(0.01, float(duration) / n)
    for i in range(1, n + 1):
        await nap(r, dt)
        my = y0 + (y1 - y0) * (i / n)
        await r.poke(x, my, "move")
    if release_hold > 0:
        await nap(r, release_hold)
    await r.poke(x, y1, "up")


def lift_verdict(title: str | None, meant: str, names: list[str]) -> str:
    """Whether the selected card's title read is the card meant: "ok", "wrong" (clearly another card of the
    deck) or "unknown" (no read, no deck name, or only a + apart: the two are taken as one, as before)."""
    if not title:
        return "unknown"
    # OCR may drop a leading stroke in the short hand label, double `+`, or drop/misread
    # decorative title symbols (`♡`, `♪`, ...). Keep upgrade levels and distinct cards strict.
    if _card_titles_match(title, meant):
        return "ok"
    norm_title = ocr_norm.collapse_double_plus(name_key(title))
    norm_meant = ocr_norm.collapse_double_plus(name_key(meant))
    got, score = best_name(norm_title, names)
    if got is None:
        return "unknown"
    if _card_titles_match(got, meant) or name_key(got) == norm_meant:
        return ("ok" if norm_title.endswith("+") == norm_meant.endswith("+")
                and not norm_title.endswith("++") else "unknown")
    if name_key(got).rstrip("+") == norm_meant.rstrip("+") or _card_titles_match(got.rstrip("+"), meant.rstrip("+")):
        return "unknown"
    mine = SequenceMatcher(None, norm_title, norm_meant).ratio()
    return "wrong" if score >= 0.7 and mine < score - 0.15 else "unknown"


def verified_variant(meant, title, deck):
    """Only an exact title for the same base and an owned variant permits a replan."""
    found = resolve.rules_canonical("card", ocr_norm.collapse_double_plus(name_key(title or "")))
    expected = resolve.card_key(meant)
    if (found and found != expected and found.removesuffix("+") == expected.removesuffix("+")
            and found in {resolve.card_key(n) for n in deck}):
        return found
    return None


def resolve_tooltip_card(title: str | None, names: list[str], catalogue: list[str]) -> str | None:
    """Resolve a crisp lifted-card tooltip title to a canonical card name, preferring deck `names`."""
    if not title:
        return None
    deck_got, deck_score = best_name(title, names, 0.7)
    cat_got, cat_score = best_name(title, catalogue, 0.7)
    if deck_got is not None and cat_got is not None:
        if name_key(deck_got).rstrip("+") == name_key(cat_got).rstrip("+"):
            return deck_got
        return cat_got if cat_score > deck_score + 0.05 else deck_got
    return deck_got or cat_got


def _slot_observation(verified_slots, prior, hud):
    """Bind temporary OCR corrections to one complete, unmodified observation."""
    if verified_slots and not same_battle_decision(prior, hud):
        verified_slots.clear()
    return dict(hud, hand=list(hud["hand"]))


def apply_verified_slots(
    hand: list[tuple[str, float]],
    verified_slots: list[tuple[float, str]],
    tol: float = 35.0,
) -> list[tuple[str, float]]:
    """Override blurry hand-row OCR labels with crisp lifted-tooltip identities verified this turn."""
    if not hand or not verified_slots:
        return hand
    out = list(hand)
    used = set()
    for vx, verified in verified_slots:
        matches = [i for i, (_, x) in enumerate(hand) if abs(x-vx) <= tol]
        if len(matches) != 1 or matches[0] in used:
            return list(hand)
        i = matches[0]
        used.add(i)
        out[i] = (verified, hand[i][1])
    return out


def record_verified_slot(
    verified_slots: list[tuple[float, str]],
    x: float,
    card_name: str,
    tol: float = 35.0,
) -> None:
    """Remember a tooltip-verified `(x, card_name)` for the current turn, replacing any prior entry near `x`."""
    verified_slots[:] = [(vx, vn) for vx, vn in verified_slots if abs(vx - x) > tol]
    verified_slots.append((float(x), card_name))


def record_lift_observation(r: Run, f, payload: dict, meant: str, x: float) -> None:
    """Preserve the failed preview itself, before any further input or animation."""
    if not getattr(r, "road_produce", False) or not getattr(r, "road_trace", None):
        return
    try:
        path = r.service.cfg.data / "road" / "traces" / Path(r.road_trace).name
        stem = path.stem + f".lift-{time.time_ns()}"
        path.with_name(stem + ".json").write_text(json.dumps(
            {"meant": meant, "slot_x": x, "scene": payload}, ensure_ascii=False))
        cv2.imwrite(str(path.with_name(stem + ".jpg")), f)
        log.info("saved unverified preview %s", stem)
    except (OSError, TypeError, cv2.error):
        log.warning("cannot save preview evidence", exc_info=True)


def unchanged_unselected_hand(hud: dict, fresh: dict, meant: str) -> float | None:
    """A retry requires an unchanged, unselected hand and complete resources."""
    if bool(hud.get("lesson_dial")) != bool(fresh.get("lesson_dial")):
        return None
    if not fresh.get("lesson_dial") and any(hud.get(k) is None or hud[k] != fresh.get(k) for k in ("type", "mult")):
        return None
    if (hud.get("hand_partial") or fresh.get("hand_partial") or fresh.get("select") or not fresh.get("skip")
            or any(hud.get(k) is None or hud[k] != fresh.get(k) for k in ("turns_left", "hp", "score", "genki"))
            or [resolve.card_key(n) for n, _ in fresh["hand"]] != [resolve.card_key(n) for n, _ in hud["hand"]]):
        return None
    slots = [x for n, x in fresh["hand"] if resolve.card_key(n) == resolve.card_key(meant)]
    return slots[0] if len(slots) == 1 else None


def recovered_lift_x(frame, view, hand, meant, title):
    """Resolve a title from an independently marked, uniquely named lifted card.

    A grouped row can put the tapped point near the right edge of the label.
    Use the actual marker centre, never the previous box, to confirm the card.
    """
    if view.dialog or not battle_skip_button(view):
        return None
    marker = battle_targets.selected_card(frame, None)
    panel = battle_targets.tooltip(frame)
    if not marker or not panel:
        return None
    key = _norm_card_key(meant)
    options = [_norm_card_key(n) for n, _ in hand]
    if options.count(key) != 1 or title and resolve.rules_canonical("card", ocr_norm.collapse_double_plus(title)) not in (None, key):
        return None
    x = marker[0]
    if selected_label(frame, view, x, meant):
        return x
    left, top, w, _ = panel
    height, width = frame.shape[:2]
    from gk.agent import trained_hand
    titles = [
        e.text for e in view.elements if e.kind in ("text", "button")
        and left < e.centre[0]*width < left+w and top < e.centre[1]*height < top+.10*w
        and not trained_hand.is_title_cost_badge(e.text, e.centre[0]*width, left, w)
    ]
    if len(titles) != 1 or not titles[0].strip():
        return None
    observed = _norm_card_key(titles[0])
    if resolve.rules_canonical("card", ocr_norm.collapse_double_plus(titles[0])) not in (None, key) or observed.endswith("+") != key.endswith("+"):
        return None
    if _card_titles_match(titles[0], meant):
        meant_xs = [cx for n, cx in hand if _norm_card_key(n) == key]
        if len(meant_xs) == 1 and abs(x - meant_xs[0]) < 0.20 * w:
            return x
    strip = [e for e in view.elements if e.kind in ("text", "button", "icon")
             and abs(e.centre[0]*width-x) < .14*w and e.centre[1]*height > marker[1]
             and _norm_card_key(e.text) == key]
    match, similarity = best_name(observed, options)
    if (len(strip) == 1 and match == key and similarity >= .85
            and all(similarity - SequenceMatcher(None, name_key(observed), name_key(n)).ratio() >= .1
                    for n in options if n != key)):
        return x
    return None


_TURN_PILL_RE = re.compile(r"残りターン数\s*(\d+)")


def _turns_left_matches(fresh: dict, view: View, expected: int | None) -> bool:
    """Confirm `fresh` is still on `expected` turns_left, corroborating from `view` only when `fresh` missed it."""
    if expected is None:
        return False
    observed = fresh.get("turns_left")
    if observed is not None:
        return observed == expected
    seen = {
        int(m.group(1))
        for e in view.elements
        if e.kind in ("button", "text")
        and e.centre[1] < 0.15
        and e.text
        and (m := _TURN_PILL_RE.search(norm(e.text))) is not None
    }
    return len(seen) == 1 and next(iter(seen)) == expected


async def _checked_selection(r, x, meant, catalogue, deck, slots, lifts, hud, names):
    """Verify the initial lift and one swallowed-input retry through the same path.

    A changed variant is never a play. Correct only the observed hand slot
    and ask the caller to rank again. A battle enhancement is not inventory.
    """
    from gk.agent.actions import Failed
    from gk.agent.exam_resume import preview, tooltip_titles

    for attempt in range(2):
        verdict, title = await select_card(r, x, meant, catalogue)
        lifts.append([round(x), title, verdict])
        if verdict != "unknown":
            return x, verdict, title
        fresh = await read_hud(r, names)
        frame = fresh["frame"]
        with clock(r).span("ocr"):
            raw = {"ts": time.time(), **await asyncio.to_thread(r.service.reader, frame)}
        record_lift_observation(r, frame, raw, meant, x)
        view = View.parse(raw)
        if view.dialog or is_turn_end_modal(view):
            raise Failed("a dialog interrupted card verification")
        evidence = preview(frame, view, deck)
        if not evidence and (panel := battle_targets.tooltip(frame)):
            titles = tooltip_titles(frame, view, panel)
            title_key = _norm_card_key(title) if title else (next(iter(titles)) if len(titles) == 1 else "")
            if (title_key and title_key in titles
                    and battle_targets.selected_card(frame, x)
                    and (title_key in {resolve.card_key(n) for n in deck}
                         or title_key.removesuffix("+") == resolve.card_key(meant).removesuffix("+"))):
                evidence = (title_key, x)
        if evidence and (not title or _norm_card_key(title) == evidence[0]):
            variant = verified_variant(meant, evidence[0], [*deck, evidence[0]])
            if variant:
                tolerance = .06 * frame.shape[1]
                if (abs(evidence[1]-x) >= tolerance
                        or sum(abs(cx-evidence[1]) < tolerance for _, cx in hud["hand"]) != 1
                        or not battle_targets.selected_card(frame, x)
                        or any(abs(vx-x) < tolerance for vx, _ in slots)
                        or not fresh.get("skip") or not fresh.get("deselect")
                        or fresh.get("turns_left") != hud.get("turns_left")):
                    from gk.agent.trained_hand import CardReadMismatch
                    raise CardReadMismatch(meant,x,f"ambiguous or conflicting variant for {meant}")
                await r.poke(*fresh["deselect"])
                await nap(r, .45)
                record_verified_slot(slots, x, variant)
                await r.step(f"verified {variant} instead of {meant}, re-ranking this hand")
                return x, "replan", variant
        if _turns_left_matches(fresh, view, hud.get("turns_left")) and (slot := recovered_lift_x(
                frame, view, hud["hand"], meant, title)) is not None:
            lifts.append([round(slot), meant, "ok"])
            return slot, "ok", meant
        if not title and selected_label(frame, view, x, meant):
            lifts.append([round(x), meant, "ok"])
            return x, "ok", meant
        retry_x = unchanged_unselected_hand(hud, fresh, meant)
        if (attempt or title or retry_x is None or view.find("SELEC")
                or battle_targets.tooltip(frame) or battle_targets.selected_card(frame, None)):
            return x, verdict, title
        x = retry_x


def exclude_mismatch(counts, decision, exc, recovery):
    """Count lifts across hand changes. Repeated failed effect reads need no second lift."""
    from gk.agent.trained_hand import UnreadablePreview

    turn = decision[0]
    key = (turn, exc.name, decision, recovery)
    counts[key] += 1
    if sum(n for (t, *_), n in counts.items() if t == turn) > 4:
        raise exc
    return recovery == "exclude" and (counts[key] >= 2 or isinstance(exc, UnreadablePreview))


async def reconsider_exam_lift(r, names, before, x):
    """A missing or unsupported tooltip must not become a play, including an upgraded variant."""
    from gk.agent.actions import Failed

    async def _dismiss_lifted() -> str:
        frame = await r.frame()
        panel = battle_targets.tooltip(frame)
        selected = battle_targets.selected_card(frame, None)
        if not (panel or selected):
            return "none"
        if x is None or not panel or not battle_targets.selected_card(frame, x):
            live = await read_hud(r, names)
            if (not live.get("skip") or not live.get("deselect")
                    or not (live.get("select") or battle_targets.selected_card(live["frame"], None))
                    or not battle_targets.tooltip(live["frame"])
                    or any(live.get(k) is None or live[k] != before.get(k) for k in ("turns_left", "score", "hp"))):
                return "blocked"
        await _deselect_lift(r)
        return "dismissed"

    state = await _dismiss_lifted()
    if state == "blocked":
        return None
    try:
        after = await observe_late_hud(r, names, prior=before)
    except Failed as exc:
        # A delayed lift tap can open the tooltip after our initial frame check;
        # dismiss it once via the guarded stage anchor and re-observe cleanly.
        if state == "dismissed" or "incomplete or selected hand" not in str(exc):
            raise
        if await _dismiss_lifted() != "dismissed":
            raise
        after = await observe_late_hud(r, names, prior=before)
    if not after:
        return "replan"
    if same_battle_decision(before,after):
        return "exclude"
    if (not after.get("skip") or after.get("select") or after.get("hand_partial")
            or not after.get("hand") or not after.get("turns_left")
            or after.get("score") is None or after.get("hp") is None):
        return None
    if (after["turns_left"] == before.get("turns_left")
            and (before.get("score") is None or after["score"] >= before["score"])):
        # observe_late_hud already verified two agreeing frames. A different
        # card order, shifted hand, or delayed cost invalidates the old decision.
        return "replan"
    if (after.get("turns_left") and before.get("turns_left") and after["turns_left"]<before["turns_left"]
            or after.get("score") is not None and before.get("score") is not None
            and after["score"]>before["score"]):
        return "replan"
    return None


def settled_preview_decision(before: dict, first: dict, second: dict, meant: str) -> str | None:
    """A delayed hit invalidates the ranking, not the selected card."""
    if not before.get("lesson_dial") or before.get("score") is None:
        return None
    for row in (before, first, second):
        if (not row.get("lesson_dial") or row.get("hand_partial") or row.get("select")
                or not row.get("skip") or row.get("score") is None
                or any(before.get(k) is None or row.get(k) != before[k]
                       for k in ("turns_left", "hp", "genki"))
                or [resolve.card_key(n) for n, _ in row["hand"]]
                != [resolve.card_key(n) for n, _ in before["hand"]]):
            return None
    if (first["score"] != second["score"] or first["score"] < before["score"]
            or not any(resolve.card_key(n) == resolve.card_key(meant) for n, _ in second["hand"])):
        return None
    return "replan" if first["score"] > before["score"] else "refuse"


async def _read_lift_tooltip_title(
    r: Run,
    frame: np.ndarray,
    panel: tuple[int, int, int, int],
    timeout: float,
) -> str | None:
    """Read the title line from a detected lifted-card tooltip within `timeout` seconds."""
    from gk.agent import trained_hand

    if timeout <= 0:
        return None
    left, top, width, _ = panel
    title_box = (
        left + round(width * .03),
        top + round(width * .01),
        round(width * .86),
        round(width * .10),
    )
    task = asyncio.create_task(ocr_regions(r, frame, {"title": title_box}))
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if task in done and task.exception() is None:  # the title line only, not 「Mental」 under it
        return "".join(
            e["text"] for e in task.result()["title"]
            if e["box"][1] + e["box"][3] / 2 < top + .08 * width
            and not trained_hand.is_title_cost_badge(e["text"], e["box"][0] + e["box"][2] / 2, left, width)
        )
    if task not in done:
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return None


async def select_card(r: Run, x: float, meant: str, names: list[str]) -> tuple[str, str | None]:
    """Tap the card at x once: it lifts and opens its detail box. Read the box's title as soon as the box shows
    (a crop of the frame, one OCR call) and return (lift_verdict, the title read). On a transient `"unknown"`
    read, wait briefly for the tooltip pop-in/fade to settle and re-read once under the same fail-closed
    `lift_verdict`. Returns no sooner than TAP_GAP after the tap, the old wait between the two taps, so the
    playing tap comes no earlier than it did; a read still running at LIFT_WAIT is left to finish unused
    ("unknown")."""
    from gk.agent.actions import Failed

    try:
        y, _ = await _card_motion(r, x)
    except Failed:
        # An animated background can briefly merge into the dial or the bag,
        # or a preceding failed play may have left a card tooltip open.
        for _ in range(4):
            await nap(r, .12)
            fresh = await read_hud(r, names)
            frame = fresh["frame"]
            if (fresh.get("select") or _has_lifted_ui(frame)) and fresh.get("deselect"):
                await r.poke(*fresh["deselect"])
                await nap(r, .35)
                continue
            row = battle_targets.card_row(frame)
            if (row and fresh.get("skip") and not fresh.get("select") and not battle_targets.tooltip(frame)
                    and (battle_targets.dial(frame) or lesson_boxes(frame))):
                slots = [cx for n, cx in fresh["hand"] if resolve.card_key(n) == resolve.card_key(meant)
                         and abs(cx-x) < (row[1]-row[0])*.32]
                if len(slots) == 1:
                    x, y = slots[0], sum(row)/2
                    break
        else:
            raise
    await r.poke(x, y)
    t0 = time.monotonic()
    title = None
    panel = None
    while time.monotonic() - t0 < LIFT_WAIT:
        f = await r.frame()
        if (panel := battle_targets.tooltip(f)) is not None:
            title = await _read_lift_tooltip_title(r, f, panel, max(0.0, LIFT_WAIT - (time.monotonic() - t0)))
            break
        await asyncio.sleep(0.05)
    verdict = lift_verdict(title, meant, names)
    if panel is not None and verdict == "unknown" and (remaining := LIFT_WAIT - (time.monotonic() - t0)) > 0.05:
        await nap(r, min(0.15, remaining * 0.4))
        f2 = await r.frame()
        if (panel2 := battle_targets.tooltip(f2)) is not None:
            title2 = await _read_lift_tooltip_title(r, f2, panel2, max(0.0, LIFT_WAIT - (time.monotonic() - t0)))
            verdict2 = lift_verdict(title2, meant, names)
            if verdict2 != "unknown":
                verdict, title = verdict2, title2
            elif title2:
                title = title2
    if (rest := TAP_GAP - (time.monotonic() - t0)) > 0:
        await nap(r, rest)
    return verdict, title


def probe_xs(hand: list[tuple[str, float]], bands: list[float], tried: float, lifted: str | None,
             names: list[str]) -> list[float]:
    """Where else the card meant may sit after the tap at `tried` lifted another: first where the hand read put
    the card that lifted (the read swapped the two), then the other read positions and label strips (card_bands)
    by distance from `tried`; positions within 30 px of one already listed are dropped."""
    got = best_name(lifted or "", names)[0]
    swap = [x for n, x in hand if got and name_key(n) == name_key(got)]
    rest = sorted([x for _, x in hand] + list(bands), key=lambda x: abs(x - tried))
    out: list[float] = []
    for x in swap + rest:
        if abs(x - tried) > 30 and all(abs(x - y) > 30 for y in out):
            out.append(x)
    return out


async def landed(r: Run, names: list[str], sig: tuple) -> bool:
    """Whether a play went through: within ~4 s the hand or the turn differs from `sig`, a confirm popup
    shows, or the battle has ended."""
    with clock(r).phase("landed"):
        return await _landed(r, names, sig)


_default_landed = landed


async def _check_landed(r: Run, names: list[str], sig: tuple, *, is_skip: bool = False) -> bool:
    """Call `landed`, using stricter SKIP confirmation when `landed` is not monkeypatched."""
    if is_skip and landed is _default_landed:
        with clock(r).phase("landed"):
            return await _landed(r, names, sig, is_skip=True)
    return await landed(r, names, sig)


async def _landed(r: Run, names: list[str], sig: tuple, *, is_skip: bool = False) -> bool:
    end = time.time() + 4
    local = getattr(r, "_skip_local_trusted", True)  # the button's pixels end the 0.6 s wait early while trusted
    hand_changed_streak = 0
    while time.time() < end:
        if local:
            if (
                await skip_changes(r, 0.6, shown=False)
                and getattr(r, "_skip_local_trusted", False) is True
                and hasattr(r, "frame")
            ):
                await nap(r, 0.25 if is_skip else 0.08)
                follow = await r.frame()
                if isinstance(follow, np.ndarray) and follow.ndim == 3 and not _skip_visible(r, follow):
                    if not is_skip:
                        return True
                    # A transient camera cut (e.g. CLEAR celebration -> idle) can hide SKIP briefly even
                    # when the SKIP tap was swallowed. Confirm via HUD that SKIP actually left or the turn dropped.
                    hud = await read_hud(r, names)
                    if not hud["skip"]:
                        return True
                    tl = hud["turns_left"]
                    if tl is not None and sig[1] is not None and tl < sig[1]:
                        return True
                    local = False
                    continue
        else:
            await nap(r, 0.6)
        hud = await read_hud(r, names)
        if not hud["skip"]:
            return True  # an animation, a popup or the result: something happened
        local = local and _skip_visible(r, hud["frame"])
        if hud.get("select"):
            hand_changed_streak = 0
            continue
        # Only a real turn decrement counts as turns_left changing; a misread higher value (e.g. 3 → 17)
        # must never falsely mark a no-op tap as landed.
        tl = hud["turns_left"]
        if tl is not None and sig[1] is not None and tl < sig[1]:
            return True
        if [n for n, _ in hud["hand"]] != sig[0]:
            # While SKIP is still visible and turns_left did not drop, require two consecutive reads to agree
            # that the hand changed so a single-frame OCR flicker (e.g. dropping 覚醒) never skips drag retry.
            hand_changed_streak += 1
            if hand_changed_streak >= 2:
                return True
        else:
            hand_changed_streak = 0
    return False


MAX_SKIP_SWALLOWS = 2  # bounded mirror rollbacks when a SKIP tap left the same turn, hand, and HUD unchanged


def _skip_swallowed(tapped: tuple[str, list[str]] | None, hud: dict, pre: sim.State) -> bool:
    """Whether a settled HUD on the same turn proves a SKIP tap was swallowed: SKIP is still visible,
    the full hand matches pre-SKIP, and score/HP/genki all match the pre-SKIP state."""
    if not tapped or tapped[0] != "SKIP" or hud.get("hand_partial") or not hud.get("skip"):
        return False
    same_hand = Counter(n for n, _ in hud["hand"]) == Counter(tapped[1])
    return same_hand and all(
        hud.get(k) is None or hud[k] == v
        for k, v in (("score", round(pre.score)), ("hp", pre.stamina), ("genki", pre.genki))
    )


def played_nothing(tapped: tuple[str, list[str]] | None, hud: dict, pre: sim.State) -> bool:
    """The next read in the same turn shows the tap played no card: the hand read whole and as before, and
    the score, 体力 and 元気 as before the play (2026-12-10, リーリヤ stage 25 T19: その本、おもしろい？+ with
    体力 short only lifted; its SELECT label changed the hand read, so the play counted as landed, and
    which_landed put 叶えたい夢+ on the mirror 14 times in a row)."""
    if not tapped or tapped[0] == "SKIP" or tapped[0].startswith("drink:") or hud.get("hand_partial"):
        return False
    same_hand = Counter(n for n, _ in hud["hand"]) == Counter(tapped[1])
    return same_hand and all(hud.get(k) is None or hud[k] == v for k, v in
                             (("score", round(pre.score)), ("hp", pre.stamina), ("genki", pre.genki)))


REFUSALS = re.compile(r"体力が不足|不足しています|使用できません|使用条件|条件を満たしていません")
MAX_REFUSED = 3  # cards the game refused in one decision before the turn is ended with SKIP


def refusal_reason(texts: list[str]) -> str | None:
    """The game's message why a card did not play (「体力が不足しています」, a condition text), from the
    texts read off the frame after the playing tap, or None."""
    for t in texts:
        if REFUSALS.search(norm(t)):
            return norm(t)
    return None


async def read_refusal(r: Run) -> str | None:
    """A refusal message on the frame now (the middle of the screen, where the game's notices show)."""
    try:
        f = await r.frame()
        with clock(r).span("ocr"):
            scene = await asyncio.to_thread(_read_ocr_only, r.service.reader, f)
    except Exception:
        return None
    return refusal_reason([e["text"] for e in scene["elements"] if e.get("text")])


def drop_refused(s: sim.State, stats: dict, refused: dict[str, str]) -> list[str]:
    """Take the cards the game refused this decision out of the search's root actions (`stats`, in place),
    so the best is picked among the others; the names dropped. The rollouts below the root still model the
    card as the engine sees it: the refusal is only known for this decision."""
    out = []
    for x in [x for x in stats if x != sim.REST and action_name(s, x) in refused]:
        del stats[x]
        for extra in (getattr(stats, "value", None), getattr(stats, "samples", None)):
            if extra and x in extra:
                del extra[x]
        out.append(action_name(s, x))
    return out


def _reconcile_refused_status(m: Mirror, a: int, st_obs: dict[str, dict] | None) -> list[str]:
    """Corroborate status-popup readings when the game refuses card `a` for unmet conditions.

    `observed_buff` refuses large downward overrides without external corroboration. A live game
    refusal proves `a` is currently unplayable; if applying unambiguous values from `st_obs` makes
    `sim.playable(m.s, a)` False, trust those readings and update `m.s` and `st_obs` in place."""
    if not st_obs or a == sim.REST or sim.is_drink_action(a) or a not in m.s.hand:
        return []
    if not sim.playable(m.s, a):
        return []
    diffs: list[tuple[str, str, int, dict]] = []
    for jp_name in ("好印象", "やる気", "集中", "好調", "絶好調"):
        attr = STATUS_NAMES[jp_name]
        info = st_obs.get(jp_name)
        if not isinstance(info, dict) or info.get("ambiguous"):
            continue
        val = traces.read_value(info, "turns" if attr in ("good", "perfect") else "n")
        if type(val) is not int or val < 0 or val == getattr(m.s, attr):
            continue
        diffs.append((jp_name, attr, val, info))
    if not diffs:
        return []
    idx = m.s.hand.index(a)
    chosen: list[tuple[str, str, int, dict]] = []
    for item in diffs:
        _, attr, val, _ = item
        probe = m.s.copy()
        setattr(probe, attr, val)
        if not sim.playable(probe, probe.hand[idx]):
            chosen.append(item)
    if not chosen:
        probe = m.s.copy()
        for _, attr, val, _ in diffs:
            setattr(probe, attr, val)
        if not sim.playable(probe, probe.hand[idx]):
            chosen = diffs
    changes: list[str] = []
    for jp_name, attr, val, info in chosen:
        cur = getattr(m.s, attr)
        setattr(m.s, attr, val)
        info["corroborated"] = True
        changes.append(f"{jp_name} {cur}→{val}")
    return changes


def _skip_shown_patch(patch: np.ndarray) -> bool:
    """Check SKIP button pixels on a `(40, 48, 3)` patch cropped at `(476, 592, 48, 40)`."""
    if patch.ndim != 3 or patch.shape[0] < 40 or patch.shape[1] < 48:
        return False
    for dy in range(0, 21, 4):
        row = patch[dy:20 + dy, :48].astype(np.int16)
        white = float((row.min(axis=2) > 200).mean())
        dark = float((row.max(axis=2) < 110).mean())
        if 0.65 < white < 0.85 and 0.05 < dark < 0.14:
            return True
    return False


def skip_shown(frame: np.ndarray) -> bool:
    """The SKIP button, by its text row (x 476–523, y 592–611 on DMM PC, shifted +10..+22 px down on
    Android cutout SafeArea): while it shows, those pixels are the same in every frame (white ~0.75–0.80,
    dark ~0.09–0.11), gone they are the stage or an animation. Only ever decides when to read, never what
    was read."""
    return _skip_shown_patch(frame[592:632, 476:524])


def _skip_patch_visible(patch: np.ndarray) -> bool:
    if patch.size == 0 or patch.ndim != 3:
        return False
    white = (patch.min(axis=2) > 200).mean()
    dark = (patch.max(axis=2) < 120).mean()
    return bool(.75 <= white <= .90 and .04 <= dark <= .12)


SKIP_CHANGES_POLL_S = 0.12
HAND_STILL_POLL_S = 0.10


async def _frame_part(r: Run, part: tuple[int, int, int, int]) -> np.ndarray:
    """Grab only `part` (x, y, w, h) when `r.frame` accepts `part=`; slice a full frame otherwise."""
    x, y, w, h = part
    try:
        patch = await r.frame(part=part)
    except TypeError:
        full = await r.frame()
        if not (isinstance(full, np.ndarray) and full.ndim == 3):
            return np.empty((0, 0, 3), np.uint8)
        return full[y:y + h, x:x + w]
    if not (isinstance(patch, np.ndarray) and patch.ndim == 3):
        return np.empty((0, 0, 3), np.uint8)
    if patch.shape[:2] == (h, w):
        return patch
    return patch[y:y + h, x:x + w]


def _skip_visible(r: Run, frame: np.ndarray) -> bool:
    if not getattr(r, "road_produce", False):
        return skip_shown(frame)
    region = battle_targets.skip_plate(frame)
    try:
        r._skip_region_cache = region
    except AttributeError:
        pass
    if region is None:
        return False
    x, y, w, h = region
    patch = frame[y:y+h, x:x+w]
    return _skip_patch_visible(patch)


async def skip_changes(r: Run, limit: float, shown: bool, *, poll: float = SKIP_CHANGES_POLL_S) -> bool:
    """Poll the cached plate in Produce, confirming changes against a fresh full-frame anchor."""
    end = time.monotonic() + limit
    produce = bool(getattr(r, "road_produce", False))
    while True:
        if not produce:
            patch = await _frame_part(r, (476, 592, 48, 40))
            if _skip_shown_patch(patch) == shown:
                return True
        else:
            cached_region = getattr(r, "_skip_region_cache", None)
            if cached_region is not None:
                patch = await _frame_part(r, cached_region)
                if _skip_patch_visible(patch) == shown:
                    if _skip_visible(r, await r.frame()) == shown:
                        return True
            elif _skip_visible(r, await r.frame()) == shown:
                return True
        rem = end - time.monotonic()
        if rem <= 0:
            return False
        await nap(r, min(poll, rem))


async def _wait_hand_still(r: Run, hold: float = 0.10, limit: float = 0.75, poll: float = HAND_STILL_POLL_S,
                           *, initial: np.ndarray | None = None) -> None:
    """Wait briefly until the hand label strip stops sliding before paying for `read_hud` OCR."""
    end = time.monotonic() + limit
    first = initial if initial is not None else await r.frame()
    if not (isinstance(first, np.ndarray) and first.ndim == 3):
        return
    region = battle_targets.hand_and_skip(first).get("hand")
    if not region:
        return
    x, y, w, h = region
    prev = first[y:y+h, x:x+w]
    still_since = time.monotonic()
    while time.monotonic() < end:
        rem = end - time.monotonic()
        await nap(r, min(poll, rem))
        cur = await _frame_part(r, region)
        diff = _frame_roi_diff(prev, cur)
        if diff is None:
            return
        if diff > HUD_PIXEL_STABLE_THRESHOLD:
            still_since = time.monotonic()
        elif time.monotonic() - still_since >= hold - 1e-9:
            return
        prev = cur


def choice_label(key) -> str:
    """An option key (sim.option_key) for the log: the card's name, or なし for none."""
    return "なし" if key is None else key[0]


def choice_tile(pre: sim.State | None, action: int | None, key) -> int | None:
    """Which tile of the 選択 popup is option `key` (sim.option_key) of playing `action` from `pre`: the
    tiles are the hand left after the play, in the hand's order (the mirror's hand order is the HUD's).
    None for "choose none"; 0 when the card is not there (or nothing is known)."""
    if key is None:
        return None
    if pre is None:
        return 0
    tiles = [i for i in pre.hand if i != action]
    return next((k for k, i in enumerate(tiles) if sim.option_key(pre, i) == key), 0)


def tile_answers(pre: sim.State, action: int, tapped: list) -> tuple:
    """The option keys the popup taps `tapped` (tile index, None for キャンセル) answered for playing `action`
    from `pre`: the inverse of choice_tile. A tile past the hand left matches no option (a uniform draw)."""
    left = [i for i in pre.hand if i != action]
    return tuple(None if k is None else sim.option_key(pre, left[k]) if k < len(left) else ("?", ())
                 for k in tapped)


SEMIFAST_ROLLOUTS = 16
STANDARD_ROLLOUTS = 64
EXAM_ROLLOUTS = 256
# POLICY[BATTLE-20] Enable exact endgame expectimax on the last 2 turns of live produce exams.
EXAM_ENDGAME_TURNS = 2
EXAM_RACE_SOLVER = f"race:endgame={EXAM_ENDGAME_TURNS}"
# POLICY[BATTLE-19] Route live Logic produce exams to 2-stage non-clairvoyant 2-ply expectimax.
LOGIC_EXAM_SOLVER = f"nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame={EXAM_ENDGAME_TURNS}"


def is_final_exam_battle(
    battle_spec: Mapping[str, Any] | None,
    stage_key: str | None = None,
    *,
    is_lesson: bool = False,
) -> bool:
    """Return True when this battle is the W18 / final produce exam (`final_exam` / `week == total_weeks`)."""
    if is_lesson:
        return False
    if stage_key == "produce-final":
        return True
    if not isinstance(battle_spec, Mapping):
        return False
    kind = str(battle_spec.get("kind") or "").strip().lower()
    if kind in ("final", "final_exam"):
        return True
    week = battle_spec.get("week")
    total_weeks = battle_spec.get("total_weeks") or 18
    if week is not None:
        try:
            return int(week) >= int(total_weeks)
        except (TypeError, ValueError):
            return False
    return False


def battle_search_rollouts(
    r: Run | None,
    battle_spec: Mapping[str, Any] | None,
    *,
    is_lesson: bool = False,
    stage_key: str | None = None,
) -> int | None:
    """Resolve per-decision `max_rollouts` for `play_battle`.

    Under `semifast` or `balanced` (`r.args["effort"]` or `GK_TERMINAL_EFFORT`), uses
    `EXAM_ROLLOUTS` (`r=256`) for live produce exams (Midterm & Final, i.e. `not is_lesson`)
    while keeping produce lessons fast at `SEMIFAST_ROLLOUTS` (`r=16`). Outside
    `semifast`/`balanced` (or for non-produce Idol Road battles where `battle_spec is None`),
    returns `None` (time-budgeted search) unless `r.args["max_rollouts"]` explicitly sets a
    positive rollout cap.
    """
    args = getattr(r, "args", None) or {}
    explicit = args.get("max_rollouts")
    if explicit is not None and str(explicit).strip() != "":
        try:
            val = int(explicit)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    effort = str(args.get("effort") or os.environ.get("GK_TERMINAL_EFFORT") or "").strip().lower()
    if effort in ("semifast", "balanced") and battle_spec is not None:
        kind = str(battle_spec.get("kind") or "").strip().lower() if isinstance(battle_spec, Mapping) else ""
        if not is_lesson and kind not in ("lesson", "oikomi"):
            return EXAM_ROLLOUTS
        return SEMIFAST_ROLLOUTS
    return None


def battle_search_solver(
    r: Run | None,
    battle_spec: Mapping[str, Any] | None,
    state: sim.State | None = None,
    *,
    is_lesson: bool = False,
    stage_key: str | None = None,
    plan: str | None = None,
) -> str | None:
    """Resolve per-battle `solver` for `play_battle`.

    Honors an explicit `r.args["solver"]` override; if `r.args["max_rollouts"]` sets a positive
    explicit rollout cap without a `solver` override, returns `None` (default `race`). Otherwise,
    under `effort in ("semifast", "balanced")` (`r.args["effort"]` or `GK_TERMINAL_EFFORT`) for
    live produce exams (`battle_spec is not None`, `not is_lesson`,
    `kind not in ("lesson", "oikomi")`):
    - Logic (`ロジック`) selects `LOGIC_EXAM_SOLVER` (`nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2`).
    - Sense/Anomaly (and other plans) select `EXAM_RACE_SOLVER` (`race:endgame=2`, using `r=256` on
      turns `>2` and the exact endgame solver on `rem_turns <= 2`).
    Lessons stay on `race` (`r=16`), and `lossless`/unset/Idol Road return `None`.
    """
    _ = stage_key
    args = getattr(r, "args", None) or {}
    explicit_solver = str(args.get("solver") or "").strip()
    if explicit_solver:
        return explicit_solver
    explicit_rollouts = args.get("max_rollouts")
    if explicit_rollouts is not None and str(explicit_rollouts).strip() != "":
        try:
            if int(explicit_rollouts) > 0:
                return None
        except (TypeError, ValueError):
            pass
    effort = str(args.get("effort") or os.environ.get("GK_TERMINAL_EFFORT") or "").strip().lower()
    if effort not in ("semifast", "balanced") or battle_spec is None or is_lesson:
        return None
    kind = str(battle_spec.get("kind") or "").strip().lower() if isinstance(battle_spec, Mapping) else ""
    if kind in ("lesson", "oikomi"):
        return None
    eff_plan = str(plan or "").strip()
    if not eff_plan and state is not None:
        eff_plan = search.plan_of(state)
    if not eff_plan and isinstance(battle_spec, Mapping):
        eff_plan = str(battle_spec.get("plan") or "").strip()
    if eff_plan == "ロジック":
        return LOGIC_EXAM_SOLVER
    return EXAM_RACE_SOLVER


def start_choice(
    m: Mirror,
    a: int,
    budget: float,
    goal: float | None,
    objective: str,
    *,
    max_rollouts: int | None = None,
    plan_weights=None,
    battle_policy: str | None = None,
) -> asyncio.Task | None:
    """decide_choice's race, started from the mirror before the play is tapped: the mirror does not change
    until the play has landed, so the race is the one decide_choice would run then, and it runs while the
    taps land (~1.5–2.5 s) instead of after. None for SKIP or any action without choice points."""
    if a == sim.REST:
        return None
    pre = m.s.copy()
    if not sim.choice_points(pre, a):
        return None
    kw: dict[str, Any] = {}
    if max_rollouts is not None:
        kw["max_rollouts"] = max_rollouts
    if plan_weights is not None:
        kw["plan_weights"] = plan_weights
    if battle_policy is not None:
        kw["battle_policy"] = battle_policy
    return asyncio.create_task(asyncio.to_thread(
        lambda: search.evaluate_choices(pre, a, budget, target=goal, objective=objective, **kw)))


async def settle_task(task: asyncio.Task | None, wait: bool = False) -> None:
    """Drop a side task: cancel it (`wait`: let it finish instead, e.g. a search in a thread, which cannot
    be cancelled and holds the search helpers) and swallow what it raised."""
    if task is None:
        return
    if not wait:
        task.cancel()
    await asyncio.wait([task])  # unlike `await task`, a cancel of the caller (Stop) still propagates
    if not task.cancelled():
        task.exception()  # retrieved: its result is not wanted


async def decide_choice(r: Run, m: "Mirror", a: int, stats: dict, budget: float, goal: float | None,
                        objective: str, job: asyncio.Task | None = None,
                        *, max_rollouts: int | None = None,
                        plan_weights=None, battle_policy: str | None = None) -> tuple:
    """Before the mirror plays `a`: if the play meets a choice point with more than one answer (e.g. the P
    item 「アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製」, or pile drinks), race
    every answer from the pre-play state with `budget` seconds each (search.evaluate_choices) and log
    「<what>: X (values …)」. The keys to force on the mirror (the play search's own best answer when there is
    nothing to race)."""
    forced = getattr(stats, "choices", {}).get(a, ())
    r.road_choice_rows = []
    if a == sim.REST:
        await settle_task(job, wait=True)
        return forced
    pre = m.s.copy()
    if not sim.choice_points(pre, a):
        await settle_task(job, wait=True)
        return forced
    with clock(r).span("think"), clock(r).phase("choice"):
        if job is None:
            job = start_choice(
                m, a, budget, goal, objective,
                max_rollouts=max_rollouts,
                plan_weights=plan_weights,
                battle_policy=battle_policy,
            )
        rows = await job if job is not None else []
    if not rows:
        return forced
    r.road_choice_rows = [f for f, *_ in rows]  # best first: pick_choice's fallback when none cannot be answered
    pts = sim.choice_points(pre, a, rows[0][0])
    what = {
        "copy_hand_bottom": "copy",
        "hold_pick": "hold",
        "hold_hand": "hold",
        "hand_pick": "tutor",
    }.get(pts[0][0] if pts else "", "choice")
    def fmt_val(m_val: float, v: float) -> str:
        if objective == "target":
            return f"{m_val:.0f}({v:.0%})" if math.isfinite(v) else f"{m_val:.0f}"
        return f"{v:.0f}"

    if sim.is_drink_action(a):
        top3 = ", ".join(
            f"#{i + 1} {'/'.join(choice_label(k) for k in f) or '-'}={fmt_val(m_val, v)} (n={n})"
            for i, (f, m_val, n, v) in enumerate(rows[:3])
        )
        log.info("%s %s top-3: %s", action_name(pre, a), what, top3)
    vals = ", ".join(f"{'/'.join(choice_label(k) for k in f) or '-'}={fmt_val(m_val, v)}"
                     for f, m_val, _, v in rows[:6])
    await r.step(f"{what}: {'/'.join(choice_label(k) for k in rows[0][0])} ({vals})")
    return rows[0][0]


_CHOICE_SETTLE_RETRIES = 3


def _is_choice_overlay(v: View) -> bool:
    """True when `v` shows the battle card-choice (`選択`) overlay."""
    return bool(v.find("選択されていません") or (v.find("選択") and v.find("キャンセル") and v.find("決定")))


async def _resolve_choice_button(
    r: Run,
    v: View,
    k: int,
    count: int,
    expected_names: list[str],
) -> El | None:
    """Resolve the target choice tile on `v`, retrying bounded fresh scenes if the overlay is still settling."""
    button = battle_targets.choice_button(v, k, count, expected_names=expected_names)
    if button is not None:
        return button
    scene_fn = getattr(r, "scene", None)
    if callable(scene_fn):
        for _ in range(_CHOICE_SETTLE_RETRIES):
            if not _is_choice_overlay(v):
                break
            r.tapped_at = max(float(getattr(r, "tapped_at", 0.0) or 0.0), time.time())
            v = await scene_fn()
            button = battle_targets.choice_button(v, k, count, expected_names=expected_names)
            if button is not None:
                return button
    tiles = [(e.text, tuple(round(x, 3) for x in e.box), e.state) for e in v.all("tile")]
    log.warning(
        "choice_button mismatch: k=%s count=%s expected=%s confirm=%s tiles=%s",
        k,
        count,
        expected_names,
        bool(v.find("決定", ("button",))),
        tiles,
    )
    return None


async def pick_choice(r: Run, v: View) -> None:
    """A card-choice popup (選択: 「手札を1枚まで選択し、山札の一番下に複製」): the choices are the small card
    tiles in a row under the popup's message, above the confirm button. Answers it as the mirror did when it played the card (`r.road_choices`,
    the choice points the play met, searched by `decide_choice`), so the game and the mirror agree: the
    card's tile then 決定, or キャンセル for none. Unverified layouts stop before any selection."""
    from gk.agent.actions import Failed

    pending = getattr(r, "road_choices", None) or []
    pre, action = getattr(r, "road_pre", (None, None))
    kind, key = (pending[0][0::2] if pending else ("", 0))
    if kind != "copy_hand_bottom" or pre is None:
        raise Failed("missing choice context or unverified choice layout")
    options = [i for i in pre.hand if i != action]
    if key is not None and key not in [sim.option_key(pre, i) for i in options]:
        raise Failed("requested card missing from choice context")
    expected_names = [sim.option_key(pre, i)[0] for i in options]
    k = choice_tile(pre, action, key)
    if k is None:
        # TODO(live): unconfirmed which button answers none. 決定 does nothing with no card picked, so キャンセル
        if b := v.find("キャンセル", ("button",)) or v.find("キャンセル"):
            await r.tap(b, "choose none (キャンセル)")
        await nap(r, 1.0)
        v = await r.scene()
        if not v.find("選択されていません"):
            if not v.find("SKIP") and (b := v.find("はい", ("button",)) or v.find("OK", ("button",))):
                await r.tap(b, "confirm choosing none")  # TODO(live): unseen whether none asks to confirm
            pending.pop(0)
            r.road_tapped = getattr(r, "road_tapped", []) + [None]
            return
        # POLICY[BATTLE-14] Use the highest ranked card when declining fails.
        alt = next((f for f in getattr(r, "road_choice_rows", []) if f and f[0] is not None), None)
        await r.step("キャンセル left the choice popup up: taking the best card instead", "warn")
        m = getattr(r, "road_mirror", None)
        if alt is None or m is None or alt[0] not in [sim.option_key(pre, i) for i in options]:
            raise Failed("choice cancellation failed without a verified alternative")
        k = choice_tile(pre, action, alt[0])
        button = await _resolve_choice_button(r, v, k, len(options), expected_names)
        if not button:
            raise Failed("choice row does not match the expected hand")
        m.s = pre.copy()
        m.s.forced, m.s.chosen = alt, ()
        sim.apply(m.s, action, m.rng)
        m.s.forced = ()
        r.road_choices, r.road_taken = list(m.s.chosen[1:]), tuple(m.s.chosen)
    else:
        button = await _resolve_choice_button(r, v, k, len(options), expected_names)
        if not button:
            raise Failed("choice row does not match the expected hand")
        pending.pop(0)
    r.road_tapped = getattr(r, "road_tapped", []) + [k]
    await r.tap(button, f"choose card {k + 1}")
    await nap(r, 0.8)
    v = await r.scene()
    confirm = v.find("決定", ("button",))
    if not confirm or confirm.state in ("disabled", "dim") or v.find("選択されていません"):
        raise Failed("choice confirmation not ready after selection")
    await r.tap(confirm, f"confirm the choice (tile {k + 1})")
    await nap(r, 1.0)


def hand_count(reads: list[dict]) -> int:
    """How many cards the settling reads of one hand saw between them: their card positions (x / 12, as in
    wait_ready's signature) pooled, positions one step apart counted as one card."""
    xs = sorted({round(x / 12) for h in reads for _, x in h["hand"]})
    return sum(1 for k, x in enumerate(xs) if k == 0 or x - xs[k - 1] > 1)


def counted(hud: dict, reads: list[dict]) -> dict:
    """`hud` with `hand_count` (hand_count over `reads`, at least the cards it holds) and `hand_partial` (the
    reads saw more cards than it holds)."""
    n = max(len(hud["hand"]), hand_count(reads))
    return {**hud, "hand_count": n, "hand_partial": n > len(hud["hand"])}


def same_battle_decision(a, b):
    """True only for a complete unselected HUD with matching resources, hand and slot ordering."""
    if not a or not b or any(x.get("select") or not x.get("skip") or x.get("hand_partial") for x in (a,b)):
        return False
    if any(a.get(k) is None or a.get(k)!=b.get(k) for k in ("turns_left","score","hp")):
        return False
    if any(a.get(k)!=b.get(k) for k in ("genki","type","mult")):
        return False
    if not a.get("hand") or len(a["hand"])!=len(b.get("hand") or []):
        return False
    width=b["frame"].shape[1] if b.get("frame") is not None else W
    return all(resolve.card_key(n)==resolve.card_key(m) and abs(x-y)<.035*width
               for (n,x),(m,y) in zip(a["hand"],b["hand"]))


async def lesson_contrast_hand(run, hud, names):
    """Read darkened card labels from the same detected hand row during late settlement."""
    frame = hud["frame"]
    region = lesson_boxes(frame).get("hand")
    if not region or battle_targets.tooltip(frame):
        return None
    enhanced = cv2.convertScaleAbs(frame, alpha=3, beta=-60)
    labels = (await ocr_regions(run, enhanced, {"row": (*region[:4], 3)}))["row"]
    hand = list(hud["hand"])
    width = frame.shape[1]
    known = {resolve.card_key(n) for n in names}
    for label in labels:
        name = _canonical_hand_card(label["text"], candidates=known)
        if not name or name not in known:
            continue
        x = label["box"][0] + label["box"][2]/2
        close = [(n, cx) for n,cx in hand if abs(cx-x) < .13*width]
        if close:
            if len(close) != 1 or resolve.card_key(close[0][0]) != name:
                return None
            hand.remove(close[0])
        hand.append((name, x))
    if len(hand) > min(5, len(hud["hand"])+1):
        return None
    return sorted(hand, key=lambda pair: pair[1])


async def observe_late_hud(r, names, *, prior=None, expected=None, preview=None, allow_empty=False):
    """Observe only. A late transition must never replay a card, confirm, SKIP or panel input."""
    from gk.agent.actions import Failed

    start = time.monotonic()
    deadline = start + 18
    last_ts = max(time.time(),getattr(r,"tapped_at",0) or 0)
    previous = None
    reason = "no fresh HUD"
    for _ in range(6):
        left = deadline-time.monotonic()
        if left<=0:
            break
        try:
            if hasattr(getattr(r,"service",None),"reader") and hasattr(r,"frame"):
                stamp = time.time()
                frame = await r.frame()
                with clock(r).span("ocr"):
                    raw = await asyncio.to_thread(r.service.reader, frame)
                scene = View.parse({**raw,"ts":stamp})
            else:
                scene=await r.scene(lambda v:v.ts>last_ts, "fresh battle transition",timeout=min(6,left))
        except Failed as exc:
            if not str(exc).startswith("waited "):
                raise
            previous=None
            reason="stale scene"
            continue
        if scene.ts<=last_ts or scene.ts<=(getattr(r,"tapped_at",0) or 0):
            previous=None
            reason="stale scene"
            continue
        last_ts=scene.ts
        if is_turn_end_modal(scene) or _is_drink_modal_view(scene) or pile_scan.card_panel(scene):
            previous=None
            reason="unresolved panel"
            continue
        if battle_over(scene):
            if expected is not None:
                raise Failed("battle ended while verifying the selected copy")
            return None
        if scene.dialog:
            previous=None
            reason="unresolved dialog"
            continue
        hud=await read_hud(r,names)
        if (getattr(r,"tapped_at",0) or 0)>=last_ts:
            previous=None
            reason="stale scene"
            continue
        if not hud.get("skip") or hud.get("select") or hud.get("hand_partial") or not hud.get("hand"):
            previous=None
            reason="incomplete or selected hand"
            continue
        missing=[
            field for field, ok in (
                ("turns_left", bool(hud.get("turns_left"))),
                ("score", hud.get("score") is not None),
                ("hp", hud.get("hp") is not None),
            )
            if not ok
        ]
        if missing:
            previous=None
            reason=f"incomplete HUD (missing {', '.join(missing)})"
            continue
        if hud.get("lesson_dial") and hasattr(getattr(r,"service",None),"reader"):
            aligned = await lesson_contrast_hand(r, hud, names)
            if aligned:
                hud["hand"] = aligned
        if hud.get("lesson_dial") and preview is not None:
            if preview[0]!=hud["turns_left"] or (preview[1] is not None and not any(
                    target and target-hud["score"]==preview[1] for target in
                    (r.road_lesson.get("clear_score"),r.road_lesson.get("perfect_score")))):
                previous=None
                reason="lesson count changed during preview"
                continue
        if same_battle_decision(previous,hud):
            if expected is not None and not same_battle_decision(expected,hud):
                reason="hand or resources changed after preview"
                previous=hud
                continue
            checks=counted(hud,[previous,hud])
            if not checks.get("hand_partial"):
                log.info("late HUD settled after %.2fs (%s)",time.monotonic()-start,
                         "same decision" if same_battle_decision(prior,hud) else "new observation")
                return checks
        previous=hud
        reason="hand not stable"
    raise Failed(f"battle observation unresolved without further input: {reason}")


def corroborated_hud(before, after):
    """A newly captured view confirms an exact, stable, unobstructed decision."""
    if before.get("lesson_dial") or after.get("lesson_dial"):
        return (all(h.get("lesson_dial") and h.get("exact_slots") and h.get("genki") is not None
                    for h in (before,after)) and same_battle_decision(before,after))
    return exam_observation.repeated_exam(before,after)


def _hud_roi_boxes(r, hud: dict, frame: np.ndarray) -> dict[str, tuple[int, int, int, int]] | None:
    """Dynamic HUD + hand ROI bounds for `frame`, from cached `read_hud` regions or layout detectors."""
    cached = getattr(r, "_hud_rois", None)
    if cached and cached[0] == id(frame) and cached[1]:
        return cached[1]
    if hud.get("lesson_dial"):
        raw = lesson_boxes(frame)
        return {k: tuple(reg[:4]) for k, reg in raw.items()} if raw else None
    layout = battle_targets.exam_regions(frame)
    if layout:
        return {k: tuple(reg[:4]) for group in layout for k, reg in group.items()}
    return None


def _hud_complete_for_pixel_confirm(r, hud: dict) -> bool:
    """Whether `hud` has every critical field cleanly read so identical follow-up pixels confirm stability."""
    if (not hud.get("skip") or not hud.get("hand") or hud.get("select") or hud.get("hand_partial")
            or hud.get("turns_left") is None or hud.get("hp") is None or hud.get("score") is None
            or hud.get("slot_source") == "unlocated"):
        return False
    if hud.get("lesson_dial"):
        return corroborated_hud(hud, hud)
    if getattr(r, "road_produce", False):
        return exam_observation.exam_pixel_confirmable(hud)
    return bool(hud.get("type") and hud.get("mult") is not None and hud.get("genki") is not None)


def _core_roi_calm(name: str, prev_frame: np.ndarray, next_frame: np.ndarray,
                   roi: tuple[int, int, int, int], threshold: float) -> bool:
    """Whether one core decision ROI (`hand`, `turn`, `hp`, `score`/`meter`) stayed calm across frames.

    Checks full-ROI mean diff `< threshold` first; when live 3D idol stage motion behind transparent
    margins pushes full-ROI mean diff higher:
    - `hand`: checks the opaque top-half title strip of every detected `card_slots` card (`< threshold`),
      falling back to bright foreground pixels when full diff `< 4 * threshold`.
    - `hp`: checks pure-white outlined digit core (`min(B,G,R) >= 235`, IoU `>= 0.80`, diff `< 2 * threshold`).
    - `turn`/`score`/`meter`: checks high-contrast white glyph core (`min(B,G,R) >= 220`, IoU `>= 0.85`,
      diff `< 2 * threshold`) or bright foreground pixels when full diff `< 4 * threshold`.
    """
    full_diff = _frame_roi_diff(prev_frame, next_frame, roi)
    if full_diff is None:
        return False
    if full_diff < threshold:
        return True
    x, y, w, h = roi
    prev_roi = prev_frame[y:y + h, x:x + w]
    next_roi = next_frame[y:y + h, x:x + w]
    abs_diff = np.abs(prev_roi.astype(np.int16) - next_roi.astype(np.int16))
    if name == "hand":
        slots = card_slots(prev_frame, roi)
        if slots:
            top_h = max(1, h // 2)
            slot_diffs = [
                _frame_roi_diff(prev_frame, next_frame, (x0 + 6, y + 2, (x1 - x0) - 12, max(1, top_h - 2)))
                for x0, x1 in slots
                if (x1 - x0) > 16
            ]
            if len(slot_diffs) == len(slots) and all(sd is not None and sd < threshold for sd in slot_diffs):
                return True
        if full_diff < threshold * 4.0:
            bright = (prev_roi.max(axis=2) >= 200) | (next_roi.max(axis=2) >= 200)
            if float(bright.mean()) >= 0.05 and float(abs_diff[bright].mean()) < threshold:
                return True
        return False
    if name == "hp":
        w1 = prev_roi.min(axis=2) >= 235
        w2 = next_roi.min(axis=2) >= 235
        union = w1 | w2
        if float(union.mean()) < 0.03:
            return False
        inter = w1 & w2
        iou = float(inter.sum()) / float(union.sum())
        return bool(inter.any() and iou >= 0.80 and float(abs_diff[inter].mean()) < threshold * 2.0)
    if name in ("turn", "score", "meter"):
        w1 = prev_roi.min(axis=2) >= 220
        w2 = next_roi.min(axis=2) >= 220
        union = w1 | w2
        if float(union.mean()) >= 0.04:
            inter = w1 & w2
            iou = float(inter.sum()) / float(union.sum())
            if inter.any() and iou >= 0.85 and float(abs_diff[inter].mean()) < threshold * 2.0:
                return True
        if full_diff < threshold * 4.0:
            bright = (prev_roi.max(axis=2) >= 200) | (next_roi.max(axis=2) >= 200)
            if float(bright.mean()) >= 0.05 and float(abs_diff[bright].mean()) < threshold:
                return True
    return False


def _hud_pixels_reject_reason(r, hud: dict, next_frame: np.ndarray,
                              *, threshold: float = HUD_PIXEL_STABLE_THRESHOLD) -> str | None:
    """Return `None` when SKIP holds, no card is lifted, and all core decision ROIs stayed calm,
    else a short reason tag identifying the rejecting guard or ROI."""
    prev_frame = hud.get("frame")
    if not (isinstance(prev_frame, np.ndarray) and isinstance(next_frame, np.ndarray)
            and prev_frame.ndim == 3 and prev_frame.shape == next_frame.shape):
        return "frame_invalid"
    if not _skip_visible(r, next_frame):
        return "skip_gone"
    if _has_lifted_ui(prev_frame) or _has_lifted_ui(next_frame):
        return "lifted_ui"
    rois = _hud_roi_boxes(r, hud, prev_frame)
    if not rois:
        return "no_rois"
    score_key = "meter" if hud.get("lesson_dial") else "score"
    req = ("hand", "skip", "turn", "hp", score_key)
    for k in req:
        if k not in rois:
            return f"missing_roi_{k}"
    # `skip` is verified by `_skip_visible(r, next_frame)` above; check pixel calm on core value ROIs only
    # (never animated 3D stage-background ROIs like `rival0..3`, `mult`, `leading`, or `genki_alt`).
    for k in ("hand", "turn", "hp", score_key):
        if not _core_roi_calm(k, prev_frame, next_frame, rois[k], threshold):
            return f"roi_{k}_moved"
    return None


def _hud_pixels_stable(r, hud: dict, next_frame: np.ndarray,
                       *, threshold: float = HUD_PIXEL_STABLE_THRESHOLD,
                       reason: list[str] | None = None) -> bool:
    """True when SKIP holds, no card is lifted, and all core decision ROIs stayed calm (< threshold)."""
    why = _hud_pixels_reject_reason(r, hud, next_frame, threshold=threshold)
    if why is not None:
        if reason is not None:
            reason.append(why)
        return False
    return True


async def _post_status_hud(r, names, first, raw_left, *, observed_status, uncertain):
    """After a status panel, always obtain a fresh HUD. Otherwise reuse a verified settled read."""
    if raw_left == first.get("turns_left") and not uncertain:
        produce = getattr(r, "road_produce", False)
        if first.get("exact_slots") or (not produce and first.get("double_checked") and not first.get("hand_partial")):
            if not observed_status and first.get("double_checked"):
                return first
            if first.get("exact_slots"):
                return await wait_ready(r, names, prior=first)
    return await wait_ready(r, names)


async def _post_shield_hud(r, names, first, raw_left, state):
    """Compare physical dials across the panel before committing any status or shield changes."""
    from gk.agent.actions import Failed

    turn_seen = first["turns_left"]
    valid = {turn_seen}
    # Produce can count down the remaining bonus turns while the schedule stays at one.
    if turn_seen == 1 and not state.is_lesson and state.turns_left > 1:
        valid.add(state.turns_left)
    hud = await wait_ready(r, names, allow_empty=True)
    if hud is None:
        return None
    if raw_left in valid and hud.get("turns_left") == raw_left:
        hud = await _verify_shield(r, hud, state.genki)
        if hud.get("genki") is not None:
            return hud

    log.info("shield check: dial %s → %s (schedule %s), 元気 %s, observing again",
             raw_left, hud.get("turns_left"), turn_seen, hud.get("genki"))
    hud = await observe_late_hud(r, names, prior=hud)
    if hud is None:
        return None
    left = hud.get("turns_left")
    if not state.is_lesson and turn_seen > 1 and left == turn_seen - 1:
        return hud  # verify the shield against the next turn's prediction
    if left not in valid:
        raise Failed(f"battle counter unresolved after shield check: {turn_seen} → {left}")
    hud = await _verify_shield(r, hud, state.genki)
    if hud.get("genki") is None:
        raise Failed("元気 unresolved after shield check")
    return hud


def _play_expects_battle_end(pre_state, post_state, turns_left: int | None, total: int, *,
                             has_partial: bool = False) -> bool:
    """Whether a final-turn play is expected to end the battle (`turns_left == 1`, `plays_left <= 1`,
    turn over after `sim.apply`, and no added-turn card/item effect or partial stage rule)."""
    return bool(
        turns_left == 1
        and not has_partial
        and getattr(pre_state, "plays_left", 1) <= 1
        and getattr(post_state, "turn_over", False)
        and getattr(post_state, "plays_left", 0) <= 0
        and getattr(post_state, "max_turns", total) <= total
    )


async def wait_ready(r: Run, names: list[str], timeout: float = 30, allow_empty: bool = False,
                     *, prior: dict | None = None, expect_popup: bool | None = None,
                     expect_end: bool = False) -> dict | None:
    """The HUD once the battle waits for a play (SKIP showing, hand read); None when the battle is over. The
    HUD carries `hand_count` and `hand_partial` (counted)."""
    with clock(r).phase("settle"):
        checks = Counter()
        try:
            return await _wait_ready(r, names, timeout, allow_empty, prior=prior, checks=checks,
                                     expect_popup=expect_popup, expect_end=expect_end)
        finally:
            if getattr(r, "road_produce", False) and not getattr(r, "road_lesson", None):
                log.info("exam settle: %s", dict(checks))


async def _wait_ready(r: Run, names: list[str], timeout: float = 30, allow_empty: bool = False,
                      *, prior: dict | None = None, checks: Counter | None = None,
                      expect_popup: bool | None = None, expect_end: bool = False) -> dict | None:
    end = time.time() + timeout
    last, hud = None, None
    previous = None
    loose: list[dict] = []  # reads that agree with the previous one on every card both saw
    quick = 0  # reads in a row taken as soon as SKIP's pixels came back, without the full read between
    fast_popup = (
        expect_popup
        if expect_popup is not None
        else bool(getattr(r, "_wait_expect_popup", False) or getattr(r, "road_choices", None))
    )
    if hasattr(r, "_wait_expect_popup"):
        r._wait_expect_popup = False
    back = SKIP_BACK_CHOICE if (fast_popup or expect_end) else SKIP_BACK  # longer after normal plays; fast when popup/end expected
    preview = None
    preview_score = None
    status_recovered = False
    prior_rejected = False
    if checks is None:
        checks = Counter()
    skip_missing = False
    skip_checked = False
    if prior is None and hasattr(r, "frame") and time.time() < end:
        f0 = await r.frame()
        if isinstance(f0, np.ndarray) and f0.ndim == 3:
            if getattr(r, "_skip_local_trusted", None) is not False:
                if not _skip_visible(r, f0):
                    if await skip_changes(r, min(back, max(0.0, end - time.time())), shown=True):
                        expect_end = False
                        await _wait_hand_still(r)
                    elif expect_end or getattr(r, "_skip_local_trusted", None) is True:
                        skip_missing = True
                    else:
                        skip_checked = True
                else:
                    expect_end = False
                    await _wait_hand_still(r, initial=f0)
            elif not expect_end:
                await _wait_hand_still(r, initial=f0)
    while time.time() < end:
        if expect_end and not skip_missing:
            if hasattr(r, "frame"):
                f_end = await r.frame()
                if isinstance(f_end, np.ndarray) and f_end.ndim == 3 and _skip_visible(r, f_end):
                    expect_end = False
                    await _wait_hand_still(r, initial=f_end)
                else:
                    skip_missing = True
            else:
                skip_missing = True
        if skip_missing:
            skip_missing = False
            last, loose = None, []
            hud = None
            if expect_end:
                checks["expect_end_scene"] += 1
        else:
            hud = await read_hud(r, names)
            checks[hud.get("slot_source", "unlocated")] += 1
            checks["roi_ms"] += hud.get("roi_ms", 0)
            checks["scene_ms"] += hud.get("scene_ms", 0)
            if prior is not None:
                if corroborated_hud(prior, hud):
                    checks["post_status_match"] += 1
                    return counted(dict(hud, double_checked=True), [hud])
                prior = None  # any uncertainty requires the usual independent checks
                prior_rejected = True
            if hud.get("lesson_dial") and hud["skip"]:
                if (not hud["turns_left"] or hud["turns_left"] > (r.road_lesson.get("turns") or 8)
                        or (hud["score"] is None and not (hud["select"] and hud.get("preview_left") is not None
                            and hud.get("before_left") is None)) or (not hud["select"] and (
                            hud["hp"] is None or hud["hp"] > (r.road_lesson.get("max_stamina") or 99)))):
                    last, loose = None, []
                    await nap(r, 0.18)
                    continue
                observation = (hud["turns_left"], hud["score"])
                # A selected preview can hide CLEAR/PERFECT and includes pending costs.
                # Require the same turn and pre-play countdown, then trust two stable
                # unselected reads of the actual goal, score and resources.
                if preview is not None and (preview[0] != observation[0] or
                        (not hud["select"] and preview_score is not None and preview_score != hud["score"]) or (
                        not hud["select"] and preview[1] is not None
                        and not any(target and target - observation[1] == preview[1]
                                    for target in (r.road_lesson.get("clear_score"),
                                                   r.road_lesson.get("perfect_score"))))):
                    from gk.agent.actions import Failed

                    raise Failed(f"lesson HUD disagrees after deselection: {preview} vs {observation}")
                if hud["select"] or _has_lifted_ui(hud.get("frame")):
                    if preview is not None:
                        await nap(r, 0.18)
                        continue
                    if not hud.get("deselect"):
                        from gk.agent.actions import Failed

                        raise Failed("missing stage anchor for deselection")
                    preview = (observation[0], hud.get("before_left"))
                    # "score" already excludes the pending effect, even when
                    # the reader only supplied an absolute verified value.
                    preview_score = hud.get("score") if preview[1] is None else None
                    await r.poke(*hud["deselect"])
                    await nap(r, 0.45)
                    last, loose = None, []
                    continue
            if not hud["skip"] or not hud["hand"]:
                last, loose = None, []  # never count reads spanning an intervening overlay
            if hud["skip"] and not hud["hand"] and await empty_hand(r):
                if allow_empty:
                    return counted(hud, [])  # another play allowed but no cards: the only move is SKIP
                await tap_battle_skip(r)
                await nap(r, 1.5)
                continue
            if hud["skip"] and hud["hand"] and (hud.get("select") or _has_lifted_ui(hud.get("frame"))):
                # a card left selected: SELECT replaces its label and runs into the next one's, so the read puts
                # that neighbour on the selected card (stage 9: 振る舞いの基本 read at 覚醒's x, never landed)
                if not hud.get("deselect"):
                    from gk.agent.actions import Failed

                    raise Failed("missing stage anchor for deselection")
                await r.poke(*hud["deselect"])
                await nap(r, 0.45)
                last, loose = None, []
                continue
            if hud["skip"] and hud["hand"]:
                # positions too: right after a draw the cards still slide into place, and a tap at a read taken
                # mid-slide lands on the neighbour (stage 24: 覚醒 tapped for スリリング+, the turn looped)
                sig = (hud["turns_left"], tuple((resolve.card_key(n), round(x / 12)) for n, x in hud["hand"]), hud["hp"])
                produce = getattr(r, "road_produce", False)
                if hud.get("lesson_dial"):
                    sig += (hud["score"],)
                elif produce:
                    sig += (hud["score"], hud.get("genki"), bool(hud.get("genki_conflict")))
                if (sig == last and (not produce or exam_observation.stable_subset([previous, hud]))
                        and (not produce or hud.get("lesson_dial") or hud.get("score") is not None
                             or not any(h.get("score") is not None for h in loose))):
                    if (previous and corroborated_hud(previous, hud)) or not produce:
                        hud["double_checked"] = True
                    return counted(hud, [hud])
                # A crowded hand (5 overlapping cards) or a noisy dial/HP crop can read a different subset or
                # transient None each time, so the exact same sig never comes twice: settled too when the cards
                # both reads saw sit still and non-None scalars agree, three times running.
                turns_ok = last is not None and (last[0] == sig[0] or last[0] is None or sig[0] is None)
                if hud.get("lesson_dial"):
                    turns_ok = turns_ok and len(last) > 3 and last[3] == sig[3]
                hp_ok = last is not None and (last[2] == sig[2] or last[2] is None or sig[2] is None)
                if last:
                    for key, changed in (("turn_changed", last[0] != sig[0]), ("hp_changed", last[2] != sig[2]),
                                         ("hand_changed", last[1] != sig[1])):
                        if changed:
                            checks[key] += 1
                if (last and turns_ok and hp_ok and exam_observation.compatible_slots(last[1], sig[1])
                        and (not produce or exam_observation.stable_subset([*loose, previous, hud]))):
                    if not loose and previous is not None:
                        loose.append(previous)
                    loose.append(hud)
                    if len(loose) >= 4:
                        best = dict(max(
                            loose,
                            key=lambda h: (
                                len(h["hand"]),
                                h.get("turns_left") is not None,
                                h.get("hp") is not None,
                                h.get("score") is not None,
                                not h.get("genki_conflict") and h.get("genki") is not None,
                            ),
                        ))
                        for field in ("turns_left", "hp", "genki", "score", "mult", "type"):
                            if best.get(field) is None and (field != "genki" or not best.get("genki_conflict")):
                                for prev in reversed(loose):
                                    if prev.get(field) is not None:
                                        best[field] = prev[field]
                                        break
                        return counted(best, loose)
                else:
                    loose = []
                last, previous = sig, hud
                ocr_elapsed = (hud.get("roi_ms", 0) + hud.get("scene_ms", 0)) / 1000.0
                await nap(r, max(0.05, 0.15 - ocr_elapsed))
                if not prior_rejected and preview is None and hasattr(r, "frame"):
                    if not _hud_complete_for_pixel_confirm(r, hud):
                        checks["pixel_skip_incomplete"] += 1
                    else:
                        next_frame = await r.frame()
                        rej: list[str] = []
                        if _hud_pixels_stable(r, hud, next_frame, reason=rej):
                            checks["pixel_stable"] += 1
                            settled = dict(hud, frame=next_frame)
                            if corroborated_hud(hud, hud) or not produce:
                                settled["double_checked"] = True
                            return counted(settled, [settled])
                        checks[f"pixel_rej_{rej[0] if rej else 'unstable'}"] += 1
                continue
            checks["no_skip" if not hud["skip"] else "no_hand"] += 1
            if not hud["skip"] and not skip_checked and quick < 3 and await skip_changes(r, back, shown=True):
                quick += 1
                await _wait_hand_still(r)
                continue
            skip_checked = False
        quick = 0
        v = await r.scene(timeout=10)
        if battle_over(v):
            return None
        if not status_recovered and getattr(r, "road_produce", False):
            close = status_overlay_close(v, await r.frame())
            if close:
                status_recovered = True
                await r.tap(close, "close verified battle status overlay")
                continue
        tapped = True
        if _is_choice_overlay(v):
            await pick_choice(r, v)  # a 「手札を1枚まで選択し…」 popup: 決定 does nothing until a card is picked
        elif b := v.find("決定", ("button",)) or (is_turn_end_modal(v) and v.find("はい", ("button",))):
            await r.tap(b, "confirm")
        elif v.find("Pドリンク詳細") and (b := _drink_modal_close_btn(v)):
            await r.tap(b, "dismiss stale P-drink modal")
        elif hud and hud["skip"] and not hud["hand"] and v.find("SELECT"):  # a lone selected card: SELECT hides its label
            if not hud.get("deselect"):
                from gk.agent.actions import Failed

                raise Failed("missing stage anchor for deselection")
            await r.poke(*hud["deselect"])
        else:
            tapped = False
        back = SKIP_BACK_CHOICE if (tapped or expect_end) else SKIP_ANIMATION
        if tapped:
            await nap(r, 0.45)
            if hasattr(r, "frame") and time.time() < end:
                if getattr(r, "_skip_local_trusted", None) is not False:
                    if await skip_changes(r, min(back, max(0.0, end - time.time())), shown=True):
                        expect_end = False
                        await _wait_hand_still(r)
                else:
                    await _wait_hand_still(r)
        elif battle_skip_button(v):
            expect_end = False
            if hasattr(r, "frame") and time.time() < end:
                await _wait_hand_still(r)
        elif expect_end and time.time() < end:
            if hasattr(r, "frame"):
                if await skip_changes(r, min(SKIP_BACK_CHOICE, max(0.0, end - time.time())), shown=True):
                    expect_end = False
                    await _wait_hand_still(r)
            else:
                await nap(r, min(SKIP_BACK_CHOICE, max(0.0, end - time.time())))
            continue  # SKIP is already on screen (or local detector missed it): read HUD now
        elif hasattr(r, "frame") and getattr(r, "_skip_local_trusted", None) is not False and time.time() < end:
            if await skip_changes(r, min(back, max(0.0, end - time.time())), shown=True):
                await _wait_hand_still(r)
            else:
                skip_missing = True
        else:
            await nap(r, 0.15)
    from gk.agent.actions import Failed

    f = await r.frame()
    cv2.imwrite(str(r.service.cfg.logs / "road-wait.png"), f)
    log.info("battle transition needs fresh independent observations; last hud %s", {k: v for k, v in (hud or {}).items() if k != "frame"})
    return await observe_late_hud(r,names,prior=hud,preview=preview,allow_empty=allow_empty)


async def follow_landed(r: Run, m: Mirror, check: tuple, hud: dict, st: dict[str, dict] | None,
                        steps: int, gone: Counter | None = None) -> dict | None:
    """When the next read says the last tap played another card than meant, redo the mirror's play with
    that card (its once / delayed / trigger effects, which no status read restores) and say so."""
    pre, meant = check
    got = which_landed(pre, meant, hud, st, steps, gone)
    if got == meant:
        return None
    m.s = pre
    # the popup's tiles were the hand left after `got`, not `meant`: the same taps name other cards
    m.s.forced, m.s.chosen = tile_answers(pre, got, getattr(r, "road_tapped", [])), ()
    sim.apply(m.s, got, m.rng)
    m.s.forced = ()
    r.road_taken = tuple(m.s.chosen)
    out = {"meant": action_name(pre, meant), "played": action_name(pre, got),
           **({"choices": [[k, choice_label(c)] for k, _, c in m.s.chosen]} if m.s.chosen else {})}
    await r.step(f"the tap played {out['played']}, not {out['meant']}: the mirror follows", "warn")
    return out


async def master_check(r: Run, config: dict) -> dict:
    """Master data check on the stage read (gk.exam.master): matches the schedule, saves what master says under
    `reference`, logs each disagreement, and — when the extract matches the pinned commit (not stale), the stage
    number agrees, and fit ≥ 0.85 — substitutes clean master events into `events` (keeping the raw OCR read in
    `events_ocr`) so OCR noise never breaks event compilation. Without data/master, or with `master_check` 0,
    nothing happens."""
    from gk.exam import master

    if str(r.args.get("master_check", "1")) == "0":
        return config
    if str(config.get("stage_key") or "").startswith("produce-"):
        return config
    road = master.load_road(r.service.cfg.data / "master" / "road.json")
    if not road:
        return config
    prefer = master.idol_binding(r.service.cfg.data / "road" / "stages", norm(config.get("idol") or ""))
    m = master.match_stage(config, road, prefer)
    if not m:
        await r.step("master check: no schedule fits the read")
        return config
    ref = master.reference(config, m, road)
    await r.step(f"master check: {m['key']} stage {m['stage']} (fit {m['score']}), master target {ref.get('target')}")
    for n in m["notes"]:
        await r.step(f"master check: {n}", "warn")
    for t, e in ref["missing"].items():
        await r.step(f"master check: T{t} 「{e}」 not read on screen", "warn")
    out = {**config, "reference": ref}
    if why := master.stale(road):
        await r.step(f"master check: {why}; keeping OCR events", "warn")
        return out
    out, sub_notes = master.apply_stage_events(out, road)
    if "events_ocr" in out:
        await r.step(f"master check: using {len(out['events'])} master events (fit {ref['score']})")
        for n in sub_notes:
            await r.step(f"master check: {n}")
    return out


def merge_setup_events(events: dict[int, str], setup: dict[int, str], now: int) -> tuple[dict[int, str], list[str]]:
    """The schedule popup's events plus the setup screen's (read_setup_events): the setup's fill the turns the
    popup cannot show (turn 1 and the current turn) and any it missed; where both read a turn, the popup's
    stands. Returns the events and a note per turn taken or disagreeing."""
    out, notes = dict(events), []
    for t, e in sorted(setup.items()):
        if t not in out:
            out[t] = e
            notes.append(f"T{t} from the setup: {e}")
        elif t > now and SequenceMatcher(None, norm(out[t]), norm(e)).ratio() < 0.8:
            notes.append(f"T{t} schedule 「{out[t]}」, setup 「{e}」")
    return out, notes


# POLICY[BATTLE-13] Use the highest observed rival at the requested rank.
def rivals_target(seen: list[dict], rank: int = 1) -> int | None:
    """The score that beats the rival at `rank` (the one to pass for that place) in every result seen: each
    entry's `rivals` is the other competitors' final Pt, best first."""
    finals = [sorted(e["rivals"], reverse=True)[rank - 1] for e in seen if len(e.get("rivals") or []) >= rank]
    return max(finals) + 1 if finals else None


# POLICY[BATTLE-13] Substitute the top of the master range for missing or conflicting reads.
def stage_target(read: int | None, ref: dict | None, rank: int = 1) -> tuple[int | None, str]:
    """The battle's target and where it came from: the read (`rivals_target`) when it agrees with master data
    (it beats the rival at `rank` by at most one point over that place's master range, so min + 1 ≤ read ≤ max + 1),
    else master's (that place's max + 1). Without master rivals for the place the read stands as it is."""
    rv = (ref or {}).get("rivals") or []
    if len(rv) < rank:
        return read, "read" if read else "none"
    lo, hi = rv[rank - 1]["min"], rv[rank - 1]["max"]
    if read is not None and lo + 1 <= read <= hi + 1:
        return read, "read"
    return hi + 1, "master"


def result_scores(v: View, hint: int | None = None) -> tuple[int | None, list[int]]:
    """Our final Pt and the others' (best first) from the result ranking; ours is the row with ログ. Without
    ログ in view but all six rows, ours is the one nearest `hint` (the mirror's final score)."""
    pts = sorted(((e.centre[1], int(m.group(1).replace(",", ""))) for e in v.elements
                  for m in [PT.search(norm(e.text))] if m), key=lambda p: p[0])
    log_btn = v.find("ログ")
    ours = min(pts, key=lambda p: abs(p[0] - log_btn.centre[1])) if log_btn and pts else None
    if ours and abs(ours[0] - log_btn.centre[1]) > 0.04:
        ours = None
    if not ours and hint and len(pts) >= 6:
        ours = min(pts, key=lambda p: abs(p[1] - hint))
    return (ours[1] if ours else None), sorted((p for y, p in pts if not ours or y != ours[0]), reverse=True)


def spec_gimmicks_map(battle_spec: dict | None) -> dict[int, str]:
    """Extract `{turn: clean_text}` from `battle_spec["gimmicks"]` (list of master gimmick dicts or turn->text dict).
    When multiple gimmick rows share a turn, the lowest `priority` wins (matching `master.schedule`)."""
    if not isinstance(battle_spec, dict):
        return {}
    raw = battle_spec.get("gimmicks")
    if not raw:
        return {}
    if isinstance(raw, dict):
        out: dict[int, str] = {}
        for k, v in raw.items():
            try:
                t = int(k)
            except (TypeError, ValueError):
                continue
            txt = norm(str(v or "")).strip()
            if t >= 1 and txt:
                out[t] = txt
        return dict(sorted(out.items()))
    if isinstance(raw, (list, tuple)):
        picked: dict[int, tuple[int, str]] = {}
        for g in raw:
            if not isinstance(g, dict):
                continue
            try:
                t = int(g["turn"])
            except (KeyError, TypeError, ValueError):
                continue
            txt = norm(str(g.get("text") or "")).strip()
            if t < 1 or not txt:
                continue
            prio = int(g.get("priority") or 0)
            if t not in picked or prio < picked[t][0]:
                picked[t] = (prio, txt)
        return {t: txt for t, (_, txt) in sorted(picked.items())}
    return {}


def _is_fresh_turn1_hud(hud: dict | None, battle_spec: dict | None, *, is_resumed: bool) -> bool:
    """True only when `hud` unambiguously confirms Turn 1 of `battle_spec` with zero score and no resume."""
    if is_resumed or not isinstance(hud, dict) or not isinstance(battle_spec, dict):
        return False
    turns = battle_spec.get("turns")
    if not isinstance(turns, int) or turns <= 0:
        return False
    if hud.get("turns_left") != turns:
        return False
    if hud.get("score") != 0:
        return False
    return True


def _spec_verified_items(
    battle_spec: dict | None,
    *,
    passed_items: list | dict | None = None,
    data_dir: Path | None = None,
    zukan_items: list[dict] | None = None,
) -> dict[str, str] | None:
    """Resolve complete P-items from `battle_spec` only when explicitly opted in (`items_verified is True`)
    and every entry has verifiable text, else None."""
    if not isinstance(battle_spec, dict) or battle_spec.get("items_verified") is not True:
        return None
    raw_items = battle_spec.get("items")
    if not raw_items:
        return None
    candidates = list(_collect_item_candidates(raw_items))
    if not candidates:
        return None
    for name, txt in _collect_item_candidates(passed_items):
        if all(name_key(name) != name_key(existing) for existing, _ in candidates):
            candidates.append((name, txt))
    master_items = (data_dir / "master" / "items.json") if data_dir is not None else None
    spec_plan = battle_plan(battle_spec)
    resolved: dict[str, str] = {}
    for name, txt in candidates:
        k = name_key(name)
        if not k:
            return None
        if not resolve.is_produce_legal_item(name, plan=spec_plan):
            continue
        full_text = txt or _lookup_item_text(name, master_items, zukan_items)
        if not full_text:
            return None
        resolved[name] = full_text
    return resolved or None


def _fast_schedule_from_spec(
    battle_spec: dict | None,
    hud: dict | None,
    *,
    is_resumed: bool,
) -> dict | None:
    """Build a Turn-1 exam schedule from verified `battle_spec` when Turn-1 HUD agrees, else None.

    Strictly fail-closed: requires fresh Turn-1 HUD (`turns_left == turns`, `score == 0`, not resumed),
    explicit per-turn `turn_types` of length `turns`, all 3 sane `mults`, explicit `gimmicks`, unambiguous
    exam kind (no `alternate_exam` with the same turn count), and exact Turn-1 `type` + `mult` agreement.
    """
    if not _is_fresh_turn1_hud(hud, battle_spec, is_resumed=is_resumed):
        return None
    assert isinstance(battle_spec, dict) and isinstance(hud, dict)
    turns = int(battle_spec["turns"])
    alternate = battle_spec.get("alternate_exam")
    if isinstance(alternate, dict) and alternate.get("turns") == turns:
        return None
    raw_types = battle_spec.get("turn_types") or battle_spec.get("schedule_turns")
    if not isinstance(raw_types, (list, tuple)) or len(raw_types) != turns:
        return None
    turn_types = [str(t).strip().lower() for t in raw_types]
    if any(t not in ("vo", "da", "vi") for t in turn_types):
        return None
    spec_mults = battle_spec.get("mults")
    if not isinstance(spec_mults, dict) or not all(k in spec_mults for k in ("vo", "da", "vi")):
        return None
    pct: dict[str, int] = {}
    for k in ("vo", "da", "vi"):
        try:
            mv = float(spec_mults[k])
        except (TypeError, ValueError):
            return None
        if not _sane_mult(mv):
            return None
        pct[k] = round(mv * 100)
    if "gimmicks" not in battle_spec or not isinstance(battle_spec["gimmicks"], (dict, list, tuple)):
        return None
    hud_type = hud.get("type")
    hud_mult = hud.get("mult")
    if hud_type not in ("vo", "da", "vi") or hud_type != turn_types[0]:
        return None
    if not isinstance(hud_mult, int) or hud_mult <= 0:
        return None
    expected_pct = pct[hud_type]
    if abs(hud_mult - expected_pct) > 2:
        return None
    for other in ("vo", "da", "vi"):
        if other != hud_type and abs(hud_mult - pct[other]) < abs(hud_mult - expected_pct):
            return None
    pct[hud_type] = hud_mult
    gimmicks = spec_gimmicks_map(battle_spec)
    events = {t - 1: txt for t, txt in gimmicks.items() if 1 <= t <= turns}
    later = {k: turn_types[k] for k in range(1, turns)}
    pass_rank = int(battle_spec["rank_threshold"]) if battle_spec.get("rank_threshold") else None
    return {
        "current": 1,
        "pct": pct,
        "later": later,
        "events": events,
        "pass_rank": pass_rank,
        "heading": "",
        "source": "battle_spec",
    }


def confirm_exam_spec(spec: dict, idol: str, schedule: dict, remaining: int | None) -> bool:
    """Replace the handoff guess in place, before choosing a history key or any master rules."""
    from gk.exam import produce_master

    alternate = spec.pop("alternate_exam", None)
    if not alternate:
        return False
    master = produce_master._rust_master()
    if not hasattr(master, "schedule_exam_kind"):
        return False
    kind = master.schedule_exam_kind(
        idol, schedule.get("heading", ""), schedule.get("current"), remaining,
        {int(k): normalise(t) for k, t in schedule["events"].items()},
    )
    if kind != alternate["kind"]:
        return False
    spec.update(alternate)
    return True


def apply_battle_spec_gimmicks(config: dict, battle_spec: dict | None) -> tuple[dict, list[str]]:
    """Merge/substitute clean master `battle_spec["gimmicks"]` into `config["events"]` over garbled OCR events.

    Preserves the raw OCR read in `events_ocr` (just like `master.apply_stage_events`). For turns present in
    `battle_spec["gimmicks"]`, clean master text always replaces or fills the turn. For OCR-only turns absent
    from `battle_spec["gimmicks"]`, unparseable OCR (`compile_text` != `"ok"`) or off-by-1/2 shifted copies of
    a master gimmick are dropped so garbled OCR never causes `未対応` or double-firing.
    """
    from gk.exam.compiler import compile_text

    spec_events = spec_gimmicks_map(battle_spec)
    if not spec_events:
        return config, []

    raw_src = config["events_ocr"] if "events_ocr" in config else (config.get("events") or {})
    ocr = {str(k): str(v) for k, v in raw_src.items()}
    merged: dict[str, str] = {}
    notes: list[str] = []

    def _canon(txt: str) -> str:
        return normalise(txt).replace("スコア", "パラメータ")

    for t, mv in spec_events.items():
        tk = str(t)
        merged[tk] = mv
        if tk not in ocr:
            notes.append(f"T{t} filled from battle_spec 「{mv}」")
        elif _canon(ocr[tk]) != _canon(mv):
            notes.append(f"T{t} replaced OCR 「{ocr[tk]}」 with battle_spec 「{mv}」")

    for tk, ov in sorted(ocr.items(), key=lambda kv: int(kv[0])):
        if tk in merged:
            continue
        t_int = int(tk)
        _, _, status = compile_text(ov)
        if status != "ok":
            notes.append(f"T{tk} dropped unparseable OCR 「{ov}」")
            continue
        shifted = next(
            (mt for mt, mv in spec_events.items()
             if abs(mt - t_int) <= 2 and SequenceMatcher(None, _canon(ov), _canon(mv)).ratio() >= 0.55),
            None,
        )
        if shifted is not None:
            notes.append(f"T{tk} dropped shifted OCR 「{ov}」 (covered by battle_spec T{shifted})")
            continue
        merged[tk] = ov

    merged = dict(sorted(merged.items(), key=lambda kv: int(kv[0])))
    out = {**config, "events": merged, "events_ocr": ocr}
    if merged != config.get("events"):
        out.pop("rules", None)
    return out, notes


def resolve_battle_target(
    read_target: int | None,
    ref: dict | None,
    battle_spec: dict | None,
    rank: int = 1,
) -> tuple[int | None, str, bool]:
    """Resolve `(target, source, out_of_band)` for a battle.

    For アイドルへの道 (`battle_spec is None`), delegates to `stage_target(read_target, ref, rank)`.
    For produce exams (`battle_spec` present), prefers `battle_spec["target_score"]` (or `pass_target_score`
    for `rank > 1`) over stale/pooled `rivals_seen`, flagging `out_of_band=True` when `read_target` lies
    outside the master rival band.
    """
    if not isinstance(battle_spec, dict):
        target, source = stage_target(read_target, ref, rank)
        return target, source, bool(source == "master" and read_target is not None)

    spec_rivals = battle_spec.get("rivals") or []
    rival_entry = next((rv for rv in spec_rivals if isinstance(rv, dict) and rv.get("place") == rank), None)
    if rival_entry is None and len(spec_rivals) >= rank and isinstance(spec_rivals[rank - 1], dict):
        rival_entry = spec_rivals[rank - 1]

    spec_target = battle_spec.get("target_score") if rank == 1 else battle_spec.get("pass_target_score")
    if spec_target is None and rival_entry is not None and rival_entry.get("max") is not None:
        spec_target = int(rival_entry["max"]) + 1

    if spec_target is not None:
        spec_val = int(spec_target)
        out_of_band = False
        if read_target is not None:
            if rival_entry is not None and rival_entry.get("min") is not None and rival_entry.get("max") is not None:
                lo, hi = int(rival_entry["min"]), int(rival_entry["max"])
                out_of_band = not (lo + 1 <= read_target <= hi + 1)
            else:
                out_of_band = not (int(spec_val * 0.75) <= read_target <= spec_val)
        return spec_val, "master", out_of_band

    target, source = stage_target(read_target, ref, rank)
    return target, source, bool(source == "master" and read_target is not None)


def previous_stage(r: Run, stage_key: str | int | None = None) -> dict:
    """The stage's saved file from an earlier try (rivals seen on its results), or {}."""
    key = stage_key if stage_key is not None else (getattr(r, "road_stage", None) or getattr(r, "road_stage_key", None) or "x")
    p = r.service.cfg.data / "road" / "stages" / f"{norm(r.args.get('idol') or 'unknown')}-{key}.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def stage_file(r: Run, stage: int | str | None) -> dict:
    """A stage's saved file (`previous_stage` for any stage), or {}."""
    p = r.service.cfg.data / "road" / "stages" / f"{norm(r.args.get('idol') or 'unknown')}-{stage or 'x'}.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def rank_target(saved: dict, master_rivals: list[dict], rank: int) -> int | None:
    """The score a try needs for `rank` before the battle is read: `stage_target` on the stage file's results
    seen and its master reference (from an earlier try), else on the master rivals given."""
    ref = saved.get("reference") if (saved.get("reference") or {}).get("rivals") else {"rivals": master_rivals}
    return stage_target(rivals_target(saved.get("rivals_seen") or [], rank), ref, rank)[0]


def doomed_sets(rows: list[dict], target: int | None) -> tuple[bool, list[str]]:
    """Whether every ranked memory set is doomed for `target` (gk.agent.doom), and one note per set. Not doomed
    when any set has no samples (a ranking from before they were kept) or there is no target."""
    notes, unknown = [], not target
    for i, row in enumerate(rows):
        xs = doom.set_finals(row)
        if not xs:
            unknown = True
            notes.append(f"#{i + 1}: no samples")
            continue
        notes.append(f"#{i + 1}: P(reach) {doom.reach(xs, target or 0):.2f} over {len(xs)} games, best "
                     f"{max(xs):,.0f} (×{doom.FIDELITY:g} = {max(xs) * doom.FIDELITY:,.0f})")
    return (not unknown and all(doom.doomed(doom.set_finals(x), target) for x in rows)), notes


SCRIPT_REPEAT_CAP = 100  # cap on `<turn>*N` expansions in parse_script


def parse_script(spec: str) -> list[list[str]]:
    """Parse a scripted-play spec into per-turn action lists (1-based turn `t` -> `script_turn(script, t)`).

    Syntax: semicolon-separated turns, comma-separated plays within a turn:
      - `"SKIP;SKIP;アイドル魂,SKIP"` -> `[["SKIP"], ["SKIP"], ["アイドル魂", "SKIP"]]`
      - `"SKIP*5"` or `"5*SKIP"` -> 5 turns of `["SKIP"]`
      - `"アイドル魂,SKIP*2"` -> 2 turns of `["アイドル魂", "SKIP"]`
      - `"SKIP*"` or `"アイドル魂;SKIP*"` or `"アイドル魂;SKIP;..."` -> repeat the preceding turn for all remaining turns
        (encoded with a trailing `["..."]` sentinel)
      - `"*"` (or `"SEARCH"` / `"AUTO"`): wildcard token — fall back to search for that turn or play
      - Empty turn segment (e.g. `"アイドル魂;;SKIP"`): `[]` (unspecified — fall back to search)
    """
    raw = (spec or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in raw.split(";")]
    while parts and not parts[-1]:
        parts.pop()
    turns: list[list[str]] = []
    for part in parts:
        if not part:
            turns.append([])
            continue
        if part == "...":
            turns.append(["..."])
            continue
        if part == "*":
            turns.append(["*"])
            continue
        # `<turn>*<N>` (e.g. SKIP*6, アイドル魂,SKIP*2)
        if m := re.fullmatch(r"(.+?)\s*\*\s*(\d+)", part):
            body, count = m.group(1).strip(), min(int(m.group(2)), SCRIPT_REPEAT_CAP)
            toks = [t.strip() for t in body.split(",") if t.strip()]
            if toks:
                turns.extend([list(toks) for _ in range(count)])
            continue
        # `<N>*<turn>` (e.g. 6*SKIP)
        if m := re.fullmatch(r"(\d+)\s*\*\s*(.+)", part):
            count, body = min(int(m.group(1)), SCRIPT_REPEAT_CAP), m.group(2).strip()
            toks = [t.strip() for t in body.split(",") if t.strip()]
            if toks:
                turns.extend([list(toks) for _ in range(count)])
            continue
        # `<turn>*` (repeat forever, e.g. SKIP* or アイドル魂,SKIP*)
        if part.endswith("*") and len(part) > 1 and not part.endswith(",*"):
            body = part[:-1].strip()
            toks = [t.strip() for t in body.split(",") if t.strip()]
            if toks:
                turns.append(toks)
                turns.append(["..."])
            continue
        turns.append([t.strip() for t in part.split(",") if t.strip()])
    return turns


def script_turn(script: list[list[str]], turn: int) -> list[str] | None:
    """The action list for 1-based `turn`, resolving trailing `["..."]` repeat-forever sentinels, or None."""
    if not script or turn < 1:
        return None
    idx = turn - 1
    if idx < len(script):
        if script[idx] == ["..."]:
            return script[idx - 1] if idx > 0 else None
        return script[idx]
    if script[-1] == ["..."] and len(script) >= 2:
        return script[-2]
    return None


def pick_scripted(m: Mirror, hand: list[tuple[str, float]], inst: list[int], spec_turn: list[str] | None,
                  play_idx: int, refused: dict[str, str] | None = None) -> int | None:
    """Pick the scripted action (`sim.REST` or an instance id in `inst`), or `None` to fall back to search.

    - `spec_turn` None or empty: returns `None` (unspecified turn -> search).
    - `play_idx >= len(spec_turn)`: returns `sim.REST` (extra play past scripted list ends the turn cleanly).
    - Token `"*"` / `"SEARCH"` / `"AUTO"`: returns `None` (explicit wildcard -> search).
    - Token `"SKIP"` / `"REST"` / `"PASS"` / `"-"`: returns `sim.REST`.
    - Integer index (`"0"`, `"1"`, ...): `inst[idx]` if in range and playable, else `sim.REST`.
    - Card name or substring: exact `name_key` match among playable non-refused cards in `inst`, then
      substring match on `name_key`, else `sim.REST`.
    """
    if not spec_turn:
        return None
    if play_idx >= len(spec_turn):
        return sim.REST
    tok = spec_turn[play_idx].strip()
    if not tok or tok == "*" or tok.upper() in ("SEARCH", "AUTO"):
        return None
    if tok.upper() in ("SKIP", "REST", "PASS", "-"):
        return sim.REST
    banned = refused or {}
    playable = [i for i in inst if sim.playable(m.s, i) and m.s.cards[i].name not in banned]
    if re.fullmatch(r"\d+", tok):
        idx = int(tok)
        return inst[idx] if 0 <= idx < len(inst) and inst[idx] in playable else sim.REST
    key = name_key(tok)
    exact = next((i for i in playable if name_key(m.s.cards[i].name) == key), None)
    if exact is not None:
        return exact
    sub = next((i for i in playable if key and key in name_key(m.s.cards[i].name)), None)
    return sub if sub is not None else sim.REST


def parse_retire_at(val) -> int | None:
    """Parse an optional positive integer `retire_at` turn number, or None when blank/invalid."""
    s = str(val or "").strip()
    if not s:
        return None
    try:
        n = int(s)
    except ValueError:
        return None
    return n if n > 0 else None


def should_retire_at(turn: int, retire_at: int | None) -> bool:
    """Whether the battle has reached the configured `retire_at` turn."""
    return retire_at is not None and turn >= retire_at


def retire_trace_row(m: Mirror, hud: dict, hand: list[tuple[str, float]], st: dict | None,
                     fresh_status: bool, prev_landed, misplay) -> dict:
    """Trace observation row written right before a `retire_at` retire so deals/reshuffle analysis sees the hand."""
    state = trace_state(m.s)
    return {"t": time.time(), "turn": m.s.turn, "turns_left": hud["turns_left"], "type": hud["type"],
            "mult": hud["mult"], "hud": {k: hud[k] for k in ("hp", "genki", "score", "rivals")},
            "statuses": st if fresh_status else None, "hand": [n for n, _ in hand],
            "hand_count": hud.get("hand_count", len(hand)), "hand_partial": bool(hud.get("hand_partial")),
            "play": None, "retired": True, "prev_landed": prev_landed,
            "sim_before": state, "sim_after": state, **({"misplay": misplay} if misplay else {})}


def _comparison_card(s: sim.State, card):
    """Normalize generated 眠気 metadata so custom-card identity comparisons stay accurate."""
    if card == sim.SLEEPY and card.name in s.lib:
        from dataclasses import replace
        canonical = s.lib[card.name]
        if replace(card, plan=canonical.plan, rarity=canonical.rarity) == canonical:
            return canonical
    return card


def _playable_card_x(s: sim.State, a: int, hand: list[tuple[str, float]], proof=None) -> float:
    """Keep the ranked instance aligned with the observed slots. Labels alone cannot separate different mods."""
    from gk.agent.actions import Failed

    if ([n for n, _ in hand] != [s.cards[i].name for i in s.hand]
            or a not in s.hand or not sim.playable(s, a)):
        raise Failed(f"unmatched or unplayable card instance {a}")
    key = sim.option_key(s, a)
    if any(s.cards[i].name == key[0] and sim.option_key(s, i) != key for i in s.hand):
        raise Failed(f"cannot distinguish modified copies of {key[0]} by label")
    if any(s.cards[i].name == key[0] and _comparison_card(s, s.cards[i]) != _comparison_card(s, s.cards[a])
           for i in s.hand):
        for pos, i in enumerate(s.hand):
            if s.cards[i].name != key[0]:
                continue
            observed = (proof or {}).get(str(pos))
            if (not observed or observed.get("name") != key[0]
                    or observed.get("custom") is not (s.cards[i] != s.lib[key[0]])):
                raise Failed(f"unverified mixed training copies of {key[0]}")
    return hand[s.hand.index(a)][1]


def _pile_drink(drink: sim.Drink) -> bool:
    # A full hand or an empty pile suppresses the simulated prompt. The drink
    # still needs a supported picker before the desktop can safely spend it.
    return any(isinstance(e, Zone) and e.op in ("hand_pick", "hold_pick", "top_pick") for e in drink.effects)


def _supported_pile_drink(drink: sim.Drink) -> bool:
    """True when `drink` has a single live-supported pile-picker effect (`hand_pick` or `hold_pick`)."""
    picks = [e for e in drink.effects if isinstance(e, Zone) and e.op in ("hand_pick", "hold_pick", "top_pick")]
    return len(picks) == 1 and picks[0].op in ("hand_pick", "hold_pick") and picks[0].n == 1


def _unsupported_pile_drink(drink: sim.Drink) -> bool:
    return _pile_drink(drink) and not _supported_pile_drink(drink)


def _check_pile_drink_target(
    m: Mirror,
    slot: int,
    name: str,
    forced: tuple,
) -> tuple[tuple[str, tuple[int, ...]] | None, str | None]:
    """Validate a pile-drink choice target before spending the drink.

    Returns `(pile_target, refusal_reason)` where `refusal_reason` is a pre-tap refusal that
    live produce may safely withhold and replan without touching the game. Raises `Failed` on
    mirror desync (target missing from pile).
    """
    from gk.agent.actions import Failed

    drink = m.s.drinks[slot]
    if not forced and not _pile_drink(drink):
        return None, None
    if (not _supported_pile_drink(drink) or len(forced) != 1
            or not isinstance(forced[0], tuple) or len(forced[0]) != 2
            or not isinstance(forced[0][0], str) or not forced[0][0]
            or not isinstance(forced[0][1], tuple)):
        return None, f"{name} slot {slot} target {forced!r}: unsupported pile picker target; drink untouched"
    target_name, target_mods = forced[0]
    pool = list(m.s.deck) + list(m.s.discard)
    same_name = [i for i in pool if m.s.cards[i].name == target_name]
    if not same_name:
        raise Failed(f"{name} slot {slot} target {forced!r}: target missing from pile; drink untouched")
    if any(sim.option_key(m.s, i) != (target_name, target_mods) for i in same_name):
        return None, (
            f"{name} slot {slot} target {forced!r}: cannot distinguish modified copies of "
            f"{target_name} in pile; drink untouched"
        )
    ref_card = _comparison_card(m.s, m.s.cards[same_name[0]])
    if any(_comparison_card(m.s, m.s.cards[i]) != ref_card for i in same_name[1:]):
        return None, (
            f"{name} slot {slot} target {forced!r}: cannot distinguish mixed custom copies of "
            f"{target_name} in pile; drink untouched"
        )
    return (target_name, target_mods), None


def _drink_button(v: View, label: str) -> El | None:
    buttons = [e for e in v.elements if e.kind == "button" and norm(e.text) == label]
    return buttons[0] if len(buttons) == 1 and buttons[0].state == "primary" else None


def _is_drink_header(text: str, title: str = "Pドリンク詳細") -> bool:
    """Match a P-drink modal title, tolerating 1 leading decorative star-icon glyph."""
    t = name_key(text)
    target = name_key(title)
    if t == target:
        return True
    if len(t) == len(target) + 1 and t.endswith(target):
        prefix = t[0]
        return not ("\u4e00" <= prefix <= "\u9fff" or (prefix.isascii() and prefix.isalnum()))
    return False


def _drink_allows_choice_desc(v: View, drink: sim.Drink | None) -> bool:
    """Supported pile drinks (`hand_pick`/`hold_pick`) describe `選択` in their own detail text."""
    return (
        drink is not None
        and _supported_pile_drink(drink)
        and not any(norm(e.text) == "決定" for e in v.elements if e.kind == "button")
        and battle_targets.pile_picker_modal(v) is None
    )


def _drink_modal_matches(v: View, name: str) -> bool:
    # Background inventory tiles do not establish the identity of the open detail.
    target_canon = supply.canonical_drink_name(name)
    if target_canon is None:
        return False
    db = sim.load_drinks()
    labels = [name_key(e.text) for e in v.elements if e.kind in ("text", "button")]
    recognized = [
        (e, canon)
        for e in v.elements
        if e.kind in ("button", "text") and e.text
        and (canon := supply.canonical_drink_name(e.text, allow_fuzzy=True)) is not None
    ]
    choice_ok = _drink_allows_choice_desc(v, db.get(target_canon)) or not any("選択" in t for t in labels)
    # Android sometimes gives the icon its own secondary button bearing the
    # same name as the title. Two distinct title readings remain ambiguous.
    return (not v.dialog and sum(_is_drink_header(t) for t in labels) == 1
            and {canon for _, canon in recognized} == {target_canon}
            and len({e.kind for e, _ in recognized}) == len(recognized)
            and choice_ok)


def _drink_incomplete(v, name):
    """Only allow another observation of an incomplete, uncontradicted detail."""
    target_canon = supply.canonical_drink_name(name)
    if target_canon is None:
        return False
    db = sim.load_drinks()
    if v.dialog or (not _drink_allows_choice_desc(v, db.get(target_canon))
                    and any("選択" in norm(e.text) for e in v.elements)):
        return False
    labels = [name_key(e.text) for e in v.elements if e.kind in ("text", "button")]
    if sum(_is_drink_header(t) for t in labels) != 1 or not _drink_modal_close_btn(v):
        return False
    recognized = [
        canon
        for e in v.elements
        if e.kind in ("text", "button") and e.text
        and (canon := supply.canonical_drink_name(e.text, allow_fuzzy=True)) is not None
    ]
    if set(recognized) - {target_canon} or recognized.count(target_canon) > 1:
        return False
    controls = [e for e in v.all("button") if norm(e.text) == "使う"]
    return not controls or len(controls) == 1 and controls[0].state == "primary"


async def _notify_inventory(r, names, source):
    publish = getattr(r, "road_inventory", None)
    if publish:
        try:
            await publish(names, source)
        except Exception:
            log.exception("battle inventory display unavailable")


def _drink_modal_close_btn(v: View | None) -> El | None:
    """Return the `閉じる` / `キャンセル` dismiss button on a P-drink modal, if present."""
    if v is None:
        return None
    buttons = [e for e in v.elements if e.kind == "button" and e.state in ("primary", "secondary")
               and norm(e.text) in ("閉じる", "キャンセル", "Xキャンセル", "×キャンセル")]
    return buttons[0] if len(buttons) == 1 else None


def _is_drink_modal_view(v: View | None) -> bool:
    """Whether `v` shows the P-drink detail/confirmation modal."""
    if v is None:
        return False
    return bool(
        _drink_button(v, "使う")
        or _drink_modal_close_btn(v)
        or any(_is_drink_header(e.text) for e in v.elements)
    )


def _pile_picker_page_signature(v: View) -> tuple[tuple[str, str], ...]:
    """Stable signature of the visible pile-picker tiles and texts for scroll-end detection."""
    modal = battle_targets.pile_picker_modal(v)
    if modal is None:
        return ()
    confirm, tiles = modal
    tile_top = min(t.y0 for t in tiles)
    entries = [(t.kind, norm(t.text)) for t in tiles]
    entries.extend(
        (e.kind, norm(e.text))
        for e in v.elements
        if e.kind == "text" and tile_top <= e.centre[1] < confirm.y0 and e.text
    )
    return tuple(entries)


def _pile_target_allows_base_match(s: sim.State, target_name: str) -> bool:
    """True when `s`'s draw+discard pile has only one `+` variant of `target_name` (never both `X` and `X+`)."""
    target_base = resolve.card_key(target_name).removesuffix("+")
    if not target_base:
        return False
    variants = {
        resolve.card_key(s.cards[i].name)
        for i in (*s.deck, *s.discard)
        if resolve.card_key(s.cards[i].name).removesuffix("+") == target_base
    }
    return len(variants) == 1


def _describe_modal_elements(v: View) -> list[tuple]:
    return [
        (e.kind, e.text, e.state, e.tile_class, tuple(round(x, 3) for x in e.box))
        for e in v.elements
        if e.kind in ("text", "button", "tile", "icon")
    ]


async def _pick_pile_drink_card(
    r: Run,
    drink_name: str,
    pile_target: tuple[str, tuple[int, ...]],
    *,
    after_ts: float,
    guard: ProduceGuard | None = None,
    max_scrolls: int = 8,
    initial_modal: View | None = None,
    allow_base_match: bool = False,
) -> None:
    """Locate, verify, select and confirm `pile_target` inside the battle pile-picker modal."""
    from gk.agent.actions import Failed

    target_name, target_mods = pile_target

    async def _confirm_selection(selected: View, confirm: El) -> None:
        if guard is not None:
            guard.check_tap(selected, confirm.text, f"confirm {target_name} for {drink_name}")
        await r.tap(confirm, f"{drink_name}: confirm {target_name}")
        await nap(r, 0.5)
        post = await r._scene(
            lambda v: v.ts > selected.ts and battle_targets.pile_picker_modal(v) is None,
            f"{drink_name} pile picker close",
            15.0,
        )
        if (post.ts <= selected.ts or post.dialog or _is_drink_modal_view(post)
                or battle_targets.pile_picker_modal(post) is not None):
            log.warning("P-drink %s unresolved post-confirm view: %s", drink_name, _describe_modal_elements(post))
            raise Failed(f"{drink_name}: pile picker did not close after {confirm.text}")

    if initial_modal is not None:
        modal = initial_modal
        if battle_targets.pile_picker_modal(modal) is None:
            log.warning("P-drink %s unrecognized initial pile modal: %s", drink_name, _describe_modal_elements(modal))
            raise Failed(f"{drink_name}: unrecognized open pile picker modal")
        already_confirm = battle_targets.pile_picker_selection_matches(
            modal,
            target_name,
            target_mods=target_mods,
            label_exact=False,
            allow_base_match=allow_base_match,
        )
        if already_confirm is not None:
            await _confirm_selection(modal, already_confirm)
            return
    else:
        try:
            modal = await r._scene(
                lambda v: v.ts > after_ts and battle_targets.pile_picker_modal(v) is not None,
                f"{drink_name} pile picker",
                15.0,
            )
        except Failed as exc:
            log.warning("P-drink %s pile picker modal did not appear: %s", drink_name, exc)
            raise Failed(f"{drink_name}: unrecognized pile picker modal after 使う ({exc})") from exc
        if modal.ts <= after_ts or battle_targets.pile_picker_modal(modal) is None:
            log.warning("P-drink %s unrecognized pile modal: %s", drink_name, _describe_modal_elements(modal))
            raise Failed(f"{drink_name}: unrecognized pile picker modal after 使う")

    async def _try_page(cur: View) -> tuple[bool, View]:
        tried: set[tuple[int, int]] = set()
        candidates = battle_targets.pile_picker_candidates(
            cur,
            target_name,
            target_mods=target_mods,
            allow_base_match=allow_base_match,
        )
        for tile, label_exact in candidates:
            pos_key = (round(tile.cx * 1000), round(tile.cy * 1000))
            if pos_key in tried:
                continue
            tried.add(pos_key)
            if guard is not None:
                guard.check_tap(cur, tile.text or target_name, f"select {target_name} for {drink_name}")
            await r.tap(tile, f"{drink_name}: select {target_name}")
            await nap(r, 0.5)
            selected = await r._scene(lambda v: v.ts > cur.ts, f"{drink_name} pile selection", 10.0)
            if selected.ts <= cur.ts:
                raise Failed(f"{drink_name}: stale screen after tapping pile card {target_name}")
            confirm = battle_targets.pile_picker_selection_matches(
                selected,
                target_name,
                target_mods=target_mods,
                label_exact=label_exact,
                allow_base_match=allow_base_match,
            )
            if confirm is not None:
                await _confirm_selection(selected, confirm)
                return True, selected
            log.info(
                "P-drink %s candidate tile for %s rejected on selection preview; observed=%s",
                drink_name, target_name, _describe_modal_elements(selected),
            )
            if battle_targets.pile_picker_modal(selected) is None:
                raise Failed(f"{drink_name}: pile picker lost after tapping candidate {target_name}")
            cur = selected
        return False, cur

    async def _scroll_step(cur: View, notches: int) -> tuple[bool, View]:
        anchor = battle_targets.pile_picker_scroll_anchor(cur, size=cur.size or (W, H))
        if anchor is None:
            return False, cur
        page_sig = _pile_picker_page_signature(cur)
        prev_frame = await r.frame() if hasattr(r, "frame") else None
        if hasattr(r, "wheel"):
            await r.wheel(*anchor, notches)
        elif hasattr(r, "drag"):
            span = battle_targets.pile_picker_scroll_drag(cur, down=notches > 0)
            if span is None:
                return False, cur
            start, end = span
            await r.drag(start, end, f"{drink_name}: scroll pile picker {'down' if notches > 0 else 'up'}")
        else:
            return False, cur
        if hasattr(r, "frame"):
            await _wait_scroll_frame(r, prev_frame, notches=notches, expect_change=True)
        else:
            await nap(r, 0.4)
        next_modal = await r._scene(lambda v: v.ts > cur.ts, f"{drink_name} pile scroll", 10.0)
        if next_modal.ts <= cur.ts or battle_targets.pile_picker_modal(next_modal) is None:
            log.warning("P-drink %s pile picker lost during scroll: %s", drink_name, _describe_modal_elements(next_modal))
            raise Failed(f"{drink_name}: pile picker lost during scroll")
        return _pile_picker_page_signature(next_modal) != page_sig, next_modal

    found, modal = await _try_page(modal)
    if found:
        return
    seen_sigs: set[tuple[tuple[str, str], ...]] = {_pile_picker_page_signature(modal)}
    down_steps = 0
    for _ in range(max_scrolls):
        moved, next_modal = await _scroll_step(modal, 6)
        modal = next_modal
        if not moved:
            break
        down_steps += 1
        sig = _pile_picker_page_signature(modal)
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            found, modal = await _try_page(modal)
            if found:
                return

    if initial_modal is not None:
        for _ in range(max_scrolls + down_steps):
            moved, next_modal = await _scroll_step(modal, -6)
            modal = next_modal
            if not moved:
                break
            sig = _pile_picker_page_signature(modal)
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                found, modal = await _try_page(modal)
                if found:
                    return

    log.warning(
        "P-drink %s target %r unverified/not found in pile picker; observed=%s",
        drink_name, pile_target, _describe_modal_elements(modal),
    )
    raise Failed(f"{drink_name}: target {pile_target!r} not found or unverified in pile picker")


async def use_drink(
    r: Run,
    slot: int,
    drink_name: str,
    *,
    coord: tuple[int, int],
    guard: ProduceGuard | None = None,
    cur_view: View | None = None,
    pile_target: tuple[str, tuple[int, ...]] | None = None,
    allow_base_match: bool = False,
) -> bool:
    """Confirm a supported drink only. After 使う, uncertainty must stop the run, never retry the spend."""
    from gk.agent.actions import Failed

    canon_name = supply.canonical_drink_name(drink_name)
    drink = sim.load_drinks().get(canon_name) if canon_name is not None else None
    if drink is None or not drink.parsed or _unsupported_pile_drink(drink):
        raise Failed(f"{drink_name}: unsupported P-drink confirmation or pile picker")
    drink_name = drink.name
    is_pile = _pile_drink(drink)
    if is_pile:
        if (not isinstance(pile_target, tuple) or len(pile_target) != 2
                or not isinstance(pile_target[0], str) or not pile_target[0]
                or not isinstance(pile_target[1], tuple)):
            raise Failed(f"{drink_name}: unsupported P-drink confirmation or missing pile target")
    elif pile_target is not None:
        raise Failed(f"{drink_name}: unexpected pile target for non-pile P-drink")
    if guard is not None:
        v0 = cur_view
        if v0 is None:
            v0 = await r._scene(lambda v: True, "P-drink tap", 5.0)
        guard.check_tap(v0, drink_name, f"select P-drink slot {slot} ({drink_name})")
    await r.poke(coord[0], coord[1])
    await nap(r, 0.5)
    confirm_view: View | None = None
    try:
        confirm_view = await r._scene(
            _is_drink_modal_view,
            "P-drink confirm",
            15.0,
        )
    except Exception:  # noqa: BLE001 - timeout/Failed when confirm popup never appears
        try:
            confirm_view = await r._scene(lambda v: cur_view is None or v.ts>cur_view.ts, "P-drink dismiss check", 8.0)
        except Exception:  # noqa: BLE001
            return False
    if cur_view is not None and confirm_view.ts <= cur_view.ts:
        raise Failed(f"{drink_name}: stale P-drink detail")
    use_btn = _drink_button(confirm_view, "使う")
    if (getattr(r, "road_produce", False) and (not use_btn or not _drink_modal_matches(confirm_view, drink_name))
            and _drink_incomplete(confirm_view, drink_name)):
        # A partial title or delayed control is common while the sheet opens.
        # Re-read the existing dialog once. Never press the inventory slot twice.
        try:
            newer = await r._scene(lambda v: v.ts > confirm_view.ts, "settled drink detail", 3.0)
        except Failed:
            return False
        if newer.ts <= confirm_view.ts or not _is_drink_modal_view(newer):
            log.info("P-drink %s withheld: no fresh matching detail", drink_name)
            return False
        confirm_view = newer
        use_btn = _drink_button(newer, "使う")
    if use_btn is None or not _drink_modal_matches(confirm_view, drink_name):
        log.info("P-drink %s detail rejected: enabled_use=%s matched_title=%s observed=%s",
                 drink_name, bool(use_btn), _drink_modal_matches(confirm_view, drink_name),
                 [(e.kind, e.text, e.state) for e in confirm_view.elements if e.kind in ("text","button","tile")])
        if (any(_is_drink_header(e.text) for e in confirm_view.elements)
                and (close_btn := _drink_modal_close_btn(confirm_view))):
            if guard is not None:
                guard.check_tap(confirm_view, close_btn.text, f"dismiss P-drink popup ({drink_name})")
            await r.tap(close_btn, f"dismiss P-drink popup ({drink_name})")
            await nap(r, 0.4)
        return False
    if guard is not None:
        guard.check_tap(confirm_view, use_btn.text, f"confirm P-drink ({drink_name})")
    r.road_drink_state = "unresolved"
    await r.tap(use_btn, f"use P-drink {drink_name}")
    await nap(r, 0.5)
    if is_pile:
        await _pick_pile_drink_card(
            r,
            drink_name,
            pile_target,
            after_ts=confirm_view.ts,
            guard=guard,
            allow_base_match=allow_base_match,
        )
        return True
    post = await r._scene(lambda v: v.ts > confirm_view.ts, "P-drink post", 15.0)
    if post.ts <= confirm_view.ts or any("選択" in norm(e.text) for e in post.elements):
        raise Failed(f"{drink_name}: stale screen or unexpected card choice after 使う")
    if (
        not post.dialog
        and not any(norm(e.text) == "決定" for e in post.elements)
        and (retry_use := _drink_button(post, "使う")) is not None
        and _drink_modal_matches(post, drink_name)
    ):
        # The bottom sheet can still be sliding up when the first 使う tap lands,
        # leaving the exact same verified Pドリンク詳細 modal open with active 使う.
        # Allow one bounded re-tap on the settled button, then re-verify fail-closed.
        log.info("P-drink %s detail still open after first 使う; retrying once on settled button", drink_name)
        if guard is not None:
            guard.check_tap(post, retry_use.text, f"confirm P-drink retry ({drink_name})")
        await r.tap(retry_use, f"use P-drink {drink_name} (retry)")
        await nap(r, 0.5)
        retry_ts = post.ts
        post = await r._scene(lambda v: v.ts > retry_ts, "P-drink post retry", 15.0)
        if post.ts <= retry_ts or any("選択" in norm(e.text) for e in post.elements):
            raise Failed(f"{drink_name}: stale screen or unexpected card choice after 使う")
    if any(norm(e.text) == "決定" for e in post.elements):
        ok = _drink_button(post, "決定")
        if not ok or not _drink_modal_matches(post, drink_name):
            raise Failed(f"{drink_name}: unverified secondary P-drink confirmation")
        if guard is not None:
            guard.check_tap(post, ok.text, f"confirm P-drink modal ({drink_name})")
        await r.tap(ok, f"confirm P-drink {drink_name}")
        await nap(r, 0.5)
        previous_ts = post.ts
        post = await r._scene(lambda v: v.ts > previous_ts, "P-drink settled", 15.0)
        if post.ts <= previous_ts or any("選択" in norm(e.text) or norm(e.text) == "決定" for e in post.elements):
            raise Failed(f"{drink_name}: unresolved secondary P-drink confirmation")
    if post.dialog or _is_drink_modal_view(post):
        raise Failed(f"{drink_name}: P-drink detail still open after 使う")
    return True


def _hud_has_no_statuses(frame) -> bool:
    """True when `frame` is a settled battle HUD with zero visible status diamonds."""
    from gk.agent.lesson_hud import lesson_boxes

    return (
        isinstance(frame, np.ndarray)
        and battle_targets.status(frame) is None
        and (bool(lesson_boxes(frame)) or battle_targets.dial(frame) is not None)
    )


_DRINK_RECONCILE_TIMEOUT = 8.0
_DRINK_RECONCILE_POLL = 0.25
_DRINK_RECONCILE_MAX_ATTEMPTS = 16


async def reconcile_drink(
    r,
    before,
    trial,
    names,
    hud,
    name,
    *,
    timeout: float = _DRINK_RECONCILE_TIMEOUT,
    max_attempts: int = _DRINK_RECONCILE_MAX_ATTEMPTS,
):
    """After 使う, only observe. Never replan with a possibly spent slot."""
    from gk.agent.actions import Failed

    expected = [_drink_match_key(n) for n in trial.remaining_drinks()]
    picked_to_hand = (
        len(trial.s.hand) > len(before.s.hand)
        and any(kind == "hand_pick" for kind, *_ in (trial.s.chosen or ()))
    )
    expected_hand = Counter(resolve.card_key(trial.s.cards[i].name) for i in trial.s.hand) if picked_to_hand else None
    deadline = time.monotonic() + timeout
    reconciled = False
    last_diag: dict[str, Any] = {}
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        after = await read_hud(r, names)
        frame = after.get("frame")
        hud_settled = bool(
            after.get("skip")
            and not after.get("select")
            and frame is not None
            and after.get("turns_left") == hud["turns_left"]
        )
        icons: list = []
        bar_complete = False
        observed_drinks: list[str] = []
        observed_hand = Counter(resolve.card_key(n) for n, _ in (after.get("hand") or ()))
        if hud_settled:
            icons = read_battle_drinks(frame, zukan_root=r.service.cfg.data / "zukan", held_row=True)
            bar_complete = complete_drink_bar(frame, icons)
            observed_drinks = [_drink_match_key(n) for _, n, _ in icons]
            if bar_complete and observed_drinks == expected:
                hand_ok = (
                    not picked_to_hand
                    or (not after.get("hand_partial") and observed_hand == expected_hand)
                )
                if hand_ok:
                    reconciled = True
                    break
        last_diag = {
            "attempt": attempt + 1,
            "skip": bool(after.get("skip")),
            "select": bool(after.get("select")),
            "turns_left": after.get("turns_left"),
            "expected_turns": hud.get("turns_left"),
            "bar_complete": bar_complete,
            "observed_drinks": observed_drinks,
            "expected_drinks": expected,
            "picked_to_hand": picked_to_hand,
            "hand_partial": bool(after.get("hand_partial")),
            "observed_hand": dict(observed_hand),
            "expected_hand": dict(expected_hand) if expected_hand is not None else None,
        }
        if attempt + 1 >= attempts or time.monotonic() >= deadline:
            break
        await nap(r, _DRINK_RECONCILE_POLL)
    if not reconciled:
        log.warning("P-drink %s unresolved inventory after 使う: %s", name, last_diag)
        raise Failed(f"{name}: unresolved inventory after 使う")
    changed = {title: key for title, (key, _) in traces.STATUS.items()
               if traces.status_value(before.s, key) != traces.status_value(trial.s, key)}
    if changed:
        unresolved = next(iter(changed))
        observed: dict = {}
        for attempt in range(3):
            observed_raw = await read_statuses(r)
            observed = observed_raw or {}
            no_status_icons = False
            if observed_raw is None:
                check_frame = await r.frame() if hasattr(r, "frame") else after.get("frame")
                no_status_icons = _hud_has_no_statuses(check_frame)
            unresolved = None
            for title, key in changed.items():
                expected_value = traces.status_value(trial.s, key)
                info = observed.get(title, {})
                if title not in observed:
                    value = 0 if expected_value == 0 and (bool(observed) or no_status_icons) else None
                elif key.startswith("pct:") and info.get("stacks"):
                    value = sum(p for p, _ in info["stacks"])
                elif key in ("focus", "good", "perfect", "impression", "motivation"):
                    value = traces.observed_buff(trial.s, key, info)
                else:
                    value = traces.read_value(info, traces.STATUS[title][1])
                if info.get("ambiguous") or value != expected_value:
                    unresolved = title
                    break
            if unresolved is None:
                break
            if attempt < 2:
                await nap(r, 0.25)
        else:
            log.warning(
                "P-drink %s unresolved %s: expected=%r observed=%r",
                name,
                unresolved,
                traces.status_value(trial.s, changed[unresolved]),
                observed.get(unresolved),
            )
            raise Failed(f"{name}: unresolved {unresolved} after 使う")


def _score_border_flicker(a: int | None, b: int | None) -> bool:
    """True when two scores differ only by a leading/trailing `1` from the rank-card border."""
    if a is None or b is None or a == b:
        return False
    sa, sb = str(a), str(b)
    return sb in (sa + "1", "1" + sa) or sa in (sb + "1", "1" + sb)


async def play_ranked_drink(r: Run, m: Mirror, a: int, stats: dict, hud: dict, names: list[str],
                            guard: ProduceGuard | None, *, forced: tuple | None = None) -> bool:
    """Check the complete searched action before input. Publish its mirror state only after confirmation."""
    from gk.agent.actions import Failed

    if not sim.is_drink_action(a) or a not in stats:
        raise Failed(f"unranked P-drink action {a}")
    slot = sim.drink_slot(a)
    if forced is None:
        forced = getattr(stats, "choices", {}).get(a, ())
    d = m.s.drinks[slot] if 0 <= slot < len(m.s.drinks) else None
    name = d.name if d is not None else f"slot {slot}"

    def withheld(reason, *, stale=False):
        r.road_drink_state = "refused"
        r.road_drink_stale = stale
        r.road_drink_refusal = reason
        log.info("P-drink %s withheld: %s", name, reason)
        return False

    r.road_drink_refusal = None
    if (d is not None and a in sim.legal_actions(m.s)
            and _pile_drink(d) and not forced and not sim.choice_points(m.s, a)):
        reason = f"{d.name} slot {slot}: no available pile target or destination"
        if getattr(r, "road_produce", False):
            return withheld(reason)
        raise Failed(reason)
    trial = copy.copy(m)
    trial.s, trial.rng = m.s.copy(), copy.copy(m.rng)
    name = trial.play_drink(slot, forced)
    pile_target, pile_refusal = _check_pile_drink_target(m, slot, name, forced)
    if pile_refusal is not None:
        if getattr(r, "road_produce", False):
            return withheld(pile_refusal)
        raise Failed(pile_refusal)
    if trial.s.chosen and pile_target is None:
        raise Failed(f"{name} slot {slot} target {forced!r}: unexpected drink choice without pile target")
    # The scene started alongside search can predate the decision. Read both the
    # guard scene and the actual battle HUD again, including the current icon row.
    if hud.get("hand_partial"):
        return withheld("incomplete searched hand", stale=True)
    expected_hand = [resolve.card_key(m.s.cards[i].name) for i in m.s.hand]
    for attempt in range(3):
        since = time.time()
        try:
            view = await r._scene(lambda v: v.ts >= since, "current P-drink inventory", 15.0)
        except Failed as exc:
            if not str(exc).startswith("waited "):
                raise
            return withheld("no fresh toolbar scene before timeout", stale=True)
        if view.ts < since or view.dialog or _is_drink_modal_view(view):
            raise Failed(f"{name}: stale or obstructed P-drink inventory")
        current = await read_hud(r, names)
        score_flicker = (
            current.get("type") == hud.get("type")
            and all(current.get(k) == hud.get(k) for k in ("turns_left", "hp", "genki"))
            and _score_border_flicker(hud.get("score"), current.get("score"))
        )
        changed = [k for k in ("skip", "select", "turns_left", "hp", "genki", "type", "score")
                   if current.get(k) != hud.get(k) and not (k == "score" and score_flicker)]
        if (not current.get("skip") or current.get("select") or not current.get("turns_left")
                or any(current.get(k) != hud.get(k) and None not in (current.get(k), hud.get(k))
                       and not (k == "score" and score_flicker)
                       for k in ("turns_left", "hp", "genki", "type", "score"))):
            if getattr(r, "road_produce", False):
                # Still before input. Never use a slot from the preceding animation.
                return withheld(f"battle changed after search ({changed or ['hand']})", stale=True)
            raise Failed(f"{name}: battle changed or incomplete after search")
        if expected_hand and not current.get("hand"):
            if attempt < 2:
                await nap(r, .15)
                continue
            if getattr(r, "road_produce", False):
                return withheld("battle changed after search (['hand'])", stale=True)
            raise Failed(f"{name}: battle changed or incomplete after search")
        seen = [resolve.card_key(n) for n, _ in current["hand"]]
        if (not current.get("hand_partial") and seen == expected_hand
                and all(current.get(k) == hud.get(k) or (k == "score" and score_flicker)
                        for k in ("turns_left", "hp", "genki", "type", "score"))):
            if score_flicker:
                log.info("P-drink %s ignoring score border OCR flicker %r -> %r (other HUD fields identical)",
                         name, hud.get("score"), current.get("score"))
            break
        if len(seen) == len(expected_hand) and not current.get("hand_partial") and seen != expected_hand:
            if getattr(r, "road_produce", False):
                return withheld(f"hand changed {expected_hand} → {seen}", stale=True)
            raise Failed(f"{name}: battle changed (hand mismatch)")
        if attempt < 2:
            await nap(r, .15)
    else:
        # No game input was sent. Re-read the hand and rerank all actions.
        return withheld(f"incomplete or unstable HUD {seen} vs {expected_hand}", stale=True)
    frame = current["frame"]
    icons = read_battle_drinks(frame, zukan_root=r.service.cfg.data / "zukan", held_row=True)
    bar_complete = complete_drink_bar(frame, icons)
    if not icons and bar_complete:
        await _notify_inventory(r, [], "toolbar")
        return withheld("toolbar verified empty")
    tiles = read_battle_drinks(view)
    expected = [_drink_match_key(n) for n in m.remaining_drinks()]
    if (icons and bar_complete and [_drink_match_key(n) for _, n, _ in icons] == expected
            and _tiles_shadow_verified_icons(icons, tiles)):
        # All 3 toolbar slots are verified by the circular-masked icon reader and empty-cup
        # template; ignore overlapping unmasked square-tile re-reads of those same slots.
        tiles = []
    if any([_drink_match_key(n) for _, n, _ in row] != expected for row in (icons, tiles) if row):
        return withheld(f"inventory conflict, expected={expected} icons={icons} tiles={tiles}")
    live = icons or tiles
    target = drink_screen_coord(m.s.drinks, slot, live_drinks=live)
    if target is None:
        return withheld(f"could not bind mirror slot {slot} to {live}")
    screen_slot, (x, y) = target
    if frame is None or not (0 < x < W and 0 < y < H):
        return withheld("unlocated slot in current frame")
    x, y = round(x * frame.shape[1] / W), round(y * frame.shape[0] / H)
    if not (0 < x < frame.shape[1] and 0 < y < frame.shape[0]):
        return withheld("slot outside current frame")
    r.road_drink_state = "attempted"
    use_kwargs = {"coord": (x, y), "guard": guard, "cur_view": view}
    if pile_target is not None:
        use_kwargs["pile_target"] = pile_target
        use_kwargs["allow_base_match"] = _pile_target_allows_base_match(m.s, pile_target[0])
    if not await use_drink(r, screen_slot, name, **use_kwargs):
        return withheld("unverified drink detail or use control")
    r.road_drink_state = "unresolved"
    await reconcile_drink(r, m, trial, names, hud, name)
    r.road_drink_state = "confirmed"
    m.s, m.rng = trial.s, trial.rng
    await _notify_inventory(r, m.remaining_drinks(), "confirmed_use")
    return True


def _sync_drink_exam_cfg(exam: dict, config: dict, names: list[str]) -> dict:
    """Update a lesson's `drink_exam_cfg` to match the live pile-scanned `config` deck, items,
    and per-copy `custom_instances` (preventing stale index `ValueError` after W9 training)."""
    inst_map = copy.deepcopy(config.get("custom_instances") or {})
    inst_names = {
        row["name"]
        for row in inst_map.values()
        if isinstance(row, dict) and row.get("name")
    }
    merged_custom = {
        k: v
        for k, v in {**exam.get("custom", {}), **config.get("custom", {})}.items()
        if k not in inst_names
    }
    exam.pop("rules", None)
    exam.update(deck=config["deck"], drinks=names, items=config["items"], custom=merged_custom)
    if inst_map:
        exam["custom_instances"] = inst_map
    else:
        exam.pop("custom_instances", None)
    return exam


def _enrich_battle_utility(
    battle_spec: dict | None,
    s: sim.State,
    *,
    is_lesson: bool,
) -> dict | None:
    """Upgrade `battle_spec['battle_utility']` with live lesson `E[Eval]` targets/stats or
    exact rival-scaled multi-tier exam rank cliffs before attaching it to `s`."""
    from gk.exam import produce_pick

    if not isinstance(battle_spec, dict):
        return None
    utility = battle_spec.get("battle_utility")
    if not isinstance(utility, dict):
        return None
    try:
        week = int(battle_spec.get("week") or (18 if battle_spec.get("kind") == "final" else 10 if not is_lesson else 12))
        total_weeks = int(battle_spec.get("total_weeks") or produce_pick.LEGEND_TOTAL_WEEKS)
        midterm_week = int(battle_spec.get("midterm_week") or produce_pick.LEGEND_MIDTERM_WEEK)
        if is_lesson:
            exam_cfg = battle_spec.get("drink_exam_cfg")
            stats = (
                exam_cfg.get("stats")
                if isinstance(exam_cfg, Mapping) and exam_cfg.get("stats")
                else battle_spec.get("stats")
            )
            growth_pct = (
                exam_cfg.get("growth_pct")
                if isinstance(exam_cfg, Mapping) and exam_cfg.get("growth_pct")
                else battle_spec.get("growth_pct")
            )
            growth_mult = None
            if isinstance(growth_pct, Mapping):
                growth_mult = {k: 1.0 + float(growth_pct.get(k, 0.0) or 0.0) / 100.0 for k in produce_pick.TYPES}
            enriched = produce_pick.battle_utility_for_week(
                week,
                is_lesson=True,
                stamina=int(s.stamina),
                max_stamina=int(s.max_stamina),
                clear_score=int(s.clear_score) if s.clear_score is not None else battle_spec.get("clear_score"),
                perfect_score=int(s.perfect_score) if s.perfect_score is not None else battle_spec.get("perfect_score"),
                stats=stats,
                growth_mult=growth_mult,
                lesson_stat=battle_spec.get("turn_type"),
                total_weeks=total_weeks,
                midterm_week=midterm_week,
            )
            if "drink_values" in utility:
                enriched["drink_values"] = list(utility["drink_values"])
            battle_spec["battle_utility"] = enriched
            return enriched
        if battle_spec.get("rivals"):
            fail_score = int(battle_spec.get("pass_target_score") or utility.get("fail_score") or 0)
            enriched = produce_pick.battle_utility_for_week(
                week,
                is_lesson=False,
                stamina=int(s.stamina),
                max_stamina=int(s.max_stamina),
                fail_score=fail_score,
                rivals=battle_spec["rivals"],
                total_weeks=total_weeks,
                midterm_week=midterm_week,
            )
            battle_spec["battle_utility"] = enriched
            return enriched
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
        pass
    return utility


async def _lesson_drink_reserve(r: Run, battle_spec: dict, config: dict, s: sim.State) -> None:
    """Value the actual remaining inventory once, after the piles and any trace resume."""
    from gk.exam import produce_pick

    exam = battle_spec.pop("drink_exam_cfg", None)
    utility = battle_spec.get("battle_utility")
    names = [d.name for d in s.drinks if d is not None]
    if not exam or not isinstance(utility, dict) or not names:
        return
    _sync_drink_exam_cfg(exam, config, names)
    try:
        reserve = await asyncio.to_thread(produce_pick.drink_reserve, exam)
        if reserve["drinks"] != names or len(reserve["drink_values"]) != len(names):
            raise ValueError("drink forecast does not match the live inventory")
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        # POLICY[BATTLE-04] Keep fallback utility when the slot forecast fails.
        await r.step(f"drink forecast unavailable, using default battle utility: {exc}", "warn")
        return
    # A replay keeps holes at consumed slots. Mirror.play_drink never compacts the list.
    values = iter(reserve["drink_values"])
    utility["drink_values"] = [next(values) if d is not None else 0.0 for d in s.drinks]
    if isinstance(utility.get("lesson_eval"), dict) and len(reserve.get("exam_values") or ()) == len(names):
        ex_iter = iter(reserve["exam_values"])
        utility["lesson_eval"]["drink_exam_values"] = [next(ex_iter) if d is not None else 0.0 for d in s.drinks]
        utility["lesson_eval"]["refill_values"] = list(reserve.get("refill_values") or [])
        utility["lesson_eval"]["drink_capacity"] = int(reserve.get("capacity") or 3)
    battle_spec["drink_reserve"] = config["drink_reserve"] = reserve
    await r.step(f"drink forecast: {json.dumps(reserve, ensure_ascii=False)}")


def cached_lesson_opening(r: Run, hud: dict, spec: dict, *, grid=None):
    """Reuse the battle-local opening, never a permanent inventory or an input plan."""
    windows = getattr(r, "lesson_trace_windows", None)
    if not windows or not hud.get("lesson_dial") or hud.get("select") or not hud.get("hand"):
        return None
    try:
        cur = current_battle(r)
        if (cur["idol"] != r.args["idol"] or cur["stage_key"] != "produce-lesson"
                or Path(cur["trace"]).name != cur["trace"]):
            return None
        path = r.service.cfg.data / "road" / "traces" / cur["trace"]
        now = lesson_position(hud["turns_left"], spec["turns"])
        if now <= 1 or not lesson_trace_fits(path, now, spec["turns"], spec):
            return None
        cfg = json.loads(traces.snapshot_path(path).read_text())
        rows, _ = traces.read_file(path)
        report = cfg["deck_read"]
        if (cfg["idol"] != cur["idol"] or cfg["stage_key"] != cur["stage_key"]
                or cfg["turns"] != [spec["turn_type"]] * spec["turns"]
                or not any(a <= cfg["saved"] <= rows[0]["t"] <= b for a, b in windows)
                or not any(a <= rows[-1]["t"] <= b for a, b in windows)
                or not report["opening"] or report["source"] != "piles" or report["turn_at_scan"] != 1):
            return None
        deck = cfg["deck"]
        zones = report["zones"]
        counts = {z: len(zones[z]) for z in pile_scan.ZONES}
        if (deck != [c for z in pile_scan.ZONES for c in zones[z]]
                or report["tab_count"] != len(deck) or report["counts"] != counts
                or (not report["complete"] and sum(
                    p["counts"] == p["observed"] == counts and p["tab_count"] == len(deck)
                    for p in report["passes"]) < 2)):
            return None
        after = rows[-1]["sim_after"]
        if grid is not None:
            # A model score can disagree with a real card's damage. Prove
            # the inventory independently. Current score and buffs come from
            # the next HUD and status read, never from this inventory proof.
            if (not report["complete"] or report["stop"] != "repeat" or cfg["rules"]["partial"]
                    or report["observed"] != counts or report["observed_count"] != len(deck)
                    or any(not any(a <= row["t"] <= b for a, b in windows) for row in rows)
                    or not hud.get("skip") or hud.get("hand_partial") or cfg.get("custom_instances")
                    or not after["plays_left"] or rows[-1]["turn"] != now or hud.get("select")
                    or any(not isinstance(row.get("t"), (int, float)) for row in rows)
                    or not rows[-1]["hud"]["score"] <= hud["score"] < spec["perfect_score"]
                    or any(row.get("hand_partial") is not False or row["hand_count"] != len(row["hand"])
                           or row.get("misplay") or row.get("choices") or row.get("prev_landed") is False
                           or not row.get("lifts") or row["lifts"][-1][-1] != "ok"
                           or resolve.card_key(row["lifts"][-1][1]) != resolve.card_key(row["play"])
                           for row in rows)):
                return None
            replay = traces.run(rows, traces.compiled(cfg), follow=True, upto=len(rows), strict_draws=True)
            state = replay[-1]["state"]
            live = {k:[state.cards[i].name for i in getattr(state, attr)]
                    for k,attr in zip(pile_scan.ZONES, ("hand","deck","discard","removed"),strict=True)}
            if (not all(e["ok"] for e in replay if e["at"]=="play")
                    or state.turn != now or state.held or state.done or state.turn_over
                    or (state.stamina,state.genki)!=(hud["hp"],hud["genki"])
                    or [resolve.card_key(n) for n,_ in hud["hand"]] != list(map(resolve.card_key,live["手札"]))):
                return None
            close = pile_scan.verified_lesson_grid(grid, live, r.tapped_at)
            return (cfg, close) if close else None
        if (rows[-1]["turn"] + int(after["plays_left"] == 0 or rows[-1].get("play") == "SKIP") != now or after["stamina"] != hud["hp"]
                or after["score"] != hud["score"] or after["genki"] != hud["genki"]
                or Counter(resolve.card_key(n) for n, _ in hud["hand"]) - Counter(map(resolve.card_key, deck))):
            return None
        return cfg
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def verified_exam_opening(r: Run, hud: dict, spec: dict) -> tuple[dict | None, list | None]:
    """An optional optimization. Missing evidence always uses the normal fresh scan."""
    from gk.agent import exam_checkpoint

    try:
        if getattr(r, "verified_preview", None):
            raise ValueError("a clipped variant needs independent inventory verification")
        data = r.service.cfg.data
        live, complete = battle_drink_read(hud, hud, data / "zukan")
        if not complete:
            raise ValueError("incomplete drink toolbar")
        snapshot = exam_checkpoint.recover(
            data, current_battle(r), r.exam_resume_scope, r.args["resume_exam"], r.args["idol"],
            spec, r.verified_exam, r.verified_exam_hud, hud, [n for _, n, _ in live])
        return snapshot, live
    except Exception as exc:
        log.info("exam resume: refreshing inventory (%s)", exc)
        return None, None


async def _maybe_recover_open_pile_picker(
    r: Run,
    battle_spec: dict,
    lib: dict,
    *,
    budget: float,
    guard: ProduceGuard | None = None,
    is_lesson: bool = True,
    view: View | None = None,
    dry_run: bool = False,
) -> bool:
    """Fail-closed `resume_lesson` / `resume_exam` recovery when paused inside an open battle pile-picker modal."""
    from gk.agent.actions import Failed

    if is_lesson:
        windows = getattr(r, "lesson_trace_windows", None)
        expected_stage_key = "produce-lesson"
        mode_label = "resume_lesson"
        objective = "lesson"
    else:
        windows = getattr(r, "exam_trace_windows", None)
        exam_kind = battle_spec.get("kind") if isinstance(battle_spec, dict) else None
        if exam_kind not in ("midterm", "final"):
            raise Failed("resume_exam pile picker: invalid exam kind")
        expected_stage_key = f"produce-{exam_kind}"
        mode_label = "resume_exam"
        objective = "mean"
    if not windows:
        return False
    if view is None:
        view = getattr(getattr(r, "service", None), "view", None)
    if (view is None or not battle_targets.is_battle_pile_picker(view)) and hasattr(r, "_scene"):
        try:
            view = await r._scene(lambda v: True, f"{mode_label} entry check", 3.0)
        except Exception:
            view = None
    if view is None or not battle_targets.is_battle_pile_picker(view):
        return False
    modal = battle_targets.pile_picker_modal(view)
    if modal is None:
        return False
    _, tiles = modal
    cur = current_battle(r)
    trace_file = str(cur.get("trace") or "")
    if (cur.get("idol") != r.args.get("idol") or cur.get("stage_key") != expected_stage_key
            or not trace_file or Path(trace_file).name != trace_file):
        raise Failed(f"{mode_label} pile picker: no matching {expected_stage_key} trace in current.json")
    path = r.service.cfg.data / "road" / "traces" / trace_file
    snap_path = traces.snapshot_path(path)
    state_snap_path = traces.state_snapshot_path(path)
    kind_noun = "lesson" if is_lesson else "exam"
    if not state_snap_path.is_file():
        raise Failed(f"{mode_label} pile picker: missing {kind_noun} trace or state snapshot")
    rows, marks = traces.read_file(path) if path.is_file() else ([], [])
    if traces.final_mark(marks):
        raise Failed(f"{mode_label} pile picker: {kind_noun} trace already has final mark")
    if rows and not snap_path.is_file():
        raise Failed(f"{mode_label} pile picker: missing {kind_noun} trace or state snapshot")
    expected_total = int(battle_spec["turns"])
    expected_turns = [battle_spec["turn_type"]] * expected_total if is_lesson else None
    snap_meta = json.loads(state_snap_path.read_text())
    expected_row_t = rows[-1].get("t") if rows else None
    if (not isinstance(snap_meta, dict) or not isinstance(snap_meta.get("state"), dict)
            or snap_meta.get("last_row_t") != expected_row_t
            or (not rows and snap_meta.get("turn") != 1)):
        raise Failed(f"{mode_label} pile picker: state snapshot out of sync with trace")
    snap_state = snap_meta["state"]
    if snap_path.is_file():
        cfg = json.loads(snap_path.read_text())
        turns_ok = (
            cfg.get("turns") == expected_turns
            if is_lesson
            else (isinstance(cfg.get("turns"), list) and len(cfg["turns"]) == expected_total)
        )
        if (cfg.get("idol") != cur["idol"] or cfg.get("stage_key") != expected_stage_key
                or ("is_lesson" in cfg and bool(cfg["is_lesson"]) != bool(is_lesson))
                or bool(snap_state.get("is_lesson")) != bool(is_lesson)
                or not turns_ok
                or not any(a <= cfg["saved"] <= b for a, b in windows)
                or (rows and not any(a <= rows[-1]["t"] <= b for a, b in windows))):
            raise Failed(f"{mode_label} pile picker: {kind_noun} trace does not match resumed run window")
    else:
        # Turn 1 pause before the first action completes: `.jsonl` and `.config.json` are not yet on disk,
        # so anchor identity and run-window membership on `current.json` + `<trace>.state.json`.
        cur_t = cur.get("t")
        snap_t = snap_meta.get("t")
        turns_ok = (
            snap_state.get("turn_types") == expected_turns
            if is_lesson
            else (isinstance(snap_state.get("turn_types"), list) and len(snap_state["turn_types"]) == expected_total)
        )
        if (not isinstance(cur_t, (int, float)) or not any(a <= cur_t <= b for a, b in windows)
                or not isinstance(snap_t, (int, float)) or not any(a <= snap_t <= b for a, b in windows)
                or bool(snap_state.get("is_lesson")) != bool(is_lesson)
                or snap_state.get("turn") != 1
                or snap_state.get("max_turns") != expected_total
                or not turns_ok):
            raise Failed(f"{mode_label} pile picker: {kind_noun} trace does not match resumed run window")
    s = sim.State.from_snapshot(snap_state, lib=lib)
    expected_op = battle_targets.pile_picker_op(view)
    legal = set(sim.legal_actions(s))
    matching_slots = [
        slot
        for slot, d in enumerate(s.drinks)
        if d is not None
        and _supported_pile_drink(d)
        and (expected_op is None or any(isinstance(e, Zone) and e.op == expected_op for e in d.effects))
        and sim.drink_action(slot) in legal
        and bool(sim.choice_points(s, sim.drink_action(slot)))
    ]
    if len(matching_slots) != 1:
        raise Failed(f"{mode_label} pile picker: expected 1 matching pile drink, found {matching_slots}")
    slot = matching_slots[0]
    drink = s.drinks[slot]
    a = sim.drink_action(slot)
    pile_bases = {resolve.card_key(s.cards[i].name).removesuffix("+") for i in (*s.deck, *s.discard)}
    verified_tiles = 0
    low_conf_mismatches: list[str] = []
    for t in tiles:
        if not t.text:
            continue
        if is_effect_line_name(t.text):
            continue
        tk = resolve.card_key(t.text)
        if not tk or tk.removesuffix("+") not in pile_bases:
            if t.score is not None and t.score < 0.65:
                low_conf_mismatches.append(t.text)
                continue
            raise Failed(f"{mode_label} pile picker: visible tile {t.text!r} not in snapshot pile")
        verified_tiles += 1
    if verified_tiles == 0:
        raise Failed(f"{mode_label} pile picker: no verifiable card tiles in snapshot pile")
    if low_conf_mismatches and (verified_tiles < 8 or len(low_conf_mismatches) > max(1, verified_tiles // 8)):
        raise Failed(
            f"{mode_label} pile picker: visible tile {low_conf_mismatches[0]!r} not in snapshot pile"
        )
    if low_conf_mismatches:
        log.warning(
            "%s pile picker: ignoring %d low-confidence icon mismatch(es) %r (%d verified tiles in pile)",
            mode_label, len(low_conf_mismatches), low_conf_mismatches, verified_tiles,
        )
    if dry_run:
        return True
    m_snap = Mirror.__new__(Mirror)
    m_snap.s = s.copy()
    m_snap.rng = random.Random(0)
    ranked = search.evaluate_choices(s, a, budget=max(0.5, float(budget)), objective=objective)
    candidates: list[tuple] = [row[0] for row in ranked if row and row[0]]
    if not candidates:
        cp = sim.choice_points(s, a)
        if len(cp) == 1 and len(cp[0][1]) == 1:
            candidates = [(cp[0][1][0],)]
    chosen_target: tuple[str, tuple[int, ...]] | None = None
    for forced in candidates:
        target, refusal = _check_pile_drink_target(m_snap, slot, drink.name, forced)
        if target is not None and refusal is None:
            chosen_target = target
            break
    if chosen_target is None:
        raise Failed(f"{mode_label} pile picker: no unambiguous target for {drink.name}")
    await r.step(f"{kind_noun} resume: completing open {drink.name} pile picker -> {chosen_target[0]}")
    await _pick_pile_drink_card(
        r,
        drink.name,
        chosen_target,
        after_ts=0.0,
        guard=guard,
        initial_modal=view,
        allow_base_match=_pile_target_allows_base_match(s, chosen_target[0]),
    )
    m_snap.play_drink(slot, (chosen_target,))
    prev_trace = getattr(r, "road_trace", None)
    r.road_trace = trace_file
    try:
        save_battle_state(
            r,
            m_snap.s,
            last_row_t=snap_meta.get("last_row_t"),
            turns_left=snap_meta.get("turns_left"),
        )
    finally:
        r.road_trace = prev_trace
    return True


async def play_battle(
    r: Run,
    budget: float = 2.0,
    *,
    drinks: list[str] | None = None,
    items: list[str] | dict[str, str] | None = None,
    is_lesson: bool = False,
    clear_score: float | None = None,
    perfect_score: float | None = None,
    objective: str | None = None,
    guard: ProduceGuard | None = None,
    battle_spec: dict | None = None,
) -> str:
    from gk.exam.compiler import compile_stage
    from gk.exam.live import LiveFeed
    from gk.exam.rulelang import stage_rules
    from gk.exam.stage import observed_turn_type, plausible, restage, stage_turns, turn_mults

    r.road_produce = is_lesson or battle_spec is not None or guard is not None or drinks is not None
    r.road_lesson = (dict(battle_spec or {}, clear_score=clear_score, perfect_score=perfect_score)
                     if is_lesson else None)
    r.road_tracked_deck = list(battle_spec["deck"]) if (battle_spec and battle_spec.get("deck")) else None
    passed_items = items
    log.info("timing before the battle: %s", clock(r).line())
    lib = load_cards()
    catalogue = sorted(lib)
    CATALOGUE[:] = catalogue
    zukan = json.loads((r.service.cfg.data / "zukan" / "zukan.json").read_text())
    item_names = sorted({e["name"] for e in zukan["kinds"]["item"]})
    resuming_exam = bool(getattr(r, "verified_exam", None))
    bonus = getattr(r, "verified_exam_bonus", None) if resuming_exam else None
    r.verified_exam_bonus = None
    if is_lesson and battle_spec and getattr(r, "lesson_trace_windows", None):
        if await _maybe_recover_open_pile_picker(r, battle_spec, lib, budget=budget, guard=guard, is_lesson=True):
            r.road_resumed = True
    elif not is_lesson and battle_spec and getattr(r, "exam_trace_windows", None):
        if await _maybe_recover_open_pile_picker(r, battle_spec, lib, budget=budget, guard=guard, is_lesson=False):
            r.road_resumed = True
    hud = await wait_ready(r, catalogue, allow_empty=resuming_exam)
    opening_hud = hud
    if getattr(r, "road_inventory", None) and hud and hud.get("frame") is not None:
        icons, full = battle_drink_read(hud, hud, r.service.cfg.data / "zukan")
        if full:
            await _notify_inventory(r, [name for _, name, _ in icons], "toolbar")
    plan = battle_plan(battle_spec)
    if r.road_produce:
        item_names = [n for n in item_names if resolve.is_produce_legal_item(n, plan=plan)]
    cached = cached_lesson_opening(r, hud, battle_spec) if is_lesson and battle_spec else None
    verified_drinks = None
    if (not is_lesson and battle_spec and getattr(r, "verified_exam", None)
            and getattr(r, "exam_resume_scope", None) and drinks is not None):
        cached, verified_drinks = verified_exam_opening(r, hud, battle_spec)
    fresh_turn1_opening = _is_fresh_turn1_hud(
        opening_hud,
        battle_spec,
        is_resumed=bool(getattr(r, "road_resumed", False) or resuming_exam or cached),
    )
    verified_spec_items = (
        _spec_verified_items(
            battle_spec,
            passed_items=passed_items,
            data_dir=r.service.cfg.data,
            zukan_items=zukan.get("kinds", {}).get("item"),
        )
        if fresh_turn1_opening
        else None
    )
    if cached:
        opening = cached["deck_read"]
        piles = {**opening["zones"], "counts": opening["counts"], "deck_read": dict(opening)}
        if is_lesson:
            await r.step("lesson resume: matching opening trace and HUD, reusing battle inventory")
        else:
            await r.step(f"exam resume: verified opening and replay, skipping inventory scan {opening['resume']}")
    else:
        options = {"plan": plan} if plan else {}
        if is_lesson and battle_spec and getattr(r,"lesson_trace_windows",None):
            options["lesson_resume"] = (hud, battle_spec)
        if verified_spec_items is not None:
            import inspect

            sig = inspect.signature(read_piles)
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            if "skip_items" in sig.parameters or has_varkw:
                options["skip_items"] = True
            if "expected_item_count" in sig.parameters or has_varkw:
                options["expected_item_count"] = len(verified_spec_items)
        piles = await read_piles(r, catalogue, item_names, **options)
        if cached := piles.pop("verified_lesson", None):
            await r.step("lesson resume: verified opening, strict draw replay and current grid agree")
    deck = [n for p in ("手札", "山札", "捨札", "除外") for n in piles[p]]
    deck_read = piles.get("deck_read") or {}
    want = deck_read.get("tab_count") or sum(piles["counts"].values()) or None
    await r.step(f"deck {len(deck)}/{want}: {', '.join(deck)}")
    reference = getattr(r, "retry_roster", None)
    r.retry_roster = None
    deck_read["source"] = "opening_trace" if cached else "piles"
    if not cached and not deck_read.get("complete"):
        tracked = (battle_spec or {}).get("deck") or []
        if want is None or len(tracked) <= want:
            deck, deck_note = deck_with_spec_fallback(deck, battle_spec)
            if deck_note:
                deck_read["source"] = "tracked"
                await r.step(deck_note, "warn")
                if (reference and not is_lesson and battle_spec.get("kind") == "final"
                        and reference.get("idol") == r.args.get("idol") and not getattr(r, "verified_exam", None)):
                    edits = pile_scan.retry_upgrades(reference, deck, deck_read, opening_hud)
                    if edits:
                        for index, title in edits.items():
                            deck[index] = title
                        deck_read["verified_retry_upgrades"] = list(edits.values())
                        await r.step("retry variants verified on both scans: " + ", ".join(edits.values()))
        if deck_read.get("passes"):
            await r.step(f"partial pile read: {deck_read['observed']}, headers {piles['counts']}, "
                         f"using {deck_read['source']}", "warn")
    from gk.agent import trained_hand
    from gk.exam import instances

    custom_lines = dict(cached["custom"]) if cached else await read_customs(r, piles, deck, zukan)
    spec = battle_spec or {}
    copy_cfg = {}
    if spec.get("custom_cards"):
        # The inventory reader's title map can contain only one text per name.
        # Never promote that accidental last row to every copy of a trained card.
        spec_keys = {resolve.card_key(name) for name in spec["custom_cards"]}
        for k in [k for k in custom_lines if resolve.card_key(k) in spec_keys]:
            custom_lines.pop(k, None)
        copy_cfg = instances.config(deck, spec["custom_cards"], spec.get("custom_receipts", {}),
                                    slots=spec.get("custom_card_slots", {}),
                                    pile_texts=piles.get("copy_texts") if deck_read.get("source") == "piles" else None)
        custom_lines.update(copy_cfg.pop("custom"))
        if cached and cached.get("custom_instances") and not copy_cfg.get("custom_unresolved"):
            cached_rows = cached["custom_instances"]
            expected = {resolve.card_key(v["name"]): (v["record"], v["slot"]) for v in copy_cfg.get("custom_instances", {}).values()}
            if expected != {resolve.card_key(v["name"]): (v["record"], v["slot"]) for v in cached_rows.values()}:
                raise ValueError("verified training receipts changed across resume")
            copy_cfg["custom_instances"] = cached_rows
        for idx, row in copy_cfg.get("custom_instances", {}).items():
            await r.step(f"training {row['name']} ×1, simulation index {idx} ({row['basis']})")

    if battle_spec is not None:
        for n in list(custom_lines):
            if deck.count(n) > 1:
                del custom_lines[n]
                copy_cfg.setdefault("custom_unresolved", []).append(n)
    for note in record_customs(r, custom_lines, deck):
        await r.step(f"memory catalogue: {note}")
    if piles.get("items_skipped") and verified_spec_items:
        items = dict(verified_spec_items)
        await r.step(f"P items: skipped Pアイテム tab using {len(items)} verified battle_spec items")
    else:
        items = dict(piles.get("items", {}))
    dropped_non_produce: dict[str, str] = {}
    if r.road_produce or battle_spec is not None:
        dropped_non_produce = drop_non_produce_items(items, plan=plan)
        if dropped_non_produce:
            await r.step(
                "P items rejected as non-produce tower/stage items: " + ", ".join(dropped_non_produce),
                "warn",
            )
    for name, note in complete_items(items, r.service.cfg.data / "master" / "items.json"):
        await r.step(f"P item {name}: cut off on screen, completed from master data: {note}", "warn")
    for name, note in merge_spec_items(
        items,
        battle_spec=battle_spec,
        passed_items=passed_items,
        idol=r.args.get("idol"),
        data_dir=r.service.cfg.data,
        zukan_items=zukan.get("kinds", {}).get("item"),
    ):
        await r.step(f"P item {name}: missed on screen, merged from produce spec: {note}", "warn")
    if is_lesson and battle_spec and battle_spec.get("perfect_from_master") and perfect_score is not None:
        from gk.agent.slot20 import challenge_lesson_limit

        # A resumed lesson may reveal Challenge items only in the piles. Count them before
        # splitting out map-only items, and never add a bonus to an observed HUD target.
        seen_limit = challenge_lesson_limit(items)
        known_limit = battle_spec.get("lesson_limit_up", 0)
        if seen_limit > known_limit:
            perfect_score += seen_limit - known_limit
            battle_spec.update(lesson_limit_up=seen_limit, perfect_score=int(perfect_score))
            await r.step(f"lesson PERFECT {perfect_score:g} with +{seen_limit} from equipped Challenge items")
    challenge = None
    if battle_spec and "challenge_triggers" in battle_spec:
        from gk.agent.slot20 import CHALLENGE_ITEMS

        # The pile may recover equipped items on a resume. Keep their descriptions in
        # the stage for replay and the console, including when this is only a lesson.
        equipped = list(dict.fromkeys([*battle_spec.get("challenge_items", []), *items]))
        equipped = [name for name in equipped if name in CHALLENGE_ITEMS]
        if equipped:
            challenge = {"items": equipped, "counts": battle_spec["challenge_triggers"]}
            for name in equipped:
                if name not in items:
                    text = _lookup_item_text(name, r.service.cfg.data / "master" / "items.json")
                    if text and not resolve.is_map_only(text):
                        items[name] = text
    map_items = split_map_items(items)
    if map_items:
        await r.step("P items with produce-map effects only (left out of the battle): " + ", ".join(map_items))
    await r.step("P items: " + "; ".join(f"{k}: {v}" for k, v in items.items()))
    names = sorted(set(deck) | {"眠気"})  # cards a battle can add
    if is_lesson:
        r.road_lesson["perfect_score"] = perfect_score
    if verified_drinks is None:
        hud = piles.pop("verified_hud", None) or await wait_ready(r, names, allow_empty=resuming_exam)
    tapped_after_setup_hud = getattr(r, "tapped_at", 0) or 0
    if drinks is not None:
        drinks = _canonicalize_drink_list(drinks)
        if verified_drinks is not None:
            # There was no intervening input. The exact hand and complete
            # drink bar were checked together on the current settled frame.
            live_drinks, complete_bar = verified_drinks, True
        else:
            live_drinks, complete_bar = battle_drink_read(hud, opening_hud, r.service.cfg.data / "zukan")
        if live_drinks or complete_bar:
            hud["held_drinks"] = _canonicalize_drink_list([name for _, name, _ in live_drinks])
            if complete_bar:
                await _notify_inventory(r, list(hud["held_drinks"]), "toolbar")
        if not complete_bar and not live_drinks and getattr(r.service, "view", None) is not None:
            live_drinks = read_battle_drinks(r.service.view)
        if not complete_bar and not live_drinks and not drinks and hasattr(r, "_scene"):
            try:
                v_drinks = await r._scene(lambda v: True, "battle drinks", 2.0)
                live_drinks = read_battle_drinks(v_drinks)
            except Exception:  # noqa: BLE001
                live_drinks = []
        if complete_bar or live_drinks:
            live_names = _canonicalize_drink_list([name for _, name, _ in live_drinks])
            caller_keys = [_drink_match_key(d) for d in drinks if isinstance(d, str)]
            live_keys = [_drink_match_key(n) for n in live_names]
            if not drinks or len(live_names) != len([d for d in drinks if d is not None]) or live_keys != caller_keys:
                await r.step(f"battle drinks synced from screen: {live_names} (caller passed {list(drinks)})")
                drinks = live_names
    if is_lesson:
        # Produce lessons have a single constant turn type and no ターンスケジュール popup.
        sched = {"current": 1, "pct": {}, "later": {}, "events": {}, "pass_rank": None}
    else:
        verified_exam = getattr(r, "verified_exam", None)
        if verified_exam:
            from gk.agent.actions import Failed

            kind, sched, left = verified_exam
            r.verified_exam = None
            if not battle_spec or kind != battle_spec["kind"] or left != hud.get("turns_left"):
                raise Failed("exam identity changed while reading inventory")
        else:
            fast_sched = _fast_schedule_from_spec(
                battle_spec,
                hud,
                is_resumed=bool(getattr(r, "road_resumed", False) or resuming_exam or cached),
            )
            if fast_sched is not None:
                sched = fast_sched
                battle_spec.pop("alternate_exam", None)
                await r.step(
                    f"schedule: skipped ターンスケジュール popup using verified Turn-1 battle_spec "
                    f"({battle_spec.get('kind')}, {hud.get('type')} {hud.get('mult')}%, {hud.get('turns_left')}T)"
                )
            else:
                sched = await read_schedule(r, hud["turns_left"] or 18)
        if battle_spec and confirm_exam_spec(battle_spec, r.args.get("idol") or "", sched, hud["turns_left"]):
            await r.step(f"schedule corrected exam to {battle_spec['kind']} before applying master events")
    now = sched["current"] or 1
    if hud.get("lesson_dial"):
        from gk.agent.actions import Failed

        if any(opening_hud[k] != hud[k] for k in ("turns_left", "hp", "score")):
            raise Failed("lesson HUD changed while reading the deck")
        now = lesson_position(hud["turns_left"], int((battle_spec or {}).get("turns") or 8))
    if not hud["turns_left"]:  # the dial missed: the schedule's last 「Nターン後」 says how many are left
        hud["turns_left"] = max(sched["later"], default=0) + 1
        if is_lesson and hud["turns_left"] <= 1:
            hud["turns_left"] = int(battle_spec["turns"]) if (battle_spec and battle_spec.get("turns")) else 8
    if (
        sched["current"] is None
        and not is_lesson
        and battle_spec
        and battle_spec.get("turns")
        and hud["turns_left"]
        and 1 <= hud["turns_left"] <= int(battle_spec["turns"])
    ):
        now = int(battle_spec["turns"]) - hud["turns_left"] + 1
    total = now + hud["turns_left"] - 1
    if battle_spec and battle_spec.get("turns") and (not sched["later"] and total < int(battle_spec["turns"])):
        total = int(battle_spec["turns"])
    pct = sched["pct"]  # one multiplier per turn type for the whole battle, in %
    known = {k: v / 100 for k, v in pct.items()}  # the ones read (stage_turns fills the rest)
    if is_lesson and not known:
        known = {"vo": 1.0, "da": 1.0, "vi": 1.0}
    spec_mults = battle_spec.get("mults") if (battle_spec and isinstance(battle_spec.get("mults"), dict)) else None
    known, mult_notes = sanitize_setup_mults(known, spec_mults)
    for note in mult_notes:
        await r.step(f"schedule mult: {note}", "warn")
    lesson_turn_type = battle_spec.get("turn_type") if (is_lesson and isinstance(battle_spec, dict)) else None
    default_lesson_type = lesson_turn_type if lesson_turn_type in TYPES.values() else "vo"
    cur_type = (
        next((TYPES[n] for n in TYPES if hud["mult"] and round(known.get(TYPES[n], 0) * 100) == hud["mult"]), None)
        or hud["type"]
        or "?"
    )
    if is_lesson and cur_type not in TYPES.values():
        cur_type = default_lesson_type
    types = ([cur_type if cur_type in TYPES.values() else default_lesson_type] * total) if is_lesson else (["?"] * total)
    types[now - 1] = cur_type
    if cur_type in TYPES.values() and hud["mult"] and cur_type not in known and _sane_mult(hud["mult"] / 100):
        known[cur_type] = hud["mult"] / 100
    for k, typ in sched["later"].items():
        if now + k <= total and typ in TYPES.values():
            types[now + k - 1] = typ
    stg = stage_turns({"mults": known, "turns": types})
    mults = turn_mults(stg)
    events = {now + k: t for k, t in sched["events"].items() if now + k <= total}
    stage_key = stage_history_key(r, battle_spec, is_lesson=is_lesson)
    r.road_stage_key = stage_key
    cur = current_battle(r)
    if hud.get("lesson_dial"):
        r.road_trace = None
        if cur.get("trace") and not lesson_trace_fits(
                r.service.cfg.data / "road" / "traces" / cur["trace"], now, total, r.road_lesson):
            await r.step("lesson: discarded incompatible old trace, rebuilding from verified HUD", "warn")
            cur = {}
    elif bonus is not None:
        from gk.agent.actions import Failed

        if cur != bonus.current or cur.get("stage_key") != stage_key:
            raise Failed("bonus exam trace changed during setup")
    elif not is_lesson and battle_spec and cur.get("trace") and getattr(r, "road_resumed", False):
        if not exam_trace_fits(
                r.service.cfg.data / "road" / "traces" / cur["trace"], now, total, battle_spec):
            await r.step("exam: discarded incompatible old trace, rebuilding from verified HUD", "warn")
            cur = {}
    resumed = None  # the trace a resumed battle goes on in
    # A battle resumed during added turns (ターン追加) often reads sched["current"]=None (now=1) with turns_left<=2.
    was_resumed = getattr(r, "road_resumed", False)
    r.road_resumed = False
    passive_t1_score = False
    if now == 1 and not was_resumed and (hud.get("score") or 0) > 0:
        from gk.exam.compiler import compile_item
        raw_items = cached["items"] if cached else list(items.values())
        compiled_items = [compile_item({"effects": txt})["rules"] for txt in (raw_items or ())]
        passive_t1_score = pile_scan.turn1_passive_opening_score(
            piles.get("counts"),
            {z: list(piles.get(z) or ()) for z in pile_scan.ZONES},
            compiled_items,
            types[0] if types else None,
        )
    is_resumed = now > 1 or was_resumed or ((hud.get("score") or 0) > 0 and not passive_t1_score) or (
        sched["current"] is None and (hud.get("turns_left") or 0) <= 2)
    if is_resumed and cur and SequenceMatcher(None, norm(cur.get("idol") or ""), norm(r.args.get("idol") or "")).ratio() >= 0.75:
        # a battle resumed mid-way (game exit, a restart): the setup never showed, so the stage and the trace
        # come from current.json, written when it started; the trace goes on in the same file. Require
        # `stage_key` compatibility so a finished/aborted Lesson's `current.json` never collides with Midterm.
        if battle_spec is None and not is_lesson and getattr(r, "road_stage", None) is None and cur.get("stage"):
            r.road_stage = cur["stage"]
        cur_trace = str(cur.get("trace") or "")
        cur_sk = cur.get("stage_key")
        same_stage = cur.get("stage") == getattr(r, "road_stage", None)
        same_key = (
            cur_sk == stage_key if cur_sk
            else (not stage_key.startswith("produce-")
                  or f"-{stage_key}-" in cur_trace
                  or not re.search(r"-produce-(?:lesson|midterm|final)-", cur_trace))
        )
        if cur_trace and same_stage and same_key:
            r.road_trace = resumed = cur_trace
            if drinks is not None:
                # The previous scene may predate the last use. A replay cannot
                # treat a missing toolbar read as evidence of an unspent item.
                drinks = _canonicalize_drink_list(hud.get("held_drinks") or [])
    if bonus is not None and not resumed:
        raise Failed("verified bonus exam trace unavailable")
    setup = getattr(r, "road_setup_events", None)
    setup = setup[1] if setup and setup[0] == getattr(r, "road_stage", None) else {}
    events, notes = merge_setup_events(events, setup, now)
    for n in notes:
        await r.step(f"schedule: {n}")
    seen = previous_stage(r, stage_key).get("rivals_seen") or []
    rank = int(r.args.get("rank") or 1)
    read_target = rivals_target(seen, rank)
    await r.step(f"stage: turn {now}/{total}, pass at rank {sched['pass_rank']}, "
                 f"mults {' '.join(f'{k} {v:g}' for k, v in stg['mults'].items())}, turns {' '.join(types)}; "
                 f"events {json.dumps(events, ensure_ascii=False)}")
    hp = hud["hp"]
    if hp is None and is_lesson and battle_spec:
        hp = battle_spec.get("stamina")
    deck_read["turn_at_scan"] = now
    deck_read["opening"] = now == 1 and not is_resumed
    # Keep the in-battle multiset for play and audit. A resumed scan may
    # include generated cards and cannot establish permanent acquisitions.
    handoff_deck = list(deck)
    if battle_spec is not None:
        handoff_deck, deck_read["permanent_inventory"] = pile_scan.permanent_inventory(
            deck, deck_read, battle_spec.get("deck") or [],
        )
    config = {  # the text as read; its compiled rules (below) are what the mirror runs from
        "deck_read": deck_read,
        "idol": r.args.get("idol"), "stage": getattr(r, "road_stage", None), "saved": time.time(),
        **({"stage_key": stage_key} if stage_key.startswith("produce-") else {}),
        "stamina": hp, "pass_rank": sched["pass_rank"], "from_turn": now,
        "mults": stg["mults"], "turns": types,
        "events": {str(k): v for k, v in events.items()}, "items": cached["items"] if cached else list(items.values()),
        "events_setup": {str(k): v for k, v in setup.items()},  # read off the setup's 応援/トラブル icons
        "rivals_seen": seen,  # the others' final Pt on each result of this stage (result_scores)
        "target": read_target,  # beats the rival at the wanted rank in every result seen; None before one
        "extra_draw": None,  # filled below once the status list says whether 応援 is on
        "deck": deck,
        "custom": custom_lines,  # customised cards: {card: gk.exam.customs record}
        **copy_cfg,
    }
    if battle_spec is not None:
        if str(r.args.get("master_check", "1")) != "0":
            config, spec_notes = apply_battle_spec_gimmicks(config, battle_spec)
            if spec_notes:
                await r.step(f"battle_spec: using {len(config['events'])} master gimmicks")
                for n in spec_notes:
                    await r.step(f"battle_spec: {n}")
        if battle_spec.get("rivals") and not config.get("reference"):
            config["reference"] = {
                "source": "produce_master",
                "kind": battle_spec.get("kind"),
                "rivals": list(battle_spec["rivals"]),
                "target": battle_spec.get("target_score"),
                "events": dict(config["events"]),
            }
    else:
        config = await master_check(r, config)
    # the read target only when master data agrees with it (a misread rival can't set it), else master's;
    # for produce exams (`battle_spec`), prefer `battle_spec["target_score"]` over stale pooled `rivals_seen`.
    target, source, target_out_of_band = resolve_battle_target(read_target, config.get("reference"), battle_spec, rank)
    if battle_spec and battle_spec.get("rank_threshold") and not config.get("pass_rank"):
        config["pass_rank"] = int(battle_spec["rank_threshold"])
    config["target"] = target
    if source == "master" and read_target and target_out_of_band:
        await r.step(f"target {target:,} from master data (rank {rank}'s max + 1): the read {read_target:,} "
                     f"over {len(seen)} results is out of its range", "warn")
    elif source == "master" and read_target:
        await r.step(f"target {target:,} from master data (rank {rank}'s max + 1; seen {read_target:,} over {len(seen)} results)")
    elif source == "master":
        await r.step(f"target {target:,} from master data (rank {rank}'s max + 1; no result of this stage seen)")
    elif target:
        await r.step(f"target {target:,} (the rival at rank {rank} over {len(seen)} results)")
    if objective is None:
        objective = "lesson" if is_lesson else (r.args.get("objective") or "mean")
    # POLICY[BATTLE-13] Optimize mean when target probability cannot be priced.
    if objective == "target" and not target:
        await r.step("objective target: no target yet (no result of this stage seen), searching for the mean", "warn")
        objective = "mean"
    goal = target if objective == "target" else None
    config["objective"] = objective
    if battle_spec and battle_spec.get("max_stamina"):
        config["max_stamina"] = max(int(hp or 0), int(battle_spec["max_stamina"]))
    if is_lesson:
        config["is_lesson"] = True
        if clear_score is not None:
            config["clear_score"] = int(round(clear_score))
        if perfect_score is not None:
            config["perfect_score"] = int(round(perfect_score))
    if drinks is not None:
        config["drinks"] = _canonicalize_drink_list(drinks)
    if challenge:
        config["challenge"] = challenge
    config = compile_stage(config)
    save_stage(r, config)
    for what in (config.get("rules") or {}).get("partial") or []:  # 未対応: the engine skips it, so plans ignore it
        await r.step(f"未対応 (the engine can't run it): {what}", "warn")
    ev_rules, item_rules, cards = stage_rules(config)
    m = Mirror(
        deck,
        mults,
        hp if hp is not None else 30,
        lib,
        cards,
        instances=instances.compiled(config),
        drinks=drinks,
        is_lesson=is_lesson,
        clear_score=clear_score,
        perfect_score=perfect_score,
    )
    if is_lesson and battle_spec and battle_spec.get("max_stamina"):
        m.s.max_stamina = max(m.s.stamina, int(battle_spec["max_stamina"]))
    m.s.turn = now
    st = await read_statuses(r)
    if recorder := _battle_recorder(r):
        recorder.battle(m.rng, config, resumed)
    sim.init_observed_stage(m.s, config, ev_rules, item_rules, types, int(bool(st and "応援" in st)), m.rng)
    save_stage(r, {"extra_draw": 1 if st and "応援" in st else 0})
    if resumed:
        await resume_from_trace(r, m, config, now, hud, bonus=bonus)
        for card_name in getattr(r, "road_tracked_deck", None) or ():
            if card_name and card_name not in names:
                names.append(card_name)
        if m.s.turn > now:  # resumed in a turn a ターン追加 added (dial 1): the trace's rows know which one
            now = m.s.turn
            total = m.s.turn + (hud["turns_left"] or 1) - 1
    _align_lesson_extra_turns(m.s, hud)
    hud = await _verify_shield(r, hud, m.s.genki)
    m.sync_hud(st, hud)
    last_st, last_st_turn = st, m.s.turn
    if hud.get("lesson_dial"):
        m.s.score = hud["score"]
    if battle_spec:
        _enrich_battle_utility(battle_spec, m.s, is_lesson=is_lesson)
    if is_lesson and battle_spec:
        await _lesson_drink_reserve(r, battle_spec, config, m.s)
        if "drink_reserve" in config:
            save_stage(r, {"drink_reserve": config["drink_reserve"]})
    utility = battle_spec.get("battle_utility") if isinstance(battle_spec, dict) else None
    if isinstance(utility, dict):  # produce: week-aware terminal utility (docs/architecture.md, BattleUtility)
        sim.set_battle_utility(m.s, utility)
        config["battle_utility"] = dict(utility)
        save_stage(r, {"battle_utility": config["battle_utility"]})
        drink_value = utility.get("drink_values", utility.get("drink_weight", 0))
        le = utility.get("lesson_eval")
        if isinstance(le, Mapping):
            await r.step(
                f"battle utility {utility.get('kind')} (E[Eval]): clear +{float(le.get('eval_delta_clear') or 0):.0f}, "
                f"perfect +{float(le.get('eval_delta_perfect') or 0):.0f}, "
                f"hp {float(le.get('hp_eval_below_cap') or 0):.1f}/{float(le.get('hp_eval_above_cap') or 0):.1f} "
                f"(cap {int(le.get('hp_free_cap') or 0)}), drink {drink_value}"
            )
        else:
            await r.step(
                f"battle utility {utility.get('kind')}: hp {float(utility.get('hp_weight') or 0):.1f}/HP, "
                f"drink {drink_value}, clear +{float(utility.get('clear_bonus') or 0):.0f}"
                + (f", fail < {int(utility['fail_score']):,}" if utility.get("fail_score") else "")
            )
    feed_source = "produce" if (is_lesson or drinks is not None or guard is not None) else "road"
    feed = LiveFeed(feed_source, config, stg, idol=r.args.get("idol"), stage_no=getattr(r, "road_stage", None),
                    send=r.service.send)  # the console's live assist (docs/architecture.md, Exam live feed)
    r.road_feed = feed
    r.road_mirror = m  # pick_choice reads the choices the mirror made (and may redo its play)
    r.road_choices, r.road_pre, r.road_tapped = [], (None, None), []
    try:  # which idol is mid-battle, for a later run that finds the 再開 dialog (cut_idol)
        if getattr(r, "road_trace", None) is None:  # name the trace now, so a resume can carry on in it
            r.road_trace = trace_name(r)
        (r.service.cfg.data / "road" / "current.json").write_text(json.dumps(
            {"idol": r.args.get("idol"), "stage": getattr(r, "road_stage", None), "stage_key": stage_key,
             "trace": r.road_trace, "t": time.time()}, ensure_ascii=False))
    except OSError:
        pass
    last_traced_t: float | None = getattr(r, "_road_last_traced_t", None) if resumed else None
    if not resumed:
        if getattr(r, "road_trace", None):
            _save_trace_config(r, r.service.cfg.data / "road" / "traces" / r.road_trace)
        save_battle_state(r, m.s, last_row_t=None, turns_left=hud.get("turns_left"))
    deal = await attach_deal(r, m, deck, [n for n, _ in hud["hand"]], now == 1 and not resumed)
    await feed.emit(feed.start, m.s)
    log.info("timing battle setup: %s", clock(r).line())
    search_max_rollouts = battle_search_rollouts(r, battle_spec, is_lesson=is_lesson, stage_key=stage_key)
    search_solver = battle_search_solver(r, battle_spec, m.s, is_lesson=is_lesson, stage_key=stage_key)
    if search_solver is not None:
        config["search_solver"] = search_solver
    if search_max_rollouts is not None:
        config["search_max_rollouts"] = search_max_rollouts
        if search_solver is not None and (not is_lesson) and battle_spec is not None:
            effort_label = str((getattr(r, "args", None) or {}).get("effort") or os.environ.get("GK_TERMINAL_EFFORT") or "semifast").strip().lower()
            exam_label = "W18 final exam" if is_final_exam_battle(battle_spec, stage_key, is_lesson=is_lesson) else "exam"
            rollout_suffix = f" (r={search_max_rollouts})" if search_solver.startswith("race:") else ""
            await r.step(f"battle search effort: {exam_label} ({effort_label}) -> solver={search_solver}{rollout_suffix}")
        elif (not is_lesson) and battle_spec is not None and search_max_rollouts == EXAM_ROLLOUTS:
            effort_label = str((getattr(r, "args", None) or {}).get("effort") or os.environ.get("GK_TERMINAL_EFFORT") or "semifast").strip().lower()
            exam_label = "W18 final exam" if is_final_exam_battle(battle_spec, stage_key, is_lesson=is_lesson) else "exam"
            await r.step(f"battle search effort: {exam_label} bumped {effort_label} -> exam (r={search_max_rollouts})")
        else:
            await r.step(f"battle search effort: max_rollouts={search_max_rollouts}")
    elif search_solver is not None:
        await r.step(f"battle search solver: {search_solver}")
    eval_rollout_kw: dict[str, Any] = {}
    if search_max_rollouts is not None:
        eval_rollout_kw["max_rollouts"] = search_max_rollouts
    battle_plan_weights = battle_spec.get("plan_weights") if isinstance(battle_spec, dict) else None
    battle_policy = battle_spec.get("battle_policy") if isinstance(battle_spec, dict) else None
    if battle_plan_weights is not None:
        eval_rollout_kw["plan_weights"] = battle_plan_weights
    if battle_policy is not None:
        eval_rollout_kw["battle_policy"] = battle_policy

    def _solver_for(st_: sim.State) -> str | None:
        return known_solver_for(st_) or search_solver

    if old := getattr(r, "road_ahead", None):  # a search ahead left by a battle that failed mid-way
        await old.drop()
    ahead = r.road_ahead = Ahead(
        lambda st_, b, g, o: search.evaluate(st_, b, target=g, objective=o, solver=_solver_for(st_), **eval_rollout_kw)
    )
    params = (budget, goal, objective)
    dry = None  # the guess's key at a turn change without the list: counted, not searched
    local_skips = 0  # searches ahead not started because gk-actions reads locally (ocr_remote)
    turn_seen = hud["turns_left"]
    extra_seen = hud.get("lesson_extra_turns") or 0
    extra_seen_max_turns = m.s.max_turns
    fast = str(r.args.get("fast", "1")) == "1"  # skip the status list while the mirror and the HUD agree
    script_spec = str(r.args.get("script") or "").strip()
    script = parse_script(script_spec)
    retire_at = parse_retire_at(r.args.get("retire_at"))
    if script or retire_at is not None:
        await r.step(f"scripted mode: script={script_spec or '(none)'}"
                     + (f", retire_at=T{retire_at}" if retire_at is not None else ""))
    # give up a try that cannot reach the target (road-clear only; not on lessons or max-score stages)
    retire = (not is_lesson) and bool(getattr(r, "road_retire", False)) and getattr(r, "road_stage", None) not in MAX_SCORE_STAGES
    ev_turns = {int(k) for k in (config.get("events") or {})}
    status_turn, status_reads, status_skips = now, 1, 0
    low_reads = 0  # HUD score reads in a row below the mirror's
    fresh = True
    played = bool(is_resumed and not hud.get("hand"))  # a card already played this turn: only then can the hand really be empty
    play_idx = 0  # 0-based play index within the current turn (for scripted multi-play turns)
    fresh_status = True  # `st` was read this turn (for the trace)
    misses = 0  # rounds of taps in a row that did not land
    skip_swallows = 0  # consecutive swallowed SKIP rollbacks on the current turn
    check = None  # (mirror before the last play, the card meant): which card landed is checked on the next read
    misplay = None  # {"meant", "played"} when that check found the tap played another card (for the trace)
    tapped = None  # (the card tapped or "SKIP", the hand read before it): checked on the next read (tap_landed)
    prev_landed = None  # that check's answer, for the next trace row
    wrong_lifts = 0  # plays in a row whose select tap lifted another card and whose card was not found
    verified_slots: list[tuple[float, str]] = []
    verified_origin = None  # raw HUD before correction, independent of the mutable hand
    prefer_drag = False  # learned per battle when tap-confirm fails and upward drag lands (Android mobile)
    sure = False  # the last play's card was read lifted before its playing tap: which_landed is not asked
    refused: dict[str, str] = {}
    refused_at = None
    stale_reads = 0

    mismatches = Counter()

    def mismatch(exc, recovery):
        if exclude_mismatch(mismatches, refused_at, exc, recovery):
            refused[exc.name] = str(exc)
        # Bound mismatches independently of unrelated transient HUD reads.
        verified_slots.clear()

    def invalidate_read(reason):
        from gk.agent.actions import Failed
        nonlocal stale_reads
        verified_slots.clear()
        stale_reads += 1
        if stale_reads > 2:
            raise Failed(f"battle observation still unstable after two refreshes: {reason}")

    prev_rivals: list[int | None] | None = None
    pending_hud = (
        hud if (is_lesson and st is None and hud and hud.get("skip") and hud.get("hand")
                and (getattr(r, "tapped_at", 0) or 0) == tapped_after_setup_hud)
        else None
    )
    has_partial = bool((config.get("rules") or {}).get("partial"))
    next_expect_end = False
    while True:
        if pending_hud is not None:
            hud, pending_hud = pending_hud, None
        else:
            hud = await wait_ready(r, names, timeout=60, allow_empty=played, expect_end=next_expect_end)
            next_expect_end = False
        if hud is None:
            await ahead.drop()
            if fast:
                await r.step(f"fast: status list read {status_reads}x, skipped {status_skips} turn changes")
            await r.step(f"searched ahead: {ahead.hits} used, {ahead.misses} dropped"
                         + (f", {local_skips} not started on local OCR" if local_skips else ""))
            break
        raw_turns_left = hud["turns_left"]
        if hud.get("lesson_dial"):
            lesson_position(raw_turns_left, total, turn_seen)
        hud = _scheduled_hud(hud, turn_seen)
        added = 0
        skip_rolled_back = False
        if hud["turns_left"] == turn_seen and not fresh and m.s.turn_over:
            hand_changed = sorted(n for n, _ in hud["hand"]) != sorted(m.s.cards[i].name for i in m.s.hand)
            rivals_up = (not is_lesson) and rivals_advanced(prev_rivals, hud.get("rivals"))
            score_up = hud.get("score") is not None and hud["score"] > m.s.score
            skipped = bool(tapped and tapped[0] == "SKIP")
            not_swallowed = not (check and played_nothing(tapped, hud, check[0]))
            if not_swallowed and (hand_changed or skipped or score_up or rivals_up):
                if hud.get("lesson_dial"):
                    # A redraw or extra play can change the hand without moving the lesson counter.
                    # Require another settled read before advancing the mirror.
                    from gk.agent.actions import Failed

                    again = await wait_ready(r, names, timeout=10, allow_empty=played)
                    if again is None:
                        continue
                    lesson_position(again["turns_left"], total, turn_seen)
                    if not _lesson_turn_end_advanced(
                        turn_seen,
                        again["turns_left"],
                        max_turns=m.s.max_turns,
                        total=total,
                        prev_extra=extra_seen,
                        new_extra=again.get("lesson_extra_turns") or 0,
                        added_since_obs=m.s.max_turns - extra_seen_max_turns,
                    ):
                        if check and _skip_swallowed(tapped, again, check[0]) and skip_swallows < MAX_SKIP_SWALLOWS:
                            skip_swallows += 1
                            m.s = check[0]
                            play_idx = max(0, play_idx - 1)
                            await ahead.drop()
                            await r.step(
                                f"SKIP did not register (lesson counter stayed at {turn_seen} with unchanged "
                                f"hand/HUD); rolling back mirror and retrying ({skip_swallows}/{MAX_SKIP_SWALLOWS})",
                                "warn",
                            )
                            hud = again
                            skip_rolled_back = True
                        else:
                            raise Failed(f"lesson counter stayed at {turn_seen} after turn end")
                    else:
                        hud = again
                elif turn_seen > 1:
                    if is_lesson and raw_turns_left is None:
                        hud = {**hud, "turns_left": turn_seen - 1}
                        await r.step(f"T{m.s.turn + 1}: lesson turn advanced (turns_left {turn_seen} → {turn_seen - 1})")
                    else:
                        again = await wait_ready(r, names, timeout=10, allow_empty=played)
                        cur_hud = again or hud
                        if again and again["turns_left"] and again["turns_left"] < turn_seen:
                            hud = again
                        elif held_dial_shows_next_turn(m.s, cur_hud["type"]):
                            hud = {**cur_hud, "turns_left": turn_seen - 1}
                            await r.step(f"T{m.s.turn + 1}: the dial still reads {turn_seen}, the HUD shows the next "
                                         f"turn's type ({hud['type']}): a turn change")
                        elif (not is_lesson) and (rivals_advanced(prev_rivals, cur_hud.get("rivals")) or rivals_up):
                            hud = {**cur_hud, "turns_left": turn_seen - 1}
                            await r.step(f"T{m.s.turn + 1}: the dial still reads {turn_seen}, rival scores advanced: "
                                         f"a turn change")
                        elif check and _skip_swallowed(tapped, cur_hud, check[0]) and skip_swallows < MAX_SKIP_SWALLOWS:
                            skip_swallows += 1
                            m.s = check[0]
                            play_idx = max(0, play_idx - 1)
                            await ahead.drop()
                            await r.step(
                                f"SKIP did not register (turn counter stayed at {turn_seen} with unchanged "
                                f"hand/HUD); rolling back mirror and retrying ({skip_swallows}/{MAX_SKIP_SWALLOWS})",
                                "warn",
                            )
                            hud = cur_hud
                            skip_rolled_back = True
                        elif is_lesson:
                            hud = {**cur_hud, "turns_left": turn_seen - 1}
                            await r.step(f"T{m.s.turn + 1}: lesson dial still reads {turn_seen}, hand/play advanced: "
                                         f"a turn change")
                if not skip_rolled_back and held_dial_is_added_turn(turn_seen, hud["turns_left"]):
                    added = 1
                    total += 1
                    await r.step(f"a turn was added (now {total})")
        if hud["turns_left"] < turn_seen or added:
            skip_swallows = 0
            verified_slots.clear()
            m.last_verified_row = None
            tapped_before_status = getattr(r, "tapped_at", 0) or 0
            st = None if fast else await read_statuses(r)
            fresh_status = st is not None
            if check and not sure:
                misplay = await follow_landed(r, m, check, hud, st, max(added, turn_seen - hud["turns_left"]))
            if tapped is not None:  # a retry round after a tap that did not land keeps the last answer
                prev_landed = tap_landed(tapped, misplay, None)
            if added:  # the engine did not see it coming (or extra turns remain): keep max_turns aligned
                new_extra = hud.get("lesson_extra_turns") or 0
                _extend_max_turns(m.s, total + max(0, new_extra - 1))
            for _ in range(max(added, turn_seen - hud["turns_left"])):
                m.end_turn()
            hud = await _verify_shield(r, hud, m.s.genki)
            if fast:
                now_turn = total - hud["turns_left"] + 1
                next_scripted = bool(script_turn(script, now_turn)) or should_retire_at(now_turn, retire_at)
                why = "" if should_retire_at(now_turn, retire_at) else status_check_due(
                    m.s, hud, now_turn, ev_turns, status_turn, misplay, partial=has_partial)
                guess = None if next_scripted else turn_change_guess(m.s, hud, total, bool(why), m.known)
                if why and ocr_remote(r) and not next_scripted:
                    ahead.start(guess, params)
                elif why and not next_scripted:
                    local_skips += guess is not None
                elif not next_scripted:
                    dry = search_key(guess) if guess is not None else None
                if why:
                    tapped_before_status = getattr(r, "tapped_at", 0) or 0
                    st = await read_statuses(r)
                    fresh_status = True
                    status_turn = now_turn
                    status_reads += 1
                    await r.step(f"fast: statuses read at T{now_turn} ({why})")
                else:
                    status_skips += 1
            turn_seen = hud["turns_left"]
            extra_seen = hud.get("lesson_extra_turns") or 0
            extra_seen_max_turns = m.s.max_turns
            played = False
            play_idx = 0
            if st is not None or not fast:
                m.s.plays_left = 1
                if st and "スキルカード使用数追加" in st:
                    m.s.plays_left = 1 + st["スキルカード使用数追加"].get("n", 0)
            if st is not None:
                was = {k: v for k, v in trace_state(m.s).items() if k not in ("score", "stamina", "genki")}
            m.sync_hud(st, hud)
            save_battle_state(r, m.s, last_row_t=last_traced_t, turns_left=hud.get("turns_left"))
            if st is not None:
                last_st, last_st_turn = st, m.s.turn
                now_st = {k: v for k, v in trace_state(m.s).items() if k not in ("score", "stamina", "genki")}
                log.info("statuses T%d: %s", total - hud["turns_left"] + 1, "; ".join(
                    f"{k} {was[k]} → {now_st[k]}" for k in now_st if now_st[k] != was[k]) or "as the mirror")
            first = hud
            status_opened = (st is not None) or ((getattr(r, "tapped_at", 0) or 0) != tapped_before_status)
            hud = await _post_status_hud(r, names, first, raw_turns_left,
                                         observed_status=status_opened,
                                         uncertain=bool(misplay or added))
            if hud is None:
                await ahead.drop()
                break
            if hud.get("lesson_dial") and hud["turns_left"] != turn_seen:
                from gk.agent.actions import Failed

                raise Failed(f"lesson counter moved during status read: {turn_seen} to {hud['turns_left']}")
            tl = _scheduled_hud(hud, turn_seen)["turns_left"]
            log.info("second read T%d%s: %s", total - tl + 1, "" if st is not None else " (no list)", "; ".join(
                f"{k} {first.get(k)} → {hud.get(k)}" for k in ("score", "hp", "genki", "turns_left")
                if first.get(k) != hud.get(k)) or "as the first")
        elif not fresh:
            if skip_rolled_back:
                pass
            elif check and played_nothing(tapped, hud, check[0]):
                m.s = check[0]
                play_idx = max(0, play_idx - 1)
                refused[tapped[0]] = refused.get(tapped[0]) or "the tap played nothing"
                await r.step(f"the tap played nothing ({tapped[0]} still in hand, the numbers as before): "
                             f"the mirror takes the play back; {tapped[0]} is out of this decision "
                             f"({refused[tapped[0]]})", "warn")
            elif check and not sure:
                gone = Counter(tapped[1]) - Counter(n for n, _ in hud["hand"]) if tapped else None
                misplay = await follow_landed(r, m, check, hud, None, 0, gone)
            if tapped is not None:
                prev_landed = tap_landed(tapped, misplay, [n for n, _ in hud["hand"]])
            hud = await _verify_shield(r, hud, m.s.genki)
            checked_status, observed = await _same_turn_status(r, hud, m.s.genki)
            if checked_status:
                status_reads += 1
                hud = await _post_shield_hud(r, names, hud, raw_turns_left, m.s)
                if hud is None:
                    await ahead.drop()
                    break
                if hud["turns_left"] < turn_seen:
                    # The play was reconciled above. Let the normal turn boundary handle
                    # the confirmed new hand, without applying the old panel to either turn.
                    check = tapped = None
                    pending_hud = hud
                    await ahead.drop()
                    continue
                if observed is not None:
                    st = last_st = observed
                    last_st_turn = m.s.turn
                    fresh_status = True
            m.sync_hud(observed, hud)
            if not skip_rolled_back and hud.get("lesson_dial") and hud.get("turns_left") == 1:
                cur_extra = hud.get("lesson_extra_turns") or 0
                if cur_extra:
                    _align_lesson_extra_turns(m.s, hud)
                    extra_seen = cur_extra
                    extra_seen_max_turns = m.s.max_turns
        check = tapped = None
        fresh = False
        if hud["score"] is not None and hud["score"] < m.s.score * 0.9:
            # a score never drops, so one low read is a short read; two in a row mean the mirror over-scores
            # (a rule read wrong): take the game's
            low_reads += 1
            if low_reads >= 2:
                await r.step(f"HUD score {hud['score']} below mirror {round(m.s.score)} twice: mirror resynced", "warn")
                m.s.score, low_reads = hud["score"], 0
        elif hud["score"] is not None:
            low_reads = 0
        if hud["score"] is not None and hud["score"] >= m.s.score * 0.9:  # a score never drops; a short read does
            if m.s.score > 2000 and hud["score"] > m.s.score * 2.5 + 20000:
                # an extra digit read (stage 19: 1,201,177 for 120,117) would stick, since scores never drop
                await r.step(f"HUD score {hud['score']} vs mirror {round(m.s.score)}: misread, kept", "warn")
            else:
                m.s.score = hud["score"]
        hud = _scheduled_hud(hud, turn_seen)
        m.s.turn = total - hud["turns_left"] + 1
        if not is_lesson and 1 <= m.s.turn <= len(stg["turns"]):
            kind = observed_turn_type(stg["turns"][m.s.turn - 1], hud["type"], hud["mult"], known)
            if kind != hud["type"]:
                log.info("T%d: kept %s, its multiplier %s%% matches despite label %s",
                         m.s.turn, kind, hud["mult"], hud["type"])
                hud = {**hud, "type": kind}
        if hud["type"] in TYPES.values() and m.s.turn <= len(stg["turns"]):
            new = {"mults": dict(stg["mults"]), "turns": list(stg["turns"])}
            new["turns"][m.s.turn - 1] = hud["type"]
            read = hud["mult"] / 100 if hud["mult"] else None
            adopted, warn = reconcile_hud_mult(read, known.get(hud["type"]), hud["type"])
            if adopted is not None:
                new["mults"][hud["type"]] = known[hud["type"]] = adopted
            if warn:
                await r.step(warn, "warn")
            if new != stg:
                stg = new
                feed.stage = stg
                restage(m.s, stg)
                save_stage(r, {"mults": stg["mults"], "turns": stg["turns"]})
        all_custom = getattr(m, "replayed_custom", None)
        if all_custom is None:
            all_custom = trained_hand.mixed(config)
        mixed = getattr(m, "replayed_training", None)
        if mixed is None:
            mixed = trained_hand.lift_targets(config)
        if mixed and any(n in mixed for n,_ in hud["hand"]) and not hud.get("select"):
            hud = await trained_hand.current_slots(r,hud,names)
        verified_origin = _slot_observation(verified_slots, verified_origin, hud)
        if lifted := getattr(r, "verified_preview", None):
            r.verified_preview = None
            title, centre = lifted
            slots = [(n, cx) for n, cx in hud["hand"]
                     if verified_variant(n, title, [*deck, title]) and abs(cx-centre) < 35]
            if len(slots) == 1:
                record_verified_slot(verified_slots, slots[0][1], title)
                await r.step(f"exam preview verified {title} before re-ranking")
        hand = apply_verified_slots(hud["hand"], verified_slots)
        inst = m.sync_hand([n for n, _ in hand])
        for card_name, _ in hand:
            if card_name and card_name not in names:
                names.append(card_name)
            if getattr(r, "road_tracked_deck", None) is not None and card_name and card_name not in r.road_tracked_deck:
                r.road_tracked_deck.append(card_name)
        at = (m.s.turn, tuple(n for n, _ in hand), hud.get("hp"), hud.get("genki"), hud.get("score"))
        if at != refused_at:
            refused, refused_at = {}, at
        if (hud.get("skip") and not hud.get("select") and not _has_lifted_ui(hud.get("frame"))
                and hand and len(inst) == len(hand)):
            dimmed = detect_dimmed_hand(hud.get("frame"), hand)
            bans_applied, dimmed_refused = apply_dimmed_hand_guards(m, hand, inst, dimmed, refused)
            if bans_applied or dimmed_refused:
                await ahead.drop()
                parts = []
                if bans_applied:
                    parts.append("inferred " + ", ".join(bans_applied))
                if dimmed_refused:
                    parts.append("excluded " + ", ".join(dimmed_refused))
                await r.step(f"T{m.s.turn} dimmed hand cards: {'; '.join(parts)}", "warn")
        needed = {n:v for n,v in mixed.items() if n not in refused}
        prior_row, m.last_verified_row = getattr(m, "last_verified_row", None), None
        if (prior_row and (prior_row.get("turn") != m.s.turn or misplay or prev_landed is False)):
            prior_row = None
        proof = trained_hand.carried_proof(prior_row, hud, hand, needed)
        if proof:
            try:
                sim.align_previews(m.s, proof)
            except ValueError:
                proof = {}  # atomic alignment left the original mirror intact
            else:
                await r.step("confirmed unchanged training copies from the preceding extra play")
        if not proof and needed:
            try:
                proof = await trained_hand.identify(
                    r, m.s, hud, hand, names, needed, verified_slots=verified_slots
                )
            except trained_hand.CardReadMismatch as exc:
                action = await reconsider_exam_lift(r,names,hud,exc.x)
                if not action:
                    raise
                mismatch(exc, action)
                await ahead.drop()
                await r.step(f"{exc.name}: refreshing hand before ranking")
                continue
        if proof is None:
            for n,_ in hand:
                if n in mixed:
                    refused[n] = "training effect unavailable on the unchanged hand"
            await ahead.drop()
            proof = {}
        if proof:
            inst = list(m.s.hand)
        m.s.turn_over, m.s.done = False, False  # the game is asking for a play
        m.s.plays_left = max(1, m.s.plays_left)
        await feed.emit(feed.synced, m.s)  # the new hand shows while the search runs
        if should_retire_at(m.s.turn, retire_at):
            if hud.get("hand_partial"):  # re-read once for a clean post-reshuffle hand before retiring
                again = await wait_ready(r, names, timeout=10, allow_empty=played)
                if again and len(again["hand"]) >= len(hand):
                    hud = again
                    hand = apply_verified_slots(hud["hand"], verified_slots)
                    inst = m.sync_hand([n for n, _ in hand])
            await ahead.drop()
            why = f"T{m.s.turn} reached retire_at={retire_at} (hand: {', '.join(n for n, _ in hand)})"
            await r.step(f"retire: {why}")
            trace(r, retire_trace_row(m, hud, hand, st, fresh_status, prev_landed, misplay))
            trace(r, {"kind": "final", "t": time.time(), "turn": m.s.turn, "result": "retire", "score": None,
                      "rank": None, "rivals": None, "mirror": round(m.s.score), "why": why, "prev_landed": None})
            await feed.emit(feed.end, m.s, result="retire")
            record_deal(r)
            _clear_current_battle(r)
            await retire_battle(r)
            r.road_retired = True
            return f"retired: {why}"
        if dry is not None:
            log.info("ahead: T%d turn change without the list: the guess %s", m.s.turn,
                     "held" if dry == search_key(m.s) else "missed")
            dry = None
        at = (m.s.turn, tuple(n for n, _ in hand), hud.get("hp"), hud.get("genki"), hud.get("score"))
        if at != refused_at:
            refused, refused_at = {}, at
        if (hud.get("skip") and not hud.get("select") and not _has_lifted_ui(hud.get("frame"))
                and hand and len(inst) == len(hand)):
            dimmed = detect_dimmed_hand(hud.get("frame"), hand)
            bans_applied, dimmed_refused = apply_dimmed_hand_guards(m, hand, inst, dimmed, refused)
            if bans_applied or dimmed_refused:
                await ahead.drop()
                parts = []
                if bans_applied:
                    parts.append("inferred " + ", ".join(bans_applied))
                if dimmed_refused:
                    parts.append("excluded " + ", ".join(dimmed_refused))
                await r.step(f"T{m.s.turn} dimmed hand cards: {'; '.join(parts)}", "warn")
        spec_turn = script_turn(script, m.s.turn)
        scripted_a = pick_scripted(m, hand, inst, spec_turn, play_idx, refused=refused)
        if scripted_a is not None:
            await ahead.drop()
            screen = None
            a = scripted_a
            took = 0.0
            stats = {a: (m.s.score, 0)}
            ranked = [(a, (m.s.score, 0))]
            spread = {}
            finals = []
            want_tok = spec_turn[play_idx] if spec_turn and play_idx < len(spec_turn) else "SKIP"
            if a == sim.REST and want_tok.upper() not in ("SKIP", "REST", "PASS", "-"):
                await r.step(f"T{m.s.turn} script: 「{want_tok}」 not playable in hand "
                             f"{[n for n, _ in hand]}; falling back to SKIP", "warn")
            await feed.emit(feed.decide, m.s, stats, a, took)
            await r.step(f"T{m.s.turn} [script] hp {hud['hp']} 元気 {hud['genki']} 好印象 {m.s.impression} "
                         f"やる気 {m.s.motivation} score {hud['score']}: {'SKIP' if a == sim.REST else m.s.cards[a].name}")
        else:
            screen = asyncio.create_task(_selection_scene(r, hud)) if _needs_selection_scene(hud, refused) else None
            t0 = time.perf_counter()
            try:
                with clock(r).span("think"):
                    stats = await ahead.take(m.s, params)
                    if stats is None:
                        stats = await asyncio.to_thread(
                            lambda: search.evaluate(m.s, budget, target=goal, objective=objective,
                                                    solver=_solver_for(m.s), **eval_rollout_kw)
                        )
                        log.info("ahead: T%d searched now, %d rollouts", m.s.turn, rollouts(stats))
                    else:
                        log.info("ahead: T%d searched ahead, used, %d rollouts", m.s.turn, rollouts(stats))
            except BaseException:
                await settle_task(screen)
                raise
            took = time.perf_counter() - t0
            if refused and (gone := drop_refused(m.s, stats, refused)):
                await r.step("unavailable for this decision: " + ", ".join(
                    f"{n} ({refused[n]})" for n in gone), "warn")
            # POLICY[BATTLE-14] Supply Rest when no evaluated action remains.
            if sim.REST not in stats and not any(x != sim.REST for x in stats):
                stats[sim.REST] = (m.s.score, 0) if goal is None else (m.s.score, 0, float(m.s.score >= goal))
            a = search.best(stats)
            if deal and objective in ("mean", "target"):  # a retry of a known deal: an equivalent play not tried yet
                a2, why = deals.explore(stats, a, lambda x: action_name(m.s, x), deal,
                                        played_so_far(r), search.RACE_Z, goal)
                if a2 != a:
                    await r.step(f"T{m.s.turn} explore: {why}")
                    a = a2
            await feed.emit(feed.decide, m.s, stats, a, took)
            ranked = rank_stats(stats)
            spread = search.spread(stats)  # p10 / p90 of each action's simulated finals, for the trace
            finals = doom.search_finals(stats)
            if retire and doom.doomed(finals, target):  # no rollout of any play reaches the target: a lost try
                await settle_task(screen)
                await ahead.drop()
                why = (f"T{m.s.turn}: no rollout of {len(finals)} reaches {target:,} even ×{doom.FIDELITY:g} (best "
                       f"{max(finals):,.0f}, score {hud['score']})")
                await r.step(f"retire: {why}", "warn")
                trace(r, {"kind": "final", "t": time.time(), "turn": m.s.turn, "result": "retire", "score": None,
                          "rank": None, "rivals": None, "mirror": round(m.s.score), "why": why, "prev_landed": None})
                await feed.emit(feed.end, m.s, result="retire")
                record_deal(r)
                await retire_battle(r)
                r.road_retired = True
                return f"retired: {why}"
            desc = format_ranked(m.s, stats, ranked)
            await r.step(f"T{m.s.turn} hp {hud['hp']} 元気 {hud['genki']} 好印象 {m.s.impression} "
                         f"やる気 {m.s.motivation} score {hud['score']}: {desc}")
        if sim.is_drink_action(a):
            choice = start_choice(
                m, a, budget, goal, objective,
                max_rollouts=search_max_rollouts,
                plan_weights=battle_plan_weights,
                battle_policy=battle_policy,
            )
            try:
                await settle_task(screen)
                drink_label = action_name(m.s, a)
                before = trace_state(m.s)
                pre_state = m.s.copy()
                forced = await decide_choice(
                    r, m, a, stats, budget, goal, objective, choice,
                    max_rollouts=search_max_rollouts,
                    plan_weights=battle_plan_weights,
                    battle_policy=battle_policy,
                )
            except BaseException:
                await settle_task(choice, wait=True)
                raise
            if not await play_ranked_drink(r, m, a, stats, hud, names, guard, forced=forced):
                if getattr(r, "road_drink_stale", False):
                    invalidate_read(r.road_drink_refusal)
                    await ahead.drop()
                    await r.step(f"{drink_label}: {r.road_drink_refusal}, refreshing before search", "warn")
                    continue
                refused[drink_label] = getattr(r, "road_drink_refusal", None) or "unverified drink"
                misses += 1
                await r.step(f"{drink_label}: {refused[drink_label]}, replanning", "warn")
                continue
            await feed.emit(feed.played, m.s, a, pre_state)
            drink_row = {"t": time.time(), "turn": m.s.turn, "turns_left": hud["turns_left"], "type": hud["type"],
                      "mult": hud["mult"], "hud": {k: hud[k] for k in ("hp", "genki", "score", "rivals")},
                      "statuses": st if fresh_status else None, "hand": [n for n, _ in hand],
                      "hand_count": hud.get("hand_count", len(hand)), "hand_partial": bool(hud.get("hand_partial")),
                      "play": drink_label,
                      **({"hand_instances": proof, "ranked_slots": _ranked_slots(pre_state, ranked)} if proof else {}),
                      "drink_slot": sim.drink_slot(a),
                      "drink_slots": [d.name if d else None for d in pre_state.drinks],
                      **_trace_rankings(pre_state, ranked, spread, stats),
                      "prev_landed": prev_landed,
                      "best_final": round(max(finals)) if finals else None, "target": target,
                      "sim_before": before, "sim_after": trace_state(m.s),
                      **({"choices": [[k, choice_label(got)] for k, _, got in m.s.chosen]} if m.s.chosen else {}),
                      **({"misplay": misplay} if misplay else {})}
            trace(r, drink_row)
            last_traced_t = drink_row["t"]
            save_battle_state(r, m.s, last_row_t=last_traced_t, turns_left=hud.get("turns_left"))
            log.info("timing T%d %s: %s", m.s.turn, drink_label, clock(r).line())
            check = tapped = None
            misplay = prev_landed = None
            fresh_status = False
            misses = stale_reads = 0
            wrong_lifts = 0
            verified_slots.clear()
            r._wait_expect_popup = bool(sim.choice_points(pre_state, a)) or bool(m.s.chosen)
            continue
        sig = ([n for n, _ in hand], hud["turns_left"])
        choice = start_choice(
            m, a, budget, goal, objective,
            max_rollouts=search_max_rollouts,
            plan_weights=battle_plan_weights,
            battle_policy=battle_policy,
        )  # raced while the taps land (decide_choice)
        lifts: list[list] = []  # per select tap: [x, the title read, lift_verdict] (the trace's `lifts`)
        verified = False  # the selected card's title read as the card meant before the playing tap
        refusal_why: str | None = None
        try:
            for attempt in range(3):  # a tap can be swallowed (an animation, the selected card lifting): check it landed
                if a == sim.REST:
                    await tap_battle_skip(r)
                else:
                    from gk.agent.actions import Failed
                    try:
                        x = _playable_card_x(m.s,a,hand,proof)
                    except Failed as exc:
                        if str(exc).startswith("unmatched or unplayable card instance"):
                            raise trained_hand.CardReadMismatch(m.s.cards[a].name,None,str(exc)) from exc
                        if not str(exc).startswith(("unverified mixed training copies","cannot distinguish modified copies")):
                            raise
                        refused[m.s.cards[a].name] = str(exc)
                        await ahead.drop()
                        await r.step("ambiguous duplicate, ranking other available moves","warn")
                        ok=None
                        break
                    if (attempt or hud.get("select") or _has_lifted_ui(hud.get("frame"))
                            or (screen is not None and (await screen).find("SELECT"))):
                        # another card left selected (stage 24: 覚醒 with 好調 short) keeps taps on the others from
                        # going through, and the turn looped; the stage, away from the cards, deselects it
                        await _deselect_lift(r)
                        await nap(r, 0.4)
                    exact_lift = is_lesson and hud.get("lesson_dial") and (
                        m.s.cards[a].card_type == "trouble" or sum(n == m.s.cards[a].name for n, _ in hand) > 1)
                    if exact_lift:
                        x = await _verified_lesson_x(r, m.s, m.s.hand.index(a), hud, hand, names)
                    use_drag = (attempt == 0 and prefer_drag) or (attempt == 1 and not prefer_drag) or (attempt == 2)
                    if use_drag and not exact_lift and m.s.cards[a].name not in mixed:
                        # Drag directly from the clean unselected card — calling `select_card` first both wastes
                        # 1.2s on Android (where tap-select tooltips do not open) and can leave the card in a
                        # tapped/selected state that prevents upward drag-to-play.
                        verified = False
                        y0, y1 = await _card_motion(r, x, drag_name=m.s.cards[a].name, names=names)
                        await drag_card(r, x, y0, y1)
                    else:
                        meant = m.s.cards[a].name
                        x, verdict, title = await _checked_selection(
                            r, x, meant, catalogue, deck, verified_slots, lifts, hud, names)
                        if verdict == "replan":
                            ok = None
                            break
                        if (meant in all_custom and verdict != "wrong"
                                and trained_hand.training_suffix(meant, title, all_custom[meant])):
                            # Multi-copy cards still require the same physical slot and a new full effect read below.
                            slot_proof = proof.get(str(m.s.hand.index(a)), {})
                            if meant in mixed and not (slot_proof.get("custom") or slot_proof.get("battle_growth")):
                                raise trained_hand.CardReadMismatch(meant, x, "training marker changed")
                            verdict, title = "ok", meant
                        if is_lesson and verdict == "unknown" and not title:
                            # Only a known preview may be dismissed. An unseen change to the
                            # hand, health or turn is never grounds for a second click.
                            frame = await r.frame()
                            if battle_targets.tooltip(frame) and battle_targets.selected_card(frame, x):
                                await _deselect_lift(r)
                                await nap(r, .35)
                            first = await read_hud(r, names)
                            second = await read_hud(r, names)
                            outcome = settled_preview_decision(hud, first, second, meant)
                            if outcome and not any(battle_targets.tooltip(h["frame"])
                                                   or battle_targets.selected_card(h["frame"], None)
                                                   for h in (first, second)):
                                if outcome == "replan":
                                    await r.step(f"{meant}: score settled at {second['score']}, re-ranking hand")
                                else:
                                    refused[meant] = "no preview after verified unchanged hand"
                                    await r.step(f"{meant}: no preview, ranking remaining actions", "warn")
                                await ahead.drop()
                                ok = None
                                break
                        if not is_lesson and verdict=="unknown" and getattr(r,"road_produce",False):
                            settled=await reconsider_exam_lift(r,names,hud,x)
                            if settled:
                                invalidate_read(f"title unavailable for {meant}")
                                await ahead.drop()
                                await r.step(f"{meant}: unchanged hand or delayed action, ranking again")
                                ok=None
                                break
                        if exact_lift and (verdict != "ok" or not _card_titles_match(title, meant)):
                            from gk.agent.actions import Failed

                            raise trained_hand.CardReadMismatch(meant,x,f"cannot verify exact repeated or trouble card title: {meant}")
                        if verdict == "wrong":
                            await _deselect_lift(r)
                            await nap(r, 0.4)
                            true_card = resolve_tooltip_card(title, names, catalogue)
                            slot_updated = bool(true_card and name_key(true_card) != name_key(meant))
                            if slot_updated and true_card is not None:
                                record_verified_slot(verified_slots, x, true_card)
                            if wrong_lifts >= 2:
                                refused[meant] = f"lifted {title or 'another card'} instead"
                                await r.step(
                                    f"the tap at x {round(x)} lifted {title}, not {meant} "
                                    f"({wrong_lifts + 1}x); refusing {meant} instead of playing wrong card",
                                    "warn",
                                )
                                wrong_lifts = 0
                                ok = None
                                break
                            found = None
                            current = await r.frame() if hasattr(r, "frame") else None
                            bounds = battle_targets.hand_and_skip(current).get("hand") if current is not None else None
                            bands = card_bands(current, bounds[1], bounds[1]+bounds[3]) if bounds else []
                            for x2 in probe_xs(hand, bands, x, title, catalogue):
                                v2, t2 = await select_card(r, x2, meant, catalogue)
                                lifts.append([round(x2), t2, v2])
                                if v2 == "ok":
                                    found = x2
                                    break
                                if t2:
                                    probe_card = resolve_tooltip_card(t2, names, catalogue)
                                    if probe_card is not None:
                                        record_verified_slot(verified_slots, x2, probe_card)
                                await _deselect_lift(r)
                                await nap(r, 0.4)
                            if found is not None:
                                await r.step(
                                    f"the tap at x {round(x)} lifted {title}, not {meant}: "
                                    f"{meant} is at x {round(found)}",
                                    "warn",
                                )
                                x, verdict = found, "ok"
                            elif slot_updated and true_card is not None:
                                await r.step(
                                    f"the tap at x {round(x)} lifted {title}, not {meant}: "
                                    f"no other card read as it; updating slot x {round(x)} to {true_card} "
                                    f"and re-searching",
                                    "warn",
                                )
                                wrong_lifts += 1
                                ok = None
                                break
                            else:
                                await r.step(
                                    f"the tap at x {round(x)} lifted {title}, not {meant}: "
                                    f"no other card read as it; reading the hand again",
                                    "warn",
                                )
                                wrong_lifts += 1
                                ok = None
                                break
                        verified = verdict == "ok"
                        if not verified:
                            from gk.agent.actions import Failed

                            raise trained_hand.CardReadMismatch(meant,x,f"unverified card title for {meant}: {title!r}")
                        if meant in mixed:
                            from gk.agent.actions import Failed

                            pos = m.s.hand.index(a)
                            if (x != hand[pos][1] or str(pos) not in proof or
                                    await trained_hand.read_preview(r, x, meant, mixed[meant])
                                    != trained_hand.expected_preview(proof[str(pos)])):
                                raise trained_hand.CardReadMismatch(meant,x,f"training copy changed for {meant}")
                        await _confirm_lift(r, x, meant)
                    if attempt:
                        await nap(r, 0.4)
                        if why := await read_refusal(r):
                            refusal_why = why
                            refused[m.s.cards[a].name] = why
                            await r.step(f"the game refused {m.s.cards[a].name}: 「{why}」", "warn")
                            ok = False
                            break
                if await _check_landed(r, names, sig, is_skip=(a == sim.REST)):
                    if a != sim.REST and use_drag and attempt > 0 and not prefer_drag:
                        prefer_drag = True
                        await r.step("card play landed via upward drag; using drag-to-play for this battle")
                    ok = True
                    break
                await r.step(f"the play did not land; again ({attempt + 1})", "warn")
            else:
                ok = False
        except trained_hand.CardReadMismatch as exc:
            await settle_task(screen)
            await settle_task(choice,wait=True)
            recovery=await reconsider_exam_lift(r,names,hud,exc.x)
            if not recovery:
                raise
            mismatch(exc, recovery)
            await ahead.drop()
            await r.step(f"{exc.name}: reading fresh hand before another decision")
            continue
        except BaseException:
            await settle_task(screen)
            await settle_task(choice, wait=True)
            raise
        await settle_task(screen)
        if ok is None:
            await settle_task(choice, wait=True)
            continue
        wrong_lifts = 0
        if not ok:  # the mirror must not play what the game did not: keep the frame, re-read, then give up
            await settle_task(choice, wait=True)
            choice = None
            misses += 1
            shot = r.service.cfg.data / "logs" / f"road-noland-{int(time.time())}.png"
            noland_frame = await r.frame()
            cv2.imwrite(str(shot), noland_frame)
            if a != sim.REST:
                refused.setdefault(m.s.cards[a].name, "the tap did not land")
            await r.step(f"{'SKIP' if a == sim.REST else m.s.cards[a].name} never landed (hand read "
                         f"{[(n, round(x)) for n, x in hand]}); frame {shot.name}", "warn")
            if a != sim.REST and _has_lifted_ui(noland_frame):
                await _deselect_lift(r)
                await nap(r, 0.35)
            if refusal_why and a != sim.REST and re.search(r"使用条件|条件を満たしていません|使用できません", refusal_why):
                if last_st is None or last_st_turn != m.s.turn:
                    last_st = await read_statuses(r)
                    last_st_turn = m.s.turn
                if changes := _reconcile_refused_status(m, a, last_st):
                    st = last_st
                    fresh_status = True
                    status_turn = m.s.turn
                    await ahead.drop()
                    await r.step(f"refusal verified {', '.join(changes)} ({m.s.cards[a].name})", "warn")
            if misses < 2 or (a != sim.REST and len(refused) < MAX_REFUSED and misses < 2 + MAX_REFUSED):
                continue
            await tap_battle_skip(r)
            a = sim.REST
        misses = stale_reads = 0
        before = trace_state(m.s)
        forced = await decide_choice(
            r, m, a, stats, budget, goal, objective, choice,
            max_rollouts=search_max_rollouts,
            plan_weights=battle_plan_weights,
            battle_policy=battle_policy,
        )
        check = (m.s.copy(), a)
        sure = verified
        m.s.forced, m.s.chosen = forced, ()
        sim.apply(m.s, a, m.rng)
        m.s.forced = ()
        verified_slots.clear()
        r.road_pre = (check[0].copy(), a)
        r.road_choices = list(m.s.chosen)
        r.road_taken = tuple(m.s.chosen)
        r.road_tapped = []
        r._wait_expect_popup = (a == sim.REST) or bool(sim.choice_points(check[0], a)) or bool(m.s.chosen)
        if a != sim.REST and budget <= AHEAD_AFTER_PLAY and not script_turn(script, m.s.turn):
            if ocr_remote(r):
                ahead.start(after_play_guess(check[0], m.s, total, turn_seen, m.known), params)
            else:
                local_skips += after_play_guess(check[0], m.s, total, turn_seen, m.known) is not None
        await feed.emit(feed.played, m.s, a, check[0])  # the view follows the play at once
        played_row = {"t": time.time(), "turn": m.s.turn, "turns_left": hud["turns_left"], "type": hud["type"],
                  "mult": hud["mult"], "hud": {k: hud[k] for k in ("hp", "genki", "score", "rivals")},
                  "statuses": st if fresh_status else None, "hand": [n for n, _ in hand],
                  "hand_count": hud.get("hand_count", len(hand)), "hand_partial": bool(hud.get("hand_partial")),
                  "play": "SKIP" if a == sim.REST else m.s.cards[a].name,
                  **({"hand_instances": proof, "play_slot": check[0].hand.index(a) if a != sim.REST else None,
                      "ranked_slots": _ranked_slots(check[0], ranked)}
                     if proof else {}),
                  **_trace_rankings(check[0], ranked, spread, stats),
                  "prev_landed": prev_landed, **({"lifts": lifts} if lifts else {}),
                  "best_final": round(max(finals)) if finals else None, "target": target,
                  "sim_before": before, "sim_after": trace_state(m.s), **({"misplay": misplay} if misplay else {}),
                  **({"choices": [[k, choice_label(got)] for k, _, got in r.road_taken]} if r.road_taken else {})}
        trace(r, played_row)
        last_traced_t = played_row["t"]
        save_battle_state(r, m.s, last_row_t=last_traced_t, turns_left=hud.get("turns_left"))
        if proof and verified and a != sim.REST and m.s.plays_left > 0 and not m.s.turn_over:
            m.last_verified_row = played_row
        log.info("timing T%d %s: %s", m.s.turn, "SKIP" if a == sim.REST else m.s.cards[a].name, clock(r).line())
        tapped = ("SKIP" if a == sim.REST else check[0].cards[a].name, [n for n, _ in hand])
        if (not is_lesson) and any(v is not None for v in (hud.get("rivals") or ())):
            prev_rivals = hud["rivals"]
        misplay = prev_landed = None
        fresh_status = False
        played = a != sim.REST
        play_idx += 1
        next_expect_end = _play_expects_battle_end(check[0], m.s, hud.get("turns_left"), total,
                                                   has_partial=has_partial)
        await skip_changes(r, 0.8, shown=True)
    from gk.agent.actions import Failed

    r.battle_result = {
        "stamina": int(m.s.stamina),
        "max_stamina": int(m.s.max_stamina),
        "score": float(m.s.score),
        "drinks": m.remaining_drinks(),
        "deck": handoff_deck,
        "battle_deck": list(deck),
        "deck_read": deck_read,
        "read_deck_complete": bool(handoff_deck and deck_read.get("complete") and deck_read["opening"]),
        "items": list(items) + [k for k in map_items if k not in items],
        "items_skipped": bool(piles.get("items_skipped")),
        "items_scanned": bool(
            not cached
            and piles.get("items_scanned")
            and not piles.get("items_skipped")
            and not dropped_non_produce
        ),
        "turns": int(total),
        "is_lesson": bool(is_lesson),
    }

    if is_lesson:
        v = await settled_lesson_result(r)
        if _has_standalone_result_banner(v, "PERFECT"):
            outcome = "PERFECT"
        elif _has_standalone_result_banner(v, "CLEAR"):
            outcome = "CLEAR"
        elif v.find("レッスン終了"):
            outcome = "レッスン終了"
        elif v.find("不合格"):
            outcome = "不合格"
        else:
            outcome = "合格"
        r.battle_result["outcome"] = outcome
        trace(r, {"kind": "final", "t": time.time(), "turn": m.s.turn, "result": outcome,
                  "score": round(m.s.score), "rank": None, "rivals": None, "mirror": round(m.s.score),
                  "remaining_drinks": m.remaining_drinks(), "stamina": int(m.s.stamina), "prev_landed": None})
        record_deal(r)
        _clear_current_battle(r)
        await feed.emit(feed.end, m.s, result=outcome)
        return f"{outcome}: score {round(m.s.score)} hp {m.s.stamina}"

    v = await settled_result(r)
    rows = [norm(e.text) for e in sorted(v.elements, key=lambda e: e.centre[1])
            if re.search(r"\d[\d,]*\s*[Pp]t|\d(st|nd|rd|th)|位|合格", norm(e.text))]
    await r.step("ranking: " + " / ".join(rows)[:300])
    passed = not v.find("不合格")
    r.road_rank = our_rank(v) if passed else None
    ours, others = result_scores(v, m.s.score)
    if len(others) >= 3:  # the others' finals: the next try's target (rivals_target)
        seen = (getattr(r, "road_saved", None) or {}).get("rivals_seen") or []
        save_stage(r, {"rivals_seen": seen + [{"t": time.time(), "ours": ours, "rivals": others}]})
    r.battle_result["outcome"] = "合格" if passed else "不合格"
    trace(r, {"kind": "final", "t": time.time(), "turn": m.s.turn, "result": "合格" if passed else "不合格",
              "score": ours, "rank": r.road_rank, "rivals": others or None, "mirror": round(m.s.score),
              "prev_landed": None})  # the battle's last play: no read after it
    record_deal(r)
    _clear_current_battle(r)
    await feed.emit(feed.end, m.s, result="合格" if passed else "不合格", rank=r.road_rank)
    # Produce owns the result controls, including the single final retry.
    # Preserve the original HP, drinks, deck and compiled rules. Only substitute
    # confirmed turn readings gathered during the just-completed battle.
    if stage_key in ("produce-midterm", "produce-final") and battle_spec is not None:
        r.battle_result["entry"] = {
            **config, "turns": list(stg["turns"]), "mults": dict(stg["mults"]),
            "extra_draw": (r.road_saved or {}).get("extra_draw", 0),
        }
        outcome = "CLEAR" if passed and v.find("CLEAR") else r.battle_result["outcome"]
        return f"{outcome}: " + " / ".join(rows)[:200]
    for _ in range(4):  # 次へ → CLEAR (stars) → 一覧に戻る back to the idol's map
        if v.find("一覧に戻る") or v.find("CLEAR") or v.find("PERFECT") or v.find("試験終了"):
            break
        if b := v.find("次へ", ("button",)) or road_ranking_next_button(v):
            if guard is not None:
                guard.check_tap(v, b.text, "advance battle result")
            await r.tap(b, "next")
        else:
            break
        try:
            v = await r.scene(timeout=15)
        except Failed:
            break
    return f"{'CLEAR' if passed and v.find('CLEAR') else '合格' if passed else '不合格'}: " + " / ".join(rows)[:200]


async def settled_lesson_result(r: Run, timeout: float = 15.0) -> View:
    """Wait briefly for a produce lesson completion screen (PERFECT / CLEAR / レッスン終了 / 獲得パラメータ)."""
    from gk.agent.actions import Failed

    if hasattr(r, "scene"):
        end = time.monotonic() + timeout
        await _wait_frame_stable(
            r,
            limit=min(4.0, max(0.0, timeout * 0.4)),
            poll=0.2,
            threshold=RESULT_FRAME_STABLE_THRESHOLD,
            consecutive=2,
        )
        try:
            return await r.scene(lesson_over, "lesson result", max(1.0, end - time.monotonic()))
        except Failed:
            try:
                return await r.scene(timeout=10)
            except Failed:
                return View([], 0.0)
    return await r._scene(lambda v: True, "lesson result", timeout)


PT = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)\s*[Pp]t")


def pt_rows(v: View) -> tuple[int, ...]:
    """The 「…Pt」 values on screen, top to bottom."""
    return tuple(p for _, p in sorted((e.centre[1], int(m.group(1).replace(",", ""))) for e in v.elements
                                      for m in [PT.search(norm(e.text))] if m))


async def settled_result(r: Run, timeout: float = 30.0) -> View:
    """The result ranking once it has stopped moving: a battle ends on a 不合格 / CLEAR title card, then the
    ranking rows slide in one by one, so the first scene after the last play is either. Waits for the ranking
    (results_ranking: ログ and ≥3 Pt rows) to read the same Pt rows twice running; if it never does, the last
    ranking seen, else whatever the screen shows."""
    from gk.agent.actions import Failed

    end, last = time.time() + timeout, None
    await _wait_frame_stable(
        r,
        limit=min(6.0, max(0.0, timeout * 0.3)),
        poll=0.2,
        threshold=RESULT_FRAME_STABLE_THRESHOLD,
        consecutive=2,
    )
    while (left := end - time.time()) > 0:
        try:
            v = await r.scene(lambda v: results_ranking(v) and (last is None or v.ts > last.ts),
                              "the result ranking", left)
        except Failed:
            break
        if last is not None and pt_rows(v) == pt_rows(last):
            return v
        if last is not None and pt_rows(v) != pt_rows(last):
            await _wait_frame_stable(
                r,
                limit=min(2.0, max(0.0, end - time.time())),
                poll=0.2,
                threshold=RESULT_FRAME_STABLE_THRESHOLD,
                consecutive=2,
            )
        last = v
    if last is not None:
        await r.step("result ranking never read the same twice: taking the last read", "warn")
        return last
    await r.step("result ranking not seen: reading the screen as it is", "warn")
    return await r.scene(timeout=10)


def our_rank(v: View) -> int | None:
    """Our place on the final ranking: our row has the ログ button; 1 + the scores above ours."""
    log_btn = v.find("ログ")
    pts = [(e.centre[1], int(m.group(1).replace(",", ""))) for e in v.elements
           for m in [PT.search(norm(e.text))] if m]
    if not log_btn or not pts:
        return None
    y = log_btn.centre[1]
    ours = min(pts, key=lambda p: abs(p[0] - y))
    if abs(ours[0] - y) > 0.04:
        return None
    return 1 + sum(1 for _, p in pts if p > ours[1])


async def road_play(r: Run) -> str:
    """Play the アイドルへの道 battle on screen to its end."""
    return await play_battle(r, float(r.args.get("think", "2")))


# ───────────────────────────── stages, one after another ─────────────────────────────

MEMORY_TILES = [(103, 555), (271, 555), (439, 555), (103, 655), (271, 655), (439, 655)]  # the picker, by power


def on_map(v: View) -> bool:
    """The setup's ランキング button reads close to Pランキング, so a setup screen is never the map."""
    return bool(v.find("挑戦する", ("button",)) and (v.find("ステージ別ランキング") or v.find("Pランキング")
                                                    or v.find("アチーブメント") or v.find("報酬受取"))
                and not on_setup(v))


def results_ranking(v: View) -> bool:
    """The results' ranking page: rows of 「1st … NNN,NNNPt」 and our row's ログ button."""
    return bool(v.find("ログ")) and sum(1 for e in v.elements if re.search(r"\d[\d,]*\s*Pt", e.text)) >= 3


_STAGE_RANK_ORDINAL_RE = re.compile(r"(?<![0-9A-Za-z])(?:1st|2nd|3rd|[4-6]th)(?![0-9A-Za-z])", re.IGNORECASE)
_STAGE_RANK_PT_RE = re.compile(r"\d[\d,]*\s*Pt(?![A-Za-z])", re.IGNORECASE)
_STAGE_RANKING_CUES: tuple[str, ...] = ("ログ", "順位", "結果")
_STAGE_RANKING_FORBIDDEN_BUTTONS: tuple[str, ...] = (
    "再挑戦",
    "リトライ",
    "挑戦する",
    "購入",
    "交換",
    "削除",
    "破棄",
    "変換",
    "売却",
    "キャンセル",
    "いいえ",
    "ガチャ",
    "ガシャ",
    "消費",
    "決定",
    "決定する",
    "実行する",
    "はい",
    "リタイア",
    "あきらめる",
    "諦める",
)
_STAGE_RANKING_FORBIDDEN_TEXT_CUES: tuple[str, ...] = (
    "再挑戦",
    "リトライ",
    "挑戦する",
    "購入",
    "交換",
    "削除",
)


def is_stage_ranking_result_screen(v: View) -> bool:
    """Whether `v` is a non-dangerous post-stage ranking result screen (e.g. Idol Road `1st`..`6th` + `Pt` + `ログ`).

    Strictly fail-closed: requires no dialog, no danger cues, not in-battle, no forbidden action
    buttons (`再挑戦`/`購入`/`交換`/`削除`/etc.), at least 2 distinct ordinal rank markers (`1st`..`6th`),
    at least 2 `Pt` score entries, and a ranking cue (`ログ`/`順位`/`結果`).
    """
    from gk.agent import produce_guard

    if v.dialog:
        return False
    if produce_guard.classify_danger(v).dangerous:
        return False
    if in_battle(v):
        return False
    for b in v.all("button"):
        bt = norm(b.text)
        if any(cue in bt for cue in _STAGE_RANKING_FORBIDDEN_BUTTONS):
            return False
    text_els = [e for e in v.elements if e.kind in ("text", "button") and e.text]
    if any(cue in norm(e.text) for e in text_els for cue in _STAGE_RANKING_FORBIDDEN_TEXT_CUES):
        return False
    ordinals = {m.group(0).lower() for e in text_els for m in _STAGE_RANK_ORDINAL_RE.finditer(e.text)}
    if len(ordinals) < 2:
        return False
    pt_count = sum(1 for e in text_els if _STAGE_RANK_PT_RE.search(e.text))
    if pt_count < 2:
        return False
    return any(any(cue in norm(e.text) for cue in _STAGE_RANKING_CUES) for e in text_els)


def ranking_next_button(v: View, *, min_y: float = 0.80) -> El | None:
    """Return the unique bottom `→ 次へ` button on an already-verified non-dangerous ranking screen.

    Accepts either a readable bottom non-dim `次へ`/`終了`/`次`/`完了する` button or, when OCR mangles
    `→ 次へ` to short noise (e.g. `刁`, `7`), a unique wide bottom `primary` button (`centre.y >= min_y`,
    `width >= 0.25`) that is not a forbidden tap label. Callers MUST verify the ranking screen first.
    """
    from gk.agent import produce_guard

    for e in v.all("button"):
        t = norm(e.text).lstrip("→>＞ ")
        if (
            e.state != "dim"
            and e.centre[1] >= min_y
            and t in ("次へ", "終了", "次", "完了する")
            and "履歴" not in norm(e.text)
        ):
            return e
    primaries = [
        b
        for b in v.all("button")
        if b.state == "primary"
        and b.centre[1] >= min_y
        and b.box[2] >= 0.25
    ]
    if len(primaries) == 1 and not produce_guard.is_forbidden_tap_label(primaries[0].text):
        return primaries[0]
    return None


def road_ranking_next_button(v: View) -> El | None:
    """Return the unique bottom primary `→ 次へ` button on a verified Idol Road / stage ranking screen.

    Strictly fail-closed via `is_stage_ranking_result_screen(v)`; zero hardcoded coordinates or idol names.
    """
    if not is_stage_ranking_result_screen(v):
        return None
    return ranking_next_button(v)


def shows_idol(v: View, idol: str) -> bool:
    """The idol's name is on screen (the setup shows 「藤田 ことね」; OCR may read 氷 as 永)."""
    key = norm(idol).replace(" ", "")
    return any(SequenceMatcher(None, key, norm(e.text).replace(" ", "")).ratio() >= 0.75 for e in v.elements)


def on_setup(v: View) -> bool:
    """The stage setup, with nothing over it (the main-only notice and 応援/トラブル詳細 leave parts of it readable)."""
    return bool(v.find("挑戦する", ("button",)) and v.find("審査基準") and (v.find("リセット") or v.find("おまかせ"))
                and not main_only(v) and not events_popup(v))


def on_picker(v: View) -> bool:
    return bool(v.find("メイン決定", ("button",)) or v.find("サブ決定", ("button",)))


def in_battle(v: View) -> bool:
    text = "".join(norm(e.text) for e in v.elements)
    return bool(v.find("SKIP") and ("残りター" in text or re.search(r"\d(st|nd|rd|th)", text)))


MAIN_ONLY_OK = (270, 813)  # the OK under the main-only notice (0.5, 0.847)
EVENTS_CLOSE = (270, 845)  # 応援/トラブル詳細's 閉じる (bottom centre, y 0.88)


def main_only(v: View) -> bool:
    """The picker's main-only notice: 「このステージに編成可能な「…」のメモリーが複数枚ないため、メイン設定のみの編成に
    なります」 above OK, shown once a Main whose plan has no other memory is set (no Sub slot to fill)."""
    text = "".join(norm(e.text) for e in v.elements)
    return "メイン設定のみ" in text or "複数枚ないため" in text


def events_popup(v: View) -> bool:
    """応援/トラブル詳細: the stage's events by turn, opened by a setup 応援/トラブル icon; closes with 閉じる."""
    return any("トラブル詳細" in norm(e.text) for e in v.elements)


def close_button(v: View) -> El | None:
    """A 閉じる button, never the picker's 「すべて閉じる」 (which collapses its groups and closes nothing)."""
    found = [e for e in v.elements if e.kind == "button" and like(e.text, "閉じる") and "べて" not in norm(e.text)]
    return next((e for e in found if norm(e.text) == "閉じる"), found[0] if found else None)


async def close_main_only(r: Run, v: View) -> View:
    """OK under the main-only notice: the picker closes onto the setup with the Main alone."""
    from gk.agent.actions import Failed

    for _ in range(3):
        if b := v.find("OK", ("button",)):
            await r.tap(b, "OK: this stage forms the Main only")
        else:
            await r.step("tap OK (by position) · this stage forms the Main only", "tap")
            await r.poke(*MAIN_ONLY_OK)
        await nap(r, 1.0)
        v = await r.scene(timeout=10)
        if not main_only(v):
            return v
    raise Failed("the main-only notice did not close with OK")


async def close_events_popup(r: Run, v: View) -> View:
    """閉じる on 応援/トラブル詳細 (by position when unread)."""
    from gk.agent.actions import Failed

    for _ in range(3):
        if b := close_button(v):
            await r.tap(b, "close 応援/トラブル詳細")
        else:
            await r.step("tap 閉じる (by position) · close 応援/トラブル詳細", "tap")
            await r.poke(*EVENTS_CLOSE)
        await nap(r, 1.0)
        v = await r.scene(timeout=10)
        if not events_popup(v):
            return v
    raise Failed("応援/トラブル詳細 did not close")


async def start_stage(r: Run, stage: int | None) -> View:
    """挑戦する on the setup, then the battle (or a story's SKIP). 応援/トラブル詳細 left open over the setup (a setup
    icon's popup that opened late) eats the tap: it is closed and 挑戦する tapped again. Every wait has a timeout."""
    from gk.agent.actions import Failed

    v = await r.scene(lambda v: on_setup(v) or events_popup(v), "the setup", timeout=15)
    for attempt in range(3):
        if events_popup(v):
            v = await close_events_popup(r, v)
            v = await r.scene(on_setup, "the setup", timeout=15)
        await r.tap(v.find("挑戦する", ("button",)) or El("button", (0.33, 0.82, 0.34, 0.06), "挑戦する"),
                    f"start stage {stage}")
        v = await r.scene(lambda v: in_battle(v) or bool(v.find("SKIP")) or events_popup(v), "the battle", timeout=40)
        if not events_popup(v):
            return v
        await r.step(f"応援/トラブル詳細 over the setup on 挑戦する ({attempt + 1}); closing it", "warn")
    raise Failed("応援/トラブル詳細 kept the battle from starting")


def setup_event_icons(frame: np.ndarray) -> list[tuple[int, int]]:
    """The 応援/トラブル icons on the stage setup's header (blue/red diamonds right of the turn count; two at
    (306, 57) and (362, 57) on stages 1, 10, 11 and 16), left to right. The mask is closed first: a 「+1」 icon's
    white cross splits it into pieces too small to count."""
    x0, y0 = 270, 28
    hsv = cv2.cvtColor(frame[y0:95, x0:415], cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 1] > 110) & (hsv[:, :, 2] > 120)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    return sorted((int(x0 + s[0] + s[2] / 2), int(y0 + s[1] + s[3] / 2)) for s in st[1:n] if s[2] >= 18 and s[3] >= 18)


def parse_setup_events(pages: list[list[dict]]) -> dict[int, str]:
    """{turn: event text} from what a setup 応援/トラブル icon opens: a 「Nターン目」 header (or OCR variants
    「2夕-目」 / 「3タ目」 / 「11タ-目」) and the event text under it, up to the next header. Left-column icon
    reads and clipped next-turn digits (right edge ≤ 120) and the bottom 「×閉じる」 button (y ≥ 835) are excluded."""
    out: dict[int, str] = {}
    for els in pages:
        rows = sorted(els, key=lambda e: (e["box"][1], e["box"][0]))
        heads = [(e["box"][1], e["box"][3], int(m.group(1))) for e in rows
                 for m in [re.match(r"(\d+)\s*[タ夕][一\-ー]?ン?目", norm(e["text"]))]
                 if m and e["box"][0] < 160 and e["box"][1] < 835]
        for i, (y, h, t) in enumerate(heads):
            nxt = heads[i + 1][0] if i + 1 < len(heads) else min(y + 200, 835)
            body = [e for e in rows if y + h * 0.6 < e["box"][1] + e["box"][3] / 2 < nxt - 2
                    and e["box"][0] + e["box"][2] > 120 and e["box"][1] + e["box"][3] < 835
                    and not re.fullmatch(r"(応援|トラブル|閉じる|OK|[×X]閉じる?)", norm(e["text"]))]
            text = event_text("".join(norm(e["text"]) for e in sorted(body, key=lambda e: (round(e["box"][1] / 16), e["box"][0]))))
            if _legible(text) >= max(4, _legible(out.get(t, "")) + 1):
                out[t] = text
    return out


async def read_setup_events(r: Run, stage: int | None) -> dict[int, str]:
    """Tap each 応援/トラブル icon on the stage setup, OCR what opens, close it: the stage's events by turn,
    turn 1's included, which the battle's schedule popup never lists. Each opened frame is kept as
    data/logs/road-setup-<stage>-<i>.png and its text logged, so the layout can be checked. Back on the setup
    after each, or it gives up (an Exception: the caller goes on without)."""
    from gk.agent.actions import Failed

    icons = setup_event_icons(await r.frame())
    await r.step(f"setup events: {len(icons)} 応援/トラブル icons at {icons}")
    pages, before = [], await r.frame()
    for i, (x, y) in enumerate(icons[:8]):
        await r.poke(x, y)
        end, changed = time.time() + 4.0, False
        while time.time() < end:
            await nap(r, 0.4)
            f = await r.frame()
            if float(np.abs(f.astype(np.int16) - before.astype(np.int16)).mean()) >= 2:
                changed = True
                break
        if changed:
            await nap(r, 0.6)
            f = await r.frame()
        shot = r.service.cfg.data / "logs" / f"road-setup-{stage or 'x'}-{i}.png"
        cv2.imwrite(str(shot), f)
        if not changed:
            await r.step(f"setup events: icon {i} opened nothing in 4 s ({shot.name})", "warn")
            v = await r.scene(timeout=10)
            if events_popup(v):  # it opened as the wait ended
                await close_events_popup(r, v)
            continue
        got = await read_popup_texts(r, 3, (270, 480), notches=5, to_end=True)
        pages += got
        await r.step(f"setup events: icon {i} ({shot.name}): " + " | ".join(norm(e["text"]) for e in got[0])[:400])
        v = await r.scene(timeout=5)
        if events_popup(v):
            v = await close_events_popup(r, v)
        elif at := find_round_x(await r.frame()):
            await r.poke(*at)
        elif b := close_button(v) or v.find("閉じる"):
            await r.tap(b, "close the event info")
        elif not await r.close_dialog(v):
            await r.poke(30, 560)  # outside a popup: the dark band above Main on the setup
        await nap(r, 0.8)
        v = await r.scene(timeout=10)
        if events_popup(v):
            v = await close_events_popup(r, v)
        if not on_setup(v):
            raise Failed("not back on the setup after an event icon")
    await nap(r, 1.0)
    if events_popup(v := await r.scene(timeout=10)):
        await close_events_popup(r, v)
    got = parse_setup_events(pages)
    await r.step(f"setup events read: {json.dumps(got, ensure_ascii=False)}")
    return got


async def setup_stage(r: Run) -> int | None:
    """The stage number on the setup screen (STAGE N, top left; the big digits read only from a crop)."""
    got = await ocr_regions(r, await r.frame(), {"stage": (10, 26, 120, 40)})
    m = re.search(r"(\d+)", "".join(norm(e["text"]) for e in got["stage"]))
    return int(m.group(1)) if m else None


def current_battle(r: Run) -> dict:
    """The road battle that started last: {idol, stage, trace, t} (data/road/current.json, written at each battle
    start; stage and trace since 2026-12-09)."""
    try:
        current = json.loads((r.service.cfg.data / "road" / "current.json").read_text())
        if current.get("stage_key")=="produce-final":
            from gk.agent.day_reset import completed_trace
            if completed_trace(r.service.cfg.data,current.get("trace")):
                return {}
        return current
    except (OSError, ValueError):
        return {}


def _clear_current_battle(r: Run) -> None:
    """Clear `data/road/current.json` when this battle ends so its finished trace never matches a later battle."""
    try:
        p = r.service.cfg.data / "road" / "current.json"
        cur = json.loads(p.read_text())
        trace_name_cur = getattr(r, "road_trace", None)
        if not trace_name_cur or cur.get("trace") == trace_name_cur:
            p.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        pass


def cut_idol(r: Run) -> str | None:
    """The idol whose road battle started last."""
    return current_battle(r).get("idol")


async def open_idol(r: Run, idol: str) -> View:
    """Home → コンテスト tab → アイドルへの道 → the idol's map."""
    from gk.agent.actions import Failed

    v = await r.scene()
    if v.find("メモリー未編成") and (b := v.find("キャンセル", ("button",))):  # 「メモリー未編成」: never the defaults
        await r.tap(b, "cancel starting without memories")
        await nap(r, 1.0)
        v = await r.scene()
    for _ in range(4):  # a battle or stage screen read badly once must not send us home mid-battle
        if (on_setup(v) or on_map(v)) and not shows_idol(v, idol):  # another idol's setup or map: start over
            v = await r.home()
            break
        if in_battle(v) and (cut := cut_idol(r)) and SequenceMatcher(None, norm(cut), norm(idol)).ratio() < 0.75:
            # another idol's battle left running (a run stopped mid-battle): retiring is free; playing it here
            # would retry that idol's stage under this run
            await r.step(f"retire {cut}'s battle left on screen")
            v = await retire_battle(r)
            v = await r.home()
            break
        if on_map(v) or on_setup(v) or in_battle(v):
            return v
        if is_turn_end_modal(v) and (b := v.find("はい", ("button",))):  # SKIP with plays left
            await r.tap(b, "end the turn")
        elif (b := v.find("次へ", ("button",))) and not v.find("挑戦する"):
            await r.tap(b, "next (results)")
        elif b := road_ranking_next_button(v):
            await r.tap(b, "next (ranking results)")
        elif _is_choice_overlay(v):
            if getattr(r, "road_choices", None) and getattr(r, "road_pre", (None, None))[0] is not None:
                await pick_choice(r, v)  # a card-choice popup mid-battle
            elif b := v.find("キャンセル", ("button",)) or v.find("キャンセル"):
                await r.tap(b, "dismiss orphaned choice overlay (キャンセル)")
                await nap(r, 1.0)
                v = await r.scene()
                if v.find("選択されていません"):
                    raise Failed("missing choice context or unverified choice layout")
                if not in_battle(v) and (ok := v.find("はい", ("button",)) or v.find("OK", ("button",))):
                    await r.tap(ok, "confirm dismissing orphaned choice overlay")
            else:
                raise Failed("missing choice context or unverified choice layout")
        elif b := v.find("閉じる", ("button",)):  # a viewer or popup over the battle (所持スキルカード, …)
            await r.tap(b, "close the overlay")
        elif find_round_x(await r.frame()):
            await close_popup(r)
        await nap(r, 1.5)
        r.tapped_at = time.time() - 1
        v = await r.scene()
    if b := v.find("一覧に戻る", ("button",)):  # a stage's result screen: back to the map
        await r.tap(b, "back to the map")  # the stage's idol's own map
        v = await r.scene(lambda v: on_map(v) or bool(v.find("IDOLROAD")) or bool(v.find("合計")), "the map",
                          timeout=20)
        if on_map(v) and shows_idol(v, idol):
            return v  # another idol's map: home, below
    if not v.find("IDOLROAD") and not v.find("合計") and not v.find("再開する") and not retry_dialog(v):
        v = await r.home()
        tab = next((e for e in v.elements if norm(e.text) == norm("コンテスト") and e.centre[1] > 0.85), None)
        if not tab:
            raise Failed("no コンテスト tab on home")
        await r.tap(tab, "open the コンテスト tab")
        v = await r.scene(lambda v: bool(v.find("への道")), "アイドルへの道 on the コンテスト tab")
        await r.tap(v.find("への道"), "open アイドルへの道")
        v = await r.scene(lambda v: bool(v.find("合計")) or bool(v.find("SKIP")) or bool(v.find("再開する")),
                          "the アイドルへの道 top", timeout=30)
    if retry_dialog(v):  # a run cut off at the retry dialog
        return await confirm_retry(r, v, reform=False)
    if b := v.find("再開する", ("button",)) or v.find("再開する"):  # 「アイドルへの道再開」: a battle cut off (game exit)
        cut = cut_idol(r)  # the dialog names no idol: the last battle's, as play_battle recorded it
        if cut and SequenceMatcher(None, norm(cut), norm(idol)).ratio() < 0.75:
            # another idol's battle (an earlier run's): retiring is free, and resuming would play it under this run
            await r.tap(v.find("リタイア", ("button",)) or v.find("リタイア"), f"retire {cut}'s cut-off stage")
            await nap(r, 1.0)
            v = await r.scene()
            if ok := v.find("OK", ("button",)):
                await r.tap(ok, "confirm the retire")
            await nap(r, 1.5)
            try:
                v = await r.scene(lambda v: bool(v.find("合計")) or bool(v.find("IDOLROAD")), "the アイドルへの道 top",
                                  timeout=20)
            except Failed:  # the retire can drop back to the コンテスト tab: from the start (no 再開 now)
                return await open_idol(r, idol)
        else:
            await r.tap(b, "resume the cut-off stage")
            # a battle cut off on its last turn can come back as its results (次へ): open_idol's next call
            # taps through them
            v = await r.scene(
                lambda v: in_battle(v) or bool(v.find("次へ", ("button",))) or bool(road_ranking_next_button(v)),
                "the resumed battle",
                timeout=40,
            )
            if in_battle(v):
                r.road_resumed = True
                return v
            for _ in range(6):  # its results: 次へ until 一覧に戻る, then the map
                if b := v.find("一覧に戻る", ("button",)):
                    await r.tap(b, "back to the map")
                    break
                if b := v.find("次へ", ("button",)) or road_ranking_next_button(v):
                    await r.tap(b, "next (results)")
                await nap(r, 1.5)
                v = await r.scene()
            v = await r.scene(lambda v: on_map(v) or bool(v.find("合計")), "the map", timeout=20)
            if on_map(v) and shows_idol(v, idol):
                return v
    key = norm(idol)
    for _ in range(8):
        if name := next((e for e in v.elements if key in norm(e.text) or (len(norm(e.text)) >= 3 and norm(e.text) in key)
                         or SequenceMatcher(None, norm(e.text), key).ratio() >= 0.75), None):  # 氷 read as 永
            x, y = name.centre
            await r.tap(name, f"open {idol}'s road", (x, y - 0.08))
            return await r.scene(lambda v: on_map(v) or on_setup(v), f"{idol}'s map", timeout=20)
        await r.wheel(270, 600, 6)
        await nap(r, 0.6)
        v = await r.scene()
    raise Failed(f"no {idol} on the アイドルへの道 list")


async def form_deck(r: Run, offset: int = 0) -> None:
    """Fill the stage's memories from the picker (sorted by ステージ総合力): the strongest as Main, the next
    as Subs, from `offset` on (a retry tries other memories)."""
    from gk.agent.actions import Failed

    v = await r.scene(on_setup, "the stage setup")
    if not (v.find("メインメモリーのおすすめ効果") or v.find("編成")):
        if b := v.find("リセット", ("button",)) or v.find("リセット"):  # read as a button or as plain text
            await r.tap(b, "clear the memories")
            seen = False
            for _ in range(8):  # 「リセット確認」: wait for it to show, then tap 決定 until it is gone (a tap
                await nap(r, 0.8)  # while it slides in is lost)
                v = await r.scene(timeout=10)
                if not v.find("リセット確認"):
                    if seen:
                        break
                    continue
                seen = True
                if d := v.find("決定", ("button",)) or v.find("OK", ("button",)):
                    await r.tap(d, "confirm the reset")
            if not seen:
                raise Failed("the リセット確認 dialog never showed")
            v = await r.scene(on_setup, "the emptied setup", timeout=10)
    await nap(r, 0.5)
    await r.poke(270, 655)  # 編成, in the middle of the empty slots
    v = await r.scene(on_picker, "the memory picker", timeout=15)
    for _ in range(8):
        if main_only(v):
            await close_main_only(r, v)
            return
        b = v.find("メイン決定", ("button",)) or v.find("サブ決定", ("button",))
        if not b:
            return
        label = norm(b.text)
        slot = picker_slot(label)
        if "サブ" in label and not re.search(r"\d", label):  # 「サブ決定」, its number unread: count the formed
            slot = max(1, formed_tiles(v))
        # by slot, not by taps made: a 決定 that had not registered yet was read again and the next memory went
        # into the same slot (メイン決定 twice), leaving the formation with the wrong memories
        x, y = MEMORY_TILES[(offset + slot) % len(MEMORY_TILES)]
        await r.poke(x, y)
        await nap(r, 0.8)
        await r.tap(b, f"{label} with memory {offset + slot + 1}")
        for _ in range(10):  # wait for the next slot's label (or the setup) before picking again
            await nap(r, 0.6)
            v = await r.scene(timeout=15)
            if on_setup(v) and not on_picker(v) and not main_only(v):  # the setup shows behind the picker too
                return
            if main_only(v):
                break
            nb = v.find("メイン決定", ("button",)) or v.find("サブ決定", ("button",))
            if nb and (picker_slot(norm(nb.text)) != slot or formed_tiles(v) > slot):
                break
    raise Failed("the memory picker did not close")


def formed_tiles(v: View) -> int:
    """Memory tiles marked 「メイン編成中」/「サブN編成中」 in the picker (編 can read as 编 or 福)."""
    return sum(1 for e in v.elements if "成中" in norm(e.text) and e.centre[1] > 0.53)


def picker_slot(label: str) -> int:
    """メイン決定 → 0, サブ1決定 → 1, サブ2決定 → 2, サブ3決定 → 3 (OCR may drop a character: イン決定)."""
    if m := re.search(r"サブ\s*(\d)", label):
        return int(m.group(1))
    return 0


def map_stages(v: View) -> dict[int, El]:
    """The stage nodes' numbers on the map (right of the idol panel): number → its element."""
    out = {}
    for e in v.elements:
        t = norm(e.text)
        if re.fullmatch(r"\d{1,2}", t) and e.centre[0] > 0.3 and t != "50":  # 50: the reward icons' counts
            out[int(t)] = e
    return out


def selected_stage(v: View) -> int | None:
    """The stage whose 挑戦する shows on the map (its number sits just above the button)."""
    b = v.find("挑戦する", ("button",))
    nodes = map_stages(v)
    near = [k for k, e in nodes.items() if b and 0 < b.centre[1] - e.centre[1] < 0.3]
    if len(near) == 1:
        return near[0]
    # The selected node's big white number can go unread (seen on stage 24): its STAGE label still shows,
    # and the neighbours above (next stage) and below (previous) give the number.
    lab = next((e for e in v.elements if norm(e.text).upper() == "STAGE" and b and 0 < b.centre[1] - e.centre[1] < 0.3), None)
    if lab and not near:
        above = [k for k, e in nodes.items() if e.centre[1] < lab.centre[1]]
        below = [k for k, e in nodes.items() if e.centre[1] > b.centre[1]]
        if above and below and min(above) - max(below) == 2:
            return max(below) + 1
    return None


async def map_numbers(r: Run, v: View) -> tuple[dict[int, tuple[float, float]], int | None]:
    """A crop read of the map's stage numbers, for when the full-frame read misses the big digits: number →
    its centre (frame pixels), and the selected node's number (white digits just above 挑戦する)."""
    frame = await r.frame()
    regions = {"map": (165, 0, 375, 880, 1), "map_white": (165, 0, 375, 880, 1, True)}
    got = await ocr_regions(r, frame, regions)
    out: dict[int, tuple[float, float]] = {}
    for e in got["map"] + got["map_white"]:
        t = norm(e["text"])
        x, y, w, h = e["box"]
        if re.fullmatch(r"\d{1,2}", t) and t != "50" and h >= 18:  # 50: the rewards' counts; big digits only
            out[int(t)] = (x + w / 2, y + h / 2)
    sel = None
    if b := v.find("挑戦する", ("button",)):
        by = b.centre[1] * H
        near = [k for k, (x, y) in out.items() if 0 < by - y < 0.3 * H]
        sel = near[0] if len(near) == 1 else None
    return out, sel


async def select_stage(r: Run, n: int) -> View:
    """On the map, tap stage `n`'s node (scrolling to it) so its 挑戦する shows; the selected node reads STAGE n. Waits up to 5 s for the selection to settle before tapping again (a second tap mid-animation undoes it)."""
    from gk.agent.actions import Failed

    v = await r.scene()
    tries = 0
    for _ in range(12):
        nodes = map_stages(v)
        if selected_stage(v) == n:
            return v
        if n not in nodes:  # the big digits can go unread in the full frame: a crop read
            crop, sel = await map_numbers(r, v)
            if sel == n:
                return v
            if n in crop:
                x, y = crop[n]
                await r.poke(x, y + (12, 26, 40)[tries % 3])  # the star row under the number
                tries += 1
                for _ in range(5):
                    await nap(r, 1.0)
                    v = await r.scene()
                    if selected_stage(v) == n or (await map_numbers(r, v))[1] == n:
                        return v
                continue
            if crop and not nodes:  # scroll by the crop's numbers
                await r.wheel(400, 480, -4 if n > max(crop) else 4)
                await nap(r, 0.8)
                v = await r.scene()
                continue
        if n in nodes:
            x, y = nodes[n].centre
            # the node's star row below its number (the number itself can sit under a P ranking badge)
            await r.tap(nodes[n], f"stage {n} on the map", (x, y + (0.02, 0.05, 0.08)[tries % 3]))
            tries += 1
            for _ in range(5):  # the node grows and 挑戦する slides under it over ~2 s; a tap meanwhile undoes it
                await nap(r, 1.0)
                v = await r.scene()
                if selected_stage(v) == n:
                    return v
            continue
        if not nodes:
            await nap(r, 1)
        else:  # later stages are higher up the map
            await r.wheel(400, 480, -4 if n > max(nodes) else 4)
            await nap(r, 0.8)
        v = await r.scene()
    raise Failed(f"stage {n} not found on the map")


async def reset_quietly(r: Run) -> None:
    """Back to the setup and empty it, for form_deck after a failed ranked formation (errors ignored)."""
    from gk.agent import memories
    try:
        await memories.back_to_setup(r)
        await memories.reset_setup(r)
    except Exception as e:  # noqa: BLE001
        await r.step(f"could not empty the setup: {e}", "warn")


def retry_dialog(v: View) -> bool:
    # The result screen's 再挑戦 button reads close enough to 同じ編成で再挑戦: 一覧に戻る rules it out
    return bool(v.find("再挑戦確認") or v.find("同じ編成で再挑戦")) and not v.find("一覧に戻る")


async def confirm_retry(r: Run, v: View, reform: bool) -> View:
    """「再挑戦確認」: 編成して再挑戦 (the setup) or 同じ編成で再挑戦 (straight to the battle), then OK."""
    choice = "編成して再挑戦" if reform else "同じ編成で再挑戦"
    if c := v.find(choice):
        await r.tap(c, choice)
        await nap(r, 0.6)
    v = await r.scene()
    if ok := v.find("OK", ("button",)) or v.find("OK"):
        await r.tap(ok, "confirm the retry")
    else:
        await r.poke(375, 870)  # OK, bottom right of the 「再挑戦確認」 sheet
    return await r.scene(lambda v: in_battle(v) or on_setup(v), "the retry", timeout=40)


def battle_stage(r: Run, stage: int | None) -> int | None:
    """The stage of the battle play_battle just played: `stage` as road_clear's loop knows it (from the
    setup), unless play_battle knows better. A run that starts on 「アイドルへの道再開」 → 再開する goes straight
    into the battle without a setup, so the loop has none; play_battle then took it from current.json
    (r.road_stage). Without it the retry and the try count went to stage None (2026-12-10, 藤田ことね 26)."""
    return getattr(r, "road_stage", None) or stage


async def stage_doomed(r: Run, idol: str, stage: int, rank: int, chosen: dict) -> str | None:
    """Why no ranked memory set can reach `rank` on this stage (doomed_sets), or None. Logs each set's P(reach)."""
    from gk.exam import master

    road = master.load_road(r.service.cfg.data / "master" / "road.json") or {}
    bases = (chosen.get("result") or {}).get("bases") or {}
    plan = next((x.get("plan") for x in chosen.get("order") or [] if x.get("plan") in bases), None)
    key = (bases.get(plan) or {}).get("schedule")
    rivals = master.rivals(road, idol, key, stage) if road and key else []
    target = rank_target(stage_file(r, stage), rivals, rank)
    if not target:
        await r.step(f"stage {stage}: no target for rank {rank} known; no doomed-stage check")
        return None
    bad, notes = doomed_sets(chosen.get("order") or [], target)
    await r.step(f"stage {stage}: rank {rank} needs {target:,}; " + "; ".join(notes))
    return (f"no memory set reaches rank {rank} ({target:,}) in any simulated game, even ×{doom.FIDELITY:g}"
            if bad else None)


async def road_clear(r: Run) -> str:
    """Clear an idol's stages in order up to `upto`, each at `rank` or better: play, retry while short of it
    (changing the memories after two misses), then on to the next stage."""
    from gk.agent.actions import Failed

    idol, upto, want = r.args["idol"], int(r.args["upto"]), int(r.args["rank"])
    max_tries = int(r.args.get("tries") or 8)  # per stage
    budget = float(r.args.get("think", "2"))
    script_spec = str(r.args.get("script") or "").strip()
    retire_at = parse_retire_at(r.args.get("retire_at"))
    done: list[str] = []
    tries: dict[int, int] = {}
    stage = None
    pick = int(r.args["stage"]) if r.args.get("stage") else None  # a cleared stage to play again first
    current = None
    use_sets = str(r.args.get("memsets", "1")) != "0"
    plans: dict[int, dict] = {}  # stage → the ranked memory sets and the retry state (memform)
    r.road_memset = None
    for _ in range(200):
        v = await open_idol(r, idol)
        if on_map(v):
            await nap(r, 1.0)  # the map scrolls to the current stage first; a tap during it is lost
            if pick and current is None:  # where the map opened: the stage to go back to afterwards
                current = selected_stage(v) or 0
            if pick:
                v = await select_stage(r, pick)
                await r.tap(v.find("挑戦する", ("button",)), f"stage {pick}")
            else:
                await r.tap(v.find("挑戦する", ("button",)), "the current stage")
            try:
                v = await r.scene(lambda v: on_setup(v) or in_battle(v) or bool(v.find("SKIP")), "the stage setup",
                                  timeout=20)
            except Failed:
                continue  # still the map: tap again
        if on_setup(v):
            stage = await setup_stage(r) or stage
            if pick and stage and stage != pick:  # another stage's setup (the current one): back to the map for pick
                b = v.find("back", ("icon",))
                await (r.tap(b, "back to the map") if b else r.poke(226, 912))
                try:
                    await r.scene(on_map, "the map", timeout=20)
                except Failed:
                    pass  # open_idol copes with whatever shows
                continue
            if stage and stage > upto:
                break
            n = tries.get(stage, 0)
            # The game keeps the last formation, which may be a rotated (weaker) set from an earlier run: the
            # first try of a run starts from the strongest memories. Later misses rotate to others every second
            # try, except on max-score stages (24), where a weaker set cannot help.
            state = plans.setdefault(stage, {}) if use_sets else None
            change = bool(state and state.pop("change", False)) and not script_spec
            if v.find("メインメモリーのおすすめ効果") or n == 0 or change or (
                    state is None and not script_spec and n % 2 == 0 and stage not in MAX_SCORE_STAGES):
                if state is not None and not state.get("failed"):
                    try:
                        from gk.agent import memform
                        await memform.form_ranked(r, idol, stage, state)
                        v = await r.scene(on_setup, "the setup with memories")
                    except Exception as e:  # noqa: BLE001 - any failure falls back to the old formation
                        await r.step(f"memory sets: {e}; forming by ステージ総合力 instead", "warn")
                        state["failed"] = True
                        r.road_memset = None
                        await reset_quietly(r)
            if v.find("メインメモリーのおすすめ効果") or (
                    (n == 0 or (not script_spec and n % 2 == 0 and stage not in MAX_SCORE_STAGES))
                    and (state is None or state.get("failed"))):
                r.road_memset = None  # form_deck replaces the ranked set: its customs must not go to that set
                for _ in range(2):  # a formation left empty (the picker closed early) shows the empty-state hint
                    await form_deck(r, offset=0 if n == 0 or script_spec or stage in MAX_SCORE_STAGES else (n // 2) * 2 % 6)
                    v = await r.scene(on_setup, "the setup with memories")
                    await nap(r, 1.0)
                    v = await r.scene(on_setup, "the setup with memories")
                    if not v.find("メインメモリーのおすすめ効果"):
                        break
            r.road_stage = stage
            if str(r.args.get("setup_events", "1")) != "0":
                try:  # turn 1's event, which no battle screen lists (docs/screens.md, Stage setup)
                    r.road_setup_events = (stage, await read_setup_events(r, stage))
                except Exception as e:  # noqa: BLE001 - a probe that fails must not stop the run
                    await r.step(f"setup events: {e}; going on without", "warn")
                    r.road_setup_events = None
                v = await r.scene(on_setup, "the setup", timeout=15)
            if (state is not None and not state.get("failed") and "chosen" in state and "doom" not in state
                    and stage not in MAX_SCORE_STAGES and not script_spec and retire_at is None
                    and r.args.get("retire", "1") != "0"):
                state["doom"] = await stage_doomed(r, idol, stage, want, state["chosen"])
            if state and state.get("doom"):
                await r.step(f"stage {stage}: {state['doom']}; not playing it", "warn")
                return "; ".join([*done, f"stage {stage}: {state['doom']}"])
            await r.step(f"stage {stage}: try {n + 1}")
            v = await start_stage(r, stage)
        if not in_battle(v) and v.find("SKIP"):  # a story first
            await r.tap(v.find("SKIP"), "skip the story")
            v = await r.scene(timeout=15)
            if b := v.find("決定", ("button",)):
                await r.tap(b, "confirm skipping")
            continue
        if not in_battle(v):
            raise Failed(f"expected a battle, saw {v.name}")
        r.road_rank = None
        r.road_trace = None
        r.road_retire = str(r.args.get("retire", "1")) != "0"
        r.road_retired = False
        try:
            result = await play_battle(r, budget)
        except (Failed, Exception) as e:  # a misread battle: start over on whatever is on screen
            stage = battle_stage(r, stage)
            errors = getattr(r, "road_errors", 0) + 1
            r.road_errors = errors
            r.tapped_at = max(float(getattr(r, "tapped_at", 0.0) or 0.0), time.time())
            await r.step(f"stage {stage}: {e}; resuming ({errors})", "warn")
            if errors > 6:
                raise
            continue
        stage = battle_stage(r, stage)
        rank = getattr(r, "road_rank", None)
        tries[stage] = tries.get(stage, 0) + 1
        await r.step(f"stage {stage} try {tries[stage]}: rank {rank or '-'} ({result[:60]})")
        if r.road_retired:
            if tries[stage] >= max_tries:
                if r.args.get("tries") or retire_at is not None:
                    await r.step(f"stage {stage}: {tries[stage]} tries, the last retired; try budget spent")
                    return f"stage {stage}: retired, budget of {max_tries} tries spent"
                raise Failed(f"stage {stage}: retired after {tries[stage]} tries")
            state = plans.get(stage)
            if not script_spec and state is not None and not state.get("failed") and "chosen" in state:
                from gk.agent import memform
                state["change"] = memform.next_set(state, state["chosen"], stage in MAX_SCORE_STAGES,
                                                   deals.load(deals_root(r), idol, stage))
            continue
        v = await r.scene(timeout=20)
        # On max-score stages (e.g. stage 24) or scripted experiments with an explicit try budget, spend all tries.
        spend_all = bool((stage in MAX_SCORE_STAGES or script_spec) and r.args.get("tries") and tries[stage] < max_tries)
        if rank is not None and rank <= want and not spend_all:
            done.append(f"{stage}: {rank}位 in {tries[stage]}")
            if pick and stage == pick:  # back to where the map was (not after some other battle, e.g. a resumed one)
                pick = current if current and current != pick else None
            for _ in range(3):
                if v.find("一覧に戻る", ("button",)) or on_map(v):
                    break
                if nxt := v.find("次へ", ("button",)) or road_ranking_next_button(v):
                    await r.tap(nxt, "next")
                    try:
                        v = await r.scene(
                            lambda v: bool(
                                v.find("一覧に戻る", ("button",))
                                or v.find("次へ", ("button",))
                                or road_ranking_next_button(v)
                                or on_map(v)
                            ),
                            "一覧に戻る or 次へ",
                            timeout=15,
                        )
                    except Failed:
                        break
                else:
                    break
            if stage and stage >= upto:
                if b := v.find("一覧に戻る", ("button",)):
                    await r.tap(b, "back to the map")
                break
            b = v.find("一覧に戻る", ("button",))
            if b:
                await r.tap(b, "back to the map")
            try:
                await r.scene(lambda v: on_map(v) or bool(v.dialog) or bool(v.find("閉じる")), "the map", timeout=30)
            except Failed:
                pass  # the loop below and open_idol cope with whatever is showing
            for _ in range(5):  # rewards and notices pop up on the map
                v = await r.scene(timeout=10)
                if on_map(v):
                    break
                if not await r.close_dialog(v):
                    await r.poke(270, 870)
                    await nap(r, 1)
        else:
            if tries[stage] >= max_tries:
                if r.args.get("tries"):  # a set budget (e.g. rotating idols overnight): stop cleanly, not as a failure
                    await r.step(f"stage {stage}: rank {rank} after {tries[stage]} tries; try budget spent")
                    return f"stage {stage}: rank {rank}, budget of {max_tries} tries spent"
                raise Failed(f"stage {stage}: rank {rank} after {tries[stage]} tries")
            b = v.find("再挑戦", ("button",))
            if not b:
                for _ in range(3):
                    if nxt := v.find("次へ", ("button",)) or road_ranking_next_button(v):
                        await r.tap(nxt, "next")
                    try:  # without a tap the screen read is the one already taken: wait for the buttons
                        v = await r.scene(
                            lambda v: bool(
                                v.find("再挑戦", ("button",))
                                or v.find("次へ", ("button",))
                                or road_ranking_next_button(v)
                            ),
                            "再挑戦 or 次へ",
                            timeout=15,
                        )
                    except Failed:
                        break
                    if b := v.find("再挑戦", ("button",)):
                        break
            # Always 再挑戦: a pass below `want` has opened the next stage, so the map would move on.
            if not b:
                raise Failed(f"stage {stage}: no 再挑戦 after rank {rank}")
            await r.tap(b, f"retry stage {stage}")
            v = await r.scene(lambda v: in_battle(v) or on_setup(v) or retry_dialog(v), "the retry",
                              timeout=40)
            state = plans.get(stage)
            if script_spec:
                reform = False
            elif state is not None and not state.get("failed") and "chosen" in state:
                from gk.agent import memform
                state["change"] = memform.next_set(state, state["chosen"], stage in MAX_SCORE_STAGES,
                                                   deals.load(deals_root(r), idol, stage))
                reform = state["change"]
                if reform:
                    await r.step(f"stage {stage}: next set #{state['idx'] + 1}, equivalent within the ranker's confidence (a new deal)")
            else:
                reform = tries[stage] % 2 == 0
            if retry_dialog(v):  # 編成して (to the setup, where the memories may change) or 同じ編成で
                v = await confirm_retry(r, v, reform=reform)
            if on_setup(v):
                continue
    return "; ".join(done) or "nothing cleared"


# ───────────────────────────── scouting each idol's deck ─────────────────────────────

IDOLS = ("花海咲季", "月村手毬", "藤田ことね", "有村麻央", "葛城リーリヤ", "倉本千奈", "紫雲清夏", "篠澤広",
         "姫崎莉波", "花海佑芽", "秦谷美鈴", "十王星南", "雨夜燕", "氷渡香名江")
MENU_AT = (489, 900)  # the battle's menu (bottom right): クリア条件, ヘルプ, リタイア, 再挑戦
BACK_AT = (224, 910)  # the back chevron of the map's nav pill: to the アイドルへの道 top


def idol_name(text: str) -> str | None:
    """The idol an OCR'd card name is (「麻央」, 「葛城リ」, 「永渡香名江」): a unique name holding it, else the
    closest at ratio ≥ 0.6."""
    t = norm(text)
    if len(t) < 2 or not re.search(r"[一-龯ぁ-んァ-ヶ]", t):
        return None
    holds = [n for n in IDOLS if t in n]
    if len(holds) == 1:
        return holds[0]
    best = max(IDOLS, key=lambda n: SequenceMatcher(None, t, n).ratio())
    return best if SequenceMatcher(None, t, best).ratio() >= 0.6 and not holds else None


def road_cards(v: View) -> dict[str, dict]:
    """The idol cards on the アイドルへの道 top: name → {cleared, stars, locked}. A card's header reads STAGE N,
    N being the highest stage cleared (「STAGE -」 on a locked idol); its name sits ~155 px below and the stars
    (「29/81」) ~200 px below."""
    out: dict[str, dict] = {}
    for st in v.elements:
        m = re.fullmatch(r"STAGE(\d{1,2}|-)?", norm(st.text).upper())
        if not m:
            continue
        sx, sy = st.centre
        col = [e for e in v.elements if abs(e.centre[0] - sx) < 0.13 and 0.12 < e.centre[1] - sy < 0.25]
        name = next((n for e in sorted(col, key=lambda e: e.centre[1]) if e.centre[1] - sy < 0.2
                     and (n := idol_name(e.text))), None)
        if not name:
            continue
        stars = next((int(m2.group(1)) for e in col if (m2 := re.search(r"(\d{1,2})/81", norm(e.text)))), None)
        num = m.group(1)
        out[name] = {"cleared": int(num) if num and num.isdigit() else None, "stars": stars,
                     "locked": not (num and num.isdigit())}
    return out


async def road_top(r: Run) -> View:
    """The アイドルへの道 top (the idol list), from the map by its back chevron or else from home. A battle cut
    off earlier (「アイドルへの道再開」) is retired, not resumed."""
    from gk.agent.actions import Failed

    v = await r.scene()
    if on_map(v):
        await r.poke(*BACK_AT)
        await nap(r, 1.5)
        v = await r.scene()
    for _ in range(3):
        if v.find("合計") or v.find("IDOLROAD"):
            return v
        if v.find("再開する"):
            await r.tap(v.find("リタイア", ("button",)) or v.find("リタイア"), "retire the cut-off stage")
            await nap(r, 1.0)
            v = await r.scene()
            if ok := v.find("OK", ("button",)):
                await r.tap(ok, "confirm the retire")
            await nap(r, 1.5)
            v = await r.scene()
            continue
        v = await r.home()
        tab = next((e for e in v.elements if norm(e.text) == norm("コンテスト") and e.centre[1] > 0.85), None)
        if not tab:
            raise Failed("no コンテスト tab on home")
        await r.tap(tab, "open the コンテスト tab")
        v = await r.scene(lambda v: bool(v.find("への道")), "アイドルへの道 on the コンテスト tab")
        await r.tap(v.find("への道"), "open アイドルへの道")
        v = await r.scene(lambda v: bool(v.find("合計")) or bool(v.find("再開する")), "the アイドルへの道 top",
                          timeout=30)
    raise Failed(f"not on the アイドルへの道 top: {v.name}")


async def read_road_list(r: Run) -> dict[str, dict]:
    """Every idol card on the top, scrolling the list down until no new card shows (wheel at 270,600)."""
    await road_top(r)
    for _ in range(3):  # the list keeps its scroll: start from its top
        await r.wheel(270, 600, -12)
        await nap(r, 0.4)
    await nap(r, 0.6)
    v = await r.scene()
    cards: dict[str, dict] = {}
    still = 0
    for _ in range(8):
        got = road_cards(v)
        new = {k: c for k, c in got.items() if k not in cards}
        cards.update(new)
        for k, c in got.items():  # a card cut off at the screen's foot: its stars show after the scroll
            cards[k].update({f: x for f, x in c.items() if cards[k].get(f) is None and x is not None})
        still = 0 if new else still + 1
        if still >= 2 or len(cards) == len(IDOLS):
            break
        await r.wheel(270, 600, 6)
        await nap(r, 0.8)
        v = await r.scene()
    for _ in range(3):  # back to the list's top, where open_idol starts scrolling
        await r.wheel(270, 600, -12)
        await nap(r, 0.4)
    return cards


async def retire_battle(r: Run) -> View:
    """Drop the battle on screen: the menu (489,900) → リタイア → 「リタイアしてステージ一覧に戻りますか？」 OK.
    It costs nothing and lands on the idol's map."""
    from gk.agent.actions import Failed

    for _ in range(3):
        await r.poke(*MENU_AT)
        await nap(r, 1.0)
        v = await r.scene()
        if not (b := v.find("リタイア", ("button",))):
            if find_round_x(await r.frame()):
                await close_popup(r)
            continue
        await r.tap(b, "retire")
        v = await r.scene(lambda v: bool(v.find("破棄")) or bool(v.find("戻りますか")) or bool(v.find("OK", ("button",))),
                          "the retire confirm", timeout=10)
        if ok := v.find("OK", ("button",)):
            await r.tap(ok, "confirm the retire")
        else:
            await r.poke(375, 870)  # OK, right of キャンセル
        return await r.scene(lambda v: on_map(v) or on_setup(v), "the map after retiring", timeout=30)
    raise Failed("no リタイア in the battle menu")


def setup_numbers(v: View) -> dict:
    """What the stage setup shows as text: the Vo/Da/Vi multipliers (the three 「N%」 right of the stats, top to
    bottom), the turn count (「18」 over 「ターン」), the memories' powers (4–5 digit numbers on the Main/Sub tiles)
    and the main memory's おすすめ効果 (the word under it)."""
    pcts = sorted((e.centre[1], int(m.group(1))) for e in v.elements if e.centre[0] > 0.7 and 0.25 < e.centre[1] < 0.45
                  for m in [re.fullmatch(r"(\d{2,5})%", norm(e.text))] if m)
    out: dict = {}
    if len(pcts) == 3:
        out["mults"] = {k: p / 100 for k, (_, p) in zip(("vo", "da", "vi"), pcts)}
    turns = [int(norm(e.text)) for e in v.elements if e.centre[1] < 0.08 and 0.3 < e.centre[0] < 0.5
             and re.fullmatch(r"\d{1,2}", norm(e.text))]
    if turns:
        out["turns"] = turns[0]
    out["memory_power"] = [int(norm(e.text)) for e in sorted(v.elements, key=lambda e: (round(e.centre[1], 1), e.centre[0]))
                           if 0.6 < e.centre[1] < 0.75 and re.fullmatch(r"\d{4,6}", norm(e.text))]
    if rec := v.find("おすすめ効果"):
        x, y = rec.centre
        near = [norm(e.text) for e in v.elements if abs(e.centre[1] - y - 0.03) < 0.02 and abs(e.centre[0] - x) < 0.15
                and e is not rec and norm(e.text)]
        out["recommended"] = near[0] if near else None
    out["texts"] = [norm(e.text) for e in v.elements if norm(e.text)]
    return out


async def scout_battle(r: Run, idol: str, stage: int | None) -> dict:
    """Read the battle on screen as play_battle does before its first play: the deck with each card's in-battle text
    (customised memory cards), the P items, the schedule (multipliers, every turn's type, events) and 体力; the
    master check names the schedule. Plays nothing."""
    from gk.exam.compiler import compile_stage

    lib = load_cards()
    catalogue = sorted(lib)
    CATALOGUE[:] = catalogue
    zukan = json.loads((r.service.cfg.data / "zukan" / "zukan.json").read_text())
    item_names = sorted({e["name"] for e in zukan["kinds"]["item"]})
    hud = await wait_ready(r, catalogue)
    piles = await read_piles(r, catalogue, item_names)
    deck = [n for p in ("手札", "山札", "捨札", "除外") for n in piles[p]]
    want = sum(piles["counts"].values()) if piles["counts"] else None
    await r.step(f"{idol}: deck {len(deck)}/{want}: {', '.join(deck)}")
    custom_lines = await read_customs(r, piles, deck, zukan)
    items = piles.get("items", {})
    for name, note in complete_items(items, r.service.cfg.data / "master" / "items.json"):
        await r.step(f"P item {name}: cut off on screen, completed from master data: {note}", "warn")
    if map_items := split_map_items(items):
        await r.step(f"{idol}: P items with produce-map effects only (left out): " + ", ".join(map_items))
    await r.step(f"{idol}: P items: " + "; ".join(f"{k}: {v}" for k, v in items.items()))
    hud = await wait_ready(r, sorted(set(deck) | {"眠気"}))
    sched = await read_schedule(r, hud["turns_left"] or 18)
    now = sched["current"] or 1
    total = now + (hud["turns_left"] or max(sched["later"], default=0) + 1) - 1
    types = ["?"] * total
    pct = sched["pct"]
    types[now - 1] = next((TYPES[n] for n in TYPES if hud["mult"] and pct.get(TYPES[n]) == hud["mult"]), None) \
        or hud["type"] or "?"
    for k, typ in sched["later"].items():
        if now + k <= total and typ in TYPES.values():
            types[now + k - 1] = typ
    config = {"idol": idol, "stage": stage, "saved": time.time(), "stamina": hud["hp"], "pass_rank": sched["pass_rank"],
              "from_turn": now, "mults": {k: v / 100 for k, v in pct.items()}, "turns": types,
              "events": {str(now + k): v for k, v in sched["events"].items() if now + k <= total},
              "items": list(items.values()), "item_names": list(items), "extra_draw": 0, "deck": deck,
              "custom": custom_lines, "piles": {p: piles[p] for p in ("手札", "山札", "捨札", "除外")},
              "counts": piles["counts"], "texts": piles["texts"]}
    config = compile_stage(await master_check(r, config))
    await r.step(f"{idol}: stage {stage}, {total} turns, mults {config['mults']}, types {' '.join(types)}, "
                 f"schedule {(config.get('reference') or {}).get('schedule')}")
    return config


async def road_scout(r: Run) -> str:
    """For each idol on the アイドルへの道 list (or `idols`), open its current stage (or `stage`), let the memories be
    picked as road-clear would, start the battle, read the deck, P items and schedule, and retire. Each idol's read
    goes to $GK_DATA/road/scout/<idol>.json, the list (stage cleared, stars, locked) to road/scout/list.json."""
    from gk.agent.actions import Failed

    root = r.service.cfg.data / "road" / "scout"
    root.mkdir(parents=True, exist_ok=True)
    cards = await read_road_list(r)
    (root / "list.json").write_text(json.dumps({"read": time.time(), "idols": cards}, ensure_ascii=False, indent=1))
    await r.step("list: " + ", ".join(f"{k} {'locked' if c['locked'] else c['cleared']} ({c['stars']}★)"
                                      for k, c in cards.items()))
    want = [norm(x) for x in (r.args.get("idols") or "").split(",") if x.strip()]
    pick = int(r.args["stage"]) if r.args.get("stage") else None
    todo = [k for k, c in cards.items() if not c["locked"] and (not want or any(w in k or k in w for w in want))]
    done, skipped = [], []
    for idol in todo:
        try:
            await road_top(r)
            v = await open_idol(r, idol)
            if in_battle(v):  # open_idol resumed a cut-off battle: drop it and start over from the map
                v = await retire_battle(r)
            if on_map(v):
                await nap(r, 1.0)
                current = selected_stage(v)
                if pick:
                    v = await select_stage(r, pick)
                await r.tap(v.find("挑戦する", ("button",)), f"{idol}: stage {pick or current}")
                for _ in range(3):
                    v = await r.scene(lambda v: on_setup(v) or in_battle(v) or bool(v.find("SKIP")), "the setup",
                                      timeout=20)
                    if on_setup(v) or in_battle(v):
                        break
                    await r.tap(v.find("SKIP"), "skip the story")
                    v = await r.scene(timeout=15)
                    if b := v.find("決定", ("button",)):
                        await r.tap(b, "confirm skipping")
            if not on_setup(v):
                raise Failed(f"expected the stage setup, saw {v.name}")
            stage = await setup_stage(r)
            if v.find("メインメモリーのおすすめ効果"):
                await form_deck(r)
                v = await r.scene(on_setup, "the setup with memories")
            await nap(r, 1.0)
            v = await r.scene(on_setup, "the setup")
            setup = setup_numbers(v)
            cv2.imwrite(str(root / f"{idol}-setup.png"), await r.frame())
            await r.step(f"{idol}: stage {stage} setup: mults {setup.get('mults')}, turns {setup.get('turns')}, "
                         f"memories {setup.get('memory_power')}, おすすめ {setup.get('recommended')}")
            r.road_stage = stage
            await r.tap(v.find("挑戦する", ("button",)), f"start stage {stage}")
            for _ in range(3):
                v = await r.scene(lambda v: in_battle(v) or bool(v.find("SKIP")), "the battle", timeout=40)
                if in_battle(v):
                    break
                await r.tap(v.find("SKIP"), "skip the story")
                v = await r.scene(timeout=15)
                if b := v.find("決定", ("button",)):
                    await r.tap(b, "confirm skipping")
            config = await scout_battle(r, idol, stage)
            config["progress"] = cards[idol]
            config["setup"] = setup
            (root / f"{idol}.json").write_text(json.dumps(config, ensure_ascii=False, indent=1))
            await retire_battle(r)
            done.append(f"{idol} {stage}")
        except Exception as e:  # noqa: BLE001 - one idol failing must not stop the others
            await r.step(f"{idol}: {e}", "warn")
            skipped.append(idol)
            try:
                v = await r.scene()
                if in_battle(v):
                    await retire_battle(r)
            except Exception as e2:  # noqa: BLE001
                await r.step(f"{idol}: could not retire: {e2}", "warn")
    await road_top(r)
    return f"scouted {', '.join(done) or 'nothing'}" + (f"; failed {', '.join(skipped)}" if skipped else "")


ROAD_STAGES = 27  # stages per idol (master road.json schedules and rivals run to 27)
STAGES = tuple(str(n) for n in range(1, ROAD_STAGES + 1))
RUN_NAME = re.compile(r"-(\d+|x|produce-[a-zA-Z0-9_-]+)(-\d+)?$")


def known_idols(data: Path) -> list[str]:
    """The user's アイドルへの道 idols, for the console's idol dropdowns: the unlocked ones on the last scouted list
    (road/scout/list.json, in the game's order), then any other name the road data holds (stage configs,
    memories, traces). A name within OCR distance of one already listed (永渡 for 氷渡) is the same idol."""
    root = data / "road"
    names: list[str] = []

    def add(name: str) -> None:
        n = norm(name or "").strip()
        if n and not any(SequenceMatcher(None, n, m).ratio() >= 0.75 for m in names):
            names.append(n)

    try:
        listed = json.loads((root / "scout" / "list.json").read_text()).get("idols") or {}
    except (OSError, ValueError):
        listed = {}
    for name, card in listed.items():
        if not (card or {}).get("locked"):
            add(name)
    for sub, pattern in (("stages", "*.json"), ("memories", "*.json"), ("traces", "*.jsonl")):
        for f in sorted((root / sub).glob(pattern)):
            add(RUN_NAME.sub("", f.stem))
    return names


def procedures(make, param):
    idol = lambda default: param("idol", "Idol (as on the list)", default, options=known_idols)
    objective = param("objective", "What the search maximises: mean, P(beat target), p90 (upside), p10 (safe)",
                      "mean", ("mean", "target", "upside", "safe"))
    script_param = param("script", "Scripted plays per turn (; turns, , plays; SKIP / card / index / * / SKIP*)", "")
    retire_at_param = param("retire_at", "Retire after reading this turn's hand (blank: play to end)", "")
    return [make("road-play", "Play アイドルへの道 battle", road_play,
                 (param("think", "Seconds of search per play", "2", ("0.5", "1", "2", "4")),
                  objective,
                  param("fast", "Skip the status list while the mirror and the HUD agree", "1", ("1", "0")),
                  param("master_check", "Check against master data and substitute clean events on high-fit matches", "1", ("1", "0")),
                  script_param,
                  retire_at_param)),
            make("road-clear", "Clear アイドルへの道 stages", road_clear,
                 (idol("氷渡香名江"),
                  param("upto", "Last stage", "10", STAGES),
                  param("stage", "Replay this stage first (blank: the current one)", "", ("", *STAGES)),
                  param("rank", "Required rank", "1", ("1", "2", "3")),
                  param("tries", "Tries per stage before giving up (blank: 8, a failure; set: stop cleanly)", ""),
                  param("think", "Seconds of search per play", "2", ("1", "2", "4")),
                  objective,
                  param("setup_events", "Read the stage's events off the setup's 応援/トラブル icons", "1", ("1", "0")),
                  param("memsets", "Form the set the memory-set ranker picks (else by ステージ総合力)", "1", ("1", "0")),
                  param("fast", "Skip the status list while the mirror and the HUD agree", "1", ("1", "0")),
                  param("master_check", "Check against master data and substitute clean events on high-fit matches", "1", ("1", "0")),
                  script_param,
                  retire_at_param)),
            make("road-scout", "Scout アイドルへの道 decks", road_scout,
                 (param("idols", "Idols (none picked: every unlocked one)", "", options=known_idols, many=True),
                  param("stage", "Stage to open (blank: each idol's current one)", "", ("", *STAGES)),
                  param("master_check", "Match schedule from master data and clean high-fit events", "1", ("1", "0"))))]
