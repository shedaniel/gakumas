"""Tests for Catalogue LRU crop cache, batched coarse matmul, and cv2 thread configuration."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import catalogue as cat_mod, ocrserver, perception
from gk.agent.catalogue import Catalogue, MATCH, SHORTLIST, _unit, fine, fine_score, masks, plus_badge, small
from gk.agent.vision import tile_dimmed


def _make_icon(seed: int, *, plus: bool = False, size: int = 64) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = rng.integers(30, 220, size=(size // 4, size // 4, 3), dtype=np.uint8)
    img = cv2.resize(base, (size, size), interpolation=cv2.INTER_CUBIC)
    if plus:
        # Bright orange "+" patch in the top-right corner matching plus_badge HSV thresholds.
        h, w = img.shape[:2]
        img[int(0.03 * h):int(0.19 * h), int(0.80 * w):int(0.96 * w)] = (20, 120, 250)  # BGR orange
    return img


def _build_zukan(root: Path) -> tuple[Path, dict[str, np.ndarray]]:
    root.mkdir(parents=True, exist_ok=True)
    icons: dict[str, np.ndarray] = {}
    card_base = _make_icon(101, plus=False)
    card_plus = _make_icon(101, plus=True)
    card_other = _make_icon(202, plus=False)
    item_a = _make_icon(303, plus=False)
    item_b = _make_icon(404, plus=False)

    specs = [
        ("card", "c1", "星屑ステップ", False, "c1.png", card_base),
        ("card", "c1p", "星屑ステップ+", True, "c1p.png", card_plus),
        ("card", "c2", "輝きの約束", False, "c2.png", card_other),
        ("item", "i1", "初星バッジ", False, "i1.png", item_a),
        ("item", "i2", "学園手帳", False, "i2.png", item_b),
    ]
    kinds: dict[str, list[dict]] = {"card": [], "item": []}
    for kind, eid, name, upgraded, fname, img in specs:
        cv2.imwrite(str(root / fname), img)
        icons[name] = img
        kinds[kind].append({"id": eid, "name": name, "upgraded": upgraded, "icon": fname})
    (root / "zukan.json").write_text(json.dumps({"kinds": kinds}, ensure_ascii=False))
    return root, icons


def _reference_match(cat: Catalogue, tile: np.ndarray, visible: float = 1.0, least: float = MATCH):
    """Uncached, unbatched reference implementation of Catalogue.match."""
    if not cat.entries or min(tile.shape[:2]) < 24:
        return None
    ring = tile_dimmed(tile[:max(24, int(visible * tile.shape[0]))])
    cells, mask = masks(ring, visible)
    if cells.all():
        refs = cat.coarse
    elif ring and visible >= 1:
        refs = cat.coarse_ring
    else:
        refs = _unit(cat.small[:, cells])
    sims = refs @ _unit(small(tile)[cells])
    shortlist = np.argsort(-sims)[:SHORTLIST]
    q = fine(tile)
    scored = sorted(((fine_score(q, cat.fine[i], mask), int(i)) for i in shortlist), reverse=True)
    score, best = scored[0]
    if score < least:
        return None
    e = cat.entries[best]
    if e["kind"] == "card":
        twin_name = e["name"][:-1] if e["upgraded"] else e["name"] + "+"
        twin = next((i for _, i in scored if cat.entries[i]["name"] == twin_name), None)
        if twin is not None and visible >= 0.3 and (plus_badge(tile) > 0.04) != e["upgraded"]:
            e = cat.entries[twin]
    return e, score


def test_catalogue_match_many_parity_and_cache_hits(tmp_path, monkeypatch):
    root, icons = _build_zukan(tmp_path / "zukan")
    cat = Catalogue(root)
    cat.refresh()

    # Construct varied crops: normal, '+' upgraded, dimmed middle, partial visible, small, duplicate, high least.
    dimmed = icons["初星バッジ"].copy()
    dimmed[16:48, 12:52] = (dimmed[16:48, 12:52].astype(np.float32) * 0.25).astype(np.uint8)
    tiny = np.zeros((16, 16, 3), np.uint8)

    batch = [
        (icons["星屑ステップ"], 1.0, MATCH),
        (icons["星屑ステップ+"], 1.0, MATCH),
        (icons["輝きの約束"], 1.0, MATCH),
        (icons["星屑ステップ"], 1.0, MATCH),  # duplicate within same batch
        (icons["星屑ステップ"], 1.0, 1.01),   # same crop, stricter least -> None
        (dimmed, 1.0, 0.45),
        (icons["学園手帳"], 0.65, 0.45),
        (icons["星屑ステップ+"], 0.25, 0.45),  # visible < 0.3 skips plus_badge check
        (tiny, 1.0, MATCH),
    ]

    expected = [_reference_match(cat, c, v, l) for c, v, l in batch]

    finish_calls = 0
    orig_finish = cat._finish_match

    def spy_finish(*args, **kwargs):
        nonlocal finish_calls
        finish_calls += 1
        return orig_finish(*args, **kwargs)

    monkeypatch.setattr(cat, "_finish_match", spy_finish)

    # Cold batched pass: deduplicates the repeated crop and matches reference bit-for-bit.
    cold = cat.match_many(batch)
    assert cold == expected
    assert cold[0][0]["name"] == "星屑ステップ"
    assert cold[1][0]["name"] == "星屑ステップ+"
    assert cold[4] is None
    assert cold[8] is None
    assert cat.last_misses == 7  # 9 items - 1 tiny - 1 in-batch duplicate
    assert finish_calls == 7

    # Warm pass: 100% cache hits, zero _finish_match calls, identical results.
    warm = cat.match_many(batch)
    assert warm == expected
    assert cat.last_misses == 0
    assert finish_calls == 7

    # Single-crop match() also hits the cache.
    single = cat.match(icons["星屑ステップ+"], 1.0, MATCH)
    assert single == expected[1]
    assert cat.last_misses == 0
    assert finish_calls == 7


def test_catalogue_lru_eviction_preserves_batch_hits_and_clears_on_refresh(tmp_path):
    root, icons = _build_zukan(tmp_path / "zukan")
    cat = Catalogue(root)
    cat.CACHE_SIZE = 3
    cat.refresh()

    # Fill cache with 3 entries.
    c1, c2, c3, c4, c5 = (
        icons["星屑ステップ"],
        icons["星屑ステップ+"],
        icons["輝きの約束"],
        icons["初星バッジ"],
        icons["学園手帳"],
    )
    first = cat.match_many([(c1, 1.0, MATCH), (c2, 1.0, MATCH), (c3, 1.0, MATCH)])
    assert cat.last_misses == 3
    assert len(cat._cache) == 3

    # Query c1 (oldest, hit) alongside two new crops c4, c5 that exceed CACHE_SIZE=3.
    second = cat.match_many([(c4, 1.0, MATCH), (c5, 1.0, MATCH), (c1, 1.0, MATCH)])
    assert cat.last_misses == 2
    assert len(cat._cache) == 3
    assert second[2] == first[0]

    # Updating zukan.json mtime must invalidate the cache on refresh().
    zjson = root / "zukan.json"
    st = zjson.stat()
    os.utime(zjson, (st.st_atime + 5, st.st_mtime + 5))
    cat.refresh()
    assert len(cat._cache) == 0


def test_perception_name_tiles_uses_batched_catalogue(tmp_path):
    root, icons = _build_zukan(tmp_path / "zukan")
    cat = Catalogue(root)
    frame = np.zeros((200, 200, 3), np.uint8)
    frame[10:74, 10:74] = icons["星屑ステップ"]
    frame[10:74, 90:154] = icons["星屑ステップ+"]
    frame[90:154, 10:74] = icons["初星バッジ"]

    watcher = object.__new__(perception.Perception)
    watcher.catalogue = cat
    scene = {
        "elements": [
            {"kind": "tile", "box": [10 / 200, 10 / 200, 64 / 200, 64 / 200]},
            {"kind": "tile", "box": [90 / 200, 10 / 200, 64 / 200, 64 / 200]},
        ]
    }
    found = [("item", (10, 90, 64, 64), 0.91)]
    watcher.name_tiles(frame, scene, found)

    by_name = {e.get("text"): e for e in scene["elements"]}
    assert set(by_name) == {"星屑ステップ", "星屑ステップ+", "初星バッジ"}
    assert by_name["初星バッジ"]["detected"] == 0.91
    assert cat.last_misses == 3

    # Repeating on the same frame hits the LRU cache with 0 misses.
    scene2 = {
        "elements": [
            {"kind": "tile", "box": [10 / 200, 10 / 200, 64 / 200, 64 / 200]},
            {"kind": "tile", "box": [90 / 200, 10 / 200, 64 / 200, 64 / 200]},
        ]
    }
    watcher.name_tiles(frame, scene2, found)
    assert scene2 == scene
    assert cat.last_misses == 0


def test_startup_sets_cv2_num_threads(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(cv2, "setNumThreads", lambda n: calls.append(n))

    class Stop(Exception):
        pass

    monkeypatch.setattr(perception.asyncio, "run", lambda coro: (coro.close(), (_ for _ in ()).throw(Stop)))
    monkeypatch.setattr(perception, "Perception", lambda cfg: SimpleNamespace(run=lambda: (x for x in ())))
    with pytest.raises(Stop):
        perception.main()
    assert calls == [2]

    calls.clear()
    monkeypatch.setattr(ocrserver.uvicorn, "run", lambda *a, **kw: (_ for _ in ()).throw(Stop))
    with pytest.raises(Stop):
        ocrserver.main()
    assert calls == [2]
