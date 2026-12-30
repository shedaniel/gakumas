from pathlib import Path

import cv2
import numpy as np
import pytest

from gk.agent import battle_targets, road
from gk.agent.scene import View, El


def test_exact_archived_stage_and_owner():
    from gk.agent import shop_resume
    path = Path(__file__).resolve().parents[3] / "data/produce/reviews/20261212-w16t3.json"
    if not path.is_file():
        pytest.skip("requires archived W16 capture")
    view = shop_resume.scene(path)
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    hand = [("始まりの合図+", 108), ("思考の基本", 270), ("天下無双", 505)]
    assert road.recovered_lift_x(frame, view, hand, "天下無双", "") == battle_targets.selected_card(frame, None)[0]
    assert road.recovered_lift_x(frame, view, hand, "思考の基本", "") is None
    assert road.recovered_lift_x(frame, view, hand+hand, "天下無双", "") is None


def test_normalized_noisy_title_requires_independent_matching_label_and_margin(monkeypatch):
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    monkeypatch.setattr(battle_targets, "selected_card", lambda *_: (250,700))
    monkeypatch.setattr(battle_targets, "tooltip", lambda *_: (80,300,400,300))
    monkeypatch.setattr(road, "selected_label", lambda *_: None)
    target = "ステージングの基本+"
    view = View([
        El("button", (.85,.55,.10,.05), "SKIP"),
        El("text", (.3,.32,.3,.02), "ステージングの基夲＋"),
        El("text", (.36,.84,.2,.02), target),
    ], 1)
    hand = [(target,250), ("楽観的", 400)]
    assert road.recovered_lift_x(frame, view, hand, target, "") == 250
    assert not road.recovered_lift_x(frame, view, hand, target, "楽観的")
    assert not road.recovered_lift_x(frame, view, hand+ [("ステージングの基木+",120)], target, "")
    view.elements[1].text = "楽観的"
    assert not road.recovered_lift_x(frame, view, hand, target, "")
    view.elements[1].text = "ステージングの基夲"
    assert not road.recovered_lift_x(frame, view, hand, target, "")
    view.elements[1].text = ""
    assert not road.recovered_lift_x(frame, view, hand, target, "")


