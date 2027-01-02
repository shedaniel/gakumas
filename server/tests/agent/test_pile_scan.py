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
    # Distinct frames per scrolled page (0..12) and a repeated frame at the foot (page 13),
    # matching real scroll pixels so `read_popup_texts` does not early-stop on identical mocks.
    scroll_idx = 0

    def next_frame():
        val = min(scroll_idx, len(pages) - 2) * 15
        return asyncio.sleep(0, result=np.full((960, 540, 3), val, np.uint8))

    def advance_wheel(_x, _y, notches):
        nonlocal scroll_idx
        scroll_idx = 0 if notches < 0 else scroll_idx + 1
        return asyncio.sleep(0)

    monkeypatch.setattr(pile_scan, "inventory_button", lambda f: (110, 800))
    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))
    r = SimpleNamespace(
        frame=next_frame,
        scene=lambda *args, **kw: asyncio.sleep(0, result=panel),
        service=SimpleNamespace(reader=lambda f: next(reads)),
        tap=lambda *args: asyncio.sleep(0), poke=lambda *args: asyncio.sleep(0),
        wheel=advance_wheel,
    )
    piles = asyncio.run(road.read_piles(r, names, []))
    report = piles["deck_read"]
    assert report["complete"] and report["pages"] == 13 and len(report["passes"]) == 1
    assert report["zones"]["除外"] == names[20:]
    assert report["observed"] == {"手札": 2, "山札": 18, "捨札": 0, "除外": 6}


def _battle_report(cards, *, turn=1, opening=True, repeated=True):
    zones = {"手札": cards[:2], "山札": cards[2:-1], "捨札": [], "除外": cards[-1:]}
    counts = {zone: len(names) for zone, names in zones.items()}
    report = pile_scan.evidence(dict(zones, counts=counts), len(cards), 3, repeated)
    return dict(report, zones=zones, turn_at_scan=turn, opening=opening, source="piles")


def test_battle_handoff_preserves_real_duplicates_and_removed_cards():
    deck = ["眠気", "存在感+", "楽観的", "眠気", "ステップの基本"]
    handoff, evidence = pile_scan.permanent_inventory(deck, _battle_report(deck), ["眠気"])
    assert handoff == deck and handoff is not deck
    assert evidence == {"status": "verified_opening", "count": 5}


def test_battle_handoff_does_not_promote_generated_copies_after_resume():
    tracked = ["眠気", "存在感", "楽観的", "ステップの基本"]
    deck = ["眠気", "存在感+", "楽観的", "眠気", "ステップの基本", "眠気"]
    report = _battle_report(deck, turn=4, opening=False)
    assert report["complete"]
    handoff, evidence = pile_scan.permanent_inventory(deck, report, tracked)
    assert handoff is None
    assert evidence["status"] == "unknown" and evidence["reason"] == "in_battle"
    assert evidence["unverified_extra"] == {"眠気": 2}
    assert evidence["unseen_tracked"] == {}
    assert tracked.count("眠気") == 1 and deck.count("眠気") == 3


@pytest.mark.parametrize("change", [
    {"opening": False}, {"turn_at_scan": 3}, {"source": "tracked"},
    {"complete": False}, {"stop": "limit"}, {"tab_count": 8}, {"observed_count": 6},
])
def test_incomplete_or_inconsistent_pile_evidence_cannot_replace_inventory(change):
    deck = ["A", "B", "B", "C"]
    report = dict(_battle_report(deck), **change)
    handoff, evidence = pile_scan.permanent_inventory(deck, report, ["A", "D", "B", "C"])
    assert handoff is None and evidence["status"] == "unknown"
    assert evidence["unverified_extra"] == {"B": 1}
    assert evidence["unseen_tracked"] == {"D": 1}


def test_battle_handoff_rejects_mismatched_multiset_even_with_equal_counts():
    deck = ["A", "B", "B", "C"]
    handoff, evidence = pile_scan.permanent_inventory(
        ["A", "B", "C", "C"], _battle_report(deck), [],
    )
    assert handoff is None and evidence["reason"] == "inconsistent_opening"


