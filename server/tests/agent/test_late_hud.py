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
def test_t11_clipped_shield_requires_agreement_with_two_detected_digits(key):
    _, frame = saved(key)
    box = road.battle_targets.exam_regions(frame)[1]["genki"]
    count = road.shield_digits(frame, box)
    assert count == 2
    got = {"genki": [{"text": "2"}], "genki_inv": [], "genki_alt": [{"text":"12"}]}
    assert road.shield_value(got, count) is None
    assert road.shield_value(dict(got, genki=[]), count) == 12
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


@pytest.mark.parametrize("changed", ["settled", "hand", "turn"])
def test_second_t12_decision_rechecks_delayed_score_without_playing(monkeypatch, changed):
    """Use the prior trace to identify the dark remaining tile. A changed hand must never inherit proof."""
    import json
    from gk.agent import trained_hand

    scene, frame = saved("w18t12")
    trace = next((CONFIG.data/"road/traces").glob("*Agitato*1797101489.jsonl"), None)
    if trace is None:
        pytest.skip("requires the original W18 final trace")
    played = next(row for row in map(json.loads,trace.read_text().splitlines())
                  if row.get("turn") == 12 and row.get("play") == "存在感+")
    assert played["hand"] == ["楽観的+", "存在感+", "眠気"]
    assert played["hand_instances"]["0"]["custom"] is False
    # This is a fixture label, not permission to resolve arbitrary OCR aliases.
    hand = []
    for label,name in (("楽観的+", "楽観的+"), ("民氨", "眠気")):
        el, = [e for e in scene.elements if e.text == label]
        hand.append((name, el.centre[0]*frame.shape[1]))
    score = int(scene.find("77125").text)
    stale = dict(frame=frame, hand=list(hand), turns_left=1, hp=19, genki=9, score=played["hud"]["score"],
                 select=False, skip=True, type="vi", mult=1982)
    fresh = dict(stale, score=score)
    if changed == "hand":
        fresh["hand"] = list(reversed(hand))
    if changed == "turn":
        fresh["turns_left"] += 1
    r = host(monkeypatch, [scene]*2, [fresh, fresh])
    log = []
    r.step = lambda text: asyncio.sleep(0, result=log.append(text))
    s = SimpleNamespace(hand=[0,1], cards=[SimpleNamespace(name=n) for n,_ in hand],
                        score=stale["score"], stamina=19, genki=9)
    monkeypatch.setattr(road, "select_card", lambda *_: asyncio.sleep(0, result=("ok", hand[0][0])))
    monkeypatch.setattr(trained_hand, "read_preview", lambda *_: asyncio.sleep(0, result=False))
    monkeypatch.setattr(road, "_deselect_lift", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(road, "wait_ready", lambda *a, **kw: asyncio.sleep(0, result=fresh))
    monkeypatch.setattr(trained_hand.instances, "align_hand", lambda *_, **kw: None)
    decision = trained_hand.identify(r, s, stale, hand, [n for n,_ in hand], {hand[0][0]: {}})
    if changed == "settled":
        assert asyncio.run(decision) == {"0": {"name": "楽観的+", "custom": False}}
        assert s.score == stale["score"] == score
    else:
        with pytest.raises(Failed):
            asyncio.run(decision)
        assert s.score == played["hud"]["score"]


def test_midterm_reinforcement_does_not_shift_slot_centres():
    import json
    folder = next(CONFIG.data.glob("produce/evidence/20261213-125245-*"), None)
    if not folder:
        pytest.skip("private midterm archive absent")
    with (folder / "events.jsonl").open() as log:
        row = next(r for r in map(json.loads, log) if (r.get("image") or {}).get("file") == "scene-032.png")
    frame = cv2.imread(str(folder / row["image"]["file"]))
    view = View.parse(row["scene"])
    hand = [("静かな意志", 107.5), ("大胆不敵+", 250.33), ("エキサイト+", 451.67)]
    slots = road.visible_exam_slots(view, frame, hand)
    assert [n for n, _ in slots] == [n for n, _ in hand]
    assert slots[1][1] == view.find("大胆不敵++").centre[0] * frame.shape[1]
    assert not road.visible_exam_slots(view, frame, [hand[0], ("大胆不敵", 250.33), hand[2]])


def test_dim_legend_label_on_two_independent_lesson_frames():
    from gk.agent.reader import Reader
    folder = next(CONFIG.data.glob("produce/evidence/20261213-151026-*"), None)
    if not folder:
        pytest.skip("private W12 HUD absent")
    run = SimpleNamespace(service=SimpleNamespace(reader=Reader()))
    names = ["エキサイト+", "大声援+", "最高傑作"]
    for path in sorted(folder.glob("hud*.png"))[-3:]:
        frame = cv2.imread(str(path))
        hud = dict(frame=frame, hand=[(name,frame.shape[1]*i) for name,i in zip(names, (.2,.5))])
        hand = asyncio.run(road.lesson_contrast_hand(run, hud, names))
        assert [n for n,x in hand] == names


@pytest.mark.parametrize("narrow", [True, False])
def test_lesson_dark_first_card_does_not_shift_the_other_slots(narrow):
    from gk.agent.reader import Reader
    folder = CONFIG.data / "produce/reviews"
    path = folder / "20261213-151548-w12.jpg"
    if not path.is_file():
        pytest.skip("private W12 lesson hand absent")
    frame = cv2.imread(str(path))
    run = SimpleNamespace(service=SimpleNamespace(reader=Reader()))
    names = sorted(road.load_cards())
    if narrow:
        import json
        cfg = next(CONFIG.data.glob("road/traces/*1797174374.config.json"))
        names = sorted(set(json.loads(cfg.read_text())["deck"]) | {"眠気"})
    hud = asyncio.run(road._read_lesson_hud(run, frame, names,
                                            {"clear_score":190, "perfect_score":400}))
    expected_devil = "なりきりデビル+" if narrow else "なりきりデビル"
    assert [name for name, _ in hud["hand"]] == ["眠気", expected_devil, "スリリング", "軌道修正+"]
    assert hud["turns_left"] == 3 and hud["score"] == 155


def test_w16_card_art_cannot_be_a_goal_dial():
    path = CONFIG.data / "produce/reviews/20261213-161225-w16.jpg"
    if not path.is_file():
        pytest.skip("private W16 hand absent")
    image = cv2.imread(str(path))
    regions = road.lesson_boxes(image)
    assert regions and road.lesson_turn(image, regions, None) == 4
    assert regions["meter"][1] < regions["hand"][1]


def test_w16_split_merged_lesson_labels():
    import json
    from gk.agent.reader import Reader
    path = CONFIG.data / "produce/reviews/20261213-162330-w16.jpg"
    if not path.is_file():
        pytest.skip("private W16 T7 hand absent")
    cfg = next(CONFIG.data.glob("road/traces/*1797178753.config.json"))
    names = sorted(set(json.loads(cfg.read_text())["deck"]) | {"眠気"})
    frame = cv2.imread(str(path))
    run = SimpleNamespace(service=SimpleNamespace(reader=Reader()))
    hud = asyncio.run(road._read_lesson_hud(run, frame, names, {"clear_score":455, "perfect_score":800}))
    assert [name for name, _ in hud["hand"]] == ["眠気", "エキサイト+", "無自覚チャーム+", "ひと呼吸+"]
    assert hud["turns_left"] == 2 and hud["score"] == 734


def test_card_motion_waits_for_preview_to_disappear():
    folder = next(CONFIG.data.glob("produce/evidence/20261213-173935-*"), None)
    if not folder:
        pytest.skip("private W18 preview absent")
    frames = [cv2.imread(str(folder/f"hud-{i:03}.png")) for i in (18,19)]
    assert road.battle_targets.tooltip(frames[0])
    row = road.battle_targets.card_row(frames[1])
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0,result=frames.pop(0)))
    y, _ = asyncio.run(road._card_motion(run, road.battle_targets.tooltip(frames[0])[0]))
    assert y == sum(row)/2 and not frames
