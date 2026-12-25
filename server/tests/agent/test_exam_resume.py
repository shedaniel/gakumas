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


def test_full_sim_state_snapshot_roundtrip_and_resume_reconciliation(tmp_path):
    """Mid-battle resume persists and restores the ENTIRE SimState (all pct buffs, triggers, delayed,
    mods, play counts, piles, utility, etc.) and reconciles HUD-observed fields on top without wiping."""
    import asyncio
    import json
    import random
    from types import SimpleNamespace
    from gk.agent import road
    from gk.exam import sim, traces
    from gk.exam.compiler import compile_stage
    from gk.exam.rulelang import load_cards, stage_rules

    lib = load_cards()
    deck = [
        "究極スマイル", "星屑センセーション", "止められない想い+",
        "ラブリーウインク+", "みんな大好き+", "手拍子+", "ゆるふわおしゃべり+",
        "ファンサの基本+", "笑顔の基本+", "セリフの基本",
    ]
    cfg = compile_stage({
        "idol": "葛城リーリヤ【白線】",
        "stage": None,
        "stage_key": "produce-final",
        "saved": 1797917534.0,
        "stamina": 45,
        "max_stamina": 45,
        "pass_rank": 3,
        "from_turn": 1,
        "mults": {"vo": 10.08, "da": 10.47, "vi": 20.0},
        "turns": ["vi", "vo", "vi", "da", "vo", "da", "vi", "vi", "da", "vo", "da", "vi"],
        "events": {"2": "好印象+8"},
        "items": ["ターン内にスキルカードを2回使用時、好印象+2好印象強化+25%（試験・ステージ内1回）"],
        "extra_draw": 0,
        "deck": deck,
        "drinks": ["初星スペシャル青汁", "初星ホエイプロテイン"],
        "custom": {},
        "battle_utility": {
            "kind": "final",
            "segments": [[88202, 0.015, 0.0], [422744, 0.0308, -4593.96], [9223372036854775807, 0.0, 11408.0]],
            "fail_slope": 0.0,
            "fail_score": 0,
            "hp_weight": 0.0,
            "drink_weight": 0.0,
            "clear_bonus": 0.0,
        },
    })
    ev_rules, item_rules, cards = stage_rules(cfg)
    mults = [cfg["mults"][t] for t in cfg["turns"]]

    m = road.Mirror(deck, mults, 45, lib, cards, drinks=cfg["drinks"])
    m.rng = random.Random(0)
    m.s.turn = 1
    sim.init_observed_stage(m.s, cfg, ev_rules, item_rules, cfg["turns"], 0, m.rng)
    sim.set_battle_utility(m.s, cfg["battle_utility"])

    # Populate rich non-HUD simulator state: pct buffs, delayed, mods, counters, stance, plays_left.
    m.s.score = 200
    m.s.stamina = 41
    m.s.genki = 4
    m.s.impression = 43
    m.s.motivation = 6
    m.s.plays_left = 2
    m.s.cards_used = 3
    m.s.turn_uses = 3
    m.s.turn_mental_uses = 3
    m.s.consumed_genki = 6
    m.s.consumed_stamina = 4
    m.s.pct = {
        "score_boost": ((15.0, None),),
        "boost_impression": ((100.0, None), (25.0, None)),
        "add_card_impression": ((6.0, None),),
        "gain_impression": ((50.0, 5),),
    }
    m.s.mods[0] = (12, 1, -2, 3)
    m.s.delayed.append((3, False, ()))
    m.sync_hand(["止められない想い+"])

    # Direct SimState snapshot round-trip preserves EVERY field.
    snap = m.s.to_snapshot()
    restored_direct = sim.State.from_snapshot(snap, lib=lib)
    assert restored_direct.pct == m.s.pct
    assert restored_direct.mods[0] == (12, 1, -2, 3)
    assert restored_direct.cards_used == 3 and restored_direct.turn_uses == 3
    assert restored_direct.turn_mental_uses == 3 and restored_direct.consumed_genki == 6
    assert restored_direct.plays_left == 2 and len(restored_direct.delayed) == len(m.s.delayed)
    assert len(restored_direct.triggers) == len(m.s.triggers)
    assert restored_direct.hand == m.s.hand and restored_direct.deck == m.s.deck

    # Persist via save_battle_state alongside a trace row, then resume into a fresh Mirror.
    traces_dir = tmp_path / "data" / "road" / "traces"
    traces_dir.mkdir(parents=True)
    trace_file = "葛城リーリヤ【白線】-produce-final-1797917540.jsonl"
    row_t = 1797917568.705585
    row = {
        "t": row_t, "turn": 1, "turns_left": 12, "type": "vi", "mult": 2000,
        "hud": {"hp": 45, "genki": 4, "score": 200, "rivals": []},
        "statuses": None, "hand": ["止められない想い+"], "hand_count": 1, "hand_partial": False,
        "play": "止められない想い+", "sim_before": road.trace_state(m.s), "sim_after": road.trace_state(m.s),
    }
    (traces_dir / trace_file).write_text(json.dumps(row, ensure_ascii=False) + "\n")
    traces.snapshot_path(traces_dir / trace_file).write_text(json.dumps(cfg, ensure_ascii=False))

    steps: list[tuple[str, str]] = []
    async def _step(msg, level="info"):
        steps.append((msg, level))

    run = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "data")),
        road_trace=trace_file,
        step=_step,
    )
    road.save_battle_state(run, m.s, last_row_t=row_t, turns_left=12)
    assert traces.state_snapshot_path(traces_dir / trace_file).is_file()

    # Fresh mirror built on resume (no buffs yet).
    m2 = road.Mirror(deck, mults, 41, lib, cards, drinks=cfg["drinks"])
    m2.rng = random.Random(0)
    m2.s.turn = 1
    sim.init_observed_stage(m2.s, cfg, ev_rules, item_rules, cfg["turns"], 0, m2.rng)
    assert "add_card_impression" not in m2.s.pct
    assert "gain_impression" not in m2.s.pct

    # Resume + OCR status sync (matching Run #3 Final Exam ev05 HUD statuses).
    ev05_hud = {"turns_left": 12, "score": 200, "hp": 41, "genki": 4,
                "held_drinks": ["初星スペシャル青汁", "初星ホエイプロテイン"]}
    ev05_statuses = {
        "好印象": {"line": "35ターン", "turns": 35, "n": 35},
        "やる気": {"line": "6", "n": 6},
        "パラメータ上昇量増加": {"line": "15%", "pct": 15, "n": 15, "stacks": [[15, None]]},
        "好印象強化": {"line": "125%", "pct": 125, "n": 125, "stacks": [[125, None]]},
    }
    asyncio.run(road.resume_from_trace(run, m2, cfg, 1, ev05_hud))
    m2.sync_status(ev05_statuses, ev05_hud["hp"], ev05_hud["genki"])

    # Full non-HUD simulator state survived intact, while HUD-observed fields were reconciled.
    assert m2.s.pct["add_card_impression"] == ((6.0, None),)
    assert m2.s.pct["gain_impression"] == ((50.0, 5),)
    assert m2.s.pct["boost_impression"] == ((125.0, None),)
    assert m2.s.pct["score_boost"] == ((15.0, None),)
    assert m2.s.impression == 35  # reconciled from HUD OCR
    assert m2.s.motivation == 6
    assert m2.s.stamina == 41 and m2.s.genki == 4 and m2.s.score == 200
    assert m2.s.mods[0] == (12, 1, -2, 3)
    assert m2.s.cards_used == 3 and m2.s.turn_uses == 3 and m2.s.plays_left == 2
    assert len(m2.s.delayed) == len(m.s.delayed)
    mark = json.loads((traces_dir / trace_file).read_text().splitlines()[-1])
    assert mark["kind"] == "resume" and mark["config"] == "state_snapshot" and mark["note"] is None


