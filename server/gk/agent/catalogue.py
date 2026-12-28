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

from collections import OrderedDict
from collections.abc import Sequence
import hashlib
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


def small(img: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.GaussianBlur(_crop(img), (5, 5), 0), (COARSE, COARSE),
                      interpolation=cv2.INTER_AREA).astype(np.float32)


def fine(img: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.GaussianBlur(_crop(img), (3, 3), 0), (FINE + 2 * SHIFT, FINE + 2 * SHIFT),
                      interpolation=cv2.INTER_AREA).astype(np.float32)


def masks(ring: bool, visible: float) -> tuple[np.ndarray, np.ndarray | None]:
    """Which cells of the coarse grid, and which pixels of the fine one, to compare: all of them, less the
    middle of a dimmed tile and the rows below what is in view (`visible`, a fraction of the height)."""
    m = COARSE_RING.copy() if ring else np.ones((COARSE, COARSE), bool)
    rows = (visible - 0.08) / 0.84  # in the cropped icon
    if rows < 1:
        m[max(1, int(rows * COARSE)):] = False
    if m.all():
        return m, None
    f = cv2.resize(m.astype(np.uint8), (FINE, FINE), interpolation=cv2.INTER_NEAREST).astype(np.float32)
    return m, cv2.merge([f] * 3)


def _unit(a: np.ndarray) -> np.ndarray:
    """Per-icon, per-channel normalised cells (..., cells, 3), flattened to unit vectors."""
    a = a - a.mean(axis=-2, keepdims=True)
    a = a / (a.std(axis=-2, keepdims=True) + 1e-3)
    a = a.reshape(*a.shape[:-2], -1)
    return a / (np.linalg.norm(a, axis=-1, keepdims=True) + 1e-6)


def fine_score(query: np.ndarray, ref: np.ndarray, mask: np.ndarray | None) -> float:
    """Best normalised correlation of the query's middle against the reference over ±SHIFT px."""
    q = query[SHIFT:SHIFT + FINE, SHIFT:SHIFT + FINE]
    r = cv2.matchTemplate(ref, q, cv2.TM_CCOEFF_NORMED, mask=mask)
    return float(np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0).max())


def plus_badge(img: np.ndarray) -> float:
    """How much of the top-right corner is the orange "+" of a 強化 card (0..1)."""
    h, w = img.shape[:2]
    corner = cv2.cvtColor(img[int(0.02 * h):int(0.2 * h), int(0.78 * w):int(0.98 * w)], cv2.COLOR_BGR2HSV)
    orange = (corner[:, :, 0] >= 2) & (corner[:, :, 0] <= 16) & (corner[:, :, 1] > 140) & (corner[:, :, 2] > 180)
    return float(orange.mean())


