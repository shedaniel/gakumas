"""Inventory scrape parsers on real /api/scene reads (fixtures/inventory/; docs/architecture.md, Inventory scrape)."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gk.agent import inventory as inv
from gk.agent import produce_guard as pg
from gk.agent.scene import View

FIX = Path(__file__).parent / "fixtures" / "inventory"


def scene(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text())


def test_support_header():
    h = inv.parse_support_header(scene("support-header"))
    assert h == {"name": "次の桜の季節には。", "plan_text": "プラン制限なし", "plan": "フリー", "rarity": "SSR",
                 "level": 55, "cap": 55}


def test_support_header_split_and_bare_level():
    assert (inv.parse_support_header(scene("support-header-split-lv"))["level"],
            inv.parse_support_header(scene("support-header-split-lv"))["cap"]) == (1, 40)  # 「LV」「1/40」
    h = inv.parse_support_header(scene("support-header-bare-lv"))  # 「v40/40」, plan 「ロック限定」
    assert (h["level"], h["cap"], h["plan"]) == (40, 40, "ロジック")


@pytest.mark.parametrize("text,want", [
    ("Lv55/55", (55, 55)), ("LV45V45", (45, 45)), ("Lv40740", (40, 40)), ("SSR LV45V45", (45, 45)),
    ("Lv5/40", (5, 40)), ("Lv 1/20", (1, 20)), ("Lv1740", None), ("Lv99/99", None)])
def test_parse_level(text, want):
    assert inv.parse_level(text) == want


def test_memory_header_and_produce_tab():
    s = scene("memory-produce")
    assert inv.parse_memory_header(s) == {"title": "白線", "idol": "葛城リリヤ"}
    p = inv.parse_memory_produce(s)
    assert p["produce_card"] == "私がスター" and p["plan_text"] == "ロジックのみ"
    # the second ability runs under the nav bar: marked cut, taken from the scrolled read instead
    assert [a["cut"] for a in p["abilities"]] == [False, True]
    end = inv.parse_memory_produce(scene("memory-produce-end"), final=True)
    assert [a["text"] for a in end["abilities"]] == [
        "初期ビジュアル上昇+20", "【ロジック専用】1次オーデション開始時、40％の確率でやる気+2",
        "初期ボ-カル上昇+15", "ダンスパラメータボーナス+2.1％", "【ロジック専用】2次オーデション開始時、30％の確率でやる気+2"]


def test_memory_stage_tab():
    st = inv.parse_memory_stage(scene("memory-stage"))
    assert st["power"] == 16320
    assert st["stats"] == {"vo": 939, "da": 1573, "vi": 2112, "stamina": 36}
    assert [i["name"] for i in st["items"]] == ["夢ヘのライフログ+", "悔しさの象徴", "仲直りのきっかけ"]
    # a label line OCR ran over three cards is split after each +
    assert st["cards"][0]["label"] == "も怖くないから+"
    end = inv.parse_memory_stage(scene("memory-stage-end"))
    assert [c["label"] for c in end["cards"]] == ["もう怖くないから+", "夏夜に咲く思い出+", "アイドル宣言+",
                                                  "やる気は満点+", "止められない想い+", "トキメキ+"]
    assert [tuple(c["slot"]) for c in end["cards"]] == [(0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1)]


def test_stat_with_grade_badge_run_in():
    st = inv.parse_memory_stage(scene("memory-stage-merged-grade"))
    assert st["stats"] == {"vo": 1449, "da": 1082, "vi": 2510, "stamina": 30}


def test_chrome_mask_keeps_the_guard_on_the_rest():
    lst = scene("memory-list")
    assert pg.classify_danger(lst).dangerous
    assert not pg.classify_danger(inv.mask_chrome(lst)).dangerous
    menu = scene("idol-memory-menu")
    assert any("ガシャ" in (e.get("text") or "") for e in menu["elements"])
    assert not any("ガシャ" in (e.get("text") or "") for e in inv.mask_chrome(menu)["elements"])
    moved = {**lst, "elements": [{**e, "box": [0.3, 0.5, e["box"][2], e["box"][3]]} if "変換" in (e.get("text") or "")
                                 else e for e in lst["elements"]]}
    assert pg.classify_danger(inv.mask_chrome(moved)).dangerous
    dlg = {**lst, "elements": lst["elements"] + [{"kind": "dialog", "box": [0.1, 0.3, 0.8, 0.3], "text": "確認"}]}
    assert inv.mask_chrome(dlg) is dlg


def test_forbidden_labels():
    for label in ("Lv強化", "上限解放", "メモリー変換", "メモリー合成", "保存", "決定する"):
        assert inv.forbidden_label(label)
    for label in ("詳細を見る", "ステージ", "back", "ALL", "メモリー tile"):
        assert inv.forbidden_label(label) is None


def test_chrome_mask_convert_read_as_icon():
    page = scene("memory-page-convert-as-icon")
    assert pg.classify_danger(page).dangerous
    assert not pg.classify_danger(inv.mask_chrome(page)).dangerous


def test_chrome_mask_page_without_merge_pill():
    page = scene("memory-page-no-merge-pill")
    assert pg.classify_danger(page).dangerous
    assert not pg.classify_danger(inv.mask_chrome(page)).dangerous


def test_levels_checked_against_lv_sort():
    read = [60] * 10 + [55, 50, 40, 40, 10, 40, 40, 30, 30, 20, 1, 1, 13, 1, 1, None, 1] + [1] * 10
    sups = [{"level": v, "ocr": {}} for v in read]
    assert inv.check_levels_by_sort(sups) == 3
    assert [s["level"] for s in sups][10:27] == [55, 50, 40, 40, 40, 40, 40, 30, 30, 20, 1, 1, 1, 1, 1, 1, 1]
    assert sups[14]["ocr"] == {"level_from": "sort", "level_read": 10}


def _live_idol_tab_scene(ts: float = 100.0) -> dict:
    """Live /api/scene OCR on the アイドル tab where サポートカード→サポー カード, メモリー→メモリ, アイドル→イドル."""
    return {
        "ts": ts,
        "elements": [
            {"kind": "text", "box": [0.51, 0.01, 0.10, 0.03], "text": "89/100"},
            {"kind": "text", "box": [0.70, 0.07, 0.18, 0.03], "text": "1,930"},
            {"kind": "button", "box": [0.12, 0.65, 0.44, 0.03], "text": "プロデュース編成・スキルカード"},
            {"kind": "button", "box": [0.09, 0.71, 0.24, 0.06], "text": "メモリ"},
            {"kind": "button", "box": [0.36, 0.71, 0.26, 0.06], "text": "サポー カード"},
            {"kind": "button", "box": [0.05, 0.92, 0.10, 0.05], "text": "On"},
            {"kind": "text", "box": [0.51, 0.04, 0.09, 0.02], "text": "03:20"},
            {"kind": "text", "box": [0.09, 0.08, 0.03, 0.02], "text": "P"},
            {"kind": "text", "box": [0.12, 0.08, 0.04, 0.02], "text": "LV"},
            {"kind": "text", "box": [0.09, 0.10, 0.04, 0.03], "text": "6"},
            {"kind": "text", "box": [0.13, 0.10, 0.04, 0.03], "text": "0"},
            {"kind": "text", "box": [0.82, 0.66, 0.08, 0.02], "text": "NEW"},
            {"kind": "text", "box": [0.69, 0.71, 0.19, 0.03], "text": "Pアイドル"},
            {"kind": "text", "box": [0.74, 0.73, 0.09, 0.03], "text": "育成"},
            {"kind": "text", "box": [0.80, 0.86, 0.10, 0.05], "text": "ガシャ"},
            {"kind": "text", "box": [0.26, 0.90, 0.12, 0.04], "text": "イドル"},
            {"kind": "text", "box": [0.46, 0.92, 0.09, 0.02], "text": "ホーム"},
            {"kind": "text", "box": [0.61, 0.90, 0.14, 0.04], "text": "コンテスト"},
            {"kind": "icon", "box": [0.87, 0.93, 0.07, 0.04], "text": "menu"},
        ],
    }


def _home_scene(ts: float = 99.0, *, idol_label: str = "イドル") -> dict:
    return {
        "ts": ts,
        "elements": [
            {"kind": "button", "box": [0.65, 0.74, 0.28, 0.08], "text": "プロデュース"},
            {"kind": "text", "box": [0.05, 0.60, 0.15, 0.03], "text": "ミッション"},
            {"kind": "text", "box": [0.05, 0.68, 0.15, 0.03], "text": "プレゼント"},
            {"kind": "text", "box": [0.26, 0.90, 0.12, 0.04], "text": idol_label},
            {"kind": "text", "box": [0.46, 0.92, 0.09, 0.02], "text": "ホーム"},
            {"kind": "text", "box": [0.80, 0.86, 0.10, 0.05], "text": "ガシャ"},
        ],
    }


def _fake_scraper(scenes: list[dict], tmp_path: Path):
    queue = list(scenes)
    taps: list[tuple[str, str]] = []
    service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path))

    async def read_scene(want, what="", timeout=12.0):
        assert queue, f"no more scenes while waiting for {what}"
        raw = queue.pop(0)
        service.scene_raw = raw
        return View.parse(raw)

    async def tap(el, why, point=None):
        taps.append((el.text, why))

    run = SimpleNamespace(service=service, scene=read_scene, tap=tap, tapped_at=0.0)
    return inv.Scraper(run), taps


def test_idol_tab_matchers_tolerate_live_ocr_variants():
    s = _live_idol_tab_scene()
    assert not pg.classify_danger(inv.mask_chrome(s)).dangerous
    assert inv.is_idol_tab(s)
    assert inv.support_card_button(s)["text"] == "サポー カード"
    assert inv.memory_button(s)["text"] == "メモリ"
    assert inv.idol_tab_button(s)["text"] == "イドル"


def test_idol_tab_matchers_respect_bands_and_reject_unsafe_screens():
    # サポート変換 on the support list sits in y=(730..785) and must never match support_card_button
    support_list = {
        "ts": 1.0,
        "elements": [
            {"kind": "button", "box": [0.05, 0.76, 0.25, 0.04], "text": "サポート変換"},
            {"kind": "button", "box": [0.05, 0.76, 0.25, 0.04], "text": "サポー变换"},
            {"kind": "button", "box": [0.65, 0.30, 0.25, 0.04], "text": "詳細を見る"},
            {"kind": "text", "box": [0.69, 0.71, 0.19, 0.03], "text": "Pアイドル"},
        ],
    }
    assert inv.support_card_button(support_list) is None
    assert inv.idol_tab_button(support_list) is None
    assert not inv.is_idol_tab(support_list)

    # メモリー一覧 overlay is not the bare アイドル tab, and memory_menu_button picks its left card
    menu = scene("idol-memory-menu")
    assert not inv.is_idol_tab(menu)
    card = inv.memory_menu_button(menu)
    assert card is not None and card["text"] == "メモリー" and inv._centre(card["box"])[0] < 190


@pytest.mark.parametrize("need", [inv.support_card_button, inv.memory_button])
def test_open_idol_tab_from_home_with_ocr_variants(tmp_path, need):
    home = _home_scene(1.0, idol_label="イドル")
    idol = _live_idol_tab_scene(2.0)
    # read initial (home), go_home read (home), read home before tapping イドル, read アイドル tab
    sc, taps = _fake_scraper([home, home, home, idol], tmp_path)
    out = asyncio.run(sc.open_idol_tab(need))
    assert out is idol
    assert taps == [("イドル", "open the アイドル tab")]
    assert need(out) is not None


@pytest.mark.parametrize("need", [inv.support_card_button, inv.memory_button])
def test_open_idol_tab_when_already_on_idol_tab_does_not_retap(tmp_path, need):
    idol = _live_idol_tab_scene(1.0)
    sc, taps = _fake_scraper([idol], tmp_path)
    out = asyncio.run(sc.open_idol_tab(need))
    assert out is idol
    assert taps == []
    assert need(out) is not None


def _box_centred(cx: float, cy: float, w: float, h: float) -> list[float]:
    return [(cx - w / 2) / inv.W, (cy - h / 2) / inv.H, w / inv.W, h / inv.H]


def _support_list_scene(ts: float = 10.0, *, with_back: bool = True, with_home: bool = False) -> dict:
    """Support list scene matching the live #7 layout: 上限解放可能 badges + サポート変換 at y=710."""
    els = [
        {"kind": "text", "box": _box_centred(110, 260, 120, 24), "text": "センス限定"},
        {"kind": "icon", "box": _box_centred(272, 356, 88, 28), "text": "上限解放可能"},
        {"kind": "icon", "box": _box_centred(272, 582, 88, 28), "text": "上限解放可能"},
        {"kind": "text", "box": _box_centred(110, 582, 60, 24), "text": "驿放可"},
        {"kind": "button", "box": _box_centred(78, 710, 108, 32), "text": "サポート変換"},
        {"kind": "button", "box": _box_centred(270, 820, 178, 54), "text": "詳細を見る"},
    ]
    if with_back:
        els.append({"kind": "icon", "box": _box_centred(213, 912, 42, 42), "text": "back"})
    if with_home:
        els.append({"kind": "icon", "box": _box_centred(60, 912, 42, 42), "text": "home"})
    if not with_back and not with_home:
        els.append({"kind": "button", "box": [0.0352, 0.9219, 0.4389, 0.0583], "text": "L"})
    return {"ts": ts, "elements": els}


