"""Structured fields for P図鑑 skill cards, read off the card icon in a detail panel and its OCR.

The icon (~110 px, `zukan.ICON` inside the panel) carries what the text does not:

- the frame colour around the art is the rarity (beige N, light blue R, gold SR, rainbow SSR, a purple
  tier on the top cards, dark stripes on trouble cards), read from the right edge below the 元気 shield,
  where no badge or "+" ever sits;
- the letter at the bottom centre is the card type: A (アクティブ), M (メンタル) or T (トラブル);
- the bottom-right badge is the cost: a green heart (体力), a red heart (体力 taken directly) or a blue
  diamond (another resource, named in the effect text as "…消費N");
- the big number top left is the parameter value (×N when it hits more than once), the blue shield top
  right the 元気 it gives.
"""
from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np

REFS = Path(__file__).with_name("refs") / "card"
LETTERS = {"A": "active", "M": "mental", "T": "trouble"}


def _ink(bgr: np.ndarray) -> np.ndarray:
    """The grey letter strokes on the white bubble (or white on the trouble card's dark one), as a mask."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    grey = (hsv[:, :, 1] < 50) & (hsv[:, :, 2] > 120) & (hsv[:, :, 2] < 215)
    return grey.astype(np.uint8) * 255


LETTER_REFS = {k: _ink(cv2.imread(str(REFS / f"{k}.png"))) for k in LETTERS}
NUMBER = re.compile(r"[-+]?\d+")
HEART = (74, 78, 34, 30)  # x, y, w, h of the cost badge inside the icon
GLYPH = (12, 16)  # w, h every digit glyph is scaled to


def glyphs(heart: np.ndarray, digits_only: bool = False) -> list[np.ndarray]:
    """The white characters on a cost badge, left to right, each scaled to GLYPH (0/255). With
    `digits_only`, the minus sign (much shorter than the digits) is left out."""
    hsv = cv2.cvtColor(heart, cv2.COLOR_BGR2HSV)
    white = ((hsv[:, :, 2] > 225) & (hsv[:, :, 1] < 45)).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    H, W = white.shape
    inside = lambda b: b[0] > 0 and b[1] > 0 and b[0] + b[2] < W and b[1] + b[3] < H  # not a light frame behind
    boxes = sorted((stats[i][:4] for i in range(1, n) if stats[i][4] >= 6 and stats[i][3] >= 2 and inside(stats[i])),
                   key=lambda b: b[0])
    if digits_only and boxes:
        tallest = max(b[3] for b in boxes)
        boxes = [b for b in boxes if b[3] >= 0.6 * tallest]
    return [cv2.resize(white[by:by + bh, bx:bx + bw] * 255, GLYPH, interpolation=cv2.INTER_AREA) for bx, by, bw, bh in boxes]


DIGITS = {p.stem[-1]: cv2.imread(str(p), cv2.IMREAD_GRAYSCALE).astype(np.float32)
          for p in REFS.glob("digit-[0-9].png")}


def cost_value(icon: np.ndarray) -> int | None:
    """The number on the cost badge, read glyph by glyph against the templates tools/agent/digits.py built."""
    if not DIGITS:
        return None
    x, y, w, h = HEART
    out = ""
    for g in glyphs(icon[y:y + h, x:x + w], digits_only=True):
        g = g.astype(np.float32)
        scores = {c: float(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED)[0, 0]) for c, t in DIGITS.items()}
        best = max(scores, key=scores.get)
        if scores[best] < 0.6:
            return None
        out += best
    return int(out) if re.fullmatch(r"\d{1,2}", out) else None
COST = re.compile(r"^(.+?)消費(\d+)(ターン)?")
PARAMETER = re.compile(r"^パラメータ\+(\d+)(?:[（(](\d+)回[)）])?")
GENKI = re.compile(r"^元気\+(\d+)")


def rarity(icon: np.ndarray) -> str:
    """N, R, SR, SSR, legend or trouble, from the frame colour on the icon's right edge."""
    h, s, v = np.median(cv2.cvtColor(icon[64:78, 103:107], cv2.COLOR_BGR2HSV).reshape(-1, 3), axis=0)
    if v < 190:
        return "trouble"
    if s < 45:
        return "N"
    if 8 <= h <= 32:
        return "SR"
    if h >= 115:
        return "legend"
    return "SSR" if s >= 130 and v >= 250 else "R"


