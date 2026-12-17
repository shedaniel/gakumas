"""A later verification-only handoff may disagree with the opening lesson targets."""
import asyncio
import json
from pathlib import Path

import pytest

from gk.agent import produce
from test_produce import FakeProduceRun, _el, _view, _schedule_pair, _CHALLENGE_ITEMS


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


def test_isolated_labels_accepts_temporary_plus_plus_only():
    from gk.agent import exam_observation

    row = (0, 795, 540, 69)
    labels = [("鳴り止まない拍手+", 107.5), ("楽観的+", 270.0), ("存在感+", 432.5)]
    els = [
        {"text": "鳴り止まない拍手++", "box": (38.0, 827.0, 138.0, 20.0)},
        {"text": "楽観的+", "box": (241.0, 827.0, 59.0, 20.0)},
        {"text": "存在感+", "box": (404.0, 827.0, 59.0, 20.0)},
    ]
    assert exam_observation.isolated_labels(els, labels, row) == [
        ("鳴り止まない拍手+", 107.0), ("楽観的+", 270.5), ("存在感+", 433.5),
    ]
    assert not exam_observation.isolated_labels([dict(els[0], text="鳴り止まない拍手+++"), *els[1:]], labels, row)
    assert not exam_observation.isolated_labels([dict(els[0], text="鳴り止まない拍手"), *els[1:]], labels, row)


def test_read_lesson_hud_recovers_enlarged_double_plus_and_wide_boxes(monkeypatch):
    from types import SimpleNamespace
    import cv2
    import numpy as np
    from gk.agent import road
    from gk.agent.lesson_hud import lesson_boxes
    from gk.agent.scene import El

    frame = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    _, top, _, height = regions["hand"]
    title_y = top + 0.55 * height
    icon_y = top + 0.15 * height
    bands = [107.5, 270.0, 432.5]
    names = ["鳴り止まない拍手", "楽観的+", "存在感+"]

    full_payload = {
        "elements": [
            {"kind": "text", "text": "鳴り止まない拍手++", "box": [38 / 540, (title_y - 10) / 960, 138 / 540, 20 / 960], "score": 0.99},
            {"kind": "text", "text": "楽観的+", "box": [241 / 540, (title_y - 10) / 960, 59 / 540, 20 / 960], "score": 0.99},
            {"kind": "button", "text": "存在感+", "box": [404 / 540, (title_y - 10) / 960, 59 / 540, 20 / 960], "score": 0.99},
        ]
    }
    got_1x = {
        "turn": [{"text": "6", "box": regions["turn"][:4]}],
        "goal": [{"text": "CLEARまで", "box": regions["goal"][:4]}],
        "meter": [{"text": "60", "box": regions["meter"][:4]}],
        "hp": [{"text": "41", "box": regions["hp"][:4]}],
        "genki": [],
        "skip": [{"text": "SKIP", "box": regions["skip"][:4]}],
        "hand": [
            {"text": "鳴止まない拍手", "box": (0.0, float(top), 200.0, float(height))},
            {"text": "楽観的+", "box": (200.0, float(top), 152.0, float(height))},
            {"text": "存在感+", "box": (352.0, float(top), 189.0, float(height))},
        ],
        "before": [],
        "cleared": [],
        "icon": [],
    }
    enlarged_mode = {"agree": True}

    async def fake_ocr_regions(run, f, regs):
        if "2" in regs and "3" in regs:
            card0 = "鳴り止まない拍手++" if enlarged_mode["agree"] else "鳴り止まない拍手"
            return {
                "2": [
                    {"text": card0, "box": (38.5, title_y - 11, 140.0, 22.0)},
                    {"text": "楽観的+", "box": (240.0, title_y - 11, 60.0, 22.0)},
                    {"text": "回", "box": (364.0, icon_y - 9, 20.0, 18.0)},
                    {"text": "存在感+", "box": (404.0, title_y - 10, 59.0, 20.0)},
                ],
                "3": [
                    {"text": card0, "box": (38.7, title_y - 10, 138.0, 20.0)},
                    {"text": "M", "box": (205.0, icon_y - 9, 17.0, 18.0)},
                    {"text": "楽観的+", "box": (241.7, title_y - 10, 59.0, 19.3)},
                    {"text": "存在感+", "box": (404.0, title_y - 10, 59.0, 19.3)},
                ],
            }
        return got_1x

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road, "card_bands", lambda *a: list(bands))
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    run = SimpleNamespace(service=SimpleNamespace(reader=lambda f: full_payload))

    hud = asyncio.run(road._read_lesson_hud(run, frame, names, {"clear_score": 90, "perfect_score": 250}))
    assert hud["hand"] == [("鳴り止まない拍手+", 107.5), ("楽観的+", 270.0), ("存在感+", 432.5)]
    assert hud["turns_left"] == 6 and hud["score"] == 30 and hud["hp"] == 41 and hud["exact_slots"] is True

    # Negative: if enlarged strips disagree on the + upgrade, full-frame ++ must not pass alone.
    enlarged_mode["agree"] = False
    hud_bad = asyncio.run(road._read_lesson_hud(run, frame, names, {"clear_score": 90, "perfect_score": 250}))
    assert hud_bad["hand"] == []


