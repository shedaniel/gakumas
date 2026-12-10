"""The memory-set ranker (gk.exam.memsets) on the hand fixture fixtures/memories-fixture.json."""
import copy
import json
import math
from collections import Counter
from pathlib import Path

import pytest

from gk.exam import memsets as M
from gk.exam import stagepct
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
    assert [n for n, _ in m0.cards][:2] == ["よそ見はダメ♪+", "夏夜に咲く思い出+"]   # master name, + from `upgraded`
    assert "輝くキミへ+" in [n for n, _ in m0.cards]                                  # canonical master name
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
    assert Counter(deck)["輝くキミへ+"] == 1 and "輝くキミへ" not in deck
    assert deck[-2:] == ["目線の基本", "盛り上げの基本"]                       # 好印象 basics
    assert len(deck) == 6 + 4 + 5 + 2
    assert Counter(deck)["手拍子+"] == 2                                     # not 重複不可: both copies stay
    # among Subs the upgraded copy is kept, whatever the Sub order
    deck, _ = M.build_deck(mems, M.MemSet("世界一可愛い私#1", ("世界一可愛い私#0", "世界一可愛い私#2")))
    assert "夏夜に咲く思い出+" in deck and "夏夜に咲く思い出" not in deck
    # a 好調 Main brings the 好調 basics
    deck, _ = M.build_deck(mems, M.MemSet("がむしゃらに行こう！#0", ("Yellow Big Bang!#0",)))
    assert deck[-2:] == ["ステージングの基本", "振る舞いの基本"]
    assert Counter(deck)["鳴り止まない拍手+"] == 1 and "鳴り止まない拍手" not in deck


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
    assert f(2500) == (850.0, 0.0)
    assert f(4000) == (1500.0, 0.0)
    v, beyond = f(5000)
    assert beyond == 0.25 and v > 1500
    model = M.StatModel.fit(mems)
    a = mems["世界一可愛い私#0"].as_main
    assert model.pct("好印象", "da", a["da"]) == (a["da_pct"], 0.0)
    lo, hi = mems["世界一可愛い私#2"].as_main, mems["世界一可愛い私#1"].as_main
    mid = (lo["da"] + hi["da"]) / 2
    assert model.pct("好印象", "da", mid) == ((lo["da_pct"] + hi["da_pct"]) / 2, 0.0)
    g = mems["がむしゃらに行こう！#0"].as_main
    assert model.pct("好調", "da", g["da"])[0] == g["da_pct"] != model.pct("好印象", "da", g["da"])[0]
    st = M.set_stats(mems, M.MemSet("世界一可愛い私#0", ()), model)
    assert st["mults"] == {"vo": 5.61, "da": 29.62, "vi": 17.05} and not st["extrapolated"]
    st = M.set_stats(mems, M.MemSet("世界一可愛い私#0", ("世界一可愛い私#1", "世界一可愛い私#2")), model)
    assert st["da"] == a["da"] + 3850 // 5 + 3700 // 5 and st["stamina"] == 54 + 3 + 2
    assert set(st["extrapolated"]) == {"vo", "da", "vi"} and st["unresolved"]
    assert st["source"] == {"vo": "fit", "da": "fit", "vi": "fit"} and st["beyond"]["da"] > 0.3
    assert st["mults"]["da"] > 29.62


def test_sub_preview_pct_is_a_sample(cat):
    cat = copy.deepcopy(cat)
    sub = next(m for m in cat["memories"] if m["key"] == "世界一可愛い私#1")
    sub["as_sub"]["da_pct"] = 3300
    mems = M.memories(cat)
    model = M.StatModel.fit(mems)
    x = 4001 + sub["as_sub"]["da"]
    assert model.pct("好印象", "da", x) == (3300, 0.0)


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


REAL = Path(__file__).parent / "fixtures" / "memories-real-subset.json"


@pytest.fixture
def real():
    return json.loads(REAL.read_text())


def test_name_folding_covers_ocr_kanji():
    assert M._key("草笛八一モ二一") == M._key("草笛ハーモニー")
    assert M._key("輝くキ三へ+") == M._key("輝くキミへ")


