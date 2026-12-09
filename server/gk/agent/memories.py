"""アイドルへの道 memory catalogue: read every memory an idol has off the stage setup's memory picker.

docs/research/memory-catalogue.md is the contract: the file format the offline set ranker reads, and what the
picker shows. The procedure `road-memories` opens the idol's current stage setup, empties it (リセット), opens
the picker and:

1. maps the list (すべて開く, top to bottom, no taps): each group header (P idol title, plan, the P idol's own
   card and item) and each memory tile (ステージ総合力, a crop of its art), in content coordinates;
2. taps every tile in the Main slot and reads the preview (the set with that memory alone as Main): Vo/Da/Vi and
   their %, 体力, the stage's 固定 P items, the memory's P items and its 6 cards (named by the P図鑑 catalogue,
   restricted to cards of the memory's plan type, the + read off the icon);
3. per plan: commits the plan's strongest memory as Main and taps every other memory of the plan in the Sub 1
   slot (the picker lists only the Main's plan there), reading the deltas, the set's %, and which of the Sub's
   cards are marked 重複 or 制限; the reference itself is read as a Sub under the plan's second memory;
4. forms the setup again as form_deck does (top by power) and writes $GK_DATA/road/memories/<idol>.json and the
   tile crops under road/memories/<idol>/.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

import cv2
import numpy as np

from gk.agent import catalogue as cat_mod
from gk.agent import road
from gk.agent.scene import View, norm
from gk.exam import customs

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.memories")

# ── the picker's layout, in 540x960 frame pixels ──
COLS = (103, 271, 439)  # tile centres
TILE_W, TILE_H = 160, 92
BAR_TO_TOP = 82  # a tile's power bar (the Vo/Da/Vi strip) sits this far below its top
ROW_PITCH = 100
BAND = (432, 695)  # the list's clear band: above it the 審査基準 bar, below it the pills (すべて開く, 検索, sort)
WHEEL_AT = (270, 560)
NOTCH = 40  # px a wheel notch scrolls the list
STEP = 4  # notches per scroll: 160 px, less than the band minus a tile, so every tile shows whole once
PREVIEW = (20, 24, 500, 320)  # the upper panel (title, stats, items, cards): its change means the tap landed
STAT_Y = {"vo": 57, "da": 101, "vi": 146}  # row centres of Vo / Da / Vi
HP_Y = 190
FIXED = [(49 + 53 * k, 163) for k in range(4)]  # the stage's 固定 P items
ITEMS = [(50 + 53 * k, 221) for k in range(4)]  # the set's other P items
CARDS = [(53 + 68 * k, 300) for k in range(6)]  # the Main's 6 cards
SUB_CARDS = [(148 + 68 * k, 358) for k in range(6)]  # one Sub's cards (cut off at the foot by the 審査基準 bar)
ITEM_SIZE, CARD_SIZE = 46, 63
PLAN_TYPE = {"好調": "センス", "集中": "センス", "好印象": "ロジック", "やる気": "ロジック", "全力": "アノマリー",
             "強気": "アノマリー", "温存": "アノマリー"}


# ───────────────────────────── pure reads (tested offline) ─────────────────────────────

def find_bars(frame: np.ndarray, y0: int = 425, y1: int = 800) -> list[tuple[int, float]]:
    """Memory tiles in the picker list by their power bar: a 3–6 px strip of saturated pink/blue/orange across
    the tile, with darker rows right above and below (a dimmed 編成中 tile keeps the pattern at lower
    contrast). Returns (column centre, bar centre y)."""
    hsv = cv2.cvtColor(frame[y0:y1], cv2.COLOR_BGR2HSV)
    out = []
    for cx in COLS:
        seg = hsv[:, cx - 66:cx + 66]
        sat = ((seg[:, :, 1] > 90) & (seg[:, :, 2] > 100)).mean(axis=1) > 0.8
        val = np.median(seg[:, :, 2], axis=1)
        i, n = 0, len(sat)
        while i < n:
            if not sat[i]:
                i += 1
                continue
            j = i
            while j < n and sat[j]:
                j += 1
            if 2 <= j - i <= 7 and i >= 2 and j + 1 < n:
                v = val[i:j].mean()
                if min(val[i - 1], val[i - 2]) < 0.7 * v and min(val[j], val[j + 1]) < 0.7 * v:
                    out.append((cx, y0 + (i + j - 1) / 2))
            i = j
    return sorted(out, key=lambda t: (t[1], t[0]))


def tile_box(cx: int, bar: float) -> tuple[int, int, int, int]:
    """A tile's (x, y, w, h) from its column and power bar."""
    top = round(bar - BAR_TO_TOP)
    return cx - TILE_W // 2, top, TILE_W, TILE_H


def list_shift(before: np.ndarray, after: np.ndarray, most: int, band: tuple[int, int] = BAND) -> tuple[int, float]:
    """How far the list moved up between two frames (0..most px) and the mean abs difference at that shift."""
    a = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY)[band[0]:band[1], 15:525].astype(np.int16)
    b = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)[band[0]:band[1], 15:525].astype(np.int16)
    h = a.shape[0]
    best = (0, 1e9)
    for d in range(min(most, h - 40) + 1):
        diff = float(np.abs(b[:h - d] - a[d:]).mean())
        if diff < best[1]:
            best = (d, diff)
    return best


def pill_span(frame: np.ndarray, yc: int) -> tuple[int, int] | None:
    """The % pill's x range on a stat row: the longest run of pale tinted columns."""
    hsv = cv2.cvtColor(frame[yc - 10:yc + 11, 300:530], cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 1] > 25) & (hsv[:, :, 2] > 200)).mean(axis=0) > 0.5
    best, i = (0, 0, 0), 0
    while i < len(m):
        if m[i]:
            j = i
            while j < len(m) and m[j]:
                j += 1
            best = max(best, (j - i, i, j))
            i = j
        i += 1
    return (300 + best[1], 300 + best[2]) if best[0] >= 40 else None


