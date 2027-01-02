"""Unit tests for Wave 62A-3 battle latency speedups in `gk.agent.road`.

Covers:
1. `_wait_ready` pre-OCR hand-still wait (including when `_skip_local_trusted is False`) and
   unchanged-frame pixel corroboration (fast-path vs fail-closed fallback on pixel diff / missing `frame()`).
2. Turn-1 verified `battle_spec` fast battle setup (`_fast_schedule_from_spec`, `_spec_verified_items`,
   desktop `read_piles` six-notch first pass + `skip_items=True`, and fail-closed fallbacks on resume / HUD mismatch).
3. Battle post-tail frame-gate (`_wait_frame_stable`, `settled_lesson_result`, `settled_result`) waiting
   for 2 consecutive calm frames (`diff < 0.4`) before firing `r.scene()`, while handling mock runners without `frame()`.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from gk.agent import pile_scan, road
from gk.agent.scene import El, View


def _make_hud_frame(fill: int = 80, *, rois: dict[str, tuple[int, int, int, int]]) -> np.ndarray:
    frame = np.full((960, 540, 3), fill, np.uint8)
    for x, y, w, h in rois.values():
        frame[y + 4:y + h - 4, x + 4:x + max(6, w // 3)] = 240
    return frame


def _sample_rois() -> dict[str, tuple[int, int, int, int]]:
    return {
        "hand": (0, 818, 540, 42),
        "skip": (468, 584, 64, 50),
        "turn": (18, 42, 46, 49),
        "hp": (431, 156, 35, 27),
        "score": (443, 96, 88, 30),
    }


def _sample_hud(frame: np.ndarray, **overrides) -> dict:
    base = dict(
        turns_left=8,
        type="vo",
        mult=1200,
        hp=24,
        genki=0,
        score=0,
        skip=True,
        hand=[("無自覚チャーム+", 108.0), ("眠気", 270.0)],
        exact_slots=True,
        slot_source="labels",
        select=False,
        rivals=[0, 0, 0],
        frame=frame,
        roi_ms=0,
        scene_ms=0,
    )
    base.update(overrides)
    return base


# ─────────────────────────── 1. _wait_ready pre-OCR hand-still & pixel corroboration ───────────────────────────


def test_wait_ready_pre_ocr_hand_still_and_pixel_corroboration(monkeypatch):
    """`_wait_ready` runs `_wait_hand_still` before `read_hud` (even when `_skip_local_trusted=False`),
    corroborates in 1 `read_hud` when HUD+hand diff < 0.3, and falls back to 2nd `read_hud` when pixels move
    or `r.frame()` is unavailable."""
    rois = _sample_rois()
    f0 = _make_hud_frame(80, rois=rois)
    f_calm = f0.copy()
    # Tiny sub-0.3 diff (1 pixel in one corner changed by 10 -> mean diff << 0.3).
    f_calm[820, 2] = 90
    assert road._frame_roi_diff(f0, f_calm, rois["hand"]) < 0.3

    f_moved = f0.copy()
    hx, hy, hw, hh = rois["hand"]
    f_moved[hy + 4:hy + hh - 4, hx + 4:hx + hw // 3] = 80
    f_moved[hy + 4:hy + hh - 4, hx + hw // 2:hx + hw - 4] = 240
    assert road._frame_roi_diff(f0, f_moved, rois["hand"]) > 5.0

    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: True)
    monkeypatch.setattr(road, "_has_lifted_ui", lambda _f: False)
    monkeypatch.setattr(road, "nap", AsyncMock())

    # Case A: `_skip_local_trusted=False` STILL runs `_wait_hand_still` before `read_hud`,
    # and calm follow-up frame (< 0.3 diff) corroborates with only 1 `read_hud`.
    events: list[str] = []
    frames = iter([f0, f_calm])

    async def fake_frame():
        return next(frames, f_calm)

    async def fake_hand_still(r, **kw):
        events.append("hand_still")

    read_calls = 0

    async def fake_read_hud(r, names):
        nonlocal read_calls
        read_calls += 1
        events.append("read_hud")
        r._hud_rois = (id(f0), rois)
        return _sample_hud(f0)

    monkeypatch.setattr(road, "_wait_hand_still", fake_hand_still)
    monkeypatch.setattr(road, "read_hud", fake_read_hud)

    checks = Counter()
    r = SimpleNamespace(road_produce=True, frame=fake_frame, _skip_local_trusted=False)
    got = asyncio.run(road._wait_ready(r, [], checks=checks))
    assert events == ["hand_still", "read_hud"]
    assert read_calls == 1 and got["double_checked"] and checks["pixel_stable"] == 1

    # Case B: Follow-up frame moved in hand ROI -> MUST fall back to full 2nd `read_hud`.
    read_calls = 0
    frames_moved = iter([f0, f_moved, f0])
    r_moved = SimpleNamespace(road_produce=True, frame=lambda: asyncio.sleep(0, result=next(frames_moved, f0)))
    checks_moved = Counter()
    got_moved = asyncio.run(road._wait_ready(r_moved, [], checks=checks_moved))
    assert read_calls == 2 and got_moved["double_checked"] and checks_moved["pixel_stable"] == 0

    # Case C: Runner without `frame()` -> MUST fall back to full 2nd `read_hud`.
    read_calls = 0
    r_no_frame = SimpleNamespace(road_produce=True)
    checks_no_frame = Counter()
    got_no_frame = asyncio.run(road._wait_ready(r_no_frame, [], checks=checks_no_frame))
    assert read_calls == 2 and got_no_frame["double_checked"] and checks_no_frame["pixel_stable"] == 0


def test_hud_pixels_stable_strict_threshold_and_shared_diff(monkeypatch):
    """`_hud_pixels_stable` shares `_frame_roi_diff` and respects strict `threshold=0.3`."""
    rois = _sample_rois()
    base = _make_hud_frame(80, rois=rois)
    calm = base.copy()
    calm[820, 2] = 85  # diff << 0.3
    nudged = np.clip(base.astype(np.int16) + 1, 0, 255).astype(np.uint8)  # diff == 1.0 >= 0.3

    r = SimpleNamespace(_hud_rois=(id(base), rois))
    hud = _sample_hud(base)
    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: True)
    monkeypatch.setattr(road, "_has_lifted_ui", lambda _f: False)

    assert road._hud_pixels_stable(r, hud, calm, threshold=0.3) is True
    assert road._hud_pixels_stable(r, hud, nudged, threshold=0.3) is False


# ─────────────────────────── 2. Turn-1 verified battle_spec fast setup ───────────────────────────


def _verified_exam_spec(**overrides) -> dict:
    spec = {
        "kind": "midterm",
        "week": 10,
        "turns": 8,
        "rank_threshold": 3,
        "mults": {"vo": 12.0, "da": 8.5, "vi": 6.0},
        "turn_types": ["vo", "da", "vo", "vi", "da", "vi", "da", "vo"],
        "gimmicks": [{"turn": 3, "text": "スキルカード使用数追加+1", "priority": 0}],
        "items": [{"name": "初星ブレス", "text": "ターン開始時、元気+2"}],
        "alternate_exam": {"kind": "final", "turns": 12},
    }
    spec.update(overrides)
    return spec


def test_fast_schedule_from_spec_matches_and_fails_closed():
    """`_fast_schedule_from_spec` returns an exact schedule on verified Turn-1 HUD match and returns None
    on resume, nonzero score, HUD mismatch, missing fields, or ambiguous `alternate_exam`."""
    spec = _verified_exam_spec()
    hud = {"turns_left": 8, "type": "vo", "mult": 1200, "score": 0}

    sched = road._fast_schedule_from_spec(spec, hud, is_resumed=False)
    assert sched is not None
    assert sched["current"] == 1
    assert sched["pct"] == {"vo": 1200, "da": 850, "vi": 600}
    assert sched["later"] == {1: "da", 2: "vo", 3: "vi", 4: "da", 5: "vi", 6: "da", 7: "vo"}
    assert sched["events"] == {2: "スキルカード使用数追加+1"}
    assert sched["pass_rank"] == 3
    assert sched["source"] == "battle_spec"

    # ±1% rounding difference on HUD mult still matches.
    assert road._fast_schedule_from_spec(spec, {**hud, "mult": 1201}, is_resumed=False) is not None

    # Fail-closed cases:
    assert road._fast_schedule_from_spec(spec, hud, is_resumed=True) is None
    assert road._fast_schedule_from_spec(spec, {**hud, "score": 100}, is_resumed=False) is None
    assert road._fast_schedule_from_spec(spec, {**hud, "score": None}, is_resumed=False) is None
    assert road._fast_schedule_from_spec(spec, {**hud, "turns_left": 7}, is_resumed=False) is None
    assert road._fast_schedule_from_spec(spec, {**hud, "type": "da"}, is_resumed=False) is None
    assert road._fast_schedule_from_spec(spec, {**hud, "mult": 850}, is_resumed=False) is None
    assert road._fast_schedule_from_spec(_verified_exam_spec(turn_types=None), hud, is_resumed=False) is None
    assert road._fast_schedule_from_spec(_verified_exam_spec(turn_types=["vo"] * 7), hud, is_resumed=False) is None
    assert road._fast_schedule_from_spec(_verified_exam_spec(mults={"vo": 12.0}), hud, is_resumed=False) is None
    no_gimmicks = _verified_exam_spec()
    no_gimmicks.pop("gimmicks")
    assert road._fast_schedule_from_spec(no_gimmicks, hud, is_resumed=False) is None
    ambiguous = _verified_exam_spec(alternate_exam={"kind": "final", "turns": 8})
    assert road._fast_schedule_from_spec(ambiguous, hud, is_resumed=False) is None


def test_spec_verified_items_resolves_or_fails_closed():
    """`_spec_verified_items` is strictly opt-in (`items_verified=True`) and fails closed otherwise."""
    # Omitting `items_verified` (default None/False, like live produce partial `known_items`) -> fail closed.
    assert road._spec_verified_items(_verified_exam_spec()) is None
    assert road._spec_verified_items(_verified_exam_spec(items_verified=None)) is None
    assert road._spec_verified_items(_verified_exam_spec(items_verified=False)) is None
    assert road._spec_verified_items(_verified_exam_spec(items_verified=1)) is None

    # Explicit opt-in `items_verified=True` resolves complete items.
    spec = _verified_exam_spec(items_verified=True)
    resolved = road._spec_verified_items(spec)
    assert resolved == {"初星ブレス": "ターン開始時、元気+2"}

    # Even with `items_verified=True`, empty or unresolvable items fail closed (None).
    assert road._spec_verified_items(_verified_exam_spec(items_verified=True, items=[])) is None
    assert road._spec_verified_items(_verified_exam_spec(items_verified=True, items=["存在しない謎アイテム"])) is None


def test_read_piles_skip_items_and_desktop_single_pass(monkeypatch):
    """Desktop `read_piles` uses the settled six-notch cadence on Pass 1, skips the `Pアイテム` tab when `skip_items=True`
    and badge count matches `expected_item_count`, fails closed to scan `Pアイテム` when the on-screen
    `Pアイテム(N)` badge disagrees with `expected_item_count`, and scans `Pアイテム` when `skip_items=False`."""
    card_page = [
        {"text": "手札(1)", "box": (120, 120, 80, 20)},
        {"text": "意地+", "box": (120, 150, 80, 20)},
        {"text": "山札(0)", "box": (120, 180, 80, 20)},
        {"text": "捨札(0)", "box": (120, 210, 80, 20)},
        {"text": "除外(0)", "box": (120, 240, 80, 20)},
    ]
    list_view = View(
        [
            El("text", (0.1, 0.1, 0.3, 0.04), "所持スキルカード"),
            El("button", (0.1, 0.85, 0.3, 0.05), "スキルカード(1)"),
            El("button", (0.5, 0.85, 0.3, 0.05), "Pアイテム(1)"),
            El("button", (0.3, 0.92, 0.3, 0.05), "閉じる"),
        ],
        1.0,
    )
    closed_view = View([], 2.0)

    def run_case(*, skip_items: bool, expected_item_count: int | None = None):
        notches_seen: list[int] = []
        taps: list[str] = []
        will_skip = skip_items and expected_item_count == 1
        views = iter(
            [list_view, list_view, list_view, list_view, closed_view]
            if will_skip
            else [list_view, list_view, list_view, list_view, list_view, closed_view]
        )

        async def fake_scene(*args, **kwargs):
            return next(views, closed_view)

        async def fake_tap(btn, label=""):
            taps.append(f"{btn.text}:{label}")

        async def fake_read_popup(r, scrolls, at, notches=6, **kwargs):
            if not notches_seen:
                assert kwargs["scroll_wait"] == 0.45
                assert kwargs["stop_when"]([card_page])
            notches_seen.append(notches)
            return [card_page]

        monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (500, 900))
        monkeypatch.setattr(road, "_scroll_piles_top", AsyncMock())
        monkeypatch.setattr(road, "read_popup_texts", fake_read_popup)
        monkeypatch.setattr(road, "nap", AsyncMock())
        monkeypatch.setattr(road, "_is_adb", lambda _r: False)

        r = SimpleNamespace(
            frame=AsyncMock(return_value=np.zeros((960, 540, 3), np.uint8)),
            poke=AsyncMock(),
            tap=fake_tap,
            scene=fake_scene,
            road_produce=False,
        )
        piles = asyncio.run(
            road.read_piles(
                r,
                ["意地+"],
                ["初星ブレス"],
                skip_items=skip_items,
                expected_item_count=expected_item_count,
            )
        )
        return piles, notches_seen, taps

    piles_fast, notches_fast, taps_fast = run_case(skip_items=True, expected_item_count=1)
    assert notches_fast == [6]
    assert piles_fast["deck_read"]["complete"]
    assert len(piles_fast["deck_read"]["passes"]) == 1
    assert piles_fast["items_skipped"] is True
    assert not any("Pアイテム" in t for t in taps_fast)
    assert any("閉じる" in t for t in taps_fast)

    # Badge `Pアイテム(1)` mismatches expected_item_count=2 (or None) -> MUST fail closed and scan tab.
    piles_mismatch, _, taps_mismatch = run_case(skip_items=True, expected_item_count=2)
    assert "items_skipped" not in piles_mismatch
    assert any("Pアイテム" in t for t in taps_mismatch)

    piles_unbounded, _, taps_unbounded = run_case(skip_items=True, expected_item_count=None)
    assert "items_skipped" not in piles_unbounded
    assert any("Pアイテム" in t for t in taps_unbounded)

    piles_full, notches_full, taps_full = run_case(skip_items=False)
    assert notches_full[0] == 6
    assert notches_full.count(6) == 1
    assert "items_skipped" not in piles_full
    assert any("Pアイテム" in t for t in taps_full)


def test_play_battle_turn1_fast_setup_and_fail_closed_fallbacks(tmp_path, monkeypatch):
    """End-to-end `play_battle` setup skips `read_schedule` and passes `skip_items=True` to `read_piles`
    when Turn-1 HUD matches `battle_spec`, and falls back to full `read_schedule` + `Pアイテム` scan
    on `is_resumed=True` or Turn-1 HUD mismatch."""
    import json

    zukan_dir = tmp_path / "zukan"
    zukan_dir.mkdir(parents=True)
    (zukan_dir / "zukan.json").write_text(
        json.dumps({"kinds": {"item": [{"name": "初星ブレス", "text": "ターン開始時、元気+2"}]}}),
        encoding="utf-8",
    )
    (tmp_path / "logs").mkdir(parents=True)

    def run_setup(*, hud_overrides=None, spec_overrides=None, road_resumed=False):
        hud = _sample_hud(np.zeros((960, 540, 3), np.uint8), **(hud_overrides or {}))
        hud_seq = iter([hud, hud, None])  # opening, post-piles, then battle over on T1 loop
        piles_kwargs_seen: list[dict] = []
        sched_calls = 0

        async def fake_wait_ready(_r, _names, **kw):
            return next(hud_seq, None)

        async def fake_read_piles(_r, _cat, _items, **kw):
            piles_kwargs_seen.append(dict(kw))
            return {
                "手札": ["無自覚チャーム+", "眠気"],
                "山札": ["思考の基本"],
                "捨札": [],
                "除外": [],
                "counts": {"手札": 2, "山札": 1, "捨札": 0, "除外": 0},
                "items": {} if kw.get("skip_items") else {"初星ブレス": "ターン開始時、元気+2"},
                **({"items_skipped": True} if kw.get("skip_items") else {}),
                "deck_read": {"complete": True, "tab_count": 3, "observed_count": 3},
            }

        async def fake_read_schedule(_r, _turns_left):
            nonlocal sched_calls
            sched_calls += 1
            return {
                "current": 1,
                "pct": {"vo": 1200, "da": 850, "vi": 600},
                "later": {1: "da", 2: "vo", 3: "vi", 4: "da", 5: "vi", 6: "da", 7: "vo"},
                "events": {2: "スキルカード使用数追加+1"},
                "pass_rank": 3,
                "heading": "",
            }

        class _StopAfterSetup(Exception):
            pass

        monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
        monkeypatch.setattr(road, "read_piles", fake_read_piles)
        monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
        monkeypatch.setattr(road, "read_customs", AsyncMock(return_value={}))
        monkeypatch.setattr(road, "read_statuses", AsyncMock(side_effect=_StopAfterSetup()))
        monkeypatch.setattr(road, "nap", AsyncMock())

        r = SimpleNamespace(
            args={"idol": "葛城リーリヤ【Agitato】", "rank": "1"},
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path, logs=tmp_path / "logs")),
            step=AsyncMock(),
            road_resumed=road_resumed,
        )
        spec = _verified_exam_spec(**(spec_overrides or {}))
        with pytest.raises(_StopAfterSetup):
            asyncio.run(road.play_battle(r, budget=0.1, battle_spec=spec))
        return piles_kwargs_seen[0], sched_calls

    # 1. Fresh Turn-1 matching HUD with explicit `items_verified=True` -> skips `read_schedule` and `Pアイテム`.
    kw_fast, sched_fast = run_setup(spec_overrides={"items_verified": True})
    assert kw_fast.get("skip_items") is True
    assert kw_fast.get("expected_item_count") == 1
    assert sched_fast == 0

    # 2. Omitting `items_verified` (default None/False, like live produce partial `known_items`) ->
    # MUST NOT skip `Pアイテム` tab (fail-closed!), while Turn-1 schedule still fast-paths.
    kw_unverified, sched_unverified = run_setup()
    assert "skip_items" not in kw_unverified
    assert "expected_item_count" not in kw_unverified
    assert sched_unverified == 0

    # 3. Resumed battle -> MUST NOT skip `Pアイテム` or `read_schedule`.
    kw_resumed, sched_resumed = run_setup(spec_overrides={"items_verified": True}, road_resumed=True)
    assert "skip_items" not in kw_resumed
    assert sched_resumed == 1

    # 4. Turn-1 HUD type/mult mismatch -> MUST fall back to full `read_schedule`.
    kw_mismatch, sched_mismatch = run_setup(
        spec_overrides={"items_verified": True},
        hud_overrides={"type": "da", "mult": 850},
    )
    assert sched_mismatch == 1


# ─────────────────────────── 3. Battle post-tail frame-gate ───────────────────────────


def test_settled_lesson_result_frame_gates_before_scene_and_handles_no_frame(monkeypatch):
    """`settled_lesson_result` polls `r.frame()` until 2 consecutive calm frames (`diff < 0.4`) before
    firing `r.scene()`, and falls straight through on mock runners without `frame()`."""
    monkeypatch.setattr(road, "nap", AsyncMock())
    f_anim1 = np.full((120, 80, 3), 20, np.uint8)
    f_anim2 = np.full((120, 80, 3), 60, np.uint8)
    f_still = np.full((120, 80, 3), 100, np.uint8)
    events: list[str] = []
    frames = iter([f_anim1, f_anim2, f_still, f_still, f_still])
    result_view = View([El("text", (0.3, 0.3, 0.4, 0.1), "PERFECT")], 1.0)

    async def fake_frame():
        events.append("frame")
        return next(frames, f_still)

    async def fake_scene(*args, **kwargs):
        events.append("scene")
        return result_view

    r = SimpleNamespace(frame=fake_frame, scene=fake_scene)
    got = asyncio.run(road.settled_lesson_result(r, timeout=5.0))
    assert got is result_view
    # Must poll 5 frames (anim1 -> anim2 [reset] -> still [reset] -> still [1] -> still [2]) before 1st scene!
    assert events == ["frame", "frame", "frame", "frame", "frame", "scene"]

    # Mock runner without `frame()` falls straight through to `r.scene()`.
    r_no_frame = SimpleNamespace(scene=AsyncMock(return_value=result_view))
    got2 = asyncio.run(road.settled_lesson_result(r_no_frame, timeout=5.0))
    assert got2 is result_view and r_no_frame.scene.await_count == 1


def test_settled_result_frame_gates_and_keeps_double_read_ranking(monkeypatch):
    """`settled_result` waits for frame stability (`diff < 0.4` x2) before firing `r.scene()`, preserves the
    exact double-read `pt_rows` verification, and handles mock runners without `frame()`."""
    monkeypatch.setattr(road, "nap", AsyncMock())
    f_slide = np.full((120, 80, 3), 30, np.uint8)
    f_still = np.full((120, 80, 3), 90, np.uint8)

    def ranking_view(ts: float, pts: tuple[int, int, int]) -> View:
        return View(
            [
                El("button", (0.8, 0.5, 0.15, 0.05), "ログ"),
                El("text", (0.5, 0.3, 0.2, 0.04), f"{pts[0]}Pt"),
                El("text", (0.5, 0.4, 0.2, 0.04), f"{pts[1]}Pt"),
                El("text", (0.5, 0.5, 0.2, 0.04), f"{pts[2]}Pt"),
            ],
            ts,
        )

    v1 = ranking_view(1.0, (5000, 4000, 3000))
    v2 = ranking_view(2.0, (5000, 4000, 3000))
    events: list[str] = []
    frames = iter([f_slide, f_still, f_still, f_still])
    scenes = iter([v1, v2])

    async def fake_frame():
        events.append("frame")
        return next(frames, f_still)

    async def fake_scene(*args, **kwargs):
        events.append("scene")
        return next(scenes)

    r = SimpleNamespace(frame=fake_frame, scene=fake_scene, step=AsyncMock())
    got = asyncio.run(road.settled_result(r, timeout=10.0))
    assert got is v2
    assert events == ["frame", "frame", "frame", "frame", "scene", "scene"]

    # Mock runner without `frame()` still performs double-read verification cleanly.
    scenes2 = iter([v1, v2])
    r_no_frame = SimpleNamespace(scene=AsyncMock(side_effect=lambda *a, **kw: next(scenes2)), step=AsyncMock())
    got2 = asyncio.run(road.settled_result(r_no_frame, timeout=10.0))
    assert got2 is v2 and r_no_frame.scene.await_count == 2


# ─────────────────────────── 4. Wave 64A-4: cropped part= polling & status_check_due interval=8 ───────────────────────────


def test_skip_changes_and_wait_hand_still_use_cropped_frame_part_and_coarser_poll(monkeypatch, draw_skip_plate):
    """Wave 64A-4: `skip_changes` (0.12s poll) and `_wait_hand_still` (0.10s poll) request cropped
    `r.frame(part=...)` when supported, and fall back gracefully to full `r.frame()` on mock runners
    that do not accept `part=`."""
    assert road.SKIP_CHANGES_POLL_S == pytest.approx(0.12)
    assert road.HAND_STILL_POLL_S == pytest.approx(0.10)

    # Synthetic full frame with SKIP visible at (476, 592, 48, 40) and hidden version.
    f_hidden = np.full((960, 540, 3), 80, np.uint8)
    f_shown = f_hidden.copy()
    # Make white ~0.75 and dark ~0.10 in [592:612, 476:524] so `_skip_shown_patch` is True.
    patch = np.full((20, 48, 3), 240, np.uint8)
    patch[:, :5] = 40      # ~10.4% dark
    patch[:, 5:12] = 150   # ~14.6% mid -> ~75% white
    f_shown[592:612, 476:524] = patch
    assert road._skip_shown_patch(f_shown[592:632, 476:524]) is True
    assert road._skip_shown_patch(f_hidden[592:632, 476:524]) is False

    now = [100.0]
    naps: list[float] = []

    async def fake_nap(_r, s: float) -> None:
        naps.append(s)
        now[0] += s

    monkeypatch.setattr(road.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(road, "nap", fake_nap)

    # Case A: `skip_changes` with `part=`-capable runner passes cropped `part=(476, 592, 48, 40)` and polls at 0.12s.
    parts_seen: list[tuple[int, int, int, int] | None] = []
    seq_a = iter([f_hidden, f_hidden, f_shown])

    async def part_frame(*, part=None):
        parts_seen.append(part)
        f = next(seq_a, f_shown)
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    r_part = SimpleNamespace(road_produce=False, frame=part_frame)
    assert asyncio.run(road.skip_changes(r_part, 1.0, shown=True)) is True
    assert parts_seen == [(476, 592, 48, 40)] * 3
    assert naps == pytest.approx([0.12, 0.12])

    # Case B: `skip_changes` on produce mode with cached skip region polls cropped `part=region`, then verifies once with full frame.
    naps.clear()
    parts_prod: list[tuple[int, int, int, int] | None] = []
    f_prod_off = f_hidden.copy()
    f_prod_on = f_prod_off.copy()
    cached_region = draw_skip_plate(f_prod_on)
    seq_prod = iter([f_prod_off, f_prod_on, f_prod_on])

    async def prod_frame(*, part=None):
        parts_prod.append(part)
        f = next(seq_prod, f_prod_on)
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    r_prod = SimpleNamespace(road_produce=True, _skip_region_cache=cached_region, frame=prod_frame)
    assert asyncio.run(road.skip_changes(r_prod, 1.0, shown=True)) is True
    assert parts_prod == [cached_region, cached_region, None]
    assert naps == pytest.approx([0.12])

    # Case C: Mock runner whose `frame()` does NOT accept `part=` falls back cleanly in both `skip_changes` and `_wait_hand_still`.
    naps.clear()
    seq_legacy = iter([f_hidden, f_shown])

    async def legacy_frame():
        return next(seq_legacy, f_shown)

    r_legacy = SimpleNamespace(road_produce=False, frame=legacy_frame)
    assert asyncio.run(road.skip_changes(r_legacy, 1.0, shown=True)) is True
    assert naps == pytest.approx([0.12])

    # Case D: `_wait_hand_still` uses cropped `part=hand_region`, 0.10s poll, and waits out moving hand before settling.
    naps.clear()
    hand_region = road.battle_targets.hand_and_skip(f_prod_on)["hand"]
    f_h0 = np.full((960, 540, 3), 60, np.uint8)
    f_h1 = np.full((960, 540, 3), 200, np.uint8)  # moved (diff = 140 > 1.5)
    f_h2 = f_h1.copy()                             # calm (diff = 0 <= 1.5)
    hand_parts: list[tuple[int, int, int, int] | None] = []
    hand_seq = iter([f_h1, f_h2, f_h2])

    async def hand_part_frame(*, part=None):
        hand_parts.append(part)
        f = next(hand_seq, f_h2)
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    r_hand = SimpleNamespace(frame=hand_part_frame)
    asyncio.run(road._wait_hand_still(r_hand, initial=f_h0))
    assert hand_parts == [hand_region, hand_region]
    assert naps == pytest.approx([0.10, 0.10])

    # Case E: `_wait_hand_still` fallback for mock runner without `part=`.
    naps.clear()
    hand_seq_legacy = iter([f_h0, f_h0])
    r_hand_legacy = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=next(hand_seq_legacy, f_h0)))
    asyncio.run(road._wait_hand_still(r_hand_legacy, initial=f_h0))
    assert naps == pytest.approx([0.10])


def test_status_check_due_periodic_interval_8():
    """Wave 64A-4: verified non-partial periodic `status_check_due` fires at interval=8 while preserving
    immediate reads on event turns, drift turns, misplays, and interval=4 on partial/unverified turns."""
    from gk.exam import sim

    s = sim.State.__new__(sim.State)
    s.stamina, s.genki, s.score = 30, 10, 5000
    hud = {"hp": 30, "genki": 10, "score": 5020}

    assert road.status_check_due(s, hud, 7, set(), 1, None) == ""
    assert road.status_check_due(s, hud, 8, set(), 1, None) == ""
    assert road.status_check_due(s, hud, 9, set(), 1, None) == "periodic check"
    # Partial or unverified scalars remain at interval=4.
    assert road.status_check_due(s, hud, 5, set(), 1, None, partial=True) == "periodic check"
    assert road.status_check_due(s, {**hud, "score": None}, 5, set(), 1, None) == "periodic check"
    # Drift and event turns still fire immediately.
    assert road.status_check_due(s, {**hud, "hp": 25}, 2, set(), 1, None).startswith("体力")
    assert road.status_check_due(s, hud, 3, {3}, 1, None) == "stage event"


# ─────────────────────────── 5. Wave 66A-1: Battle active-time speedups ───────────────────────────


def test_read_hud_tries_hand_slots_before_full_scene_and_falls_back(monkeypatch):
    """Wave 66A-1 Item 1: when `isolated_labels` fails, `read_hud` tries `_read_hand_slots` first
    (skipping full-frame `r.service.reader` on hit), and falls back to `r.service.reader` when empty."""
    from gk.agent import battle_targets

    frame = np.full((960, 540, 3), 80, np.uint8)
    regions = {
        "hand": (0, 818, 540, 42),
        "skip": (468, 584, 64, 50),
        "score": (169, 93, 94, 31),
        "mult": (70, 40, 80, 40),
    }
    digit_regions = {"turn": (22, 42, 46, 50, 3), "hp": (430, 158, 36, 27, 3), "genki": (480, 130, 30, 24, 3)}
    monkeypatch.setattr(battle_targets, "exam_regions", lambda _f: (dict(regions), dict(digit_regions)))
    monkeypatch.setattr(road, "shield_digits", lambda _f, _b: None)
    monkeypatch.setattr(road, "card_bands", lambda _f, _y0, _y1: [120.0, 270.0])

    async def fake_ocr_regions(_r, _f, regs):
        out = {k: [] for k in regs}
        if "hand" in regs:
            # Merged single box so `isolated_labels` returns [].
            out["hand"] = [{"text": "無自覚チャーム+眠気", "box": (40, 822, 460, 30)}]
            out["skip"] = [{"text": "SKIP", "box": (472, 590, 50, 30)}]
            out["turn"] = [{"text": "6", "box": (26, 48, 30, 30)}]
            out["hp"] = [{"text": "30", "box": (432, 160, 30, 20)}]
            out["score"] = [{"text": "1200", "box": (172, 96, 60, 24)}]
            out["mult"] = [{"text": "ビジュアル1200%", "box": (72, 44, 70, 30)}]
        return out

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)

    order: list[str] = []

    def fake_reader(_f):
        order.append("full_scene")
        return {"elements": []}

    # Case A: `_read_hand_slots` succeeds -> full-frame `r.service.reader` MUST NOT be called.
    async def fake_slots_hit(_r, _f, _box, _names):
        order.append("hand_slots")
        return [], [("無自覚チャーム+", 120.0), ("眠気", 270.0)]

    monkeypatch.setattr(road, "_read_hand_slots", fake_slots_hit)
    r = SimpleNamespace(
        road_produce=True,
        frame=AsyncMock(return_value=frame),
        service=SimpleNamespace(reader=fake_reader),
    )
    hud_hit = asyncio.run(road.read_hud(r, ["無自覚チャーム+", "眠気"]))
    assert order == ["hand_slots"]
    assert hud_hit["exact_slots"] is True
    assert hud_hit["slot_source"] == "slots"
    assert hud_hit["scene_ms"] == 0

    # Case B: `_read_hand_slots` returns empty -> MUST fall back to full-frame `r.service.reader`.
    order.clear()

    async def fake_slots_miss(_r, _f, _box, _names):
        order.append("hand_slots")
        return [], []

    monkeypatch.setattr(road, "_read_hand_slots", fake_slots_miss)
    hud_miss = asyncio.run(road.read_hud(r, ["無自覚チャーム+", "眠気"]))
    assert order == ["hand_slots", "full_scene"]
    assert hud_miss["exact_slots"] is False
    assert hud_miss["slot_source"] == "strips"


def test_hud_pixels_stable_ignores_non_core_rois_and_logs_reject_reason(monkeypatch):
    """Wave 66A-1 Item 2: `_hud_pixels_stable` ignores animated non-core ROIs (`rival0`, `mult`,
    `leading`, `genki_alt`), allows exact-slot exam pixel-confirm with missing rival scores, rejects
    moving `hand`/`score`/`hp`/`turn` ROIs, and logs the rejecting ROI/reason in `checks`."""
    from gk.agent import exam_observation

    core_rois = _sample_rois()
    all_rois = {
        **core_rois,
        "rival0": (200, 30, 50, 40),
        "mult": (70, 40, 80, 40),
        "leading": (160, 96, 20, 30),
        "genki_alt": (480, 130, 30, 24),
    }
    f0 = _make_hud_frame(80, rois=all_rois)
    f_bg_moved = f0.copy()
    # Huge 3D background motion in every non-core ROI + semi-transparent SKIP corner.
    for k in ("rival0", "mult", "leading", "genki_alt", "skip"):
        x, y, w, h = all_rois[k]
        f_bg_moved[y:y + h, x:x + w] = 250

    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: True)
    monkeypatch.setattr(road, "_has_lifted_ui", lambda _f: False)
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "_wait_hand_still", AsyncMock())

    # Exact-slot exam HUD with missing rival score (`None`) is pixel-confirmable, while `repeated_exam`
    # still requires full rival parity for post-status corroboration.
    hud_no_rivals = _sample_hud(f0, rivals=[5000, None, 2000], genki=None)
    assert exam_observation.exam_pixel_confirmable(hud_no_rivals) is True
    assert exam_observation.exam_pixel_confirmable(_sample_hud(f0, exact_slots=False, slot_source="strips")) is False
    assert exam_observation.repeated_exam(hud_no_rivals, hud_no_rivals) is False

    r_ok = SimpleNamespace(road_produce=True, _hud_rois=(id(f0), all_rois))
    rej: list[str] = []
    assert road._hud_pixels_stable(r_ok, hud_no_rivals, f_bg_moved, reason=rej) is True
    assert rej == []

    # Moving score ROI MUST reject with `roi_score_moved` and log `pixel_rej_roi_score_moved` in `_wait_ready`.
    f_score_moved = f0.copy()
    sx, sy, sw, sh = core_rois["score"]
    f_score_moved[sy:sy + sh, sx:sx + sw] = 10
    rej_score: list[str] = []
    assert road._hud_pixels_stable(r_ok, hud_no_rivals, f_score_moved, reason=rej_score) is False
    assert rej_score == ["roi_score_moved"]

    frames = iter([f0, f_score_moved, f0])
    read_calls = 0

    async def fake_read_hud(r, _names):
        nonlocal read_calls
        read_calls += 1
        r._hud_rois = (id(f0), all_rois)
        return hud_no_rivals

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    checks = Counter()
    r_wait = SimpleNamespace(road_produce=True, frame=lambda: asyncio.sleep(0, result=next(frames, f0)))
    got = asyncio.run(road._wait_ready(r_wait, [], checks=checks))
    assert read_calls == 2 and got is not None
    assert checks["pixel_rej_roi_score_moved"] == 1
    assert checks["pixel_stable"] == 0


def test_read_piles_early_stop_gap_retry_and_local_close(monkeypatch):
    """Wave 66A-1 Item 3: `read_popup_texts` stops early on exact zone counts (`stop_when`),
    `read_piles` retries at `notches=6` on a scroll gap without exact counts, and closes locally
    via `_skip_visible` + `not find_round_x` without redundant `r.scene()` calls."""
    # 1. `read_popup_texts` early-stop via `stop_when` stops on page 1 without scrolling to repeat footer.
    page1 = [
        {"text": "手札(1)", "box": (120, 190, 80, 20)},
        {"text": "意地+", "box": (120, 220, 80, 20)},
        {"text": "山札(0)", "box": (120, 250, 80, 20)},
        {"text": "捨札(0)", "box": (120, 280, 80, 20)},
        {"text": "除外(0)", "box": (120, 310, 80, 20)},
    ]
    wheels: list[int] = []
    reader_calls = 0

    def fake_reader(_f):
        nonlocal reader_calls
        reader_calls += 1
        return {
            "elements": [
                {"text": e["text"], "box": (e["box"][0] / road.W, e["box"][1] / road.H,
                                            e["box"][2] / road.W, e["box"][3] / road.H)}
                for e in page1
            ]
        }

    async def fake_wheel(_x, _y, n):
        wheels.append(n)

    monkeypatch.setattr(road, "_wait_scroll_frame", AsyncMock(return_value=np.zeros((960, 540, 3), np.uint8)))
    monkeypatch.setattr(road, "_is_adb", lambda _r: False)
    r_pop = SimpleNamespace(
        frame=AsyncMock(return_value=np.zeros((960, 540, 3), np.uint8)),
        wheel=fake_wheel,
        service=SimpleNamespace(reader=fake_reader),
    )
    pages = asyncio.run(road.read_popup_texts(r_pop, 10, page1[0]["box"][:2], to_end=True,
                                              stop_when=lambda ps: len(ps) >= 1))
    assert len(pages) == 1 and reader_calls == 1

    # 2. Scroll gap on Pass 1 without exact counts MUST fail closed and retry at `notches=6`,
    #    and local close check (`_skip_visible=True`, `find_round_x=None`) avoids post-tap `r.scene()`.
    gap_p1 = [
        {"text": "手札(1)", "box": (120, 200, 80, 20)},
        {"text": "意地+", "box": (120, 240, 80, 20)},
    ]
    gap_p2 = [
        {"text": "山札(1)", "box": (120, 200, 80, 20)},
        {"text": "捨札(0)", "box": (120, 240, 80, 20)},
        {"text": "除外(0)", "box": (120, 280, 80, 20)},
    ]
    clean_p = [
        {"text": "手札(1)", "box": (120, 190, 80, 20)},
        {"text": "意地+", "box": (120, 220, 80, 20)},
        {"text": "山札(1)", "box": (120, 250, 80, 20)},
        {"text": "眠気", "box": (120, 280, 80, 20)},
        {"text": "捨札(0)", "box": (120, 310, 80, 20)},
        {"text": "除外(0)", "box": (120, 340, 80, 20)},
    ]
    assert road._pages_have_scroll_gap([gap_p1, gap_p2]) is True
    assert road._pages_have_scroll_gap([clean_p, clean_p]) is False

    list_view = View(
        [
            El("text", (0.1, 0.1, 0.3, 0.04), "所持スキルカード"),
            El("button", (0.1, 0.85, 0.3, 0.05), "スキルカード(2)"),
            El("button", (0.5, 0.85, 0.3, 0.05), "Pアイテム(1)"),
            El("button", (0.3, 0.92, 0.3, 0.05), "閉じる"),
        ],
        1.0,
    )
    notches_seen: list[int] = []
    scene_calls = 0

    async def fake_scene(*_a, **_kw):
        nonlocal scene_calls
        scene_calls += 1
        return list_view

    async def fake_read_popup(_r, _scrolls, _at, notches=6, **_kw):
        notches_seen.append(notches)
        return [gap_p1, gap_p2] if len(notches_seen) == 1 else [clean_p]

    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (500, 900))
    monkeypatch.setattr(road, "_scroll_piles_top", AsyncMock())
    monkeypatch.setattr(road, "read_popup_texts", fake_read_popup)
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: True)
    monkeypatch.setattr(road, "find_round_x", lambda _f: None)

    r_gap = SimpleNamespace(
        frame=AsyncMock(return_value=np.zeros((960, 540, 3), np.uint8)),
        poke=AsyncMock(),
        tap=AsyncMock(),
        scene=fake_scene,
        step=AsyncMock(),
        road_produce=False,
    )
    piles = asyncio.run(road.read_piles(r_gap, ["意地+", "眠気"], [], skip_items=True, expected_item_count=1))
    assert notches_seen == [6, 6]
    assert piles["deck_read"]["passes"][0]["scroll_gap"] is True
    assert piles["deck_read"]["complete"] is True
    # Entry scenes only (3 calls for open/tab/top), ZERO extra `r.scene()` calls during close!
    assert scene_calls == 3
    assert any(call.args[1] == "close 所持スキルカード" for call in r_gap.tap.await_args_list)


def test_wait_ready_expect_end_fast_path_and_unexpected_extra_turn(monkeypatch):
    """Wave 66A-1 Item 4: `_play_expects_battle_end` gates final-turn fast-path, `_wait_ready(...,
    expect_end=True)` checks `battle_over(v)` directly without `read_hud`, and safely falls back to
    `read_hud` when an unexpected extra turn brings SKIP back."""
    pre = SimpleNamespace(plays_left=1, max_turns=8)
    post_end = SimpleNamespace(turn_over=True, plays_left=0, max_turns=8)
    post_extra_play = SimpleNamespace(turn_over=False, plays_left=1, max_turns=8)
    post_added_turn = SimpleNamespace(turn_over=True, plays_left=0, max_turns=9)

    assert road._play_expects_battle_end(pre, post_end, 1, 8) is True
    assert road._play_expects_battle_end(pre, post_end, 2, 8) is False
    assert road._play_expects_battle_end(pre, post_extra_play, 1, 8) is False
    assert road._play_expects_battle_end(pre, post_added_turn, 1, 8) is False
    assert road._play_expects_battle_end(pre, post_end, 1, 8, has_partial=True) is False

    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "_wait_hand_still", AsyncMock())
    f = np.zeros((960, 540, 3), np.uint8)

    # Case A: Battle ends -> 0 `read_hud` calls, returns `None` directly from `battle_over(v)`.
    read_calls = 0

    async def fail_if_called(*_a, **_kw):
        nonlocal read_calls
        read_calls += 1
        return _sample_hud(f)

    monkeypatch.setattr(road, "read_hud", fail_if_called)
    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: False)
    monkeypatch.setattr(road, "skip_changes", AsyncMock(return_value=False))
    over_view = View([El("text", (0.3, 0.3, 0.4, 0.1), "最終試験終了")], 1.0)
    monkeypatch.setattr(road, "battle_over", lambda v: v is over_view)

    checks_end = Counter()
    r_end = SimpleNamespace(road_produce=True, frame=AsyncMock(return_value=f),
                            scene=AsyncMock(return_value=over_view))
    assert asyncio.run(road._wait_ready(r_end, [], checks=checks_end, expect_end=True)) is None
    assert read_calls == 0
    assert checks_end["expect_end_scene"] == 1

    # Case B: Unexpected extra turn -> `battle_skip_button(v)` appears, flips `expect_end=False`,
    # and completes normal `read_hud` settle cleanly.
    skip_view = View([El("button", (0.85, 0.6, 0.12, 0.05), "SKIP")], 2.0)
    hud_extra = _sample_hud(f, turns_left=1)
    monkeypatch.setattr(road, "battle_over", lambda _v: False)
    monkeypatch.setattr(road, "battle_skip_button", lambda v: v.find("SKIP"))
    monkeypatch.setattr(road, "_hud_pixels_stable", lambda *_a, **_kw: True)
    skip_states = iter([False, True, True])
    monkeypatch.setattr(road, "_skip_visible", lambda _r, _f: next(skip_states, True))

    async def ok_read_hud(*_a, **_kw):
        nonlocal read_calls
        read_calls += 1
        return hud_extra

    monkeypatch.setattr(road, "read_hud", ok_read_hud)
    r_extra = SimpleNamespace(road_produce=True, frame=AsyncMock(return_value=f),
                              scene=AsyncMock(return_value=skip_view))
    got = asyncio.run(road._wait_ready(r_extra, [], expect_end=True))
    assert got is not None and got["turns_left"] == 1 and read_calls == 1


def test_read_statuses_notches_12_overlap_retry_and_targeted_corroborate(monkeypatch):
    """Wave 66A-1 Item 5 + Wave 78L-2: `corroborate_statuses` skips `ocr_regions` when no status has
    a 2+ digit duration, and `_read_statuses` starts at `notches=6` on desktop (matching Wave 75B's
    `read_piles` fix) with anchor-derived `crop_region` and `notches=6` retry on scroll gap."""
    frame = np.zeros((960, 540, 3), np.uint8)
    ocr_mock = AsyncMock(return_value={str(i): [{"text": "12ターン", "box": (10, 10, 20, 10)}] for i in range(8)})
    monkeypatch.setattr(road, "ocr_regions", ocr_mock)
    monkeypatch.setattr(road.battle_targets, "dial", lambda _f: (20, 40, 48))

    # 1-digit durations -> MUST skip 8-crop `ocr_regions` completely.
    found_short = {"好調": {"n": 3, "line": "3ターン"}, "集中": {"n": 5, "line": "5"}}
    asyncio.run(road.corroborate_statuses(SimpleNamespace(), frame, found_short))
    assert ocr_mock.await_count == 0

    # 2-digit duration -> MUST run `ocr_regions` and corroborate when unique.
    ocr_mock.return_value = {"0": [{"text": "12ターン", "box": (10, 10, 20, 10)}], **{str(i): [] for i in range(1, 8)}}
    found_long = {"好調": {"n": 12, "line": "12ターン"}}
    asyncio.run(road.corroborate_statuses(SimpleNamespace(), frame, found_long))
    assert ocr_mock.await_count == 1
    assert found_long["好調"].get("corroborated") is True

    # `_read_statuses`: desktop starts at `notches=6` with anchor-derived `crop_region`, and still
    # retries at `notches=6` when a scroll gap occurs.
    notches_seen: list[int] = []
    crops_seen: list[tuple[int, int, int, int] | None] = []
    gap_pages = [
        [{"text": "好調", "box": (100, 220, 60, 20)}, {"text": "3ターン", "box": (100, 250, 60, 20)}],
        [{"text": "集中", "box": (100, 220, 60, 20)}, {"text": "4", "box": (100, 250, 60, 20)}],
    ]
    clean_pages = [
        [{"text": "好調", "box": (100, 220, 60, 20)}, {"text": "3ターン", "box": (100, 250, 60, 20)},
         {"text": "集中", "box": (100, 300, 60, 20)}, {"text": "4", "box": (100, 330, 60, 20)}],
    ]

    async def fake_read_popup(_r, _scrolls, _at, notches=6, **kw):
        notches_seen.append(notches)
        crops_seen.append(kw.get("crop_region"))
        return gap_pages if len(notches_seen) == 1 else clean_pages

    monkeypatch.setattr(road.battle_targets, "status", lambda _f: (40, 200))
    monkeypatch.setattr(road, "_wait_round_x", AsyncMock(return_value=(270, 880)))
    monkeypatch.setattr(road, "read_popup_texts", fake_read_popup)
    monkeypatch.setattr(road, "close_popup", AsyncMock())
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "_is_adb", lambda _r: False)

    r_st = SimpleNamespace(frame=AsyncMock(return_value=frame), poke=AsyncMock(), wheel=AsyncMock(), step=AsyncMock())
    got = asyncio.run(road._read_statuses(r_st))
    assert notches_seen == [6, 6]
    assert crops_seen == [road._status_popup_crop(frame, (270, 880))] * 2
    assert got is not None and "好調" in got and "集中" in got
