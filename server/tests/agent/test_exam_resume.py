"""Recovery must distinguish a true midterm from a final with ten turns left."""
from pathlib import Path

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
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w10stop.json"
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
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w10t2.json"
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
    path = Path(__file__).resolve().parents[3] / f"data/produce/reviews/20261212-reopen-{name}.json"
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
    path = Path(__file__).resolve().parents[3] / f"data/produce/reviews/20261212-reopen-{name}.jpg"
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
    path = Path(__file__).resolve().parents[3] / f"data/produce/reviews/20261212-reopen-{name}.json"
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
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w10t7d.json"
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
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-reopen-w10t7e.jpg"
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

    path=Path(__file__).resolve().parents[3]/"data/produce/reviews/20261212-w18variant.json"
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

    path=Path(__file__).resolve().parents[3]/"data/produce/reviews/20261212-w18t6.json"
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
    data=Path(__file__).resolve().parents[3]/"data"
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
    path=Path(__file__).resolve().parents[3]/"data/produce/reviews/20261212-r2t9.json"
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
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261213-175615-T4.json"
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
    root = Path(__file__).resolve().parents[3] / "data"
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
    root = Path(__file__).resolve().parents[3] / "data"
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
    assert hud["hand"][2][1] == hud["selection_view"].find("エキサイト++").centre[0]*frame.shape[1]


def test_t9_neighboring_text_aligns_the_side_icon():
    import json
    from gk.agent import road
    root = Path(__file__).resolve().parents[3] / "data"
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