SIGNS = str.maketrans({"一": "-", "ー": "-", "−": "-", "–": "-", "—": "-", "＋": "+", "十": "+"})


def parse_stat(text: str) -> tuple[int | None, int | None]:
    """「△1262-152」 → (1262, -152); 「985+40」 → (985, 40); 「793」 → (793, None). The 審査 mark (○△) is dropped."""
    t = re.sub(r"[^\d+\-]", "", norm(text).translate(SIGNS))
    m = re.match(r"-?(\d{1,6})(?:([+-])(\d{1,6}))?", t.lstrip("+-") if t[:1] in "+-" and len(t) > 1 else t)
    if not m:
        return None, None
    value = int(m.group(1))
    delta = int(m.group(3)) * (1 if m.group(2) == "+" else -1) if m.group(3) else None
    return value, delta


def parse_pct(text: str) -> int | None:
    m = re.search(r"(\d{1,6})", norm(text))
    return int(m.group(1)) if m else None


def has_plus(img: np.ndarray) -> float:
    """How much of a memory card icon's right edge (mid height) is the red-orange + of an upgraded card."""
    h, w = img.shape[:2]
    reg = cv2.cvtColor(img[int(.3 * h):int(.7 * h), int(.75 * w):w], cv2.COLOR_BGR2HSV)
    m = ((reg[:, :, 0] <= 12) | (reg[:, :, 0] >= 170)) & (reg[:, :, 1] > 150) & (reg[:, :, 2] > 180)
    return float(m.mean())


def empty_slot(img: np.ndarray) -> bool:
    """An unfilled icon slot: flat light grey."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(g.std()) < 10


def bracketed(frame: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """The orange selection bracket around a tile (its top-left and bottom-right corners)."""
    x, y, w, h = box
    hits = 0
    for cx, cy in ((x, y), (x + w, y + h)):
        reg = frame[max(0, cy - 10):cy + 10, max(0, cx - 10):cx + 10]
        if reg.size == 0:
            continue
        hsv = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
        hits += float(((hsv[:, :, 0] >= 5) & (hsv[:, :, 0] <= 25) & (hsv[:, :, 1] > 150) & (hsv[:, :, 2] > 200)).mean()) > 0.08
    return hits == 2


def find_headers(frame: np.ndarray, y0: int = BAND[0], y1: int = BAND[1]) -> list[float]:
    """Group headers by their ∨/∧ pill (x 465–515): a 20–34 px run of rows that are flat mid grey at x 475 and
    x 505 alike, on the dark list background at x 525. Returns each pill's centre y (the idol name line's)."""
    g = frame[y0:y1].astype(np.int16)
    a, b, bg = g[:, 475], g[:, 505], g[:, 525]
    flat = lambda p: (np.abs(p - p.mean(axis=1, keepdims=True)).max(axis=1) < 6) & (p.mean(axis=1) > 110) & (p.mean(axis=1) < 150)
    m = flat(a) & flat(b) & (np.abs(a - b).max(axis=1) < 6) & (bg.mean(axis=1) < 80)
    out, i = [], 0
    while i < len(m):
        if not m[i]:
            i += 1
            continue
        j = i
        while j < len(m) and (m[j] or (j + 1 < len(m) and m[j + 1])):  # the ∨ glyph's white rows break the run
            j += 1
        if 18 <= j - i <= 36:
            out.append(y0 + (i + j) / 2)
        i = j
    return out


def header_regions(y: float) -> dict[str, tuple]:
    """OCR regions of one header: the P idol title (above the idol name) and the plan word (under its icon)."""
    k = int(y)
    return {f"t{k}": (205, k - 34, 200, 22, 2), f"pl{k}": (395, k - 4, 75, 30, 2)}


def read_header(got: dict[str, list[dict]], y: float) -> dict:
    k = int(y)
    title = norm("".join(e["text"] for e in got.get(f"t{k}", []))) or None
    plan_text = norm("".join(e["text"] for e in got.get(f"pl{k}", [])))
    plan = max((p for p in PLAN_TYPE if p in plan_text), key=len, default=None)
    return {"y": y, "title": title, "plan": plan}


def canonical(title: str | None, names: list[str]) -> str | None:
    """The known group name an OCR'd title is (学圆生活 → 学園生活), at ratio ≥ 0.5."""
    if not title or not names:
        return title
    best = max(names, key=lambda n: SequenceMatcher(None, norm(title), norm(n)).ratio())
    return best if SequenceMatcher(None, norm(title), norm(best)).ratio() >= 0.5 else title


def assign_keys(headers: list[dict], tiles: list[dict], names: list[str] | None = None) -> list[dict]:
    """Each tile (content `top`, `cx`) goes to the nearest header above it; its index is its place in that group,
    row by row, left to right. Sets `group`, `plan`, `index`, `key` on each tile; returns them in list order.
    `names`: the known group names, which the OCR'd titles are mapped onto."""
    hs = sorted(headers, key=lambda h: h["y"])
    for h in hs:
        h["title"] = canonical(h["title"], names or [])
    count: dict[str, int] = {}
    out = []
    for t in sorted(tiles, key=lambda t: (round(t["top"] / 20), t["cx"])):
        above = [h for h in hs if h["y"] < t["top"]]
        if not above:
            continue
        h = above[-1]
        g = h["title"] or f"?{int(h['y'])}"
        t.update(group=g, plan=h["plan"], index=count.get(g, 0), key=f"{g}#{count.get(g, 0)}")
        count[g] = count.get(g, 0) + 1
        out.append(t)
    return out