def test_support_list_masks_passive_badges_and_shifted_convert_pill(tmp_path):
    s = _support_list_scene()
    assert pg.classify_danger(s).dangerous
    masked = inv.mask_chrome(s)
    texts = [e.get("text") for e in masked["elements"]]
    assert "サポート変換" not in texts
    assert "上限解放可能" not in texts
    assert "詳細を見る" in texts
    assert not pg.classify_danger(masked).dangerous

    # Tapping any forbidden action remains strictly blocked even on a masked support list
    sc, taps = _fake_scraper([s], tmp_path)
    for bad in ("上限解放", "上限解放可能", "サポート変換", "Lv強化", "売却"):
        with pytest.raises(inv.Blocked):
            asyncio.run(sc.tap(s, 78, 710, bad, f"try {bad}"))
    assert taps == []


def test_real_limit_break_and_convert_modals_remain_blocked():
    # 1. Dialog open over support list: mask_chrome must NOT strip anything
    dlg_convert = {
        **_support_list_scene(),
        "elements": _support_list_scene()["elements"] + [
            {"kind": "dialog", "box": [0.08, 0.25, 0.84, 0.45], "text": "サポート変換確認"},
            {"kind": "button", "box": _box_centred(360, 620, 120, 44), "text": "決定"},
        ],
    }
    assert inv.mask_chrome(dlg_convert) is dlg_convert
    assert pg.classify_danger(inv.mask_chrome(dlg_convert)).dangerous

    # 2. Dialog open for limit-break confirmation: nothing masked and guard blocks confirm tap
    dlg_lb = {
        "ts": 11.0,
        "elements": [
            {"kind": "dialog", "box": [0.08, 0.25, 0.84, 0.45], "text": "上限解放確認"},
            {"kind": "text", "box": _box_centred(272, 356, 120, 28), "text": "上限解放可能"},
            {"kind": "button", "box": _box_centred(360, 620, 120, 44), "text": "上限解放"},
        ],
    }
    assert inv.mask_chrome(dlg_lb) is dlg_lb
    with pytest.raises(pg.GuardBlocked):
        pg.check_tap(inv.mask_chrome(dlg_lb), "決定", "blind confirm")

    # 3. Without 詳細を見る (e.g. a convert screen or modal where YOLO missed dialog): NOT masked
    no_detail = {
        "ts": 12.0,
        "elements": [
            {"kind": "text", "box": _box_centred(272, 356, 88, 28), "text": "上限解放可能"},
            {"kind": "button", "box": _box_centred(78, 710, 108, 32), "text": "サポート変換"},
        ],
    }
    masked_no_detail = inv.mask_chrome(no_detail)
    assert [e["text"] for e in masked_no_detail["elements"]] == ["上限解放可能", "サポート変換"]
    assert pg.classify_danger(masked_no_detail).dangerous

    # 4. Non-badge 上限解放 button or misplaced サポート変換 even with 詳細を見る: NOT masked
    unsafe_even_with_detail = {
        "ts": 13.0,
        "elements": [
            {"kind": "button", "box": _box_centred(272, 500, 120, 40), "text": "上限解放"},
            {"kind": "button", "box": _box_centred(270, 540, 140, 40), "text": "サポート変換"},
            {"kind": "button", "box": _box_centred(270, 820, 178, 54), "text": "詳細を見る"},
        ],
    }
    masked_unsafe = inv.mask_chrome(unsafe_even_with_detail)
    assert "上限解放" in [e["text"] for e in masked_unsafe["elements"]]
    assert "サポート変換" in [e["text"] for e in masked_unsafe["elements"]]
    assert pg.classify_danger(masked_unsafe).dangerous


