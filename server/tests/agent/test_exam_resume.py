"""Recovery must distinguish a true midterm from a final with ten turns left."""
from gk.config import CONFIG

import cv2
import pytest

from gk.agent import exam_resume, pile_scan, produce, shop_resume

IDOL = "葛城リーリヤ【Agitato】"


@pytest.mark.parametrize("title,current,left,kind", [
    ("中間試験突破", 1, 10, "midterm"), ("最終試験突破", 3, 10, "final"),
    ("", 1, 10, "midterm"), ("", 1, 12, "final"),
    ("", None, 10, None), ("中間試験 最終試験", 1, 10, None),
    ("最終試験", 1, 10, None), ("中間試験", 1, 12, None),
])
def test_schedule_identity(title, current, left, kind):
    schedule = {"heading": title, "current": current, "events": {}}
    if not kind:
        with pytest.raises(ValueError):
            exam_resume.identify(IDOL, schedule, left)
    else:
        assert exam_resume.identify(IDOL, schedule, left).kind == kind


def test_midterm_toggle_without_ocr():
    path = CONFIG.data / "produce/reviews/20261212-reopen-w10stop.json"
    if not path.is_file():
        pytest.skip("requires W10 grid capture")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    assert not view.find("品")
    assert produce._interrupted_inventory_close(view)
    assert pile_scan.tab_count(view) == 17
    assert pile_scan.grid_toggle(frame, view)
    view.elements.remove(view.find("Pアイテム"))
    assert not pile_scan.grid_toggle(frame, view)


def test_dark_name_keeps_column_and_verifies_upgrade():
    from gk.agent import road
    path = CONFIG.data / "produce/reviews/20261212-reopen-w10t2.json"
    if not path.is_file():
        pytest.skip("requires W10 T2 hand")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    hand = [("眠気", 162.015), ("ステージングの基本", 270), ("スリリング+", 432.5)]
    slots = road.visible_exam_slots(view, frame, hand)
    assert [name for name, _ in slots] == [name for name, _ in hand]
    assert slots[0][1] == view.find("眠気").centre[0] * frame.shape[1]
    assert not road.visible_exam_slots(view, frame, hand[:2] + [("スリリング", 432.5)])


def test_schedule_returns_only_after_matching_read(monkeypatch):
    import asyncio
    from gk.agent import road
    original = dict(turns_left=10, hp=36, score=0, hand=[("一発勝負", 275)], skip=True)
    reads = iter([dict(original, skip=False), dict(original, score=4),
                  dict(original, hand=[("発勝負", 271)])])
    monkeypatch.setattr(road, "read_hud", lambda *_: asyncio.sleep(0, result=next(reads)))
    after = asyncio.run(exam_resume.steady_exam(None, [], original))
    assert after["score"] == 0 and after["hand"][0][0] == "発勝負"


@pytest.mark.parametrize("name,expected", [("w10t3", True), ("w10t4now", True),
                                           ("w10prep", False), ("w10stop", False)])
def test_status_overlay_requires_circle_and_status_lines(name, expected):
    from gk.agent import road
    path = CONFIG.data / f"produce/reviews/20261212-reopen-{name}.json"
    if not path.is_file():
        pytest.skip("requires W10 overlay capture")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    assert bool(road.status_overlay_close(view, frame)) == expected


@pytest.mark.parametrize("name,visible", [("w10prep", True), ("w10schedule", True),
                                         ("w10t2", True), ("w10t4dial", True),
                                         ("w10stop", False), ("w10t4now", False), ("w7t7", False)])
def test_exam_dial_with_varying_stage_background(name, visible):
    from gk.agent import battle_targets
    path = CONFIG.data / f"produce/reviews/20261212-reopen-{name}.jpg"
    if not path.is_file():
        pytest.skip("requires W10 and W7 captures")
    frame = cv2.imread(str(path))
    assert bool(battle_targets.exam_regions(frame)) == visible


def test_known_upgrade_requires_repricing_instead_of_confirmation():
    from gk.agent import road
    owned = ["ステップの基本", "ステップの基本+"]
    assert road.verified_variant(owned[0], owned[1], owned) == owned[1]
    assert not road.verified_variant(owned[0], owned[1], owned[:1])
    assert not road.verified_variant(owned[0], owned[0], owned)
    assert not road.verified_variant("思考の基本", owned[1], owned)
    assert not road.verified_variant(owned[0], None, owned)
    assert road.lift_verdict(owned[1], owned[0], owned) == "unknown"