def fix_powers(tiles: list[dict]) -> list[str]:
    """A group lists its memories by ステージ総合力, descending. A power above the one before it is a misread,
    mostly a stray digit in front (5604 read as 15604): drop that digit when the rest fits, else forget the
    value. Returns what was changed."""
    notes = []
    for a, b in itertools.pairwise(tiles):
        if a["group"] != b["group"] or not a["power"] or not b["power"] or b["power"] <= a["power"]:
            continue
        cut = int(str(b["power"])[1:] or 0)
        extra = len(str(b["power"])) > len(str(a["power"]))  # one digit too many: drop the stray one
        fixed = cut if extra and 0 < cut <= a["power"] else None
        notes.append(f"{b['key']}: power {b['power']} above {a['key']}'s {a['power']}, read as {fixed}")
        b["power"] = fixed
    return notes


def merge(seen: list[dict], new: list[dict], tol: float = 14) -> list[dict]:
    """Items (content `y` or `top`, `cx`) of `new` not already in `seen` at the same place."""
    def pos(d):
        return d.get("top", d.get("y")), d.get("cx", 0)
    return [n for n in new if not any(abs(pos(n)[0] - pos(s)[0]) < tol and pos(n)[1] == pos(s)[1] for s in seen)]


def mark_regions(prefix: str, xs: list[int], y: int) -> dict[str, tuple]:
    """One OCR region per card for its 重複 / 制限 label (a dark tag on the card's upper part). Each card gets its
    own region: read as one strip the labels run together (「重複重複重複」) and lose their places."""
    return {f"{prefix}{k}": (x - 22, y, 52, 24, 2) for k, x in enumerate(xs)}


def parse_marks(got: dict[str, list[dict]], prefix: str) -> dict[int, str]:
    """{card index: 重複 | 制限} from mark_regions' reads (OCR: 「贴制限」, 「重複」)."""
    out = {}
    for name, els in got.items():
        if not name.startswith(prefix) or not name[len(prefix):].isdigit():
            continue
        t = "".join(norm(e["text"]) for e in els)
        if "重" in t or "複" in t:
            out[int(name[len(prefix):])] = "重複"
        elif "制" in t or "限" in t:
            out[int(name[len(prefix):])] = "制限"
    return out


# ───────────────────────────── catalogue matching ─────────────────────────────

_CAT: cat_mod.Catalogue | None = None


def catalogue() -> cat_mod.Catalogue:
    global _CAT
    if _CAT is None:
        _CAT = cat_mod.Catalogue()
    _CAT.refresh()
    return _CAT


def match_icon(cat: cat_mod.Catalogue, tile: np.ndarray, kind: str, plan_type: str | None, upgraded: bool | None,
               visible: float = 1.0) -> dict | None:
    """The catalogue entry of `kind` a tile shows, among those of the plan type (and フリー / untyped) and, when
    `upgraded` is known, of that upgrade state. {name, id, upgraded, score, runner_up}."""
    if not cat.entries:
        return None
    with cat.lock:
        cells, mask = cat_mod.masks(False, visible)
        sims = cat_mod._unit(cat.small[:, cells]) @ cat_mod._unit(cat_mod.small(tile)[cells])
        types = None if not plan_type else {plan_type, "フリー", ""}
        ok = [i for i in np.argsort(-sims) if cat.entries[i]["kind"] == kind
              and (types is None or TYPES.get((kind, cat.entries[i]["id"]), "") in types)
              and (upgraded is None or cat.entries[i]["upgraded"] == upgraded)][:cat_mod.SHORTLIST]
        q = cat_mod.fine(tile)
        scored = sorted(((cat_mod.fine_score(q, cat.fine[i], mask), int(i)) for i in ok), reverse=True)
    if not scored:
        return None
    score, i = scored[0]
    e = cat.entries[i]
    return {"name": e["name"], "id": e["id"], "upgraded": e["upgraded"], "score": round(score, 3),
            "runner_up": [cat.entries[scored[1][1]]["name"], round(scored[1][0], 3)] if len(scored) > 1 else None}


TYPES: dict[tuple[str, int], str] = {}  # (kind, id) → plan type, from zukan.json


def load_types(path) -> None:
    TYPES.clear()
    for kind, items in json.loads(path.read_text())["kinds"].items():
        for e in items:
            TYPES[(kind, e["id"])] = e.get("type") or ""


def crop(frame: np.ndarray, at: tuple[int, int], size: int) -> np.ndarray:
    x, y = at
    h = size // 2
    return frame[y - h:y - h + size, x - h:x - h + size]


FIXED_LEAST = 0.65  # the stage's 固定 items are often not in P図鑑 (road-only items): a weaker match is no name


def read_icons(cat, frame: np.ndarray, plan_type: str | None, cards: bool = True) -> dict:
    """The preview's 固定 items, other items and (with `cards`) the Main's cards."""
    def items(slots, least=0.0):
        out = []
        for at in slots:
            t = crop(frame, at, ITEM_SIZE)
            if empty_slot(t):
                continue
            up = cat_mod.plus_badge(t) > 0.04
            m = match_icon(cat, t, "item", None, up)
            ok = m and m["score"] >= least
            out.append({"name": m["name"] if ok else None, "upgraded": up, "id": m["id"] if ok else None,
                        "score": m["score"] if m else None})
        return out
    out = {"fixed": items(FIXED, FIXED_LEAST), "items": items(ITEMS), "cards": []}
    for at in CARDS if cards else ():
        t = crop(frame, at, CARD_SIZE)
        if empty_slot(t):
            continue
        up = has_plus(t) > 0.03
        m = match_icon(cat, t, "card", plan_type, up)
        out["cards"].append({"name": m["name"] if m else None, "upgraded": up, "id": m["id"] if m else None,
                             "score": m["score"] if m else None, "restricted": False,
                             "runner_up": m["runner_up"] if m else None})
    return out


