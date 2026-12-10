import numpy as np

from gk.agent import memform as F


def test_split_key():
    assert F.split_key("A#0 + B#1 + C#2") == ["A#0", "B#1", "C#2"]


def rows(*means, spread=(-200, 200)):
    return [{"key": f"M#{i}", "race": {"mean": m, "finals": [m + d for d in spread * 8]}} for i, m in enumerate(means)]


def test_equivalent_sets_use_the_ranker_confidence():
    assert F.equivalent_sets(rows(1000, 980, 400), None, True) == [0, 1]
    assert F.equivalent_sets(rows(1000, 980, spread=(-1, 1)), None, True) == [0]
    hit = rows(1000, 1000)
    hit[1]["race"]["finals"] = [0] * 16
    assert F.equivalent_sets(hit, 500, False) == [0]


def test_next_set_plays_a_set_twice_then_rotates_among_equivalents():
    st = {}
    chosen = {"order": rows(1000, 990, 300), "result": {"max_score": True}}
    assert not F.next_set(st, chosen, True)
    assert F.next_set(st, chosen, True) and st["idx"] == 1
    assert not F.next_set(st, chosen, True)
    assert F.next_set(st, chosen, True) and st["idx"] == 0


def test_next_set_stays_without_an_equivalent():
    st = {"set_misses": {"0": 1}}
    assert not F.next_set(st, {"order": rows(1000, 300)}, False)
    assert st.get("idx", 0) == 0


def test_next_set_prefers_a_good_deal_then_untried_then_bad():
    from gk.exam import deals
    order = rows(1000, 995, 990, 985)
    rec = {"deals": {deals.deal_key(order[2]["key"], None): {"tries": [{"score": 1500}]},
                     deals.deal_key(order[1]["key"], None): {"tries": [{"score": 200}]}}}
    st = {"set_misses": {"0": 1}}
    assert F.next_set(st, {"order": order}, False, rec) and st["idx"] == 2
    assert [F.deal_class(x, rec)[0] for x in order] == [1, 2, 0, 1]
    st["set_misses"]["2"] = 2
    assert F.next_set(st, {"order": order}, False, rec) and st["idx"] == 3


def test_thumb_matches():
    rng = np.random.default_rng(0)
    a = rng.integers(0, 255, (92, 160, 3), dtype=np.uint8)
    assert F.thumb_matches(a, a)
    assert not F.thumb_matches(a, 255 - a)
    assert not F.thumb_matches(None, a)


def test_decide_keeps_baseline_unless_beaten_under_race():
    base = {"key": "B", "race": {"mean": 390}, "greedy": {"mean": 100}}
    top = {"key": "T", "race": {"mean": 340}, "greedy": {"mean": 140}}
    assert [x["key"] for x in F.decide([top, base], "B")] == ["B", "T"]
    top["race"]["mean"] = 400
    assert [x["key"] for x in F.decide([top, base], "B")] == ["T", "B"]
    top["race"] = {}
    assert F.decide([top, base], "B")[0]["key"] == "B"


def test_cached_ranking_needs_the_ranker_depth():
    from gk.exam.memsets import ROLLOUTS
    assert F.current({"rollouts": ROLLOUTS})
    assert not F.current({"rollouts": 32})
    assert not F.current({})


def test_record_sub_slots_updates_catalogue_once():
    cat = {"subs_by_stage": {"11": 2}}
    assert F.record_sub_slots(cat, 12, 2)
    assert cat["subs_by_stage"] == {"11": 2, "12": 2}
    assert not F.record_sub_slots(cat, 12, 2)
    assert F.record_sub_slots(cat, 12, 1)
    assert cat["subs_by_stage"]["12"] == 1