@pytest.mark.parametrize("name,selected", [("w10t7", False), ("w10t7b", True), ("w10t7c", True)])
def test_preview_independent_of_select_spelling(name, selected):
    path = CONFIG.data / f"produce/reviews/20261212-reopen-{name}.json"
    if not path.exists():
        pytest.skip("requires held and unselected W10 T7 captures")
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    v = shop_resume.scene(path)
    assert bool(exam_resume.preview(frame, v, ["ステップの基本+"])) == selected
    assert not exam_resume.preview(frame, v, ["思考の基本"])
    # A base-only deck cannot confer the upgrade by itself. Require both
    # the title and selected strip, even if a transient + is permitted.
    labels = [e for e in v.elements if e.text == "ステップの基本+"]
    if labels:
        v.elements.remove(max(labels, key=lambda e: e.centre[1]))
    assert not exam_resume.preview(frame, v, ["ステップの基本"])


def test_live_upgrade_is_battle_only_and_requires_independent_title():
    path = CONFIG.data / "produce/reviews/20261212-reopen-w10t7d.json"
    if not path.exists():
        pytest.skip("requires active T7 upgrade capture")
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    v = shop_resume.scene(path)
    deck = ["ステージングの基本"]
    assert exam_resume.preview(frame, v, deck)[0] == "ステージングの基本+"
    assert deck == ["ステージングの基本"]
    assert not exam_resume.preview(frame, v, ["ステップの基本"])


def test_leading_score_still_anchors_the_player_column():
    from gk.agent import battle_targets
    path = CONFIG.data / "produce/reviews/20261212-reopen-w10t7e.jpg"
    if not path.exists():
        pytest.skip("requires W10 T7 19,271-point screenshot")
    frame = cv2.imread(str(path))
    boxes, _ = battle_targets.exam_regions(frame)
    assert len([name for name in boxes if name.startswith("rival")]) == 5
    assert boxes["score"][0] < boxes["rival0"][0]