# ───────────────────────────── driving the picker ─────────────────────────────

async def open_setup(r: Run, idol: str) -> tuple[View, int | None]:
    """The idol's current stage setup (as road-clear opens it), with the picker closed."""
    from gk.agent.actions import Failed

    v = await r.scene()
    for _ in range(2):  # the picker over a setup (Sub slot, then Main): « backs out without committing more
        if road.main_only(v):
            v = await road.close_main_only(r, v)
        if not road.on_picker(v):
            break
        await r.poke(*road.BACK_AT)
        await asyncio.sleep(1.5)
        v = await r.scene()
    if not (road.on_setup(v) and road.shows_idol(v, idol)) and not (road.on_setup(v) and v.find("メインメモリーのおすすめ効果")):
        v = await road.open_idol(r, idol)
        if road.in_battle(v):
            v = await road.retire_battle(r)
        if road.on_map(v):
            await asyncio.sleep(1.0)
            await r.tap(v.find("挑戦する", ("button",)), f"{idol}: the current stage")
            for _ in range(3):
                v = await r.scene(lambda v: road.on_setup(v) or bool(v.find("SKIP")), "the setup", timeout=20)
                if road.on_setup(v):
                    break
                await r.tap(v.find("SKIP"), "skip the story")
                v = await r.scene(timeout=15)
                if b := v.find("決定", ("button",)):
                    await r.tap(b, "confirm skipping")
    if not road.on_setup(v):
        raise Failed(f"expected {idol}'s stage setup, saw {v.name}")
    return v, await road.setup_stage(r)


async def reset_setup(r: Run) -> None:
    """リセット → 「リセット確認」 決定: every slot empty."""
    from gk.agent.actions import Failed

    v = await r.scene(road.on_setup, "the stage setup")
    if v.find("メインメモリーのおすすめ効果"):
        return
    b = v.find("リセット", ("button",)) or v.find("リセット")
    await (r.tap(b, "empty the memories") if b else r.poke(62, 818))
    for _ in range(10):
        await asyncio.sleep(0.8)
        v = await r.scene(timeout=10)
        if road.on_setup(v) and v.find("メインメモリーのおすすめ効果"):
            return
        if v.find("リセット確認") and (d := v.find("決定", ("button",))):
            await r.tap(d, "confirm the reset")
    raise Failed("the setup did not empty")


async def open_picker(r: Run) -> View:
    """The picker on the first empty slot (the setup's 編成 hint, or the Main slot's + / Sub slot's +)."""
    v = await r.scene(road.on_setup, "the stage setup")
    if v.find("メインメモリーのおすすめ効果"):
        await r.poke(270, 655)  # 編成, in the middle of the empty slots
    else:
        await r.poke(271, 606)  # Sub 1's slot
    return await r.scene(road.on_picker, "the memory picker", timeout=15)


async def settle_list(r: Run, before: np.ndarray, timeout: float = 3.0) -> np.ndarray:
    """The frame once the list has stopped moving."""
    prev, end = before, time.time() + timeout
    await asyncio.sleep(0.25)
    while time.time() < end:
        cur = await r.frame()
        a = cv2.cvtColor(prev[BAND[0]:BAND[1]], cv2.COLOR_BGR2GRAY).astype(np.int16)
        b = cv2.cvtColor(cur[BAND[0]:BAND[1]], cv2.COLOR_BGR2GRAY).astype(np.int16)
        if np.abs(a - b).mean() < 0.6:
            return cur
        prev = cur
        await asyncio.sleep(0.15)
    return await r.frame()


async def scroll_top(r: Run) -> np.ndarray:
    f = await r.frame()
    for _ in range(6):
        await r.wheel(*WHEEL_AT, -40)
        g = await settle_list(r, f)
        if list_shift(g, f, 0)[1] < 1.0:  # did not move
            return g
        f = g
    return f


async def open_all(r: Run) -> None:
    v = await r.scene(road.on_picker, "the picker")
    if b := v.find("すべて開く"):
        await r.tap(b, "open every group")
        await asyncio.sleep(1.0)


async def walk(r: Run, on_screen: Callable[[np.ndarray, float], Awaitable[bool]], most: int = 80) -> None:
    """From the list's top to its foot, STEP notches at a time: on_screen(frame, scroll) at each stop, where
    content y = screen y + scroll. Stops at the foot, or when on_screen returns True."""
    from gk.agent.actions import Failed

    f = await scroll_top(r)
    s = 0.0
    for _ in range(most):
        if await on_screen(f, s):
            return
        before = await r.frame()
        await r.wheel(*WHEEL_AT, STEP)
        f = await settle_list(r, before)
        d, diff = list_shift(before, f, STEP * NOTCH + 10)
        if diff > 12:
            raise Failed(f"lost the list position (diff {diff:.1f})")
        if d == 0:
            return
        s += d
    raise Failed("the picker list never ended")


