"""Offline December 13 finals. Closing counters were transcribed from the saved HUDs."""
import asyncio
import json
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from gk.agent import road, trained_hand
from gk.agent.actions import Failed
from gk.agent.reader import Reader
from gk.config import CONFIG
from gk.exam import sim, traces


def archive(stamp):
    path = CONFIG.data / f"road/traces/葛城リーリヤ【Agitato】-produce-final-{stamp}.jsonl"
    if not path.exists():
        pytest.skip("private December 13 final absent")
    cfg = traces.compiled(json.loads(path.with_suffix(".config.json").read_text()))
    rows, marks = traces.read_file(path)
    return cfg, rows, marks[-1]


@pytest.mark.parametrize("digits", ["2 3", "2 2", "2 1"])
def test_duration_boxes_and_archived_line(digits):
    page = [{"text": "好調", "box": [104, 46, 50, 24]},
            {"text": digits[0], "box": [104, 73, 14, 24]},
            {"text": digits[-1]+"ターン", "box": [120, 73, 60, 24]}]
    expected = int(digits.replace(" ", ""))
    status = road.parse_statuses([page])["好調"]
    assert status["turns"] == status["n"] == expected
    old = dict(line=digits+"ターン", turns=int(digits[-1]), n=2)
    assert traces.observed_buff(SimpleNamespace(turn=6, good=expected), "good", old) == expected


def test_cost_and_tick_already_accounted_for():
    m = road.Mirror(["最高傑作"], [17.88]*12, 36, sim.load_cards())
    m.s.turn, m.s.good, m.s.perfect = 9, 50, 3
    m.sync_hand(["最高傑作"])
    sim.apply(m.s, m.s.hand[0], m.rng)
    assert m.s.good == 45
    for status in ({"turns": 2}, {"turns": 50}, {"turns": 145}, {"line": "45ターン2ターン"},
                   {"turns": 44, "ambiguous": True}):
        m.sync_status({"好調": status}, None, None)
        assert m.s.good == 45


def test_retry_opening_once():
    cfg, rows, _ = archive(1797184681)
    m = traces.Mirror(cfg, 1)
    m.sync(rows[0], True)
    assert (m.s.focus, m.s.genki, m.s.stamina) == (13, 2, 36)
    assert not m.s.fresh
    assert [m.s.cards[i].name for i in m.s.hand] == cfg["deck_read"]["zones"]["手札"]
    after, _ = traces.resume_state(rows[:1], cfg)
    assert (after.focus, after.genki, after.stamina) == (17, 0, 34)
    assert "good" in after.fresh
    assert list(after.pct["score_boost"]) == [(15, None)]


@pytest.mark.parametrize("stamp,focus,good,total", [
    (1797183943, 67, 65, 207892),   # hud-072.png, captured 1797184333.355299
    (1797184681, 77, 102, 388906),  # hud-025.png, captured 1797187236.2748196
])
def test_final_with_independent_closing_hud(stamp, focus, good, total):
    cfg, rows, terminal = archive(stamp)
    assert rows[-1]["play"] == "最高傑作"
    assert terminal["score"] == total
    state, _ = traces.resume_state(rows[:-1], cfg)
    if stamp == 1797184681:
        assert state.good == good
    segment, filename = ("174435", "hud-072.png") if stamp == 1797183943 else ("183731", "hud-025.png")
    path = next(CONFIG.data.glob(f"produce/evidence/20261213-{segment}*/{filename}"), None)
    if path is None:
        pytest.skip("private closing HUD absent")
    run = SimpleNamespace(service=SimpleNamespace(reader=Reader()))
    statuses = {"集中": {"line": str(focus), "n": focus},
                "好調": {"line": f"{good}ターン", "turns": good}}
    asyncio.run(road.corroborate_statuses(run, cv2.imread(str(path)), statuses))
    assert all(d.get("corroborated") for d in statuses.values())
    rows[-1]["statuses"] = statuses
    state, _ = traces.resume_state(rows, cfg)
    assert (state.good, state.score) == (good-5, total)


def test_effective_score_survives_replay_for_only_the_marked_copy():
    cfg, rows, _ = archive(1797184681)
    records = trained_hand.mixed(cfg)
    assert "一発勝負+" in records and cfg["deck"].count("一発勝負+") == 1
    name = "エキサイト+"
    text = "スコア+13絶好調6ターン好調2ターン"
    assert trained_hand.battle_score(name, records[name], text) == 13
    for bad in (text[:-5], text.replace("6", "5"), "体力消費2"+text):
        assert trained_hand.battle_score(name, records[name], bad) is None
    index = next(i for i, row in enumerate(rows) if row["play"] == name)
    row = rows[index]
    row["play_slot"] = row["hand"].index(name)
    row["hand_instances"] = {str(row["play_slot"]): dict(name=name, custom=True, battle_score=13)}
    state, _ = traces.resume_state(rows[:index+1], cfg)
    assert sorted(c.effects[0].value for c in state.cards if c.name == name) == [10, 13]
    assert state.lib[name].effects[0].value == 10