def test_canonical_card_similarity_preserves_upgrades_and_rejects_ambiguity():
    from gk.agent import exam_observation, road

    deck = ["アドリブ", "アドリブ+", "ステージングの基本", "鳴り止まない拍手"]
    assert exam_observation.canonical_card("アドリプ+", candidates=deck) == "アドリブ+"
    assert exam_observation.canonical_card("アドリプ++", candidates=deck) == "アドリブ+"
    assert exam_observation.canonical_card("スジングの基本", candidates=deck) == "ステージングの基本"
    assert exam_observation.canonical_card("鳴止まない拍手", candidates=deck) == "鳴り止まない拍手"
    # Upgrade state must never flip across similarity matches.
    assert exam_observation.canonical_card("アドリプ", candidates=["アドリブ+"]) is None
    assert exam_observation.canonical_card("アドリプ+", candidates=["アドリブ"]) is None
    assert exam_observation.canonical_card("鳴り止まない拍手+++", candidates=["鳴り止まない拍手+"]) is None
    # Ambiguous near-ties must be rejected cleanly.
    assert exam_observation.canonical_card("表の基本", candidates=["表情の基本", "表現の基本"]) is None

    hand = road.read_hand(
        [
            {"text": "アドリプ+", "box": (151.0, 826.0, 77.0, 23.0)},
            {"text": "スジングの基本", "box": (281.0, 822.0, 144.0, 29.0)},
        ],
        deck,
    )
    assert [n for n, _ in hand] == ["アドリブ+", "ステージングの基本"]
    merged = road.read_hand(
        [{"text": "楽観的魅惑のパフォアドリプ++", "box": (10.0, 822.0, 520.0, 29.0)}],
        ["楽観的", "魅惑のパフォーマンス", "アドリブ", "アドリブ+"],
    )
    assert [n for n, _ in merged] == ["楽観的", "魅惑のパフォーマンス", "アドリブ+"]
    assert road._split_hand_labels("ステップの基本", ["ステップの基本+", "ステップの基本"]) == [("ステップの基本", 7)]