def test_read_piles_skips_retry_when_unrepeated_pass_matches_tracked_deck(monkeypatch):
    """When pass 1 hits the scroll limit (no footer repeat) but `observed_count == tab_count`,
    zone counts agree, and the multiset matches `battle_spec["deck"]`, skip the redundant 2nd full scroll."""
    panel = View([El("text", (.1, .02, .45, .06), "所持スキルカード"),
                  El("button", (.08, .8, .4, .06), "スキルカード(4)")], 0)
    names = ["表情の基本", "目線の基本", "表現の基本", "アピールの基本"]

    def line(text, y):
        return {"text": text, "box": (135, round(y * 960), 162, 29)}

    unrepeated_pages = [
        [line("手札(2)", .2), line(names[0], .3), line(names[1], .5)],
        [line("山札(2)", .2), line(names[2], .3), line(names[3], .5)],
    ]
    calls = []

    async def fake_popups(r, scrolls, at, **kw):
        calls.append(scrolls)
        return list(unrepeated_pages)

    monkeypatch.setattr(pile_scan, "inventory_button", lambda f: (110, 800))
    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))
    monkeypatch.setattr(road, "read_popup_texts", fake_popups)

    def make_run():
        return SimpleNamespace(
            frame=lambda: asyncio.sleep(0, result=np.zeros((960, 540, 3), np.uint8)),
            scene=lambda *args, **kw: asyncio.sleep(0, result=panel),
            tap=lambda *args: asyncio.sleep(0), poke=lambda *args: asyncio.sleep(0),
            wheel=lambda *args: asyncio.sleep(0),
        )

    # Exact multiset match -> accepts after 1 pass without retrying.
    piles = asyncio.run(road.read_piles(make_run(), names, [], expected_deck=list(reversed(names))))
    assert len(calls) == 1 and len(piles["deck_read"]["passes"]) == 1
    assert piles["deck_read"]["observed_count"] == 4
    assert not piles["deck_read"]["complete"]  # Tracked agreement cannot verify missing zone headers.

    # Mismatched multiset (e.g. upgraded card) -> must still retry!
    calls.clear()
    piles_mismatch = asyncio.run(road.read_piles(
        make_run(), names, [], expected_deck=["表情の基本+", *names[1:]],
    ))
    assert len(calls) == 2 and len(piles_mismatch["deck_read"]["passes"]) == 2


def test_inventory_modal_tolerates_dropped_katakana_in_title_and_card_tab():
    """W12 inventory list regression: `口 所持スキルド` / `所持スルド` + `スルカド(22)` must confirm list & close on resume."""
    from gk.agent import produce

    for ok_title in ("所持スキルカード", "口 所持スキルカード", "所持スキルカド", "口 所持スキルド", "所持スルド", "所持スキル"):
        assert pile_scan.is_card_inventory_title(ok_title), ok_title
    for bad_title in ("所持Pアイテム", "所持", "スキルカード", "Pアイテム"):
        assert not pile_scan.is_card_inventory_title(bad_title), bad_title

    for ok_tab, expected in (("スキルカード(22)", 22), ("スキルカド(22)", 22), ("スルカド(22)", 22), ("スキルド(19)", 19)):
        assert pile_scan.card_tab_count(ok_tab) == expected
    for bad_tab in ("手札(3)", "Pアイテム(5)", "スター(1)", "スキルカード"):
        assert pile_scan.card_tab_count(bad_tab) is None

    for title_txt, tab_txt in (("口 所持スキルド", "スキルカード(22)"), ("所持スルド", "スルカド(22)")):
        view = View(
            elements=[
                El("text", (0.0, 0.02, 0.39, 0.04), title_txt),
                El("text", (0.03, 0.07, 0.33, 0.06), "+手札 (3)"),
                El("text", (0.03, 0.69, 0.60, 0.05), "+山札 (9)"),
                El("button", (0.04, 0.79, 0.48, 0.06), tab_txt, state="secondary"),
                El("button", (0.53, 0.79, 0.43, 0.06), "Pアイテム", state="secondary"),
                El("button", (0.32, 0.88, 0.35, 0.06), "閉じる", state="secondary"),
            ],
            ts=12.0,
        )
        assert pile_scan.tab_count(view) == 22
        assert pile_scan.card_panel(view) is True
        assert road._confirmed_pile_list(view, 10.0, 22) is True
        anchor = pile_scan.scroll_anchor(view, (540, 960))
        assert 200 <= anchor[0] <= 350 and 100 <= anchor[1] <= 750
        close = produce._interrupted_inventory_close(view)
        assert close is not None and close.text == "閉じる"


def test_verified_opening_read_accepts_exact_limit_scan_and_rejects_partial():
    zones = {"手札": ["A", "B", "C"], "山札": ["D"] * 20, "捨札": [], "除外": ["X"] * 5}
    deck = [c for z in pile_scan.ZONES for c in zones[z]]
    counts = {z: len(v) for z, v in zones.items()}
    report = dict(
        pile_scan.evidence(dict(zones, counts=counts), 28, 33, False),
        zones=zones, turn_at_scan=1, opening=True, source="piles",
    )
    assert report["stop"] == "limit" and not report["complete"]
    assert pile_scan.verified_opening_read(report, deck) is True
    # Reject genuinely incomplete, mismatched multiset, non-opening, or non-piles scans.
    assert pile_scan.verified_opening_read(dict(report, observed_count=27), deck) is False
    assert pile_scan.verified_opening_read(dict(report, tab_count=29), deck) is False
    assert pile_scan.verified_opening_read(dict(report, opening=False), deck) is False
    assert pile_scan.verified_opening_read(dict(report, turn_at_scan=2), deck) is False
    assert pile_scan.verified_opening_read(dict(report, source="tracked"), deck) is False
    assert pile_scan.verified_opening_read(report, ["Z", *deck[1:]]) is False