def test_open_idol_tab_starting_from_support_list_with_back_icon(tmp_path):
    sup_list = _support_list_scene(1.0, with_back=True)
    idol = _live_idol_tab_scene(2.0)
    sc, taps = _fake_scraper([sup_list, idol], tmp_path)
    out = asyncio.run(sc.open_idol_tab(inv.support_card_button))
    assert out is idol
    assert taps == [("back", "back from list to the アイドル tab")]
    assert inv.support_card_button(out) is not None


def test_open_idol_tab_starting_from_support_list_via_home_pill(tmp_path, monkeypatch):
    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    sup_list = _support_list_scene(1.0, with_back=False, with_home=False)
    home = _home_scene(2.0, idol_label="イドル")
    idol = _live_idol_tab_scene(3.0)
    # initial read (sup_list) -> go_home read (sup_list, taps nav pill home) -> go_home read (home)
    # -> open_idol_tab read (home, taps イドル) -> read (idol)
    sc, taps = _fake_scraper([sup_list, sup_list, home, home, idol], tmp_path)
    out = asyncio.run(sc.open_idol_tab(inv.support_card_button))
    assert out is idol
    assert taps == [
        ("home", "back to home (nav pill anchor)"),
        ("イドル", "open the アイドル tab"),
    ]
    assert inv.support_card_button(out) is not None


def test_scrape_supports_interrupted_preserves_supports_json(tmp_path, monkeypatch):
    root = tmp_path / "inventory"
    root.mkdir(parents=True)
    good = {"scraped_at": "2026-12-12T00:00:00+0900", "supports": [{"id": "old-1", "name": "Old"}]}
    (root / "supports.json").write_text(json.dumps(good))

    idol = _live_idol_tab_scene(1.0)
    sup_list = _support_list_scene(2.0, with_back=True)
    home = _home_scene(3.0)
    queue = [idol, sup_list, sup_list, home]
    service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path), queue=[])

    async def read_scene(want, what="", timeout=12.0):
        raw = queue.pop(0)
        service.scene_raw = raw
        return View.parse(raw)

    async def tap(el, why, point=None):
        pass

    async def step(msg, level="info"):
        pass

    run = SimpleNamespace(service=service, args={}, scene=read_scene, tap=tap, step=step, tapped_at=0.0)

    async def failing_sweep(self, geom, visit, limit=0):
        raise RuntimeError("boom at #7")

    monkeypatch.setattr(inv, "_support_master", lambda: {})
    monkeypatch.setattr(inv.Scraper, "sweep", failing_sweep)

    with pytest.raises(RuntimeError, match="boom at #7"):
        asyncio.run(inv.scrape_supports(run))

    # Existing supports.json must be untouched; partial progress goes to supports.partial.json
    assert json.loads((root / "supports.json").read_text()) == good
    assert (root / "supports.partial.json").exists()
    assert json.loads((root / "supports.partial.json").read_text())["supports"] == []


