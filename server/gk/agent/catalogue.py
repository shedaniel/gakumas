"""Which P図鑑 entry a tile on screen shows: the catalogue the zukan-read actions publish, as image lookups.

Two stages. A coarse descriptor (the icon's middle at 16x16, blurred, each colour channel normalised, so a
darkened locked tile still looks like its art) ranks every icon by cosine similarity in one matrix
product. The best few are then compared at 48x48 by normalised correlation over small shifts, as a tile
cut from a frame and a catalogue icon cut from a panel are framed a few pixels differently. A locked or
強化なし tile has a glyph or label over its middle, so its middle is left out of that comparison.

A base card and its 強化 (+) version share their art. The + version has an orange "+" at the top right,
which settles the pair either way.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import cv2
import numpy as np

from gk.agent.vision import tile_dimmed
from gk.config import CONFIG

log = logging.getLogger("gk.catalogue")

ROOT = CONFIG.data / "zukan"
COARSE = 16
FINE = 48
SHIFT = 3  # px at FINE size
SHORTLIST = 8
MATCH = 0.6  # fine score below which a tile is left unnamed


def _crop(img: np.ndarray) -> np.ndarray:
    """The icon without its outer frame: the middle 84%."""
    h, w = img.shape[:2]
    m = int(round(0.08 * min(h, w)))
    return img[m:h - m, m:w - m]


def _norm(a: np.ndarray) -> np.ndarray:
    a = a.astype(np.float32).reshape(-1, 3)
    a -= a.mean(axis=0, keepdims=True)
    a /= a.std(axis=0, keepdims=True) + 1e-3
    return a


COARSE_RING = np.ones((COARSE, COARSE), bool)
COARSE_RING[4:12, 3:13] = False  # where a lock or 強化なし sits
RING = cv2.resize(COARSE_RING.astype(np.uint8), (FINE, FINE), interpolation=cv2.INTER_NEAREST).astype(bool)


def coarse(img: np.ndarray, ring: bool = False) -> np.ndarray:
    small = cv2.resize(cv2.GaussianBlur(_crop(img), (5, 5), 0), (COARSE, COARSE), interpolation=cv2.INTER_AREA)
    v = _norm(small[COARSE_RING] if ring else small.reshape(-1, 3)).ravel()
    return v / (np.linalg.norm(v) + 1e-6)


def fine(img: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.GaussianBlur(_crop(img), (3, 3), 0), (FINE + 2 * SHIFT, FINE + 2 * SHIFT),
                      interpolation=cv2.INTER_AREA).astype(np.float32)


MASK = cv2.merge([RING.astype(np.float32)] * 3)


def fine_score(query: np.ndarray, ref: np.ndarray, ring: bool) -> float:
    """Best normalised correlation of the query's middle against the reference over ±SHIFT px."""
    q = query[SHIFT:SHIFT + FINE, SHIFT:SHIFT + FINE]
    r = cv2.matchTemplate(ref, q, cv2.TM_CCOEFF_NORMED, mask=MASK if ring else None)
    return float(np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0).max())


def plus_badge(img: np.ndarray) -> float:
    """How much of the top-right corner is the orange "+" of a 強化 card (0..1)."""
    h, w = img.shape[:2]
    corner = cv2.cvtColor(img[int(0.02 * h):int(0.2 * h), int(0.78 * w):int(0.98 * w)], cv2.COLOR_BGR2HSV)
    orange = (corner[:, :, 0] >= 2) & (corner[:, :, 0] <= 16) & (corner[:, :, 1] > 140) & (corner[:, :, 2] > 180)
    return float(orange.mean())


class Catalogue:
    """The published catalogue, reloaded when zukan.json changes. `match(tile)` names a tile crop."""

    def __init__(self, root: Path = ROOT):
        self.root = root
        self.mtime = 0.0
        self.entries: list[dict] = []
        self.coarse = self.coarse_ring = np.zeros((0, 1), np.float32)
        self.fine: list[np.ndarray] = []
        self.lock = threading.Lock()

    def refresh(self) -> None:
        path = self.root / "zukan.json"
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            return
        if mtime == self.mtime:
            return
        with self.lock:
            entries, vecs, rings, fines = [], [], [], []
            for kind, items in json.loads(path.read_text())["kinds"].items():
                for e in items:
                    img = cv2.imread(str(self.root / e["icon"]))
                    if img is None:
                        continue
                    entries.append({"kind": kind, "id": e["id"], "name": e["name"],
                                    "upgraded": bool(e.get("upgraded"))})
                    vecs.append(coarse(img))
                    rings.append(coarse(img, ring=True))
                    fines.append(fine(img))
            self.entries, self.fine = entries, fines
            self.coarse, self.coarse_ring = np.array(vecs, np.float32), np.array(rings, np.float32)
            self.mtime = mtime
            log.info("catalogue: %d icons", len(entries))

    def match(self, tile: np.ndarray) -> tuple[dict, float] | None:
        """The entry a tile crop shows and the fine score, or None below MATCH."""
        if not self.entries or min(tile.shape[:2]) < 24:
            return None
        ring = tile_dimmed(tile)  # its middle is covered: compare the art around it
        sims = (self.coarse_ring if ring else self.coarse) @ coarse(tile, ring)
        shortlist = np.argsort(-sims)[:SHORTLIST]
        q = fine(tile)
        scored = sorted(((fine_score(q, self.fine[i], ring), int(i)) for i in shortlist), reverse=True)
        score, best = scored[0]
        if score < MATCH:
            return None
        e = self.entries[best]
        if e["kind"] == "card":  # same art, base or +: the badge decides
            twin_name = e["name"][:-1] if e["upgraded"] else e["name"] + "+"
            twin = next((i for _, i in scored if self.entries[i]["name"] == twin_name), None)
            if twin is not None and (plus_badge(tile) > 0.04) != e["upgraded"]:
                e = self.entries[twin]
        return e, score
