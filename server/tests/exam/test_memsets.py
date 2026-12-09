"""The memory-set ranker (gk.exam.memsets) on the hand fixture fixtures/memories-fixture.json."""
import copy
import json
from collections import Counter
from pathlib import Path

import pytest

from gk.exam import memsets as M
from gk.exam.stage import build

FIXTURE = Path(__file__).parent / "fixtures" / "memories-fixture.json"
COPY_ITEM = ["アクティブスキルカード使用時、", "手札を1枚まで選択し、山札の一番下に複製", "（レッスン内5回）"]


def base(events: dict, stage: int = 23, turns: int = 8, target: int | None = 30000) -> dict:
    return {"idol": "藤田ことね", "stage": stage, "turns": ["?"] * turns, "type_counts": [4, 2, 2],
            "events": events, "items": [COPY_ITEM], "extra_draw": 0, "target": target}


BASES = {"好印象": base({"2": "好印象が2以上の場合、やる気+10"}),
         "好調": base({"2": "好調状態の場合、集中+10"})}


@pytest.fixture
def cat():
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def mems(cat):
    return M.memories(cat)


def test_fixture_cards_resolve_to_the_rule_db(mems):
    assert len(mems) == 6
    for m in mems.values():
        assert len(m.cards) == 6
        assert not [n for n in m.notes if "not in the" in n]
    m0 = mems["世界一可愛い私#0"]
    assert [n for n, _ in m0.cards][:2] == ["よそ見はダメ』 +", "夏夜に咲く思い出+"]   # ♪ / 』 folded, + from `upgraded`
    assert "輝くキ三へ+" in [n for n, _ in m0.cards]                                  # ミ / 三 folded
    assert m0.items == ("ピッグドリーム貯金箱+", "悔しさの象徴", "星のリトルプリンス")
    assert any("weak read" in n for n in mems["学園生活#0"].notes)


def test_resolve_card_prefers_the_upgrade_state():
    assert M.resolve_card({"name": "覚醒", "upgraded": True}) == ("覚醒+", None)
    assert M.resolve_card({"name": "覚醒+", "upgraded": None}) == ("覚醒+", None)
    name, note = M.resolve_card({"name": "存在しないカード", "upgraded": False})
    assert name is None and "not in the card rule DB" in note


def test_enumerate_sets_respects_subs_and_plan(mems):
    sets = M.enumerate_sets(mems, 2)
    assert len(sets) == 4 * 3 + 2 * 1   # 好印象: 4 Mains × C(3, 2); 好調: 2 Mains × the one other
    assert all({mems[k].plan for k in s.members()} == {mems[s.main].plan} for s in sets)
    assert len(M.enumerate_sets(mems, 2, cross_plan=True)) == 6 * 10
    assert len(M.enumerate_sets(mems, 3)) == 4 + 2


def test_deck_drops_restricted_and_duplicates_and_adds_basics(mems):
    s = M.MemSet("世界一可愛い私#0", ("世界一可愛い私#2", "学園生活#0"))
    deck, notes = M.build_deck(mems, s)
    assert not notes
    assert "冒険心" not in deck                                              # 制限
    assert Counter(deck)["夏夜に咲く思い出+"] == 1 and "夏夜に咲く思い出" not in deck   # 重複不可: the Main's copy
    assert Counter(deck)["輝くキ三へ+"] == 1 and "輝くキ三へ" not in deck
    assert deck[-2:] == ["目線の基本", "盛り上げの基本"]                       # 好印象 basics
    assert len(deck) == 6 + 4 + 5 + 2
    assert Counter(deck)["手拍子+"] == 2                                     # not 重複不可: both copies stay
    # among Subs the upgraded copy is kept, whatever the Sub order
    deck, _ = M.build_deck(mems, M.MemSet("世界一可愛い私#1", ("世界一可愛い私#0", "世界一可愛い私#2")))
    assert "夏夜に咲く思い出+" in deck and "夏夜に咲く思い出" not in deck
    # a 好調 Main brings the 好調 basics
    deck, _ = M.build_deck(mems, M.MemSet("がむしゃらに行こう！#0", ("Yellow Big Bang!#0",)))
    assert deck[-2:] == ["ステージングの基本", "振る舞いの基本"]
    assert Counter(deck)["鳴り止まない拍手"] == 1 and "鳴り止まない拍手+" not in deck


def test_catalogue_basics_override(mems):
    deck, _ = M.build_deck(mems, M.MemSet("世界一可愛い私#0", ()), basics={"好印象": ["目線の基本"]})
    assert deck[-1] == "目線の基本" and "盛り上げの基本" not in deck


def test_items_and_stage_follow_the_mains_plan(mems):
    model = M.StatModel.fit(mems)
    r = M.set_config(mems, M.MemSet("世界一可愛い私#0", ("世界一可愛い私#1",)), BASES, model)
    g = M.set_config(mems, M.MemSet("がむしゃらに行こう！#0", ("Yellow Big Bang!#0",)), BASES, model)
    assert r["events"] == BASES["好印象"]["events"] and g["events"] == BASES["好調"]["events"]
    assert len(r["items"]) == 3 + 1 and r["items"][-1] == COPY_ITEM
    assert r["items"][0][1] == "好印象+5"
    assert g["items"][0][0].startswith("アクティブスキルカード使用後")
    assert r["rules"]["items"] and len(r["rules"]["items"]) == 4
    build(M.seeded(r, 0), 0)
    assert M.set_config(mems, M.MemSet("世界一可愛い私#0", ()), {"好調": BASES["好調"]}, model) is None


