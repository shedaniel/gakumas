"""Raw OCR boxes must survive an invalid button or icon grouping."""
import numpy as np
import pytest

from gk.agent import vision
from gk.agent.vision import Element, Recogniser, _segments


def test_overlap_with_parent_cannot_flip_hand_order(monkeypatch):
    # Positions from the W7 recognition canvas. The narrow 0 button was processed
    # first and swallowed the whole strip. A split at x275 would have width -113.
    texts = [
        Element("text", (393, 17, 30, 22), "0", .98),
        Element("text", (119, 42, 142, 27), "ステージングの基本", .99),
        Element("text", (289, 42, 126, 26), "無自覚チャーム+", .97),
    ]
    def button(f, text):
        box = (388, 14, 152, 66) if text.text == "0" else (0, 14, 540, 66)
        return Element("button", box, text.text, text.score, (220, 220, 220), "primary")

    reader = Recogniser.__new__(Recogniser)
    reader.ocr = lambda f: texts
    reader.icons = lambda f: []
    monkeypatch.setattr(vision, "find_button", button)
    observed = reader(np.full((200, 540, 3), 255, np.uint8))
    assert observed == [texts[1], texts[2], texts[0]]
    assert all(e.kind == "text" and not e.state and not e.fill for e in observed)


@pytest.mark.parametrize("kind", ["button", "icon"])
def test_overlapping_text_cannot_make_an_oversized_control(kind):
    el = Element(kind, (50, 20, 100, 30), "はい", state="primary")
    labels = [Element("text", (36, 22, 32, 23), "いいえ"), Element("text", (74, 23, 43, 23), "はい")]
    assert _segments(el, labels) == labels
    assert _segments(el, [labels[0], Element("text", (100, 30, 0, 12), "x")]) == [labels[0]]
    assert not _segments(el, [])


def test_neighboring_controls_still_split_with_their_own_labels():
    parent = Element("button", (10, 40, 340, 40), state="secondary")
    labels = [Element("text", (18, 48, 96, 25), "スキルカード"),
              Element("text", (131, 48, 18, 25), "✦"),
              Element("text", (156, 48, 65, 25), "Pアイテム"),
              Element("text", (254, 48, 85, 25), "Pドリンク")]
    groups = _segments(parent, labels[::-1])
    assert [g.text for g in groups] == ["スキルカード", "Pアイテム", "Pドリンク"]
    assert all(g.kind == "button" and g.state == parent.state for g in groups)
    assert [g.box for g in groups] == [(10, 40, 125, 40), (135, 40, 103, 40), (238, 40, 112, 40)]


def test_nested_labels_cannot_cross_the_suggested_boundary():
    parent = Element("button", (0, 0, 300, 38), state="primary")
    labels = [Element("text", (5, 5, 230, 25), "確認"), Element("text", (40, 8, 40, 20), "購入"),
              Element("text", (175, 5, 86, 25), "キャンセル")]
    assert _segments(parent, labels) == labels


def _synthetic_orange_pill_frame() -> np.ndarray:
    """540x960 dark frame with a bright orange-yellow primary pill containing white text strokes."""
    bgr = np.full((960, 540, 3), 40, np.uint8)
    # Bright orange pill (BGR=(66, 110, 255) -> HSV H≈8, S≈189, V=255)
    bgr[840:900, 174:366] = (66, 110, 255)
    # White glyph/text pixels inside the pill (~5% white ratio)
    bgr[860:882, 240:320:4] = (255, 255, 255)
    return bgr


def test_recogniser_recovers_primary_orange_pill_dropped_by_full_frame_det():
    bgr = _synthetic_orange_pill_frame()
    calls: list[tuple[int, int]] = []

    def fake_ocr(img: np.ndarray) -> list[Element]:
        h, w = img.shape[:2]
        calls.append((w, h))
        if (w, h) == (540, 960):
            return []  # Simulate full-frame Det dropping white-on-orange pill text
        return [Element("text", (68, 17, 88, 26), "チェンジ", 0.998)]

    rec = Recogniser.__new__(Recogniser)
    rec.ocr = fake_ocr
    rec.icons = lambda f: []
    elements = rec(bgr)

    assert calls == [(540, 960), (192, 60)]
    primaries = [e for e in elements if e.kind == "button" and e.state == "primary"]
    assert len(primaries) == 1
    assert primaries[0].text == "チェンジ"
    assert primaries[0].box == (174, 840, 192, 60)
    assert primaries[0].score == pytest.approx(0.998)


def test_find_primary_pill_candidates_filters_covered_and_non_button_shapes():
    bgr = _synthetic_orange_pill_frame()
    # Wide dialog header (aspect > 6.0 and w > 0.65 * fw) — must be ignored
    bgr[120:170, 20:500] = (66, 110, 255)
    bgr[135:155, 100:260:4] = (255, 255, 255)
    # Square orange tile (aspect < 1.8) — must be ignored
    bgr[320:410, 60:150] = (66, 110, 255)
    bgr[345:375, 80:130:4] = (255, 255, 255)
    # Solid orange bar with no white text — must be ignored
    bgr[500:555, 174:366] = (66, 110, 255)
    # Dimmed orange pill (V=150) — must be ignored
    bgr[620:678, 174:366] = (40, 65, 150)
    bgr[640:660, 240:320:4] = (255, 255, 255)

    f = vision.Frame(bgr)
    cands = vision.find_primary_pill_candidates(f, existing_boxes=[])
    assert [box for box, _ in cands] == [(174, 840, 192, 60)]

    # Once covered by an existing button or text box, no recovery candidate is emitted.
    assert vision.find_primary_pill_candidates(f, existing_boxes=[(176, 840, 189, 58)]) == []