def test_fit_never_extends_the_end_segment():
    f = M.Fit.of([(1000, 100), (1500, 150), (2000, 200), (2100, 400)])
    v, beyond = f(2527)
    assert beyond == pytest.approx(2527 / 2100 - 1)
    assert 400 < v < 600


def test_fit_on_the_real_catalogue_tracks_the_battle_read_and_says_it_is_beyond(real):
    mems = M.memories(real)
    model = M.StatModel.fit(mems)
    chk = real["_check"]
    st = M.set_stats(mems, M.MemSet(chk["main"], tuple(chk["subs"])), model)
    assert {k: st[k] for k in ("vo", "da", "vi")} == chk["stats"] and st["stamina"] == 54
    for k in ("vo", "da", "vi"):
        assert abs(st["mults"][k] * 100 / chk["pct"][k] - 1) < 0.2
    assert st["beyond"]["vo"] > 0.4 and st["beyond"]["da"] > 0.4 and st["unresolved"]


def test_a_main_with_its_ref_sub_takes_the_read(real):
    mems = M.memories(real)
    st = M.set_stats(mems, M.MemSet("世界一可愛い私#1", ("世界一可愛い私#0",)), M.StatModel.fit(mems))
    assert st["source"] == {"vo": "read", "da": "read", "vi": "read"}
    assert st["mults"] == {"vo": 4.13, "da": 19.52, "vi": 10.82} and not st["unresolved"]
    other = M.set_stats(mems, M.MemSet("世界一可愛い私#1", ("世界一可愛い私#10",)), M.StatModel.fit(mems))
    assert other["mults"]["vi"] == 9.29


def test_measured_pct_overrides_the_fit(real):
    mems = M.memories(real)
    chk = real["_check"]
    m = {"vo_pct": 588, "da_pct": 3765, "vi_pct": 1318, "stamina": 54}
    st = M.set_stats(mems, M.MemSet(chk["main"], tuple(chk["subs"])), M.StatModel.fit(mems), measured=m)
    assert st["mults"] == {"vo": 5.88, "da": 37.65, "vi": 13.18} and not st["unresolved"]
    assert set(st["source"].values()) == {"measured"}


def test_dedupe_matches_the_games_marks(real):
    """A Sub's 重複不可 card is marked 重複 iff its ref Main already has it at the same or a higher upgrade, and
    the deck keeps one copy, the most upgraded."""
    from gk.exam.rulelang import card_db
    db = card_db()
    mems = M.memories(real)
    checked = 0
    for k, m in mems.items():
        ref = (m.as_sub or {}).get("ref_main")
        if ref not in mems:
            continue
        deck, _ = M.build_deck(mems, M.MemSet(ref, (k,)))
        main_up = {M.base_name(n): bool(db[n].get("upgraded")) for n, _ in mems[ref].cards}
        for n, _ in m.cards:
            if "unique" not in db[n]["flags"]:
                continue
            b = M.base_name(n)
            marked_rule = b in main_up and main_up[b] >= bool(db[n].get("upgraded"))
            assert (n in m.dup_marks) == marked_rule, (k, n)
            assert sum(M.base_name(x) == b for x in deck) == 1
            assert (n in deck) == (not marked_rule or n in [c for c, _ in mems[ref].cards])
            checked += 1
    assert checked >= 10


def test_dedupe_keeps_the_upgraded_copy_from_a_sub(real):
    mems = M.memories(real)
    chk = real["_check"]
    deck, _ = M.build_deck(mems, M.MemSet(chk["main"], tuple(chk["subs"])))
    assert "みんな大好き+" in deck and "みんな大好き" not in deck
    assert Counter(deck)["オトメゴコロ+"] == 1
    diff = (Counter(deck) - Counter(chk["deck"])) + (Counter(chk["deck"]) - Counter(deck))
    assert set(diff) <= {"本番前夜", "オトメゴコロ+", "虹色ドリーマ一", "虹色ドリーマー+"}


