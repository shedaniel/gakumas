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
    resolve.use_resolver(None)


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


def test_merge_battle_items_rejects_idol_road_tower_items():
    """Wave 71C: Idol Road tower and Contest stage P-items must be rejected via masterdata IDs,
    while valid Produce P-items (including N-rarity Produce map items) are preserved."""
    catalog = [
        {"id": "pitem_01-3-030-1", "name": "最高にハッピーの源+", "plan": "センス", "rarity": "Ssr"},
        {"id": "pitem_00-0-013-0", "name": "きらめきリボン", "plan": "フリー", "rarity": "N"},
        {"id": "pitem_01-0-001-0-000", "name": "初星オブジェ（銀）", "plan": "センス", "rarity": "N"},
        {"id": "pitem_tower_001-exam_lesson_buff-1-stage_021-2", "name": "初星オブジェ（金）", "plan": "センス", "rarity": "N"},
        {"id": "pitem_00-0-004-0-000", "name": "初星バッチ（赤）", "plan": "フリー", "rarity": "N"},
    ]
    resolve.use_resolver(resolve.build_resolver({"item": catalog}))
    try:
        assert resolve.is_produce_legal_item("最高にハッピーの源+", plan="センス") is True
        assert resolve.is_produce_legal_item("きらめきリボン", plan="センス") is True
        assert resolve.is_produce_legal_item("初星オブジェ（銀）", plan="センス") is False
        assert resolve.is_produce_legal_item("初星オブジェ（金）", plan="センス") is False
        assert resolve.is_produce_legal_item("初星バッチ（赤）", plan="センス") is False

        rejected: list[str] = []
        out = produce._merge_battle_items(
            ["最高にハッピーの源+"],
            ["最高にハッピーの源+", "きらめきリボン", "初星オブジェ（銀）", "初星オブジェ（金）"],
            sig_item="最高にハッピーの源+",
            plan="センス",
            rejected_out=rejected,
        )
        assert out == ["最高にハッピーの源+", "きらめきリボン"]
        assert rejected == ["初星オブジェ（銀）", "初星オブジェ（金）"]

        # Fail-closed: an all-illegal incoming scan must not wipe valid existing items.
        rejected_all: list[str] = []
        kept = produce._merge_battle_items(
            ["最高にハッピーの源+", "きらめきリボン"],
            ["初星オブジェ（銀）"],
            sig_item="最高にハッピーの源+",
            plan="センス",
            rejected_out=rejected_all,
        )
        assert kept == ["最高にハッピーの源+", "きらめきリボン"]
        assert rejected_all == ["初星オブジェ（銀）"]

        # ProduceState.add_item also rejects non-produce stage items without poisoning state.
        st = produce.ProduceState(run_id="t-tower-guard", plan="センス")
        st.items = ["最高にハッピーの源+"]
        st.battle_items_verified = True
        st.add_item("初星オブジェ（銀）")
        assert st.items == ["最高にハッピーの源+"]
        assert st.battle_items_verified is True
    finally:
        resolve.use_resolver(None)


def test_run_battle_does_not_lock_battle_items_verified_when_tower_item_rejected(monkeypatch):
    """Wave 71C: `_run_battle_handoff` must keep `battle_items_verified = False` when a phantom tower item
    is filtered out of `battle_res['items']`, and lock `True` only on a clean legal scan."""
    import asyncio

    catalog = [
        {"id": "pitem_01-3-030-1", "name": "最高にハッピーの源+", "plan": "センス", "rarity": "Ssr"},
        {"id": "pitem_01-0-001-0-000", "name": "初星オブジェ（銀）", "plan": "センス", "rarity": "N"},
    ]
    resolve.use_resolver(resolve.build_resolver({"item": catalog}))
    try:
        steps: list[str] = []

        class StubRun:
            args: dict[str, str] = {}
            service = None

            async def step(self, msg: str, kind: str = "info") -> None:
                steps.append(msg)

        async def _battle_with_tower(_r, _think=1.0, **_kw):
            _r.battle_result = {
                "items": ["最高にハッピーの源+", "初星オブジェ（銀）"],
                "items_scanned": True,
                "items_skipped": False,
                "stamina": 20,
                "max_stamina": 35,
            }
            return "lesson done"

        async def _battle_clean(_r, _think=1.0, **_kw):
            _r.battle_result = {
                "items": ["最高にハッピーの源+"],
                "items_scanned": True,
                "items_skipped": False,
                "stamina": 20,
                "max_stamina": 35,
            }
            return "lesson done"

        st = produce.ProduceState(run_id="t-verify-guard", plan="センス", week=12)
        st.items = ["最高にハッピーの源+"]
        st._applied_sig_item = "最高にハッピーの源+"
        st.battle_items_verified = True

        monkeypatch.setattr(road, "play_battle", _battle_with_tower)
        asyncio.run(produce._run_battle_handoff(StubRun(), st, is_lesson=True))
        assert st.items == ["最高にハッピーの源+"]
        assert st.battle_items_verified is False
        assert any("rejected non-produce battle P-item(s): 初星オブジェ（銀）" in s for s in steps)

        monkeypatch.setattr(road, "play_battle", _battle_clean)
        asyncio.run(produce._run_battle_handoff(StubRun(), st, is_lesson=True))
        assert st.items == ["最高にハッピーの源+"]
        assert st.battle_items_verified is True
    finally:
        resolve.use_resolver(None)


