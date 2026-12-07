#!/usr/bin/env python3
"""Build the cost-digit templates (server/gk/agent/refs/card/digit-*.png) from the P図鑑 catalogue.

The heart cost on a card icon is white digits on a gradient heart, which OCR reads about half the time.
This reads every heart with OCR (GK_OCR_URL, or locally), keeps the readings that are a clean "-N" with
one glyph per character, and averages each character's glyphs into a template. cards.cost_value then
classifies hearts by template. Rerun after a game update changes the font.

  digits.py
"""
import json
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import numpy as np

from gk.agent.cards import GLYPH, HEART, glyphs
from gk.agent.reader import Reader

ZUKAN = ROOT / "data" / "zukan"
OUT = ROOT / "server" / "gk" / "agent" / "refs" / "card"


def for_ocr(crop: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    white = ((hsv[:, :, 2] > 225) & (hsv[:, :, 1] < 45)).astype(np.uint8) * 255
    img = 255 - cv2.resize(white, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(cv2.copyMakeBorder(img, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR)


def main() -> None:
    reader = Reader(os.environ.get("GK_OCR_URL"))
    cards = json.loads((ZUKAN / "zukan.json").read_text())["kinds"]["card"]
    x, y, w, h = HEART

    def one(e: dict):
        icon = cv2.imread(str(ZUKAN / e["panel"]))[12:120, 11:121]
        heart = icon[y:y + h, x:x + w]
        text = "".join(el.get("text", "") for el in reader(for_ocr(heart))["elements"])
        return text, glyphs(heart, digits_only=True)

    samples: dict[str, list[np.ndarray]] = defaultdict(list)
    with ThreadPoolExecutor(2) as pool:
        for text, gs in pool.map(one, cards):
            digits = text.lstrip("-")
            if re.fullmatch(r"-?\d{1,2}", text) and len(gs) == len(digits):
                for ch, g in zip(digits, gs):
                    samples[ch].append(g.astype(np.float32))
    for ch, gs in sorted(samples.items()):
        cv2.imwrite(str(OUT / f"digit-{ch}.png"), np.mean(gs, axis=0).round().astype(np.uint8))
        print(f"{ch}: {len(gs)} samples")
    missing = [c for c in "0123456789" if c not in samples]
    print("missing:", missing or "none", f"(glyph size {GLYPH})")


main()