def test_sub_groups_and_implausible_power(real):
    mems = M.memories(real)
    groups = real["answers"]["sub_groups"]
    pool = M.sub_pool(mems, "世界一可愛い私#0", False, groups)
    assert pool and all(mems[k].plan == "好印象" for k in pool)
    wider = {**groups, "好印象": groups["好印象"] + ["YellowBigBang!"]}
    assert "YellowBigBang!#0" in M.sub_pool(mems, "世界一可愛い私#0", False, wider)
    assert M.implausible_power(mems) == {"世界一可愛い私#1", "世界一可愛い私#15"}
    top = M.power_top(mems, 3, sub_groups=groups)
    assert top.main == "世界一可愛い私#0" and "世界一可愛い私#1" not in top.subs


def test_missing_stamina_or_as_sub_is_flagged_not_summed(cat):
    cat = copy.deepcopy(cat)
    for m in cat["memories"]:
        if m["key"] == "世界一可愛い私#3" or m["key"] == "世界一可愛い私#2":
            m["as_main"]["stamina"] = None
        if m["key"] == "学園生活#0":
            m["as_sub"] = None
    r = small(cat, race_seeds=0)
    assert r["memories_not_main"] == ["世界一可愛い私#2"]
    assert r["memories_not_sub"] == ["学園生活#0"]
    assert all(x["main"] != "世界一可愛い私#2" and "学園生活#0" not in x["subs"] for x in r["sets"])
    assert all(x["stamina"] >= 49 for x in r["sets"])


def test_no_base_config_is_a_clear_error(cat):
    with pytest.raises(ValueError, match="no set has a base stage config"):
        M.rank(cat, {"集中": BASES["好印象"]}, subs=1, seeds=4, n0=4, race_seeds=0)
    with pytest.raises(ValueError, match="no base stage config"):
        M.rank(cat, {}, subs=1)


def test_race_reorders_only_when_resolved(cat):
    loose = small(cat, finalists=3, race_seeds=2, race_block=2, race_z=1e9)
    st = loose["stability"]
    assert st["top_from"] == "greedy" and not st["top_resolved"]
    greedy = [x["greedy"]["utility"] for x in loose["sets"][:3]]
    assert greedy == sorted(greedy, reverse=True)
    assert loose["finalists"] == [x["key"] for x in loose["sets"][:3]]
    eager = small(cat, finalists=3, race_seeds=2, race_block=2, race_z=-math.inf)
    assert eager["stability"]["top_from"] == "race" and eager["stability"]["top_resolved"]
    races = [x["race"]["utility"] for x in eager["sets"][:3]]
    assert races == sorted(races, reverse=True)
    assert "held_out_greedy_z" in st and loose["sets"][0]["greedy_held_out"]["n"] == 16


def test_rerank_with_measured_reads(cat):
    r = small(cat, finalists=3, race_seeds=0)
    last = r["finalists"][-1]
    reads = {last: {"vo_pct": 5000, "da_pct": 30000, "vi_pct": 20000}}
    again = M.rerank(cat, BASES, r, reads, seeds=16, n0=8, race_seeds=0)
    assert again["stability"]["mode"] == "given" and again["sets"][0]["key"] == last
    assert again["sets"][0]["pct_source"] == {"vo": "measured", "da": "measured", "vi": "measured"}


def test_sub_slots():
    assert M.sub_slots({"subs_by_stage": {"26": 3}}, 26) == 3
    assert M.sub_slots({"subs_by_stage": {"26": 3}}, 26, 0) == 0
    assert M.sub_slots({"subs_by_stage": {"11": 2}}, 11) == 2
    assert M.sub_slots({}, 5) == 1
    assert M.sub_slots({}, 12) == 2
    assert M.sub_slots({}, 19) == 3
    assert M.sub_slots({"subs_by_stage": {"12": 3}}, 12) == 3


def test_measured_keys_any_sub_order_and_stray_keys(cat):
    r = small(cat, finalists=3, race_seeds=0)
    last = M.parse_set_key(r["finalists"][-1])
    shuffled = f"{last.main} +  {' + '.join(reversed(last.subs))}".replace("+  ", "+ ")
    reads = {shuffled: {"vo_pct": 5000, "da_pct": 30000, "vi_pct": 20000}}
    again = M.rerank(cat, BASES, r, reads, seeds=16, n0=8, race_seeds=0)
    assert again["sets"][0]["key"] == M.set_key(last)
    assert again["sets"][0]["pct_source"]["da"] == "measured"
    with pytest.raises(ValueError, match="not ranked"):
        M.rerank(cat, BASES, r, {"世界一可愛い私#0 + 学園生活#9": {"vo_pct": 1}}, seeds=4, n0=4, race_seeds=0)