def _memory_detail_scene(ts: float = 20.0, *, with_back: bool = True, with_dialog: bool = False) -> dict:
    """Memory detail page (#903 Agitato SS) with メモリー合成/変換 pills at y_center=324.48 px."""
    els = [
        {"kind": "text", "box": [0.05, 0.02, 0.28, 0.03], "text": "メモリー詳細"},
        {"kind": "button", "box": [0.0, 0.302, 0.276, 0.072], "text": "メモリー合成"},
        {"kind": "button", "box": [0.622, 0.302, 0.378, 0.072], "text": "メモリー変換"},
        {"kind": "text", "box": [0.18, 0.41, 0.20, 0.025], "text": "Agitato"},
        {"kind": "text", "box": [0.18, 0.435, 0.25, 0.03], "text": "葛城リーリヤ"},
        {"kind": "button", "box": [0.15, 0.494, 0.34, 0.038], "text": "プロデュース"},
        {"kind": "button", "box": [0.51, 0.494, 0.34, 0.038], "text": "コンテスト"},
    ]
    if with_back:
        els.append({"kind": "icon", "box": _box_centred(213, 912, 42, 42), "text": "back"})
    else:
        els.append({"kind": "button", "box": [0.0352, 0.9219, 0.4407, 0.0583], "text": "<"})
    if with_dialog:
        els.extend([
            {"kind": "dialog", "box": [0.08, 0.25, 0.84, 0.45], "text": "メモリー変換確認"},
            {"kind": "button", "box": _box_centred(360, 620, 120, 44), "text": "決定"},
        ])
    return {"ts": ts, "elements": els}


def test_memory_detail_chrome_mask_at_y_center_324_48_and_modal_blocked(tmp_path):
    detail = _memory_detail_scene()
    # Verify exact y_center = 324.48 px from the #903 failure
    pills = [e for e in detail["elements"] if e["text"] in ("メモリー合成", "メモリー変換")]
    assert len(pills) == 2
    assert all(pytest.approx(inv._centre(e["box"])[1], abs=1e-6) == 324.48 for e in pills)

    assert pg.classify_danger(detail).dangerous
    masked = inv.mask_chrome(detail)
    assert not any(e["text"] in ("メモリー合成", "メモリー変換") for e in masked["elements"])
    assert not pg.classify_danger(masked).dangerous

    # Tapping 合成/変換 remains forbidden even when masked
    sc, taps = _fake_scraper([detail], tmp_path)
    for bad in ("メモリー合成", "メモリー変換"):
        with pytest.raises(inv.Blocked):
            asyncio.run(sc.tap(detail, 100, 324.48, bad, f"try {bad}"))
    assert taps == []

    # When a dialog is open, mask_chrome must NOT strip anything and the modal stays blocked
    dlg = _memory_detail_scene(with_dialog=True)
    assert inv.mask_chrome(dlg) is dlg
    assert pg.classify_danger(inv.mask_chrome(dlg)).dangerous
    with pytest.raises(pg.GuardBlocked):
        pg.check_tap(inv.mask_chrome(dlg), "決定", "confirm convert")


def test_open_idol_tab_starting_from_memory_detail_backs_out_to_idol_tab(tmp_path):
    detail = _memory_detail_scene(1.0, with_back=True)
    base_list = scene("memory-list")
    mem_list = {
        **base_list,
        "ts": 2.0,
        "elements": base_list["elements"] + [
            {"kind": "icon", "box": _box_centred(213, 912, 42, 42), "text": "back"},
        ],
    }
    idol = _live_idol_tab_scene(3.0)
    assert inv.is_memory_detail(detail)
    assert not inv.is_memory_detail(mem_list)
    assert not inv.is_memory_detail(_home_scene())

    sc, taps = _fake_scraper([detail, mem_list, idol], tmp_path)
    out = asyncio.run(sc.open_idol_tab(inv.memory_button))
    assert out is idol
    assert taps == [
        ("back", "back from memory detail to list"),
        ("back", "back from list to the アイドル tab"),
    ]
    assert inv.memory_button(out) is not None


def test_open_idol_tab_starting_from_memory_detail_without_back_icon_uses_home_pill(tmp_path, monkeypatch):
    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    detail = _memory_detail_scene(1.0, with_back=False)
    home = _home_scene(2.0, idol_label="イドル")
    idol = _live_idol_tab_scene(3.0)
    # initial read (detail) -> go_home read (detail, taps nav pill home) -> go_home read (home)
    # -> open_idol_tab read (home, taps イドル) -> read (idol)
    sc, taps = _fake_scraper([detail, detail, home, home, idol], tmp_path)
    out = asyncio.run(sc.open_idol_tab(inv.memory_button))
    assert out is idol
    assert taps == [
        ("home", "back to home (nav pill anchor)"),
        ("イドル", "open the アイドル tab"),
    ]
    assert inv.memory_button(out) is not None


def _split_memory_menu_overlay_scene(
    ts: float = 30.0,
    *,
    with_header: bool = True,
    header_texts: tuple[str, ...] = ("メモリーー", "賢"),
    with_sibling: bool = True,
    with_card: bool = True,
    with_dialog: bool = False,
) -> dict:
    """メモリー一覧 overlay where OCR splits `メモリー一覧` into `メモリーー` (84, 351) + `賢` (134, 351)."""
    els = [
        {"kind": "button", "box": [0.0889, 0.7135, 0.2444, 0.0583], "text": "メモリ"},
        {"kind": "button", "box": [0.3556, 0.7125, 0.2593, 0.0635], "text": "サポー カード"},
        {"kind": "text", "box": [0.7963, 0.8625, 0.1037, 0.0469], "text": "ガシャ"},
        {"kind": "text", "box": [0.4574, 0.926, 0.0852, 0.0187], "text": "ホーム"},
    ]
    if with_header:
        xs = (84, 134)
        for idx, txt in enumerate(header_texts):
            els.append({"kind": "text", "box": _box_centred(xs[min(idx, len(xs) - 1)], 351, 56, 26), "text": txt})
    if with_card:
        els.append({"kind": "text", "box": _box_centred(118, 488, 84, 28), "text": "メモリー"})
    if with_sibling:
        els.extend([
            {"kind": "button", "box": _box_centred(274, 466, 140, 60), "text": "HIF"},
            {"kind": "text", "box": _box_centred(274, 500, 88, 28), "text": "選抜試験"},
        ])
    if with_dialog:
        els.append({"kind": "dialog", "box": [0.1, 0.3, 0.8, 0.3], "text": "確認"})
    return {"ts": ts, "elements": els}


