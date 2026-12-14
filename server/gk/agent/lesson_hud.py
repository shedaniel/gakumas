"""Locate the lesson HUD on a fresh frame from the white goal dial and the green stamina heart."""
from __future__ import annotations

import cv2
import numpy as np

from gk.agent.scene import El


def lesson_boxes(frame: np.ndarray) -> dict[str, tuple[int, ...]]:
    """Require the circular white goal with its thin inner ring and a heart below the bar on its right."""
    height, width = frame.shape[:2]
    contours, _ = cv2.findContours((np.min(frame, axis=2) > 227).astype(np.uint8),
                                    cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    rings = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if y + 6.73*w <= height and .16 * width < w < .31 * width and abs(w - h) < .08 * w and cv2.contourArea(c) < .2 * w * h:
            rings.append((x, y, w))
    if not rings:
        return {}
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    green = cv2.inRange(hsv, (25, 125, 143), (88, 255, 255))
    _, _, components, _ = cv2.connectedComponentsWithStats(green)
    matches = []
    for x, y, d in rings:
        for hx, hy, hw, hh, area in components[1:]:
            if (1.4*d < hx-x < 1.85*d and .63*d < hy-y < 1.02*d
                    and .12*d < hw < .25*d and .09*d < hh < .21*d and area > .4*hw*hh):
                matches.append((x, y, d, int(hx + hw), int(hy)))
    if len(matches) != 1:
        return {}
    x, y, d, heart_right, heart_top = matches[0]
    # All distances are ratios of the detected ring diameter, including the gap between the
    # turn label and its digit. The preview changes the title to two numbers and an arrow.
    def box(left, top, w, h, *ocr):
        return (round(x + left*d), round(y + top*d), round(w*d), round(h*d), *ocr)

    regions = {
        "turn": box(-1.27, .115, .43, .29, 3, 1),
        "hp": (heart_right + round(.02*d), heart_top - round(.04*d), round(.30*d), round(.22*d), 3),
        "genki": box(2.24, .52, .27, .23, 3, 2),
        "meter": box(.09, .44, .82, .335, 3),
        "goal": box(.04, .25, .92, .21, 2),
        "icon": box(.27, -.02, .46, .15, 4),
        "before": box(.24, .11, .52, .195, 4),
        "cleared": box(.26, .805, .48, .125, 4),
        "skip": box(2.08, 4.47, .52, .29, 2),
        "hand": (0, round(y + 6.19*d), width, round(.54*d)),
    }
    if any(a < 0 or b < 0 or a+w > width or b+h > height for a, b, w, h, *_ in regions.values()):
        return {}
    return regions


def lesson_sp_visible(frame: np.ndarray) -> bool:
    """The SP dial has a coloured SP glyph to the right of the stat icon."""
    regions = lesson_boxes(frame)
    if not regions:
        return False
    x, y, w, h = regions["icon"][:4]
    crop = frame[y:y+h, x:x+w]
    saturation = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 1]
    return float((saturation[:, round(.59*w):round(.84*w)] > 70).mean()) > .10


def lesson_turn(frame: np.ndarray, regions: dict, ocr: int | None) -> int | None:
    """Cross-check a single counter digit with the game's white cost glyphs. OCR often omits 4."""
    from gk.agent.cards import DIGITS, glyphs

    if not DIGITS or "turn" not in regions:
        return ocr
    x, y, w, h = regions["turn"][:4]
    digits = glyphs(frame[y:y + h, x:x + w], digits_only=True)
    if len(digits) != 1:
        return ocr
    glyph = digits[0].astype(np.float32)
    scores = sorted(((float(cv2.matchTemplate(glyph, ref, cv2.TM_CCOEFF_NORMED)[0, 0]), int(k))
                     for k, ref in DIGITS.items()), reverse=True)
    score, digit = scores[0]
    margin = score - scores[1][0] if len(scores) >= 2 else 0.0
    if len(scores) < 2 or not ((score >= .80 and margin >= .15) or (score >= .74 and margin >= .25)):
        return ocr
    return digit if ocr is None or ocr == digit else None


def _sp_medallion(frame: np.ndarray, x: int, y: int, size: int) -> tuple[float, ...] | None:
    """White-rimmed badge with a cool upper half, warm lower half and white lettering."""
    h, w = frame.shape[:2]
    r = round(.20 * size)
    cx, cy = x - round(.01 * size), y - round(.03 * size)
    if r < 6 or cx < r or cy < r or cx+r > w or cy+r > h:
        return None
    crop = frame[cy-r:cy+r, cx-r:cx+r]
    hue, sat, val = cv2.split(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV))
    colour = (sat > 65) & (val > 180)
    white = (sat < 70) & (val > 210)
    yy, xx = np.ogrid[-r:r, -r:r]
    dist = np.hypot(xx, yy) / r
    inner = dist < .73
    if (white[(dist > .74) & (dist < .91)].mean() > .34
            and (colour & (hue >= 90) & (hue < 145))[inner & (yy < 0)].mean() > .38
            and (colour & ((hue > 145) | (hue < 30)))[inner & (yy > 0)].mean() > .38
            and white[(abs(yy) < .2*r) & (abs(xx) < .42*r)].mean() > .25):
        return ((cx-r)/w, (cy-r)/h, 2*r/w, 2*r/h)
    return None


def schedule_sp_badges(frame: np.ndarray, labels: list[El]) -> dict[str, tuple[float, ...]]:
    """Match each detected tile to one lesson label below it before inspecting the badge."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3:
        return {}
    h, w = frame.shape[:2]
    cs, _ = cv2.findContours(cv2.inRange(frame, (215, 215, 215), (255, 255, 255)),
                             cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    tiles = [(x, y, a, b) for c in cs for x, y, a, b in [cv2.boundingRect(c)]
             if 1 < a/b < 1.3 and cv2.contourArea(c) > .87*a*b]
    result = {}
    for label in labels:
        lx, ly = label.centre
        matches = [(x, y, a) for x, y, a, b in tiles if abs(lx*w - (x+a/2)) < .25*a
                   and 0 <= ly*h - (y+b) <= .4*a and .6*a < label.box[2]*w < 1.35*a]
        if len(matches) == 1 and (badge := _sp_medallion(frame, *matches[0])):
            if badge in result.values() or label.text in result:
                return {}
            result[label.text] = badge
    return result