def card_type(icon: np.ndarray) -> str | None:
    """active, mental or trouble, from the letter at the bottom centre of the icon."""
    area = _ink(icon[92:110, 43:67])
    scores = {k: cv2.minMaxLoc(cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED))[1] for k, ref in LETTER_REFS.items()}
    best = max(scores, key=scores.get)
    return LETTERS[best] if scores[best] > 0.6 else None


def cost_kind(icon: np.ndarray) -> str | None:
    """体力 (green heart), direct 体力 (red heart) or another resource (blue diamond): whichever badge colour
    covers the most of the bottom-right corner. Counted per colour, as a gold frame there is vivid too."""
    hsv = cv2.cvtColor(icon[84:104, 80:104], cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(int)
    h, vivid = hsv[:, 0], (hsv[:, 1] > 110) & (hsv[:, 2] > 150)
    counts = {
        "stamina": int((vivid & (h >= 36) & (h <= 80)).sum()),
        "stamina_direct": int((vivid & ((h <= 7) | (h >= 165))).sum()),
        "resource": int((vivid & (h >= 90) & (h <= 120)).sum()),
    }
    best = max(counts, key=counts.get)
    return best if counts[best] >= 30 else None


def icon_numbers(elements: list[dict]) -> dict:
    """The numbers OCR read inside the icon, by position. Boxes are normalised to the 512x220 panel; the
    icon spans x 0.02–0.24, y 0.05–0.55."""
    out: dict = {}
    for e in elements:
        x, y, w, h = e["box"]
        cx, cy = x + w / 2, y + h / 2
        if not (0.02 <= cx <= 0.24 and 0.05 <= cy <= 0.55):
            continue
        nums = NUMBER.findall(e.get("text", "").replace("×", "x").replace("X", "x"))
        if not nums:
            continue
        if cy < 0.2 and cx < 0.12:
            out["parameter"] = abs(int(nums[0]))
            if m := re.search(r"x\s*(\d+)", e["text"].replace("×", "x")):
                out["times"] = int(m.group(1))
        elif cy < 0.2:
            out["genki"] = abs(int(nums[0]))
        elif cy > 0.38 and cx > 0.15:
            out["cost"] = abs(int(nums[-1]))
    return out


def card_fields(panel: np.ndarray, icon_box: tuple[int, int, int, int], elements: list[dict], fields: dict) -> dict:
    """Programmatic fields of one skill card: what the icon shows, plus what the parsed text implies."""
    x, y, w, h = icon_box
    icon = panel[y:y + h, x:x + w]
    nums = icon_numbers(elements)
    cost = {"kind": cost_kind(icon), "value": cost_value(icon)}
    if cost["kind"] in ("resource", None) and fields["effects"] and (m := COST.match(fields["effects"][0])):
        digits = m.group(2)
        if m.group(3) and len(digits) > 1:  # the next line ("3ターン目以降…") ran into the number
            digits = digits[:-1]
        cost.update(kind="resource", resource=m.group(1), value=cost["value"] or int(digits))
    texts = " ".join(e.get("text", "") for e in elements)
    p = next((m for e in fields["effects"] if (m := PARAMETER.match(e))), None)
    g = next((m for e in fields["effects"] if (m := GENKI.match(e))), None)
    return {
        "rarity": rarity(icon),
        "card_type": card_type(icon),
        "plan": fields["type"] or None,
        "upgraded": fields["name"].endswith("+"),
        "cost": cost,
        "parameter": int(p.group(1)) if p else nums.get("parameter"),
        "times": (int(p.group(2)) if p.group(2) else 1) if p else nums.get("times"),
        "genki": int(g.group(1)) if g else nums.get("genki"),
        "once_per_lesson": any(t.startswith("レッスン中") for t in fields["tags"]),
        "unique": "重複不可" in fields["tags"],
        "customizable": "カスタマイズ" in texts,
        "unlock_plv": int(fields["unlock"]) if fields["unlock"] else None,
    }