def test_live_trace_1797917540_ev03_to_ev05_preserves_pct_buffs(tmp_path):
    """Replay the exact Live Run #3 Final Exam 1797917540.jsonl ev01..ev04 -> ev05 resume scenario
    (even without a .state.json sidecar, where JSON battle_utility segments previously threw TypeError)."""
    import asyncio
    import json
    import random
    import shutil
    from types import SimpleNamespace
    from gk.agent import road
    from gk.exam import sim, traces
    from gk.exam.rulelang import load_cards, stage_rules

    src_trace = CONFIG.data / "road/traces/葛城リーリヤ【白線】-produce-final-1797917540.jsonl"
    src_cfg = traces.snapshot_path(src_trace)
    if not (src_trace.is_file() and src_cfg.is_file()):
        pytest.skip("requires live Run #3 trace 1797917540.jsonl")

    # Copy only ev01..ev04 (before the failed ev05 resume mark) into tmp_path.
    traces_dir = tmp_path / "data" / "road" / "traces"
    traces_dir.mkdir(parents=True)
    dst_trace = traces_dir / src_trace.name
    raw_lines = src_trace.read_text().splitlines()
    dst_trace.write_text("\n".join(raw_lines[:4]) + "\n")
    shutil.copyfile(src_cfg, traces.snapshot_path(dst_trace))

    ev05_row = json.loads(raw_lines[5])
    cfg = traces.compiled(json.loads(src_cfg.read_text()))
    lib = load_cards()
    ev_rules, item_rules, cards = stage_rules(cfg)
    mults = [cfg["mults"][t] for t in cfg["turns"]]

    m = road.Mirror(cfg["deck"], mults, ev05_row["hud"]["hp"], lib, cards, drinks=ev05_row["drink_slots"])
    m.rng = random.Random(0)
    m.s.turn = 1
    sim.init_observed_stage(m.s, cfg, ev_rules, item_rules, cfg["turns"], 0, m.rng)

    steps: list[tuple[str, str]] = []
    async def _step(msg, level="info"):
        steps.append((msg, level))

    run = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "data")),
        road_trace=src_trace.name,
        step=_step,
    )
    hud = {
        "turns_left": ev05_row["turns_left"],
        "score": ev05_row["hud"]["score"],
        "hp": ev05_row["hud"]["hp"],
        "genki": ev05_row["hud"]["genki"],
        "held_drinks": ev05_row["drink_slots"],
    }
    asyncio.run(road.resume_from_trace(run, m, cfg, 1, hud))
    m.sync_status(ev05_row["statuses"], hud["hp"], hud["genki"])

    mark = json.loads(dst_trace.read_text().splitlines()[-1])
    assert mark["kind"] == "resume" and mark["replayed"] == 4 and mark["note"] is None
    assert m.s.pct.get("add_card_impression") == ((6.0, None),)
    assert m.s.pct.get("gain_impression") == ((50.0, 5),)
    assert m.s.pct.get("boost_impression") == ((125.0, None),)
    assert m.s.pct.get("score_boost") == ((15.0, None),)
    assert m.s.impression == 35 and m.s.motivation == 6 and m.s.stamina == 41 and m.s.genki == 4


