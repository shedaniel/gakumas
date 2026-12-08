"""Choice points (sim.choose): the engine exposes every 「…を選択し…」 as options, honours forced ones and
draws the rest uniformly; search races the answers as root candidates; evaluate_choices races them alone."""
import random

from gk.exam import search, sim
from gk.exam.compiler import compile_text
from gk.exam.rulelang import effects_of
from gk.exam.sim import add_stage, apply, choice_points, option_key

from tests.exam.test_sim import mk, state

COPY = "アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製(試験・ステージ内5回)"
A = mk("攻め", ["パラメータ+10"], cost=2)
B = mk("守り", ["元気+5"], cost=1, card_type="mental")
C = mk("貯め", ["集中+3"], cost=1)


def copy_state(hand=(A, B, C)):
    s, rng = state(hand)
    add_stage(s, items=[effects_of(compile_text(COPY)[0])], now=1)
    return s, rng


def uses_left(s):
    return next(t[1] for t in s.triggers if any(getattr(e, "op", "") == "copy_hand_bottom" for e in t[0].then))


def test_copy_options_are_none_and_each_hand_card():
    s, _ = copy_state()
    pts = choice_points(s, 0)
    assert len(pts) == 1
    kind, keys, _ = pts[0]
    assert kind == "copy_hand_bottom"
    assert keys == (None, option_key(s, 1), option_key(s, 2))   # the hand left after playing 攻め, in order


def test_copy_forced_card_goes_to_the_deck_bottom():
    s, rng = copy_state()
    n = len(s.cards)
    s.forced = (option_key(s, 2),)
    apply(s, 0, rng)
    assert s.forced == () and len(s.cards) == n + 1
    assert s.cards[s.deck[0]].name == "貯め"
    assert s.chosen[-1][2] == option_key(s, 2)
    assert uses_left(s) == 4


def test_copy_none_copies_nothing_and_still_spends_the_use():
    s, rng = copy_state()
    n = len(s.cards)
    s.forced = (None,)
    apply(s, 0, rng)
    assert len(s.cards) == n
    assert uses_left(s) == 4   # the 選択 page opening spends it, whatever is chosen


def test_forced_by_card_name_and_a_missing_key_falls_back_to_a_draw():
    s, rng = copy_state()
    s.forced = ("守り",)
    apply(s, 0, rng)
    assert s.cards[s.deck[0]].name == "守り"
    s, rng = copy_state()
    s.forced = (("無い", (0, 0, 0, 0)),)
    apply(s, 0, rng)
    assert s.forced == () and len(s.chosen) == 1


def test_unforced_choice_is_uniform():
    seen = set()
    for seed in range(40):
        s, _ = copy_state()
        apply(s, 0, random.Random(seed))
        seen.add(s.chosen[-1][2])
    assert len(seen) == 3


def test_identical_cards_are_one_option_and_trouble_is_none():
    s, _ = copy_state((A, B, B, sim.SLEEPY))
    keys = choice_points(s, 0)[0][1]
    assert keys == (None, option_key(s, 1))


def test_hold_hand_and_hold_pick_are_choice_points():
    hold = mk("保留", ["手札を選択し、保留に移動"], cost=1, card_type="mental")
    s, rng = state((hold, A, C))
    pts = choice_points(s, 0)
    assert pts[0][0] == "hold_hand" and pts[0][1] == (option_key(s, 1), option_key(s, 2))   # no none
    s.forced = ("貯め",)
    apply(s, 0, rng)
    assert [s.cards[i].name for i in s.held] == ["貯め"]
    pick = mk("選ぶ", ["山札か捨札にあるスキルカードを選択し、保留に移動"], cost=1, card_type="mental")
    s, rng = state((pick,), filler=2)
    s.deck.append(sim._new_card(s, C))
    assert {k[0] for k in choice_points(s, 0)[0][1]} == {"filler", "貯め"}


def test_variants_and_search_answer_the_choice():
    s, _ = copy_state()
    vs = search.variants(s, 0)
    assert vs == [(None,), (option_key(s, 1),), (option_key(s, 2),)]
    assert search.variants(s, 1) == [()]   # a mental card: no copy
    stats = search.evaluate(s, 0.2, random.Random(1), max_rollouts=60, workers=1)
    assert stats.choices[0] in vs
    assert set(k for k in stats.variants if k[0] == 0) == {(0, v) for v in vs}
    rows = search.evaluate_choices(s, 0, rng=random.Random(2), max_rollouts=10, workers=1)
    assert {r[0] for r in rows} == set(vs)
    assert rows[0][3] >= rows[-1][3]


def test_variants_cap_later_points_not_the_first():
    s, _ = copy_state((A, B, C, A, B))
    s.hand = [0, 1, 2]
    old = search.MAX_VARIANTS
    try:
        search.MAX_VARIANTS = 2
        assert len(search.variants(s, 0)) == 3   # the first point's options are always all there
    finally:
        search.MAX_VARIANTS = old