def test_read_lesson_hud_recovers_t6_dakuten_slip_with_3x_priority(monkeypatch):
    from types import SimpleNamespace
    import cv2
    import numpy as np
    from gk.agent import road
    from gk.agent.lesson_hud import lesson_boxes

    frame = np.zeros((960, 540, 3), np.uint8)
    cv2.circle(frame, (270, 95), 66, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 95), (60, 60), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    _, top, _, height = regions["hand"]
    title_y = top + 0.55 * height
    bands = [188.5, 351.5]
    names = ["アドリブ", "アドリブ+", "ステージングの基本"]

    full_payload = {
        "elements": [
            {"kind": "text", "text": "アドリプ+", "box": [151 / 540, (title_y - 10) / 960, 77 / 540, 20 / 960], "score": 0.99},
            {"kind": "text", "text": "ステージングの基本", "box": [281 / 540, (title_y - 10) / 960, 144 / 540, 24 / 960], "score": 0.99},
        ]
    }
    got_1x = {
        "turn": [{"text": "3", "box": regions["turn"][:4]}],
        "goal": [{"text": "CLEARまで", "box": regions["goal"][:4]}],
        "meter": [{"text": "34", "box": regions["meter"][:4]}],
        "hp": [{"text": "33", "box": regions["hp"][:4]}],
        "genki": [],
        "skip": [{"text": "SKIP", "box": regions["skip"][:4]}],
        "hand": [{"text": "アドリプ+ 2 ステージングの基本", "box": (0.0, float(top), 541.0, float(height))}],
        "before": [],
        "cleared": [],
        "icon": [],
    }
    enlarged_mode = {"agree": True}

    async def fake_ocr_regions(run, f, regs):
        if "2" in regs and "3" in regs:
            card0 = "アドリブ+" if enlarged_mode["agree"] else "アドリブ"
            return {
                "3": [
                    {"text": card0, "box": (152.0, title_y - 10, 76.0, 21.0)},
                    {"text": "ステージングの基本", "box": (281.0, title_y - 12, 143.0, 28.0)},
                ],
                "2": [
                    {"text": card0, "box": (-0.5, float(top), 255.5, float(height))},
                    {"text": "ステージングの基本", "box": (255.0, float(top), 286.0, float(height))},
                ],
            }
        return got_1x

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road, "card_bands", lambda *a: list(bands))
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    run = SimpleNamespace(service=SimpleNamespace(reader=lambda f: full_payload))

    hud = asyncio.run(road._read_lesson_hud(run, frame, names, {"clear_score": 120, "perfect_score": 300}))
    assert hud["hand"] == [("アドリブ+", 188.5), ("ステージングの基本", 351.5)]
    assert hud["turns_left"] == 3 and hud["score"] == 86 and hud["hp"] == 33 and hud["exact_slots"] is True

    # Negative: if enlarged disagrees on +, alignment must refuse rather than guess.
    enlarged_mode["agree"] = False
    hud_bad = asyncio.run(road._read_lesson_hud(run, frame, names, {"clear_score": 120, "perfect_score": 300}))
    assert hud_bad["hand"] == []