def test_state_snapshot_turn_advance_and_stale_fallback(tmp_path):
    """Restoring a Turn 1 state snapshot on Turn 2 advances turns cleanly (ticking timed pct buffs while
    keeping permanent buffs), and a stale snapshot (mismatched last_row_t) falls back to trace replay."""
    import asyncio
    import json
    import random
    from types import SimpleNamespace
    from gk.agent import road
    from gk.exam import sim, traces
    from gk.exam.compiler import compile_stage
    from gk.exam.rulelang import load_cards, stage_rules

    lib = load_cards()
    deck = ["究極スマイル", "星屑センセーション", "止められない想い+", "ラブリーウインク+", "ファンサの基本+"]
    cfg = compile_stage({
        "idol": "葛城リーリヤ【白線】",
        "stage": None,
        "stage_key": "produce-final",
        "saved": 1000.0,
        "stamina": 45,
        "max_stamina": 45,
        "pass_rank": 3,
        "from_turn": 1,
        "mults": {"vo": 10.0, "da": 10.0, "vi": 20.0},
        "turns": ["vi", "vo", "vi", "da"],
        "events": {},
        "items": [],
        "extra_draw": 0,
        "deck": deck,
        "drinks": [],
        "custom": {},
    })
    ev_rules, item_rules, cards = stage_rules(cfg)
    mults = [cfg["mults"][t] for t in cfg["turns"]]

    m1 = road.Mirror(deck, mults, 45, lib, cards, drinks=[])
    m1.rng = random.Random(0)
    m1.s.turn = 1
    sim.init_observed_stage(m1.s, cfg, ev_rules, item_rules, cfg["turns"], 0, m1.rng)
    m1.s.pct = {
        "add_card_impression": ((6.0, None),),
        "gain_impression": ((50.0, 5),),
    }

    traces_dir = tmp_path / "data" / "road" / "traces"
    traces_dir.mkdir(parents=True)
    trace_file = "葛城リーリヤ【白線】-produce-final-1000.jsonl"
    row_t = 1010.0
    row = {
        "t": row_t, "turn": 1, "turns_left": 4, "type": "vi", "mult": 2000,
        "hud": {"hp": 45, "genki": 0, "score": 0, "rivals": []},
        "statuses": {}, "hand": ["究極スマイル", "星屑センセーション", "ファンサの基本+"],
        "hand_count": 3, "hand_partial": False,
        "play": "究極スマイル", "sim_before": {}, "sim_after": {},
    }
    (traces_dir / trace_file).write_text(json.dumps(row, ensure_ascii=False) + "\n")
    traces.snapshot_path(traces_dir / trace_file).write_text(json.dumps(cfg, ensure_ascii=False))

    steps: list[tuple[str, str]] = []
    async def _step(msg, level="info"):
        steps.append((msg, level))

    run = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "data")),
        road_trace=trace_file,
        step=_step,
    )
    road.save_battle_state(run, m1.s, last_row_t=row_t, turns_left=4)

    # 1. Resume on Turn 2: snapshot is restored and end_turn() ticks gain_impression 5 -> 4, keeping permanent +6.
    m2 = road.Mirror(deck, mults, 45, lib, cards, drinks=[])
    m2.rng = random.Random(0)
    m2.s.turn = 2
    sim.init_observed_stage(m2.s, cfg, ev_rules, item_rules, cfg["turns"], 0, m2.rng)
    asyncio.run(road.resume_from_trace(run, m2, cfg, 2, {"turns_left": 3, "score": 100, "held_drinks": []}))
    assert m2.s.turn == 2 and m2.s.score == 100
    assert m2.s.pct.get("add_card_impression") == ((6.0, None),)
    assert m2.s.pct.get("gain_impression") == ((50.0, 4),)
    mark = json.loads((traces_dir / trace_file).read_text().splitlines()[-1])
    assert mark["config"] == "state_snapshot"

    # 2. Stale snapshot (mismatched last_row_t): safely falls back to trace replay (config == "snapshot").
    stale_path = traces.state_snapshot_path(traces_dir / trace_file)
    stale = json.loads(stale_path.read_text())
    stale["last_row_t"] = row_t - 99.0
    stale_path.write_text(json.dumps(stale, ensure_ascii=False))
    m3 = road.Mirror(deck, mults, 45, lib, cards, drinks=[])
    m3.rng = random.Random(0)
    m3.s.turn = 2
    sim.init_observed_stage(m3.s, cfg, ev_rules, item_rules, cfg["turns"], 0, m3.rng)
    asyncio.run(road.resume_from_trace(run, m3, cfg, 2, {"turns_left": 3, "score": 100, "held_drinks": []}))
    assert m3.s.turn == 2 and m3.s.pct.get("add_card_impression") == ((6.0, None),)
    mark2 = json.loads((traces_dir / trace_file).read_text().splitlines()[-1])
    assert mark2["config"] == "snapshot" and mark2["replayed"] == 1


