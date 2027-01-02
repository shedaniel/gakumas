"""Order picker inspections by card art. Never authorize a choice using a thumbnail."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
import json

import cv2
import numpy as np

from gk.agent.scene import norm

_ZUKAN_CACHE: dict[tuple[str, int, int], list[dict]] = {}
_SHORTLIST_MIN_SCORE = 0.46
_TEMPLATE_RATIOS = (0.64, 0.67, 0.69, 0.71, 0.73)


def _zukan_cards(zukan_path: Path) -> list[dict]:
    st = zukan_path.stat()
    key = (str(zukan_path), st.st_mtime_ns, st.st_size)
    cached = _ZUKAN_CACHE.get(key)
    if cached is not None:
        return cached
    cards = json.loads(zukan_path.read_text())["kinds"]["card"]
    if not isinstance(cards, list):
        return []
    _ZUKAN_CACHE[key] = cards
    return cards


def _lookup_card_id(cards: list[dict], icons_dir: Path, name: str) -> int | None:
    """Resolve `name` to an existing card icon id: exact, normalized, then shared OCR canonical match."""
    available: list[tuple[int, str]] = []
    for c in cards:
        cid = c.get("id")
        cname = c.get("name")
        if isinstance(cid, int) and isinstance(cname, str) and cname:
            if (icons_dir / f"{cid:04d}.png").is_file():
                available.append((cid, cname))
    if not available:
        return None
    for cid, cname in available:
        if cname == name:
            return cid
    want_norm = norm(name)
    if want_norm:
        for cid, cname in available:
            if norm(cname) == want_norm:
                return cid
    try:
        from gk.agent import ocr_norm

        matched = ocr_norm.match_canonical(
            name,
            [cname for _, cname in available],
            min_similarity=0.80,
            min_margin=0.08,
            exact_digits=True,
            preserve_plus=True,
        )
        if matched is not None:
            for cid, cname in available:
                if cname == matched:
                    return cid
    except (ImportError, RuntimeError):
        pass
    return None


def reference(run, name):
    data = getattr(getattr(getattr(run, "service", None), "cfg", None), "data", None)
    if not data or not name or not isinstance(name, str):
        return None
    root = Path(data) / "zukan"
    icons_dir = root / "icons" / "card"
    try:
        cards = _zukan_cards(root / "zukan.json")
        card_id = _lookup_card_id(cards, icons_dir, name)
        if card_id is None and name.endswith(("+", "＋")):
            base = name.rstrip("+＋")
            if base:
                card_id = _lookup_card_id(cards, icons_dir, base)
        if card_id is None:
            return None
        return cv2.imread(str(icons_dir / f"{card_id:04d}.png"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, cv2.error):
        return None


def _tile_match_score(
    area: np.ndarray,
    icon_idx: int,
    icon: np.ndarray,
    tile_h: int,
    resized_cache: dict[tuple[int, int], np.ndarray],
) -> float:
    best = 0.0
    max_side = min(area.shape[:2])
    for ratio in _TEMPLATE_RATIOS:
        size = round(tile_h * ratio)
        if size < 12 or size > max_side:
            continue
        key = (icon_idx, size)
        ref = resized_cache.get(key)
        if ref is None:
            ref = cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA)
            resized_cache[key] = ref
        score = cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(score.max()))
    return best


def shortlist_any(frame: np.ndarray, tiles: Sequence, icons: Sequence[np.ndarray]) -> list:
    """Match any target skill-card art within each whole memory tile, ordered by best descending score."""
    valid_icons = [ic for ic in icons if ic is not None and getattr(ic, "size", 0)]
    if not valid_icons:
        return list(tiles)
    height, width = frame.shape[:2]
    resized_cache: dict[tuple[int, int], np.ndarray] = {}
    scores = []
    for tile in tiles:
        x, y, right, bottom = np.rint(np.asarray(tile) * [width, height, width, height]).astype(int)
        crop = frame[y:bottom, x:right]
        if not crop.size:
            continue
        h, w = crop.shape[:2]
        # The small square is in the lower left. Ignore the rank and ability strip.
        area = crop[round(0.24 * h):, :round(0.48 * w)]
        if not area.size:
            continue
        best = max(_tile_match_score(area, idx, icon, h, resized_cache) for idx, icon in enumerate(valid_icons))
        if best >= _SHORTLIST_MIN_SCORE:
            scores.append((best, tile))
    return [tile for _, tile in sorted(scores, key=lambda pair: -pair[0])]


def shortlist(frame, tiles, icon):
    """Match the skill-card art within each whole memory tile, relative to its height."""
    return shortlist_any(frame, tiles, (icon,))


def selected(frame, tile):
    from gk.agent.vision import tile_selected

    h, w = frame.shape[:2]
    x, y, right, bottom = np.rint(np.asarray(tile)*[w, h, w, h]).astype(int)
    box = (x, y, right-x, bottom-y)
    return tile_selected(frame, box, margin=max(1, round((bottom-y)*.11)))