def test_is_memory_menu_overlay_handles_ocr_split_and_guards():
    assert inv.is_memory_menu_overlay(scene("idol-memory-menu"))
    split = _split_memory_menu_overlay_scene()
    assert inv.is_memory_menu_overlay(split)
    assert not inv.is_idol_tab(split)

    # Header alone (メモリーー + 賢, or 賢 alone) or sibling HIF/選抜試験 alone suffices
    assert inv.is_memory_menu_overlay(_split_memory_menu_overlay_scene(with_sibling=False))
    assert inv.is_memory_menu_overlay(_split_memory_menu_overlay_scene(with_sibling=False, header_texts=("賢",)))
    assert inv.is_memory_menu_overlay(_split_memory_menu_overlay_scene(with_header=False, with_sibling=True))

    # Reject when dialog open, when メモリー card is absent, or when neither header nor sibling is present
    assert not inv.is_memory_menu_overlay(_split_memory_menu_overlay_scene(with_dialog=True))
    assert not inv.is_memory_menu_overlay(_split_memory_menu_overlay_scene(with_card=False))
    assert not inv.is_memory_menu_overlay(_split_memory_menu_overlay_scene(with_header=False, with_sibling=False))

    # Reject unrelated screens
    assert not inv.is_memory_menu_overlay(_live_idol_tab_scene())
    assert not inv.is_memory_menu_overlay(_home_scene())
    assert not inv.is_memory_menu_overlay(scene("memory-list"))
    assert not inv.is_memory_menu_overlay(_memory_detail_scene())


def _run_scrape_memories_with_scenes(scenes: list[dict], tmp_path: Path, monkeypatch):
    queue = list(scenes)
    taps: list[tuple[str, str]] = []
    service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path), queue=[])

    async def read_scene(want, what="", timeout=12.0):
        assert queue, f"no more scenes while waiting for {what}"
        raw = queue.pop(0)
        service.scene_raw = raw
        return View.parse(raw)

    async def tap(el, why, point=None):
        taps.append((el.text, why))

    async def step(msg, level="info"):
        pass

    async def frame(box=None):
        return inv.np.zeros((inv.H, inv.W, 3), dtype=inv.np.uint8)

    async def noop_sweep(self, geom, visit, limit=0):
        return 0

    async def noop_go_home(self):
        pass

    monkeypatch.setattr(inv, "_filter_ring", lambda f: None)
    monkeypatch.setattr(inv.Scraper, "sweep", noop_sweep)
    monkeypatch.setattr(inv.Scraper, "go_home", noop_go_home)

    run = SimpleNamespace(
        service=service, args={"limit": "1"}, scene=read_scene, tap=tap, step=step, frame=frame, tapped_at=0.0,
    )
    asyncio.run(inv.scrape_memories(run))
    return taps


def test_scrape_memories_accepts_split_memory_menu_overlay(tmp_path, monkeypatch):
    idol = _live_idol_tab_scene(1.0)
    split_overlay = _split_memory_menu_overlay_scene(2.0)
    mem_list = {**scene("memory-list"), "ts": 3.0}
    # initial peek (idol) -> open_idol_tab peek (idol) -> tap メモリ -> wait overlay (split) -> tap メモリー -> list
    taps = _run_scrape_memories_with_scenes([idol, idol, split_overlay, mem_list], tmp_path, monkeypatch)
    assert taps == [
        ("メモリ", "open the memory menu"),
        ("メモリー", "open the memory list (the menu's left card)"),
    ]


@pytest.mark.parametrize("overlay_factory", [
    lambda: _split_memory_menu_overlay_scene(1.0),
    lambda: {**scene("idol-memory-menu"), "ts": 1.0},
])
def test_scrape_memories_starting_on_memory_menu_overlay_taps_card_directly(tmp_path, monkeypatch, overlay_factory):
    async def fail_open_idol_tab(self, need=None):
        raise AssertionError("open_idol_tab must be skipped when already on the メモリー一覧 overlay")

    monkeypatch.setattr(inv.Scraper, "open_idol_tab", fail_open_idol_tab)
    overlay = overlay_factory()
    mem_list = {**scene("memory-list"), "ts": 2.0}
    taps = _run_scrape_memories_with_scenes([overlay, mem_list], tmp_path, monkeypatch)
    assert taps == [("メモリー", "open the memory list (the menu's left card)")]


def _synthetic_list_canvas(seed: int = 7, height: int = 1600):
    rng = inv.np.random.default_rng(seed)
    canvas = inv.np.full((height, inv.W, 3), 245, dtype=inv.np.uint8)
    for row in range(12):
        y = 375 + row * 91
        if y + 86 >= height:
            break
        for cx0, cx1 in inv.MEMORY_LIST.cols:
            # Structured low-frequency art per tile (like real memory art, not white pixel noise).
            small = rng.integers(30, 215, size=(6, 10, 3), dtype=inv.np.uint8)
            tile = inv.cv2.resize(small, (cx1 - cx0, 86), interpolation=inv.cv2.INTER_LINEAR)
            canvas[y:y + 86, cx0:cx1] = tile
    return canvas


def _viewport_frame(canvas, geom: inv.ListGeom, offset: int):
    y0, y1 = geom.band
    frame = inv.np.full((inv.H, inv.W, 3), 245, dtype=inv.np.uint8)
    frame[y0:y1] = canvas[y0 + offset:y1 + offset]
    return frame


@pytest.mark.parametrize("dy", [0, 134, 173, 194, 210])
def test_measure_shift_tracks_memory_list_across_drag_and_overshoot(dy):
    canvas = _synthetic_list_canvas()
    before = _viewport_frame(canvas, inv.MEMORY_LIST, 0)
    after = _viewport_frame(canvas, inv.MEMORY_LIST, dy)
    assert inv.measure_shift(before, after, inv.MEMORY_LIST) == dy


def test_measure_shift_handles_mild_blur_and_rejects_unrelated_screen():
    canvas = _synthetic_list_canvas(seed=11)
    before = _viewport_frame(canvas, inv.MEMORY_LIST, 0)
    after = _viewport_frame(canvas, inv.MEMORY_LIST, 134)
    # Mild blur + noise simulates sub-pixel ScrollRect settling (correlation ~0.85-0.89).
    rng = inv.np.random.default_rng(99)
    blurred = inv.cv2.GaussianBlur(after, (5, 5), 1.4).astype(inv.np.int16)
    noisy = inv.np.clip(blurred + rng.integers(-28, 29, size=after.shape), 0, 255).astype(inv.np.uint8)
    dy = inv.measure_shift(before, noisy, inv.MEMORY_LIST)
    assert dy is not None and abs(dy - 134) <= 1

    # Completely different screen (left the list): must still fail safely with None.
    other = inv.np.full((inv.H, inv.W, 3), 40, dtype=inv.np.uint8)
    other[200:700, 60:480] = rng.integers(50, 200, size=(500, 420, 3), dtype=inv.np.uint8)
    assert inv.measure_shift(before, other, inv.MEMORY_LIST) is None


