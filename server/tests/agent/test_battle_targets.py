"""Input coordinates must be supported by observations on the frame about to be acted on."""
import asyncio
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import battle_targets as targets, road
from gk.agent.actions import Failed
from gk.agent.scene import View, El


def test_dial_and_status_follow_shift():
    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (48, 85), 37, (100, 50, 45), -1)
    cv2.putText(f, "8", (37, 94), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 3)
    cv2.fillConvexPoly(f, np.array([[34, 192], [54, 212], [34, 232], [14, 212]]), (255, 180, 2))
    assert targets.dial(f)[:2] == (48, 85)
    assert np.linalg.norm(np.array(targets.status(f)) - (34, 212)) < 4
    g = np.roll(f, (19, 10), axis=(0, 1))
    assert targets.dial(g)[:2] == (58, 104)
    assert np.linalg.norm(np.array(targets.status(g)) - (44, 231)) < 4


def test_missing_targets_never_tap():
    f = np.zeros((960, 540, 3), np.uint8)
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f))
    assert targets.exam_regions(f) is None and targets.popup_close(f) is None
    assert asyncio.run(road._read_statuses(r)) is None
    with pytest.raises(Failed, match="schedule dial"):
        asyncio.run(road.read_schedule(r, 10))
    with pytest.raises(Failed, match="card row"):
        asyncio.run(road._card_motion(r, 250))
    with pytest.raises(Failed, match="selected card"):
        asyncio.run(road._confirm_lift(r, 250))


def test_choice_needs_exact_visible_row_above_confirmation():
    v = View([El("text", (.2, .2, .4, .04), "カードを選択"),
              El("tile", (.16, .3, .18, .1)), El("tile", (.37, .3, .18, .1)),
              El("button", (.6, .65, .24, .05), "決定"), El("tile", (.15, .79, .2, .12))], 1)
    assert targets.choice_button(v, 1, 2) is v.elements[2]
    assert targets.choice_button(v, 0, 3) is None
    v.elements[2].state = "disabled"
    assert targets.choice_button(v, 1, 2) is None


def test_drag_requires_fresh_matching_name(monkeypatch):
    r = SimpleNamespace()
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result={
        "skip": True, "select": False, "hand": [("眠気", 265)],
    }))
    with pytest.raises(Failed, match="drag target"):
        asyncio.run(road._card_motion(r, 265, drag_name="静かな意志"))


def test_card_row_and_selection_require_detected_edges(monkeypatch):
    f = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(targets, "inventory_button", lambda f: (422, 908))
    cv2.rectangle(f, (120, 670), (250, 858), (250, 250, 250), 2)
    top, bottom = targets.card_row(f)
    assert abs(top-670) < 3 and abs(bottom-858) < 3
    assert not targets.selected_card(f, 185)
    cv2.rectangle(f, (72, 450), (464, 620), (250, 250, 250), -1)
    # A short strip of orange flooring fails the marker shape check.
    cv2.rectangle(f, (156, 842), (217, 865), (0, 166, 255), -1)
    assert targets.selected_card(f, 185) is None
    cv2.rectangle(f, (156, 842), (217, 865), (0, 0, 0), -1)
    cv2.rectangle(f, (158, 831), (211, 865), (0, 166, 255), -1)
    assert targets.selected_card(f, 185) is not None
    assert targets.selected_card(f, 350) is None
    # A floor reflection can be connected to the label under the broader mask.
    cv2.rectangle(f, (211, 841), (315, 865), (0, 160, 222), -1)
    assert targets.selected_card(f, 185)
    assert targets.selected_card(f, 350) is None
    cv2.rectangle(f, (211, 841), (315, 865), (0, 0, 0), -1)
    # A second marker visible only to the broader mask must still block confirmation.
    cv2.rectangle(f, (315, 831), (368, 865), (0, 160, 222), -1)
    assert targets.selected_card(f, 185) is None