def test_slow_return_after_final_schedule(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from gk.agent import road

    original = dict(turns_left=12,hp=36,score=0,skip=True,
                    hand=[("静かな意志+",107.),("ステップの基本",272.),("天下無双",432.)])
    fresh = AsyncMock(side_effect=[{}]*9+[original])
    monkeypatch.setattr(road, "read_hud", fresh)
    monkeypatch.setattr(exam_resume.asyncio, "sleep", AsyncMock())
    assert asyncio.run(exam_resume.steady_exam(None, [], original)) == original
    assert fresh.await_count == 10


def test_temporary_battle_upgrade_requires_matching_tile_and_effects():
    import cv2
    from dataclasses import replace
    from gk.agent import produce

    path=CONFIG.data / "produce/reviews/20261212-w18variant.json"
    if not path.is_file():
        pytest.skip("requires W18 actual temporary upgrade")
    import json
    v=produce._as_view(json.loads(path.read_text())["payload"])
    image=cv2.imread(str(path.with_suffix(".jpg")))
    deck=["ひと呼吸","一発勝負","タイミングの基本+"]
    preview=exam_resume.preview(image,v,deck)
    assert preview and preview[0]=="ひと呼吸+"
    for source, other in [("ひと呼吸","一発勝負"),("集中+5","集中+4"),("好調4ターン","好調3ターン")]:
        altered=replace(v,elements=[replace(e,text=other) if e.text==source else e for e in v.elements])
        assert exam_resume.preview(image,altered,deck) is None
    assert not exam_resume.preview(image,v,deck[1:])


def test_upgrade_hidden_strip_requires_exact_tooltip_and_raised_slot():
    import cv2,json
    from dataclasses import replace
    from gk.agent import produce

    path=CONFIG.data / "produce/reviews/20261212-w18t6.json"
    if not path.is_file():
        pytest.skip("requires W18 hidden title strip")
    v=produce._as_view(json.loads(path.read_text())["payload"])
    frame=cv2.imread(str(path.with_suffix(".jpg")))
    deck=["眠気","思考の基本","楽観的+"]
    assert exam_resume.preview(frame,v,deck)[0]=="思考の基本+"
    for key in ("SELEC","好調3ターン","集中+3"):
        altered=replace(v,elements=[e for e in v.elements if e.text!=key])
        assert exam_resume.preview(frame,altered,deck) is None


def test_upgrade_in_crowded_hand_without_tile_still_verifies():
    import cv2, json
    from gk.agent import produce
    data=CONFIG.data
    path=next((data/"road/traces").glob("*1797104694181402706.json"),None)
    if not path:
        pytest.skip("requires real retry T5 preview")
    record=json.loads(path.read_text())
    v=produce._as_view(record["scene"])
    image=cv2.imread(str(path.with_suffix(".jpg")))
    name,x=exam_resume.preview(image,v,["ひと呼吸"])
    assert name=="ひと呼吸+" and abs(x-record["slot_x"])<.06*image.shape[1]
    assert exam_resume.preview(image,v,["発声練習"]) is None


def test_independent_score_fallback():
    from gk.agent import road
    for observed in ("77.125","77,125","７７，１２５","77125"):
        assert road.exam_score_number([{"text":observed}])==77125
    assert road.exam_score_number([{"text":"77.12"}]) is None


def test_status_close_is_not_a_diagonal_text_glyph():
    import cv2,json
    from gk.agent import produce, road
    path=CONFIG.data / "produce/reviews/20261212-r2t9.json"
    if not path.is_file():
        pytest.skip("requires scrolled retry status overlay")
    view=produce._as_view(json.loads(path.read_text())["payload"])
    frame=cv2.imread(str(path.with_suffix(".jpg")))
    observed=road.status_overlay_close(view,frame)
    assert observed
    marker,=[e for e in view.all("text") if e.text=="×"] or [e for e in view.elements if e.text=="×"]
    assert abs(marker.centre[0]-observed.centre[0]) < marker.box[2]
    assert abs(marker.centre[1]-observed.centre[1]) < marker.box[3]


def test_occluded_final_card_label_needs_unambiguous_rack_variant():
    from gk.agent import road
    path = CONFIG.data / "produce/reviews/20261213-175615-T4.json"
    if not path.is_file():
        pytest.skip("private T4 hand absent")
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    view = shop_resume.scene(path)
    hand = [(e.text.removesuffix("+") if e.text.endswith("++") else e.text, e.centre[0]*frame.shape[1])
            for e in view.elements if e.text in ("ひと呼吸+", "至高のエンタメ","エキサイト++","鳴り止まない拍手")
            and e.kind in ("text","button","icon")]
    hand.sort(key=lambda pair: pair[1])
    assert len(hand) == 4
    view.find("至高のエンタメ").text = "至高のエンタメー"
    assert road.visible_exam_slots(view,frame,hand) == hand
    assert not road.visible_exam_slots(view,frame,hand + [("至高のエンタメ+", hand[1][1])])


def test_t4_clipped_neighbor_keeps_trained_copy_on_its_own_slot():
    import json
    from gk.agent import road
    root = CONFIG.data
    path = root/"produce/reviews/20261213-175615-T4.json"
    if not path.is_file():
        pytest.skip("private T4 hand absent")
    deck = json.loads(next(root.glob("road/traces/*1797184681.config.json")).read_text())["deck"]
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    view = shop_resume.scene(path)
    hand = [("ひと呼吸+",66), ("至高のエンタメ+",168), ("エキサイト+",270), ("鳴り止まない拍手",474)]
    slots = road.visible_exam_slots(view,frame,hand,deck=deck)
    assert slots[2] == ("エキサイト+", view.find("エキサイト++").centre[0]*frame.shape[1])
    assert not road.visible_exam_slots(view,frame,hand,deck=[*deck, "至高のエンタメ"])


def test_t4_local_reader_without_tile_annotations():
    import asyncio
    import json
    from types import SimpleNamespace
    from gk.agent import road
    from gk.agent.reader import Reader
    root = CONFIG.data
    path = root / "produce/reviews/20261213-175615-T4.jpg"
    if not path.is_file():
        pytest.skip("private T4 hand absent")
    deck = json.loads(next(root.glob("road/traces/*1797184681.config.json")).read_text())["deck"]
    frame = cv2.imread(str(path))
    run = SimpleNamespace(frame=lambda: asyncio.sleep(0,result=frame), road_produce=True,
                          service=SimpleNamespace(reader=Reader()))
    hud = asyncio.run(road.read_hud(run,sorted(deck)))
    assert hud["exact_slots"]
    assert [n for n,_ in hud["hand"]] == ["ひと呼吸+", "至高のエンタメ+", "エキサイト+", "鳴り止まない拍手"]
    if "selection_view" in hud:
        assert hud["hand"][2][1] == hud["selection_view"].find("エキサイト++").centre[0]*frame.shape[1]
    else:
        assert hud["slot_source"] == "labels"
        assert 315 <= hud["hand"][2][1] <= 345


def test_t9_neighboring_text_aligns_the_side_icon():
    import json
    from gk.agent import road
    root = CONFIG.data
    path = root / "produce/reviews/20261213-182547-T9.jpg"
    if not path.is_file():
        pytest.skip("private T9 hand absent")
    deck = json.loads(next(root.glob("road/traces/*1797184681.config.json")).read_text())["deck"]
    frame = cv2.imread(str(path))
    view = shop_resume.scene(path.with_suffix(".json"))
    rack = [("至高のエンタメ+",66), ("勢い任せ",168), ("エキサイト+",372), ("鳴り止まない拍手",474)]
    slots = road.visible_exam_slots(view,frame,rack,deck=deck)
    assert slots[2][1] == view.find("エキサイト+").centre[0]*frame.shape[1]
    assert [n for n,_ in slots] == [n for n,_ in rack]


def test_resume_exam_deselects_lifted_double_plus_preview_on_entry(monkeypatch, tmp_path):
    """`exam_resume.verify` recognizes a lifted `リズミカル++` card on entry, deselects it cleanly, and resumes."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np
    from gk.agent import battle_targets, campaign_state, road
    from gk.agent.scene import View

    frame = np.zeros((960, 540, 3), np.uint8)
    lifted = [True]

    def _make_view(ts: float) -> View:
        return View.parse({
            "ts": ts,
            "size": [540, 960],
            "elements": [
                {"kind": "text", "box": [0.0093, 0.0021, 0.1519, 0.024], "text": "残りターン", "score": 0.98},
                {"kind": "text", "box": [0.06, 0.05, 0.04, 0.04], "text": "1", "score": 0.99},
                {"kind": "text", "box": [0.1685, 0.0437, 0.1222, 0.0208], "text": "ビジュアル", "score": 0.99},
                {"kind": "text", "box": [0.1463, 0.0563, 0.1722, 0.0417], "text": "1998%", "score": 0.99},
                {"kind": "text", "box": [0.3148, 0.0052, 0.063, 0.025], "text": "1st", "score": 0.99},
                {"kind": "text", "box": [0.41, 0.0052, 0.063, 0.025], "text": "2nd", "score": 0.99},
                {"kind": "text", "box": [0.5444, 0.0219, 0.0537, 0.0198], "text": "3rd", "score": 0.99},
                {"kind": "text", "box": [0.7111, 0.0115, 0.0537, 0.0156], "text": "4th", "score": 0.99},
                {"kind": "text", "box": [0.8889, 0.0052, 0.0759, 0.025], "text": "6th", "score": 0.98},
                {"kind": "text", "box": [0.509, 0.1021, 0.174, 0.0281], "text": "158530", "score": 0.99},
                {"kind": "button", "box": [0.8704, 0.5813, 0.1037, 0.0583], "text": "SKIP", "state": "secondary"},
                {"kind": "text", "box": [0.3685, 0.4635, 0.2667, 0.0312], "text": "リズミカル++", "score": 0.99},
                {"kind": "text", "box": [0.2593, 0.8604, 0.1741, 0.0219], "text": "リズミカル++", "score": 0.95},
            ],
        })

    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 439, 398, 189) if lifted[0] else None)
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (188, 724) if lifted[0] else None)

    v1 = _make_view(10.0)
    assert exam_resume.preview(frame, v1, ["リズミカル+", "眠気"]) == ("リズミカル+", 188)
    assert exam_resume.preview(frame, v1, ["眠気"]) is None
    assert exam_resume.preview(frame, v1, ["リズミカル", "眠気"]) is None

    deselects = 0

    async def fake_deselect(_r):
        nonlocal deselects
        deselects += 1
        lifted[0] = False

    scenes = iter([v1, _make_view(11.0), _make_view(12.0), _make_view(13.0)])
    steady_hud = {
        "turns_left": 1, "hp": 5, "score": 158530, "skip": True, "select": False,
        "hand": [("リズミカル+", 188.0), ("眠気", 350.0)],
    }

    monkeypatch.setattr(campaign_state, "restore", lambda *a, **kw: "run-1")
    monkeypatch.setattr(exam_resume, "entry", lambda *a, **kw: {"week": 17})
    monkeypatch.setattr(road, "load_cards", lambda: {"リズミカル+": {}, "眠気": {}})
    monkeypatch.setattr(road, "status_overlay_close", lambda *a, **kw: None)
    monkeypatch.setattr(road, "_deselect_lift", fake_deselect)
    monkeypatch.setattr(exam_resume.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(exam_resume, "steady_exam", AsyncMock(return_value=steady_hud))
    monkeypatch.setattr(road, "read_schedule", AsyncMock(return_value={"heading": "最終試験突破", "current": 12, "events": {}}))
    monkeypatch.setattr(exam_resume, "identify", lambda *a, **kw: SimpleNamespace(kind="final", week=18))
    monkeypatch.setattr(produce, "_parse_battle_mode", lambda *a, **kw: (None, None))
    monkeypatch.setattr(produce, "inspect_produce_screen", lambda *a, **kw: SimpleNamespace(kind="lesson_or_exam"))

    state = SimpleNamespace(
        started_at=1.0, dry_run=False, deck=["リズミカル+", "眠気"], idol="葛城リーリヤ【白線】",
        week=17, total_weeks=18, stamina=33, weeks_to_exam=1, weeks_remaining=1,
        midterm_result={"midterm_score": 25739, "midterm_rank": 2}, retry_entry=False,
        last_battle_spec={"kind": "final"},
    )
    guard = SimpleNamespace(classify=lambda _v: SimpleNamespace(dangerous=False))
    async def fake_scene(pred, what=""):
        return next(scenes)

    async def fake_frame():
        return frame

    r = SimpleNamespace(
        scene=fake_scene,
        frame=fake_frame,
        step=AsyncMock(),
    )

    result = asyncio.run(exam_resume.verify(r, tmp_path, state, guard, "run-1"))
    assert deselects == 1
    assert not lifted[0]
    assert r.verified_preview == ("リズミカル+", 188)
    assert r.verified_exam_hud == steady_hud
    assert r.verified_exam[0] == "final"
    assert state.week == 18 and state.stamina == 5
    assert result.ts == 13.0


def test_steady_exam_accepts_verified_empty_hand(monkeypatch):
    """steady_exam accepts an empty hand only when empty_hand confirms 手札のスキルカードが0枚です."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np
    from gk.agent import road

    frame = np.zeros((960, 540, 3), np.uint8)
    empty_hud = dict(turns_left=12, hp=41, score=200, hand=[], select=False, skip=True, frame=frame)
    r = SimpleNamespace(tapped_at=0.0)

    # 1. Verified empty hand passes both initial read and post-schedule re-read.
    empty_check = AsyncMock(return_value=True)
    monkeypatch.setattr(road, "empty_hand", empty_check)
    monkeypatch.setattr(road, "read_hud", AsyncMock(side_effect=[dict(empty_hud), dict(empty_hud)]))
    monkeypatch.setattr(exam_resume.asyncio, "sleep", AsyncMock())

    first = asyncio.run(exam_resume.steady_exam(r, []))
    assert first["hand"] == [] and first["empty_hand"] is True
    second = asyncio.run(exam_resume.steady_exam(r, [], first))
    assert second["hand"] == [] and second["empty_hand"] is True
    assert empty_check.await_count == 2

    # 2. Transient empty hand (empty_hand=False) is NOT accepted; keeps polling until cards appear.
    nonempty_hud = dict(empty_hud, hand=[("止められない想い+", 271.0)])
    monkeypatch.setattr(road, "empty_hand", AsyncMock(return_value=False))
    reads = AsyncMock(side_effect=[dict(empty_hud), dict(nonempty_hud)])
    monkeypatch.setattr(road, "read_hud", reads)
    got = asyncio.run(exam_resume.steady_exam(r, []))
    assert got["hand"] == [("止められない想い+", 271.0)]
    assert reads.await_count == 2
