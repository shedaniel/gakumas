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

    # The cyan genki shield sits at the right end of the stamina bar, which shifts left when max
    # stamina is low (e.g. 31); start at 2.08*d so multi-digit values (e.g. 89) are never clipped.
    genki_x = round(x + 2.08*d)
    genki_w = min(width - genki_x, round(.56*d))
    if genki_w < round(.20*d):
        return {}
    regions = {
        "turn": box(-1.27, .115, .43, .29, 3, 1),
        "hp": (heart_right + round(.02*d), heart_top - round(.04*d), round(.30*d), round(.22*d), 3),
        "genki": (genki_x, round(y + .52*d), genki_w, round(.23*d), 3, 2),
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


def _match_digit(glyph: np.ndarray, *, min_score: float = .74, min_margin: float = .25) -> str | None:
    """Match one 12x16 digit mask against `cards.DIGITS` using the strict score+margin gate."""
    from gk.agent.cards import DIGITS

    if len(DIGITS) < 2:
        return None
    scores = sorted(
        ((float(cv2.matchTemplate(glyph.astype(np.float32), ref, cv2.TM_CCOEFF_NORMED)[0, 0]), k)
         for k, ref in DIGITS.items()),
        reverse=True,
    )
    score, digit = scores[0]
    margin = score - scores[1][0]
    if (score >= .80 and margin >= .15) or (score >= min_score and margin >= min_margin):
        return digit
    return None


def _is_plus_glyph(mask: np.ndarray) -> bool:
    """Whether a binary connected-component mask has a `+` cross silhouette."""
    bh, bw = mask.shape[:2]
    if bh < 5 or bw < 5 or not 0.6 <= bw / bh <= 1.5:
        return False
    c_h, c_w = max(1, bh // 3), max(1, bw // 3)
    mid_r = float(mask[c_h:bh - c_h, :].mean())
    mid_c = float(mask[:, c_w:bw - c_w].mean())
    corners = float(np.mean([
        mask[:c_h, :c_w].mean(),
        mask[:c_h, -c_w:].mean(),
        mask[-c_h:, :c_w].mean(),
        mask[-c_h:, -c_w:].mean(),
    ]))
    return mid_r >= 0.50 and mid_c >= 0.50 and corners <= 0.25


def _match_extra_digit(crop_hsv: np.ndarray, orange: np.ndarray, box: tuple[int, int, int, int]) -> str | None:
    """Match one orange extra-turn digit component, trimming dim anti-aliased top/bottom halo rows if needed."""
    from gk.agent.cards import GLYPH

    bx, by, bw, bh = box
    sub_mask = orange[by:by + bh, bx:bx + bw] > 0
    sub_val = np.where(sub_mask, crop_hsv[by:by + bh, bx:bx + bw, 2], 0).astype(np.uint8)
    glyph = cv2.resize(sub_val, GLYPH, interpolation=cv2.INTER_LINEAR)
    matched = _match_digit(glyph, min_score=.65, min_margin=.20)
    if matched is not None:
        return matched
    # Bright orange `+N` subscripts (e.g. `0 +3`) can include 1px top/bottom anti-aliased halo rows
    # with weak S*V energy that shift the glyph vertically inside the 12x16 template box.
    energy = np.where(sub_mask, crop_hsv[by:by + bh, bx:bx + bw, 1].astype(np.float32) * sub_val, 0.0)
    peak = float(energy.max())
    if peak <= 0.0:
        return None
    rows_on = np.where(energy.max(axis=1) >= 0.60 * peak)[0]
    if len(rows_on) >= 5 and not (rows_on[0] == 0 and rows_on[-1] == bh - 1):
        core = sub_val[rows_on[0]:rows_on[-1] + 1, :]
        glyph = cv2.resize(core, GLYPH, interpolation=cv2.INTER_LINEAR)
        matched = _match_digit(glyph, min_score=.65, min_margin=.20)
        if matched is not None:
            return matched
    # 4:2:0 JPEG chroma subsampling can bleed orange saturation into a digit's interior hollow
    # (e.g. `+2` on saved evidence frames) while keeping dim fringes above S>100; threshold by
    # per-pixel S*V energy to recover the clean core silhouette under the same strict gate.
    core_mask = energy >= 0.60 * peak
    ys, xs = np.where(core_mask)
    if len(ys) < 12:
        return None
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
    if y1 - y0 + 1 < 5 or x1 - x0 + 1 < 3:
        return None
    core_px = np.where(core_mask[y0:y1 + 1, x0:x1 + 1], sub_val[y0:y1 + 1, x0:x1 + 1], 0).astype(np.uint8)
    glyph = cv2.resize(core_px, GLYPH, interpolation=cv2.INTER_LINEAR)
    return _match_digit(glyph, min_score=.65, min_margin=.20)


def _lesson_extra_turns(frame: np.ndarray, regions: dict) -> int:
    """Read the orange `+N` extra-turn suffix next to the lesson `残りターン数` digit, or 0 if absent."""
    from gk.agent.cards import DIGITS

    if not DIGITS or "turn" not in regions or "meter" not in regions:
        return 0
    x, y, w, h = regions["turn"][:4]
    x1 = min(frame.shape[1], x + round(w * 1.55))
    if x < 0 or y < 0 or x1 <= x or y + h > frame.shape[0]:
        return 0
    crop = frame[y:y + h, x:x1]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    orange = ((hsv[:, :, 0] >= 8) & (hsv[:, :, 0] <= 32)
              & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 150)).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(orange, connectivity=8)
    ch_crop, cw_crop = orange.shape
    comps = sorted(
        (
            (int(bx), int(by), int(bw), int(bh))
            for bx, by, bw, bh, area in stats[1:]
            if bx > 0 and by > 0 and bx + bw < cw_crop and by + bh < ch_crop
            and bw >= 3 and bh >= 5 and area >= 12
        ),
        key=lambda b: b[0],
    )
    if len(comps) < 2:
        return 0
    px, py, pw, ph = comps[0]
    if not _is_plus_glyph(orange[py:py + ph, px:px + pw]):
        return 0
    digits: list[str] = []
    for bx, by, bw, bh in comps[1:]:
        if bx < px + pw - 2 or abs((by + bh / 2) - (py + ph / 2)) > max(ph, bh) * 0.6:
            return 0
        matched = _match_extra_digit(hsv, orange, (bx, by, bw, bh))
        if matched is None:
            return 0
        digits.append(matched)
    val = int("".join(digits)) if digits else 0
    return val if 1 <= val <= 9 else 0


def lesson_turn_extra(frame: np.ndarray, regions: dict, ocr: int | None) -> tuple[int | None, int]:
    """Cross-check a single counter digit with the game's white cost glyphs and active `+N` extra turns.

    On lesson extra turns (`私がスター`, `伝われ～～～っ！`, etc.), the `残りターン数` pill shows
    `0 +N` once the scheduled turns reach 0; report `(1, N)` so `turns_left` preserves the
    added-turn dial contract while exposing `N` for exact mid-battle resume turn alignment.
    While scheduled turns remain (`M +N` with `M >= 1`), return `(M, 0)`.
    """
    from gk.agent.cards import DIGITS, glyphs

    if not DIGITS or "turn" not in regions:
        return ocr, 0
    x, y, w, h = regions["turn"][:4]
    digits = glyphs(frame[y:y + h, x:x + w], digits_only=True)
    if len(digits) != 1:
        base = ocr
    else:
        matched = _match_digit(digits[0])
        if matched is None:
            base = ocr
        else:
            digit = int(matched)
            base = digit if ocr is None or ocr == digit else None
    if base == 0:
        extra = _lesson_extra_turns(frame, regions)
        if extra >= 1:
            return 1, extra
    return base, 0


def lesson_turn(frame: np.ndarray, regions: dict, ocr: int | None) -> int | None:
    """Cross-check a single counter digit with the game's white cost glyphs. OCR often omits 4.

    On lesson extra turns (`私がスター` etc.), the `残りターン数` pill shows `0 +N` once the
    scheduled turns reach 0; report `1` (the added-turn dial contract) so `turns_left` stays
    valid while scheduled turns (`N +1` with `N >= 1`) continue counting down `N → 1`.
    """
    return lesson_turn_extra(frame, regions, ocr)[0]


def _region_crop(frame: np.ndarray, regions: dict, key: str) -> np.ndarray | None:
    """Slice one validated `regions[key]` box from `frame`, or `None` if absent/out-of-bounds."""
    if key not in regions:
        return None
    x, y, w, h = regions[key][:4]
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > frame.shape[1] or y + h > frame.shape[0]:
        return None
    crop = frame[y:y + h, x:x + w]
    return crop if crop.size > 0 else None


def _match_mask_digits(mask: np.ndarray, *, max_digits: int) -> int | None:
    """Read 1..`max_digits` interior connected-component digits from a binary mask using `DIGITS`."""
    from gk.agent.cards import GLYPH

    ch_crop, cw_crop = mask.shape[:2]
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    min_h = max(8, round(0.45 * ch_crop))
    boxes = sorted(
        (
            (int(cx0), int(cy0), int(cw), int(ch))
            for cx0, cy0, cw, ch, area in stats[1:]
            if cx0 > 0 and cy0 > 0 and cx0 + cw < cw_crop and cy0 + ch < ch_crop
            and ch >= min_h and cw >= 3 and area >= 12
        ),
        key=lambda b: b[0],
    )
    if not (1 <= len(boxes) <= max_digits):
        return None
    out = []
    for cx0, cy0, cw, ch in boxes:
        glyph = cv2.resize(mask[cy0:cy0 + ch, cx0:cx0 + cw] * 255, GLYPH, interpolation=cv2.INTER_AREA)
        matched = _match_digit(glyph)
        if matched is None:
            return None
        out.append(matched)
    return int("".join(out))


def lesson_meter(frame: np.ndarray, regions: dict, ocr: int | None) -> int | None:
    """Recover a dark lesson countdown digit from `meter` when OCR only reads dial-arc noise or nothing."""
    from gk.agent.cards import DIGITS

    if ocr is not None:
        return ocr
    if not DIGITS or (crop := _region_crop(frame, regions, "meter")) is None:
        return None
    fg = ((np.min(crop, axis=2) < 175) | (cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 1] > 70)).astype(np.uint8)
    return _match_mask_digits(fg, max_digits=3)


def lesson_hp(frame: np.ndarray, regions: dict, ocr: int | None) -> int | None:
    """Recover white-outlined stamina digits from `hp` when OCR drops them or appends background noise."""
    from gk.agent.cards import DIGITS

    if ocr is not None:
        return ocr
    if not DIGITS or (crop := _region_crop(frame, regions, "hp")) is None:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    white = ((hsv[:, :, 2] > 225) & (hsv[:, :, 1] < 45)).astype(np.uint8)
    return _match_mask_digits(white, max_digits=2)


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