def test_sub_group_names_fold_ocr_and_spaces(real):
    mems = M.memories(real)
    groups = {"好調": ["がむしゃらに行こう！", "Yellow Big Bang!", "存在しない"]}
    pool = M.sub_pool(mems, "YellowBigBang!#0", False, groups)
    assert pool == ["がむしやらに行こう!#0"]
    assert M.sub_pool(mems, "がむしやらに行こう!#0", False, groups) == ["YellowBigBang!#0"]
    assert M.unknown_sub_groups(mems, groups) == ["存在しない"]
    r = M.rank({**real, "answers": {"sub_groups": {**real["answers"]["sub_groups"], **groups}}},
               {p: {**b, "stage": 26} for p, b in BASES.items()}, subs=1, seeds=4, n0=4, race_seeds=0)
    assert r["unknown_sub_groups"] == ["存在しない", "学園生活"]


def test_power_line_keeps_a_small_but_consistent_power(real):
    real = copy.deepcopy(real)
    small_one = copy.deepcopy(next(m for m in real["memories"] if m["key"] == "世界一可愛い私#10"))
    small_one.update(key="学園生活#4", group="学園生活", power=1653)
    small_one["as_main"].update(vo=55, da=85, vi=86)
    real["memories"].append(small_one)
    bad = M.implausible_power(M.memories(real))
    assert "学園生活#4" not in bad
    assert {"世界一可愛い私#1", "世界一可愛い私#15"} <= bad


def test_reads_from_another_stage_are_unresolved(cat):
    r = M.rank(cat, BASES, only=[M.MemSet("世界一可愛い私#0", ())], seeds=4, n0=4, race_seeds=0)
    row = r["sets"][0]
    assert r["pct_read_stage"] == 24 and row["pct_unresolved"]
    assert row["pct_source"] == {k: "read@stage 24" for k in ("vo", "da", "vi")}
    same = M.rank(cat, {p: {**b, "stage": 24} for p, b in BASES.items()}, only=[M.MemSet("世界一可愛い私#0", ())],
                  seeds=4, n0=4, race_seeds=0)
    assert same["sets"][0]["pct_source"]["vo"] == "read" and not same["sets"][0]["pct_unresolved"]


FAKE = json.loads((Path(__file__).parent / "fixtures" / "stagepct-fake.json").read_text())
CAPS = {(k.split("@")[0], int(k.split("@")[1])): v for k, v in FAKE["captures"].items()}
PCT_KEYS = tuple(f"{k}_pct" for k in ("vo", "da", "vi"))


def table_for(cat, stage, measured=None):
    t, warn = stagepct.resolve(FAKE["road"], cat["idol"], stage, M.pct_samples(cat, measured, stage), CAPS)
    assert t is not None, warn
    return t


def as_pct(st) -> tuple:
    return tuple(round(st["mults"][k] * 100) for k in ("vo", "da", "vi"))


def test_pct_samples_take_main_and_ref_sub_reads_and_measured_sets(real):
    smp = M.pct_samples(real)
    assert list(smp) == [26] and ((945, 2600, 1265), (328, 1528, 650)) in smp[26]
    assert ((812 + 189, 2232 + 520, 1709 + 253), (413, 1952, 1082)) in smp[26]
    chk = real["_check"]
    key = " + ".join([chk["main"], *chk["subs"]])
    got = M.pct_samples(real, {key: {f"{k}_pct": chk["pct"][k] for k in ("vo", "da", "vi")}}, 26)
    assert ((1419, 3995, 2138), (588, 3765, 1318)) in got[26]


def test_computed_pct_resolves_the_set_and_says_how(real):
    """The made-up stage 24 config, not the game's; the catalogue was read on stage 26."""
    mems = M.memories(real)
    chk = real["_check"]
    t = table_for({"idol": real["idol"]}, 24)
    st = M.set_stats(mems, M.MemSet(chk["main"], tuple(chk["subs"])), M.StatModel.fit(mems), read_stage=26,
                     table=t)
    assert as_pct(st) == t.pct((1419, 3995, 2138))
    assert set(st["source"].values()) == {"computed"} and st["how"] == "capture"
    assert not st["unresolved"] and not st["extrapolated"]


