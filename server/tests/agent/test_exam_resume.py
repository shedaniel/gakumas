"""Recovery must distinguish a true midterm from a final with ten turns left."""
from pathlib import Path

import cv2
import pytest

from gk.agent import exam_resume, pile_scan, produce, shop_resume

IDOL = "葛城リーリヤ【Agitato】"


@pytest.mark.parametrize("title,current,left,kind", [
    ("中間試験突破", 1, 10, "midterm"), ("最終試験突破", 3, 10, "final"),
    ("", 1, 10, "midterm"), ("", 1, 12, "final"),
    ("", None, 10, None), ("中間試験 最終試験", 1, 10, None),
    ("最終試験", 1, 10, None), ("中間試験", 1, 12, None),
])
def test_schedule_identity(title, current, left, kind):
    schedule = {"heading": title, "current": current, "events": {}}
    if not kind:
        with pytest.raises(ValueError):
            exam_resume.identify(IDOL, schedule, left)
    else:
        assert exam_resume.identify(IDOL, schedule, left).kind == kind


def test_midterm_toggle_without_ocr():
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w10stop.json"
    if not path.is_file():
        pytest.skip("requires W10 grid capture")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    assert not view.find("品")
    assert produce._interrupted_inventory_close(view)
    assert pile_scan.tab_count(view) == 17
    assert pile_scan.grid_toggle(frame, view)
    view.elements.remove(view.find("Pアイテム"))
    assert not pile_scan.grid_toggle(frame, view)


def test_dark_name_keeps_column_and_verifies_upgrade():
    from gk.agent import road
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w10t2.json"
    if not path.is_file():
        pytest.skip("requires W10 T2 hand")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    hand = [("眠気", 162.015), ("ステージングの基本", 270), ("スリリング+", 432.5)]
    slots = road.visible_exam_slots(view, frame, hand)
    assert [name for name, _ in slots] == [name for name, _ in hand]
    assert slots[0][1] == view.find("眠気").centre[0] * frame.shape[1]
    assert not road.visible_exam_slots(view, frame, hand[:2] + [("スリリング", 432.5)])


def test_schedule_returns_only_after_matching_read(monkeypatch):
    import asyncio
    from gk.agent import road
    original = dict(turns_left=10, hp=36, score=0, hand=[("一発勝負", 275)], skip=True)
    reads = iter([dict(original, skip=False), dict(original, score=4),
                  dict(original, hand=[("発勝負", 271)])])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(reads)))
    after = asyncio.run(exam_resume.steady_exam(None, [], original))
    assert after["score"] == 0 and after["hand"][0][0] == "発勝負"


@pytest.mark.parametrize("name,expected", [("w10t3", True), ("w10t4now", True),
                                           ("w10prep", False), ("w10stop", False)])
def test_status_overlay_requires_circle_and_status_lines(name, expected):
    from gk.agent import road
    path = Path(__file__).resolve().parents[3] / f"data/produce/reviews/20261212-reopen-{name}.json"
    if not path.is_file():
        pytest.skip("requires W10 overlay capture")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    assert bool(road.status_overlay_close(view, frame)) == expected


@pytest.mark.parametrize("name,visible", [("w10prep", True), ("w10schedule", True),
                                         ("w10t2", True), ("w10t4dial", True),
                                         ("w10stop", False), ("w10t4now", False), ("w7t7", False)])
def test_exam_dial_with_varying_stage_background(name, visible):
    from gk.agent import battle_targets
    path = Path(__file__).resolve().parents[3] / f"data/produce/reviews/20261212-reopen-{name}.jpg"
    if not path.is_file():
        pytest.skip("requires W10 and W7 captures")
    frame = cv2.imread(str(path))
    assert bool(battle_targets.exam_regions(frame)) == visible