async def map_list(r: Run, idol: str, thumbs: bool, stop_after: int = 0,
                   until: Callable[[list[dict], list[dict]], bool] | None = None,
                   ) -> tuple[list[dict], list[dict], dict[str, np.ndarray]]:
    """Every group header and memory tile (or the first `stop_after`), without tapping. Tiles: {cx, top (content),
    power, crop key}. `until(headers, tiles)`: stop at the first screen where it holds (the walk goes top down,
    so what is mapped by then is what a whole walk maps above that point)."""
    headers: list[dict] = []
    tiles: list[dict] = []
    crops: dict[str, np.ndarray] = {}

    async def on_screen(f: np.ndarray, s: float) -> bool:
        regions: dict[str, tuple] = {}
        ys = [y for y in find_headers(f) if BAND[0] + 36 < y < BAND[1] - 28]
        for y in ys:
            regions.update(header_regions(y))
        found = [(cx, b) for cx, b in find_bars(f) if BAND[0] <= b - BAR_TO_TOP and b + 10 <= BAND[1]]
        for cx, b in found:
            x, y, w, h = tile_box(cx, b)
            regions[f"p{cx}_{int(b)}"] = (x + 82, y + 52, 74, 28, 3)  # tight: wider took in art as digits
            regions[f"q{cx}_{int(b)}"] = (x + 82, y + 52, 74, 28, 3, True)
        got = await road.ocr_regions(r, f, regions) if regions else {}
        hs = [read_header(got, y) for y in ys]
        for h in hs:
            h["y"] += s
        for h in merge(headers, hs):
            y = int(h["y"] - s)
            h["card_img"] = f[y - 13 - 17:y - 13 + 17, 110 - 17:110 + 17].copy()
            h["item_img"] = f[y - 13 - 17:y - 13 + 17, 150 - 17:150 + 17].copy()
            headers.append(h)
        for cx, b in found:
            x, y, w, h = tile_box(cx, b)
            t = {"cx": cx, "top": y + s}
            if not merge(tiles, [t]):
                continue
            t["power"] = None
            for pre in "pq":
                txt = "".join(norm(e["text"]) for e in got[f"{pre}{cx}_{int(b)}"]).replace(",", "")
                if m := re.fullmatch(r"\D*(\d{3,6})\D*", txt):
                    t["power"] = int(m.group(1))
                    break
            t["dimmed"] = float(np.median(f[y + 5:y + 40, x + 10:x + w - 10])) < 60
            ckey = f"{cx}_{int(t['top'])}"
            t["crop"] = ckey
            if thumbs:
                crops[ckey] = f[y:y + h, x:x + w].copy()
            tiles.append(t)
        return (bool(stop_after) and len(tiles) >= stop_after) or (until is not None and until(headers, tiles))

    await walk(r, on_screen)
    return headers, tiles, crops


async def visit_tiles(r: Run, tiles: list[dict], want: Callable[[dict], bool],
                      read: Callable[[dict, np.ndarray], Awaitable[None]]) -> None:
    """Tap each wanted tile (by content position) as the list goes by, and `read(tile, frame)` once the preview
    has changed to it."""
    todo = [t for t in tiles if want(t)]

    async def on_screen(f: np.ndarray, s: float) -> bool:
        for t in [t for t in todo if not t.get("_done")]:
            top = t["top"] - s
            if not (BAND[0] <= top and top + TILE_H <= BAND[1]):
                continue
            # the bar must be where the map put it: the content coordinates still hold
            bars = [b for cx, b in find_bars(f) if cx == t["cx"] and abs(b - BAR_TO_TOP - top) < 8]
            if not bars:
                await r.step(f"{t['key']}: no tile at its place (y {top:.0f}); skipped", "warn")
                t["_done"] = True
                continue
            box = tile_box(t["cx"], bars[0])
            pre = await r.frame()
            sig0 = pre[PREVIEW[1]:PREVIEW[1] + PREVIEW[3], PREVIEW[0]:PREVIEW[0] + PREVIEW[2]]
            await r.poke(t["cx"], box[1] + 30)
            changed, end = False, time.time() + 3.0
            await asyncio.sleep(0.2)
            last = None
            while time.time() < end:
                cur = await r.frame()
                sig = cur[PREVIEW[1]:PREVIEW[1] + PREVIEW[3], PREVIEW[0]:PREVIEW[0] + PREVIEW[2]]
                if not changed and np.abs(sig.astype(np.int16) - sig0.astype(np.int16)).mean() > 1.0:
                    changed = True
                if changed and last is not None and np.abs(sig.astype(np.int16) - last.astype(np.int16)).mean() < 0.3:
                    break
                last = sig
                await asyncio.sleep(0.12)
            cur = await r.frame()
            t["_done"] = True
            t["_selected"] = bracketed(cur, box)
            t["_changed"] = changed
            if not t["_selected"]:
                await r.step(f"{t['key']}: the tap did not select it", "warn")
                continue
            await read(t, cur)
        return all(t.get("_done") for t in todo)

    await walk(r, on_screen)
    for t in todo:
        t.pop("_done", None)


async def read_stats(r: Run, f: np.ndarray, extra: dict | None = None) -> tuple[dict, dict]:
    """The preview's title, Vo/Da/Vi (value, delta, %) and 体力 (value, delta); `extra` regions read alongside."""
    regions = {"title": (88, 25, 215, 24, 2)}  # wider takes in the ボ of ボーカル (read as 才)
    spans = {}
    for k, yc in STAT_Y.items():
        sp = pill_span(f, yc)
        spans[k] = sp
        right = sp[0] - 2 if sp else 520
        regions[k] = (318, yc - 14, right - 318, 28)
        if sp:
            regions[k + "_pct"] = (sp[0] + 2, yc - 11, sp[1] - sp[0] - 4, 22, 2)
    regions["hp"] = (318, HP_Y - 14, 160, 28)
    regions.update(extra or {})
    got = await road.ocr_regions(r, f, regions)
    text = {k: "".join(e["text"] for e in v) for k, v in got.items()}
    out: dict = {"title": norm(text["title"]) or None}
    for k in STAT_Y:
        out[k], out[k + "_delta"] = parse_stat(text[k])
        out[k + "_pct"] = parse_pct(text.get(k + "_pct", ""))
    out["stamina"], out["stamina_delta"] = parse_stat(text["hp"])
    return out, got


