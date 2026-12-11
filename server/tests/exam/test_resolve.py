"""gk.exam.resolve: OCR reads snapped to a (hand-made) masterdata catalog through Rust `PyMasterResolver`."""
import pytest

from gk.exam import _rust, resolve

try:
    _rust.load().PyMasterResolver
except Exception:  # noqa: BLE001
    pytest.skip("gk_py with PyMasterResolver not built (cargo build --release -p gk-py)", allow_module_level=True)

DROP_BASIC = "名前に「基本」を含むスキルカードを除外に移動"
# Hand-typed from the in-game P-item list (what the screen shows), not copied from masterdata.
ITEMS = [
    {"id": "it-kisho", "name": "はつぼし記章", "plan": "フリー", "rarity": "Ssr",
     "desc": f"レッスン開始時、スキルカード（R以上）が21枚以上の場合、体力回復7{DROP_BASIC}"},
    {"id": "it-medal-or", "name": "はつぼしメダル（橙）", "plan": "センス", "rarity": "Ssr",
     "desc": f"レッスン開始時、スキルカード（R以上）が21枚以上の場合、好調5ターン{DROP_BASIC}"},
    {"id": "it-pumpkin", "name": "王子様隠しかぼちゃ", "plan": "センス", "rarity": "Sr",
     "desc": "好調効果のスキルカード強化時、ダンスが700以上の場合、ダンス上昇+20Pポイント+10（プロデュース中3回）"},
    {"id": "it-talent", "name": "天性の才能", "plan": "センス", "rarity": "Ssr",
     "desc": "スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇"},
    {"id": "it-album", "name": "仲良しアルバム", "plan": "フリー", "rarity": "Sr",
     "desc": "活動支給・差し入れ選択時、ボーカルが400以上の場合、ボーカル上昇+20体力回復3（プロデュース中2回）"},
    {"id": "it-hanky", "name": "紳士風ハンカチーフ", "plan": "フリー", "rarity": "R",
     "desc": "ターン開始後、好調状態の場合、集中+1（レッスン内2回）"},
    {"id": "it-hanky+", "name": "紳士風ハンカチーフ+", "plan": "フリー", "rarity": "R",
     "desc": "ターン開始後、好調状態の場合、集中+2（レッスン内2回）"},
]
DRINKS = [
    {"id": "d-coffee", "name": "アイスコーヒー", "plan": "センス", "rarity": "R", "desc": "好調2ターン"},
    {"id": "d-water", "name": "初星水", "plan": "フリー", "rarity": "R", "desc": "パラメータ+10"},
]
CARDS = [
    {"id": "c-appeal", "name": "アピールの基本", "plan": "フリー", "rarity": "N", "desc": "パラメータ+9"},
    {"id": "c-appeal+", "name": "アピールの基本+", "plan": "フリー", "rarity": "N", "desc": "パラメータ+14"},
]


@pytest.fixture
def fixture_resolver():
    r = resolve.build_resolver({"item": ITEMS, "drink": DRINKS, "card": CARDS})
    resolve.use_resolver(r)
    yield r
    resolve.use_resolver(None)


def test_misread_name_snaps_to_canonical(fixture_resolver):
    res = resolve.resolve("item", "王子様隠しかほちや")
    assert res["id"] == "it-pumpkin" and res["name"] == "王子様隠しかぼちゃ"
    assert res["confidence"] > 0.9 and not res["low_confidence"]
    assert resolve.canonical("drink", "アイスコーヒ一") == "アイスコーヒー"
    assert resolve.canonical("card", "アピールの基本＋") == "アピールの基本+"


def test_last_battle_spec_item_list_is_cleaned(fixture_resolver):
    read = ["天性の才能", "王子様隠しかぼちゃ", "仲良しアルバム", "はつぼし記章",
            "名前に「基本」を含むスドを除", "名前に「基本」を含むスカドを除", "王子様隠しかほちや"]
    assert resolve.canonical_list("item", read, plan="センス") == [
        "天性の才能", "王子様隠しかぼちゃ", "仲良しアルバム", "はつぼし記章"]


