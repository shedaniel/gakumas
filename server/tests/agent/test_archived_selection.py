"""Read-only replay of archived hand positions, including dimmed hands behind modals."""
from pathlib import Path

import cv2
import pytest

from gk.agent import battle_targets

DATA = Path(__file__).resolve().parents[3] / "data"
REV = "produce/reviews/20261212-"
ROAD = "shots/screens/"
PRODUCE = "shots/produce/"


def _image(path):
    source = DATA / path
    if not source.is_file():
        pytest.skip(f"archive unavailable: {path}")
    f = cv2.imread(str(source))
    assert f is not None
    return f


# Annotated marker centres in the captures. No expected coordinate is passed to the detector
# until after it locates the selected card independently.
@pytest.mark.parametrize("path, expected", [
    (REV+"reopen-w7err2.jpg", 108), (REV+"reopen-w7t3.jpg", 108), (REV+"reopen-w7t4.jpg", 350),
    (REV+"reopen-w7t6.jpg", 187), (REV+"102424-sp-held.jpg", 188), (REV+"102424-sp.jpg", 188),
    (PRODUCE+"22b_lesson_turn2.jpg", 188),
    (ROAD+"a.png", 331), (ROAD+"dbg-tap1.png", 208), (ROAD+"dbg-tap2.png", 208),
    (ROAD+"p1.png", 454), (ROAD+"q1.png", 331), (ROAD+"q12.png", 188),
    (ROAD+"q17.png", 270), (ROAD+"q3.png", 107), (ROAD+"q6.png", 453),
    (ROAD+"q9.png", 270), (ROAD+"road-play-4a.png", 107), (ROAD+"road-play-sel.png", 432),
])
def test_selected_card_replay(path, expected):
    f = _image(path)
    detected = battle_targets.selected_card(f, None)
    assert detected and abs(detected[0] - expected) <= 10
    assert battle_targets.selected_card(f, expected) == detected
    neighbour = expected + 120 if expected < f.shape[1]/2 else expected - 120
    assert battle_targets.selected_card(f, neighbour) is None


@pytest.mark.parametrize("path", [
    REV+"reopen-w7t6b.jpg", REV+"reopen-w7postclose.jpg", REV+"104807-unselected.jpg", REV+"105104-t5.jpg",
    PRODUCE+"22_lesson_battle_hud.jpg", PRODUCE+"22c_lesson_perfect_hud.jpg",
    PRODUCE+"30_sp_lesson_hud.jpg", PRODUCE+"37_week10_midterm_hud.jpg",
    ROAD+"q10.png", ROAD+"q16.png", ROAD+"q18.png", ROAD+"q8.png",
    ROAD+"dbg-tap3.png", ROAD+"road-tA.png",
])
def test_no_marker_on_unselected_or_obscured_hand(path):
    assert battle_targets.selected_card(_image(path), None) is None
