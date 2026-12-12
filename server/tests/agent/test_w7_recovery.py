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


def test_grid_and_marker_on_interrupted_lesson():
    import cv2
    from gk.agent import battle_targets, pile_scan, shop_resume

    root = Path(__file__).resolve().parents[3] / "data/produce/reviews"
    grid = root / "20261212-reopen-w7err3.json"
    lifted = root / "20261212-reopen-w7t3.jpg"
    if not grid.exists() or not lifted.exists():
        pytest.skip("requires saved W7 T2 grid and T3 selection")
    view = shop_resume.scene(grid)
    assert produce._interrupted_inventory_close(view).text == "閉じる"
    assert pile_scan.grid_toggle(cv2.imread(str(grid.with_suffix(".jpg"))), view)
    view.elements.append(produce._interrupted_inventory_close(view))
    assert not produce._interrupted_inventory_close(view)
    frame = cv2.imread(str(lifted))
    selected = battle_targets.selected_card(frame, None)
    assert selected
    assert battle_targets.selected_card(frame, selected[0])
    assert not battle_targets.selected_card(frame, selected[0] + frame.shape[1] / 3)


def test_matching_opening_only_for_same_lesson(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from gk.agent import road
    from gk.exam import traces

    r = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)), args={"idol": "I"},
                        lesson_trace_windows=[(20, 40)])
    cur = dict(idol="I", stage_key="produce-lesson", trace="trace.jsonl")
    monkeypatch.setattr(road, "current_battle", lambda _: cur)
    path = tmp_path / "road/traces/trace.jsonl"
    path.parent.mkdir(parents=True)
    row = dict(t=30, turn=1, turns_left=8, sim_after=dict(stamina=21, score=0, genki=0, plays_left=0))
    monkeypatch.setattr(traces, "read_file", lambda _: ([row], []))
    counts = dict(手札=1, 山札=1, 捨札=0, 除外=0)
    report = dict(opening=True, source="piles", turn_at_scan=1, tab_count=2, counts=counts, complete=False,
                  zones=dict(手札=["A"], 山札=["B+"], 捨札=[], 除外=[]),
                  passes=[dict(counts=counts, observed=counts, tab_count=2)] * 2)
    cfg = dict(idol="I", stage_key=cur["stage_key"], turns=["da"] * 8, clear_score=90, perfect_score=250,
               saved=25, deck=["A", "B+"], deck_read=report, is_lesson=True)
    traces.snapshot_path(path).write_text(json.dumps(cfg))
    hud = dict(lesson_dial=True, turns_left=7, hp=21, score=0, genki=0, hand=[("B+", 15)])
    spec = dict(turns=8, turn_type="da", clear_score=90, perfect_score=250)
    assert road.cached_lesson_opening(r, hud, spec) == cfg
    for changes in (dict(turns_left=6), dict(hp=20), dict(score=5), dict(hand=[("B", 15)]), dict(select=True)):
        assert not road.cached_lesson_opening(r, hud | changes, spec)
    assert not road.cached_lesson_opening(r, hud, spec | dict(turn_type="vo"))
    r.lesson_trace_windows = [(10, 15)]
    assert not road.cached_lesson_opening(r, hud, spec)


def test_title_alias_and_timestamp_free_reader(monkeypatch):
    import cv2
    from types import SimpleNamespace
    from gk.agent import road

    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w7t6.json"
    if not path.is_file():
        pytest.skip("requires saved T6 overlay")
    payload = json.loads(path.read_text())["payload"]
    payload.pop("ts", None)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    labels = [e for e in payload["elements"] if e.get("text") == "SELECT"]
    box = labels[0]["box"]
    x = (box[0] + box[2] / 2) * frame.shape[1]
    assert road.lift_verdict("一発勝負", "発勝負", sorted(road.load_cards())) == "ok"
    assert road.lift_verdict("一発勝負", "発勝負+", sorted(road.load_cards())) != "ok"
    hits = []
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame),
                          service=SimpleNamespace(reader=lambda f: payload),
                          poke=lambda *pt: asyncio.sleep(0, result=hits.append(pt)))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *_: None)
    asyncio.run(road._confirm_lift(run, x, "発勝負"))
    assert len(hits) == 1
    from gk.agent.actions import Failed
    with pytest.raises(Failed):
        asyncio.run(road._confirm_lift(run, x, "発勝負+"))
    assert len(hits) == 1


def test_swallowed_preview_rechecks_entire_hand_and_status():
    from gk.agent.road import unchanged_unselected_hand

    hud = dict(lesson_dial=True, skip=True, select=False, hp=8, score=50, genki=0, turns_left=3,
               hand=[("ステージングの基本", 12), ("無自覚チャーム+", 54)])
    assert unchanged_unselected_hand(hud, hud, "無自覚チャーム+") == 54
    for change in (dict(turns_left=2), dict(select=True), dict(hp=7), dict(hand=[]),
                   dict(hand=hud["hand"][::-1]), dict(score=None), dict(genki=1)):
        assert unchanged_unselected_hand(hud, hud | change, "無自覚チャーム+") is None


@pytest.mark.parametrize("size", [1, 2, 3, 4])
def test_band_identity_ignores_reversed_boxes_and_preserves_upgrade(size):
    from gk.agent import road
    from gk.agent.scene import View, El

    names = ["ひと呼吸", "ひと呼吸+", "眠気", "眠気"][:size]
    bands = [100 + 110 * i for i in range(size)]
    v = View([El("text", ((x-30)/540, .8, 60/540, .025), n) for n, x in zip(names, bands)], 1)
    labels = [(n, -1) for n in reversed(names)]
    row = (0, 735, 540, 70, 960)
    assert road.aligned_hand_labels(v, 540, row, bands, labels) == list(zip(names, bands))
    v.elements[0].text += "+"
    assert not road.aligned_hand_labels(v, 540, row, bands, labels)


def test_duplicate_dark_title_centres_must_all_be_observed():
    import cv2
    from gk.agent import road, shop_resume

    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w7t7.json"
    if not path.is_file():
        pytest.skip("requires W7 duplicate dim labels")
    v = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    hand = [(e.text, e.centre[0]*frame.shape[1]) for e in v.elements if e.text == "眠気"]
    assert len(hand) == 2 and v.find("眠気").state == "dim"
    assert road.lesson_label_x(v, frame, hand, 0) == hand[0][1]
    assert road.lesson_label_x(v, frame, hand, 1) == hand[1][1]
    v.find("眠気").state = "primary"
    assert road.lesson_label_x(v, frame, hand, 0) == hand[0][1]
    v.elements.remove(v.find("眠気"))
    assert road.lesson_label_x(v, frame, hand, 0) is None
    v.elements.append(v.find("眠気"))
    assert road.lesson_label_x(v, frame, hand, 0) is None