def test_read_piles_gives_28_card_deck_scroll_headroom(monkeypatch):
    panel = View([El("text", (.1, .02, .45, .06), "所持スキルカード"),
                  El("button", (.08, .8, .4, .06), "スキルカード(28)")], 0)
    names = [f"カード{n}" for n in range(28)]
    seen_limits = []

    async def fake_popups(r, scrolls, at, **kw):
        seen_limits.append(scrolls)
        line = lambda text, y: {"text": text, "box": (135, round(y * 960), 162, 29)}
        pages = []
        for i in range(14):
            rows = [line(names[2 * i], .3), line(names[2 * i + 1], .5)]
            if i == 0:
                rows.insert(0, line("手札(3)", .2))
            if i == 1:
                rows = [line(names[2], .25), line("山札(20)", .4), line(names[3], .55)]
            if i == 11:
                rows = [line(names[22], .22), line("捨札(0)", .35), line("除外(5)", .45), line(names[23], .6)]
            pages.append(rows)
        pages.append(list(pages[-1]))
        return pages

    monkeypatch.setattr(pile_scan, "inventory_button", lambda f: (110, 800))
    monkeypatch.setattr(road, "nap", lambda *args: asyncio.sleep(0))
    monkeypatch.setattr(road, "read_popup_texts", fake_popups)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=np.zeros((960, 540, 3), np.uint8)),
        scene=lambda *args, **kw: asyncio.sleep(0, result=panel),
        tap=lambda *args: asyncio.sleep(0), poke=lambda *args: asyncio.sleep(0),
        wheel=lambda *args: asyncio.sleep(0),
    )
    piles = asyncio.run(road.read_piles(r, names, []))
    assert seen_limits == [50]
    assert piles["deck_read"]["complete"] is True


def test_inventory_modal_handles_white_square_prefix_and_scrolled_bottom_zones():
    """W12 live regression (seq=351): `□ 所持スキルカド` (U+25A1 + dropped `ー`) scrolled to `捨札`/`除外`."""
    from gk.agent import produce

    for ok_title in ("□ 所持スキルカド", "■ 所持スキルカード", "所持スキル力一ド", "所持スキルカト"):
        assert pile_scan.is_card_inventory_title(ok_title), ok_title
    for ok_item in ("所持Pアイテム", "□ 所持Pアイテム", "口 所持Pアイテム"):
        assert pile_scan.is_item_inventory_title(ok_item), ok_item
    for bad_item in ("所持スキルカード", "Pアイテム", "所持P"):
        assert not pile_scan.is_item_inventory_title(bad_item), bad_item

    bottom_view = View(
        elements=[
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "□ 所持スキルカド", state="secondary"),
            El("button", (0.7926, 0.0344, 0.1741, 0.0312), "獲得ガイド", state="dim"),
            El("text", (0.0352, 0.5604, 0.1963, 0.0354), "+捨札 (0)"),
            El("icon", (0.0315, 0.5833, 0.1981, 0.1052), "+除外 (0)"),
            El("icon", (0.8407, 0.7396, 0.1185, 0.0312), "view-list"),
            El("button", (0.037, 0.7885, 0.4889, 0.0583), "スキルカード(24)", state="secondary"),
            El("button", (0.5259, 0.7885, 0.437, 0.0583), "Pアイテム", state="secondary"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "閉じる", state="secondary"),
        ],
        ts=15.0,
    )
    assert pile_scan.tab_count(bottom_view) == 24
    assert pile_scan.card_panel(bottom_view) is True
    assert pile_scan.panel_evidence(bottom_view)["title"] == ["□ 所持スキルカド"]
    assert road._confirmed_pile_list(bottom_view, 10.0, 24) is True
    anchor = pile_scan.scroll_anchor(bottom_view, (540, 960))
    assert 200 <= anchor[0] <= 350 and 100 <= anchor[1] <= 750
    close = produce._interrupted_inventory_close(bottom_view)
    assert close is not None and close.text == "閉じる"

    # P-item tab with white-square prefix is also recognized by scroll_anchor and interrupted close.
    item_view = View(
        elements=[
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "□ 所持Pアイテム", state="secondary"),
            El("button", (0.037, 0.7885, 0.4889, 0.0583), "スキルカード(24)", state="secondary"),
            El("button", (0.5259, 0.7885, 0.437, 0.0583), "Pアイテム", state="secondary"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "閉じる", state="secondary"),
        ],
        ts=16.0,
    )
    assert pile_scan.scroll_anchor(item_view, (540, 960)) == anchor
    assert produce._interrupted_inventory_close(item_view) is not None

    # Map inventory (no battle zone headers on card tab) must still be rejected.
    map_view = View(
        elements=[
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "□ 所持スキルカド", state="secondary"),
            El("button", (0.037, 0.7885, 0.4889, 0.0583), "スキルカード(24)", state="secondary"),
            El("button", (0.5259, 0.7885, 0.437, 0.0583), "Pアイテム", state="secondary"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "閉じる", state="secondary"),
        ],
        ts=17.0,
    )
    assert produce._interrupted_inventory_close(map_view) is None


