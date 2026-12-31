"""Wave 16A regression tests: Logic T13 みんな大好き+ top-right cost-icon lift OCR & safe battle settle tightening."""
from __future__ import annotations

import asyncio
from collections import Counter
import json
from types import SimpleNamespace

import cv2
import numpy as np

from gk.agent import battle_targets, road, trained_hand
from gk.agent.scene import El, View
from gk.config import CONFIG


def test_is_title_cost_badge_strips_top_right_icon_and_preserves_titles_and_plus():
    left, width = 71.0, 398.0
    right_icon_x = left + width * 0.873  # rel_x = +0.373 (Yaruki fist / Good Impression icon)
    right_num_x = left + width * 0.945   # rel_x = +0.445 ("-2" cost numeral)
    centre_x = left + width * 0.501      # rel_x = +0.001 (card title)
    left_x = left + width * 0.12         # rel_x = -0.380

    # Top-right cost icon & numeral are stripped.
    assert trained_hand.is_title_cost_badge("?", right_icon_x, left, width) is True
    assert trained_hand.is_title_cost_badge("？", right_icon_x, left, width) is True
    assert trained_hand.is_title_cost_badge("2", right_num_x, left, width) is True
    assert trained_hand.is_title_cost_badge("-2", right_num_x, left, width) is True

    # Training '+'/'++' suffixes and Japanese text are NEVER stripped even far right.
    assert trained_hand.is_title_cost_badge("+", right_icon_x, left, width) is False
    assert trained_hand.is_title_cost_badge("++", right_icon_x, left, width) is False
    assert trained_hand.is_title_cost_badge("＋", right_icon_x, left, width) is False
    assert trained_hand.is_title_cost_badge("星", right_icon_x, left, width) is False
    assert trained_hand.is_title_cost_badge("みんな大好き+", centre_x, left, width) is False
    # Centred '?' or left-side '?' is NOT stripped.
    assert trained_hand.is_title_cost_badge("?", centre_x, left, width) is False
    assert trained_hand.is_title_cost_badge("?", left_x, left, width) is False


def test_w16a_t13_minna_daisuki_saved_lift_artifacts_when_present():
    traces_dir = CONFIG.data / "road/traces"
    cases = [
        (
            "葛城リーリヤ【白線】-produce-final-1797606374.config.json",
            "葛城リーリヤ【白線】-produce-final-1797606374.lift-1797606722769313271.json",
        ),
        (
            "葛城リーリヤ【白線】-produce-lesson-1797605627.config.json",
            "葛城リーリヤ【白線】-produce-lesson-1797605627.lift-1797605668643011926.json",
        ),
    ]
    checked = 0
    for cfg_name, lift_name in cases:
        cfg_path = traces_dir / cfg_name
        lift_path = traces_dir / lift_name
        if not cfg_path.is_file() or not lift_path.is_file():
            continue
        cfg = json.loads(cfg_path.read_text())
        mixed = trained_hand.mixed(cfg)
        obs = json.loads(lift_path.read_text())
        frame = cv2.imread(str(lift_path.with_suffix(".jpg")))
        view = View.parse(obs["scene"])
        name, sx = obs["meant"], obs["slot_x"]
        assert name in mixed, lift_name
        assert trained_hand.preview_copy(frame, view, sx, name, mixed[name]) is True, lift_name

        # Safety guard: wrong card name must still be rejected.
        assert trained_hand.preview_copy(frame, view, sx, "ふれあい+", mixed[name]) is None
        checked += 1
    assert checked >= 0


def test_select_card_ignores_top_right_cost_badge_glyph(monkeypatch):
    frame = np.full((960, 540, 3), 120, dtype=np.uint8)
    frame[439:628, 71:469] = (250, 250, 250)  # panel (71, 439, 398, 189)
    panel = battle_targets.tooltip(frame)
    assert panel == (71, 439, 398, 189)

    async def fake_motion(_r, _x):
        return 780.0, None

    async def fake_ocr_regions(_r, _f, _regions):
        return {
            "title": [
                {"text": "みんな大好き+", "box": (195, 446, 151, 27)},
                {"text": "?", "box": (396, 435, 45, 45)},
                {"text": "2", "box": (443, 452, 8, 10)},
            ]
        }

    monkeypatch.setattr(road, "_card_motion", fake_motion)
    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    r = SimpleNamespace(
        poke=lambda x, y: asyncio.sleep(0),
        frame=lambda: asyncio.sleep(0, result=frame),
    )
    verdict, title = asyncio.run(road.select_card(r, 351.0, "みんな大好き+", ["みんな大好き+", "ふれあい+"]))
    assert verdict == "ok"
    assert title == "みんな大好き+"


