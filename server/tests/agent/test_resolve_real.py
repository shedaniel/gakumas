"""Name resolution against the REAL master extract (`$GK_DATA/master`): one canonical spelling per card from
OCR read to deck, picker and battle spec. Skipped without the extract (gakumasu-diff data is never committed)."""
import pytest

from gk.agent import produce
from gk.agent.scene import El, View
from gk.exam import _rust, resolve, rulelang

try:
    _rust.load().PyMasterResolver
except Exception:  # noqa: BLE001
    pytest.skip("gk_py with PyMasterResolver not built (cargo build --release -p gk-py)", allow_module_level=True)


@pytest.fixture(autouse=True)
def real_master():
    resolve.use_resolver(None)
    if resolve.resolver() is None:
        pytest.skip("no master extract under $GK_DATA/master")


def _view(*names: str, title: str = "スキルカード強化", prompt: str = "強化するスキルカードを選択") -> View:
    els = [El(kind="text", box=(0.1, 0.05, 0.3, 0.05), text=title),
           El(kind="text", box=(0.1, 0.12, 0.3, 0.05), text=prompt)]
    for i, n in enumerate(names):
        els.append(El(kind="button", box=(0.1 + 0.4 * (i % 2), 0.40 + 0.1 * (i // 2), 0.3, 0.05), text=n))
    return View(els, ts=100.0)


def test_every_alias_key_maps_to_the_card_it_aliases():
    db = rulelang.card_db()
    aliases = {k: e["alias_of"] for k, e in db.items() if e.get("alias_of")}
    assert len(aliases) > 90
    for key, want in aliases.items():
        assert want in db
        for plan in (None, "センス", "ロジック", "アノマリー"):
            assert resolve.canonical("card", key, plan=plan) == want, (key, plan)
            assert resolve.canonical_list("card", [key], plan=plan) == [want], (key, plan)


def test_alias_ippo_is_not_a_trouble_card():
    # `步` is the zukan OCR of `一歩`; it once snapped to the trouble card `眠気` at confidence 0.
    assert resolve.canonical("card", "步", plan="センス") == "一歩"
    assert resolve.canonical("card", "步+") == "一歩+"
    res = resolve.resolve("card", "步", plan="センス")
    assert (res["name"], res["confidence"]) == ("一歩", 1.0)
    st = produce.ProduceState(run_id="t-ippo")  # idol unknown: plan defaults to センス but is not known
    assert st.plan == "センス" and st.resolve_plan() is None
    sleepy = st.deck.count("眠気")
    st.add_card("步")
    assert st.deck[-1] == "一歩"
    assert st.deck.count("眠気") == sleepy


def test_wrong_plan_never_beats_a_strong_name():
    # `気分転换` (simplified 换) is a ロジック card; a センス filter once snapped it to 気合十分！ (0.44).
    assert resolve.canonical("card", "気分転换", plan="センス") == "気分転換"
    # A read that is not a rule-DB key goes through the resolver: the plan only breaks near-ties.
    res = resolve.resolve("card", "気分転挨", plan="センス")
    assert res["name"] == "気分転換" and res["relaxed"]
    assert resolve.resolve("card", "気分転挨")["name"] == "気分転換"


def test_plan_narrows_resolution_only_when_known():
    assert produce.ProduceState(run_id="t-plan").resolve_plan() is None
    assert produce.ProduceState(run_id="t-plan", plan="ロジック").resolve_plan() == "ロジック"
    st = produce.ProduceState(run_id="t-plan", idol="葛城リーリヤ【Agitato】")
    assert st.resolve_plan() == st.plan != ""
    restored = produce.ProduceState.from_dict(produce.ProduceState(run_id="t-plan").to_dict())
    assert restored.plan == "センス" and restored.resolve_plan() is None


def test_picker_and_deck_share_one_spelling():
    # The resolver and the pickers' ScreenCatalog both return the master spelling.
    assert resolve.canonical("card", "POW!") == "POW！"
    up = produce.parse_upgrade_pick(_view("POW!", "ハッピー♪ +"))
    assert [c.name for c in up.candidates] == ["POW！", "ハッピー♪+"]
    for c in up.candidates:
        assert c.name in rulelang.card_db()


def test_pow_upgrade_delete_round_trip():
    st = produce.ProduceState(run_id="t-pow", plan="ロジック")
    st.add_card("POW!")
    assert st.deck.count("POW！") == 1 and "POW!" not in st.deck
    n = len(st.deck)
    # The half-width spelling (an old picker read) still finds the card.
    assert st.upgrade_card("POW!")
    assert "POW！+" in st.deck and "POW！" not in st.deck
    assert st.delete_card("POW!+")
    assert not any(c.startswith("POW") for c in st.deck)
    assert len(st.deck) == n - 1


def test_partial_picker_grid_does_not_double_count():
    st = produce.ProduceState(run_id="t-grid", plan="ロジック")
    st.add_card("POW!")
    st.add_card("コール&レスポンス")
    deck = list(st.deck)
    cands = produce.parse_delete_pick(
        _view("POW!", "コール&レスポンス", title="スキルカード削除", prompt="削除するスキルカードを選択")).candidates
    assert [c.name for c in cands] == ["POW！", "コール＆レスポンス"]
    cfg = produce._picker_eval_state_cfg(st, cands)
    assert cfg["deck"] == deck
    # Even a candidate still in the alias spelling is the same card.
    cfg = produce._picker_eval_state_cfg(st, [cands[0].__class__(**{**cands[0].__dict__, "name": "POW!"})])
    assert cfg["deck"] == deck


@pytest.mark.parametrize("name", [
    "N.I.Aパンフ（白）", "強化グリッパー（赤）", "強化バンド（赤）", "強化ベスト（赤）", "強化ヒール（赤）",
    "N.I.Aタオル（白）", "N.I.Aボトル（白）",
])
def test_battle_start_items_are_not_map_only(name):
    res = resolve.resolve("item", name)
    assert res["name"] == name
    assert not resolve.is_map_only(resolve.battle_text(res["desc"]))


@pytest.mark.parametrize("name", ["王子様隠しかぼちゃ", "仲良しアルバム"])
def test_map_items_stay_map_only(name):
    res = resolve.resolve("item", name)
    assert resolve.is_map_only(resolve.battle_text(res["desc"]))
