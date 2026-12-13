"""Replay archived setup evidence when available, plus portable synthetic guards."""
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import memory_thumbnail as mt
from gk.agent import slot20


def test_art_only_shortlists():
    icon = np.random.default_rng(3).integers(0, 256, (64, 64, 3), dtype=np.uint8)
    image = np.zeros((100, 360, 3), dtype=np.uint8)
    image[36:, 180:244] = icon
    tiles = [(0, 0, .5, 1), (.5, 0, 1, 1)]
    assert mt.shortlist(image, tiles, icon) == [tiles[1]]
    assert mt.reference(None, "missing") is None


def test_archived_picker():
    import json
    root = Path(__file__).resolve().parents[3] / "data"
    base = root/"produce/reviews/20261213-sup-after"
    if not base.with_suffix(".jpg").exists():
        pytest.skip("private setup archive absent")
    frame = cv2.imread(str(base.with_suffix(".jpg")))
    band = slot20.list_band(json.loads(base.with_suffix(".json").read_text())["payload"])
    tiles = slot20.grid_tiles(frame, band)
    assert len(tiles) == 6
    assert [mt.selected(frame, t) for t in tiles] == [True] + [False]*5
    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=root)))
    assert mt.shortlist(frame, tiles, mt.reference(run, "オトメゴコロ")) == tiles[:1]
    saved = next((root/"produce/evidence").glob("20261213-110514-*/scene-026.png"), None)
    if saved:
        frame = cv2.imread(str(saved))
        tiles = slot20.grid_tiles(frame, band)
        assert mt.shortlist(frame, tiles, mt.reference(run, "存在感+"))[0] == tiles[5]
        assert mt.selected(frame, tiles[5])