def test_sweep_scales_drag_to_band_and_retries_settle(tmp_path, monkeypatch):
    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    canvas = _synthetic_list_canvas(seed=5)
    f0 = _viewport_frame(canvas, inv.MEMORY_LIST, 0)
    f1 = _viewport_frame(canvas, inv.MEMORY_LIST, 134)
    transient = inv.np.full((inv.H, inv.W, 3), 30, dtype=inv.np.uint8)
    state = {"current": f0, "pending": []}
    drags: list[tuple[tuple[float, float], tuple[float, float]]] = []
    still_calls = 0

    async def get_frame(part=None):
        f = state["pending"].pop(0) if state["pending"] else state["current"]
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    async def drag(start, end, why, **kw):
        drags.append((start, end))
        if len(drags) == 1:
            # First post-drag frame is still mid-transition; retry settle sees f1.
            state["pending"] = [transient]
            state["current"] = f1

    async def still(region, hold=0.12, timeout=3.0, moved_from=None):
        nonlocal still_calls
        still_calls += 1
        cur = state["current"]
        return cur[region[1]:region[1] + region[3], region[0]:region[0] + region[2]]

    run = SimpleNamespace(
        service=SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path)),
        frame=get_frame,
        drag=drag,
        still=still,
    )
    sc = inv.Scraper(run)
    visited = []

    async def visit(tile, frame, n):
        visited.append((n, tile))

    count = asyncio.run(sc.sweep(inv.MEMORY_LIST, visit))
    # 6 tiles on f0 (rows 0-1) + 6 newly revealed tiles on f1 at offset=134 (rows 2-3) = 12
    assert count == len(visited) == 12
    # MEMORY_LIST band_h = 284 -> drag_px = 142 (half = 71 px, vs 180 px on SUPPORT_LIST)
    start, end = drags[0]
    drag_dy_px = (start[1] - end[1]) * (inv.H - 1)
    assert drag_dy_px == pytest.approx(142.0, abs=1.0)
    # First drag needed a second still() call to recover from the transient frame
    assert still_calls == len(drags) + 1


def test_sweep_fails_safely_when_screen_left_list(tmp_path, monkeypatch):
    from gk.agent.actions import Failed

    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    f0 = _viewport_frame(_synthetic_list_canvas(seed=1), inv.MEMORY_LIST, 0)
    other = inv.np.full((inv.H, inv.W, 3), 40, dtype=inv.np.uint8)
    state = {"current": f0}

    async def get_frame(part=None):
        f = state["current"]
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    async def drag(start, end, why, **kw):
        state["current"] = other

    async def still(region, hold=0.12, timeout=3.0, moved_from=None):
        cur = state["current"]
        return cur[region[1]:region[1] + region[3], region[0]:region[0] + region[2]]

    run = SimpleNamespace(
        service=SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path)),
        frame=get_frame,
        drag=drag,
        still=still,
    )
    sc = inv.Scraper(run)

    async def visit(tile, frame, n):
        pass

    with pytest.raises(Failed, match="lost track of the list while scrolling"):
        asyncio.run(sc.sweep(inv.MEMORY_LIST, visit))


def _c_rank_memory_detail_scene(ts: float = 40.0) -> dict:
    """Memory detail page matching the live #13 C-rank failed-read.json layout."""
    return {
        "ts": ts,
        "elements": [
            {"kind": "button", "box": [0.0315, 0.3271, 0.2426, 0.0385], "text": "メモリー合成"},
            {"kind": "button", "box": [0.2889, 0.3292, 0.3185, 0.0323], "text": "プロデュース振り返り"},
            {"kind": "button", "box": [0.6259, 0.3271, 0.2407, 0.0385], "text": "メモリー変換"},
            {"kind": "button", "box": [0.1315, 0.4667, 0.3667, 0.0396], "text": "プロデュース"},
            {"kind": "button", "box": [0.5019, 0.4635, 0.3722, 0.0458], "text": "ステージ"},
            {"kind": "text", "box": [0.1593, 0.3792, 0.1389, 0.0292], "text": "Agitato"},
            {"kind": "text", "box": [0.7222, 0.3885, 0.2352, 0.025], "text": "プロデュース履歴"},
            {"kind": "text", "box": [0.1593, 0.401, 0.2944, 0.0344], "text": "葛城リーリヤ"},
            {"kind": "text", "box": [0.0593, 0.5219, 0.3407, 0.024], "text": "獲得可能スキルカード"},
            {"kind": "text", "box": [0.0574, 0.7135, 0.1778, 0.0281], "text": "アビリティ"},
            {"kind": "text", "box": [0.2222, 0.7635, 0.5556, 0.0281], "text": "ボーカルパラメータボーナス+2.1％"},
            {"kind": "icon", "box": [0.3741, 0.925, 0.0815, 0.0458], "text": "back"},
            {"kind": "icon", "box": [0.0815, 0.925, 0.0778, 0.0458], "text": "home"},
        ],
    }


def _memory_list_scene(ts: float = 10.0) -> dict:
    return {**scene("memory-list"), "ts": ts}


def _stage_scene_with_back(name: str, ts: float) -> dict:
    base = scene(name)
    return {
        **base,
        "ts": ts,
        "elements": base["elements"] + [
            {"kind": "button", "box": [0.5019, 0.4635, 0.3722, 0.0458], "text": "ステージ"},
            {"kind": "text", "box": [0.0833, 0.6125, 0.1963, 0.024], "text": "スキルカード"},
            {"kind": "icon", "box": [0.3741, 0.925, 0.0815, 0.0458], "text": "back"},
        ],
    }


def _make_art_frame(seed: int) -> inv.np.ndarray:
    rng = inv.np.random.default_rng(seed)
    f = inv.np.full((inv.H, inv.W, 3), 240, dtype=inv.np.uint8)
    x, y, w, h = inv.ART_BOX
    small = rng.integers(20, 220, size=(8, 12, 3), dtype=inv.np.uint8)
    f[y:y + h, x:x + w] = inv.cv2.resize(small, (w, h), interpolation=inv.cv2.INTER_LINEAR)
    return f


def _run_memory_scrape_flow(
    tmp_path: Path,
    monkeypatch,
    *,
    scenes: list[dict],
    args: dict[str, str],
    frame_img: inv.np.ndarray,
    tile_index: int = 0,
):
    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(inv, "_filter_ring", lambda f: None)
    monkeypatch.setattr(inv, "is_selected", lambda f, t: False)

    queue = list(scenes)
    taps: list[tuple[str, str]] = []
    steps: list[str] = []
    service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path), queue=[])

    async def read_scene(want, what="", timeout=12.0):
        assert queue, f"no more scenes while waiting for {what}"
        raw = queue.pop(0)
        service.scene_raw = raw
        return View.parse(raw)

    async def tap(el, why, point=None):
        taps.append((el.text, why))

    async def step(msg, level="info"):
        steps.append(msg)

    async def frame(part=None):
        if part is not None:
            x, y, w, h = part
            return frame_img[y:y + h, x:x + w]
        return frame_img

    async def still(region, hold=0.12, timeout=3.0, moved_from=None):
        x, y, w, h = region
        return frame_img[y:y + h, x:x + w]

    async def wheel(x, y, delta):
        pass

    async def single_tile_sweep(self, geom, visit_fn, limit=0):
        await visit_fn((37, 375, 152, 86), frame_img, tile_index)
        return 1

    async def noop_go_home(self):
        pass

    monkeypatch.setattr(inv.Scraper, "sweep", single_tile_sweep)
    monkeypatch.setattr(inv.Scraper, "go_home", noop_go_home)
    monkeypatch.setattr(inv, "memory_record", lambda n, *a, **kw: {
        "idx": n, "rank": "C", "idol_name": "葛城リーリヤ", "stats": {"vo": 100, "da": 100, "vi": 100},
        "abilities": [], "cards": [], "items": [], "confidence": 0.99,
    })

    run = SimpleNamespace(
        service=service, args=args, scene=read_scene, tap=tap, step=step,
        frame=frame, still=still, wheel=wheel, tapped_at=0.0,
    )
    summary = asyncio.run(inv.scrape_memories(run))
    return summary, taps, steps


