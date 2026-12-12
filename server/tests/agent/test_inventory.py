"""Inventory scrape parsers on real /api/scene reads (fixtures/inventory/; docs/architecture.md, Inventory scrape)."""
import json
from pathlib import Path

import pytest

from gk.agent import inventory as inv
from gk.agent import produce_guard as pg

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