def test_state_snapshot_round_trip_preserves_repeat_fresh():
    """Snapshot round-trip preserves RepeatEntry.fresh (and keeps old snapshots backward-compatible)."""
    import copy
    import random
    from gk.exam import sim

    lib = sim.load_cards()
    drinks = sim.load_drinks()
    deck = [lib["止められない想い+"] for _ in range(6)]
    rng = random.Random(0)
    s = sim.new_state(deck, [1.0] * 5, 30, rng=rng, drinks=[drinks["特製ハツボシエキス"]])

    # Drink 特製ハツボシエキス on T1 -> repeat entry is fresh=True.
    sim.step(s, sim.DRINK_BASE + 0, rng)
    snap = s.to_snapshot()
    assert "repeat:0" in snap["fresh"]

    # Round-trip preserves fresh=True: survives end of T1, expires at end of T2.
    restored = sim.State.from_snapshot(snap, lib=lib)
    assert "repeat:0" in restored.fresh
    assert len(restored.repeat) == 1
    sim.step(restored, sim.REST, random.Random(0))
    assert restored.turn == 2
    assert len(restored.repeat) == 1
    assert "repeat:0" not in restored.fresh
    sim.step(restored, sim.REST, random.Random(0))
    assert restored.turn == 3
    assert len(restored.repeat) == 0

    # Backward compatibility: old snapshot without "repeat:0" in fresh loads with fresh=False
    # and expires at the end of the current turn.
    old_snap = copy.deepcopy(snap)
    old_snap["fresh"] = [f for f in old_snap["fresh"] if not f.startswith("repeat:")]
    restored_old = sim.State.from_snapshot(old_snap, lib=lib)
    assert "repeat:0" not in restored_old.fresh
    assert len(restored_old.repeat) == 1
    sim.step(restored_old, sim.REST, random.Random(0))
    assert restored_old.turn == 2
    assert len(restored_old.repeat) == 0