def test_fill_visit_does_not_double_tap_selected_tile_when_is_selected_false(tmp_path, monkeypatch):
    """Regression for #13: fill=1 selects tile once; visit must not re-tap メモリー tile."""
    root = tmp_path / "inventory"
    (root / "raw" / "memories").mkdir(parents=True)
    # Existing record #0 has completely different art, so tile #13 won't match.
    inv.cv2.imwrite(str(root / "raw" / "memories" / "000-page.jpg"), _make_art_frame(seed=1))
    (root / "memories.json").write_text(json.dumps({"memories": [{"idx": 0, "idol_name": "Old"}]}))

    overlay = _split_memory_menu_overlay_scene(1.0)
    mem_list = _memory_list_scene(2.0)
    detail = _c_rank_memory_detail_scene(3.0)
    st1 = _stage_scene_with_back("memory-stage", 4.0)
    st2 = _stage_scene_with_back("memory-stage-end", 5.0)
    scenes = [
        overlay,    # initial screen check
        mem_list,   # after tapping メモリー card -> list
        mem_list,   # fill_visit: after tapping tile -> list
        mem_list,   # visit(selected=True): read list before 詳細を見る
        detail,     # after tapping 詳細を見る -> p1
        detail,     # after wheel -> p2
        st1,        # after tapping ステージ -> s1
        st2,        # after wheel -> s2
        detail,     # back_to_list -> read on_page
        mem_list,   # after tapping back -> list
    ]
    _, taps, _ = _run_memory_scrape_flow(
        tmp_path, monkeypatch, scenes=scenes, args={"fill": "1"}, frame_img=_make_art_frame(seed=99),
        tile_index=12,
    )
    tile_taps = [t for t in taps if t[0] == "メモリー tile"]
    assert tile_taps == [("メモリー tile", "select memory #13")]
    assert ("詳細を見る", "open memory #913") in taps
    assert ("back", "back to the list") in taps


def test_visit_proceeds_directly_when_tile_tap_opens_memory_detail(tmp_path, monkeypatch):
    """If tapping an already-selected tile lands directly on the memory detail page, read it without timing out."""
    overlay = _split_memory_menu_overlay_scene(1.0)
    mem_list = _memory_list_scene(2.0)
    detail = _c_rank_memory_detail_scene(3.0)
    st1 = _stage_scene_with_back("memory-stage", 4.0)
    st2 = _stage_scene_with_back("memory-stage-end", 5.0)
    assert inv.is_memory_detail(detail)

    scenes = [
        overlay,    # initial screen check
        mem_list,   # after tapping メモリー card -> list
        detail,     # visit tapped already-selected tile -> landed directly on memory detail!
        detail,     # after wheel -> p2
        st1,        # after tapping ステージ -> s1
        st2,        # after wheel -> s2
        detail,     # back_to_list -> read on_page
        mem_list,   # after tapping back -> list
    ]
    _, taps, _ = _run_memory_scrape_flow(
        tmp_path, monkeypatch, scenes=scenes, args={"limit": "1"}, frame_img=_make_art_frame(seed=42),
    )
    assert ("メモリー tile", "select memory #1") in taps
    assert not any(label == "詳細を見る" for label, _ in taps)
    assert ("ステージ", "the ステージ tab") in taps
    assert ("back", "back to the list") in taps


def test_fill_visit_handles_tile_tap_opening_detail_for_unmatched_and_matched(tmp_path, monkeypatch):
    """In fill=1, if tapping a tile opens the detail page directly, unmatched reads it and matched backs out."""
    # Case 1: unmatched -> reads the already-open detail page directly without tapping 詳細を見る
    art_new = _make_art_frame(seed=77)
    root1 = tmp_path / "case_unmatched"
    (root1 / "inventory" / "raw" / "memories").mkdir(parents=True)
    inv.cv2.imwrite(str(root1 / "inventory" / "raw" / "memories" / "000-page.jpg"), _make_art_frame(seed=1))
    (root1 / "inventory" / "memories.json").write_text(json.dumps({"memories": [{"idx": 0, "idol_name": "Old"}]}))

    overlay = _split_memory_menu_overlay_scene(1.0)
    mem_list = _memory_list_scene(2.0)
    detail = _c_rank_memory_detail_scene(3.0)
    st1 = _stage_scene_with_back("memory-stage", 4.0)
    st2 = _stage_scene_with_back("memory-stage-end", 5.0)
    _, taps1, _ = _run_memory_scrape_flow(
        root1, monkeypatch,
        scenes=[overlay, mem_list, detail, detail, st1, st2, detail, mem_list],
        args={"fill": "1"}, frame_img=art_new,
    )
    assert [t for t in taps1 if t[0] == "メモリー tile"] == [("メモリー tile", "select memory #1")]
    assert not any(label == "詳細を見る" for label, _ in taps1)
    assert ("ステージ", "the ステージ tab") in taps1
    assert ("back", "back to the list") in taps1

    # Case 2: matched -> backs out to the list without reading the detail page
    art_same = _make_art_frame(seed=55)
    root2 = tmp_path / "case_matched"
    (root2 / "inventory" / "raw" / "memories").mkdir(parents=True)
    inv.cv2.imwrite(str(root2 / "inventory" / "raw" / "memories" / "000-page.jpg"), art_same)
    (root2 / "inventory" / "memories.json").write_text(json.dumps({"memories": [{"idx": 0, "idol_name": "Same"}]}))

    _, taps2, _ = _run_memory_scrape_flow(
        root2, monkeypatch,
        scenes=[overlay, mem_list, detail, mem_list],
        args={"fill": "1"}, frame_img=art_same,
    )
    assert [t for t in taps2 if t[0] == "メモリー tile"] == [("メモリー tile", "select memory #1")]
    assert not any(label == "詳細を見る" for label, _ in taps2)
    assert not any(label == "ステージ" for label, _ in taps2)
    assert ("back", "back to the list") in taps2


