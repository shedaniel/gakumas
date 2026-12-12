from gk.agent.road import settled_preview_decision


def test_animated_lesson_score_replans_without_banning_card_or_repeating_input():
    title = "ステップの基本+"
    before = dict(lesson_dial=True, skip=True, turns_left=6, hp=23, genki=0,
                  score=60, hand=[(title, 188.5), ("眠気", 351.5)])
    fresh = dict(before, score=190-62)
    assert settled_preview_decision(before, fresh, fresh, title) == "replan"
    assert settled_preview_decision(fresh, fresh, fresh, title) == "refuse"
    for change in (dict(hand=[]), dict(select=True), dict(turns_left=5), dict(score=127),
                   dict(hp=22), dict(genki=None), dict(hand_partial=True), dict(skip=False)):
        assert settled_preview_decision(before, fresh, fresh | change, title) is None
