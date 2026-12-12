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


def test_held_before_countdown_survives_missed_goal_label(monkeypatch):
    from types import SimpleNamespace
    import asyncio
    from gk.agent import road

    live = dict(lesson_dial=True, skip=True, hand=[("ステージングの基本+", 0)],
                turns_left=3, hp=18, score=336, select=False)
    preview = dict(live, hp=None, select=True, score=126,
                   preview_left=0, before_left=64, deselect=("detected",))
    reads = iter([preview, live, live])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(reads)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    taps = []
    run = SimpleNamespace(road_lesson=dict(turns=8, clear_score=190, perfect_score=400),
                          poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)))
    assert asyncio.run(road._wait_ready(run, [], 30))["score"] == 336
    assert taps == [preview["deselect"]]