class Catalogue:
    """The published catalogue, reloaded when zukan.json changes. `match(tile)` names a tile crop."""

    CACHE_SIZE = 2048

    def __init__(self, root: Path = ROOT):
        self.root = root
        self.mtime = 0.0
        self.entries: list[dict] = []
        self.small = np.zeros((0, COARSE, COARSE, 3), np.float32)
        self.coarse = self.coarse_ring = np.zeros((0, 1), np.float32)
        self.fine: list[np.ndarray] = []
        self.lock = threading.Lock()
        self._cache: OrderedDict[tuple[bytes, float, float], tuple[dict, float] | None] = OrderedDict()
        self._cache_lock = threading.Lock()
        self.last_misses = 0

    @staticmethod
    def _crop_key(tile: np.ndarray) -> bytes:
        h = hashlib.blake2b(digest_size=16)
        h.update(f"{tile.shape}:{tile.dtype.str}:".encode())
        h.update(memoryview(np.ascontiguousarray(tile)))
        return h.digest()

    def refresh(self) -> None:
        path = self.root / "zukan.json"
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            return
        if mtime == self.mtime:
            return
        with self.lock:
            entries, smalls, fines = [], [], []
            for kind, items in json.loads(path.read_text())["kinds"].items():
                for e in items:
                    img = cv2.imread(str(self.root / e["icon"]))
                    if img is None:
                        continue
                    entries.append({"kind": kind, "id": e["id"], "name": e["name"],
                                    "upgraded": bool(e.get("upgraded"))})
                    smalls.append(small(img))
                    fines.append(fine(img))
            self.entries, self.fine, self.small = entries, fines, np.array(smalls, np.float32)
            self.coarse = _unit(self.small.reshape(len(entries), -1, 3))
            self.coarse_ring = _unit(self.small[:, COARSE_RING])
            self.mtime = mtime
            with self._cache_lock:
                self._cache.clear()
            log.info("catalogue: %d icons", len(entries))

    def _finish_match(
        self,
        tile: np.ndarray,
        visible: float,
        least: float,
        sims: np.ndarray,
        mask: np.ndarray | None,
    ) -> tuple[dict, float] | None:
        shortlist = np.argsort(-sims)[:SHORTLIST]
        q = fine(tile)
        scored = sorted(((fine_score(q, self.fine[i], mask), int(i)) for i in shortlist), reverse=True)
        score, best = scored[0]
        if score < least:
            return None
        e = self.entries[best]
        if e["kind"] == "card":  # same art, base or +: the badge decides
            twin_name = e["name"][:-1] if e["upgraded"] else e["name"] + "+"
            twin = next((i for _, i in scored if self.entries[i]["name"] == twin_name), None)
            if twin is not None and visible >= 0.3 and (plus_badge(tile) > 0.04) != e["upgraded"]:
                e = self.entries[twin]
        return e, score

    def match_many(
        self,
        items: Sequence[tuple[np.ndarray, float, float]],
    ) -> list[tuple[dict, float] | None]:
        """Match a batch of `(tile, visible, least)` crops with an LRU crop cache and batched coarse matmul."""
        if not items or not self.entries:
            self.last_misses = 0
            return [None] * len(items)

        results: list[tuple[dict, float] | None] = [None] * len(items)
        resolved: dict[tuple[bytes, float, float], tuple[dict, float] | None] = {}
        item_keys: list[tuple[bytes, float, float] | None] = [None] * len(items)
        miss_order: list[tuple[tuple[bytes, float, float], np.ndarray, float, float]] = []
        seen_misses: set[tuple[bytes, float, float]] = set()

        with self._cache_lock:
            for idx, (tile, visible, least) in enumerate(items):
                if min(tile.shape[:2]) < 24:
                    continue
                key = (self._crop_key(tile), float(visible), float(least))
                item_keys[idx] = key
                if key in self._cache:
                    self._cache.move_to_end(key)
                    resolved[key] = self._cache[key]
                elif key not in seen_misses:
                    seen_misses.add(key)
                    miss_order.append((key, tile, float(visible), float(least)))

        self.last_misses = len(miss_order)
        if miss_order:
            groups: dict[
                str | bytes,
                tuple[np.ndarray, list[tuple[tuple[bytes, float, float], np.ndarray, float, float, np.ndarray, np.ndarray | None]]],
            ] = {}
            for key, tile, visible, least in miss_order:
                ring = tile_dimmed(tile[:max(24, int(visible * tile.shape[0]))])
                cells, mask = masks(ring, visible)
                if cells.all():
                    gkey: str | bytes = "full"
                    refs = self.coarse
                elif ring and visible >= 1:
                    gkey = "ring"
                    refs = self.coarse_ring
                else:
                    gkey = cells.tobytes()
                    refs = groups[gkey][0] if gkey in groups else _unit(self.small[:, cells])
                q_vec = _unit(small(tile)[cells])
                if gkey not in groups:
                    groups[gkey] = (refs, [])
                groups[gkey][1].append((key, tile, visible, least, q_vec, mask))

            new_entries: list[tuple[tuple[bytes, float, float], tuple[dict, float] | None]] = []
            for refs, members in groups.values():
                if len(members) == 1:
                    sims_list = [refs @ members[0][4]]
                else:
                    queries = np.stack([m[4] for m in members], axis=0)
                    sims_list = queries @ refs.T
                for (key, tile, visible, least, _, mask), sims in zip(members, sims_list):
                    val = self._finish_match(tile, visible, least, sims, mask)
                    resolved[key] = val
                    new_entries.append((key, val))

            with self._cache_lock:
                for key, val in new_entries:
                    self._cache[key] = val
                    self._cache.move_to_end(key)
                while len(self._cache) > self.CACHE_SIZE:
                    self._cache.popitem(last=False)

        for idx, key in enumerate(item_keys):
            if key is not None:
                results[idx] = resolved[key]
        return results

    def match(self, tile: np.ndarray, visible: float = 1.0, least: float = MATCH) -> tuple[dict, float] | None:
        """The entry a square tile crop shows and the fine score, or None below MATCH. With `visible` < 1
        only the top part of the crop is the icon (something covers its foot); the rest is ignored. `least`:
        the lowest score to name, lower when a detector has already said this is an icon."""
        return self.match_many([(tile, visible, least)])[0]