def test_measured_still_overrides_the_computed_pct(real):
    mems = M.memories(real)
    chk = real["_check"]
    t = table_for({"idol": real["idol"]}, 24)
    m = dict(zip(PCT_KEYS, (600, 3765, 1318)))
    st = M.set_stats(mems, M.MemSet(chk["main"], tuple(chk["subs"])), M.StatModel.fit(mems), measured=m, table=t)
    assert as_pct(st) == (600, 3765, 1318) and set(st["source"].values()) == {"measured"} and st["how"] is None
    assert tuple(st["computed"].values()) == t.pct((1419, 3995, 2138))


def test_rank_reports_its_stage_table_and_each_rows_how(cat):
    logs = []
    t = table_for({"idol": cat["idol"]}, 24)
    one = M.MemSet("世界一可愛い私#0", ())
    r = M.rank(cat, {p: {**b, "stage": 24} for p, b in BASES.items()}, only=[one], seeds=4, n0=4, race_seeds=0,
               stage_table=t, log=logs.append)
    assert r["stage_table"]["config"] == t.config.key and r["stage_table"]["how"] == "capture"
    row = r["sets"][0]
    assert row["pct_source"] == {k: "computed" for k in ("vo", "da", "vi")} and row["pct_how"] == "capture"
    a = next(m for m in cat["memories"] if m["key"] == "世界一可愛い私#0")["as_main"]
    assert as_pct(row) == t.pct([a[k] for k in ("vo", "da", "vi")]) and not row["pct_unresolved"]


def test_measured_unlike_computed_is_a_warning(cat):
    logs = []
    t = table_for({"idol": cat["idol"]}, 24)
    key = "世界一可愛い私#0"
    a = next(m for m in cat["memories"] if m["key"] == key)["as_main"]
    right = t.pct([a[k] for k in ("vo", "da", "vi")])
    base24 = {p: {**b, "stage": 24} for p, b in BASES.items()}
    M.rank(cat, base24, only=[M.MemSet(key, ())], measured={key: dict(zip(PCT_KEYS, right))}, seeds=4, n0=4,
           race_seeds=0, stage_table=t, log=logs.append)
    assert not any(x.startswith(f"warning: {key}:") for x in logs)
    off = (right[0] + 3,) + right[1:]
    r = M.rank(cat, base24, only=[M.MemSet(key, ())], measured={key: dict(zip(PCT_KEYS, off))}, seeds=4, n0=4,
               race_seeds=0, stage_table=t, log=logs.append)
    assert any(x.startswith(f"warning: {key}: read {list(off)}% but computed {list(right)}%") for x in logs)
    assert as_pct(r["sets"][0]) == off


def test_fitting_on_purpose_is_not_a_warning(cat):
    logs = []
    kw = {"only": [M.MemSet("世界一可愛い私#0", ())], "seeds": 4, "n0": 4, "race_seeds": 0, "log": logs.append}
    plain = M.rank(cat, BASES, **kw)
    assert plain["stage_table"] is None and plain["sets"][0]["pct_how"] is None
    assert any(x.startswith("warning: no exam config") for x in logs)
    logs.clear()
    M.rank(cat, BASES, fit_pct=True, **kw)
    assert not any("no exam config" in x for x in logs) and any("fitted" in x for x in logs)


def test_set_config_applies_a_catalogue_customisation_record(cat):
    rec = {"effects": [{"kind": "value", "line": "好印象+4", "to": "好印象+9"}], "source": "master"}
    m0 = next(m for m in cat["memories"] if m["key"] == "世界一可愛い私#0")
    next(c for c in m0["cards"] if c["name"] == "成長痛")["custom"] = rec
    mems = M.memories(cat)
    cfg = M.set_config(mems, M.MemSet("世界一可愛い私#0", ()), BASES, M.StatModel.fit(mems))
    assert cfg["custom"] == {"成長痛": rec}
    rules = cfg["rules"]["custom"]["成長痛"]["rules"]
    assert {"do": "gain", "res": "impression", "amount": 9} in rules