def test_inventory_popup_crop_anchor_derived_and_read_piles_passes_crop_region(monkeypatch):
    """Wave 78L-2: `_inventory_popup_crop` derives the popup list band strictly from title + bottom
    tab anchors (failing closed to None when missing), and `read_piles` passes it to `read_popup_texts`
    for both card-list and P-item-tab scans (preserving Pアイテム(N) badge-mismatch fail-closed scan)."""
    list_view = View(
        elements=[
            El("text", (0.03, 0.03, 0.40, 0.04), "所持スキルカード"),
            El("button", (0.04, 0.79, 0.49, 0.06), "スキルカード(1)"),
            El("button", (0.53, 0.79, 0.43, 0.06), "Pアイテム(2)"),
            El("button", (0.32, 0.88, 0.36, 0.06), "閉じる"),
        ],
        ts=1.0,
    )
    expected_crop = (0, round(0.07 * 960), 540, round(0.79 * 960) - round(0.07 * 960))
    assert road._inventory_popup_crop(list_view, (540, 960)) == expected_crop
    # Interior row misclassified as a button starting with "Pアイテム" MUST NOT clip the lower half:
    # anchor picks the bottom-most button per tab kind (matching `_find_popup_tab`).
    noisy_view = View(
        elements=[
            *list_view.elements,
            El("button", (0.10, 0.35, 0.50, 0.04), "Pアイテム獲得"),
        ],
        ts=1.0,
    )
    assert road._inventory_popup_crop(noisy_view, (540, 960)) == expected_crop
    # Missing title or tab anchors -> fails closed to None (full-frame OCR fallback).
    assert road._inventory_popup_crop(View([El("button", (0.04, 0.79, 0.49, 0.06), "スキルカード(1)")], 1.0), (540, 960)) is None
    assert road._inventory_popup_crop(View([El("text", (0.03, 0.03, 0.40, 0.04), "所持スキルカード")], 1.0), (540, 960)) is None

    card_page = [
        {"text": "手札(1)", "box": (120, 120, 80, 20)},
        {"text": "意地+", "box": (120, 150, 80, 20)},
        {"text": "山札(0)", "box": (120, 180, 80, 20)},
        {"text": "捨札(0)", "box": (120, 210, 80, 20)},
        {"text": "除外(0)", "box": (120, 240, 80, 20)},
    ]
    item_page = [
        {"text": "はつぼし手帳", "box": (140, 180, 120, 24)},
        {"text": "ターン開始時、集中+2", "box": (140, 210, 220, 22)},
    ]
    crops_seen: list[tuple[int, int, int, int] | None] = []
    closed_view = View([], 2.0)
    views = iter([list_view, list_view, list_view, list_view, list_view, closed_view])

    async def fake_popups(_r, _scrolls, _at, **kw):
        crops_seen.append(kw.get("crop_region"))
        return [card_page] if len(crops_seen) == 1 else [item_page]

    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (500, 900))
    monkeypatch.setattr(road, "_scroll_piles_top", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(road, "read_popup_texts", fake_popups)
    monkeypatch.setattr(road, "nap", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(road, "_is_adb", lambda _r: False)

    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=np.zeros((960, 540, 3), np.uint8)),
        poke=lambda *a: asyncio.sleep(0),
        tap=lambda *a, **kw: asyncio.sleep(0),
        scene=lambda *a, **kw: asyncio.sleep(0, result=next(views, closed_view)),
        step=lambda *a, **kw: asyncio.sleep(0),
        road_produce=False,
    )
    # Badge says Pアイテム(2) while expected_item_count=1 -> MUST fail closed and scan Pアイテム tab with crop_region.
    piles = asyncio.run(road.read_piles(r, ["意地+"], ["はつぼし手帳"], skip_items=True, expected_item_count=1))
    assert piles["items_scanned"] is True
    assert crops_seen == [expected_crop, expected_crop]
