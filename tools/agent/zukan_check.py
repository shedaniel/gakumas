#!/usr/bin/env python3
"""Check a P図鑑 scrape for panels saved against the wrong tile.

For every panel kept with its grid tile (`<n>-tile.png`), compare the tile with the panel's own icon,
shift-tolerantly on blurred colour. A panel that belongs to another tile scores low (under ~0.3); art that had
not loaded yet also scores low-ish, so the worst ones go on a contact sheet to look at. Also flags two
panels in a row with the same text (the scrape kept one panel twice).

  zukan_check.py [pass ...]     default: every pass under data/zukan-raw/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import numpy as np

from gk.agent.zukan import ICON, RAW, other

SHEET = ROOT / "data" / "logs" / "zukan-check.png"


def prep(img: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(cv2.resize(img, (64, 64), interpolation=cv2.INTER_AREA), (5, 5), 0).astype(np.float32)


def score(tile: np.ndarray, panel: np.ndarray) -> float:
    x, y, w, h = ICON
    art = prep(panel[y:y + h, x:x + w])[8:56, 8:56]
    return float(cv2.minMaxLoc(cv2.matchTemplate(prep(tile), art, cv2.TM_CCOEFF_NORMED))[1])


def main() -> None:
    passes = sys.argv[1:] or sorted(p.name for p in RAW.iterdir() if p.is_dir() and not p.name.startswith("."))
    worst = []
    for name in passes:
        panels = sorted(p for p in (RAW / name).glob("*.png") if "-" not in p.stem)
        scores, repeats, prev = [], [], None
        for p in panels:
            img = cv2.imread(str(p))
            if prev is not None and not other(img, prev):
                repeats.append(p.stem)
            prev = img
            if (t := p.with_name(f"{p.stem}-tile.png")).exists():
                s = score(cv2.imread(str(t)), img)
                scores.append(s)
                worst.append((s, name, p))
        low = sum(s < 0.3 for s in scores)
        print(f"{name}: {len(panels)} panels, {len(scores)} with tiles, {low} under 0.3, same text as the one before: {repeats or 'none'}")
    worst.sort(key=lambda w: w[0])
    cells = []
    for s, name, p in worst[:24]:
        x, y, w, h = ICON
        tile = cv2.resize(cv2.imread(str(p.with_name(f"{p.stem}-tile.png"))), (80, 80))
        art = cv2.resize(cv2.imread(str(p))[y:y + h, x:x + w], (80, 80))
        cell = np.vstack([tile, art, np.full((16, 80, 3), 255, np.uint8)])
        cv2.putText(cell, f"{name[:5]} {p.stem} {s:.2f}", (1, 172), cv2.FONT_HERSHEY_PLAIN, 0.6, (0, 0, 0))
        cells.append(cell)
    if cells:
        while len(cells) % 8:
            cells.append(np.full_like(cells[0], 255))
        cv2.imwrite(str(SHEET), np.vstack([np.hstack(cells[i:i + 8]) for i in range(0, len(cells), 8)]))
        print(f"lowest 24 (tile above panel icon): {SHEET}")


main()