async def select(r: Run, tiles: list[dict], key: str,
                 on_read: Callable[[dict, np.ndarray], Awaitable[None]] | None = None) -> None:
    """Tap the tile `key` so the preview shows it (`on_read(tile, frame)` then), without committing."""
    from gk.agent.actions import Failed

    if not any(t["key"] == key for t in tiles):
        raise Failed(f"{key} is not in the picker")
    got = []

    async def read(t, f):
        got.append(t)
        if on_read:
            await on_read(t, f)
    await visit_tiles(r, tiles, lambda t: t["key"] == key, read)
    if not got:
        raise Failed(f"could not select {key}")


async def commit(r: Run, tiles: list[dict], key: str, slot_word: str,
                 on_read: Callable[[dict, np.ndarray], Awaitable[None]] | None = None) -> None:
    """Select the tile `key` (`on_read(tile, frame)` with the preview of it) and press メイン決定 / サブN決定."""
    from gk.agent.actions import Failed

    await select(r, tiles, key, on_read)
    v = await r.scene(road.on_picker, "the picker")
    b = v.find(slot_word, ("button",)) or v.find("決定", ("button",)) or v.find("決定")
    if not b:
        raise Failed(f"no {slot_word} to commit {key}")
    await r.tap(b, f"{slot_word}: {key}")
    await asyncio.sleep(1.2)


async def form_top(r: Run, idol: str, names: list[str]) -> int | None:
    """Form the setup as form_deck does: the list's first memory as Main (the strongest group's strongest), then
    the next ones of the Sub list into Sub 1, 2, … until the picker closes. Returns the Sub slots filled, or None
    when the Main's plan has no other memory (the main-only notice: OK closes the picker with the Main alone)."""
    from gk.agent.actions import Failed

    await open_picker(r)
    await open_all(r)
    h, t, _ = await map_list(r, idol, thumbs=False, stop_after=6)
    t = assign_keys(h, t, names)
    await commit(r, t, t[0]["key"], "メイン決定")
    done = [t[0]["key"]]
    for _ in range(6):
        v = await r.scene()
        if road.main_only(v):
            await road.close_main_only(r, v)
            await r.step(f"formed: {done[0]} (Main only)")
            return None
        if road.on_setup(v) and not road.on_picker(v):
            await r.step(f"formed: {', '.join(done)}")
            return len(done) - 1
        await open_all(r)
        h, t, _ = await map_list(r, idol, thumbs=False, stop_after=len(done) + 3)
        nxt = next((x for x in assign_keys(h, t, names) if x["key"] not in done), None)
        if not nxt:
            raise Failed("no memory left for the next Sub slot")
        await commit(r, t, nxt["key"], "決定")
        done.append(nxt["key"])
    raise Failed("the picker did not close after the Subs")


async def back_to_setup(r: Run) -> View:
    for _ in range(6):  # « steps back a slot at a time (Sub 3 → … → Main → the setup), keeping what was committed
        v = await r.scene()
        if road.main_only(v):  # the Main is set and no Sub can be: OK is the way out
            v = await road.close_main_only(r, v)
        if road.on_setup(v) and not road.on_picker(v):
            return v
        await r.poke(*road.BACK_AT)
        await asyncio.sleep(1.5)
    return await r.scene(road.on_setup, "the setup", timeout=15)


# ───────────────────────────── the procedure ─────────────────────────────

async def road_memories(r: Run) -> str:
    return await scrape(r, r.args["idol"], str(r.args.get("subs", "1")) != "0")


