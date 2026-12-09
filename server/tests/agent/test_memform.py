import numpy as np

from gk.agent import memform as F


def test_split_key():
    assert F.split_key("A#0 + B#1 + C#2") == ["A#0", "B#1", "C#2"]


def rows(*means):
    return [{"key": str(i), "greedy": {"mean": m}} for i, m in enumerate(means)]


def test_next_set_keeps_on_max_score_and_first_miss():
    st = {}
    assert not F.next_set(st, rows(100, 99), max_score=True)
    assert not F.next_set(st, rows(100, 99), max_score=True)
    st = {}
    assert not F.next_set(st, rows(100, 99), max_score=False)
    assert F.next_set(st, rows(100, 99), max_score=False)
    assert st["idx"] == 1 and st["misses"] == 0


def test_next_set_stays_when_next_is_worse():
    st = {"misses": 1}
    assert not F.next_set(st, rows(100, 90), max_score=False)
    assert st.get("idx", 0) == 0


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
