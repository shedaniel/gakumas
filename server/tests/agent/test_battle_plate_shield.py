"""Offline Produce battle pixel and OCR checks with no saved frames or service."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from gk.agent import battle_targets, road


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GK_DATA", str(tmp_path))


@pytest.mark.parametrize("width,dx,dy", [(540, 0, 0), (540, -30, 14), (1080, 0, 0)])
@pytest.mark.parametrize("stage", [20, 245])
def test_plate_tracks_bag_and_excludes_stage(monkeypatch, draw_skip_plate, width, dx, dy, stage):
    frame = np.full((2 * width, width, 3), stage, np.uint8)
    visible = frame.copy()
    draw_skip_plate(visible, dx, dy)
    run = SimpleNamespace(road_produce=True)
    assert not road._skip_visible(run, frame)
    x, y, w, h = ocr = battle_targets.hand_and_skip(frame)["skip"]
    left, right = x + round(.06 * w), x + round(.88 * w)
    height = round(.58 * h)
    assert run._skip_region_cache == (left, y, right - left, height)
    assert road._skip_visible(run, visible)
    assert battle_targets.hand_and_skip(visible)["skip"] == ocr
    monkeypatch.setattr(battle_targets, "inventory_button", lambda _: None)
    assert not road._skip_visible(run, visible)
    assert run._skip_region_cache is None


def crops(raw, masked):
    return {key: [] if value is None else [{"text": str(value)}]
            for key, value in (("genki", raw), ("genki_inv", masked))}


@pytest.mark.parametrize("raw,masked,count", [(15, 5, 2), (15, 14, None), (15, None, 1), (5, 5, 2)])
def test_shield_rejects_conflicts(raw, masked, count):
    assert road.shield_value(crops(raw, masked), count) is None
    assert road._shield_fields(crops(raw, masked), count)["genki_conflict"]


@pytest.mark.parametrize("short", [1, 5])
@pytest.mark.parametrize("raw,masked,count,resolved", [
    (15, 15, 2, 15), (15, 5, None, None), (15, None, 2, None),
    (5, 5, 2, None), (5, 5, 1, 5), (7, 7, None, 7),
])
def test_recheck_shield_before_status_and_sync(monkeypatch, short, raw, masked, count, resolved):
    frame = np.zeros((80, 100, 3), np.uint8)
    run = SimpleNamespace(frame=AsyncMock(return_value=frame))
    box = (10, 12, 28, 22)
    monkeypatch.setattr(road, "_hud_roi_boxes", lambda r, h, f: {"genki": box} if f is frame else {})
    monkeypatch.setattr(road, "shield_digits", lambda f, b: count)
    ocr = AsyncMock(return_value=crops(raw, masked))
    monkeypatch.setattr(road, "ocr_regions", ocr)
    state = SimpleNamespace(genki=15, stamina=30, max_stamina=30, score=100)
    hud = dict(hp=30, score=100, genki=short, frame=frame.copy())
    checked = asyncio.run(road._verify_shield(run, hud, state.genki))
    run.frame.assert_awaited_once()
    ocr.assert_awaited_once_with(run, frame, {"genki": (*box, 5), "genki_inv": (*box, 5, 2)})
    assert checked["genki"] == resolved
    reason = road.status_check_due(state, checked, 2, set(), 1, None)
    assert reason.startswith("元気") == (resolved != 15)
    popup = AsyncMock(return_value={})
    monkeypatch.setattr(road, "read_statuses", popup)
    opened, _ = asyncio.run(road._same_turn_status(run, checked, state.genki))
    assert opened == (resolved != 15)
    assert popup.await_count == int(opened)
    mirror = SimpleNamespace(s=state)
    road.Mirror.sync_status(mirror, None, None, short)
    assert state.genki == 15
    road.Mirror.sync_status(mirror, None, None, resolved, genki_verified=checked["genki_verified"])
    assert state.genki == (15 if resolved is None else resolved)


def test_no_shield_anchor_forces_status_without_accepting_mirror():
    run = SimpleNamespace(frame=AsyncMock(return_value=np.zeros((40, 40, 3), np.uint8)))
    hud = road._shield_fields(crops(1, 15), 2)
    checked = asyncio.run(road._verify_shield(run, hud, 15))
    assert checked["genki"] is None
    assert road.status_check_due(SimpleNamespace(genki=15), checked, 2, set(), 1, None).startswith("元気")


def test_unrelated_mismatch_keeps_status_check():
    hud = dict(hp=None, genki=9)
    checked = asyncio.run(road._verify_shield(SimpleNamespace(), hud, 15))
    assert checked is hud
    assert road.status_check_due(SimpleNamespace(genki=15), checked, 2, set(), 1, None).startswith("元気")
