"""Replay archived handoffs without touching the game, original trace or any inventory."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import produce, road
from gk.exam import sim, traces

DATA = Path(__file__).resolve().parents[3] / "data"
WATER = "初星水"
WHEY = "初星ホエイプロテイン"


def capture(key):
    path = DATA / f"produce/reviews/20261212-reopen-{key}.jpg"
    if not all(p.exists() for p in [path, path.with_suffix(".json"), DATA / "zukan/zukan.json"]):
        pytest.skip("requires archived maps and P-drink catalogue")
    frame = cv2.imread(str(path))
    v = produce._as_view(json.loads(path.with_suffix(".json").read_text())["payload"])
    r = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=DATA)),
                        frame=lambda: asyncio.sleep(0, result=frame))
    return r, v


@pytest.mark.parametrize("key,battle,expected", [
    ("w7start", False, [WATER]), ("w7t3", True, [WATER]), ("w7t6", True, [WATER]),
    ("w9start", False, [WATER, WHEY]), ("w7retry", True, []),
])
def test_icons_recover_missing_tiles_only_on_anchored_toolbar(key, battle, expected):
    r, v = capture(key)
    assert not produce.extract_bottom_bar_drinks(v)
    st = produce.ProduceState(run_id="recover")
    asyncio.run(produce._recover_visible_drinks(r, st, v, battle=battle))
    assert st.drinks == expected


def test_partial_map_read_cannot_discard_another_known_drink(monkeypatch):
    r, v = capture("w9start")
    st = produce.ProduceState(run_id="partial", drinks=[WATER, WHEY])
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **kw: [(0, WATER, (0, 0))])
    asyncio.run(produce._recover_visible_drinks(r, st, v))
    assert st.drinks == [WATER, WHEY]


def archived_trace():
    path = next((DATA / "road/traces").glob("*1797084408.jsonl"), None)
    if not path or not traces.snapshot_path(path).exists():
        pytest.skip("requires archived Agitato W7 trace")
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows, _ = traces.read_file(path)
    return cfg, rows


@pytest.mark.parametrize("opening,visible,expected", [
    ([], [WATER], [WATER]), ([WATER, WHEY], [WHEY], [WHEY]), ([WATER], [], []),
])
def test_replay_restores_only_current_inventory_and_preserves_lesson(tmp_path, opening, visible, expected):
    cfg, rows = archived_trace()
    cfg.update(drinks=opening, max_stamina=36)
    root = tmp_path / "road/traces"
    root.mkdir(parents=True)
    path = root / "copy.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows[:2]))
    snapshot = traces.snapshot_path(path)
    saved = json.dumps(cfg)
    snapshot.write_text(saved)
    steps = []
    run = SimpleNamespace(road_trace=path.name, service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
                          step=lambda *args: asyncio.sleep(0, result=steps.append(args)))
    m = road.Mirror(cfg["deck"], [1.] * 8, 21, road.load_cards(), is_lesson=True,
                    clear_score=90, perfect_score=250, drinks=visible)
    hud = dict(score=7, turns_left=6, held_drinks=visible)
    asyncio.run(road.resume_from_trace(run, m, dict(cfg, drinks=visible), 3, hud))
    assert "2 rows" in steps[0][0]
    assert m.remaining_drinks() == expected
    assert (m.s.turn, m.s.max_stamina, m.s.score) == (3, 36, 7)
    assert (m.s.is_lesson, m.s.clear_score, m.s.perfect_score) == (True, 90, 250)
    assert snapshot.read_text() == saved and cfg["drinks"] == opening
    m.sync_hand(rows[2]["hand"])
    assert [m.s.cards[i].name for i in m.s.hand] == rows[2]["hand"]


def test_drink_with_unchanged_hand_replays_exactly_once():
    cfg, rows = archived_trace()
    cfg["drinks"] = []
    drink = dict(rows[0], play="drink:" + WATER, drink_slots=[WATER])
    assert traces.played(drink, rows[0]) == "drink:" + WATER
    ev = traces.run([drink, rows[0]], cfg, upto=1)
    actions = [e for e in ev if e["at"] == "play"]
    assert len(actions) == 1 and actions[0]["card"] == "drink:" + WATER
    s = ev[-1]["state"]
    assert s.score == 10 and list(s.drinks) == [None]
    assert sim.drink_action(0) not in sim.legal_actions(s)


def test_opening_exam_does_not_inherit_lesson_and_keeps_utility():
    cfg, rows = archived_trace()
    cfg.update(is_lesson=False, objective="mean", battle_utility={"kind": "midterm", "fail_score": 25000},
               max_stamina=36)
    s, _ = traces.resume_state(rows[:1], traces.compiled(cfg))
    assert not s.is_lesson and s.clear_score is None and s.perfect_score is None
    assert sim.battle_utility(s)["fail_score"] == 25000
    assert s.max_stamina == 36


def test_duplicate_drink_preserves_the_unspent_slot():
    cfg, rows = archived_trace()
    row = dict(rows[0], play="drink:" + WATER, drink_slots=[WATER, WATER], drink_slot=1)
    s, _ = traces.resume_state([row], cfg)
    assert [d.name if d else None for d in s.drinks] == [WATER, None]
    assert s.score == 10


def test_midterm_turn_four_separates_bottle_rim_from_stage_edges():
    r, _ = capture("w10t4dial")
    frame = asyncio.run(r.frame())
    icons = road.read_battle_drinks(frame, zukan_root=DATA/"zukan", held_row=True)
    assert [n for _, n, _ in icons] == [WATER, WHEY]
    assert road.complete_drink_bar(frame, icons)
    # A missing first bottle is unknown. The second bottle alone cannot establish that it was consumed.
    assert not road.complete_drink_bar(frame, icons[1:])


def test_missing_first_slot_requires_same_hud_and_complete_positive_second_read():
    r, _ = capture("w10t4dial")
    frame = asyncio.run(r.frame())
    icons = road.read_battle_drinks(frame, zukan_root=DATA/"zukan", held_row=True)
    hand = [("存在感+", 0), ("ひと呼吸", 0), ("楽観的+", 0)]
    opening = dict(frame=frame, hand=hand, hp=25, score=2169, turns_left=7)
    obscured = frame.copy()
    cv2.circle(obscured, icons[0][2], round(.6*road._DRINK_MATCH_SIZE), (40, 40, 40), -1)
    current = dict(opening, frame=obscured)
    restored, complete = road.battle_drink_read(current, opening, DATA/"zukan")
    assert complete and [n for _, n, _ in restored] == [WATER, WHEY]
    for changed in (dict(turns_left=6), dict(score=2179), dict(hand=hand[::-1])):
        partial, complete = road.battle_drink_read(current, opening | changed, DATA/"zukan")
        assert not complete and [n for _, n, _ in partial] == [WHEY]


def test_empty_slots_overrule_older_inventory_but_obstruction_cannot():
    r, v = capture("w10t4dial")
    old = asyncio.run(r.frame())
    path = DATA / "produce/reviews/20261212-105104-t5.jpg"
    if not path.exists():
        pytest.skip("requires archived empty row")
    empty = cv2.imread(str(path))
    st = produce.ProduceState(run_id="empty", drinks=[WATER, WHEY])
    r.frame = lambda: asyncio.sleep(0, result=np.zeros_like(empty))
    asyncio.run(produce._recover_visible_drinks(r, st, v, battle=True))
    assert st.drinks == [WATER, WHEY]
    r.frame = lambda: asyncio.sleep(0, result=empty)
    asyncio.run(produce._recover_visible_drinks(r, st, v, battle=True))
    assert st.drinks == []
    hud = dict(frame=empty, turns_left=5, hand=[("a", 0)], score=5, hp=10)
    assert road.battle_drink_read(hud, dict(hud, frame=old), DATA/"zukan") == ([], True)
    hidden = dict(hud, frame=np.zeros_like(empty))
    assert road.battle_drink_read(hidden, dict(hud, frame=old), DATA/"zukan") == ([], False)


def test_midterm_full_hp_warning_requires_the_linked_drink():
    from gk.agent import exam_resume

    source = next(DATA.glob("produce/runs/20261213-124035-*.json"), None)
    if not source:
        pytest.skip("private midterm segment absent")
    saved = json.loads(source.read_text())
    name = exam_resume.interrupted_drink(DATA, source.stem, saved)
    assert name == "フレッシュビネガー"
    with (DATA / "produce/evidence" / source.stem / "events.jsonl").open() as log:
        for event in map(json.loads, log):
            if event["event"] == "scene":
                view = produce._as_view(event["scene"])
    guard = produce.ProduceGuard()
    assert not guard.classify(view).dangerous
    button = exam_resume.drink_cancel(view, name)
    assert button.text == "キャンセル"
    guard.check_tap(view, button.text, "cancel interrupted P-drink review", allow_cancel=True)
    guard.check_tap(view, "決定", f"confirm P-drink modal ({name})")
    assert not exam_resume.drink_cancel(view, WATER)


def test_midterm_inventory_count_recovery_only_from_linked_scan():
    from gk.agent import exam_resume

    source = next(DATA.glob("produce/runs/20261213-124853-*.json"), None)
    if not source:
        pytest.skip("private midterm inventory absent")
    saved = json.loads(source.read_text())
    assert exam_resume.same_exam_inventory(DATA, saved, 18)
    assert not exam_resume.same_exam_inventory(DATA, saved, 17)
    saved["campaign_origin"] = "other"
    assert not exam_resume.same_exam_inventory(DATA, saved, 18)


def test_supply_drink_transition_not_a_new_offer():
    folder = next(DATA.glob("produce/evidence/20261213-141712-*"), None)
    if not folder:
        pytest.skip("private supply review absent")
    state = produce.ProduceState.from_dict(json.loads((DATA/"produce/runs"/(folder.name+".json")).read_text()))
    state.history.pop()
    with (folder / "events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    from unittest.mock import patch
    with patch("gk.agent.terminal.rewards", side_effect=AssertionError("duplicate offer")):
        receipt = produce.scout_scene(scenes[-3]["scene"], state)
        assert receipt["recommendation"]["receipt_only"]
        assert state.drinks == ["烏龍茶"]
        state.history.append(dict(receipt, week=state.week, ts=scenes[-3]["scene"]["ts"]))
        bonus = produce.scout_scene(scenes[-2]["scene"], state)
        assert not bonus["planned_tap"]
        assert bonus["recommendation"]["action"] == "wait_reward_transition"
        assert produce.inspect_produce_screen(produce._as_view(scenes[-1]["scene"])).kind == "popup_reward"


def test_lesson_split_drink_title_requires_matching_effect():
    path = next(DATA.glob("produce/runs/20261213-152543-*.json"), None)
    if not path:
        pytest.skip("private W12 lesson receipt absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    with (DATA/"produce/evidence"/path.stem/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view = produce._as_view(row["scene"])
    _, name = produce._lesson_drink_receipt(view, state)
    assert name == "アイスコーヒー"
    view.find("集中+3").text = "集中+4"
    assert not produce._lesson_drink_receipt(view, state)


def test_lesson_drink_effect_wrap_and_stray_offer_tile():
    path = next(DATA.glob("produce/runs/20261213-153057-*.json"), None)
    if not path:
        pytest.skip("private W14 lesson receipt absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    with (DATA/"produce/evidence"/path.stem/"events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    with next(DATA.glob("produce/evidence/20261213-155923-*/events.jsonl")).open() as log:
        scenes = scenes[-3:] + [r for r in map(json.loads, log) if r["event"] == "scene"]
    for row in scenes:
        view = produce._as_view(row["scene"])
        _, name = produce._lesson_drink_receipt(view, state)
        assert name == "初星スペシャル青汁"
        if produce.inspect_produce_screen(view).kind == "drink_pick":
            assert produce.scout_scene(view, state)["screen"] == "popup_reward"
        view.find("札に").text = "札に追加"
        assert not produce._lesson_drink_receipt(view, state)


def test_lesson_recovery_drink_prefix():
    path = next(DATA.glob("produce/runs/20261213-163347-*.json"), None)
    if not path:
        pytest.skip("private W16 recovery drink absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    with (DATA/"produce/evidence"/path.stem/"events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    for row in scenes[-3:]:
        view = produce._as_view(row["scene"])
        _, name = produce._lesson_drink_receipt(view, state)
        assert name == "リカバリドリンク"
