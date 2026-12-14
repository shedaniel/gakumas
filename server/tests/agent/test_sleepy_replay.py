"""Preserve missing status counters and check the legal hand against archived control states."""
import asyncio
import json
import random
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import road
from gk.agent.actions import Failed
from gk.config import CONFIG
from gk.exam import sim, traces

DATA = CONFIG.data


def archive(stamp, *, signature=True):
    path = next((DATA / "road/traces").glob(f"*-{stamp}.jsonl"), None)
    if not path or not traces.snapshot_path(path).is_file():
        pytest.skip("requires the captured December 12 lesson and midterm traces")
    cfg = json.loads(traces.snapshot_path(path).read_text())
    if not signature:
        cfg["items"] = [text for text in cfg["items"] if "手札の眠気" not in text]
    return traces.compiled(cfg), traces.read_file(path)[0]


@pytest.mark.parametrize("stamp,turn,action,points", [
    ("1797084408", 7, "SKIP", 48), ("1797087333", 9, "眠気", 3470),
])
@pytest.mark.parametrize("signature", [False, True])
def test_cost_and_score_require_an_actual_legal_card_and_item(stamp, turn, action, points, signature):
    cfg, rows = archive(stamp, signature=signature)
    index = next(i for i, r in enumerate(rows) if r["turn"] == turn and r["play"] == action)
    s = traces.run(rows, cfg, follow=True, upto=index)[-1]["state"]
    hand = [(s.cards[i].name, x) for x, i in enumerate(s.hand)]
    sleepy = [i for i in s.hand if s.cards[i].name == "眠気"]
    assert len(sleepy) == (2 if turn == 7 else 3)
    for inst in sleepy:
        assert sim.stamina_cost(s, inst) == 0 and sim.playable(s, inst)
    if turn == 7:
        assert s.stamina == 1 and s.genki == 0
        for i in s.hand[2:]:
            with pytest.raises(Failed, match="unplayable"):
                road._playable_card_x(s, i, hand)
    score, hp = s.score, s.stamina
    sim.apply(s, sleepy[0], random.Random(0))
    assert (s.score-score, s.stamina) == (points if signature else 0, hp)


def test_midterm_preserves_ticks_and_matches_every_gain_from_turn_seven():
    cfg, rows = archive("1797087333")
    seen = []

    def observe(i, s, action, event):
        if rows[i]["turn"] >= 7:
            seen.append((s.good, s.perfect))

    events = traces.run(rows, cfg, follow=True, on_play=observe, upto=len(rows))
    assert seen == [(33, 4), (33, 4), (36, 4), (39, 4), (39, 4), (38, 3), (41, 2), (40, 1)]
    for e in events:
        if e["at"] == "play" and e["turn"] >= 7 and e["row"]+1 < len(rows):
            i = e["row"]
            assert e["gain"] == rows[i+1]["hud"]["score"] - rows[i]["hud"]["score"]


def test_explicit_zero_beats_a_missing_or_clipped_status():
    mirror = traces.Mirror.__new__(traces.Mirror)
    mirror.s = SimpleNamespace(good=9, perfect=4, focus=22, impression=12, motivation=1,
                               tbuff={}, pct={}, cost_cut=0)
    mirror.challenge = False
    mirror.sync({"hud": {}, "statuses": {"好調": {"line": ""}}}, True)
    assert (mirror.s.good, mirror.s.perfect, mirror.s.focus) == (9, 4, 22)
    mirror.sync({"hud": {}, "statuses": {"好調": {"turns": 0}, "集中": {"n": 4}}}, True)
    assert (mirror.s.good, mirror.s.perfect, mirror.s.focus) == (0, 4, 4)


def test_w7_grounding_rejects_any_changed_state_or_missing_label(monkeypatch):
    cfg, rows = archive("1797084408")
    index = next(i for i, r in enumerate(rows) if r["turn"] == 7 and r["play"] == "SKIP")
    s = traces.run(rows, cfg, follow=True, upto=index)[-1]["state"]
    path = DATA / "produce/reviews/20261212-reopen-w7t7.json"
    if not path.exists():
        pytest.skip("requires W7 T7 battle capture")
    raw = json.loads(path.read_text())["payload"]
    run = SimpleNamespace(service=SimpleNamespace(reader=lambda frame: raw))
    hand = list(zip(rows[index]["hand"], (128, 249, 393, 481)))
    hud = dict(lesson_dial=True, skip=True, select=False, hand=hand, score=98, hp=1, genki=0, turns_left=2,
               frame=cv2.imread(str(path.with_suffix(".jpg"))))
    fresh = dict(hud)
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=fresh))
    assert asyncio.run(road._verified_lesson_x(run, s, 0, hud, hand, [])) == pytest.approx(76.5, abs=1)
    assert asyncio.run(road._verified_lesson_x(run, s, 1, hud, hand, [])) == pytest.approx(200, abs=1)
    for diff in (dict(hp=2), dict(score=None), dict(genki=1), dict(hand_partial=True), dict(turns_left=1),
                 dict(hand=hand[::-1]), dict(skip=False), dict(select=True)):
        fresh = dict(hud, **diff)
        with pytest.raises(Failed):
            asyncio.run(road._verified_lesson_x(run, s, 0, hud, hand, []))


@pytest.mark.parametrize("turn", [0, 1])
def test_opening_status_numbers_override_estimates(turn):
    state = SimpleNamespace(turn=turn, good=9, focus=22)
    assert traces.observed_buff(state, "good", {"turns": 0}) == 0
    assert traces.observed_buff(state, "focus", {"n": 4}) == 4


def test_short_duration_correction_requires_consistent_adjacent_reads():
    pending = {}

    def read(turn, current, line):
        return traces.observed_buff(SimpleNamespace(turn=turn, perfect=current), "perfect",
                                    {"line": line}, pending=pending)

    assert read(5, 21, "6ターン") is None
    assert read(6, 20, "5ターン") is None
    assert read(7, 11, "6ターン") is None
    assert read(7, 11, "6ターン") is None
    assert read(8, 8, "4ターン") == 4
    assert read(9, 7, "3ターン") is None
    assert read(10, 6, "0ターン") is None
    assert read(11, 5, "1ターン") is None
