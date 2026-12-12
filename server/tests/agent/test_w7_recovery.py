"""A later verification-only handoff may disagree with the opening lesson targets."""
import asyncio
import json
from pathlib import Path

import pytest

from gk.agent import produce
from test_produce import FakeProduceRun, _schedule_pair, _CHALLENGE_ITEMS


@pytest.mark.parametrize("original_sp,clear,perfect", [(False, 90, 250), (True, 120, 300)])
def test_confirmed_intro_overrides_opposite_resume_icon(tmp_path, monkeypatch, original_sp, clear, perfect):
    saved = produce.ProduceState(
        run_id="original", idol="葛城リーリヤ【Agitato】", status="failed", dry_run=False, week=7, stamina=19,
        max_stamina=36, stats=dict(vo=755, da=260, vi=670), setup_challenge_equipped=_CHALLENGE_ITEMS,
        history=[*_schedule_pair(7, "lesson", sp=original_sp),
                 {"screen": "unknown", "lesson_clear_hints": [260, clear]},
                 {"screen": "lesson_or_exam", "recommendation": {"action": "handoff_battle"}}],
        last_battle_spec=dict(kind="lesson", week=7, sp=original_sp, turn_type="da", clear_score=clear,
                              perfect_score=perfect, lesson_limit_up=90))
    saved.history[0]["recommendation"]["action"]["stat"] = "da"
    produce.save_run(tmp_path, saved)
    saved.run_id = "retry"
    saved.history = saved.history[-1:]
    saved.last_battle_spec.update(sp=not original_sp, clear_score=120 if not original_sp else 90)
    produce.save_run(tmp_path, saved)
    _check(tmp_path, saved, monkeypatch, original_sp, clear, perfect)


def _check(tmp_path, saved, monkeypatch, sp, clear, perfect):
    fresh = produce.ProduceState(run_id="new", idol=saved.idol, dry_run=False)
    assert produce._resume_stopped_lesson(tmp_path, fresh, saved.run_id)
    assert fresh.resume_lesson["verified_intro"] and fresh.resume_lesson["sp"] is sp
    r = FakeProduceRun([], data_dir=tmp_path)
    r.frame = lambda: asyncio.sleep(0, result=object())
    monkeypatch.setattr("gk.agent.lesson_hud.lesson_sp_visible", lambda f: not sp)
    monkeypatch.setattr(produce, "_parse_battle_mode", lambda *args: (True, 90, None))
    async def battle(r, think, **kw):
        assert (kw["clear_score"], kw["perfect_score"]) == (clear, perfect)
        assert kw["battle_spec"]["turn_type"] == "da" and kw["battle_spec"]["sp"] is sp
        return "verified"
    monkeypatch.setattr(produce.road, "play_battle", battle)
    asyncio.run(produce._run_battle_handoff(r, fresh))
    assert not r.taps


def test_replay_stopped_135303_and_135718(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[3] / "data/produce/runs"
    for stamp in ("135303", "135718"):
        path = next(root.glob(f"20261212-{stamp}-*Agitato*.json"), None)
        if not path:
            pytest.skip("requires archived W7 attempts")
        st = produce.ProduceState.from_dict(json.loads(path.read_text()))
        produce.save_run(tmp_path, st)
        _check(tmp_path, st, monkeypatch, False, 90, 250)


def test_held_utility_reads_new_hp_and_score_after_one_deselection(monkeypatch):
    from types import SimpleNamespace
    from gk.agent import road

    hud = dict(lesson_dial=True, skip=True, hand=[("演出計画", 108)], turns_left=7, hp=21, score=0, select=False)
    held = dict(hud, hp=None, score=None, preview_left=90, preview_hp=17, before_left=None,
                select=True, deselect=(127, 229))
    reads = iter([held, held, dict(hud, score=20), hud, hud])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(reads)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    taps = []
    run = SimpleNamespace(road_lesson=dict(turns=8), poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)))
    result = asyncio.run(road._wait_ready(run, [], 30))
    assert result["hp"] == 21 and result["score"] == 0
    assert not list(reads) and taps == [held["deselect"]]


def test_w7_selected_marker_ignores_orange_art_and_requires_intended_card():
    import cv2
    import numpy as np
    from gk.agent import battle_targets as targets

    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w7err2.jpg"
    if not path.is_file():
        pytest.skip("requires archived T2 held 演出計画")
    f = cv2.imread(str(path))
    assert targets.inventory_button(f)
    result = targets.selected_card(f, None)
    assert result and abs(result[0] - 108) <= 3
    assert targets.selected_card(f, 108) == result
    assert targets.selected_card(f, 310) is None
    moved = np.roll(f, (-19, 8), axis=(0, 1))
    assert targets.selected_card(moved, 116) == (result[0] + 8, result[1] - 19)
