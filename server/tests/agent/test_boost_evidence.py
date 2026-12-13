"""Archived two-control setup and negative controls. Coordinates only position fixtures."""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from gk.agent.boost_evidence import gray_ticks_off
from gk.agent.scene import El

HERE = Path(__file__).parent / "fixtures" / "setup"


@pytest.fixture
def setup(tmp_path):
    controls = [El(e["kind"], tuple(e["box"]), e["text"])
                for e in json.loads((HERE/"step4-confirm.json").read_text())["elements"]
                if e.get("text") == "使う"]
    image = np.zeros((960, 540, 3), dtype=np.uint8)
    image[665:760, 370:530] = cv2.imread(str(HERE/"boost-gray.png"))
    return tmp_path/"frame.png", image, controls


def test_archived_and_shifted(setup):
    path, image, controls = setup
    for scale, offset in [(1, 0), (2, -69)]:
        moved = np.roll(image, offset, axis=0)
        for e in controls:
            x, y, w, h = e.box
            e.box = x, y+offset/960, w, h
        cv2.imwrite(str(path), cv2.resize(moved, None, fx=scale, fy=scale))
        assert gray_ticks_off(path, controls)


@pytest.mark.parametrize("x", [390, 456])
@pytest.mark.parametrize("issue", ["colored", "missing", "blank", "active", "badge", "duplicate"])
def test_uncertain_or_active(setup, x, issue):
    path, image, controls = setup
    tick = image[725:745, x:x+20]
    element = controls[int(x == 456)]
    if issue == "colored":
        tick[tick.max(axis=2)<230] = [46, 136, 238]
    elif issue == "missing":
        tick[:] = 0
    elif issue == "blank":
        tick[:] = 201
    elif issue == "active":
        element.state = "selected"
    elif issue == "badge":
        element.badge = True
    else:
        controls[1] = controls[0]
    cv2.imwrite(str(path), image)
    assert not gray_ticks_off(path, controls)
