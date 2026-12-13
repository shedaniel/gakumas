"""End-to-end P-item compiler regressions. No game connection required."""
import json

import pytest

from gk.exam import _rust, compiler, resolve, rulelang, stage

ALBUM = ["活動支給・差し入れ選択時、ボーカルが400以上の場合、", "ボーカル上昇+20", "体力回復3", "（プロデュース中2回）"]


@pytest.mark.parametrize("text", [
    ALBUM, "".join(ALBUM), "？" + ALBUM[0] + "ボーカル上昇＋２０・体力回復３(プロデュース中２回)",
])
def test_album_separate_from_battle(text):
    item = compiler.compile_item({"effects": text})
    assert item["status"] == "ok" and not item["rules"]
    spec = item["item_spec"]
    assert spec["map_trigger"] and spec["event"] == "活動支給・差し入れ選択時"
    assert spec["limit"] == 2 and spec["limit_scope"] == "produce"
    assert spec["condition"] == dict(field="ボーカル", cmp="ge", value=400, text="ボーカルが400以上")
    assert [(e["op"], e["target"], e["amount"]) for e in spec["effects"]] == [
        ("stat", "ボーカル", 20), ("heal", "hp", 3)]
    config = compiler.compile_stage({"items": [text]})
    assert config["rules"]["items"] == [[]] and not config["rules"]["partial"]
    assert stage.stage_items(config)[0]["name"] == "仲良しアルバム"
    assert rulelang.item_db()["仲良しアルバム"]["item_spec"] == spec


def test_decoration_without_master_limit_does_not_invent_one():
    text = "？活動支給・差し入れ選択時、ボーカルが400以上の場合、ボーカル上昇+20・体力回復3"
    projection = json.loads(_rust.load().parse_p_item(text))["map"]
    assert projection["on"] == "present" and projection["max_count"] == 0
    assert projection["gains"] == [20, 0, 0] and projection["stamina"] == 3
    assert projection["stat_min"] == [0, 400]


@pytest.mark.parametrize("tail", ["未知+3", "（プロデュース中x回）", "（プロデュース中2回）未知+3"])
def test_unknown_tail_stays_visible(tail):
    text = "".join(ALBUM[:-1]) + tail
    assert not resolve.is_map_only(text)
    item = compiler.compile_item({"effects": text})
    assert item["status"] == "partial" and "item_spec" not in item
    assert compiler.compile_stage({"items": [text]})["rules"]["partial"]


def test_mixed_bonus_is_not_an_unconditional_battle_buff():
    text = "活動支給終了時、集中関係のスキルカードを選択して獲得以降の試験開始時のみ、パラメータ上昇量増加5%集中+3ライバルのスコアが5%増加（プロデュース中3回）"
    assert not resolve.is_map_only(text)
    item = compiler.compile_item({"effects": text})
    assert item["status"] == "partial" and not item["rules"]
    spec = item["item_spec"]
    assert spec["domain"] == "mixed" and not spec["map_trigger"]
    assert [e.get("timing") for e in spec["effects"]] == [None, "以降の試験開始時のみ", "以降の試験開始時のみ", None]


def test_upgrade_and_stance_level_are_independent():
    for name, amount in [("夏を編んだ影", 35), ("夏を編んだ影+", 60)]:
        item = rulelang.item_db()[name]
        assert item["upgraded"] == name.endswith("+")
        spec = item["item_spec"]
        assert spec["domain"] == "battle" and spec["condition"]["value"] == 2
        assert spec["effects"][0]["amount"] == amount
        assert spec["effects"][1]["timing"] == "次のターン"
        assert item["status"] == "partial"  # the full battle rule does not execute yet


def test_tenth_turn_is_not_a_glued_ocr_header():
    item = compiler.compile_item({"effects": ["10ターン目開始時、", "好調10ターン", "絶好調3ターン", "（レッスン内1回）"]})
    assert item["status"] == "ok"
    assert item["rules"][0]["cond"] == {"test": "turn_eq", "value": 10}


def test_agitato_equipped_items_use_three_different_execution_paths():
    db = rulelang.item_db()
    for name in ["はつぼしメダル（橙）", "天性の才能", "星のリトルプリンス"]:
        assert db[name]["status"] == "ok" and db[name]["rules"] and "item_spec" not in db[name]
    for name in ["仲良しアルバム", "ピークタイムフラッグ", "とうちょーのきろく"]:
        assert db[name]["item_spec"]["map_trigger"]
    for name, path in [("はつぼし手鏡（紫）", "school"), ("初星名刺ケース（橙）", "every3"),
                       ("メイクアップミラー", "deck"), ("ビジュアルの教科書", "textbook")]:
        item = db[name]
        assert item["status"] == "ok"
        assert item["item_spec"]["challenge_path"] == path
        assert not item["item_spec"]["map_trigger"]
        if path in ("school", "every3"):
            cold = compiler.compile_stage({"items": [item["source_text"]]})
            assert "発動履歴なし" in cold["rules"]["partial"][0]
    assert db["はつぼし手鏡（緑）"]["status"] == "partial"
    assert db["初星ネクタイ（橙）"]["status"] == "partial"


def test_changed_challenge_effect_does_not_inherit_support():
    original = rulelang.item_db()["メイクアップミラー"]
    text = "".join(original["source_text"]).replace("上昇+15", "上昇+30")
    changed = compiler.compile_item({"name": "メイクアップミラー", "effects": text})
    assert changed["status"] == "partial"
    assert "challenge_path" not in changed["item_spec"]


@pytest.mark.parametrize("name,event,stat,floor,limit,hp,points", [
    ("美鈴からの贈り物", "lesson_end", 0, 400, 0, 0, 0),
    ("誓いの花びら", "lesson_end", 2, 400, 0, 0, 0),
    ("ほっこりはんぶんこ", "shop_start", 1, 700, 1, 0, 50),
    ("おとものミミズク", "present", 2, 700, 2, 4, 0),
])
def test_permanent_random_upgrade(name, event, stat, floor, limit, hp, points):
    item = rulelang.item_db()[name]
    text = "".join(item["source_text"])
    trigger = json.loads(_rust.load().parse_p_item(text))["map"]
    assert trigger["on"] == event and trigger["stat_min"] == [stat, floor]
    if event == "lesson_end":
        assert trigger["stat"] == stat and trigger["sp"] is True
    assert trigger["random_upgrade"] and trigger["max_count"] == limit
    assert (trigger["stamina"], trigger["p_points"]) == (hp, points)
    assert item["status"] == "ok" and item["item_spec"]["map_trigger"]
    rules = compiler.compile_stage({"items": [text]})["rules"]
    assert rules["items"] == [[]] and not rules["partial"]


@pytest.mark.parametrize("name", ["ギャルめいきんぐ！", "嚙み締めたタオル", "おもてなしの気持ち",
                                   "過激め？チョイス", "N.I.Aスマホリング", "お掃除の成果", "初星ハット（紫）"])
def test_unsupported_upgrade_conditions_or_other_rewards_stay_partial(name):
    item = rulelang.item_db()[name]
    assert item["status"] == "partial" and not item["item_spec"]["map_trigger"]
    assert compiler.compile_stage({"items": [item["source_text"]]})["rules"]["partial"]
