"""Offline regression tests for W10 Midterm Exam T2: turn-9 glyph fallback and dropped-`+` isolated hand labels."""
from __future__ import annotations

import asyncio

import cv2
import numpy as np

from gk.agent import cards, exam_observation, lesson_hud, road
from gk.agent.scene import View


def _frame_with_turn_digit(digit: str, box: tuple[int, int, int, int] = (23, 41, 48, 52)) -> np.ndarray:
    """Synthetic 540x960 exam frame with a white digit rendered inside `box` on a dark dial."""
    frame = np.full((960, 540, 3), 30, dtype=np.uint8)
    x, y, w, h = box
    tmpl = cards.DIGITS[digit]
    glyph = cv2.resize(tmpl, (20, 28), interpolation=cv2.INTER_LINEAR)
    gx = x + (w - glyph.shape[1]) // 2
    gy = y + (h - glyph.shape[0]) // 2
    mask = glyph > 127
    frame[gy:gy + glyph.shape[0], gx:gx + glyph.shape[1]][mask] = (255, 255, 255)
    return frame


def test_digit_9_template_present_and_matches_turn_dial():
    assert set(cards.DIGITS) == set("0123456789")
    for d, ref in cards.DIGITS.items():
        assert lesson_hud._match_digit(ref) == d

    box = (23, 41, 48, 52)
    frame = _frame_with_turn_digit("9", box)
    assert lesson_hud.lesson_turn(frame, {"turn": (*box, 3, 1)}, None) == 9
    assert lesson_hud.lesson_turn(frame, {"turn": (*box, 3, 1)}, 9) == 9
    assert lesson_hud.lesson_turn(frame, {"turn": (*box, 3, 1)}, 8) is None


def test_isolated_labels_accepts_dropped_plus_only_when_unambiguous_in_deck():
    row = (0, 818, 540, 42)
    deck = [
        "みんな大好き+",
        "星屑センセーション+",
        "ファンサの基本+",
        "幸せのおまじない",
        "幸せのおまじない+",
    ]
    for dropped_ocr in ("星屑センセーション", "星屑センセシン"):
        els = [
            {"text": "みんな大好き+", "box": (51.0, 822.0, 113.0, 28.0)},
            {"text": dropped_ocr, "box": (198.0, 820.0, 145.0, 31.0)},
            {"text": "ファンサの基本+", "box": (363.0, 820.0, 137.0, 31.0)},
        ]
        detected = road.read_hand(els, deck)
        assert [n for n, _ in detected] == ["みんな大好き+", "星屑センセーション+", "ファンサの基本+"]

        # Without deck context, strict exact-variant rejection is preserved.
        assert exam_observation.isolated_labels(els, detected, row) == []

        # With deck context, 星屑センセーション is absent so 星屑センセーション+ is unambiguous.
        slots = exam_observation.isolated_labels(els, detected, row, deck=deck)
        assert [n for n, _ in slots] == ["みんな大好き+", "星屑センセーション+", "ファンサの基本+"]

    # Ambiguous pair: both 幸せのおまじない and 幸せのおまじない+ are in the deck, so dropped `+` must NOT pass.
    ambig_els = [
        {"text": "みんな大好き+", "box": (51.0, 822.0, 113.0, 28.0)},
        {"text": "幸せのおまじない", "box": (198.0, 820.0, 145.0, 31.0)},
        {"text": "ファンサの基本+", "box": (363.0, 820.0, 137.0, 31.0)},
    ]
    ambig_labels = [("みんな大好き+", 107.5), ("幸せのおまじない+", 270.5), ("ファンサの基本+", 431.5)]
    assert exam_observation.isolated_labels(ambig_els, ambig_labels, row, deck=deck) == []


def test_read_hud_recovers_turn9_and_dropped_plus_without_scene_fallback(monkeypatch):
    turn_box = (23, 41, 48, 52)
    frame = _frame_with_turn_digit("9", turn_box)
    deck = ["みんな大好き+", "星屑センセーション+", "ファンサの基本+"]

    regions = {
        "hand": (0, 818, 540, 42),
        "skip": (468, 584, 64, 50),
        "mult": (84, 37, 84, 74),
        "score": (445, 94, 93, 32),
    }
    digit_regions = {
        "turn": (*turn_box, 3, 1),
        "hp": (430, 159, 37, 28, 3),
        "genki": (497, 131, 34, 28, 3),
    }

    monkeypatch.setattr(road.battle_targets, "exam_regions", lambda _f: (dict(regions), dict(digit_regions)))

    async def fake_ocr_regions(_r, _f, _regs):
        return {
            "hand": [
                {"text": "みんな大好き+", "box": (51.0, 822.0, 113.0, 28.0)},
                {"text": "星屑センセシン", "box": (198.0, 820.0, 145.0, 31.0)},
                {"text": "ファンサの基本+", "box": (363.0, 820.0, 137.0, 31.0)},
            ],
            "skip": [{"text": "SKIP", "box": (476.0, 588.0, 46.0, 26.0)}],
            "mult": [{"text": "ダンス863%", "box": (84.0, 37.0, 84.0, 74.0)}],
            "score": [{"text": "271", "box": (445.0, 94.0, 93.0, 32.0)}],
            "leading": [{"text": "2", "box": (441.0, 94.0, 29.0, 32.0)}],
            "turn": [],  # OCR dropped the lone '9'
            "hp": [{"text": "44", "box": (430.0, 159.0, 37.0, 28.0)}],
            "genki": [{"text": "0", "box": (497.0, 131.0, 34.0, 28.0)}],
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)

    class DummySvc:
        def reader(self, _frame):
            raise AssertionError("full-frame OCR fallback should not run when isolated_labels succeeds")

    class DummyRunner:
        def __init__(self):
            self.service = DummySvc()
            self.road_produce = True
            self.tapped_at = 0.0

        async def frame(self):
            return frame

    hud = asyncio.run(road.read_hud(DummyRunner(), deck))
    assert hud["turns_left"] == 9
    assert hud["slot_source"] == "labels"
    assert hud["exact_slots"] is True
    assert hud["scene_ms"] == 0
    assert [n for n, _ in hud["hand"]] == deck


def test_visible_exam_slots_resolves_dropped_plus_mangled_title(monkeypatch):
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    deck = ["みんな大好き+", "星屑センセーション+", "ファンサの基本+"]
    monkeypatch.setattr(road.battle_targets, "hand_and_skip", lambda _f: {"hand": (0, 818, 540, 42)})
    view = View.parse({
        "ts": 1.0,
        "elements": [
            {"kind": "button", "box": [0.87, 0.58, 0.10, 0.06], "text": "SKIP"},
            {"kind": "text", "box": [0.10, 0.858, 0.196, 0.024], "text": "みんな大好き+"},
            {"kind": "text", "box": [0.37, 0.859, 0.261, 0.024], "text": "星屑センセシン"},
            {"kind": "text", "box": [0.69, 0.858, 0.220, 0.024], "text": "ファンサの基本+"},
        ],
    })
    labels = [("みんな大好き+", 107.0), ("星屑センセーション+", 270.0), ("ファンサの基本+", 432.0)]
    slots = road.visible_exam_slots(view, frame, labels, deck=deck)
    assert [n for n, _ in slots] == deck