def test_pre_lesson_stop_resume_and_turn1_handoff(tmp_path, monkeypatch):
    """A Week 4 Vi.SP lesson confirmed before stopping on a loading screen must resume cleanly as Turn 1."""
    drinks = ["初星ホエイプロテイン", "烏龍茶"]
    prior = produce.ProduceState(
        run_id="20261217-125643-syn",
        week=4,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        status="stopped",
        stamina=26,
        max_stamina=36,
        stats={"vo": 195, "da": 215, "vi": 515},
        setup_challenge_equipped=["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"],
        drinks=list(drinks),
        last_battle_spec=None,
        history=[
            *_schedule_pair(4, "lesson", sp=True),
            {"week": 4, "screen": "unknown", "planned_tap": None},
            {
                "week": 4,
                "screen": "popup_reward",
                "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"], "item": "とうちょーのきろく"},
                "planned_tap": {"label": "とうちょーのきろく"},
            },
            {"week": 4, "screen": "unknown", "planned_tap": None},
            {"week": 4, "screen": "unknown", "planned_tap": None, "reason": "Unknown screen limit reached (4/4)"},
        ],
    )
    pos_dir = tmp_path / "pos"
    produce.save_run(pos_dir, prior)

    fresh = produce.ProduceState(run_id="resumed-turn1", idol=prior.idol, dry_run=False)
    assert produce._resume_stopped_lesson(pos_dir, fresh, prior.run_id) is True
    assert fresh.week == 4
    assert fresh.drinks == drinks
    assert fresh.resume_lesson is not None
    assert fresh.resume_lesson["stat"] == "vi"
    assert fresh.resume_lesson["sp"] is True
    assert fresh.resume_lesson["pre_lesson"] is True
    assert fresh.resume_lesson["trace_windows"] == []
    assert fresh.resume_lesson["lesson_limit_up"] == 0

    captured: list[dict] = []

    async def fake_play_battle(run, think, **kw):
        captured.append(kw)
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", fake_play_battle)
    monkeypatch.setattr("gk.agent.lesson_hud.lesson_sp_visible", lambda f: False)
    r = FakeProduceRun([], data_dir=pos_dir)
    r.frame = lambda: asyncio.sleep(0, result=object())
    turn1_view = _view(
        _el("text", "残りターン 8", 0.05, 0.05),
        _el("text", "CLEARまで 85", 0.35, 0.15),
        _el("text", "ビジュアルレッスン", 0.08, 0.02),
        _el("button", "SKIP", 0.84, 0.58),
    )
    asyncio.run(produce._run_battle_handoff(r, fresh, view=turn1_view))
    assert len(captured) == 1
    call = captured[0]
    assert call["drinks"] == drinks
    assert call["is_lesson"] is True
    assert call["clear_score"] == 85.0
    assert call["perfect_score"] == 250.0
    spec = call["battle_spec"]
    assert (spec["week"], spec["sp"], spec["turns"], spec["turn_type"]) == (4, True, 8, "vi")
    assert (spec["clear_score"], spec["perfect_score"]) == (85, 250)
    assert r.lesson_trace_windows is None
    assert fresh.resume_lesson is None

    # Negative cases must all return False without resuming.
    reward_view = _view(
        _el("text", "Vo.が64上昇した!", 0.17, 0.74),
        _el("text", "Da.が66上昇した!", 0.27, 0.81),
        _el("text", "259", 0.17, 0.44),
        _el("text", "281", 0.75, 0.44),
    )
    assert produce._resume_stopped_lesson(pos_dir, produce.ProduceState("neg-reward", idol=prior.idol, dry_run=False), prior.run_id, reward=reward_view) is False

    bad_cases = {
        "failed_status": {"status": "failed"},
        "non_transition_after_confirm": {
            "history": [
                *_schedule_pair(4, "lesson", sp=True),
                {"week": 4, "screen": "card_pick", "planned_tap": {"label": "受け取る"}},
                {"week": 4, "screen": "unknown", "planned_tap": None},
            ]
        },
        "setup_modal_after_confirm": {
            "history": [
                *_schedule_pair(4, "lesson", sp=True),
                {
                    "week": 4,
                    "screen": "setup_modal",
                    "dry_run": False,
                    "recommendation": {"action": "dismiss_setup_modal", "modal": "confirm_dialog"},
                    "planned_tap": {"label": "開始する"},
                },
                {"week": 4, "screen": "unknown", "planned_tap": None},
            ]
        },
        "missing_confirmed_lesson": {
            "history": [
                prior.history[0],
                {"week": 4, "screen": "unknown", "planned_tap": None},
            ]
        },
        "not_unknown_tail": {"history": [*_schedule_pair(4, "lesson", sp=True)]},
        "already_has_battle_spec": {
            "last_battle_spec": {"kind": "lesson", "week": 4, "turn_type": "vi", "sp": True},
        },
    }
    for name, patch_fields in bad_cases.items():
        case_dir = tmp_path / name
        bad = produce.ProduceState.from_dict({**prior.to_dict(), **patch_fields})
        produce.save_run(case_dir, bad)
        target = produce.ProduceState(f"neg-{name}", idol=prior.idol, dry_run=False)
        assert produce._resume_stopped_lesson(case_dir, target, bad.run_id) is False


