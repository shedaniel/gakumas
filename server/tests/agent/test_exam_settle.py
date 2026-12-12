"""Repeated Produce HUD observations, with saved frames and no live input."""
import asyncio
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import road
from gk.config import CONFIG


def saved(name):
    path = CONFIG.data / "produce/reviews" / f"20261212-reopen-{name}.jpg"
    if not path.is_file():
        pytest.skip("requires archive " + name)
    return cv2.imread(str(path))


@pytest.mark.parametrize("name,ocr,expected", [("w10t7", None, 4), ("w10t4dial", None, 7),
                                                ("w10prep", None, None), ("w10prep", "10", 10),
                                                ("w10t2", None, None)])
def test_exam_uses_detected_glyph_on_single_counter_omission(monkeypatch, name, ocr, expected):
    frame = saved(name)

    async def regions(r, f, rois):
        out = {k: [] for k in rois}
        if "turn" in rois and ocr is not None:
            out["turn"] = [{"text": ocr, "box": rois["turn"][:4]}]
        return out
    monkeypatch.setattr(road, "ocr_regions", regions)
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame), road_produce=True)
    assert asyncio.run(road.read_hud(run, []))["turns_left"] == expected
