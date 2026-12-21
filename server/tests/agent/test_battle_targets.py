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


def test_status_prefers_topmost_diamond_over_lower_higher_scoring_diamond():
    from gk.config import CONFIG

    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (48, 85), 37, (100, 50, 45), -1)
    cv2.putText(f, "8", (37, 94), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 3)
    # Partially occluded top diamond (lower score > 0.52) above a fully intact bottom diamond (score ~1.0).
    cv2.fillConvexPoly(f, np.array([[34, 192], [54, 212], [34, 232], [14, 212]]), (255, 180, 2))
    cv2.rectangle(f, (30, 190), (40, 198), (0, 0, 0), -1)
    cv2.fillConvexPoly(f, np.array([[34, 270], [54, 290], [34, 310], [14, 290]]), (255, 180, 2))

    hit = targets.status(f)
    assert hit is not None
    assert 195 <= hit[1] <= 230

    hud_path = CONFIG.data / "produce/evidence/20261218-001833-初-legend-葛城リーリヤ_Agitato_/hud-097.png"
    if hud_path.is_file():
        img = cv2.imread(str(hud_path))
        arch_hit = targets.status(img)
        assert arch_hit is not None
        assert 175 <= arch_hit[1] <= 220


def test_read_statuses_scrolls_to_top_before_scanning(monkeypatch):
    calls: list[tuple] = []
    close = (480, 820)
    scroll_at = (close[0], round(.62 * close[1]))
    fake_frame = np.zeros((960, 540, 3), np.uint8)

    async def fake_poke(x, y):
        calls.append(("poke", x, y))

    async def fake_wheel(x, y, notches):
        calls.append(("wheel", x, y, notches))

    async def fake_nap(r, sec):
        calls.append(("nap", sec))

    async def fake_wait_round_x(r, *, shown=True, limit=2.5):
        calls.append(("wait_round_x", shown))
        return close

    async def fake_read_popup_texts(r, max_scrolls, at, to_end=False):
        calls.append(("read_popup_texts", max_scrolls, at, to_end))
        return [[{"box": [0.1, 0.2, 0.3, 0.04], "text": "好調"}, {"box": [0.5, 0.2, 0.2, 0.04], "text": "3ターン"}]]

    async def fake_close_popup(r):
        calls.append(("close_popup",))

    async def fake_corroborate(r, frame, found):
        calls.append(("corroborate", list(found.keys())))

    monkeypatch.setattr(targets, "status", lambda frame: (31, 195))
    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "_wait_round_x", fake_wait_round_x)
    monkeypatch.setattr(road, "read_popup_texts", fake_read_popup_texts)
    monkeypatch.setattr(road, "close_popup", fake_close_popup)
    monkeypatch.setattr(road, "parse_statuses", lambda pages: {"好調": {"line": "3ターン", "turns": 3, "n": 3}})
    monkeypatch.setattr(road, "corroborate_statuses", fake_corroborate)

    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=fake_frame),
        poke=fake_poke,
        wheel=fake_wheel,
    )
    out = asyncio.run(road._read_statuses(r))
    assert out == {"好調": {"line": "3ターン", "turns": 3, "n": 3}}
    assert calls == [
        ("poke", 31, 195),
        ("wait_round_x", True),
        ("wheel", *scroll_at, -30),
        ("nap", 0.25),
        ("read_popup_texts", 6, scroll_at, True),
        ("close_popup",),
        ("corroborate", ["好調"]),
    ]


def test_status_ignores_lesson_circular_event_icon(monkeypatch):
    from gk.agent import lesson_hud
    from gk.config import CONFIG

    # Synthetic lesson HUD: circular blue event icon at (39, 127) directly below
    # 残りターン数 (52, 49, 53, 36), and status diamonds starting at y=234.
    f = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(f, (39, 127), 18, (255, 180, 2), -1)
    monkeypatch.setattr(lesson_hud, "lesson_boxes", lambda _frame: {"turn": (52, 49, 53, 36, 3, 1)})
    assert targets.status(f) is None

    cv2.fillConvexPoly(f, np.array([[31, 214], [51, 234], [31, 254], [11, 234]]), (255, 180, 2))
    cv2.fillConvexPoly(f, np.array([[31, 260], [51, 280], [31, 300], [11, 280]]), (255, 180, 2))
    hit = targets.status(f)
    assert hit is not None
    assert abs(hit[0] - 31) <= 3 and abs(hit[1] - 234) <= 3

    monkeypatch.undo()
    ev_dir = CONFIG.data / "produce/evidence/20261221-192321-初-legend-葛城リーリヤ_白線_"
    pre = ev_dir / "hud-006.png"
    post = ev_dir / "hud-007.png"
    if pre.is_file():
        assert targets.status(cv2.imread(str(pre))) is None
    if post.is_file():
        post_hit = targets.status(cv2.imread(str(post)))
        assert post_hit is not None
        assert 220 <= post_hit[1] <= 248