def test_snap_items_uses_master_text_and_drops_tail_lines(fixture_resolver):
    # The P-item texts of 葛城リーリヤ【Agitato】's final (OCR dropped characters, a wrapped tail kept as an item).
    read = {
        "天性の才能": "スルド使用後、手札の眠気が1枚以上の場合、好調の30%分スア上昇",
        "王子様隠しかほちや": "好調効果のスルド強化時、ダンスが700以上の場合、ダンス上昇+20Pポイント+10(プロデュース中3回)",
        "はつぼし記章": "試・ステー開始時、スルカード(R以上)が21枚以上の場合、体力回復7",
        "名前に「基本」を含むスドを除": "外に移動",
    }
    out = resolve.snap_items(read, plan="センス")
    assert list(out.items) == ["天性の才能", "王子様隠しかぼちゃ", "はつぼし記章"]
    assert out.items["天性の才能"] == "スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇"
    assert out.items["はつぼし記章"].startswith("試験・ステージ開始時、スキルカード（R以上）")
    assert out.items["はつぼし記章"].endswith(DROP_BASIC)
    assert out.resolutions["王子様隠しかぼちゃ"]["id"] == "it-pumpkin"
    assert any("description line" in n for n in out.notes)
    assert not out.low


def test_snap_items_dedupes_and_keeps_upgraded(fixture_resolver):
    out = resolve.snap_items({"紳士風ハンカチーフ": "", "紳士風ハンカチーフ+": ""})
    assert list(out.items) == ["紳士風ハンカチーフ+"]


def test_low_confidence_reads_are_reported_but_still_snapped(fixture_resolver):
    out = resolve.snap_items({"ゑゑゑゑ": ""})
    assert len(out.items) == 1 and out.low


def test_without_master_reads_pass_through():
    resolve.use_resolver(False)
    try:
        out = resolve.snap_items({"王子様隠しかほちや": "x"})
        assert out.items == {"王子様隠しかほちや": "x"}
        assert resolve.canonical_list("item", ["a", "b"]) == ["a", "b"]
        assert resolve.canonical("card", "abc") == "abc"
    finally:
        resolve.use_resolver(None)


@pytest.mark.parametrize(("text", "map_only"), [
    ("好調効果のスキルカード強化時、ダンスが700以上の場合、ダンス上昇+20Pポイント+10（プロデュース中3回）", True),
    ("活動支給・差し入れ選択時、ボーカルが400以上の場合、ボーカル上昇+20体力回復3（プロデュース中2回）", True),
    ("授業・営業終了時、ビジュアル上昇+15体力回復2", True),
    ("スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇", False),
    (f"試験・ステージ開始時、スキルカード（R以上）が21枚以上の場合、体力回復7{DROP_BASIC}", False),
    ("", False),
])
def test_is_map_only(text, map_only):
    assert resolve.is_map_only(text) is map_only


def test_support_and_memory_catalogs_with_plan_and_rarity_constraints():
    r = resolve.build_resolver({
        "support": [
            {"id": "s-a", "name": "可愛いと可愛いで可愛い！", "plan": "フリー", "rarity": "SSR"},
            {"id": "s-b", "name": "いめーじとれーにんぐ", "plan": "フリー", "rarity": "R"},
            {"id": "s-c", "name": "朝のランニング", "plan": "センス", "rarity": "SR"},
        ],
        "memory_ability": [{"id": "m-a", "name": "ダンスレッスン終了時、30%の確率で体力回復4", "plan": "フリー", "rarity": "R"}],
        "memory": [{"id": "g-1", "name": "初めてのライブ", "plan": "ロジック", "rarity": "D"}],
    })
    resolve.use_resolver(r)
    try:
        assert resolve.resolve("support", "可愛いと可愛い可愛い")["id"] == "s-a"
        assert resolve.resolve("support", "朝のランニンク", rarities=["SR"])["id"] == "s-c"
        assert resolve.resolve("memory", "初めてのライブ", plan="ロジック")["id"] == "g-1"
        assert resolve.resolve("memory_ability", "ダンスレッスン終了時、30%の確率で体力回復4")["id"] == "m-a"
    finally:
        resolve.use_resolver(None)


def test_real_extract_resolves_a_known_support_card():
    d = resolve.master.master_dir()
    if not (d / "supports.json").is_file():
        pytest.skip("no supports.json (run tools/exam/masterdata.py)")
    res = resolve.resolve("support", "可愛いと可愛いて可愛い！", rarities=["SSR"])
    assert res and res["id"] == "s_card-3-0010" and res["rarity"] == "SSR"