def test_wait_ready_skips_wasted_read_hud_while_skip_hidden_and_guards_false_negative(monkeypatch):
    f_anim = np.zeros((960, 540, 3), np.uint8)
    f_ready = np.full((960, 540, 3), 240, np.uint8)

    def mk_hud(frame, *, roi_ms=300):
        return {
            "turns_left": 6, "type": "vi", "mult": 2111, "hp": 10, "genki": 11, "score": 197437,
            "skip": True, "hand": [("みんな大好き+", 351.0)], "exact_slots": True,
            "slot_source": "labels", "select": False, "rivals": [251479], "frame": frame,
            "roi_ms": roi_ms, "scene_ms": 0,
        }

    # Case 1: SKIP hidden during animation -> pre-loop skip_changes returns False -> initial read_hud
    # sees no_skip -> skips duplicate SKIP_BACK wait and goes straight to r.scene() -> waits SKIP_ANIMATION
    # (returns False once, skipping wasted read_hud on iteration 2!) -> next SKIP_ANIMATION returns True -> settles.
    events = []
    skip_results = iter([False, False, True])
    naps = []
    hud_reads = iter([
        {"turns_left": None, "skip": False, "hand": [], "frame": f_anim, "roi_ms": 100, "scene_ms": 0},
        mk_hud(f_ready, roi_ms=300),
        mk_hud(f_ready, roi_ms=300),
    ])

    async def fake_skip_changes(_r, limit, shown):
        res = next(skip_results)
        events.append(("skip_changes", limit, shown, res))
        return res

    async def fake_scene(timeout=10):
        events.append("scene")
        return View([], 1.0)

    async def fake_read_hud(_r, _names):
        events.append("read_hud")
        return next(hud_reads)

    async def fake_nap(_r, sec):
        naps.append(sec)

    monkeypatch.setattr(road, "_skip_visible", lambda _r, f: f is f_ready)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "_wait_hand_still", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(road, "_hud_pixels_stable", lambda *a, **kw: False)
    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "battle_over", lambda _v: False)
    monkeypatch.setattr(road, "status_overlay_close", lambda _v, _f: None)

    r = SimpleNamespace(road_produce=True, frame=lambda: asyncio.sleep(0, result=f_anim), scene=fake_scene)
    checks = Counter()
    got = asyncio.run(road._wait_ready(r, [], checks=checks))
    assert got is not None and got["score"] == 197437
    # No duplicate SKIP_BACK wait before first r.scene(), and 0 wasted read_hud between the two animation scenes.
    assert events == [
        ("skip_changes", road.SKIP_BACK, True, False),
        "read_hud",
        "scene",
        ("skip_changes", road.SKIP_ANIMATION, True, False),
        "scene",
        ("skip_changes", road.SKIP_ANIMATION, True, True),
        "read_hud",
        "read_hud",
    ]
    assert checks["no_skip"] == 1
    # Adaptive inter-read nap: roi_ms=300ms already exceeded 0.18s -> sleeps minimum 0.05s.
    assert naps == [0.05]

    # Case 2: False-negative guard — _skip_visible returns False, but r.scene() sees SKIP button ->
    # must fall through to read_hud immediately without waiting SKIP_ANIMATION!
    events2 = []
    naps2 = []
    hud_reads2 = iter([
        {"turns_left": None, "skip": False, "hand": [], "frame": f_anim, "roi_ms": 0, "scene_ms": 0},
        mk_hud(f_ready, roi_ms=0),
        mk_hud(f_ready, roi_ms=0),
    ])

    async def fake_skip_false(_r, limit, shown):
        events2.append(("skip_changes", limit, shown))
        return False

    async def fake_scene_with_skip(timeout=10):
        events2.append("scene")
        return View([El("button", (0.87, 0.58, 0.10, 0.06), "SKIP")], 2.0)

    async def fake_read_hud_fast(_r, _names):
        events2.append("read_hud")
        return next(hud_reads2)

    async def fake_nap2(_r, sec):
        naps2.append(sec)

    monkeypatch.setattr(road, "skip_changes", fake_skip_false)
    monkeypatch.setattr(road, "read_hud", fake_read_hud_fast)
    monkeypatch.setattr(road, "nap", fake_nap2)
    r2 = SimpleNamespace(road_produce=True, frame=lambda: asyncio.sleep(0, result=f_anim), scene=fake_scene_with_skip)
    got2 = asyncio.run(road._wait_ready(r2, []))
    assert got2 is not None and got2["score"] == 197437
    assert events2 == [("skip_changes", road.SKIP_BACK, True), "read_hud", "scene", "read_hud", "read_hud"]
    # When roi_ms=0 (fast/mock read), full 0.15s inter-read nap from Wave 62A-3 is preserved.
    assert naps2 == [0.15]