def test_memory_list_convert_icon_replay_and_fail_closed(tmp_path, monkeypatch):
    """Replay of `/tmp/mem_refresh_paused_scene.json`: `メモリー変換` detected as an icon (cy ≈ 790.03 < 795)
    must be masked via the `詳細を見る` anchor on a verified `メモリー` list, while non-list screens fail closed."""
    paused = scene("memory-list-convert-as-icon")
    conv = next(e for e in paused["elements"] if "メモリー変換" in (e.get("text") or ""))
    assert conv["kind"] == "icon"
    assert inv._centre(conv["box"])[1] < 795.0

    assert inv.is_memory_list(paused)
    assert pg.classify_danger(paused).dangerous
    masked = inv.mask_chrome(paused)
    assert not any("メモリー変換" in (e.get("text") or "") for e in masked["elements"])
    assert not pg.classify_danger(masked).dangerous

    # Tapping メモリー変換 stays strictly blocked even when masked
    sc, taps = _fake_scraper([paused], tmp_path)
    with pytest.raises(inv.Blocked):
        asyncio.run(sc.tap(paused, *inv._centre(conv["box"]), "メモリー変換", "must not tap convert"))
    assert taps == []

    # Fail-closed 1: dialog open over the paused memory list must NOT be masked
    dlg = {
        **paused,
        "elements": paused["elements"] + [
            {"kind": "dialog", "box": [0.08, 0.25, 0.84, 0.45], "text": "メモリー変換確認"},
        ],
    }
    assert not inv.is_memory_list(dlg)
    assert inv.mask_chrome(dlg) is dlg
    assert pg.classify_danger(inv.mask_chrome(dlg)).dangerous

    # Fail-closed 2: unrelated 「?」 screen with メモリー変換 at the exact same box (no 詳細を見る or no 所持数)
    # must NOT be masked and must abort Scraper.read()
    from gk.agent.actions import Failed

    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    for drop_word in ("詳細を見る", "所持数"):
        unrelated = {
            **paused,
            "elements": [e for e in paused["elements"] if drop_word not in (e.get("text") or "")],
        }
        assert not inv.is_memory_list(unrelated)
        assert pg.classify_danger(inv.mask_chrome(unrelated)).dangerous
        sc_bad, _ = _fake_scraper([unrelated, unrelated, unrelated], tmp_path)
        with pytest.raises(Failed, match=r"unexpected screen during the inventory scrape: 「\?」"):
            asyncio.run(sc_bad.read(what="the memory list"))

    # Fail-closed 3: oversized convert overlay overlapping 詳細を見る vertically must NOT be masked
    oversized = {
        **paused,
        "elements": [
            {**e, "box": [0.763, 0.65, 0.20, 0.22]} if "メモリー変換" in (e.get("text") or "") else e
            for e in paused["elements"]
        ],
    }
    assert pg.classify_danger(inv.mask_chrome(oversized)).dangerous


def test_scrape_memories_starting_on_scrolled_memory_list_recovers_via_menu_anchor(tmp_path, monkeypatch):
    """Starting `inventory-memories` when already parked on the scrolled `メモリー` list (no back/pill element,
    only bottom-right `menu` icon) bounces to Home via the menu anchor and re-enters at the top of the list."""
    async def _no_sleep(_):
        pass

    monkeypatch.setattr(inv.asyncio, "sleep", _no_sleep)
    paused = {**scene("memory-list-convert-as-icon"), "ts": 1.0}
    home = _home_scene(2.0, idol_label="イドル")
    idol = _live_idol_tab_scene(3.0)
    overlay = _split_memory_menu_overlay_scene(4.0)
    fresh_list = {**scene("memory-list"), "ts": 5.0}
    final_home = _home_scene(6.0, idol_label="イドル")

    # Full end-to-end scrape_memories with real Scraper.go_home:
    # initial read (paused) -> open_idol_tab read (paused, no back icon)
    # -> go_home read (paused, taps home via menu anchor) -> go_home read (home)
    # -> open_idol_tab read (home, taps イドル) -> open_idol_tab read (idol)
    # -> scrape_memories taps メモリ -> overlay -> taps メモリー -> fresh_list
    # -> finally go_home read (final_home)
    queue = [paused, paused, paused, home, home, idol, overlay, fresh_list, final_home]
    taps: list[tuple[str, str]] = []
    tap_points: list[tuple[float, float]] = []
    service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path), queue=[])

    async def read_scene(want, what="", timeout=12.0):
        assert queue, f"no more scenes while waiting for {what}"
        raw = queue.pop(0)
        service.scene_raw = raw
        return View.parse(raw)

    async def tap(el, why, point=None):
        taps.append((el.text, why))
        if point is not None:
            tap_points.append(point)

    async def step(msg, level="info"):
        pass

    async def frame(box=None):
        return inv.np.zeros((inv.H, inv.W, 3), dtype=inv.np.uint8)

    async def noop_sweep(self, geom, visit, limit=0):
        return 0

    monkeypatch.setattr(inv, "_filter_ring", lambda f: None)
    monkeypatch.setattr(inv.Scraper, "sweep", noop_sweep)
    run = SimpleNamespace(
        service=service, args={"limit": "1"}, scene=read_scene, tap=tap, step=step, frame=frame, tapped_at=0.0,
    )
    asyncio.run(inv.scrape_memories(run))
    assert taps == [
        ("home", "back to home (nav pill from menu anchor)"),
        ("イドル", "open the アイドル tab"),
        ("メモリ", "open the memory menu"),
        ("メモリー", "open the memory list (the menu's left card)"),
    ]
    # Verify the first tap's point came from the menu icon anchor (around cx=62.4, cy=911.0 on 540x960)
    hx = tap_points[0][0] * (inv.W - 1)
    hy = tap_points[0][1] * (inv.H - 1)
    assert 50 <= hx <= 75 and 900 <= hy <= 920


def test_scrape_memories_starting_on_memory_list_with_back_icon_reenters_from_idol_tab(tmp_path, monkeypatch):
    """Starting `inventory-memories` on the `メモリー` list with a `back` icon returns to アイドル tab and re-enters."""
    paused_with_back = {
        **scene("memory-list-convert-as-icon"),
        "ts": 1.0,
        "elements": scene("memory-list-convert-as-icon")["elements"] + [
            {"kind": "icon", "box": _box_centred(213, 912, 42, 42), "text": "back"},
        ],
    }
    idol = _live_idol_tab_scene(2.0)
    overlay = _split_memory_menu_overlay_scene(3.0)
    fresh_list = {**scene("memory-list"), "ts": 4.0}
    taps = _run_scrape_memories_with_scenes(
        [paused_with_back, paused_with_back, idol, overlay, fresh_list],
        tmp_path,
        monkeypatch,
    )
    assert taps == [
        ("back", "back from list to the アイドル tab"),
        ("メモリ", "open the memory menu"),
        ("メモリー", "open the memory list (the menu's left card)"),
    ]


