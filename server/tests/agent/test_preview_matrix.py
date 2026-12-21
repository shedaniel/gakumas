"""Exercise the live preview path with archived W10 exam and W12 lesson frames."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import battle_targets, exam_resume, road
from gk.agent.actions import Failed
from gk.agent.scene import El, View
from gk.config import CONFIG


def capture(key):
    path = CONFIG.data / "produce/reviews" / f"20261212-{key}.json"
    if not path.is_file():
        pytest.skip(f"requires archived {key} scene")
    return cv2.imread(str(path.with_suffix(".jpg"))), json.loads(path.read_text())["payload"]


def test_exact_w12_split_title_requires_its_own_marker_and_both_halves():
    frame, raw = capture("w12t6")
    original = "ステージングの基本"
    view = View.parse(raw)
    seen = exam_resume.preview(frame, view, [original])
    assert seen and seen[0] == original+"+"
    assert seen[1] == battle_targets.selected_card(frame, None)[0]
    for bad in ("ステップの基本", "眠気", "演出計画"):
        assert not exam_resume.preview(frame, view, [bad])
    for text in ("ステー", "グの基本+", "ステージングの基本+", "SELECT"):
        bad = deepcopy(view)
        next(e for e in bad.elements if e.text == text).text = text.removesuffix("+") if text.endswith("+") else ""
        # Removing the upgrade from the tooltip is proof of a different variant
        # only if the base itself is owned. It cannot prove the upgraded choice.
        proposal = exam_resume.preview(frame, bad, [original])
        assert not proposal or proposal[0] != seen[0]
    bad = deepcopy(view)
    select = next(e for e in bad.elements if e.text == "SELECT")
    select.box = next(e.box for e in view.elements if e.text == "SKIP")
    assert not exam_resume.preview(frame, bad, [original])


def invoke(monkeypatch, mode, *, retry=False, temporary=True, error=None):
    lesson = mode == "lesson"
    selected, raw = capture("w12t6" if lesson else "reopen-w10t7b")
    idle, raw_idle = capture("w12t3" if lesson else "reopen-w10t7")
    base = "ステージングの基本" if lesson else "ステップの基本"
    title = base + "+"
    marker = battle_targets.selected_card(selected, None)
    assert marker
    x = marker[0]
    deck = [base, "眠気"] + ([] if temporary else [title])
    original = list(deck)
    hand = [(base, x)]
    if error == "duplicate":
        hand.append((base, x))
    hud = dict(skip=True, select=False, lesson_dial=lesson, score=336 if lesson else 11008,
               hp=18, genki=11 if lesson else 5, turns_left=3 if lesson else 4, hand=hand,
               type="vi", mult=1865, frame=idle)
    new = dict(hud, select=True, frame=selected, deselect=("detected",))
    if error == "dialog":
        raw["elements"].append(dict(kind="dialog", box=raw["elements"][0]["box"], text="確認"))
    if error == "wrong_slot":
        x = next(e.centre[0]*selected.shape[1] for e in View.parse(raw).elements if e.text == "SKIP")
    if error == "turn":
        new["turns_left"] -= 1
    if error == "missing_strip":
        raw["elements"] = [e for e in raw["elements"] if e.get("text") != "グの基本+"]
    if error == "wrong_title":
        title = "眠気"
    captures = [(new, raw)]
    if retry:
        before = dict(hud)
        if error in ("hp", "genki", "score", "turns_left"):
            before[error] += 1
        if error == "partial":
            before["hand_partial"] = True
        if error == "duplicate":
            before["hand"] = hand
        captures.insert(0, (before, raw_idle))
    taps, lifts, obs, slots = [], [], [], []
    if error == "conflict":
        slots.append((x, base))

    async def select(r, at, wanted, names):
        obs.append(at)
        return "unknown", None if retry and len(obs) == 1 else title

    def reader(frame):
        if frame is idle:
            return raw_idle
        assert frame is selected
        return raw

    monkeypatch.setattr(road, "select_card", select)
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=captures.pop(0)[0]))
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    run = SimpleNamespace(road_produce=mode != "road", road_lesson={} if lesson else None,
                          service=SimpleNamespace(reader=reader), step=lambda *_: asyncio.sleep(0),
                          poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)))
    try:
        result = asyncio.run(road._checked_selection(run, x, base, deck, deck, slots, lifts, hud, deck))
    except Failed:
        assert error and not taps
        return
    assert deck == original
    if error:
        assert result[1] != "ok" and not taps
        assert len(obs) == 1
    else:
        assert result == (x, "replan", title)
        assert slots == [(x, title)] and taps == [new["deselect"]]
        assert road.apply_verified_slots(hand, slots) == [(title, x)]
        assert len(obs) == 1 + int(retry)
        assert len(lifts) == len(obs)


@pytest.mark.parametrize("mode", ["lesson", "exam", "road"])
@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("temporary", [False, True])
def test_variant_forces_fresh_ranking_no_play(monkeypatch, mode, retry, temporary):
    invoke(monkeypatch, mode, retry=retry, temporary=temporary)


@pytest.mark.parametrize("mode", ["lesson", "exam", "road"])
@pytest.mark.parametrize("error", ["dialog", "wrong_slot", "duplicate", "turn", "conflict", "wrong_title"])
def test_inconsistent_preview_never_authorizes_input(monkeypatch, mode, error):
    invoke(monkeypatch, mode, error=error)


@pytest.mark.parametrize("mode", ["lesson", "exam", "road"])
@pytest.mark.parametrize("error", ["hp", "genki", "score", "turns_left", "partial", "duplicate"])
def test_retry_requires_the_same_exact_unselected_hand(monkeypatch, mode, error):
    invoke(monkeypatch, mode, retry=True, error=error)


@pytest.mark.parametrize("mode", ["lesson", "exam", "road"])
@pytest.mark.parametrize("retry", [False, True])
def test_play_loop_reprices_before_any_play(tmp_path, monkeypatch, mode, retry):
    """Run the real battle loop until it presents the corrected hand to the next decision."""
    lesson = mode == "lesson"
    selected, raw = capture("w12t6" if lesson else "reopen-w10t7b")
    idle, raw_idle = capture("w12t3" if lesson else "reopen-w10t7")
    base = "ステージングの基本" if lesson else "ステップの基本"
    x = battle_targets.selected_card(selected, None)[0]
    left = 3 if lesson else 4
    current = dict(lesson_dial=lesson, hand=[(base, x)], skip=True, select=False,
                   turns_left=left, hp=18, genki=5, score=0, frame=idle, type="vi", mult=1865, rivals=[])
    held = dict(current, frame=selected, select=True, deselect=("dismiss",))
    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan/zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road/stages").mkdir(parents=True)
    (tmp_path / "road/traces").mkdir()
    choices, inputs = [], []

    async def choose(r, cx, meant, catalogue):
        assert meant == base and cx == x
        inputs.append("select")
        if retry and len(inputs) == 1:
            return "unknown", None
        return road.lift_verdict(base + "+", meant, catalogue), base + "+"

    class Repriced(Exception):
        pass

    def pick(m, hand, inst, *_a, **_kw):
        choices.append(hand)
        if len(choices) == 2:
            assert hand == [(base + "+", x)]
            assert m.s.cards[inst[0]].name == base + "+"
            raise Repriced
        return inst[0]

    async def hud(*_a, **_kw):
        return current if retry and len(inputs) == 1 else held

    async def panels(*_a, **_kw):
        return {"手札": [base], "山札": ["眠気"], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def setup(*_a, **_kw):
        return {}

    async def schedule(*_a):
        return {"current": 1, "pct": {"vi": 1865}, "later": {k: "vi" for k in range(1,left)},
                "events": {}, "pass_rank": 3}

    run = SimpleNamespace(args={"idol": "葛城リーリヤ【Agitato】", "script": base, "master_check": "0"},
                          service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path),
                                                  send=lambda *_: asyncio.sleep(0),
                                                  reader=lambda frame: raw_idle if frame is idle else raw),
                          step=lambda *_: asyncio.sleep(0), poke=lambda *pt: asyncio.sleep(0, result=inputs.append(pt)))
    monkeypatch.setattr(road, "CATALOGUE", [])
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(road, "pick_scripted", pick)
    monkeypatch.setattr(road, "select_card", choose)
    monkeypatch.setattr(road, "read_hud", hud)
    monkeypatch.setattr(road, "read_piles", panels)
    monkeypatch.setattr(road, "read_customs", setup)
    monkeypatch.setattr(road, "read_schedule", schedule)
    monkeypatch.setattr(road, "read_statuses", lambda *_: asyncio.sleep(0, result={"好調": {"turns": 5}}))
    monkeypatch.setattr(road, "wait_ready", lambda *_a, **_k: asyncio.sleep(0, result=deepcopy_hud(current)))
    monkeypatch.setattr(road, "master_check", lambda r, cfg: asyncio.sleep(0, result=cfg))
    monkeypatch.setattr(road, "start_choice", lambda *_, **__: None)
    monkeypatch.setattr(road, "_confirm_lift", lambda *_: pytest.fail("played before repricing"))
    spec = None if mode == "road" else {"kind": "lesson" if lesson else "midterm", "turns": left}
    with pytest.raises(Repriced):
        asyncio.run(road.play_battle(run, is_lesson=lesson, clear_score=190 if lesson else None,
                                     perfect_score=400 if lesson else None, battle_spec=spec))
    assert inputs == ["select"] * (1 + int(retry)) + [held["deselect"]]
    assert run.road_saved["deck"] == [base, "眠気"]


def deepcopy_hud(hud):
    return {**hud, "hand": list(hud["hand"])}