@pytest.mark.parametrize("x", [None, 500])
def test_recover_drift_only_with_verified_live_hud(monkeypatch, x):
    run = SimpleNamespace(frame=AsyncMock(return_value=object()))
    hud = dict(turns_left=4, score=700, hp=30, skip=True, select=True, frame=object(), deselect=(2, 3))
    monkeypatch.setattr(road.battle_targets, "tooltip", lambda _: True)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda _, at: (3, 4) if at is None else None)
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "_deselect_lift", AsyncMock())
    monkeypatch.setattr(road, "observe_late_hud", AsyncMock(return_value=None))
    assert asyncio.run(road.reconsider_exam_lift(run, [], hud, x)) == "replan"
    assert asyncio.run(road.reconsider_exam_lift(run, [], dict(hud, score=500), x)) is None
    road._deselect_lift.assert_awaited_once_with(run)


@pytest.mark.parametrize("toolbar,focus", [(False, 3), (True, 0), (True, 3)])
def test_coffee_requires_confirmed_toolbar_and_delta(monkeypatch, toolbar, focus):
    name = "アイスコーヒ一"
    before = road.Mirror(["最高傑作"], [1.]*12, 36, sim.load_cards(), drinks=[name])
    trial = road.Mirror(["最高傑作"], [1.]*12, 36, sim.load_cards(), drinks=[name])
    trial.play_drink(0)
    run = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG))
    hud = dict(turns_left=10, frame=object(), skip=True)
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **kw: [])
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: toolbar)
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"集中": {"n": focus}}))
    result = road.reconcile_drink(run, before, trial, [], hud, name)
    if toolbar and focus == 3:
        asyncio.run(result)
    else:
        with pytest.raises(Failed, match="unresolved"):
            asyncio.run(result)
    assert before.s.focus == 0 and before.remaining_drinks() == ["アイスコーヒー"]

def test_transient_mismatch_keeps_card_and_turn_cap_survives_hand_changes():
    counts = Counter()
    failure = trained_hand.CardReadMismatch("楽観的+", None)
    decision = (4, ("楽観的+", "眠気"), 15, 0, 123)
    assert not road.exclude_mismatch(counts, decision, failure, "exclude")
    assert road.exclude_mismatch(counts, decision, failure, "exclude")
    for score in (124, 125):
        assert not road.exclude_mismatch(counts, (4, score), failure, "replan")
    with pytest.raises(trained_hand.CardReadMismatch):
        road.exclude_mismatch(counts, (4, 126), failure, "replan")
    assert not road.exclude_mismatch(counts, (5, 126), failure, "exclude")


@pytest.mark.parametrize("raw,expected", [
    ("6ターン", 6),
    ("6タ-ン", 6),
    ("6タン", 6),
    ("6タ-", 6),
    ("6ター", 6),
    ("6タ", 6),
    ("6夕ーン", 6),
    ("6夕ン", 6),
    ("6夕-ン", 6),
    ("2 3タ-ン", 23),
])
def test_duration_line_and_observed_buff_accept_broken_turn_suffixes(raw, expected):
    assert traces.duration_line(raw) == f"{expected}ターン"
    page = [
        {"text": "好調", "box": [104, 46, 50, 24]},
        {"text": raw, "box": [104, 73, 70, 24]},
    ]
    parsed = road.parse_statuses([page])["好調"]
    assert parsed["line"] == f"{expected}ターン"
    assert parsed["turns"] == parsed["n"] == expected
    assert traces.observed_buff(SimpleNamespace(turn=2, good=expected), "good", parsed) == expected


@pytest.mark.parametrize("bad_line", [
    "45ターン2ターン",
    "4206 好調の増加量を2追加 X",
    "好調消費1ターン",
    "アクティブスキルカード使用時、スコア+5 至高のエンタメ+",
    "6ターン目",
])
def test_observed_buff_still_rejects_ambiguous_or_effect_lines(bad_line):
    assert traces.observed_buff(SimpleNamespace(turn=2, good=6), "good", {"line": bad_line, "turns": 6, "n": 6}) is None


