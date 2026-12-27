"""Order picker inspections by card art. Never authorize a choice using a thumbnail."""
from pathlib import Path
import json

import cv2
import numpy as np


def reference(run, name):
    data = getattr(getattr(getattr(run, "service", None), "cfg", None), "data", None)
    if not data or not name:
        return None
    root = Path(data) / "zukan"
    try:
        cards = json.loads((root / "zukan.json").read_text())["kinds"]["card"]
        card_id = next((c["id"] for c in cards if c.get("name") == name), None)
        if card_id is None and isinstance(name, str) and name.endswith(("+", "＋")):
            base = name.rstrip("+＋")
            if base:
                card_id = next((c["id"] for c in cards if c.get("name") == base), None)
        if card_id is None:
            return None
        return cv2.imread(str(root / "icons" / "card" / f"{card_id:04d}.png"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, cv2.error):
        return None


def shortlist(frame, tiles, icon):
    """Match the skill-card art within each whole memory tile, relative to its height."""
    height, width = frame.shape[:2]
    scores = []
    for tile in tiles:
        x, y, right, bottom = np.rint(np.asarray(tile)*[width, height, width, height]).astype(int)
        crop = frame[y:bottom, x:right]
        if not crop.size:
            continue
        h, w = crop.shape[:2]
        # The small square is in the lower left. Ignore the rank and ability strip.
        area = crop[round(.24*h):, :round(.48*w)]
        best = 0.0
        for ratio in (.64, .67, .69, .71, .73):
            size = round(h*ratio)
            if size < 12 or size > min(area.shape[:2]):
                continue
            ref = cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA)
            score = cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
            best = max(best, float(score.max()))
        if best >= .46:
            scores.append((best, tile))
    return [tile for _, tile in sorted(scores, key=lambda pair: -pair[0])]


def selected(frame, tile):
    from gk.agent.vision import tile_selected

    h, w = frame.shape[:2]
    x, y, right, bottom = np.rint(np.asarray(tile)*[w, h, w, h]).astype(int)
    box = (x, y, right-x, bottom-y)
    return tile_selected(frame, box, margin=max(1, round((bottom-y)*.11)))
