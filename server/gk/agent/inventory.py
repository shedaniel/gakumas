"""Inventory scrape: every owned support card and memory, read off the アイドル tab's lists (read-only).

docs/architecture.md (Inventory scrape) is the contract: screens, the guard rules, and the output files
`$GK_DATA/inventory/supports.json` and `memories.json`. Two procedures:

- `inventory-supports`: アイドル → サポートカード. Each tile tapped once only selects it; the header above the list
  then shows the card's name, plan, rarity and `Lv n/cap`. The limit-break count is the index of `cap` in the
  card's master `level_caps`. The detail page (詳細を見る) is never opened: it carries Lv強化 and 上限解放.
- `inventory-memories`: アイドル → メモリー → メモリー (the idol filter set to ALL, put back afterwards). Each tile is
  selected, then 詳細を見る opens the memory's page: the プロデュース tab (idol card, its produce card, abilities)
  and the ステージ tab (stage power, Vo/Da/Vi/体力, P items, skill cards). The back icon returns to the list at the
  same scroll position.

Every name is a query snapped to masterdata (`gk.exam.resolve`); raw OCR only goes to each record's `ocr`.
Every tap goes through `ProduceGuard.check_tap` on the scene it is based on, plus a local list of words this
scrape must never tap (強化, 上限解放, 変換, 合成, ロック, …); a block fails the run. The two list screens and the memory
page always show an entry button to メモリー変換 / サポート変換 / メモリー合成, which the guard (rightly) reads as a
destructive screen; `mask_chrome` hides exactly those buttons at their fixed places, and only when no dialog is
open, so the guard judges the rest of the screen.

The pure parsers (`parse_*`, `group_ability_lines`, `full_tiles`, `measure_shift`) are tested offline against
saved scenes in `server/tests/agent/fixtures/inventory/`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from gk.agent import day_reset
from gk.agent.produce_guard import ProduceGuard
from gk.agent.scene import El, View, fix_ocr, nav_home_from_menu, norm
from gk.config import PLANS

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.inventory")

W, H = 540, 960

# Words a tap of this scrape must never carry, whatever the guard says: it only browses.
FORBIDDEN_TAPS = ("強化", "上限解放", "限界突破", "特訓", "レベルアップ", "変換", "合成", "売却", "分解", "削除", "ロック",
                  "解除", "一括", "購入", "交換", "決定", "はい", "OK", "開始", "編成", "保存", "使用", "受取", "受け取")

# Fixed chrome of the browsed screens that the guard reads as danger (centre px, words): the entry buttons to
# メモリー変換 / サポート変換 / メモリー合成 (memory list, support list, memory page) and the bottom bar's ガシャ tab
# label (the アイドル tab with its メモリー一覧 menu open). Masked out of the guard's view only at these places and
# only with no dialog open; tapping them stays forbidden.
_CONVERT = ("変換", "变换", "変换", "変換", "合成")
CHROME = (((0, 540, 305, 395), _CONVERT),  # memory page: the pill row (メモリー合成 is not always there)
          ((410, 510, 815, 885), ("ガシャ",)))  # the bottom bar's ガシャ tab label
SUPPORT_CONVERT_BOX = (15, 165, 690, 790)  # support list: サポート変換, bottom left (y ~ 710–770)
SUPPORT_GRID_BOX = (30, 510, 340, 740)  # support list grid: passive 上限解放可能 tile badges


def _px(box) -> tuple[float, float, float, float]:
    x, y, w, h = box
    return x * W, y * H, w * W, h * H


def _centre(box) -> tuple[float, float]:
    x, y, w, h = _px(box)
    return x + w / 2, y + h / 2


def _is_memory_list_convert_chrome(e: dict, detail: dict) -> bool:
    """True when `e` is the passive メモリー変換 pill/icon beside 詳細を見る on the メモリー list."""
    text = e.get("text") or ""
    if not any(w in text for w in _CONVERT):
        return False
    dx, dy, dw, dh = detail["box"]
    ex, ey, ew, eh = e["box"]
    return (
        ex >= dx + dw
        and ey + eh >= dy
        and ey <= dy + dh
        and ey >= dy - dh
        and eh <= dh * 2.0
    )


def mask_chrome(scene: dict) -> dict:
    """The scene without the fixed 変換 / 合成 entry buttons and passive support-list tile badges
    (see module doc). Never masks anything when a dialog is open."""
    els = scene.get("elements", [])
    if any(e.get("kind") == "dialog" for e in els):
        return scene
    detail = find_el(scene, "詳細を見る")
    on_memory_list = is_memory_list(scene)
    on_support_list = detail is not None and not on_memory_list

    def chrome(e: dict) -> bool:
        cx, cy = _centre(e["box"])
        text = e.get("text") or ""
        if any(x0 <= cx <= x1 and y0 <= cy <= y1 and any(w in text for w in words)
               for (x0, x1, y0, y1), words in CHROME):
            return True
        if on_memory_list and detail is not None and _is_memory_list_convert_chrome(e, detail):
            return True
        if on_support_list:
            x0, x1, y0, y1 = SUPPORT_CONVERT_BOX
            if x0 <= cx <= x1 and y0 <= cy <= y1 and any(w in text for w in _CONVERT):
                return True
            gx0, gx1, gy0, gy1 = SUPPORT_GRID_BOX
            if gx0 <= cx <= gx1 and gy0 <= cy <= gy1 and norm(text) == "上限解放可能":
                return True
        return False
    return {**scene, "elements": [e for e in els if not chrome(e)]}


def forbidden_label(label: str) -> str | None:
    return next((w for w in FORBIDDEN_TAPS if w in label), None)


# ───────────────────────────── pure parsers (tested offline) ─────────────────────────────

def _texts(scene: dict, kinds=("text", "button", "icon")) -> list[dict]:
    return [e for e in scene.get("elements", []) if e.get("kind") in kinds and (e.get("text") or "").strip()]


LV_RE = re.compile(r"L[vV]\.?\s*([0-9OoVv/／|Il7]{2,6})")
CAPS = (20, 25, 30, 35, 40, 45, 50, 55, 60)


def parse_level_bare(text: str) -> tuple[int, int] | None:
    """`n/cap` with the 「Lv」 lost (「v40/40」, 「20/40」): an explicit slash only."""
    m = re.search(r"(\d{1,2})\s*[/／]\s*(\d{2})(?!\d)", text.replace(" ", ""))
    if not m:
        return None
    lv, cap = int(m.group(1)), int(m.group(2))
    return (lv, cap) if cap in CAPS and 1 <= lv <= cap else None


def parse_level(text: str) -> tuple[int, int] | None:
    """`Lv n/cap` as OCR reads it: the slash comes back as / V I l | or a 7 (「Lv40740」, 「LV45V45」).
    The cap is two digits and one of the support caps 20–60; an all-digit run is only taken when one split
    is plausible (level ≤ cap)."""
    m = LV_RE.search(text.replace(" ", ""))
    if not m:
        return None
    s = m.group(1).replace("O", "0").replace("o", "0")
    parts = [p for p in re.split(r"[Vv/／|Il]", s) if p]
    if len(parts) == 2 and parts[0].isdigit() and parts[1][:2].isdigit():
        lv, cap = int(parts[0]), int(parts[1][:2])
        return (lv, cap) if cap in CAPS and 1 <= lv <= cap else None
    digits = "".join(parts)
    if not digits.isdigit():
        return None
    options = []
    if len(digits) == 5 and digits[2] in "71":
        options.append((int(digits[:2]), int(digits[3:])))
    if len(digits) == 4:
        options.append((int(digits[:2]), int(digits[2:])))  # the slash dropped
        if digits[1] in "71":
            options.append((int(digits[0]), int(digits[2:])))  # a one-digit level, slash read as 7 / 1
    ok = [(lv, cap) for lv, cap in options if cap in CAPS and 1 <= lv <= cap]
    return ok[0] if len(ok) == 1 else None
RARITY_RE = re.compile(r"(SSR|SR|R)")


def parse_support_header(scene: dict) -> dict:
    """The support list's header for the selected card: `{name, plan_text, plan, rarity, level, cap}` (None
    where not read). The name sits at the top right; plan (FREE プラン制限なし / センス …), rarity and Lv n/cap
    at the left above the list (y 220–340 px)."""
    out: dict[str, Any] = {"name": None, "plan_text": None, "plan": None, "rarity": None, "level": None,
                           "cap": None}
    els = _texts(scene)
    names = [e for e in els if _px(e["box"])[1] < 110 and _centre(e["box"])[0] > 230]
    if names:
        out["name"] = fix_ocr(max(names, key=lambda e: _px(e["box"])[2])["text"]).strip()
    band = [e for e in els if 210 < _centre(e["box"])[1] < 345 and _px(e["box"])[0] < 280]
    joined = "".join(fix_ocr(e["text"]) for e in sorted(band, key=lambda e: (e["box"][1], e["box"][0])))
    # the Lv line (y 275–335): its parts in x order, since OCR splits it (「LV」「1/40」, 「20/」「40」)
    line = "".join(fix_ocr(e["text"]) for e in sorted((e for e in band if 272 < _centre(e["box"])[1] < 338),
                                                       key=lambda e: e["box"][0]))
    if lv := parse_level(joined) or parse_level(line) or parse_level_bare(line):
        out["level"], out["cap"] = lv
    for e in band:
        t = fix_ocr(e["text"]).replace(" ", "")
        if "プラン" in t or "制限" in t or "限定" in t or any(p in t for p in PLANS) or "FREE" in t.upper():
            out["plan_text"] = t
            t2 = t.replace("ロック限定", "ロジック限定").replace("アノマ限定", "アノマリー限定")  # OCR drops a kana
            out["plan"] = next((p for p in PLANS if p in t2), "フリー" if ("制限" in t or "FREE" in t.upper()) else None)
        head = re.split(r"L[vV]", t)[0].upper()
        if (m := RARITY_RE.search(head)) and out["rarity"] is None and _centre(e["box"])[1] > 270:
            out["rarity"] = m.group(1)
    return out


def overlay_on_top(scene: dict, allowed: tuple[str, ...] = ()) -> bool:
    """A phone notification banner over the top of the game (y < 200 px): a text there that the screen
    itself does not put there (`allowed`). Reads taken then are redone."""
    words = ("返信", "既読", "いいね", "リポスト", "通知", "メッセージ")
    for e in _texts(scene):
        x, y, w, h = _px(e["box"])
        if 60 < y < 200 and any(wd in e["text"] for wd in words):
            return True
    return False


def group_ability_lines(lines: list[dict], top: float, bottom: float, final: bool = False) -> list[dict]:
    """Ability rows of the memory page from OCR lines: lines starting right of the ability icon (x 110–152 px)
    and below `top`; a line within 40 px under the previous one continues it (two-line abilities). A group
    touching the visible edge (`top` / `bottom`) may be cut off and is marked `cut`. Returns
    `[{text, y (first line top, px), cut}]`."""
    rows = []
    for e in lines:
        x, y, w, h = _px(e["box"])
        text = fix_ocr(e["text"]).strip()
        if x < 80 and w > 300 and e.get("kind") == "button":
            # the button finder boxed a whole ability box (icon included) with its text: one row; two lines
            # may come back joined in either order (「時、30％の確率で… 【ロジック専用】2次…」)
            if (m := re.match(r"(.+?)\s+(【.+)$", text)):
                text = m.group(2) + m.group(1)
            if y < top - 2 or y > bottom:
                continue
            rows.append((y, y + h, text, "box", x))
            continue
        if not (110 < x < 260) or y < top - 2 or y > bottom:
            continue
        rows.append((y, y + h, text, x >= 152, x))  # x ≥ 152: only a continuation (after an inline icon)
    rows.sort()
    groups: list[dict] = []
    for y0, y1, t, kind, x0 in rows:
        boxed = kind == "box"
        indented = kind is True
        joins = (groups and not boxed and not groups[-1]["_boxed"] and y0 - groups[-1]["_y1"] < 14
                 and y0 - groups[-1]["_last"] < 40)
        if joins:
            g = groups[-1]
            g["_parts"].append((y0, x0, t))
            g["_y1"], g["_last"] = max(g["_y1"], y1), y0
        elif not indented:  # the produce card's name and lines start at x ≥ 155 and never start a row
            groups.append({"y": y0, "_y1": y1, "_last": y0, "_boxed": boxed, "_parts": [(y0, x0, t)]})
    for g in groups:
        # pieces of one visual line (an inline status icon splits 「…確率」「で」「元気+4」) in x order
        lines: list[list[tuple]] = []
        for part in sorted(g["_parts"]):
            if lines and abs(part[0] - lines[-1][0][0]) < 12:
                lines[-1].append(part)
            else:
                lines.append([part])
        g["text"] = "".join(t for line in lines for _, _, t in sorted(line, key=lambda p: p[1]))
        if (m := re.match(r"(.+?)\s*(【.+)$", g["text"])):
            g["text"] = m.group(2) + m.group(1)  # two lines OCR returned second-first
    out = []
    for g in groups:
        # a text ending mid-sentence (「…の確率で」) lost its second line under the edge
        cut = (g["y"] < top + 3 or (g["_y1"] > bottom - 30 and not final)
               or g["text"].rstrip().endswith(("で", "、", "時", "開"))
               or len(g["text"]) < 8)  # a lone second line (「元気+4」): its first line is above the edge
        out.append({"text": g["text"], "y": round(g["y"]), "cut": cut})
    return out


def _find(scene: dict, word: str, y_range=(0, H)) -> dict | None:
    for e in _texts(scene):
        cy = _centre(e["box"])[1]
        if y_range[0] <= cy <= y_range[1] and word in norm(e["text"]):
            return e
    return None


def parse_memory_header(scene: dict) -> dict:
    """The memory page's fixed header (below the art): the idol card title (small, y ~395) and the idol's name
    (larger, y ~415). Returns `{title, idol}` as read."""
    out = {"title": None, "idol": None}
    cand = [e for e in _texts(scene, ("text", "button")) if 380 < _centre(e["box"])[1] < 455
            and 85 < _px(e["box"])[0] < 260]
    cand.sort(key=lambda e: e["box"][1])
    if len(cand) >= 2:
        out["title"] = fix_ocr(cand[0]["text"]).strip()
        out["idol"] = fix_ocr(cand[-1]["text"]).replace(" ", "").strip()
    elif cand:
        out["idol"] = fix_ocr(cand[0]["text"]).replace(" ", "").strip()
    return out


def parse_memory_produce(scene: dict, final: bool = False) -> dict:
    """The memory page's プロデュース tab as shown: `{produce_card, produce_card_tile, plan_text, abilities}`.
    The produce card's name is the line right of its icon under 獲得可能スキルカード; `abilities` are
    `group_ability_lines` below the アビリティ heading (or the whole scroll area when it scrolled away)."""
    out: dict[str, Any] = {"produce_card": None, "produce_card_tile": None, "plan_text": None, "phase": None,
                           "abilities": []}
    els = scene.get("elements", [])
    head = _find(scene, "獲得可能")
    abil = _find(scene, "アビリ", (480, H))  # OCR also reads アビリテイ
    if head:
        hy = _px(head["box"])[1]
        names = [e for e in _texts(scene, ("text", "button")) if hy + 15 < _px(e["box"])[1] < hy + 60
                 and _px(e["box"])[0] > 140]
        if names:
            out["produce_card"] = fix_ocr(names[0]["text"]).strip()
        tiles = [e for e in els if e.get("kind") == "tile" and hy < _px(e["box"])[1] < hy + 80
                 and _px(e["box"])[2] > 80]
        if tiles:
            out["produce_card_tile"] = {"name": tiles[0].get("text"), "score": tiles[0].get("score")}
        when = [e for e in _texts(scene) if abs(_px(e["box"])[1] - hy) < 25 and "後に獲得" in e["text"]
                or (abs(_px(e["box"])[1] - hy) < 25 and "開始時" in e["text"])]
        if when:
            t = when[0]["text"]
            out["phase_text"] = t
            out["phase"] = "ProduceStart" if "開始時" in t else "EndAuditionMid"  # 「中間試験/1次オーディション後に獲得」
        plans = [e for e in _texts(scene) if hy < _px(e["box"])[1] < hy + 110 and "のみ" in e["text"]]
        if plans:
            out["plan_text"] = fix_ocr(plans[0]["text"]).strip()
    top = _px(abil["box"])[1] + _px(abil["box"])[3] if abil else (H if head else 515)  # heading not yet in view
    out["abilities"] = group_ability_lines(_texts(scene, ("text", "button")), top, 880, final)
    return out


STAT_RIGHT = {"vo": 162, "da": 281, "vi": 400, "stamina": 471}  # right edges of the stat numbers, px


def parse_memory_stage(scene: dict) -> dict:
    """The memory page's ステージ tab as shown: `{power, stats {vo, da, vi, stamina}, items [tile], cards
    [{label, tile, slot}]}`. Stats are the numbers under the ボーカル/ダンス/ビジュアル/体力 labels; items are the
    P アイテム row's icons (named by perception's catalogue); cards are the スキルカード grid's icons with the
    name printed under each. `slot` is (row, col) counted from the スキルカード heading, so two reads at
    different scroll positions merge."""
    out: dict[str, Any] = {"power": None, "stats": None, "items": None, "cards": [], "cards_head": False}
    els = scene.get("elements", [])
    for e in _texts(scene):
        x, y, w, h = _px(e["box"])
        t = e["text"].replace(",", "")
        if y < 320 and x < 200 and re.fullmatch(r"\d{4,6}", t):
            out["power"] = int(t)
    lab = [e for e in _texts(scene) if any(k in e["text"] for k in ("カル", "ダンス", "ビジュ", "体力"))
           and 480 < _centre(e["box"])[1] < 620]
    if lab:
        ly = max(_px(e["box"])[1] for e in lab)
        stats: dict[str, int | None] = {k: None for k in STAT_RIGHT}
        for e in _texts(scene):
            x, y, w, h = _px(e["box"])
            t = e["text"].replace(",", "").replace(" ", "")
            # the stat's grade badge (B+, SS…) sits left of the number and OCR may run it in (「CC+2510」):
            # the number is the digits at the end, placed by the box's right edge
            m = re.search(r"(\d{1,5})$", t)
            if not m or not (ly + 5 < y + h / 2 < ly + 50):
                continue
            k = min(STAT_RIGHT, key=lambda s: abs(STAT_RIGHT[s] - (x + w)))
            if abs(STAT_RIGHT[k] - (x + w)) < 32:
                stats[k] = int(m.group(1))
        out["stats"] = stats
    item_head = _find(scene, "アイテム", (480, H))
    card_head = _find(scene, "スキルカード", (480, H)) or _find(scene, "ルカード", (480, H))
    if item_head:
        iy = _px(item_head["box"])[1]
        end = _px(card_head["box"])[1] if card_head else iy + 100
        tiles = [e for e in els if e.get("kind") == "tile" and iy < _centre(e["box"])[1] < end
                 and _px(e["box"])[2] < 80 and e.get("state") != "inferred"]
        out["items"] = [{"name": t.get("text"), "score": t.get("score"), "x": round(_px(t["box"])[0])}
                        for t in sorted(tiles, key=lambda t: t["box"][0])]
    if card_head:
        out["cards_head"] = True
        cy0 = _px(card_head["box"])[1] + _px(card_head["box"])[3]
        labels = [e for e in _texts(scene, ("text", "button")) if _px(e["box"])[1] > cy0]
        # the round-icon finder sometimes takes a card's label as an icon's caption: its box is the icon above
        icon_labels = [e for e in _texts(scene, ("icon",)) if _px(e["box"])[1] > cy0 - 5 and e["text"] not in
                       ("back", "menu", "home", "close")]
        for t in els:
            if t.get("kind") != "tile":
                continue
            x, y, w, h = _px(t["box"])
            if y < cy0 - 5 or w < 85:
                continue
            row, col = round((y - cy0 - 6) / 130), round((x - 50) / 112)
            if t.get("state") == "inferred":
                continue  # the grid finder completing the grid: an empty slot
            under = [e for e in labels if y + h - 8 < _px(e["box"])[1] < y + h + 30]
            label = None
            # OCR may run neighbouring labels into one line: a line much wider than a tile is split after each
            # "+" and the part over this tile taken
            for e in under:
                ex, _, ew, _ = _px(e["box"])
                if ew <= 1.3 * w and not (x - 10 < ex + ew / 2 < x + w + 10):
                    continue  # a label (centred under its icon) of another tile
                if ew > 1.3 * w and (not (ex - 30 < x + w / 2 < ex + ew + 5) or ex > x + 30):
                    continue
                text = fix_ocr(e["text"]).strip()
                if len(text.rstrip("+")) < 2 or text.isdigit():
                    continue  # a badge number (another card's customisation count) or a stray glyph
                parts = [p.strip() for p in re.split(r"(?<=\+)", text) if p.strip()]
                if ew > 1.3 * w and len(parts) > 1:
                    k = min(len(parts) - 1, max(0, int((x + w / 2 - ex) / (ew / len(parts)))))
                    text = parts[k]
                label = text
                break
            if label is None:
                for e in icon_labels:
                    ex, ey, ew, eh = _px(e["box"])
                    if x - 10 < ex + ew / 2 < x + w + 10 and y - 10 < ey < y + h and len(e["text"]) >= 2:
                        label = fix_ocr(e["text"]).strip()
                        break
            ref = t.get("ref") or {}
            name = t.get("text") if ref.get("kind") in (None, "card") else None
            out["cards"].append({"slot": [row, col], "label": label,
                                 "tile": {"name": name, "score": t.get("score") if name else None},
                                 "box": [round(x), round(y), round(w), round(h)]})
        out["cards"].sort(key=lambda c: tuple(c["slot"]))
    return out


CUSTOM_BOX = (66, 4, 34, 28)  # in a ~103 px card icon on the memory page: the blue customisation-count badge
PLUS_BOX = (75, 20, 25, 35)  # the red-orange + of an upgraded card


def _part(frame: np.ndarray, box: list[int], rel: tuple[int, int, int, int]) -> np.ndarray:
    x, y, w, h = box
    k = w / 103
    rx, ry, rw, rh = (round(v * k) for v in rel)
    return frame[y + ry:y + ry + rh, x + rx:x + rx + rw]


def card_custom_badge(frame: np.ndarray, box: list[int]) -> bool:
    """A skill card icon on the memory page carries the blue customisation-count badge at its top right
    (hue 85–100; 27–30% of the box when present, under 1% when not)."""
    crop = _part(frame, box, CUSTOM_BOX)
    if crop.size == 0:
        return False
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    blue = (hsv[..., 0] >= 85) & (hsv[..., 0] <= 100) & (hsv[..., 1] > 100) & (hsv[..., 2] > 100)
    return float(blue.mean()) > 0.15


def card_plus_mark(frame: np.ndarray, box: list[int]) -> float:
    """Share of red-orange pixels where an upgraded card shows its + (a fallback when its label was not read)."""
    crop = _part(frame, box, PLUS_BOX)
    if crop.size == 0:
        return 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    red = ((hsv[..., 0] < 10) | (hsv[..., 0] > 172)) & (hsv[..., 1] > 140) & (hsv[..., 2] > 170)
    return round(float(red.mean()), 3)


# ── the scrolling lists ──

@dataclass(frozen=True)
class ListGeom:
    band: tuple[int, int]  # y range of the list that no overlay covers
    drag_at: tuple[int, int]
    pitch: int = 91  # row pitch, px
    header: tuple[int, int, int, int] = (0, 40, 540, 300)  # the selected item's header (changes on select)
    cols: tuple[tuple[int, int], ...] = ((37, 189), (194, 346), (351, 503))  # tile columns, x px
    drag_px: int | None = None  # vertical drag length, px (defaults to min(180, band height // 2))


SUPPORT_LIST = ListGeom(band=(342, 738), drag_at=(270, 560))
MEMORY_LIST = ListGeom(band=(360, 644), drag_at=(270, 520))


def _white(frame: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    return (hsv[..., 1] < 30) & (hsv[..., 2] > 222)


def full_tiles(frame: np.ndarray, geom: ListGeom) -> list[tuple[int, int, int, int]]:
    """Tiles of the list wholly inside the clear band, as (x, y, w, h) px: per column (`geom.cols`), runs of rows whose middle is not the white list background,
    70–100 px tall, with white right above and below. A tile whose art has a near-white row splits into two
    short runs; those are joined when together they make one tile's height."""
    y0, y1 = geom.band
    white = _white(frame)
    # the three columns are fixed (x 37–189, 194–346, 351–503 on both lists): finding them from white gutters
    # failed on frames where a column's tiles have white art (the first run lost 5 memories that way)
    cols = list(geom.cols)
    out = []
    for cx0, cx1 in cols:
        strip = white[y0:y1, cx0 + 25:cx1 - 25].mean(axis=1) > 0.85
        runs, y, n = [], 0, len(strip)
        while y < n:
            if strip[y]:
                y += 1
                continue
            s = y
            while y < n and not strip[y]:
                y += 1
            runs.append([s, y])  # [first non-white row, first white row after]
        merged: list[list[int]] = []
        for run in runs:
            if (merged and merged[-1][1] - merged[-1][0] < 70 and run[1] - run[0] < 70
                    and 70 <= run[1] - merged[-1][0] <= 100 and run[0] - merged[-1][1] <= 12):
                merged[-1][1] = run[1]
            else:
                merged.append(run)
        for s, e in merged:
            if s > 0 and e < n and 70 <= e - s <= 100:
                out.append((cx0, y0 + s, cx1 - cx0, e - s))
    return sorted(out, key=lambda t: (t[1], t[0]))


def measure_shift(before: np.ndarray, after: np.ndarray, geom: ListGeom, max_shift: int = 420) -> int | None:
    """How far the list content moved up between two frames (px; 0 = not at all), by matching strips of
    `before` inside `after`'s band. None when no strip matches well."""
    y0, y1 = geom.band
    g0 = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY)
    g1 = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)
    band_h = y1 - y0
    strip_h = min(48, max(28, band_h // 6))
    stride = max(12, strip_h // 3)
    margin = min(8, max(4, band_h // 50))
    strict: list[int] = []
    relaxed: list[tuple[float, int]] = []
    for top in range(y1 - strip_h - margin, y0 + margin - 1, -stride):
        strip = g0[top:top + strip_h, 40:500]
        if strip.std() < 8:
            continue
        lo = max(y0, top - max_shift)
        area = g1[lo:top + strip_h + 4, 40:500]
        if area.shape[0] < strip.shape[0]:
            continue
        r = cv2.matchTemplate(area, strip, cv2.TM_CCOEFF_NORMED)[:, 0]
        j = int(np.argmax(r))
        score = float(r[j])
        shift = top - (lo + j)
        if score > 0.9:
            strict.append(shift)
        if score > 0.8:
            relaxed.append((score, shift))

    def _consensus(votes: list[int], min_votes: int, min_ratio: float) -> int | None:
        if len(votes) < min_votes:
            return None
        med = int(np.median(votes))
        agree = [v for v in votes if abs(v - med) <= 2]
        return med if len(agree) >= min_votes and len(agree) >= len(votes) * min_ratio else None

    if (dy := _consensus(strict, min_votes=2, min_ratio=0.5)) is not None:
        return dy
    # Sub-pixel scroll settling or mild tile shimmer can nudge correlation just below 0.9;
    # require stronger consensus and at least one high-confidence strip before accepting.
    if relaxed and max(sc for sc, _ in relaxed) >= 0.84:
        return _consensus([v for _, v in relaxed], min_votes=3, min_ratio=2 / 3)
    return None


def is_selected(frame: np.ndarray, tile: tuple[int, int, int, int]) -> bool:
    """The game's orange selection bracket rings the tile (its corners, just outside the tile)."""
    x, y, w, h = tile
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hit = 0
    for cx, cy in ((x, y), (x + w, y), (x, y + h), (x + w, y + h)):
        c = hsv[max(0, cy - 8):cy + 8, max(0, cx - 8):cx + 8]
        orange = (c[..., 0] >= 8) & (c[..., 0] <= 20) & (c[..., 1] > 150) & (c[..., 2] > 200)
        hit += float(orange.mean()) > 0.2
    return hit >= 3


# ── the memory rank badge and lock: matched against refs/inventory/ ──

REFS = Path(__file__).resolve().parent / "refs" / "inventory"
RANK_BOX = (20, 62, 95, 78)  # on the memory page: the rank badge at the top left of the art (x, y, w, h)
LOCK_BOX = (465, 118, 42, 44)  # on the memory page: the padlock at the top right


def _load_refs(prefix: str) -> dict[str, np.ndarray]:
    out = {}
    for p in sorted(REFS.glob(f"{prefix}-*.png")):
        out[p.stem[len(prefix) + 1:].split("_")[0] + "|" + p.stem] = cv2.imread(str(p))
    return out


def glyph_mask(crop: np.ndarray, prefix: str) -> np.ndarray:
    """The badge / padlock drawn over varying art, as a float mask: for ranks the pastel rainbow (pink, cyan)
    and gold letter fills (2 channels, blurred a pixel); for the padlock its white strokes."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV).astype(np.int16)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    if prefix == "lock":
        return ((v > 215) & (s < 50)).astype(np.float32)[..., None]
    rain = (v > 190) & (s > 35) & (((h >= 135) & (h <= 175)) | ((h >= 85) & (h <= 130)))
    gold = (h >= 12) & (h <= 35) & (s > 90) & (v > 170)
    m = np.stack([rain, gold], -1).astype(np.float32)
    return cv2.GaussianBlur(m, (3, 3), 0)


def _edges(img: np.ndarray) -> np.ndarray:
    e = cv2.Canny(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 60, 160).astype(np.float32)
    return cv2.GaussianBlur(e, (5, 5), 0)


def crop_similarity(a: np.ndarray, b: np.ndarray, prefix: str) -> float:
    """How alike two badge / padlock crops are, over ±4 px shifts. Ranks: the mean of the blurred-edge
    correlation (the letters' outlines) and the colour correlation (rainbow / gold / red families); on 18
    hand-labelled crops that beat either alone and the colour masks (leave-one-out). Padlock: its white
    strokes' masks."""
    b = cv2.resize(b, (a.shape[1], a.shape[0]))
    if prefix == "lock":
        ma, mb = glyph_mask(a, prefix)[..., 0], glyph_mask(b, prefix)[..., 0]
        if ma.sum() == 0 or mb.sum() == 0:
            return 0.0
        pad = cv2.copyMakeBorder(ma, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=0)
        return float(cv2.matchTemplate(pad, mb, cv2.TM_CCORR_NORMED).max())
    ea, eb = _edges(a), _edges(b)
    if ea.sum() == 0 or eb.sum() == 0:
        return 0.0
    edge = cv2.matchTemplate(cv2.copyMakeBorder(ea, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=0), eb,
                             cv2.TM_CCORR_NORMED).max()
    colour = cv2.matchTemplate(cv2.copyMakeBorder(a, 4, 4, 4, 4, cv2.BORDER_REPLICATE), b,
                               cv2.TM_CCOEFF_NORMED).max()
    return float((edge + colour) / 2)


def classify_crop(crop: np.ndarray, prefix: str, bar: float = 0.7) -> tuple[str | None, float]:
    """The label of the best-matching ref `refs/inventory/<prefix>-<label>[_n].png` by `crop_similarity`, or
    None below `bar` (or without refs)."""
    best, score = None, -1.0
    for key, ref in _load_refs(prefix).items():
        if ref is None:
            continue
        sc = crop_similarity(crop, ref, prefix)
        if sc > score:
            best, score = key.split("|")[0], sc
    return (best if score >= bar else None), round(score, 3)


def rank_label(label: str | None) -> str | None:
    return None if label is None else label.replace("p", "+")


# ───────────────────────────── resolution ─────────────────────────────

def _res(kind: str, text: str | None, **kw) -> dict | None:
    from gk.exam.resolve import resolve
    if not text:
        return None
    return resolve(kind, text, **kw)


def _support_master() -> dict[str, dict]:
    from gk.exam import master
    p = master.master_dir() / "supports.json"
    if not p.exists():
        return {}
    return {s["id"]: s for s in json.loads(p.read_text())["supports"]}


def resolve_support(head: dict, master: dict[str, dict]) -> dict:
    """One support card record of supports.json from a parsed header."""
    r = _res("support", head.get("name"))  # the rarity read is only a cross-check (OCR drops an S)
    entry = master.get(r["id"]) if r else None
    lb = None
    if entry and head.get("cap") in (entry.get("level_caps") or []):
        lb = entry["level_caps"].index(head["cap"])
    return {
        "id": r["id"] if r else None,
        "name": r["name"] if r else None,
        "rarity": entry.get("rarity") if entry else head.get("rarity"),
        "type": entry.get("type") if entry else None,
        "plan": entry.get("plan") if entry else head.get("plan"),
        "level": head.get("level"),
        "limit_break": lb,
        "confidence": round(float(r["confidence"]), 3) if r else 0.0,
        "ocr": {**head, "rarity_matches": (head.get("rarity") == entry.get("rarity")) if entry and
                head.get("rarity") else None, "cap_matches": (lb is not None) if entry and head.get("cap") else None,
                "plan_matches": (head.get("plan") == entry.get("plan")) if entry and head.get("plan")
                else None, "runner_up": r.get("runner_up") if r else None},
    }


def _tier(ability_id: str | None) -> int | None:
    m = re.search(r"-0([123])-\d{3}$", ability_id or "")
    return int(m.group(1)) if m else None


def resolve_memory(header: dict, produce: dict, stage: dict) -> dict:
    """One memory record of memories.json from the parsed page (the list fields `idx`, `rank`, `locked`
    are filled by the caller)."""
    idol_q = None
    if header.get("idol"):
        idol_q = f"{header['idol']}【{header['title']}】" if header.get("title") else header["idol"]
    idol = _res("idol", idol_q)
    plan = idol.get("plan") if idol else None
    if plan is None and produce.get("plan_text"):
        plan = next((p for p in PLANS if p in produce["plan_text"]), None)
    plans = [plan] if plan else None
    abilities, seen = [], set()
    for a in produce.get("abilities", []):
        r = _res("memory_ability", a["text"])
        if not r or r["id"] in seen:
            continue
        seen.add(r["id"])
        abilities.append({"id": r["id"], "text": r["name"], "level": _tier(r["id"]),
                          "confidence": round(float(r["confidence"]), 3)})
    cards = []
    for c in stage.get("cards", []):
        cands = []
        label, tile = c.get("label"), (c.get("tile") or {}).get("name")
        for q in (label, tile):
            if q and len(norm(q).rstrip("+")) >= 2:
                if (r := _res("card", q, plan=plans)) is not None:
                    cands.append(r)
        if not cands:
            cards.append({"id": None, "name": None, "upgraded": None, "custom": c.get("custom"),
                          "confidence": 0.0})
            continue
        best = max(cands, key=lambda r: r["confidence"])
        if c.get("plus") is not None:
            up = c["plus"] > 0.03  # the red + on the icon (0.07–0.09 when there, 0 when not); labels get cut short
        elif label:
            up = label.rstrip().endswith("+")
        else:
            up = bool(best.get("upgraded"))
        if up != bool(best.get("upgraded")):
            again = _res("card", best["name"].rstrip("+") + ("+" if up else ""), plan=plans, upgraded=up)
            if again and again["confidence"] >= 0.9:
                best = again
        conf = float(best["confidence"])
        if not label and (c.get("tile") or {}).get("score"):
            conf = min(conf, float(c["tile"]["score"]))  # named by the icon alone
        cards.append({"id": best["id"], "name": best["name"], "upgraded": bool(best.get("upgraded")),
                      "custom": c.get("custom"), "confidence": round(conf, 3)})
    items = []
    for it in stage.get("items") or []:
        r = _res("item", it.get("name"), plan=plans)
        if r:
            conf = min(float(r["confidence"]), float(it.get("score") or 1.0))  # named by the icon alone
            items.append({"id": r["id"], "name": r["name"], "confidence": round(conf, 3)})
    pc = produce.get("produce_card") or ((produce.get("produce_card_tile") or {}).get("name"))
    pcr = _res("card", pc, plan=plans) if pc else None
    if pcr:
        # the memory's produce card (獲得可能スキルカード) leads `cards`, marked, so the loadout search knows which
        # card a produce with this memory carries; its + is read off its name
        cards.insert(0, {"id": pcr["id"], "name": pcr["name"], "upgraded": bool(pcr.get("upgraded")),
                         "custom": None, "confidence": round(float(pcr["confidence"]), 3), "produce": True})
    confs = [x["confidence"] for x in abilities + cards + items]
    if idol:
        confs.append(float(idol["confidence"]))
    return {
        "idol_card_id": idol["id"] if idol else None,
        "idol_name": idol["name"] if idol else None,
        "plan": plan,
        "stats": {k: (stage.get("stats") or {}).get(k) for k in ("vo", "da", "vi")} if stage.get("stats") else None,
        "stamina": (stage.get("stats") or {}).get("stamina"),
        "power": stage.get("power"),
        "abilities": abilities,
        "cards": cards,
        "items": items,
        "phase": produce.get("phase"),
        "confidence": round(min(confs), 3) if confs else 0.0,
    }


def merge_ability_reads(top: list[dict], end: list[dict]) -> list[dict]:
    """The page's ability rows from its two reads: the scrolled-to-the-end read is the list's tail, the top
    read adds the rows above the tail's first row (matched by resolved id). A row cut at an edge or ending
    mid-sentence is never used; without an overlap the two are simply joined (repeats drop by id later)."""
    ids = lambda rows: [((_res("memory_ability", a["text"]) or {}).get("id"), a) for a in rows if not a["cut"]]
    head, tail = ids(top), ids(end)
    if tail:
        first = tail[0][0]
        k = next((i for i, (rid, _) in enumerate(head) if rid == first), None)
        if k is not None:
            return [a for _, a in head[:k]] + [a for _, a in tail]
    return [a for _, a in head] + [a for _, a in tail]


def memory_record(n: int, p1: dict, p2: dict, s1: dict, s2: dict, stage_frame: np.ndarray | None, stage_ok: bool,
                  badges: dict, rank_crop: np.ndarray | None, lock_crop: np.ndarray | None) -> dict:
    """One memories.json record from the page's four reads (プロデュース top / end, ステージ top / end), the stage
    frame (card + marks and customisation badges), the badge numbers read by the caller (`badges`, slot →
    count) and the rank / padlock crops. Shared by the live scrape and `tools/agent/inventory_refs.py reparse`."""
    header = parse_memory_header(p1)
    prod1, prod2 = parse_memory_produce(p1), parse_memory_produce(p2, final=True)
    produce = {**prod1, "abilities": merge_ability_reads(prod1["abilities"], prod2["abilities"])}
    st1, st2 = parse_memory_stage(s1), parse_memory_stage(s2)
    cards = {tuple(c["slot"]): c for c in st1["cards"] if c["box"][1] + c["box"][3] < 875}
    for c in st2["cards"] if stage_frame is not None else []:
        if c["box"][1] + c["box"][3] < 875:
            c["plus"] = card_plus_mark(stage_frame, c["box"])
            c["custom"] = badges.get(tuple(c["slot"]), 0)
            cards[tuple(c["slot"])] = c
    for c in cards.values():
        c.setdefault("custom", None)
    stage = {**st1, "cards": [cards[k] for k in sorted(cards)]}
    if st1["items"] is None and st2["items"] is not None:
        stage["items"] = st2["items"]
    rec = resolve_memory(header, produce, stage)
    rank, rank_score = classify_crop(rank_crop, "rank") if rank_crop is not None and rank_crop.any() else (None, 0.0)
    locked, lock_score = classify_crop(lock_crop, "lock") if lock_crop is not None else (None, 0.0)
    if not stage_ok:
        rec.update(stats=None, items=None, stamina=None, power=None)
        rec["cards"] = [c for c in rec["cards"] if c.get("produce")] or None
    rec["stage_available"] = stage_ok
    rec = {"idx": n, **rec, "rank": rank_label(rank), "locked": None if locked is None else locked == "closed",
           "ocr": {"header": header, "produce": produce, "stage": stage, "rank_score": rank_score,
                   "lock_score": lock_score}}
    order = ("idx", "idol_card_id", "idol_name", "plan", "rank", "stats", "abilities", "cards", "items",
             "locked", "confidence", "ocr")  # the contract's key order first
    return {k: rec.get(k) for k in order} | {k: v for k, v in rec.items() if k not in order}


# ───────────────────────────── live procedure ─────────────────────────────

class Blocked(Exception):
    pass


def _is_forbidden_text(text: str) -> bool:
    t = norm(text)
    return bool(forbidden_label(t)) or any(w in t for w in _CONVERT)


def find_el(scene: dict, words: str | tuple[str, ...], y_range=(0, H),
            kinds=("button", "text", "icon"), *, exclude_forbidden: bool = False) -> dict | None:
    targets = (words,) if isinstance(words, str) else words
    els = [e for e in scene.get("elements", []) if e.get("kind") in kinds
           and y_range[0] <= _centre(e["box"])[1] <= y_range[1]]
    for word in targets:
        w = norm(word)
        found = [e for e in els if w in norm(e.get("text") or "")
                 and (not exclude_forbidden or not _is_forbidden_text(e.get("text") or ""))]
        exact = [e for e in found if norm(e.get("text") or "") == w]
        if exact or found:
            return (exact or found)[0]
    return None


def idol_tab_button(scene: dict) -> dict | None:
    """The bottom nav's アイドル tab (tolerates OCR dropping ア → イドル)."""
    return find_el(scene, ("アイドル", "イドル"), (800, H), exclude_forbidden=True)


def support_card_button(scene: dict) -> dict | None:
    """The アイドル tab's サポートカード tile (tolerates OCR dropping ト → サポー カード)."""
    return find_el(scene, ("サポートカード", "サポート", "サポー"), (650, 780), exclude_forbidden=True)


def memory_button(scene: dict) -> dict | None:
    """The アイドル tab's メモリー tile (tolerates OCR dropping ー → メモリ)."""
    matches = [e for e in scene.get("elements", []) if e.get("kind") in ("button", "text", "icon")
               and 650 <= _centre(e["box"])[1] <= 780
               and "メモリ" in norm(e.get("text") or "")
               and not _is_forbidden_text(e.get("text") or "")]
    return min(matches, key=lambda e: _centre(e["box"])[0]) if matches else None


def memory_menu_button(scene: dict) -> dict | None:
    """The メモリー一覧 menu's left メモリー card (tolerates OCR dropping ー → メモリ)."""
    matches = [e for e in scene.get("elements", []) if e.get("kind") in ("button", "text", "icon")
               and 420 <= _centre(e["box"])[1] <= 580
               and "メモリ" in norm(e.get("text") or "")
               and "覧" not in norm(e.get("text") or "")
               and not _is_forbidden_text(e.get("text") or "")]
    return min(matches, key=lambda e: _centre(e["box"])[0]) if matches else None


def is_memory_menu_overlay(scene: dict) -> bool:
    """True when `scene` is the メモリー一覧 overlay (no dialog, メモリー card in y=420..580, and
    either the header in y=340..400 or the sibling HIF/選抜試験 card in y=420..580)."""
    if View.parse(scene).dialog is not None:
        return False
    if not memory_menu_button(scene):
        return False
    return bool(
        find_el(scene, ("覧", "賢", "メモリー"), (340, 400))
        or find_el(scene, ("HIF", "選抜試験"), (420, 580))
    )


def is_idol_tab(scene: dict) -> bool:
    """True when `scene` is the アイドル tab (no dialog, not a list sub-screen or メモリー一覧 overlay)."""
    return (not View.parse(scene).dialog
            and not find_el(scene, "詳細を見る")
            and not find_el(scene, "覧", (340, 400))
            and not is_memory_menu_overlay(scene)
            and bool(support_card_button(scene) or memory_button(scene)))


def is_memory_list(scene: dict) -> bool:
    """True when `scene` is the メモリー list screen (no dialog, 詳細を見る + 所持数)."""
    if View.parse(scene).dialog is not None:
        return False
    return bool(find_el(scene, "詳細を見る")) and bool(find_el(scene, "所持数"))


def is_memory_detail(scene: dict) -> bool:
    """True when `scene` is a memory detail page (no dialog, not home, no 詳細を見る)."""
    v = View.parse(scene)
    if v.dialog or v.is_home or find_el(scene, "詳細を見る"):
        return False
    return bool(find_el(scene, "メモリー詳細")
                or (find_el(scene, "プロデュース", (440, 580))
                    and (find_el(scene, "ステ", (440, 580)) or find_el(scene, "コンテスト", (440, 580))))
                or find_el(scene, "履歴", (380, 480)))


@dataclass
class Scraper:
    r: Run
    guard: ProduceGuard = field(default_factory=ProduceGuard)
    out: Path | None = None
    taps: int = 0

    @property
    def raw(self) -> dict:
        return getattr(self.r.service, "scene_raw", None) or {}

    async def read(self, want: Callable[[dict], bool] = lambda s: True, what: str = "the screen",
                   timeout: float = 12.0, allow_dialog: bool = False) -> dict:
        """The first scene (raw dict) after the last tap that satisfies `want`; also screens it for danger."""
        from gk.agent.actions import Failed
        end = time.time() + timeout
        strikes = 0
        while True:
            v = await self.r.scene(lambda v: True, what, timeout=max(1.0, end - time.time()))
            raw = self.raw if self.raw.get("ts") == v.ts else {"ts": v.ts, "elements": [
                {
                    "kind": e.kind,
                    "box": list(e.box),
                    "text": e.text,
                    "state": e.state,
                    **({"class": e.tile_class} if e.tile_class else {}),
                }
                for e in v.elements
            ]}
            rep = self.guard.classify(mask_chrome(raw))
            dialog = any(e.get("kind") == "dialog" for e in raw.get("elements", []))
            if rep.dangerous or (dialog and not allow_dialog):
                # a fade between screens can read as a dialog for one frame: look again before giving up;
                # nothing is tapped meanwhile
                strikes += 1
                if strikes >= 3:
                    raise Failed(f"unexpected screen during the inventory scrape: {View.parse(raw).name} "
                                 f"{rep.screen_summary}")
                await asyncio.sleep(1.0)
                self.r.tapped_at = time.time() - 0.4
                continue
            strikes = 0
            if want(raw):
                return raw
            if time.time() >= end:
                dump = self.r.service.cfg.data / "inventory" / "raw" / "failed-read.json"
                dump.write_text(json.dumps({"what": what, "scene": raw}, ensure_ascii=False))
                cv2.imwrite(str(dump.with_suffix(".png")), await self.r.frame())
                raise Failed(f"waited for {what}, saw {View.parse(raw).name} (kept as {dump.name})")
            self.r.tapped_at = time.time() - 0.4  # ask for a fresh read

    async def tap(self, scene: dict, x: float, y: float, label: str, why: str) -> None:
        """A guarded tap at frame px (x, y): the local never-tap words, then ProduceGuard on `scene`."""
        if (w := forbidden_label(label)):
            raise Blocked(f"refused to tap 「{label}」 ({w}): the inventory scrape only browses")
        self.guard.check_tap(mask_chrome(scene), label, why)
        self.taps += 1
        await self.r.tap(El("icon", (x / W - 0.01, y / H - 0.01, 0.02, 0.02), label), why,
                         point=(x / (W - 1), y / (H - 1)))

    async def tap_el(self, scene: dict, el: dict, why: str) -> None:
        cx, cy = _centre(el["box"])
        await self.tap(scene, cx, cy, el.get("text") or "?", why)

    def find_el(self, scene: dict, word: str | tuple[str, ...], y_range=(0, H),
                kinds=("button", "text", "icon"), *, exclude_forbidden: bool = False) -> dict | None:
        return find_el(scene, word, y_range, kinds, exclude_forbidden=exclude_forbidden)

    # navigation

    async def go_home(self) -> None:
        """Home by the bottom bar's ホーム tab, or the nav pill's home button on sub-screens (only when the pill's
        back icon shows: on home itself that spot is the お知らせ button). An information dialog (お知らせ, a
        notice) is closed with 閉じる; any other dialog fails the run."""
        for _ in range(10):
            s = await self.read(what="a screen", allow_dialog=True)
            v = View.parse(s)
            if v.is_home and not v.dialog:
                return
            if day_reset.is_title_redirect(v):
                recovered = await day_reset.recover_to_home(self.r, v, guard=self.guard)
                if recovered.is_home and not recovered.dialog:
                    return
                continue
            if v.dialog:
                close = self.find_el(s, "閉じる", (600, H))
                if not close:
                    from gk.agent.actions import Failed
                    raise Failed(f"a dialog on the way home: {v.name}")
                await self.tap_el(s, close, f"close {v.name}")
            elif tab := self.find_el(s, "ホーム", (800, H)):
                await self.tap_el(s, tab, "back to home")
            elif home_icon := next((e for e in s.get("elements", [])
                                    if e.get("kind") == "icon" and e.get("text") == "home"
                                    and _centre(e["box"])[1] > 800), None):
                await self.tap_el(s, home_icon, "back to home (nav home icon)")
            elif back_icon := next((e for e in s.get("elements", [])
                                    if e.get("kind") == "icon" and e.get("text") == "back"
                                    and _centre(e["box"])[1] > 800), None):
                await self.tap_el(s, back_icon, "back from sub-screen")
            elif self.find_el(s, "詳細を見る") or self.find_el(s, "履歴") or is_memory_detail(s):  # this scrape's own sub-screens
                pill = next((e for e in s.get("elements", [])
                             if e.get("kind") == "button" and _px(e["box"])[1] > 850
                             and _px(e["box"])[0] < 80 and _px(e["box"])[2] > 120), None)
                menu = next((e for e in s.get("elements", [])
                             if e.get("kind") == "icon" and e.get("text") == "menu"
                             and _centre(e["box"])[1] > 800), None)
                if pill:
                    px, py, _, ph = _px(pill["box"])
                    await self.tap(s, px + 41, py + ph / 2, "home", "back to home (nav pill anchor)")
                elif menu:
                    home = nav_home_from_menu(El("icon", tuple(menu["box"]), "menu"))
                    cx, cy = _centre(home.box)
                    await self.tap(s, cx, cy, "home", "back to home (nav pill from menu anchor)")
                else:
                    await asyncio.sleep(1.0)  # nav pill / menu not yet detected: read again
                    self.r.tapped_at = time.time() - 0.4
                    continue
            else:
                await asyncio.sleep(1.0)  # mid-transition: read again
                self.r.tapped_at = time.time() - 0.4
                continue
            await asyncio.sleep(1.0)
        from gk.agent.actions import Failed
        raise Failed("could not get back home")

    async def open_idol_tab(self, need: Callable[[dict], dict | None] | None = None) -> dict:
        ready = lambda s: is_idol_tab(s) and (need is None or bool(need(s)))
        s = await self.read(what="home", allow_dialog=True)
        if ready(s):
            return s
        for _ in range(3):
            if View.parse(s).dialog:
                break
            on_detail = is_memory_detail(s)
            if not on_detail and not self.find_el(s, "詳細を見る"):
                break
            back = next((e for e in s.get("elements", [])
                         if e.get("kind") == "icon" and e.get("text") == "back"
                         and _centre(e["box"])[1] > 800), None)
            if not back:
                break
            why = "back from memory detail to list" if on_detail else "back from list to the アイドル tab"
            await self.tap_el(s, back, why)
            s = await self.read(what="the アイドル tab", allow_dialog=True)
            if ready(s):
                return s
        if not is_idol_tab(s):
            await self.go_home()
            s = await self.read(what="home")
            tab = idol_tab_button(s)
            if not tab:
                from gk.agent.actions import Failed
                raise Failed("no アイドル tab on home")
            await self.tap_el(s, tab, "open the アイドル tab")
        return await self.read(ready, "the アイドル tab")

    # list sweeping

    async def sweep(self, geom: ListGeom, visit: Callable[[tuple[int, int, int, int], np.ndarray, int],
                                                        Awaitable[None]], limit: int = 0) -> int:
        """Visit every tile of the list once, top to bottom (see module doc). Tiles are keyed by their content
        position: the offset grows by each scroll's measured shift and is re-snapped to the tiles already seen,
        so it does not drift."""
        from gk.agent.actions import Failed
        offset, seen, n = 0, [], 0  # seen: (column x, content y) of visited tiles
        still = 0
        f = await self.r.frame()
        while True:
            tiles = full_tiles(f, geom)
            if not tiles:
                raise Failed("no list tiles on screen")
            for t in tiles:
                key = (t[0], t[1] + offset)
                if any(abs(key[0] - a) < 30 and abs(key[1] - b) < 30 for a, b in seen):
                    continue
                await visit(t, f, n)
                seen.append(key)
                n += 1
                if limit and n >= limit:
                    return n
                f = await self.r.frame()
            before = await self.r.frame()
            # A slow drag held before release (no fling) moves the list by its length less ~8 px of touch slop
            # (180 → 172–173 px on SUPPORT_LIST; scaled to <= half the band height on shorter bands like
            # MEMORY_LIST so >= 50% of the band overlaps for shift tracking and every row shows whole once).
            # The ADB wheel is not usable here: 5 notches (200 px) scrolled the support list ~430 px.
            x0, y0 = geom.drag_at
            band_h = geom.band[1] - geom.band[0]
            drag_px = geom.drag_px if geom.drag_px is not None else min(180, band_h // 2)
            half = drag_px / 2
            await self.r.drag((x0 / (W - 1), (y0 + half) / (H - 1)), (x0 / (W - 1), (y0 - half) / (H - 1)),
                              "scroll the list", steps=20, duration=0.6, hold=0.4)
            band = (0, geom.band[0], W, band_h)
            await self.r.still(band, hold=0.25, timeout=2.5, moved_from=before[geom.band[0]:geom.band[1]])
            await asyncio.sleep(0.2)
            f = await self.r.frame()
            dy = measure_shift(before, f, geom)
            if dy is None:
                # The list may still be settling from inertia or a transient frame: wait once more before failing.
                await self.r.still(band, hold=0.35, timeout=2.0)
                await asyncio.sleep(0.2)
                f = await self.r.frame()
                dy = measure_shift(before, f, geom)
            if dy is None:
                raise Failed("lost track of the list while scrolling")
            if dy <= 2:
                still += 1
                if still >= 2:
                    return n
                continue
            still = 0
            offset += dy
            # re-snap the offset to tiles already visited (each measure is good to a pixel or two)
            res = []
            for t in full_tiles(f, geom):
                near = [b for a, b in seen if abs(a - t[0]) < 30 and abs(b - (t[1] + offset)) < 30]
                if near:
                    res.append(min(near, key=lambda b: abs(b - (t[1] + offset))) - (t[1] + offset))
            if res:
                offset += int(np.median(res))


def check_levels_by_sort(supports: list[dict]) -> int:
    """The support list is read in its sort order; when that is Lv descending (nearly every neighbour pair
    agrees), a level outside its neighbours' range is an OCR slip (「Lv40/40」 read as 10/40). When the
    neighbours pin it (equal levels on both sides) it takes that level (`ocr.level_from: "sort"`), else it is
    set to null. Returns how many levels changed."""
    lv = [s.get("level") for s in supports]
    pairs = [(a, b) for a, b in zip(lv, lv[1:]) if a is not None and b is not None]
    if len(pairs) < 10 or sum(a >= b for a, b in pairs) < 0.9 * len(pairs):
        return 0
    changed = 0
    for i, sup in enumerate(supports):
        # bounds from the median of the 3 known levels on each side, so one slip does not move its neighbours'
        before = [lv[j] for j in range(i - 1, -1, -1) if lv[j] is not None][:3]
        after = [lv[j] for j in range(i + 1, len(lv)) if lv[j] is not None][:3]
        hi = sorted(before)[len(before) // 2] if before else None
        lo = sorted(after)[len(after) // 2] if after else None
        own = lv[i]
        ok = own is not None and (hi is None or own <= hi) and (lo is None or own >= lo)
        if ok:
            continue
        if hi is not None and hi == lo:
            sup["level"] = hi
            sup["ocr"]["level_from"] = "sort"
        else:
            sup["level"] = None
            sup["ocr"]["level_from"] = "unread (against the Lv sort)"
        sup["ocr"]["level_read"] = own
        changed += 1
    return changed


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(path)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


async def _check_queue(r: Run) -> None:
    from gk.agent.actions import Failed
    q = getattr(r.service, "queue", None) or []
    if any("produce" in str(getattr(it, "proc", None) or (it.get("proc") if isinstance(it, dict) else ""))
           for it in q):
        raise Failed("a produce is queued: not scraping the inventory now")


async def scrape_supports(r: Run) -> str:
    await _check_queue(r)
    sc = Scraper(r)
    limit = int(r.args.get("limit") or 0)
    root = r.service.cfg.data / "inventory"
    raw_dir = root / "raw" / "supports"
    raw_dir.mkdir(parents=True, exist_ok=True)
    master = _support_master()
    s = await sc.open_idol_tab(support_card_button)
    btn = support_card_button(s)
    if not btn:
        from gk.agent.actions import Failed
        raise Failed("no サポートカード button on the アイドル tab")
    await sc.tap_el(s, btn, "open the support card list")
    s = await sc.read(lambda s: bool(sc.find_el(s, "詳細を見る")) and bool(sc.find_el(s, "サポ", (650, 790))),
                      "the support card list")
    found: dict[str, dict] = {}
    dupes: list[dict] = []
    last = {"scene": s}

    async def visit(tile, frame, n):
        x, y, w, h = tile
        if not is_selected(frame, tile):
            before = await r.frame(SUPPORT_LIST.header)
            await sc.tap(last["scene"], x + w / 2, y + h / 2, "サポートカード tile", f"select support #{n + 1}")
            await r.still(SUPPORT_LIST.header, hold=0.15, timeout=2.0, moved_from=before)
        head = {}
        for attempt in range(4):
            scene = await sc.read(lambda s: bool(sc.find_el(s, "詳細を見る")), "the support header")
            head = parse_support_header(scene)
            if head["name"] and head["level"] and not overlay_on_top(scene):
                break
            await asyncio.sleep(1.5)
            r.tapped_at = time.time() - 0.4
        if not head.get("level"):
            # the big stylised Lv digits: OCR the Lv line alone, enlarged
            crop = (await r.frame())[268:340, 20:280]
            big = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            try:
                els = (await asyncio.to_thread(r.service.reader, big))["elements"]
                text = "".join(fix_ocr(e.get("text") or "") for e in sorted(els, key=lambda e: e["box"][0]))
                if lv := parse_level(text) or parse_level_bare(text):
                    head["level"], head["cap"] = lv
                    head["level_from"] = "crop"
            except Exception as e:  # an OCR failure leaves the level unread
                log.warning("Lv crop read failed: %s", e)
        last["scene"] = scene
        (raw_dir / f"{n:03d}.json").write_text(json.dumps(scene, ensure_ascii=False))
        rec = resolve_support(head, master)
        rec["ocr"]["list_pos"] = n
        if rec["id"] in found:
            dupes.append(rec)
            await r.step(f"#{n + 1} repeats {rec['name']} (kept the first)", "warn")
            return
        found[rec["id"] or f"unresolved-{n}"] = rec
        await r.step(f"#{n + 1} {rec['rarity']} {rec['name']} Lv{rec['level']} LB{rec['limit_break']} "
                     f"({rec['confidence']:.2f})")
        if n % 10 == 9:
            _write(root / "supports.partial.json", {"scraped_at": _now(), "supports": list(found.values())})

    completed = False
    try:
        count = await sc.sweep(SUPPORT_LIST, visit, limit)
        completed = True
    finally:
        fixed = check_levels_by_sort(list(found.values()))
        data = {"scraped_at": _now(), "supports": list(found.values())}
        if fixed:
            log.info("%d support levels checked against the list's Lv sort", fixed)
        if dupes:
            data["repeats"] = dupes
        if completed and not limit:
            _write(root / "supports.json", data)
        else:
            _write(root / "supports.partial.json", data)
        if completed:
            await sc.go_home()
        else:
            try:
                await sc.go_home()
            except Exception as e:
                log.warning("go_home after interrupted support scrape failed: %s", e)
    low = sum(1 for s in found.values() if s["confidence"] < 0.8)
    return f"{len(found)} support cards ({count} tiles, {low} low confidence, {sc.taps} taps)"


async def scrape_memories(r: Run) -> str:
    from gk.agent.actions import Failed
    await _check_queue(r)
    sc = Scraper(r)
    limit = int(r.args.get("limit") or 0)
    root = r.service.cfg.data / "inventory"
    raw_dir = root / "raw" / "memories"
    crops = root / "crops"
    raw_dir.mkdir(parents=True, exist_ok=True)
    crops.mkdir(parents=True, exist_ok=True)
    s = await sc.read(what="the current screen", allow_dialog=True)
    if not is_memory_menu_overlay(s):
        s = await sc.open_idol_tab(memory_button)
        btn = memory_button(s)
        if not btn:
            raise Failed("no メモリー button on the アイドル tab")
        await sc.tap_el(s, btn, "open the memory menu")
        s = await sc.read(is_memory_menu_overlay, "the メモリー一覧 menu")
    card = memory_menu_button(s)
    if not card:
        raise Failed("no メモリー card in the メモリー一覧 menu")
    await sc.tap_el(s, card, "open the memory list (the menu's left card)")
    is_list = is_memory_list
    s = await sc.read(is_list, "the memory list")
    total = None
    if (e := sc.find_el(s, "所持数")) and (m := re.search(r"(\d+)\s*/", e["text"].replace(",", ""))):
        total = int(m.group(1))
    # the idol filter: remember which face is ringed, switch to ALL, put it back at the end
    f = await r.frame()
    ring = _filter_ring(f)
    if ring is not None and ring > 70:
        all_el = sc.find_el(s, "ALL", (700, 770))
        await sc.tap(s, *(_centre(all_el["box"]) if all_el else (40, 733)), "ALL", "show every idol's memories")
        s = await sc.read(is_list, "the memory list (ALL)")
        await asyncio.sleep(0.5)
    start = int(r.args.get("start") or 0)
    out: list[dict] = []
    if start and (prev := root / "memories.json").exists():  # resume: keep what an earlier run read before `start`
        out = [m for m in json.loads(prev.read_text())["memories"] if m["idx"] < start]
    last = {"scene": s}
    is_prod = lambda s: bool(sc.find_el(s, "ステ", (440, 545))) and bool(
        sc.find_el(s, "アビリティ") or sc.find_el(s, "獲得可能"))
    on_page = lambda s: bool(sc.find_el(s, "ステ", (440, 545)))  # scrolled: the headings may be gone
    is_list_or_detail = lambda s: is_list(s) or is_memory_detail(s)

    async def back_to_list(bk: dict | None = None) -> None:
        if bk is None or not on_page(bk):
            bk = await sc.read(on_page, "the memory page")
        back = next((e for e in bk.get("elements", []) if e.get("kind") == "icon" and e.get("text") == "back"),
                    None)
        if back:
            await sc.tap_el(bk, back, "back to the list")
        else:
            await sc.tap(bk, 213, 912, "back", "back to the list (by position)")
        last["scene"] = await sc.read(is_list, "the memory list")
        await asyncio.sleep(0.3)

    async def visit(tile, frame, n, *, selected: bool = False, detail_scene: dict | None = None):
        if n < start:
            return
        x, y, w, h = tile
        if detail_scene is not None:
            p1 = detail_scene if is_prod(detail_scene) else await sc.read(is_prod, "the memory page")
        else:
            if not selected and not is_selected(frame, tile):
                before = await r.frame(MEMORY_LIST.header)
                await sc.tap(last["scene"], x + w / 2, y + h / 2, "メモリー tile", f"select memory #{n + 1}")
                await r.still(MEMORY_LIST.header, hold=0.15, timeout=2.0, moved_from=before)
            ls = await sc.read(is_list_or_detail, "the memory list or memory page")
            if is_memory_detail(ls):
                # Tapping an already-selected tile opens the memory detail page directly.
                p1 = ls if is_prod(ls) else await sc.read(is_prod, "the memory page")
            else:
                det = sc.find_el(ls, "詳細を見る")
                await sc.tap_el(ls, det, f"open memory #{n + 1}")
                p1 = await sc.read(is_prod, "the memory page")
        for _ in range(3):  # a notification banner over the header: wait it out
            if not overlay_on_top(p1):
                break
            await asyncio.sleep(2.0)
            r.tapped_at = time.time() - 0.4
            p1 = await sc.read(is_prod, "the memory page")
        page = await r.frame()
        lock_crop = page[LOCK_BOX[1]:LOCK_BOX[1] + LOCK_BOX[3], LOCK_BOX[0]:LOCK_BOX[0] + LOCK_BOX[2]]
        await r.wheel(270, 700, 10)
        await r.still((0, 515, W, 365), hold=0.25, timeout=2.0)
        r.tapped_at = time.time() - 0.4
        p2 = await sc.read(on_page, "the memory page, scrolled")
        # the tab itself (x 273–459; y 466–510, or ~18 px lower when the header carries a badge such as
        # プロデュースゼミ), not an ability line that scrolled up behind the word ステージ
        tabs = [e for e in p2.get("elements", []) if "ステ" in norm(e.get("text") or "")
                and 440 < _centre(e["box"])[1] < 545 and _centre(e["box"])[0] > 280 and _px(e["box"])[2] < 220]
        if tabs:
            await sc.tap_el(p2, min(tabs, key=lambda e: e["box"][1]), "the ステージ tab")
        else:
            await sc.tap(p2, 365, 492, "ステージ", "the ステージ tab (by position)")
        is_stage = lambda s: any(
            _centre(e["box"])[1] > 480 and "獲得" not in e["text"] and (
                ("体力" in e["text"] and _centre(e["box"])[1] < 640)
                or (_px(e["box"])[0] < 160 and ("アイテム" in e["text"] or "スキルカード" in e["text"])))
            for e in _texts(s))
        stage_ok = True
        try:
            s1 = await sc.read(is_stage, "the ステージ tab", timeout=6.0)
        except Failed:
            # some memories (a プロデュースゼミ badge on the page) have the ステージ tab greyed out: no stage data
            stage_ok = False
            s1 = s2 = {"elements": []}
            stage_frame = None
            await r.step(f"#{n + 1}: its ステージ tab does not open; stats, cards and items left empty", "warn")
        if stage_ok:
            if not sc.find_el(s1, "体力", (480, 640)):  # it kept the scroll: back to the top
                await r.wheel(270, 700, -12)
                await r.still((0, 515, W, 365), hold=0.25, timeout=2.0)
                r.tapped_at = time.time() - 0.4
                s1 = await sc.read(lambda s: bool(sc.find_el(s, "体力", (480, 640))), "the ステージ tab, top")
            await r.wheel(270, 700, 10)
            await r.still((0, 515, W, 365), hold=0.25, timeout=2.0)
            r.tapped_at = time.time() - 0.4
            s2 = await sc.read(is_stage, "the ステージ tab, scrolled")
            stage_frame = await r.frame()
        badges: dict[tuple, Any] = {}
        if stage_frame is not None:
            for c in parse_memory_stage(s2)["cards"]:
                if c["box"][1] + c["box"][3] < 875 and card_custom_badge(stage_frame, c["box"]):
                    badges[tuple(c["slot"])] = await _badge_count(r, _part(stage_frame, c["box"], CUSTOM_BOX))
        cv2.imwrite(str(raw_dir / f"{n:03d}-page.jpg"), page, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if stage_frame is not None:
            cv2.imwrite(str(raw_dir / f"{n:03d}-stage.jpg"), stage_frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        rank_crop = page[RANK_BOX[1]:RANK_BOX[1] + RANK_BOX[3], RANK_BOX[0]:RANK_BOX[0] + RANK_BOX[2]]
        if overlay_on_top(p1):
            rank_crop = rank_crop * 0  # a notification banner over the art: no rank read
        cv2.imwrite(str(crops / f"memory-{n:03d}-rank.png"), rank_crop)
        cv2.imwrite(str(crops / f"memory-{n:03d}-lock.png"), lock_crop)
        rec = memory_record(n, p1, p2, s1, s2, stage_frame, stage_ok, badges, rank_crop, lock_crop)
        out.append(rec)
        (raw_dir / f"{n:03d}.json").write_text(json.dumps({"produce": [p1, p2], "stage": [s1, s2]},
                                                           ensure_ascii=False))
        st = rec["stats"] or {}
        await r.step(f"#{n + 1} {rec['rank']} {rec['idol_name']} {st.get('vo')}/{st.get('da')}/{st.get('vi')} "
                     f"{len(rec['abilities'])} abilities, {len(rec['cards'] or [])} cards, {len(rec['items'] or [])} items "
                     f"({rec['confidence']:.2f})")
        if n % 10 == 9:
            _write(root / "memories.partial.json", {"scraped_at": _now(), "memories": out})
        # back to the list
        await back_to_list()

    count = 0
    if r.args.get("fill") == "1":
        # Read only the memories memories.json lacks: select every tile and match its art (the list header)
        # against the kept page frames of the records in order; a tile no nearby unmatched record matches is
        # read in full. Then every record takes its tile's true list position.
        previous = sorted(json.loads((root / "memories.json").read_text())["memories"], key=lambda m: m["idx"])
        raw_dir_m = root / "raw" / "memories"
        descs = []
        for m in previous:
            src = next((q for q in (raw_dir_m / f"{m['idx']:03d}-page.jpg", raw_dir_m / f"{m['idx']:03d}-stage.jpg")
                        if q.exists()), None)
            descs.append(art_desc(cv2.imread(str(src))) if src else None)
        used: dict[int, int] = {}  # record index → tile position
        found_new: list[int] = []

        async def fill_visit(tile, frame, k):
            x, y, w, h = tile
            detail_scene = None
            if not is_selected(frame, tile):
                before = await r.frame(MEMORY_LIST.header)
                await sc.tap(last["scene"], x + w / 2, y + h / 2, "メモリー tile", f"select memory #{k + 1}")
                await r.still(MEMORY_LIST.header, hold=0.25, timeout=2.0, moved_from=before)
                s_after = await sc.read(is_list_or_detail, "the memory list or memory page")
                if is_memory_detail(s_after):
                    detail_scene = s_after
                else:
                    last["scene"] = s_after
            d = art_desc(await r.frame())
            expect = k - len(found_new)
            cands = [j for j in range(max(0, expect - 5), min(len(previous), expect + 6))
                     if j not in used and descs[j] is not None]
            sims = {j: float((descs[j] * d).sum()) for j in cands}
            best = max(sims, key=lambda j: (sims[j], -abs(j - expect)), default=None)
            if best is not None and sims[best] >= 0.85:
                used[best] = k
                if detail_scene is not None:
                    await back_to_list(detail_scene)
                return
            await r.step(f"#{k + 1} matches no record (best {max(sims.values(), default=0):.2f}): reading it")
            found_new.append(k)
            await visit(tile, await r.frame(), FILL_BASE + k, selected=True, detail_scene=detail_scene)

        try:
            count = await sc.sweep(MEMORY_LIST, fill_visit)
            moves = {previous[j]["idx"]: k for j, k in used.items()}
            moves.update({FILL_BASE + k: k for k in found_new})
            unmatched = [m for j, m in enumerate(previous) if j not in used]
            merged = [{**m, "idx": moves[m["idx"]]} for m in previous if m["idx"] in moves]
            merged += [{**m, "idx": moves[m["idx"]]} for m in out]
            renumber(root, moves)
            merged.sort(key=lambda m: m["idx"])
            data = {"scraped_at": _now(), "total_shown": total,
                    "complete": total is not None and len(merged) == total and not unmatched,
                    "sort": "ステージ総合力 (the list's sort when read)", "memories": merged}
            if unmatched:
                data["unmatched"] = unmatched
            _write(root / "memories.json", data)
        finally:
            await sc.go_home()
        return (f"{count} tiles: {len(found_new)} new memories read, {len(unmatched)} records unmatched; "
                f"{len(merged)} in all (所持数 {total})")
    try:
        count = await sc.sweep(MEMORY_LIST, visit, limit)
    finally:
        data = {"scraped_at": _now(), "total_shown": total, "complete": total is not None and len(out) == total,
                "sort": "ステージ総合力 (the list's sort when read)", "memories": out}
        _write(root / ("memories.json" if not limit else "memories.partial.json"), data)
        try:
            if ring is not None and ring > 70:
                s = await sc.read(is_list, "the memory list")
                await sc.tap(s, ring, 733, "idol filter", "put the idol filter back")
                await sc.read(is_list, "the memory list")
        finally:
            await sc.go_home()
    if total is not None and not limit and count != total:
        await r.step(f"read {count} memories but the list says 所持数 {total}", "warn")
    return f"{len(out)} memories (所持数 {total}, {sc.taps} taps)"


FILL_BASE = 900  # temporary list positions of the records a fill pass reads, until they are renumbered
ART_BOX = (120, 60, 340, 190)  # x, y, w, h: the selected memory's art, the same on the list header and its page


def art_desc(frame: np.ndarray) -> np.ndarray:
    """A small normalised colour thumbnail of the memory art at the top of the list / page."""
    x, y, w, h = ART_BOX
    a = cv2.resize(frame[y:y + h, x:x + w], (34, 19), interpolation=cv2.INTER_AREA).astype(np.float32)
    a -= a.mean()
    return a / (np.linalg.norm(a) + 1e-6)


def renumber(root: Path, moves: dict[int, int]) -> None:
    """Rename every kept read and crop of the memories from old to new list positions."""
    raw, crops = root / "raw" / "memories", root / "crops"
    staged = []
    for a, b in moves.items():
        for folder, pat in ((raw, "{:03d}.json"), (raw, "{:03d}-page.jpg"), (raw, "{:03d}-stage.jpg"),
                            (crops, "memory-{:03d}-rank.png"), (crops, "memory-{:03d}-lock.png")):
            src = folder / pat.format(a)
            if src.exists():
                tmp = folder / ("renumber-" + pat.format(b))
                src.rename(tmp)
                staged.append((tmp, folder / pat.format(b)))
    for tmp, dst in staged:
        tmp.rename(dst)


async def _badge_count(r: Run, crop: np.ndarray) -> int | bool:
    """The number on a customisation badge (OCR of the crop, enlarged), or True when it cannot be read."""
    big = cv2.resize(crop, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    try:
        els = (await asyncio.to_thread(r.service.reader, big))["elements"]
    except Exception as e:  # an OCR failure must not stop the scrape
        log.warning("badge read failed: %s", e)
        return True
    digits = "".join(ch for e in els for ch in (e.get("text") or "") if ch.isdigit())
    return int(digits[:2]) if digits and 0 < int(digits[:2]) < 20 else True


def _filter_ring(frame: np.ndarray) -> int | None:
    """x of the idol-filter face (or ALL) ringed orange in the memory list's filter row, if any."""
    hsv = cv2.cvtColor(frame[700:766], cv2.COLOR_BGR2HSV)
    orange = (hsv[..., 0] >= 8) & (hsv[..., 0] <= 20) & (hsv[..., 1] > 150) & (hsv[..., 2] > 200)
    prof = orange.mean(axis=0)
    best = None
    for cx in range(30, 520, 2):
        v = prof[max(0, cx - 30):cx + 30].mean()
        if v > 0.04 and (best is None or v > best[1]):
            best = (cx, v)
    return best[0] if best else None


async def scrape_all(r: Run) -> str:
    a = await scrape_supports(r)
    b = await scrape_memories(r)
    return f"{a}; {b}"


def procedures(make, param):
    limit = param("limit", "Stop after this many (0 = all)", "0")
    return [make("inventory-supports", "Scrape owned support cards", scrape_supports, (limit,)),
            make("inventory-memories", "Scrape owned memories", scrape_memories,
                 (limit, param("start", "Resume at this list position (0 = from the top)", "0"),
                  param("fill", "Only read memories missing from memories.json, renumber all (1)", "0", ("0", "1")))),
            make("inventory", "Scrape support cards and memories", scrape_all, (limit,
                 param("start", "Memories: resume at this list position (0 = from the top)", "0")))]
