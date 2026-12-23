import asyncio
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import produce, supply
from gk.agent.scene import El, View


def screen():
    return View([El("button", (.7352, .0167, .2222, .1104), "950 審查基準", "secondary"),
                 El("text", (.0981, .0292, .1185, .0208), "活動支給"),
                 El("text", (.45, .0385, .1611, .0312), "23/36"), El("text", (.5093, .0719, .1, .0312), "270")], 1)


def test_real_two_gift_screen_and_detector_translation():
    path = Path(__file__).resolve().parents[3] / "data/shots/produce/45_week13_katsudo_shikyu.jpg"
    if not path.exists():
        pytest.skip("requires saved W13 supply frame")
    f = cv2.imread(str(path))
    v = screen()
    box = supply.chest(f, v, "活動支給")
    assert box and any(abs(box.centre[0]*540-x)<5 and abs(box.centre[1]*960-y)<5
                       for x, y in ((271, 550), (332, 745)))
    shifted = supply.chest(np.roll(f, (-27, 11), axis=(0, 1)), v, "活動支給")
    assert shifted.centre == pytest.approx((box.centre[0]+11/540, box.centre[1]-27/960))
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f))
    report = asyncio.run(produce._scout_live_scene(r, v, produce.ProduceState(run_id="test"), 1, produce.ProduceGuard()))
    assert report["planned_tap"]["point"] == list(box.centre)
    assert produce._anchored_tap(v, report["planned_tap"])


def test_title_without_chest_cannot_advance_or_accept_an_overlay():
    v = screen()
    f = np.zeros((960, 540, 3), np.uint8)
    assert not supply.chest(f, v, "活動支給")
    template = next((Path(supply.__file__).parent / "refs/rewards").glob("*.png"))
    f[395:475, 155:251] = cv2.imread(str(template))
    assert supply.chest(f, v, "活動支給")
    for el in (El("button", (.4, .5, .3, .1), "受け取る", "primary"),
               El("text", (.4, .5, .3, .1), "Pドリンク獲得"), El("dialog", (.1, .2, .7, .5), "")):
        assert not supply.chest(f, View(v.elements+[el], 2), "活動支給")


def test_spaced_stamina_ocr_still_detects_supply_chest():
    v = View([
        El("button", (.7333, .0, .2222, .126), "審査基準 950", "secondary"),
        El("text", (.0963, .0281, .1204, .0208), "活動支給"),
        El("text", (.4537, .0396, .1574, .0281), "27 /45"),
        El("text", (.5074, .0719, .1019, .0312), "280"),
    ], 1)
    assert supply.supply_screen(v, "活動支給")
    f = np.zeros((960, 540, 3), np.uint8)
    assert supply.chest(f, v, "活動支給") is None
    gold = cv2.imread(str(Path(supply.__file__).parent / "refs/rewards/supply-gold.png"))
    f[508:588, 221:317] = gold
    box = supply.chest(f, v, "活動支給")
    assert box is not None
    assert box.text == "支給ボックス"
    assert box.centre == pytest.approx(((221 + 48) / 540, (508 + 40) / 960))
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f))
    guard = produce.ProduceGuard()
    report = asyncio.run(produce._scout_live_scene(r, v, produce.ProduceState(run_id="test"), 1, guard))
    assert report["screen"] == "popup_reward"
    assert report["planned_tap"]["label"] == "支給ボックス"
    assert report["planned_tap"]["point"] == list(box.centre)
    assert produce._anchored_tap(v, report["planned_tap"])
    verdict = guard.check_tap(v, report["planned_tap"]["label"], report["planned_tap"]["reason"])
    assert verdict["decision"] == "allow"


def test_drink_titles_and_effects_use_ocr_norm():
    title_coffee = El("text", (0.30, 0.66, 0.35, 0.03), "アイスコー")
    title_alias = El("text", (0.30, 0.66, 0.35, 0.03), "アイスコーヒ一")
    title_prefixed = El("text", (0.30, 0.66, 0.35, 0.03), "近リカバリドリンク")
    title_icon = El("text", (0.30, 0.66, 0.35, 0.03), "©リカバリドリンク")
    title_aojiru = El("text", (0.30, 0.66, 0.35, 0.03), "硚初星スペシャル青汁")
    title_aojiru_x = El("text", (0.30, 0.66, 0.35, 0.03), "硚初星スペシャル青汁X")
    title_ambiguous = El("text", (0.30, 0.66, 0.20, 0.03), "初星")

    assert [name for _, name in supply.drink_titles([title_coffee], [])] == ["アイスコーヒー"]
    assert [name for _, name in supply.drink_titles([title_alias], [])] == ["アイスコーヒー"]
    assert [name for _, name in supply.drink_titles([title_prefixed], [])] == ["リカバリドリンク"]
    assert [name for _, name in supply.drink_titles([title_icon], [])] == ["リカバリドリンク"]
    assert [name for _, name in supply.drink_titles([title_aojiru], [])] == ["初星スペシャル青汁"]
    assert [name for _, name in supply.drink_titles([title_aojiru_x], [])] == ["初星スペシャル青汁X"]
    assert list(supply.drink_titles([title_ambiguous], [])) == []

    # Inline stat-icon glyphs ('M', '😂') are ignored between drink effect fragments.
    title = El("text", (0.32, 0.66, 0.36, 0.04), "厳選初星マキアート")
    els = [
        El("text", (0.115, 0.712, 0.324, 0.027), "以降、ターン終了時、"),
        El("text", (0.450, 0.712, 0.055, 0.027), "M"),
        El("text", (0.509, 0.713, 0.124, 0.026), "集中+1"),
    ]
    assert supply.drink_effects(els, title, ["以降、ターン終了時、集中+1"])
    assert not supply.drink_effects(els, title, ["以降、ターン終了時、集中+2"])

    # Multi-line drink source_text merged into a single secondary description button (with 1-char trailing OCR clip).
    title_kanpo = El("button", (0.1056, 0.6594, 0.7889, 0.0448), "ザパワフル漢方ドリンク", "primary")
    assert [name for _, name in supply.drink_titles([title_kanpo], [])] == ["パワフル漢方ドリンク"]
    desc_kanpo = [
        El(
            "button",
            (0.0981, 0.7042, 0.8019, 0.099),
            "山札か捨札にあるアイドル固有スキルカード1枚を 手札に移動 消費体力減少3ター",
            "secondary",
        ),
        El("text", (0.3333, 0.8052, 0.0241, 0.0083), "9"),
    ]
    assert supply.drink_effects(
        desc_kanpo,
        title_kanpo,
        ["山札か捨札にあるアイドル固有スキルカード1枚を手札に移動", "消費体力減少3ターン"],
    )
    assert not supply.drink_effects(
        desc_kanpo,
        title_kanpo,
        ["山札か捨札にあるアイドル固有スキルカード1枚を手札に移動", "消費体力減少2ターン"],
    )
