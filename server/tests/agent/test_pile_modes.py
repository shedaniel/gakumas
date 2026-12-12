"""Exact layout icons override ambiguous OCR. Confirmation needs a new read."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import pile_scan, road, shop_resume
from gk.agent.actions import Failed
from gk.agent.scene import El, View
from gk.agent.vision import Element, Frame, find_view_toggle


def panel(mode=None, ts=1):
    els = [El("text", (.03, .03, .4, .04), "所持スキルカード"),
           El("button", (.04, .79, .49, .06), "スキルカード(16)"),
           El("button", (.53, .79, .43, .06), "Pアイテム")]
    if mode:
        els.append(El("icon", (.846, .736, .114, .034), mode))
    return View(els, ts)


def test_single_current_mode_has_priority_over_ocr():
    grid, listing = panel("view-grid"), panel("view-list", 2)
    f = np.zeros((960, 540, 3), np.uint8)
    assert road._in_piles_grid_mode(grid)
    cx, cy = grid.all("icon")[0].centre
    assert pile_scan.grid_toggle(f, grid) == (round(cx*540), round(cy*960))
    listing.elements.extend([El("button", (.846, .736, .11, .034), "品"),
                             El("text", (.16, .17, .55, .03), "スキルカードが選択されていません")])
    assert not road._in_piles_grid_mode(listing)
    assert not pile_scan.grid_toggle(f, listing)
    assert road._confirmed_pile_list(listing, 1, 16)


@pytest.mark.parametrize("mode", ["view-gridx", "view-lis", "VIEW-GRID", "view_list", "view-list "])
def test_only_exact_icons_are_mode_signals(mode):
    v = panel(mode)
    assert pile_scan.view_icon(v) is None
    assert not road._confirmed_pile_list(v, 0, 16)


def test_mismatched_or_stale_or_blocked_read_cannot_authorize_input():
    v = panel("view-list")
    assert not road._confirmed_pile_list(v, v.ts, 16)
    assert not road._confirmed_pile_list(v, 0, 17)
    assert not road._confirmed_pile_list(panel(), 0, 16)
    v.elements.append(panel("view-grid").all("icon")[0])
    with pytest.raises(Failed):
        road._in_piles_grid_mode(v)
    f = np.zeros((960, 540, 3), np.uint8)
    grid = panel("view-grid")
    grid.elements[-1].box = (.01, .01, .1, .03)
    assert not pile_scan.grid_toggle(f, grid)
    grid.elements[-1].state = "dim"
    with pytest.raises(Failed):
        pile_scan.grid_toggle(f, grid)


@pytest.mark.parametrize("key, expected", [
    ("w7_grid", "view-grid"), ("w7inventorynew", "view-grid"),
    ("w10stop", "view-grid"), ("w7list", "view-list"),
])
def test_saved_toggle_with_and_without_ocr(key, expected):
    path = Path(__file__).resolve().parents[3] / f"data/produce/reviews/20261212-reopen-{key}.json"
    if not path.is_file() or not path.with_suffix(".jpg").is_file():
        pytest.skip("need saved inventory and corresponding scene")
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    h, w = frame.shape[:2]
    v = shop_resume.scene(path)
    tabs = [Element(e.kind, tuple(round(a*k) for a, k in zip(e.box, (w, h, w, h))), e.text) for e in v.elements]
    detected = find_view_toggle(Frame(frame), tabs)
    assert detected and detected.text == expected
    v.elements.append(El("icon", tuple(a/k for a, k in zip(detected.box, (w, h, w, h))), detected.text))
    assert road._in_piles_grid_mode(v) == (expected == "view-grid")
    assert bool(pile_scan.grid_toggle(frame, v)) == (expected == "view-grid")
    assert road._confirmed_pile_list(v, v.ts-1, pile_scan.tab_count(v)) == (expected == "view-list")


@pytest.mark.parametrize("initial", ["view-grid", "view-list"])
def test_controller_toggles_at_most_once_and_waits_for_list(monkeypatch, initial):
    frame = np.zeros((960, 540, 3), np.uint8)
    first = panel(initial, 1)
    current = panel(initial, 3)
    calls, pokes = [], []
    monkeypatch.setattr(pile_scan, "inventory_button", lambda f: (50, 50))
    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))
    monkeypatch.setattr(road, "_scroll_piles_top", lambda *args: asyncio.sleep(0))

    async def scene(want=lambda _: True, what="", timeout=10):
        calls.append(what)
        if len(calls) < 3:
            return first
        if len(calls) == 3:
            return current
        assert initial == "view-grid"
        assert not want(panel("view-list", 3))
        assert not want(panel("view-grid", 4))
        assert not want(panel(None, 5))
        fresh = panel("view-list", 6)
        assert want(fresh)
        return fresh

    class ReadyToScan(Exception):
        pass

    async def scan(*args, **kwargs):
        raise ReadyToScan

    monkeypatch.setattr(road, "read_popup_texts", scan)
    r = SimpleNamespace(scene=scene, frame=lambda: asyncio.sleep(0, result=frame),
                        poke=lambda *pt: asyncio.sleep(0, result=pokes.append(pt)),
                        tap=lambda *args: asyncio.sleep(0))
    with pytest.raises(ReadyToScan):
        asyncio.run(road.read_piles(r, [], []))
    assert len(pokes) == (2 if initial == "view-grid" else 1)
    if initial == "view-grid":
        assert pokes[-1] == pile_scan.grid_toggle(frame, current)


def test_grid_icon_with_cropped_inventory_title():
    from gk.agent import produce
    v = panel("view-grid")
    v.elements[0].text = "所持スキルカド"
    v.elements.extend([El("text", (.05, .4, .1, .04), "手札(2)"),
                       El("button", (.35, .87, .35, .06), "閉じる")])
    assert produce._interrupted_inventory_close(v)
    frame = np.zeros((960, 540, 3), np.uint8)
    assert pile_scan.grid_toggle(frame,v)
    assert pile_scan.scroll_anchor(v,(540,960))
    v.elements[3].text = "view-list"
    assert road._confirmed_pile_list(v,0,16)
