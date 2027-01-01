"""Locate live battle controls, returning no target on an ambiguous or changed screen."""
from __future__ import annotations

from collections.abc import Sequence
import re

import cv2
import numpy as np

from gk.agent import ocr_norm
from gk.agent.pile_scan import inventory_button
from gk.agent.scene import El, View, norm


def dial(frame: np.ndarray) -> tuple[int, int, int] | None:
    """Dark circular dial with a white numeral. It sits left of the ranking columns."""
    width = frame.shape[1]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    ink = (frame.min(axis=2) > 210).astype(np.uint8)
    glyphs = cv2.connectedComponentsWithStats(ink)[2][1:]

    def find_in(mask: np.ndarray) -> tuple[int, int, int] | None:
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        matches = []
        for x, y, w, h, area in stats[1:]:
            if not (.09 * width < w < .18 * width and .8 * w < h < 1.25 * w
                    and .35 * w * h < area < .86 * w * h and x < w):
                continue
            # A dark animation can join the dial to its heading. Centre on
            # the white remaining-count glyphs inside the detected dark disc.
            numbers = [(a + c/2, b + d/2) for a,b,c,d,fill in glyphs
                       if .20*w < d < .42*w and .08*w < c < .37*w and fill > .15*c*d
                       and abs(a+c/2 - (x+w/2)) < .23*w and abs(b+d/2 - (y+h/2)) < .20*w]
            if 1 <= len(numbers) <= 2:
                cx, cy = map(lambda group: round(sum(group)/len(group)), zip(*numbers))
                if abs(cx-(x+w/2)) < .1*w:
                    matches.append((int(x+w//2), int(y+h//2) if abs(w-h) < .08*w else cy, int(w)))
        return matches[0] if len(matches) == 1 else None

    strict = cv2.inRange(hsv, (100, 60, 0), (135, 255, 130))
    if found := find_in(strict):
        return found
    kernel = np.ones((7, 7), np.uint8)
    if found := find_in(cv2.morphologyEx(strict, cv2.MORPH_CLOSE, kernel)):
        return found
    shimmer = cv2.inRange(hsv, (95, 35, 0), (140, 255, 165))
    if found := find_in(cv2.morphologyEx(shimmer, cv2.MORPH_CLOSE, kernel)):
        return found
    # Thin dark stage geometry above the dial can bridge the disc to the heading;
    # a small scale-invariant elliptical opening severs those wisps without shrinking the disc.
    open_k = max(3, round(width * 0.01) | 1)
    open_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (open_k, open_k))
    return find_in(cv2.morphologyEx(strict, cv2.MORPH_OPEN, open_kernel))


def status(frame: np.ndarray) -> tuple[int, int] | None:
    """A filled cyan/red status diamond. Ignore circular event icons and the card row."""
    from gk.agent.lesson_hud import lesson_boxes

    if lesson := lesson_boxes(frame):
        x, y, w, h = lesson["turn"][:4]
        unit = w / .43
        # Skip the circular turn-event / no-event disc directly under 残りターン数
        # so status detection starts at the diamond column, matching exam's baseline.
        lane, baseline, side = x + w/2 - .38*unit, y + h + .60*unit, round(unit * .33)
    elif found := dial(frame):
        x, y, d = found
        lane, baseline, side = x - .19*d, y + 1.35*d, round(.55*d)
    else:
        return None
    if side < 8:
        return None
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    colour = (((hue >= 88) & (hue <= 111)) | (hue <= 6) | (hue >= 172)) & (sat > 100) & (val > 180)
    yy, xx = np.ogrid[-side//2:side//2, -side//2:side//2]
    dist = np.abs(xx) + np.abs(yy)
    rim = ((dist < .49*side) & (dist > .34*side)).astype(np.float32)
    outer = (dist > .61*side).astype(np.float32)
    score = cv2.matchTemplate(colour.astype(np.float32), rim/rim.sum()-outer/outer.sum(), cv2.TM_CCORR)
    ys, xs = np.nonzero(score > .52)
    hits = [(int(cx), int(cy), float(score[j, i])) for j, i in zip(ys, xs)
            if abs((cx := i+side//2)-lane) < .26*side
            and baseline+.48*side < (cy := j+side//2) < baseline+8*side]
    if not hits:
        return None
    top_y = min(hit[1] for hit in hits)
    top_band = [hit for hit in hits if hit[1] <= top_y + 0.5 * side]
    return max(top_band, key=lambda hit: hit[2])[:2]


def tooltip(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """The white card detail sheet. Require a long solid fill and a plausible aspect ratio."""
    width = frame.shape[1]
    white = cv2.inRange(frame, (225, 225, 225), (255, 255, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(white)
    panels = [(int(x), int(y), int(w), int(h)) for x, y, w, h, area in stats[1:]
              if .58 * width < w < .87 * width and .23 * w < h < 1.25 * w and area > .62*w*h]
    return panels[0] if len(panels) == 1 else None


def card_row(frame: np.ndarray) -> tuple[int, int] | None:
    """Locate the top and bottom seams of the cards immediately above the inventory row."""
    bag = inventory_button(frame)
    if not bag:
        return None
    w = frame.shape[1]
    edges = cv2.Canny(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), 35, 100)
    widths = (edges > 0).sum(axis=1)
    rows = np.flatnonzero(widths > w*.15)
    pairs = [(int(t), int(b)) for b in rows if .05*w < bag[1]-b < .17*w
             for t in rows if .30*w < b-t < .40*w]
    return max(pairs, key=lambda p: widths[p[0]] + widths[p[1]], default=None)


def selected_card(frame: np.ndarray, intended_x: float | None) -> tuple[int, int] | None:
    """The orange SELECT label under the lifted card must agree with the intended position."""
    panel = tooltip(frame)
    if not panel:
        return None
    bag = inventory_button(frame)
    if not bag:
        return None
    _, y, w, h = panel
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    # The orange dance floor can join the marker and inflate its connected component.
    # Retry with the brighter core only on a miss. Never discard an ambiguous match.
    passes = (
        ((8, 115, 215), (28, 255, 255), False),
        ((9, 140, 230), (24, 255, 255), False),
        ((10, 165, 235), (23, 255, 255), False),
        ((10, 165, 235), (23, 255, 255), True),
    )
    hits: list[tuple[int, int]] = []
    for low, high, relaxed in passes:
        _, _, stats, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, low, high))
        if relaxed:
            hits = [(int(x+a/2), int((y+h+top)/2)) for x, top, a, b, _ in stats[1:]
                    if y+h < top < bag[1] and .095*w < a < .27*w and .060*w < b < .140*w
                    and 1.10 < a/b < 2.35 and .090*w < bag[1] - (top+b/2) < .22*w]
        else:
            hits = [(int(x+a/2), int((y+h+top)/2)) for x, top, a, b, _ in stats[1:]
                    if y+h < top < bag[1] and .10*w < a < .25*w and .065*w < b < .115*w
                    and 1.12 < a/b < 2.25 and .105*w < bag[1] - (top+b/2) < .20*w]
        if hits:
            break
    if len(hits) != 1 or (intended_x is not None and abs(hits[0][0]-intended_x) >= .2*w):
        return None
    return hits[0]


def _is_oversized_battle_card_tile(tile: El) -> bool:
    """True when `tile` has the dimensions of a blurred background battle card rather than a choice-grid tile."""
    return tile.w >= 0.23 and tile.h >= 0.14


def _is_choice_tile(el: El) -> bool:
    """True when `el` is a selectable card (or untyped synthetic) tile, excluding drinks/items and oversized battle cards."""
    if el.kind != "tile" or _is_oversized_battle_card_tile(el):
        return False
    if el.tile_class:
        return el.tile_class == "card"
    if isinstance(el.ref, dict) and el.ref.get("kind"):
        return el.ref.get("kind") == "card"
    return True


def _choice_tile_matches_expected(
    view: View,
    tile: El,
    expected_name: str,
    bottom_y: float,
    known: set[str],
) -> bool:
    """Fail-closed check that `tile` matches `expected_name` (exact or base card name when tile omits `+`)."""
    from gk.exam import resolve

    exp_canon = resolve.card_key(expected_name)
    if not exp_canon:
        return False
    exp_base = exp_canon.removesuffix("+")
    want_plus = exp_canon.endswith("+")
    labels = _tile_nearby_card_labels(view, tile, bottom_y, known=known)
    if labels:
        return all(
            lbl == exp_canon or (not lbl.endswith("+") and lbl == exp_base)
            for lbl in labels
        )
    tile_canon = resolve.card_key(tile.text) if tile.text else ""
    if not tile_canon or tile_canon.removesuffix("+") != exp_base:
        return False
    if tile_canon.endswith("+") and not want_plus:
        return False
    return True


def _has_perfect_matching(
    compat: Sequence[Sequence[bool]],
    skip_tile: int = -1,
    skip_exp: int = -1,
) -> bool:
    """True when every non-skipped expected index pairs 1-to-1 with a distinct non-skipped tile."""
    n = len(compat)
    match_tile = [-1] * n

    def augment(exp_idx: int, seen: list[bool]) -> bool:
        for tile_idx in range(n):
            if tile_idx == skip_tile or seen[tile_idx] or not compat[tile_idx][exp_idx]:
                continue
            seen[tile_idx] = True
            prev = match_tile[tile_idx]
            if prev == -1 or augment(prev, seen):
                match_tile[tile_idx] = exp_idx
                return True
        return False

    for exp_idx in range(n):
        if exp_idx == skip_exp:
            continue
        if not augment(exp_idx, [False] * n):
            return False
    return True


def _resolve_expected_choice_tile(
    view: View,
    choices: list[El],
    index: int,
    expected_names: Sequence[str],
    bottom_y: float,
) -> El | None:
    """Match `choices` 1-to-1 against `expected_names` (order-independent) and return the target tile.

    The game's `選択` overlay can display remaining hand cards in a different order than
    `pre.hand`. Require a valid full-row bijection between visible tiles and `expected_names`,
    and fail closed if `expected_names[index]` could ambiguously map to tiles shared with a
    different canonical card (for example, unlabelled base vs `+` copies of the same card).
    """
    from gk.exam import resolve

    n = len(choices)
    if len(expected_names) != n or not 0 <= index < n:
        return None
    exp_keys = [resolve.card_key(name) for name in expected_names]
    if any(not key for key in exp_keys):
        return None
    known = _known_card_keys()
    compat = [
        [
            _choice_tile_matches_expected(view, tile, name, bottom_y, known)
            for name in expected_names
        ]
        for tile in choices
    ]
    candidates = [
        tile_idx
        for tile_idx in range(n)
        if compat[tile_idx][index]
        and _has_perfect_matching(compat, skip_tile=tile_idx, skip_exp=index)
    ]
    if not candidates:
        return None
    if len(candidates) == 1:
        return choices[candidates[0]]
    target_key = exp_keys[index]
    for exp_idx, key in enumerate(exp_keys):
        if key == target_key:
            continue
        for tile_idx in candidates:
            if compat[tile_idx][exp_idx] and _has_perfect_matching(
                compat, skip_tile=tile_idx, skip_exp=exp_idx
            ):
                return None
    if index in candidates and all(compat[i][i] for i in range(n)):
        return choices[index]
    occ = sum(1 for key in exp_keys[:index] if key == target_key)
    return choices[candidates[min(occ, len(candidates) - 1)]]


def choice_button(
    view: View,
    index: int,
    count: int,
    expected_names: Sequence[str] | None = None,
) -> El | None:
    """Require one aligned row of selectable tiles between the choice prompt and confirmation.

    Excludes blurred background battle cards (oversized full battle cards and trailing
    background hand rows much larger than the choice row). When `expected_names` is provided,
    the visible row must form a valid 1-to-1 match with `expected_names` (even when the overlay
    sorts tiles differently from battle-hand order) and resolve `expected_names[index]`
    unambiguously (fail-closed).
    """
    confirm = view.find("決定", ("button",))
    if not confirm or not 0 <= index < count:
        return None
    prompts = [e for e in view.elements if e.kind != "tile" and e.centre[1] < confirm.box[1] and "選択" in norm(e.text)]
    if not prompts:
        return None
    top_y = max(p.centre[1] for p in prompts)
    tiles = [e for e in view.all("tile") if _is_choice_tile(e) and top_y < e.centre[1] < confirm.box[1]]
    if not tiles:
        return None
    rows = _tile_rows(tiles)
    while len(rows) >= 2 and _is_background_hand_row(rows[-1], rows[0]):
        rows.pop()
    if len(rows) != 1:
        return None
    choices = rows[0]
    if len(choices) != count or any(abs(e.centre[1] - choices[0].centre[1]) > e.box[3] / 3 for e in choices):
        return None
    if expected_names is not None:
        chosen = _resolve_expected_choice_tile(view, choices, index, expected_names, confirm.box[1])
        if chosen is None:
            return None
        return chosen if chosen.state not in ("disabled", "dim") else None
    return choices[index] if choices[index].state not in ("disabled", "dim") else None


_PILE_ZONE_HEADER_RE = re.compile(r"^[+＋]?(?:山札|捨札)(?:\(\d+\))?$")
_PILE_PICKER_CONFIRM_LABELS = frozenset({"移動", "決定"})
_PILE_PICKER_TITLES: tuple[tuple[str, str], ...] = (
    ("手札へ移動", "hand_pick"),
    ("手札に移動", "hand_pick"),
    ("保留へ移動", "hold_pick"),
    ("保留に移動", "hold_pick"),
    ("山札の上へ移動", "top_pick"),
    ("山札の上に移動", "top_pick"),
    ("山札へ移動", "top_pick"),
    ("山札に移動", "top_pick"),
)


def _pile_picker_confirm(view: View) -> El | None:
    """Return the unique `移動` or `決定` button on a battle pile-picker modal, or None."""
    buttons = [e for e in view.all("button") if norm(e.text) in _PILE_PICKER_CONFIRM_LABELS]
    return buttons[0] if len(buttons) == 1 else None


def _pile_picker_title_op(el: El) -> str | None:
    """Return the pile-picker op if `el` is a top header pill/label, else None."""
    if el.kind not in ("button", "text") or el.box[1] >= 0.15:
        return None
    raw = (el.text or "").strip()
    if not raw:
        return None
    parts = raw.split(None, 1)
    if len(parts) == 2 and len(parts[0]) == 1:
        rest = norm(parts[1])
        for title, op in _PILE_PICKER_TITLES:
            if rest == title:
                return op
    text = norm(raw)
    if not text:
        return None
    for title, op in _PILE_PICKER_TITLES:
        if ocr_norm.strip_picker_icon_prefix(text, title) == title:
            return op
    return None


def _is_pile_picker_title(el: El) -> bool:
    """True when `el` is a top header pill/label for a battle pile-selection modal."""
    return _pile_picker_title_op(el) is not None


def _is_pile_zone_header(text: str) -> bool:
    return bool(_PILE_ZONE_HEADER_RE.fullmatch(norm(text)))


def _is_card_tile(el: El) -> bool:
    if el.kind != "tile" or el.state in ("disabled", "dim"):
        return False
    if el.tile_class:
        return el.tile_class == "card"
    if isinstance(el.ref, dict) and el.ref.get("kind"):
        return el.ref.get("kind") == "card"
    return bool(el.text)


def _tile_rows(tiles: list[El]) -> list[list[El]]:
    rows: list[list[El]] = []
    for t in sorted(tiles, key=lambda e: (e.centre[1], e.centre[0])):
        if not rows or t.centre[1] - rows[-1][0].centre[1] > max(t.box[3] / 2, 1e-4):
            rows.append([])
        rows[-1].append(t)
    return [sorted(row, key=lambda e: e.centre[0]) for row in rows]


def _row_major_tiles(tiles: list[El]) -> list[El]:
    return [t for row in _tile_rows(tiles) for t in row]


def pile_picker_op(view: View) -> str | None:
    """Infer the battle pile-picker op (`hand_pick`, `hold_pick`, or `top_pick`) from its header pill, if present."""
    for e in view.elements:
        if (op := _pile_picker_title_op(e)) is not None:
            return op
    return None


def _is_background_hand_row(row: list[El], ref_row: list[El]) -> bool:
    """True when `row` consists solely of much larger background hand cards behind the pile grid."""
    ref_w = sorted(t.w for t in ref_row)[len(ref_row) // 2]
    ref_h = sorted(t.h for t in ref_row)[len(ref_row) // 2]
    return bool(row) and all(t.w >= 1.25 * ref_w and t.h >= 1.40 * ref_h for t in row)


def pile_picker_modal(view: View) -> tuple[El, list[El]] | None:
    """Locate the confirm button (`移動`/`決定`) and selectable card tiles of a battle pile-selection modal."""
    if view.dialog or view.find("SKIP", ("button",)):
        return None
    confirm = _pile_picker_confirm(view)
    if confirm is None:
        return None
    titles = [e for e in view.elements if e.centre[1] < confirm.box[1] and _is_pile_picker_title(e)]
    zone_headers = [e for e in view.elements if e.centre[1] < confirm.box[1] and _is_pile_zone_header(e.text)]
    prompts = [e for e in view.elements if e.centre[1] < confirm.box[1] and "選択" in norm(e.text)]
    if not titles and not zone_headers and not prompts:
        return None
    if zone_headers:
        top_y = min(h.box[1] for h in zone_headers)
    elif prompts:
        top_y = max(p.centre[1] for p in prompts)
    else:
        top_y = max(t.y1 for t in titles)
    tiles = [e for e in view.all("tile") if _is_card_tile(e) and top_y < e.centre[1] < confirm.box[1]]
    if not tiles:
        return None
    rows = _tile_rows(tiles)
    # After selecting a card in a `手札へ移動` modal, the top white preview sheet renders a
    # lone preview thumbnail well above the selectable grid. Exclude it from grid tiles so
    # `pile_picker_selection_matches` still inspects the preview text beside it.
    if (
        not zone_headers
        and len(rows) >= 2
        and len(rows[0]) == 1
        and rows[1][0].y0 - rows[0][0].y1 > 0.65 * rows[0][0].h
        and not _is_background_hand_row(rows[1], rows[0])
    ):
        rows = rows[1:]
    # When the pile grid has fewer than 4 rows, the blurred battle hand cards remain visible
    # at the bottom behind the modal; exclude trailing rows of much larger background hand tiles.
    while len(rows) >= 2 and _is_background_hand_row(rows[-1], rows[0]):
        rows.pop()
    return confirm, [t for row in rows for t in row]


def is_battle_pile_picker(view: View) -> bool:
    """True when `view` is unambiguously a battle pile-selection modal (header pill or pile zone header)."""
    modal = pile_picker_modal(view)
    if modal is None:
        return False
    confirm, _ = modal
    return any(
        e.centre[1] < confirm.box[1] and (_is_pile_picker_title(e) or _is_pile_zone_header(e.text))
        for e in view.elements
    )


def _ref_mods_mismatch(el: El, target_mods: tuple[int, ...]) -> bool:
    """Reject a tile or preview whose explicit ref metadata contradicts `target_mods`."""
    if not isinstance(el.ref, dict):
        return False
    for key in ("custom_levels", "mods"):
        raw = el.ref.get(key)
        if isinstance(raw, (list, tuple)) and tuple(raw) != tuple(target_mods):
            return True
    if "custom" in el.ref and isinstance(el.ref["custom"], bool):
        if any(target_mods) and not el.ref["custom"]:
            return True
    return False


def _known_card_keys() -> set[str]:
    """Canonical keys of all known cards from masterdata."""
    from gk.exam import resolve, sim

    return {resolve.card_key(n) for n in sim.load_cards()}


def _tile_nearby_card_labels(
    view: View,
    tile: El,
    bottom_y: float,
    known: set[str] | None = None,
) -> list[str]:
    """Canonical card names from OCR text elements directly attached to `tile`."""
    from gk.exam import resolve

    known_keys = _known_card_keys() if known is None else known
    out: list[str] = []
    for e in view.elements:
        if e.kind != "text" or not e.text:
            continue
        if _is_pile_zone_header(e.text) or "選択" in norm(e.text):
            continue
        if not (tile.y0 - 0.25 * tile.h <= e.centre[1] <= min(bottom_y, tile.y1 + 0.60 * tile.h)):
            continue
        if not (tile.x0 <= e.centre[0] <= tile.x1):
            continue
        key = resolve.card_key(e.text)
        if key and key in known_keys:
            out.append(key)
    return out


def pile_picker_candidates(
    view: View,
    target_name: str,
    *,
    target_mods: tuple[int, ...] = (0, 0, 0, 0),
    allow_base_match: bool = False,
) -> list[tuple[El, bool]]:
    """Return `(tile, label_exact)` candidates matching `target_name` in reading order.

    `label_exact=True` means an OCR label directly attached to the tile confirmed the exact
    canonical name including `+` upgrade parity. Art-only tile matches (and base-matched labels
    when `allow_base_match=True`) carry `label_exact=False` and MUST be verified via the
    post-tap preview before confirming `決定`/`移動`.
    """
    from gk.exam import resolve

    modal = pile_picker_modal(view)
    if modal is None:
        return []
    confirm, tiles = modal
    target_canon = resolve.card_key(target_name)
    if not target_canon:
        return []
    target_base = target_canon.removesuffix("+")
    want_plus = target_canon.endswith("+")
    known = _known_card_keys()
    exact_hits: list[tuple[El, bool]] = []
    art_hits: list[tuple[El, bool]] = []
    blank_hits: list[tuple[El, bool]] = []
    for tile in tiles:
        if _ref_mods_mismatch(tile, target_mods):
            continue
        labels = _tile_nearby_card_labels(view, tile, confirm.box[1], known=known)
        if labels:
            if all(lbl == target_canon for lbl in labels):
                exact_hits.append((tile, True))
            elif allow_base_match and all(lbl.removesuffix("+") == target_base for lbl in labels):
                art_hits.append((tile, False))
            continue
        tile_canon = resolve.card_key(tile.text) if tile.text else ""
        if not tile_canon:
            if not tile.text:
                blank_hits.append((tile, False))
            continue
        if tile_canon.removesuffix("+") != target_base:
            continue
        if tile_canon.endswith("+") and not want_plus and not allow_base_match:
            continue
        art_hits.append((tile, False))
    return exact_hits + art_hits + blank_hits


def pile_picker_selection_matches(
    view: View,
    target_name: str,
    *,
    target_mods: tuple[int, ...] = (0, 0, 0, 0),
    label_exact: bool = False,
    allow_base_match: bool = False,
) -> El | None:
    """Verify the selected card after tapping a pile tile and return the enabled `決定`/`移動` button."""
    from gk.exam import resolve

    modal = pile_picker_modal(view)
    if modal is None:
        return None
    confirm, tiles = modal
    if confirm.state != "primary" or view.find("選択されていません"):
        return None
    target_canon = resolve.card_key(target_name)
    if not target_canon:
        return None
    target_base = target_canon.removesuffix("+")
    tile_top = min(t.y0 for t in tiles)
    known = _known_card_keys()
    preview_cards: list[str] = []
    for e in view.elements:
        if e.centre[1] >= tile_top:
            continue
        if _ref_mods_mismatch(e, target_mods):
            return None
        if (
            e.kind not in ("text", "button", "icon")
            or not e.text
            or _is_pile_picker_title(e)
            or _is_pile_zone_header(e.text)
            or "選択" in norm(e.text)
        ):
            continue
        key = resolve.card_key(e.text)
        if key and key in known:
            preview_cards.append(key)
    if preview_cards:
        unique = set(preview_cards)
        if len(unique) != 1:
            return None
        seen = next(iter(unique))
        if seen == target_canon or (allow_base_match and seen.removesuffix("+") == target_base):
            return confirm
        return None
    return confirm if label_exact else None


def pile_picker_scroll_anchor(
    view: View,
    size: tuple[int, int] | None = None,
) -> tuple[int, int] | None:
    """Derive a scroll point inside the detected pile-picker tile grid."""
    modal = pile_picker_modal(view)
    dims = size or view.size
    if modal is None or not dims or dims[0] <= 0 or dims[1] <= 0:
        return None
    confirm, tiles = modal
    cx = (min(t.x0 for t in tiles) + max(t.x1 for t in tiles)) / 2
    cy = (min(t.y0 for t in tiles) + min(confirm.y0, max(t.y1 for t in tiles))) / 2
    if not (0 < cx < 1 and 0 < cy < 1):
        return None
    return round(cx * dims[0]), round(cy * dims[1])


def pile_picker_scroll_drag(
    view: View,
    *,
    down: bool = True,
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Derive normalized `(start, end)` drag endpoints strictly from detected pile-picker tile bounds."""
    modal = pile_picker_modal(view)
    if modal is None:
        return None
    confirm, tiles = modal
    cx = (min(t.x0 for t in tiles) + max(t.x1 for t in tiles)) / 2
    top_y = min(t.y0 for t in tiles)
    bot_y = min(confirm.y0, max(t.y1 for t in tiles))
    span = bot_y - top_y
    if not (0 < cx < 1 and span > 0):
        return None
    y_hi = top_y + 0.15 * span
    y_lo = bot_y - 0.15 * span
    if not (0 < y_hi < y_lo < 1):
        return None
    return ((cx, y_lo), (cx, y_hi)) if down else ((cx, y_hi), (cx, y_lo))


def hand_and_skip(frame: np.ndarray) -> dict[str, tuple[int, int, int, int]]:
    """Locate the label row and SKIP relative to the inventory controls on this frame."""
    bag = inventory_button(frame)
    if not bag:
        return {}
    h, w = frame.shape[:2]
    x, y = bag
    boxes = {
        "hand": (0, y - round(.152*w), w, round(.078*w)),
        "skip": (x + round(.093*w), y - round(.585*w), round(.119*w), round(.093*w)),
    }
    if any(a < 0 or b < 0 or a+c > w or b+d > h for a, b, c, d in boxes.values()):
        return {}
    return boxes


def skip_plate(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """Isolate the button face inside the bag-relative OCR box, above the moving stage."""
    box = hand_and_skip(frame).get("skip")
    if box is None:
        return None
    x, y, w, h = box
    left, right = round(.06 * w), round(.88 * w)
    return x + left, y, right - left, round(.58 * h)


def _has_interior_digit(frame: np.ndarray, x: int, y: int, a: int, d: int) -> bool:
    """True when the cyan candidate box contains an enclosed bright glyph (white text/rim)."""
    h, w = frame.shape[:2]
    bx, by, bw, bh = x - round(.04*d), y - round(.03*d), a + round(.08*d), round(.38*d)
    if bx < 0 or by < 0 or bx + bw > w or by + bh > h:
        return False
    bright = (frame[by:by + bh, bx:bx + bw, 2] > 195).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(bright)
    border = np.unique(np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]]))
    return any(idx not in border and .35*bh < stats[idx][3] < .85*bh and stats[idx][4] > .02*bh*bw
               for idx in range(1, len(stats)))


def _recover_shield(frame: np.ndarray, w: int, d: int, hx: int, hy: int, hw: int,
                    cyan: np.ndarray) -> list[tuple[int, int, int]]:
    """Recover a single genki shield when stage bars or internal digits split/crowd raw blobs."""
    whole = [(int(x), int(y), int(a)) for x, y, a, b, _ in cyan[1:]
             if x > hx + hw and .16*d < hy - y < .55*d and .26*d < a < .48*d
             and .20*d <= b < .44*d and x + a < w - 1 and _has_interior_digit(frame, int(x), int(y), int(a), d)]
    if len(whole) == 1:
        return whole
    # Animated highlight / white digits ("17") can bisect the shield horizontally into two stacked parts.
    frags = [(int(x), int(y), int(a), int(b)) for x, y, a, b, area in cyan[1:]
             if x > hx + hw and .16*d < hy - y < .55*d and .15*d <= a < .50*d
             and .06*d <= b < .44*d and area >= 20]
    groups: list[tuple[int, int, int, int]] = []
    for x, y, a, b in sorted(frags):
        for gi, (gx, gy, ga, gb) in enumerate(groups):
            x_ov = min(x + a, gx + ga) - max(x, gx)
            y_gap = max(y - (gy + gb), gy - (y + b))
            if x_ov >= .4*min(a, ga) and y_gap <= 2:
                nx0, ny0 = min(x, gx), min(y, gy)
                groups[gi] = (nx0, ny0, max(x + a, gx + ga) - nx0, max(y + b, gy + gb) - ny0)
                break
        else:
            groups.append((x, y, a, b))
    return [(x, y, a) for x, y, a, b in groups
            if .26*d < a < .48*d and .20*d <= b < .44*d and x + a < w - 1 and _has_interior_digit(frame, x, y, a, d)]


def exam_regions(frame: np.ndarray) -> tuple[dict, dict] | None:
    """Read the exam layout from the turn dial, stamina heart, ranking dividers and bag row."""
    clock = dial(frame)
    regions = hand_and_skip(frame)
    if not clock or not regions:
        return None
    cx, cy, d = clock
    h, w = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    _, _, components, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, (25, 125, 143), (88, 255, 255)))
    hearts = [(int(x), int(y), int(a)) for x, y, a, b, area in components[1:]
              if 4*d < x-cx < 5.6*d and 1.04*d < y-cy < 1.65*d
              and .2*d < a < .42*d and .18*d < b < .35*d and area > .4*a*b]
    if len(hearts) != 1:
        return None
    hx, hy, hw = hearts[0]
    digits = {
        "turn": (cx-round(.33*d), cy-round(.35*d), round(.65*d), round(.70*d), 3, 1),
        "hp": (hx+hw+round(.03*d), hy-round(.05*d), round(.5*d), round(.38*d), 3),
    }
    _, _, cyan, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, (80, 80, 170), (105, 255, 255)))
    shields = [(int(x), int(y), int(a)) for x, y, a, b, _ in cyan[1:]
               if x > hx+hw and .16*d < hy-y < .55*d and .26*d < a < .48*d and .05*d < b < .42*d]
    if len(shields) != 1:
        recovered = _recover_shield(frame, w, d, hx, hy, hw, cyan)
        if len(recovered) == 1:
            shields = recovered
    if len(shields) == 1:
        x, y, a = shields[0]
        box = (x-round(.04*d), y-round(.03*d), a+round(.08*d), round(.38*d), 3)
        digits.update(genki=box, genki_inv=(*box, 2))
    regions["mult"] = (cx+round(.5*d), cy-round(.40*d), round(1.13*d), round(1.0*d))
    # The player's column has two bright borders. Derive their height and the start of
    # the ranking strip from the dial, then divide only the space occupied by rivals.
    y0, y1 = cy-round(.47*d), cy+round(.69*d)
    x0 = cx+round(1.53*d)
    if min(y0, x0) < 0 or y1 > h or x0 >= w:
        return None
    white = frame[y0:y1, x0:].min(axis=2) > 232
    edges = np.flatnonzero(white.mean(axis=0) > .8) + x0
    borders = [(int(a), int(b)) for a in edges for b in edges if 1.12*d <= b-a <= 1.3*d]
    if not borders:
        # A five-digit score overlays the bottom part of a ranking border.
        # Require high coverage above the score and one unique column pair.
        coverage = white.mean(axis=0)
        upper = white[:round(.72*len(white))].mean(axis=0)
        visible = np.flatnonzero((coverage > .65) & (upper > .85))
        paired = [(int(a+x0), int(b+x0)) for a in visible for b in visible
                  if 1.15*d <= b-a <= 1.27*d and max(coverage[a], coverage[b]) > .85]
        if paired and max(a for a, _ in paired)-min(a for a, _ in paired) < .1*d:
            borders = paired
    if borders:
        left, right = borders[0]
        y = cy+round(.365*d)
        regions["score"] = (left+round(.04*d), y, min(w-left-round(.04*d), right-left+round(.04*d)), round(.43*d))
        extra = round(.075*d)
        index = 0
        for start, stop in [(x0+extra, left), (right+round(.04*d), w)]:
            n = round((stop-start) / (.725*d))
            for i in range(n):
                a, b = (round(start + k*(stop-start)/n) for k in (i, i+1))
                regions[f"rival{index}"] = (a, y, b-a, round(.42*d))
                index += 1
    if any(a < 0 or b < 0 or a+c > w or b+e > h for a, b, c, e, *_ in (*regions.values(), *digits.values())):
        return None
    return regions, digits


def popup_close(frame: np.ndarray) -> tuple[int, int] | None:
    """Find a dark X on a white disc anywhere. Require both diagonals and white cardinal margins."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    _, _, stats, _ = cv2.connectedComponentsWithStats((gray < 140).astype(np.uint8))
    hits = []
    strong = []
    for x, y, a, b, area in stats[1:]:
        if not (.025*w < a < .055*w and abs(a-b) < .15*a and .15*a*b < area < .55*a*b):
            continue
        cx, cy, r = int(x+a//2), int(y+b//2), int(a)
        if not (r <= cx < w-r and r <= cy < h-r):
            continue
        patch = gray[cy-r:cy+r+1, cx-r:cx+r+1]
        yy, xx = np.ogrid[-r:r+1, -r:r+1]
        margin = patch[(xx*xx+yy*yy < (.82*r)**2) & (xx*xx+yy*yy > (.65*r)**2)]
        lines = np.arange(round(-.38*r), round(.38*r))
        if ((margin > 215).mean() > .85 and (patch[r+lines, r+lines] < 155).mean() > .65
                and (patch[r+lines, r-lines] < 155).mean() > .65):
            hits.append((cx, cy))
            if ((margin>215).mean()>.94 and (patch[r+lines,r+lines]<155).mean()>.92
                    and (patch[r+lines,r-lines]<155).mean()>.92):
                strong.append((cx,cy))
    if len(hits)>1 and len(strong)==1:
        return strong[0]
    return hits[0] if len(hits) == 1 else None