def test_road_produce_item_guards_drop_non_produce_tower_items():
    """Wave 78H (Bug 2): road.py Produce battle item resolution (`drop_non_produce_items`,
    `merge_spec_items`, `_spec_verified_items`) must reject non-produce Idol Road / Contest
    tower P-items (`初星オブジェ（銀）`, `初星バッチ（赤）`) while preserving Idol Road mode
    (`battle_spec=None`) and all legal Produce items."""
    catalog = [
        {"id": "pitem_01-3-030-1", "name": "なにかが変わる予感", "plan": "センス", "rarity": "Ssr"},
        {"id": "pitem_s_card-3-0064", "name": "包まれるやさしさ", "plan": "センス", "rarity": "Ssr"},
        {"id": "pitem_01-0-001-0-000", "name": "初星オブジェ（銀）", "plan": "センス", "rarity": "N"},
        {"id": "pitem_00-0-004-0-000", "name": "初星バッチ（赤）", "plan": "フリー", "rarity": "N"},
    ]
    resolve.use_resolver(resolve.build_resolver({"item": catalog}))
    try:
        items = {
            "なにかが変わる予感": "試験・ステージ開始後、メタモルフォーゼ（支度）集中+1（試験・ステージ内1回）",
            "包まれるやさしさ": "【ビジュアルターンのみ】ターン開始時、好調が10ターン以上の場合、絶好調4ターン元気+10（試験・ステージ内1回）",
            "初星オブジェ（銀）": "8ターン目開始時、集中2倍（試験・ステージ内1回）",
            "初星バッチ（赤）": "ターン開始時、集中+1",
        }
        dropped = road.drop_non_produce_items(items, plan="センス")
        assert list(dropped) == ["初星オブジェ（銀）", "初星バッチ（赤）"]
        assert list(items) == ["なにかが変わる予感", "包まれるやさしさ"]

        # merge_spec_items skips non-produce tower items when battle_spec is present (Produce mode)
        prod_items: dict[str, str] = {}
        road.merge_spec_items(
            prod_items,
            battle_spec={
                "plan": "センス",
                "items": {
                    "なにかが変わる予感": "試験・ステージ開始後、メタモルフォーゼ（支度）集中+1（試験・ステージ内1回）",
                    "初星オブジェ（銀）": "8ターン目開始時、集中2倍（試験・ステージ内1回）",
                },
            },
        )
        assert list(prod_items) == ["なにかが変わる予感"]

        # Idol Road mode (battle_spec=None) keeps tower stage items intact
        tower_items: dict[str, str] = {}
        road.merge_spec_items(
            tower_items,
            battle_spec=None,
            passed_items={"初星オブジェ（銀）": "8ターン目開始時、集中2倍（試験・ステージ内1回）"},
        )
        assert list(tower_items) == ["初星オブジェ(銀)"]

        # _spec_verified_items filters out non-produce tower items and fails closed if none remain
        verified = road._spec_verified_items(
            {
                "plan": "センス",
                "items_verified": True,
                "items": {
                    "なにかが変わる予感": "試験・ステージ開始後、メタモルフォーゼ（支度）集中+1（試験・ステージ内1回）",
                    "初星オブジェ（銀）": "8ターン目開始時、集中2倍（試験・ステージ内1回）",
                },
            }
        )
        assert verified == {
            "なにかが変わる予感": "試験・ステージ開始後、メタモルフォーゼ(支度)集中+1(試験・ステージ内1回)"
        }
        assert (
            road._spec_verified_items(
                {
                    "plan": "センス",
                    "items_verified": True,
                    "items": {"初星オブジェ（銀）": "8ターン目開始時、集中2倍（試験・ステージ内1回）"},
                }
            )
            is None
        )
    finally:
        resolve.use_resolver(None)
