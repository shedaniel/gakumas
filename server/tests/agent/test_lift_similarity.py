from pathlib import Path

import cv2
import numpy as np
import pytest

from gk.agent import battle_targets, road
from gk.agent.scene import View, El


def test_exact_archived_stage_and_owner():
    from gk.agent import shop_resume
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-w16t3.json"
    if not path.is_file():
        pytest.skip("requires archived W16 capture")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    hand = [("始まりの合図+", 108), ("思考の基本", 270), ("天下無双", 505)]
    assert road.recovered_lift_x(frame, view, hand, "天下無双", "") == battle_targets.selected_card(frame, None)[0]
    assert road.recovered_lift_x(frame, view, hand, "思考の基本", "") is None
    assert road.recovered_lift_x(frame, view, hand+hand, "天下無双", "") is None


def test_normalized_noisy_title_requires_independent_matching_label_and_margin(monkeypatch):
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(battle_targets, "selected_card", lambda *_: (250,700))
    monkeypatch.setattr(battle_targets, "tooltip", lambda *_: (80,300,400,300))
    monkeypatch.setattr(road, "selected_label", lambda *_: None)
    target = "ステージングの基本+"
    view = View([
        El("button", (.85,.55,.10,.05), "SKIP"),
        El("text", (.3,.32,.3,.02), "ステージングの基夲＋"),
        El("text", (.36,.84,.2,.02), target),
    ], 1)
    hand = [(target,250), ("楽観的", 400)]
    assert road.recovered_lift_x(frame, view, hand, target, "") == 250
    assert not road.recovered_lift_x(frame, view, hand, target, "楽観的")
    assert not road.recovered_lift_x(frame, view, hand+ [("ステージングの基木+",120)], target, "")
    view.elements[1].text = "楽観的"
    assert not road.recovered_lift_x(frame, view, hand, target, "")
    view.elements[1].text = "ステージングの基夲"
    assert not road.recovered_lift_x(frame, view, hand, target, "")
    view.elements[1].text = ""
    assert not road.recovered_lift_x(frame, view, hand, target, "")
