"""Replay the five campaign timeouts without a display, controller, network or game input."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
import time

import cv2
import pytest

from gk.agent import road, shop_resume
from gk.agent.actions import Failed
from gk.agent.scene import View
from gk.config import CONFIG

# Recorded HUD fields. Labels and their positions come from the archived scenes.
# W14's second plus represents temporary reinforcement of an already upgraded card.
READS = {
    "105104-t5": (4, 21, 0, 143, None, None, ["眠気", "思考の基本", "大胆不敵+"]),
    "reopen-w10t2": (9, 25, 11, 0, "da", 1209, ["眠気", "ステージングの基本", "スリリング+"]),
    "reopen-w10t4dial": (7, 25, 4, 2169, "vi", 1865, ["存在感+", "ひと呼吸", "楽観的+"]),
    "w14t2": (7, 26, 2, 27, None, None, ["成功への道筋+", "国民的アイドル+", "楽観的++"]),
    "w18t11": (2, 19, 12, 55745, "da", 1466, ["大胆不敵+", "楽観的+", "ひと呼吸"]),
}


def saved(key):
    path = CONFIG.data / "produce/reviews" / f"20261212-{key}.json"
    if not path.is_file() or not path.with_suffix(".jpg").is_file():
        pytest.skip("requires " + key)
    return shop_resume.scene(path), cv2.imread(str(path.with_suffix(".jpg")))


def replay(key):
    view, frame = saved(key)
    left, hp, shield, score, kind, mult, labels = READS[key.removesuffix("b")]
    hand = []
    for label in labels:
        el, = [e for e in view.elements if e.kind != "tile" and e.text == label]
        hand.append((label.replace("++", "+"), el.centre[0] * frame.shape[1]))
    assert hand == sorted(hand, key=lambda x: x[1]) and view.find("SKIP")
    if kind is None:
        assert road.lesson_turn(frame, road.lesson_boxes(frame), None) == left
    return view, dict(frame=frame, hand=hand, turns_left=left, hp=hp, genki=shield, score=score,
                      select=False, skip=True, type=kind, mult=mult, lesson_dial=kind is None)


def host(monkeypatch, scenes, observations):
    """Feed recorded images at simulated fresh delivery times. Any input is a test failure."""
    reads = iter(observations)
    stream = iter(scenes)
    async def forbidden(*args, **kwargs):
        pytest.fail("the observation path attempted input")
    async def scene(want=None, what=None, timeout=None):
        obj = next(stream)
        if isinstance(obj, Exception):
            raise obj
        return replace(obj, ts=time.time()+next(clock)) if obj.ts else obj
    async def read(*args):
        return next(reads)
    clock = iter(range(1, 12))
    monkeypatch.setattr(road, "read_hud", read)
    return SimpleNamespace(scene=scene, tap=forbidden, poke=forbidden, road_produce=True, tapped_at=0)


@pytest.mark.parametrize("key", list(READS))
def test_five_stops_recover_from_fresh_evidence(monkeypatch, tmp_path, key):
    view, hud = replay(key)
    other, second = replay("w18t11b") if key == "w18t11" else (view, dict(hud))
    # Deliberately break the sequence with a stale frame and an incomplete read.
    r = host(monkeypatch, [replace(view, ts=0), view, view, other],
             [dict(hud, hand=[]), hud, second])
    r.frame = lambda: asyncio.sleep(0, result=hud["frame"])
    r.service = SimpleNamespace(cfg=SimpleNamespace(logs=tmp_path))
    got = asyncio.run(road.wait_ready(r, [], timeout=0))
    assert road.same_battle_decision(hud, got)
    assert got["hand_count"] == 3 and not got["hand_partial"]


@pytest.mark.parametrize("key", ["w18t11", "w18t11b"])
def test_t11_clipped_shield_uses_two_detected_digits(key):
    _, frame = saved(key)
    box = road.battle_targets.exam_regions(frame)[1]["genki"]
    count = road.shield_digits(frame, box)
    assert count == 2
    got = {"genki": [{"text": "2"}], "genki_inv": [], "genki_alt": [{"text":"12"}]}
    assert road.shield_value(got, count) == 12
    assert road.shield_value(dict(got, genki_inv=[{"text":"13"}]), count) is None
    assert road.shield_value(dict(got, genki_alt=[]), count) is None


def test_t11_stale_genki_must_be_rechecked_after_training_preview(monkeypatch):
    view, initial = replay("w18t11")
    next_view, later = replay("w18t11b")
    r = host(monkeypatch, [view, view, view, next_view], [dict(initial,genki=2)]*2+[initial,later])
    result = asyncio.run(road.observe_late_hud(r, [], expected=initial))
    assert result["genki"] == 12


@pytest.mark.parametrize("bad", [
    {"select": True}, {"skip": False}, {"hand_partial": True}, {"hand": []}, {"turns_left": 1},
    {"genki": 2}, {"hp": 18}, {"score": 55746}, {"type": "vi"}, {"mult": 1982},
])
def test_unverified_or_changed_t11_cannot_release_preview(monkeypatch, bad):
    scene, hud = replay("w18t11")
    r = host(monkeypatch, [scene]*6, [dict(hud, **bad)]*6)
    with pytest.raises(Failed, match="unresolved"):
        asyncio.run(road.observe_late_hud(r, [], expected=hud))


def test_w10_t4_closes_verified_overlay_once_then_observes(monkeypatch):
    overlay, frame = saved("reopen-w10t3")
    view, settled = replay("reopen-w10t4dial")
    blank = dict(settled, hand=[], skip=False, turns_left=None)
    r = host(monkeypatch, [overlay], [blank, settled, settled])
    r.frame = lambda: asyncio.sleep(0, result=frame)
    closed = []
    async def close(el, why):
        assert el == road.status_overlay_close(overlay, frame)
        closed.append(why)
    r.tap = close
    monkeypatch.setattr(road, "skip_changes", lambda *a, **kw: asyncio.sleep(0, result=False))
    monkeypatch.setattr(road, "nap", lambda *a: asyncio.sleep(0))
    result = asyncio.run(road.wait_ready(r, []))
    assert result["turns_left"] == 7 and len(closed) == 1


def test_stale_frames_repeated_dialog_and_hard_fault_never_trigger_input(monkeypatch):
    view, hud = replay("w18t11")
    dialog = View([replace(view.elements[0], kind="dialog", text="未確認")], view.ts)
    stale = replace(view, ts=0)
    r = host(monkeypatch, [stale, dialog, Failed("waited 3s"), dialog, stale, dialog], [])
    with pytest.raises(Failed, match="unresolved"):
        asyncio.run(road.observe_late_hud(r, [], prior=hud))
    r = host(monkeypatch, [Failed("transport gone")], [])
    with pytest.raises(Failed, match="transport gone"):
        asyncio.run(road.observe_late_hud(r, []))


def test_verified_terminal_never_resumes_a_copy_decision(monkeypatch):
    view, hud = replay("w18t11")
    end = View([replace(view.elements[0], kind="text", text="不合格")], view.ts)
    r = host(monkeypatch, [end, end], [])
    assert asyncio.run(road.observe_late_hud(r, [])) is None
    with pytest.raises(Failed):
        asyncio.run(road.observe_late_hud(r, [], expected=hud))


def test_moving_two_card_hand_cannot_validate_stale_slot(monkeypatch):
    import json

    files = sorted((CONFIG.data/"road/traces").glob("*Agitato*1797101489.lift-1797103056695111168.json"))
    if not files:
        pytest.skip("requires the archived two-card training preview")
    raw = json.loads(files[0].read_text())
    scene = View.parse(raw["scene"])
    frame = cv2.imread(str(files[0].with_suffix(".jpg")))
    assert not road.battle_targets.tooltip(frame)
    assert not road.battle_targets.selected_card(frame, raw["slot_x"])
    hand = [(e.text, e.centre[0]*frame.shape[1]) for e in scene.elements if e.text in ("楽観的+", "ひと呼吸")]
    hand.sort(key=lambda row: row[1])
    assert len(hand) == 2 and hand[0][0] == raw["meant"]
    current = dict(frame=frame, hand=hand, turns_left=2, hp=19, genki=9, score=55745,
                   select=False, skip=True, type="da", mult=1466)
    old = dict(current, hand=[(raw["meant"], raw["slot_x"]), hand[1]])
    from gk.agent import trained_hand

    r = host(monkeypatch, [scene]*6, [current]*6)
    r.frame = lambda: asyncio.sleep(0, result=frame)
    r.service = SimpleNamespace(reader=lambda _: raw["scene"])
    fixed = asyncio.run(trained_hand.current_slots(r, dict(old), [n for n, _ in hand]))
    assert fixed["hand"] == hand and not road.same_battle_decision(old, fixed)

    with pytest.raises(Failed, match="unresolved"):
        asyncio.run(road.observe_late_hud(r, [], expected=old))


def test_lesson_transition_must_match_preview_before_countdown(monkeypatch):
    scene, hud = replay("w14t2")
    r = host(monkeypatch, [scene]*6, [hud]*6)
    r.road_lesson = dict(clear_score=280, perfect_score=550)
    with pytest.raises(Failed, match="unresolved"):
        asyncio.run(road.observe_late_hud(r, [], preview=(7, 252)))
    r = host(monkeypatch, [scene]*2, [hud]*2)
    r.road_lesson = dict(clear_score=280, perfect_score=550)
    assert asyncio.run(road.observe_late_hud(r, [], preview=(7, 253)))["score"] == 27
