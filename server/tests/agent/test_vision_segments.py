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
