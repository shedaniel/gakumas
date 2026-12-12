"""The 所持スキルカード / 所持Pアイテム grid/list toggle, found from the panel's own tab bar in the frame.

Fixtures (`fixtures/piles/`) are rows 560-820 of real 540x960 frames, the original pixels: the toggle pill and the
スキルカード ✦ Pアイテム tab bar under it. OCR read the grid glyph as 品 in `grid-ocr-pin` and missed it in
`grid-no-text`. `battle` is the same band of a lesson battle, with no panel. No OCR models are needed: the tab bar
elements are given as the recogniser builds them (boxes from the saved scenes, shifted into the crop).
"""
from pathlib import Path

import cv2
import numpy as np
import pytest

from gk.agent import vision
from gk.agent.vision import Element, Frame, Recogniser, find_view_toggle

FIX = Path(__file__).parent / "fixtures" / "piles"
TABS = [Element("button", (20, 197, 265, 56), "スキルカード(16)"), Element("button", (285, 197, 236, 56), "Pアイテム")]
CASES = {"grid-ocr-pin": "view-grid", "grid-no-text": "view-grid", "grid-png": "view-grid",
         "list": "view-list", "list-pitems": "view-list"}


def frame(name: str) -> np.ndarray:
    img = cv2.imread(str(FIX / f"{name}.png"))
    assert img is not None, name
    return img


def centre(box):
    return box[0] + box[2] / 2, box[1] + box[3] / 2


@pytest.mark.parametrize("name", sorted(CASES))
def test_finds_the_toggle_and_the_current_layout(name):
    t = find_view_toggle(Frame(frame(name)), TABS)
    assert t is not None and t.kind == "icon" and t.text == CASES[name]
    # On the pill (x 454-522, y 150-180 in the crop): right of the Pアイテム tab's middle, just above the bar.
    cx, cy = centre(t.box)
    assert 465 < cx < 510 and 155 < cy < 175
    assert t.box[2] > 0 and t.box[3] > 0


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("change", ["darker", "brighter", "jpeg", "blur"])
def test_survives_capture_changes(name, change):
    img = frame(name)
    img = {"darker": lambda: cv2.convertScaleAbs(img, alpha=0.85),
           "brighter": lambda: cv2.convertScaleAbs(img, alpha=1.0, beta=15),
           "jpeg": lambda: cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 60])[1], 1),
           "blur": lambda: cv2.GaussianBlur(img, (3, 3), 0)}[change]()
    t = find_view_toggle(Frame(img), TABS)
    assert t is not None and t.text == CASES[name]


@pytest.mark.parametrize("name", sorted(CASES))
def test_needs_the_glyph_and_the_whole_tab_bar(name):
    img = frame(name)
    blank = img.copy()
    blank[152:178, 470:505] = 255  # the pill without its glyph
    assert find_view_toggle(Frame(blank), TABS) is None
    assert find_view_toggle(Frame(img), []) is None
    assert find_view_toggle(Frame(img), TABS[1:]) is None  # Pアイテム alone is not the panel's tab bar


def test_nothing_on_a_battle_frame():
    assert find_view_toggle(Frame(frame("battle")), TABS) is None


def test_the_recogniser_replaces_the_ocr_misread(monkeypatch):
    """OCR's 品 button on the pill gives way to the toggle icon; the tabs stay."""
    pin = Element("text", (466, 152, 42, 26), "品", 0.8)
    reader = Recogniser.__new__(Recogniser)
    reader.ocr = lambda bgr: [Element("text", (60, 210, 120, 28), "スキルカード(16)", 0.99),
                              Element("text", (360, 210, 90, 28), "Pアイテム", 0.99), pin]
    reader.icons = lambda f: []
    tabs = {"スキルカード(16)": TABS[0], "Pアイテム": TABS[1], "品": Element("button", (458, 151, 59, 30), "品")}
    monkeypatch.setattr(vision, "find_button", lambda f, t: Element("button", tabs[t.text].box, t.text, t.score))
    out = reader(frame("grid-ocr-pin"))
    assert [e.text for e in out if e.kind == "icon"] == ["view-grid"]
    assert "品" not in [e.text for e in out]
    assert {"スキルカード(16)", "Pアイテム"} <= {e.text for e in out}