async def scrape(r: Run, idol: str, subs: bool = True) -> str:
    """The catalogue of `idol`'s memories (road-memories); leaves the setup formed top by power."""
    root = r.service.cfg.data / "road" / "memories"
    thumbs_dir = root / idol
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    load_types(r.service.cfg.data / "zukan" / "zukan.json")
    cat = await asyncio.to_thread(catalogue)
    t0 = time.time()

    _v, stage = await open_setup(r, idol)
    await r.step(f"{idol}: stage {stage} setup")
    await reset_setup(r)
    await open_picker(r)
    await open_all(r)

    # 1. the map
    headers, tiles, crops = await map_list(r, idol, thumbs=True)
    tiles = assign_keys(headers, tiles)
    groups = []
    for h in sorted(headers, key=lambda h: h["y"]):
        ptype = PLAN_TYPE.get(h["plan"] or "")
        cm = match_icon(cat, h["card_img"], "card", ptype, has_plus(h["card_img"]) > 0.03)
        im = match_icon(cat, h["item_img"], "item", None, cat_mod.plus_badge(h["item_img"]) > 0.04)
        groups.append({"p_idol": h["title"], "plan": h["plan"], "card": cm and cm["name"], "item": im and im["name"],
                       "card_score": cm and cm["score"], "item_score": im and im["score"]})
    await r.step(f"{idol}: {len(groups)} groups, {len(tiles)} memories: "
                 + ", ".join(f"{g['p_idol']} ({g['plan']}) {sum(t['group'] == g['p_idol'] for t in tiles)}" for g in groups))
    for note in fix_powers(tiles):
        await r.step(note, "warn")
    mem: dict[str, dict] = {}
    for t in tiles:
        mem[t["key"]] = {"key": t["key"], "group": t["group"], "plan": t["plan"], "rank": None,
                         "power": t["power"], "thumb": None, "cards": None, "items": None, "as_main": None,
                         "as_sub": None}

    # 2. each memory as the Main alone
    times = []

    async def read_main(t: dict, f: np.ndarray) -> None:
        started = time.time()
        stats, got = await read_stats(r, f, mark_regions("m", [x for x, _ in CARDS], 268))
        icons = await asyncio.to_thread(read_icons, cat, f, PLAN_TYPE.get(t["plan"] or ""))
        for k, w in parse_marks(got, "m").items():
            if k < len(icons["cards"]) and w == "制限":
                icons["cards"][k]["restricted"] = True
        m = mem[t["key"]]
        m["_title"] = stats["title"]
        m["_preview"] = f[:400].copy()
        m["cards"] = icons["cards"]
        m["items"] = icons["items"]
        m["as_main"] = {k: stats[k] for k in ("vo", "da", "vi", "vo_pct", "da_pct", "vi_pct", "stamina")}
        m["as_main"]["fixed_items"] = [i["name"] for i in icons["fixed"]]
        times.append(time.time() - started)
        weak = [c["name"] for c in icons["cards"] if c["score"] is not None and c["score"] < 0.5]
        await r.step(f"{t['key']} {t['power']}: {stats['vo']}/{stats['da']}/{stats['vi']} "
                     f"({stats['vo_pct']}/{stats['da_pct']}/{stats['vi_pct']}%) 体力 {stats['stamina']}; "
                     + ", ".join(f"{c['name']}{'(制限)' if c['restricted'] else ''}" for c in icons["cards"])
                     + (f"; weak: {', '.join(weak)}" if weak else ""))

    t_main = time.time()
    await visit_tiles(r, tiles, lambda t: True, read_main)
    t_main = time.time() - t_main
    await r.step(f"as Main: {sum(m['as_main'] is not None for m in mem.values())}/{len(mem)} read in {t_main:.0f} s")

    # the group names: the preview's title (larger type) read over the group's memories, by majority
    canon = {}
    for g in groups:
        reads = [m.pop("_title", None) for m in mem.values() if m["group"] == g["p_idol"]]
        reads = [x for x in reads if x]
        canon[g["p_idol"]] = max(set(reads), key=reads.count) if reads else g["p_idol"]
        g["p_idol"] = canon[g["p_idol"]]
    names = [g["p_idol"] for g in groups]
    renamed = {}
    for t in tiles:
        m = mem[t["key"]]
        t["group"] = canon.get(t["group"], t["group"])
        t["key"] = f"{t['group']}#{t['index']}"
        m.update(key=t["key"], group=t["group"], thumb=f"memories/{idol}/{t['key']}.png")
        if t["crop"] in crops:
            cv2.imwrite(str(root.parent / m["thumb"]), crops[t["crop"]])
        if (pv := m.pop("_preview", None)) is not None:  # the panel as read, to re-read offline
            (thumbs_dir / "preview").mkdir(exist_ok=True)
            cv2.imwrite(str(thumbs_dir / "preview" / f"{t['key']}.png"), pv)
        renamed[t["key"]] = m
    mem = renamed

    # 3. per plan: each memory as Sub 1 under the plan's strongest
    plans = []
    for t in tiles:
        if t["plan"] and t["plan"] not in plans:
            plans.append(t["plan"])
    answers: dict = {}
    if subs:
        for plan in plans:
            own = [t for t in tiles if t["plan"] == plan]  # list order: groups by their best, then by power
            if len(own) < 2:
                continue
            for ref, targets in ((own[0], [t["key"] for t in own[1:]]), (own[1], [own[0]["key"]])):
                await back_to_setup(r)
                await reset_setup(r)
                await open_picker(r)
                await open_all(r)
                await commit(r, tiles, ref["key"], "メイン決定")
                v = await r.scene(lambda v: road.on_picker(v) or road.main_only(v), "the Sub 1 slot")
                if road.main_only(v):  # no Sub for this plan's Mains on this stage
                    await road.close_main_only(r, v)
                    answers.setdefault("sub_groups", {})[plan] = []
                    await r.step(f"{plan}: {ref['key']} as Main forms the Main only; no Subs for the plan", "warn")
                    break
                await open_all(r)
                h2, t2, _ = await map_list(r, idol, thumbs=False)
                t2 = assign_keys(h2, t2, names)
                answers.setdefault("sub_groups", {})[plan] = sorted({t["group"] for t in t2})

                async def read_sub(t: dict, f: np.ndarray, ref=ref) -> None:
                    stats, got = await read_stats(r, f, mark_regions("s", [x for x, _ in SUB_CARDS], 340))
                    icons = await asyncio.to_thread(read_icons, cat, f, None, False)
                    marks = parse_marks(got, "s")
                    mem[t["key"]]["as_sub"] = {
                        "ref_main": ref["key"], "vo": stats["vo_delta"], "da": stats["da_delta"],
                        "vi": stats["vi_delta"], "stamina": stats["stamina_delta"],
                        "vo_pct": stats["vo_pct"], "da_pct": stats["da_pct"], "vi_pct": stats["vi_pct"],
                        "duplicate": sorted(k for k, w in marks.items() if w == "重複"),
                        "restricted": sorted(k for k, w in marks.items() if w == "制限"),
                        "items": [i["name"] for i in icons["items"]]}
                    await r.step(f"{t['key']} as Sub of {ref['key']}: {stats['vo_delta']}/{stats['da_delta']}/"
                                 f"{stats['vi_delta']} 体力 {stats['stamina_delta']} marks {marks}")

                await visit_tiles(r, t2, lambda t, targets=targets: t["key"] in targets, read_sub)
                if mem.get(ref["key"]):
                    ref_items = mem[ref["key"]]["items"]
                    for k in targets:
                        s = mem.get(k, {}).get("as_sub")
                        if s and ref_items is not None:
                            s["brings_items"] = [i for i in s.pop("items") if i not in [x["name"] for x in ref_items]]

    # 4. leave the setup as form_deck would
    await back_to_setup(r)
    await reset_setup(r)
    subs_filled = await form_top(r, idol, names)
    main_only: list[str] = []
    if subs_filled is None:  # the top memory's plan forms the Main only: the ranker gives that plan no Subs
        top = mem.get(tiles[0]["key"]) if tiles else None
        if top and top.get("plan"):
            answers.setdefault("sub_groups", {})[top["plan"]] = []
            main_only.append(top["key"])

    out = {"idol": idol, "scraped": time.time(), "stage": stage, "sort": "ステージ総合力, descending",
           "subs_by_stage": {str(stage): subs_filled} if subs_filled is not None else {},
           "main_only": main_only, "groups": groups,
           "memories": [mem[t["key"]] for t in tiles], "answers": answers,
           "read_seconds": {"total": round(time.time() - t0), "as_main_pass": round(t_main),
                            "per_memory": round(t_main / max(1, len(times)), 2),
                            "read_only": round(float(np.mean(times)), 2) if times else None}}
    (root / f"{idol}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return f"{idol}: {len(tiles)} memories in {len(groups)} groups, {time.time() - t0:.0f} s"


async def start_battle(r: Run) -> None:
    """挑戦する on the setup and through any story to the battle."""
    from gk.agent.actions import Failed

    v = await r.scene(road.on_setup, "the setup")
    await r.tap(v.find("挑戦する", ("button",)), "start the stage")
    for _ in range(4):
        v = await r.scene(lambda v: road.in_battle(v) or bool(v.find("SKIP")) or bool(v.dialog) or road.events_popup(v),
                          "the battle", timeout=40)
        if road.in_battle(v):
            return
        if road.events_popup(v):  # a setup icon's popup over 挑戦する: close it and start again
            await road.close_events_popup(r, v)
            v = await r.scene(road.on_setup, "the setup", timeout=15)
            await r.tap(v.find("挑戦する", ("button",)), "start the stage")
            continue
        if v.find("SKIP"):
            await r.tap(v.find("SKIP"), "skip the story")
            v = await r.scene(timeout=15)
            if b := v.find("決定", ("button",)):
                await r.tap(b, "confirm skipping")
        elif v.dialog:
            raise Failed(f"a dialog on 挑戦する: {v.dialog.text}")
    raise Failed("no battle after 挑戦する")


async def road_memories_check(r: Run) -> str:
    """Check the catalogue's card names against the battle: for each memory in `keys`, form it alone as Main,
    start the stage, read 所持スキルカード (road-scout's reader, with customised card texts), retire (free), and
    compare. The deck less the memory's cards is the idol's basic cards for that plan. Updates the idol's file:
    `checks`, `basics` and the cards' `custom` lines."""
    idol = r.args["idol"]
    path = r.service.cfg.data / "road" / "memories" / f"{idol}.json"
    data = json.loads(path.read_text())
    names = [g["p_idol"] for g in data["groups"]]
    by_key = {m["key"]: m for m in data["memories"]}
    keys = [k.strip() for k in r.args["keys"].split(",") if k.strip()]
    checks = data.setdefault("checks", [])
    out = []
    for key in keys:
        m = by_key[key]
        _v, stage = await open_setup(r, idol)
        await reset_setup(r)
        await open_picker(r)
        await open_all(r)
        h, t, _ = await map_list(r, idol, thumbs=False)
        await commit(r, assign_keys(h, t, names), key, "メイン決定")
        await back_to_setup(r)
        r.road_stage = stage
        await start_battle(r)
        config = await road.scout_battle(r, idol, stage)
        await road.retire_battle(r)
        deck = list(config["deck"])
        rest = list(deck)
        wrong = []
        for c in m["cards"]:
            if c["restricted"]:
                continue
            if c["name"] in rest:
                rest.remove(c["name"])
            else:
                wrong.append(c["name"])
        customs.record_in_catalogue(data, [key], config.get("custom") or {}, time.time())
        basics = rest if not wrong else None
        if basics and m["plan"]:
            data.setdefault("basics", {})[m["plan"]] = sorted(basics)
        checks[:] = [c for c in checks if c["key"] != key]
        checks.append({"key": key, "stage": stage, "deck": deck, "texts": config.get("texts", {}),
                       "custom": config.get("custom", {}),
                       "items": config.get("item_names"), "not_in_deck": wrong, "left_over": rest,
                       "scores": [c["score"] for c in m["cards"]], "t": time.time()})
        n = sum(not c["restricted"] for c in m["cards"])
        out.append(f"{key}: {n - len(wrong)}/{n} in the deck")
        await r.step(f"{key}: deck {', '.join(deck)}; not in deck: {wrong or '-'}; left over: {rest}")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    _v, _stage = await open_setup(r, idol)
    await reset_setup(r)
    await form_top(r, idol, names)
    return "; ".join(out)


def procedures(make, param):
    idol = param("idol", "Idol (as on the list)", "藤田ことね", options=road.known_idols)
    return [make("road-memories", "Read an idol's road memories", road_memories,
                 (idol,
                  param("subs", "Also read each memory as a Sub (deltas)", "1", ("1", "0")))),
            make("road-memories-check", "Check road memories in battle", road_memories_check,
                 (idol,
                  param("keys", "Memory keys, comma separated", "")))]
