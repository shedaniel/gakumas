"""Locate the lesson HUD on a fresh frame from the white goal dial and the green stamina heart."""
from __future__ import annotations

import cv2
import numpy as np


def lesson_boxes(frame: np.ndarray) -> dict[str, tuple[int, ...]]:
    """Require the circular white goal with its thin inner ring and a heart below the bar on its right."""
    height, width = frame.shape[:2]
    contours, _ = cv2.findContours((np.min(frame, axis=2) > 227).astype(np.uint8),
                                    cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    rings = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if .16 * width < w < .31 * width and abs(w - h) < .08 * w and cv2.contourArea(c) < .2 * w * h:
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
    if len(scores) < 2 or score < .80 or score - scores[1][0] < .15:
        return ocr
    return digit if ocr is None or ocr == digit else None