def test_wave72i_select_card_settle_reread_and_fail_closed(monkeypatch):
    """Wave 72I: `select_card` re-reads once on a transient `"unknown"` tooltip OCR read
    (e.g. `+` → `も` mid-fade) and stays strictly fail-closed on wrong cards, upgrade
    mismatches, and persistent noise."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    panel = (71, 439, 398, 189)
    names = ["えいえいおー+", "励まし", "距離感の基本"]
    meant = "えいえいおー+"

    # Never loosen `lift_verdict` for `+` → `も` or `+` vs non-`+`.
    assert road.lift_verdict("えいえいおーも", meant, names) == "unknown"
    assert road.lift_verdict("えいえいおー", meant, names) == "unknown"
    assert road.lift_verdict("励まし", meant, names) == "wrong"

    monkeypatch.setattr(road, "_card_motion", AsyncMock(return_value=(780.0, 500.0)))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: panel)

    def _run_select(reads: list[str]):
        calls = 0

        async def fake_ocr_regions(_r, _f, _boxes):
            nonlocal calls
            text = reads[min(calls, len(reads) - 1)]
            calls += 1
            return {"title": [{"text": text, "box": [197, 446, 148, 27]}]}

        monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
        run = SimpleNamespace(frame=AsyncMock(return_value=frame), poke=AsyncMock())
        verdict, title = asyncio.run(road.select_card(run, 108.5, meant, names))
        return verdict, title, calls

    # Positive: transient `+` → `も` recovers on settled second read.
    assert _run_select(["えいえいおーも", "えいえいおー+"]) == ("ok", "えいえいおー+", 2)
    # Happy path: clean first read does not incur a second OCR call.
    assert _run_select(["えいえいおー+"]) == ("ok", "えいえいおー+", 1)
    # Fail-closed: settled unupgraded title still returns `"unknown"` (never `"ok"`).
    assert _run_select(["えいえいおーも", "えいえいおー"]) == ("unknown", "えいえいおー", 2)
    # Fail-closed: settled wrong card returns `"wrong"`.
    assert _run_select(["えいえいおーも", "励まし"]) == ("wrong", "励まし", 2)
    # Fail-closed: persistent noisy read remains `"unknown"`.
    assert _run_select(["えいえいおーも", "えいえいおーも"]) == ("unknown", "えいえいおーも", 2)


def test_wave72i_checked_selection_and_saved_lift_replay(monkeypatch):
    """Wave 72I replay: W7 Da Lesson Turn 1/8 (`えいえいおー+` misread as `えいえいおーも`
    on the initial lift crop while the settled full-frame scene reads `えいえいおー+`)."""
    import asyncio
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from gk.agent import pile_scan

    saved_scene = {
        "ts": 1798634890.4942615,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0278, 0.0219, 0.2222, 0.0729], "text": "残りターン数 8", "state": "dim"},
            {"kind": "button", "box": [0.8704, 0.5813, 0.1037, 0.0583], "text": "SKIP", "state": "secondary"},
            {"kind": "text", "box": [0.3648, 0.4646, 0.2741, 0.0281], "text": "えいえいおー+", "score": 0.978},
            {"kind": "text", "box": [0.4574, 0.4938, 0.0852, 0.0177], "text": "Mental", "score": 0.999},
            {"kind": "text", "box": [0.1074, 0.8396, 0.1463, 0.0208], "text": "えいえいお", "score": 0.976},
            {"kind": "text", "box": [0.137, 0.8667, 0.1, 0.0187], "text": "SELEC", "score": 0.987},
            {"kind": "text", "box": [0.4519, 0.8594, 0.0981, 0.0229], "text": "励まし", "score": 1.0},
            {"kind": "text", "box": [0.7093, 0.8594, 0.1815, 0.024], "text": "距離感の基本", "score": 1.0},
        ],
    }
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    panel = (71, 439, 398, 189)
    meant = "えいえいおー+"
    slot_x = 108.513
    hand = [(meant, slot_x), ("励まし", 270.0), ("距離感の基本", 432.0)]
    deck = [n for n, _ in hand]
    view = View.parse(saved_scene)

    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: panel)
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (107, 726))
    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (418, 900))

    # `_turns_left_matches`: corroborates `None` from full-frame `残りターン数 8`,
    # but never overrides an explicit conflicting `turns_left`.
    assert road._turns_left_matches({"turns_left": None}, view, 8) is True
    assert road._turns_left_matches({"turns_left": None}, view, 7) is False
    assert road._turns_left_matches({"turns_left": 7}, view, 8) is False
    assert road._turns_left_matches({"turns_left": 8}, view, None) is False

    # `_checked_selection` recovers even when `fresh["turns_left"]` was `None`.
    hud = {"turns_left": 8, "hp": 32, "genki": 0, "score": 0, "skip": True, "select": False,
           "lesson_dial": True, "hand": hand, "frame": frame}
    run = SimpleNamespace(
        frame=AsyncMock(return_value=frame),
        poke=AsyncMock(),
        step=AsyncMock(),
        service=SimpleNamespace(reader=lambda _f: saved_scene),
    )
    monkeypatch.setattr(road, "select_card", AsyncMock(return_value=("unknown", "えいえいおーも")))
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=dict(hud, turns_left=None, select=True)))
    assert asyncio.run(road._checked_selection(run, slot_x, meant, deck, deck, [], [], hud, deck)) == (107, "ok", meant)

    # Fail-closed: explicit turn change blocks recovery.
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=dict(hud, turns_left=7, select=True)))
    assert asyncio.run(road._checked_selection(run, slot_x, meant, deck, deck, [], [], hud, deck)) == (
        slot_x, "unknown", "えいえいおーも"
    )

    # Exact tooltip title + aligned HSV marker recovers even when `SELEC` OCR is dropped
    # and the hand-strip OCR is truncated (`えいえいお`).
    view_no_select = View.parse({
        **saved_scene,
        "elements": [e for e in saved_scene["elements"] if e["text"] != "SELEC"],
    })
    assert road.selected_label(frame, view_no_select, 107, meant) is None
    assert road.recovered_lift_x(frame, view_no_select, hand, meant, "えいえいおーも") == 107

    # Fail-closed negatives on `recovered_lift_x`:
    # 1) Unupgraded tooltip vs upgraded target (`+` mismatch).
    view_unupgraded = View.parse({
        **saved_scene,
        "elements": [
            {**e, "text": "えいえいおー"} if e["text"] == "えいえいおー+" else e
            for e in saved_scene["elements"]
            if e["text"] != "SELEC"
        ],
    })
    assert road.recovered_lift_x(frame, view_unupgraded, hand, meant, "えいえいおーも") is None
    # 2) Upgraded tooltip vs unupgraded target (`+` mismatch).
    assert road.recovered_lift_x(
        frame, view_no_select, [("えいえいおー", slot_x), ("励まし", 270.0)], "えいえいおー", "えいえいおーも"
    ) is None
    # 3) Wrong card tooltip.
    view_wrong = View.parse({
        **saved_scene,
        "elements": [
            {**e, "text": "励まし"} if e["text"] == "えいえいおー+" else e
            for e in saved_scene["elements"]
            if e["text"] != "SELEC"
        ],
    })
    assert road.recovered_lift_x(frame, view_wrong, hand, meant, "えいえいおーも") is None
    # 4) Misaligned HSV marker (marker on slot 1 while `meant` is on slot 0).
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (270, 726))
    assert road.recovered_lift_x(frame, view_no_select, hand, meant, "えいえいおーも") is None

    # Direct on-disk artifact replay when present on the live box (read-only).
    trace_json = Path(
        "/media/gakumas/data/road/traces/花海咲季【Agitato】-produce-lesson-1798634889.lift-1798634890902348639.json"
    )
    trace_jpg = trace_json.with_suffix(".jpg")
    if trace_json.is_file() and trace_jpg.is_file():
        monkeypatch.undo()
        live_frame = cv2.imread(str(trace_jpg))
        live_data = json.loads(trace_json.read_text())
        live_view = View.parse(live_data["scene"])
        live_meant = live_data["meant"]
        live_x = live_data["slot_x"]
        live_hand = [(live_meant, live_x), ("励まし", 270.0), ("距離感の基本", 432.0)]
        assert road.recovered_lift_x(live_frame, live_view, live_hand, live_meant, "えいえいおーも") == 107
        assert road._turns_left_matches({"turns_left": None}, live_view, 8) is True
        assert road.recovered_lift_x(live_frame, live_view, live_hand, "励まし", "えいえいおーも") is None

    paused_json = Path("/tmp/speedrun_paused6_scene.json")
    paused_jpg = Path("/tmp/speedrun_paused6.jpg")
    if paused_json.is_file() and paused_jpg.is_file():
        paused_frame = cv2.imread(str(paused_jpg))
        paused_payload = json.loads(paused_json.read_text())["payload"]
        paused_view = View.parse(paused_payload)
        assert road.recovered_lift_x(paused_frame, paused_view, hand, meant, "えいえいおーも") == 107
        assert road.recovered_lift_x(paused_frame, paused_view, hand, "励まし", "えいえいおーも") is None


def test_wave73b_triple_plus_upgraded_card_lift_and_fail_closed(monkeypatch):
    """Wave 73B: upgraded cards with two custom/support `+` badges display as `Name+++`
    in the lift tooltip and must verify against `Name+` while staying strictly fail-closed
    on unupgraded targets, 4+ pluses, dropped decorative symbols + `+++`, and wrong cards."""
    import asyncio
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from gk.agent import trained_hand

    names = ["リスタート", "元気な挨拶+", "あのときの約束", "スイートトラップ♡+"]

    # Positive: exact upgraded card (`+`) with two custom/support `+` markers (`+++`).
    assert road._card_titles_match("元気な挨拶+++", "元気な挨拶+") is True
    assert road._card_titles_match("スイートトラップ♡+++", "スイートトラップ♡+") is True
    assert road.lift_verdict("元気な挨拶+++", "元気な挨拶+", names) == "ok"
    assert road.lift_verdict("スイートトラップ♡+++", "スイートトラップ♡+", names) == "ok"

    # Fail-closed negatives:
    # 1) Unupgraded expected card must NEVER match `+++`.
    assert road._card_titles_match("元気な挨拶+++", "元気な挨拶") is False
    assert road.lift_verdict("元気な挨拶+++", "元気な挨拶", ["元気な挨拶", "リスタート"]) == "unknown"
    # 2) 4+ trailing pluses remain rejected.
    assert road._card_titles_match("元気な挨拶++++", "元気な挨拶+") is False
    assert road.lift_verdict("元気な挨拶++++", "元気な挨拶+", names) == "unknown"
    # 3) `+++` combined with dropped decorative symbol remains rejected (Wave 72E invariant).
    assert road._card_titles_match("スイートトラップ+++", "スイートトラップ♡+") is False
    assert road.lift_verdict("スイートトラップ+++", "スイートトラップ♡+", names) == "unknown"
    # 4) Wrong card with `+++` is rejected as `"wrong"`.
    assert road._card_titles_match("リスタート+++", "元気な挨拶+") is False
    assert road.lift_verdict("リスタート+++", "元気な挨拶+", names) == "wrong"
    # 5) Empty/symbol-only noise never matches.
    assert road._card_titles_match("+++", "+") is False
    assert road.lift_verdict("+++", "+", names) == "unknown"

    # `select_card` verifies `元気な挨拶+++` on the first OCR read without unnecessary settle retries.
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    panel = (71, 439, 398, 189)
    monkeypatch.setattr(road, "_card_motion", AsyncMock(return_value=(780.0, 500.0)))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: panel)

    calls = 0

    async def fake_ocr_regions(_r, _f, _boxes):
        nonlocal calls
        calls += 1
        return {"title": [{"text": "元気な挨拶+++", "box": [193, 446, 156, 27]}]}

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    run = SimpleNamespace(frame=AsyncMock(return_value=frame), poke=AsyncMock())
    assert asyncio.run(road.select_card(run, 269.0, "元気な挨拶+", names)) == ("ok", "元気な挨拶+++")
    assert calls == 1

    # Direct read-only replay of all 3 saved Hiro W18 Final Exam T11 lift artifacts when present.
    monkeypatch.undo()
    trace_dir = Path("/media/gakumas/data/road/traces")
    hand = [("リスタート", 107.0), ("元気な挨拶+", 269.0), ("あのときの約束", 431.0)]
    for ts in ("1798656560952412188", "1798656570768572339", "1798656580630948587"):
        lift_json = trace_dir / f"篠澤広【光景】-produce-final-1798656348.lift-{ts}.json"
        lift_jpg = lift_json.with_suffix(".jpg")
        if not (lift_json.is_file() and lift_jpg.is_file()):
            continue
        live_frame = cv2.imread(str(lift_jpg))
        live_data = json.loads(lift_json.read_text())
        live_view = View.parse(live_data["scene"])
        live_panel = battle_targets.tooltip(live_frame)
        assert live_panel is not None
        left, top, width, _ = live_panel
        h, w = live_frame.shape[:2]
        titles = [
            e.text for e in live_view.elements
            if e.kind in ("text", "button")
            and left < e.centre[0] * w < left + width
            and top < e.centre[1] * h < top + 0.10 * width
            and not trained_hand.is_title_cost_badge(e.text, e.centre[0] * w, left, width)
        ]
        assert titles == ["元気な挨拶+++"]
        assert road.lift_verdict(titles[0], live_data["meant"], names) == "ok"
        assert road.lift_verdict(titles[0], "元気な挨拶", ["元気な挨拶", "リスタート"]) == "unknown"
        assert road.lift_verdict(titles[0], "リスタート", names) == "wrong"
        assert road.recovered_lift_x(
            live_frame, live_view, hand, live_data["meant"], titles[0]
        ) == battle_targets.selected_card(live_frame, None)[0]
        assert road.recovered_lift_x(
            live_frame, live_view, [("リスタート", 107.0), ("元気な挨拶", 269.0), ("あのときの約束", 431.0)],
            "元気な挨拶", titles[0]
        ) is None
        assert road.recovered_lift_x(live_frame, live_view, hand, "リスタート", titles[0]) is None