def test_parse_statuses_ignores_known_status_description_lines():
    page = [
        {"text": "好調", "box": [104, 46, 50, 24]},
        {"text": "6タ-ン", "box": [104, 73, 70, 24]},
        {"text": "好調の増加量を2追加", "box": [104, 102, 200, 22]},
        {"text": "集中", "box": [104, 146, 50, 24]},
        {"text": "12", "box": [104, 173, 30, 24]},
        {"text": "集中が3以上の場合、追加で+1", "box": [104, 202, 220, 22]},
        {"text": "好調消費1ターン", "box": [104, 242, 160, 22]},
    ]
    st = road.parse_statuses([page])
    assert set(st) == {"好調", "集中"}
    assert st["好調"] == {"line": "6ターン", "turns": 6, "n": 6}
    assert st["集中"] == {"line": "12", "n": 12}
    assert not any(k.startswith("?") for k in st)


@pytest.mark.parametrize("status_info,ok", [
    ({"line": "6タ-ン", "turns": 6, "n": 6}, True),
    ({"line": "5ターン", "turns": 5, "n": 5}, False),
    ({"line": "45ターン2ターン", "turns": 6, "n": 45}, False),
])
def test_vitamin_drink_reconcile_handles_broken_turn_ocr_and_rejects_bad_values(monkeypatch, status_info, ok):
    name = "ビタミンドリンク"
    before = road.Mirror(["最高傑作"], [1.0] * 12, 36, sim.load_cards(), drinks=[name])
    before.s.good = 3
    trial = road.Mirror(["最高傑作"], [1.0] * 12, 36, sim.load_cards(), drinks=[name])
    trial.s.good = 3
    trial.play_drink(0)
    assert trial.s.good == 6

    run = SimpleNamespace(service=SimpleNamespace(cfg=CONFIG))
    hud = dict(turns_left=10, frame=object(), skip=True)
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **kw: [])
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value={"好調": status_info}))
    coro = road.reconcile_drink(run, before, trial, [], hud, name)
    if ok:
        asyncio.run(coro)
    else:
        with pytest.raises(Failed, match="unresolved"):
            asyncio.run(coro)
    assert before.s.good == 3 and before.remaining_drinks() == [name]


def test_corroborate_statuses_normalizes_duration_line_across_hud_and_popup(monkeypatch):
    run = SimpleNamespace(service=SimpleNamespace(reader=object()))
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(road.battle_targets, "dial", lambda _f: (20, 40, 80))
    monkeypatch.setattr(
        road,
        "ocr_regions",
        AsyncMock(return_value={"0": [{"text": "12タ-ン", "box": (10, 10, 30, 12)}]}),
    )
    found = {"好調": {"line": "12タン", "turns": 12, "n": 12}}
    asyncio.run(road.corroborate_statuses(run, frame, found))
    assert found["好調"].get("corroborated") is True


def test_read_popup_texts_stops_on_pixel_unchanged_scroll_without_ocr_flicker_loop(monkeypatch):
    async def fast_nap(r, s):
        return None

    monkeypatch.setattr(road, "nap", fast_nap)

    f0 = np.full((240, 240, 3), 10, dtype=np.uint8)
    f1 = np.full((240, 240, 3), 60, dtype=np.uint8)
    # Foot reached: identical center region, differing only in a top/edge border outside (0.12..0.88, 0.12..0.78).
    f2 = f1.copy()
    f2[:10, :10] = 200

    ocr_calls = 0

    def fake_reader(img):
        nonlocal ocr_calls
        ocr_calls += 1
        # Even if OCR would flicker between 6ターン and 6タ-ン on unmoved f2, f2 must never be OCR'd.
        if img is f0:
            return {"elements": [{"text": "集中 3", "box": (0.2, 0.3, 0.2, 0.05)}]}
        if img is f1:
            return {"elements": [{"text": "好調 6ターン", "box": (0.2, 0.4, 0.2, 0.05)}]}
        raise AssertionError("unchanged scroll frame should not be OCR'd")

    wheel_calls = 0

    async def fake_wheel(*args):
        nonlocal wheel_calls
        wheel_calls += 1

    frames = iter([f0, f1, f2])

    async def fake_frame():
        return next(frames)

    run = SimpleNamespace(
        service=SimpleNamespace(reader=fake_reader),
        frame=fake_frame,
        wheel=fake_wheel,
    )
    pages = asyncio.run(road.read_popup_texts(run, 5, (200, 400), to_end=True))
    assert wheel_calls == 2
    assert ocr_calls == 2
    assert [[e["text"] for e in page] for page in pages] == [
        ["集中 3"],
        ["好調 6ターン"],
        ["好調 6ターン"],
    ]
