import asyncio
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import pile_scan, road
from gk.agent.actions import Failed
from gk.agent.scene import El, View


def test_inventory_anchor_requires_both_glyphs_and_follows_translation():
    f = np.zeros((960, 540, 3), np.uint8)
    white = (255, 255, 255)
    for y in (622, 632, 642):
        cv2.rectangle(f, (360, y), (385, y + 3), white, -1)
    assert pile_scan.inventory_button(f) is None
    cv2.rectangle(f, (287, 628), (314, 647), white, 2)
    cv2.rectangle(f, (295, 619), (306, 624), white, -1)
    assert pile_scan.inventory_button(f) == (301, 634)
    assert pile_scan.inventory_button(np.roll(f, (20, -12), axis=(0, 1))) == (289, 654)
    with pytest.raises(Failed):
        pile_scan.scroll_anchor(View([], 0), (540, 960))


def test_complete_requires_consistent_counts_by_zone_and_observed_end():
    zones = {"手札": ["A", "B", "C"], "山札": ["D"] * 17, "捨札": [], "除外": ["X"] * 6}
    counts = {k: len(v) for k, v in zones.items()}
    piles = dict(zones, counts=counts)
    result = pile_scan.evidence(piles, 26, 14, True)
    assert result["complete"] and result["observed_count"] == 26
    assert not pile_scan.evidence(piles, 26, 14, False)["complete"]
    assert not pile_scan.evidence(piles, 27, 14, True)["complete"]
    assert not pile_scan.evidence(dict(piles, 除外=[]), 26, 14, True)["complete"]
    bad = dict(piles, 山札=["D"] * 18, 除外=["X"] * 5)
    assert not pile_scan.evidence(bad, 26, 14, True)["complete"]


def test_read_piles_advances_past_old_limit_and_preserves_removed(monkeypatch):
    panel = View([El("text", (.1, .02, .45, .06), "所持スキルカード"),
                  El("button", (.08, .8, .4, .06), "スキルカード(26)")], 0)
    pages = []
    names = [f"カード{n}" for n in range(26)]

    def line(text, y):
        return {"text": text, "box": (.25, y, .3, .03)}

    for i in range(13):
        rows = [line(names[2*i], .3), line(names[2*i+1], .5)]
        if i == 0:
            rows.insert(0, line("手札(2)", .2))
        if i == 1:
            rows.insert(0, line("山札(18)", .2))
        if i == 10:
            rows = [line("捨札(0)", .12), line("除外(6)", .2)] + rows
        pages.append({"elements": rows})
    pages.append(pages[-1])
    reads = iter(pages)
    monkeypatch.setattr(pile_scan, "inventory_button", lambda f: (110, 800))
    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=np.zeros((960, 540, 3), np.uint8)),
        scene=lambda *args, **kw: asyncio.sleep(0, result=panel),
        service=SimpleNamespace(reader=lambda f: next(reads)),
        tap=lambda *args: asyncio.sleep(0), poke=lambda *args: asyncio.sleep(0),
        wheel=lambda *args: asyncio.sleep(0),
    )
    piles = asyncio.run(road.read_piles(r, names, []))
    report = piles["deck_read"]
    assert report["complete"] and report["pages"] == 14 and len(report["passes"]) == 1
    assert report["zones"]["除外"] == names[20:]
    assert report["observed"] == {"手札": 2, "山札": 18, "捨札": 0, "除外": 6}
