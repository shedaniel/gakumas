"""OCR names entering the produce state and the battle item list go through gk.exam.resolve."""
import pytest

from gk.agent import produce, road
from gk.exam import _rust, resolve

try:
    _rust.load().PyMasterResolver
except Exception:  # noqa: BLE001
    pytest.skip("gk_py with PyMasterResolver not built (cargo build --release -p gk-py)", allow_module_level=True)

ITEMS = [
    {"id": "it-kisho", "name": "はつぼし記章", "plan": "フリー",
     "desc": "レッスン開始時、スキルカード（R以上）が21枚以上の場合、体力回復7名前に「基本」を含むスキルカードを除外に移動"},
    {"id": "it-pumpkin", "name": "王子様隠しかぼちゃ", "plan": "センス",
     "desc": "好調効果のスキルカード強化時、ダンスが700以上の場合、ダンス上昇+20Pポイント+10（プロデュース中3回）"},
    {"id": "it-talent", "name": "天性の才能", "plan": "センス",
     "desc": "スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇"},
    {"id": "it-hanky", "name": "紳士風ハンカチーフ", "plan": "フリー", "desc": "ターン開始後、好調状態の場合、集中+1"},
    {"id": "it-hanky+", "name": "紳士風ハンカチーフ+", "plan": "フリー", "desc": "ターン開始後、好調状態の場合、集中+2"},
]
DRINKS = [{"id": "d-coffee", "name": "アイスコーヒー", "plan": "センス", "desc": "好調2ターン"}]


@pytest.fixture
def snapping():
    resolve.use_resolver(resolve.build_resolver({"item": ITEMS, "drink": DRINKS}))
    yield
    resolve.use_resolver(False)


def test_add_item_snaps_and_dedupes(snapping):
    st = produce.ProduceState(run_id="t-resolve", plan="センス")
    st.items = []
    st.add_item("王子様隠しかぼちゃ")
    st.add_item("王子様隠しかほちや")
    st.add_item("名前に「基本」を含むスドを除")
    st.add_item("紳士風ハンカチーフ")
    st.add_item("紳士風ハンカチーフ+")
    # the description line alone (no はつぼし記章 listed yet) resolves to the item it describes
    assert st.items == ["王子様隠しかぼちゃ", "はつぼし記章", "紳士風ハンカチーフ+"]


def test_merge_battle_items_snaps_read_list(snapping):
    out = produce._merge_battle_items(
        ["天性の才能"],
        ["天性の才能", "王子様隠しかぼちゃ", "はつぼし記章", "名前に「基本」を含むスドを除", "王子様隠しかほちや"],
        plan="センス",
    )
    assert out == ["天性の才能", "王子様隠しかぼちゃ", "はつぼし記章"]


def test_split_map_items_leaves_battle_items():
    items = {
        "天性の才能": "スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇",
        "王子様隠しかぼちゃ": "好調効果のスキルカード強化時、ダンスが700以上の場合、ダンス上昇+20Pポイント+10（プロデュース中3回）",
    }
    moved = road.split_map_items(items)
    assert list(moved) == ["王子様隠しかぼちゃ"]
    assert list(items) == ["天性の才能"]


def test_battle_plan_only_from_spec():
    assert road.battle_plan({"plan": "センス"}) == "センス"
    assert road.battle_plan(None) is None