def test_resume_parked_turn1_scrolled_inventory_modal_via_resume_campaign_and_exam(tmp_path, monkeypatch):
    """Run #13 W18 Attempt 2 regression: a Turn-1 `所持スキルカード` modal scrolled past zone
    headers (showing `枚数詳細` + `スキルカード(26)` + `Pアイテム` + `閉じる`, even with garbled
    title `所持スキルカ 人"`) must be recognized by `_interrupted_inventory_close` and cleanly
    resumed via both `resume_exam` and `resume_campaign`."""
    import asyncio
    import json
    from types import SimpleNamespace
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View

    run_id = "20261225-172008-初-legend-花海佑芽_The_Rolling_Riceball_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    deck = ["仕草の基本"] * 26
    checkpoint = {
        "run_id": run_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": "花海佑芽【The Rolling Riceball】",
        "plan": "ロジック",
        "known_plan": True,
        "specialty": "やる気",
        "family": "ロジック",
        "dry_run": False,
        "status": "failed",
        "started_at": 1798219220.0,
        "updated_at": 1798219317.0,
        "week": 18,
        "total_weeks": 18,
        "midterm_week": 10,
        "weeks_remaining": 0,
        "weeks_to_exam": 0,
        "stamina": 28,
        "max_stamina": 44,
        "p_points": 360,
        "stats": {"vo": 970, "da": 1305, "vi": 1156},
        "stat_weights": {"vo": 0.2, "da": 0.45, "vi": 0.35},
        "deck": deck,
        "items": [],
        "drinks": [],
        "custom_cards": {},
        "custom_card_slots": {},
        "custom_receipts": {},
        "challenge_triggers": {"slot1": 0, "school_end": 0, "every3": 0, "cards_acquired": 0},
        "campaign_origin": run_id,
        "campaign_parent": None,
        "campaign_sources": [],
        "post_produce": False,
        "final_retries_used": 1,
        "last_battle_spec": {"kind": "final", "week": 18, "turns": 12},
        "history": [
            {
                "ts": 1798219246.0,
                "step": 9,
                "screen": "lesson_or_exam",
                "week": 18,
                "recommendation": {"action": "handoff_battle", "reason": "delegate to battle solver loop"},
                "planned_tap": None,
            },
        ],
    }
    (runs_dir / f"{run_id}.json").write_text(json.dumps(checkpoint, ensure_ascii=False))

    def make_scrolled_inventory(title_text: str, ts: float, *, with_detail: bool = True) -> View:
        els = [
            El("button", (0.0, 0.0219, 0.3944, 0.0437), title_text, state="secondary"),
            El("button", (0.7926, 0.0344, 0.1741, 0.0312), "獲得ガイド", state="dim"),
            El("text", (0.2648, 0.1385, 0.213, 0.0281), "仕草の基本"),
            El("icon", (0.8407, 0.7396, 0.1185, 0.0312), "view-list"),
            El("button", (0.037, 0.7885, 0.4889, 0.0583), "スキルカード(26)", state="secondary"),
            El("button", (0.5259, 0.7885, 0.437, 0.0583), "Pアイテム", state="secondary"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "閉じる", state="secondary"),
        ]
        if with_detail:
            els.append(El("button", (0.037, 0.8844, 0.2593, 0.0448), "枚数詳細", state="secondary"))
        return View(elements=els, ts=ts)

    v1 = make_scrolled_inventory('所持スキルカ 人"', 200.0)
    v2 = make_scrolled_inventory("所持スキルカ", 201.0)
    assert produce._interrupted_inventory_close(v1) is not None
    assert produce._interrupted_inventory_close(v2) is not None
    # Map inventory without zone headers and without `枚数詳細` still fails closed.
    assert produce._interrupted_inventory_close(make_scrolled_inventory("所持スキルカード", 202.0, with_detail=False)) is None

    # 1. `exam_resume.verify` dry_run succeeds with `initial=v1` and second scene `v2`.
    views = iter([v2])
    r = SimpleNamespace(scene=lambda pred=None, what="", timeout=10: asyncio.sleep(0, result=next(views)))
    st = produce.ProduceState(
        run_id="probe-exam", scenario="初", difficulty="legend", idol="", plan="ロジック", dry_run=True,
    )
    assert asyncio.run(exam_resume.verify(r, tmp_path, st, ProduceGuard(), run_id, initial=v1)) is None
    assert st.idol == "花海佑芽【The Rolling Riceball】" and st.week == 18 and len(st.deck) == 26

    # 2. `produce_play` with `resume_campaign=run_id` routes the parked inventory modal
    # through `exam_resume.verify` (not `card_pick`) and cleanly returns dry_run verification.
    play_views = iter([v1, v2])
    service = SimpleNamespace(cfg=SimpleNamespace(data=tmp_path))
    run_campaign = SimpleNamespace(
        service=service,
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "花海佑芽【The Rolling Riceball】",
            "plan": "ロジック",
            "dry_run": "1",
            "resume_campaign": run_id,
        },
        scene=lambda pred=None, what="", timeout=10: asyncio.sleep(0, result=next(play_views)),
        step=lambda *a, **kw: asyncio.sleep(0),
    )
    msg = asyncio.run(produce.produce_play(run_campaign))
    assert msg == "dry_run: matching interrupted exam checkpoint, schedule not opened"
