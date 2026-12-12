"""One interrupted W12 grid, transient OCR gaps, one verified mode switch."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import pile_scan, road, shop_resume
from gk.agent.actions import Failed
from gk.agent.scene import View
from gk.config import CONFIG


def scene(name):
    path = CONFIG.data / "produce/reviews" / f"20261212-{name}.json"
    if not path.is_file():
        pytest.skip("requires local Produce archive")
    return shop_resume.scene(path), cv2.imread(str(path.with_suffix(".jpg")))


class ScanReached(Exception):
    pass


def replay(monkeypatch, root, *, error=None, already_list=False):
    grid, grid_frame = scene("w12grid")
    _, hud_frame = scene("w12t3")
    listing, listing_frame = scene("reopen-w7list")
    # Reuse the recorded list chrome, preserving the count this inventory showed.
    count = pile_scan.tab_count(grid)
    def card_tab(v):
        return next(e for e in v.all("button") if e.text.startswith("スキルカード("))
    card_tab(listing).text = card_tab(grid).text
    icon = deepcopy(pile_scan.view_icon(grid))
    icon.text = "view-list"
    listing.elements.append(icon)
    grid.elements[0].text = "所持スキルカド"
    blank = deepcopy(grid)
    blank.elements = [e for e in blank.elements if not e.text.startswith(("Pアイテム", "スキルカード("))]
    partial = deepcopy(grid)
    card_tab(partial).text = "スキルカード"
    no_item = deepcopy(grid)
    no_item.elements.remove(no_item.find("Pアイテム"))
    if error == "dialog":
        grid.elements.append(type(icon)("dialog", icon.box, "購入確認"))
    if error == "contradiction":
        card_tab(listing).text = f"スキルカード({count+1})"
    views = [listing] if already_list else [blank, partial, no_item, grid, deepcopy(grid), deepcopy(partial), listing]
    if error == "no_toggle":
        views = [blank, partial, no_item]
    for step, current in enumerate(views, 1):
        current.ts = step
    # The grid observed twice after pressing the switch is still not a list.
    seen = []
    pokes, taps, wheels = [], [], []

    async def read(want=lambda _: True, what="", timeout=10):
        while views:
            fresh = views.pop(0)
            seen.append(fresh)
            if want(fresh):
                return fresh
        raise Failed("missing fresh panel")

    async def scan(*args, **kwargs):
        assert seen[-1] is listing and pile_scan.tab_count(listing) == count
        raise ScanReached

    async def frame():
        if not seen:
            return hud_frame
        return listing_frame if seen[-1] is listing else grid_frame

    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))
    monkeypatch.setattr(road, "read_popup_texts", scan)
    r = SimpleNamespace(road_produce=True, service=SimpleNamespace(cfg=SimpleNamespace(data=root)),
                        frame=frame, scene=read,
                        poke=lambda *pt: asyncio.sleep(0, result=pokes.append(pt)),
                        tap=lambda e, *_: asyncio.sleep(0, result=taps.append(e.text)),
                        wheel=lambda *w: asyncio.sleep(0, result=wheels.append(w)))
    with pytest.raises(Failed if error else ScanReached):
        asyncio.run(road.read_piles(r, [], []))
    assert pokes[0] == pile_scan.inventory_button(hud_frame)
    expected = int(not already_list and error not in ("dialog", "no_toggle"))
    assert len(pokes) == 1 + expected
    if expected:
        assert pokes[1] == pile_scan.grid_toggle(grid_frame, grid)
    assert not taps and not wheels
    return seen


def test_grid_recovers_without_repeating_a_tap(monkeypatch, tmp_path):
    assert len(replay(monkeypatch, tmp_path)) == 7


def test_current_list_needs_no_tab_or_top_scroll(monkeypatch, tmp_path):
    assert len(replay(monkeypatch, tmp_path, already_list=True)) == 1


@pytest.mark.parametrize("error", ["dialog", "contradiction", "no_toggle"])
def test_missing_or_conflicting_evidence_preserved_and_never_retried(monkeypatch, tmp_path, error):
    replay(monkeypatch, tmp_path, error=error)
    path, = (tmp_path / "road/observations").glob("*.json")
    record = json.loads(path.read_text())
    assert record["stage"] and record["reason"] and record["frames"]
    assert {"title", "card_tab", "item_tab", "count", "modes", "dialog", "ts"} <= record["frames"][-1].keys()


def test_exact_opening_skips_only_provably_maximal_label_search(monkeypatch):
    # Use the actual opening hand on W12. Exact names are available even
    # before any inventory scan, when matching against the entire catalogue.
    names = sorted(road.load_cards())
    hand = ["天下無双", "国民的アイドル+", "楽観的+"]
    original = road.SequenceMatcher
    calls = []
    def count(*a, **kw):
        calls.append(1)
        return original(*a, **kw)
    monkeypatch.setattr(road, "SequenceMatcher", count)
    assert [road.split_names(n, names) for n in hand] == [[n] for n in hand]
    assert not calls
    compact = ["ステップの基本+", "ステップの基本", "楽観的+", "眠気"]
    # The original splitter accepts a clipped exact prefix in catalogue order.
    cases = ["ステップの基本", "ステップの基本+", "眠気", "ステップの", "ステプの基本", "眠気楽観的+"]
    actual = [road.split_labels(n, compact) for n in cases]
    assert calls  # merged and fuzzy reads keep the ordinary path
    monkeypatch.setattr(road, "_whole_labels", lambda names: {})
    assert actual == [road.split_labels(n, compact) for n in cases]