def test_stat_model_is_monotone_per_plan_and_flags_extrapolation(mems):
    f = M.Fit.of([(1000, 500), (2000, 900), (3000, 800), (4000, 1500)])
    ys = [f(x)[0] for x in range(1000, 4001, 250)]
    assert ys == sorted(ys)
    assert f(2500) == (850.0, False)
    assert f(4000) == (1500.0, False)
    v, extra = f(5000)
    assert extra and v > 1500
    model = M.StatModel.fit(mems)
    a = mems["世界一可愛い私#0"].as_main
    assert model.pct("好印象", "da", a["da"]) == (a["da_pct"], False)
    lo, hi = mems["世界一可愛い私#2"].as_main, mems["世界一可愛い私#1"].as_main
    mid = (lo["da"] + hi["da"]) / 2
    assert model.pct("好印象", "da", mid) == ((lo["da_pct"] + hi["da_pct"]) / 2, False)
    g = mems["がむしゃらに行こう！#0"].as_main
    assert model.pct("好調", "da", g["da"])[0] == g["da_pct"] != model.pct("好印象", "da", g["da"])[0]
    st = M.set_stats(mems, M.MemSet("世界一可愛い私#0", ()), model)
    assert st["mults"] == {"vo": 5.61, "da": 29.62, "vi": 17.05} and not st["extrapolated"]
    st = M.set_stats(mems, M.MemSet("世界一可愛い私#0", ("世界一可愛い私#1", "世界一可愛い私#2")), model)
    assert st["da"] == a["da"] + 3850 // 5 + 3700 // 5 and st["stamina"] == 54 + 3 + 2
    assert set(st["extrapolated"]) == {"vo", "da", "vi"}
    assert st["mults"]["da"] > 29.62


def test_sub_preview_pct_is_a_sample(cat):
    cat = copy.deepcopy(cat)
    sub = next(m for m in cat["memories"] if m["key"] == "世界一可愛い私#1")
    sub["as_sub"]["da_pct"] = 3300
    mems = M.memories(cat)
    model = M.StatModel.fit(mems)
    x = 4001 + sub["as_sub"]["da"]
    assert model.pct("好印象", "da", x) == (3300, False)


def test_dominance_needs_the_same_deck_and_order():
    a = {"deck": ["x", "y"], "items": [], "custom": {}, "events": {}, "mults": {"vo": 1, "da": 2, "vi": 3},
         "stamina": 30}
    b = {**a, "mults": {"vo": 1, "da": 2.5, "vi": 3}}
    assert M.dominated(a, b) and not M.dominated(b, a)
    assert not M.dominated(a, {**b, "deck": ["x", "z"]})
    assert not M.dominated(a, {**b, "mults": {"vo": 1, "da": 4, "vi": 3}})
    assert not M.dominated(a, {**b, "stamina": 31})


def small(cat, **kw):
    args = {"subs": 2, "seeds": 16, "n0": 8, "race_seeds": 2, "race_block": 2, "rollouts": 4, "jobs": 1}
    args.update(kw)
    return M.rank(cat, BASES, **args)


def test_rank_is_deterministic(cat):
    a, b = small(cat), small(cat)
    for r in (a, b):
        r["stability"].pop("seconds")
    assert a == b
    assert a["stability"]["mode"] == "exhaustive" and a["stability"]["sets"] == 14
    assert a["objective"].startswith("P(")
    top = a["sets"][0]
    assert top["race"]["n"] == 2 and top["greedy"]["n"] == 16
    assert a["baseline"]["main"] == "世界一可愛い私#0"
    assert set(a["baseline"]["subs"]) == {"世界一可愛い私#1", "世界一可愛い私#2"}
    assert small(cat, seed0=5)["sets"][0]["greedy"] != top["greedy"]


def test_a_clearly_better_deck_ranks_first(cat):
    cat = copy.deepcopy(cat)
    good = next(m for m in cat["memories"] if m["key"] == "世界一可愛い私#0")
    weak = copy.deepcopy(good)
    weak.update(key="弱い#0", group="弱い", power=good["power"] + 1000)
    weak["cards"] = [{"name": "アピールの基本", "upgraded": False, "id": 0, "score": 1.0, "restricted": False}] * 6
    cat["memories"] = [good, weak]
    r = M.rank(cat, BASES, subs=0, seeds=32, n0=8, race_seeds=0, jobs=1)
    assert r["baseline"]["main"] == "弱い#0"
    assert r["sets"][0]["main"] == "世界一可愛い私#0"
    assert r["sets"][0]["greedy"]["mean"] > 1.5 * r["sets"][1]["greedy"]["mean"]


def test_max_score_stage_ranks_by_mean(cat):
    r = M.rank(cat, {p: {**b, "stage": 24} for p, b in BASES.items()}, subs=1, seeds=8, n0=8, race_seeds=0, jobs=1)
    assert r["max_score"] and r["objective"] == "mean"
    means = [x["greedy"]["mean"] for x in r["sets"] if x["greedy"]["n"] == 8]
    assert means[0] == max(means)


def test_local_search_and_probe(cat):
    r = small(cat, exhaustive=4, beam=2, pool_size=4, probe=3, race_seeds=0)
    st = r["stability"]
    assert st["mode"] == "local" and st["local_search_converged"] is not None
    assert st["probe"]["n"] <= 3 and 0 < st["fraction_played"] <= 1