def test_replay_archived_20261217_125643_pre_lesson_stop(tmp_path, monkeypatch):
    """End-to-end replay against archived `20261217-125643-初-legend-葛城リーリヤ_Agitato_`."""
    import shutil
    from gk.config import CONFIG

    src_dir = CONFIG.data / "produce" / "runs"
    target_id = "20261217-125643-初-legend-葛城リーリヤ_Agitato_"
    src_target = src_dir / f"{target_id}.json"
    if not src_target.is_file():
        pytest.skip("requires archived 20261217-125643 W4 stopped run")
    raw_target = json.loads(src_target.read_text(encoding="utf-8"))
    source_ids = [*raw_target.get("campaign_sources", []), target_id]
    if not all((src_dir / f"{sid}.json").is_file() for sid in source_ids):
        pytest.skip("requires full 20261217-125643 campaign lineage")

    replay_dir = tmp_path / "replay"
    runs_dir = produce.runs_dir(replay_dir)
    for sid in source_ids:
        shutil.copy2(src_dir / f"{sid}.json", runs_dir / f"{sid}.json")

    fresh = produce.ProduceState(run_id="replay-w4", idol=raw_target["idol"], dry_run=False)
    assert produce._resume_stopped_lesson(replay_dir, fresh, target_id) is True
    assert fresh.week == 4
    assert fresh.drinks == ["初星ホエイプロテイン", "烏龍茶"]
    assert fresh.resume_lesson is not None
    assert fresh.resume_lesson["stat"] == "vi"
    assert fresh.resume_lesson["sp"] is True
    assert fresh.resume_lesson["pre_lesson"] is True
    assert fresh.resume_lesson["trace_windows"] == []
    assert fresh.resume_lesson["lesson_limit_up"] == 0

    captured: list[tuple[dict, object]] = []

    async def fake_play_battle(run, think, **kw):
        captured.append((kw, getattr(run, "lesson_trace_windows", "UNSET")))
        return "PERFECT"

    monkeypatch.setattr(produce.road, "play_battle", fake_play_battle)
    monkeypatch.setattr("gk.agent.lesson_hud.lesson_sp_visible", lambda f: False)
    turn1_view = _view(
        _el("text", "残りターン 8", 0.05, 0.05),
        _el("text", "CLEARまで 85", 0.35, 0.15),
        _el("text", "ビジュアルレッスン", 0.08, 0.02),
        _el("button", "SKIP", 0.84, 0.58),
    )

    r_play = FakeProduceRun(
        [turn1_view],
        args={
            "dry_run": "0",
            "idol": raw_target["idol"],
            "scenario": raw_target["scenario"],
            "difficulty": raw_target["difficulty"],
            "resume_lesson": target_id,
            "max_steps": "1",
        },
        data_dir=replay_dir,
    )
    r_play.frame = lambda: asyncio.sleep(0, result=object())
    out = asyncio.run(produce.produce_play(r_play))
    assert "reached max_steps=1" in out
    assert not r_play.taps
    assert len(captured) == 1
    kw, trace_windows = captured[0]
    assert trace_windows is None
    assert kw["drinks"] == ["初星ホエイプロテイン", "烏龍茶"]
    assert kw["is_lesson"] is True
    assert kw["clear_score"] == 85.0
    assert kw["perfect_score"] == 250.0
    assert kw["battle_spec"]["week"] == 4
    assert kw["battle_spec"]["sp"] is True
    assert kw["battle_spec"]["turn_type"] == "vi"
    assert kw["battle_spec"]["clear_score"] == 85
    assert kw["battle_spec"]["perfect_score"] == 250

    # Negative mutations on a separate copy of the archived run.
    neg_dir = tmp_path / "neg_archive"
    neg_runs = produce.runs_dir(neg_dir)
    for sid in raw_target.get("campaign_sources", []):
        shutil.copy2(src_dir / f"{sid}.json", neg_runs / f"{sid}.json")
    reward_view = _view(
        _el("text", "Vo.が64上昇した!", 0.17, 0.74),
        _el("text", "Da.が66上昇した!", 0.27, 0.81),
        _el("text", "259", 0.17, 0.44),
        _el("text", "281", 0.75, 0.44),
    )
    (neg_runs / f"{target_id}.json").write_text(json.dumps(raw_target, ensure_ascii=False), encoding="utf-8")
    assert produce._resume_stopped_lesson(neg_dir, produce.ProduceState("neg-r", idol=raw_target["idol"], dry_run=False), target_id, reward=reward_view) is False

    mutations = [
        {**raw_target, "status": "failed"},
        {
            **raw_target,
            "history": [
                *raw_target["history"][:-1],
                {"week": 4, "screen": "card_pick", "planned_tap": {"label": "受け取る"}},
                raw_target["history"][-1],
            ],
        },
        {
            **raw_target,
            "history": [*raw_target["history"][:21], raw_target["history"][-1]],
        },
    ]
    for mutated in mutations:
        (neg_runs / f"{target_id}.json").write_text(json.dumps(mutated, ensure_ascii=False), encoding="utf-8")
        neg_state = produce.ProduceState("neg", idol=raw_target["idol"], dry_run=False)
        assert produce._resume_stopped_lesson(neg_dir, neg_state, target_id) is False
