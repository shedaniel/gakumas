"""Speculation: which next decisions are deterministic, and the background searcher's gate."""
import random
import time

from gk.exam.sim import REST, legal_actions
from gk.exam.speculate import SPECULATOR, Spec, decision_key, next_decision

from test_sim import mk, state

HIT = mk("hit", ["パラメータ+10"], cost=1)
GEN = mk("gen", ["ランダムな強化済みスキルカードを、手札に生成"], cost=1, plan="フリー")
LIB = {c.name: c for c in (mk("a+", ["パラメータ+5"], plan="フリー"), mk("b+", ["パラメータ+6"], plan="フリー"),
                           mk("c+", ["パラメータ+7"], plan="フリー"))}


def test_key_ignores_pile_order_but_not_contents():
    s, _ = state([HIT, HIT])
    t = s.copy()
    t.deck.reverse()
    assert decision_key(s) == decision_key(t)
    t.deck.pop()
    assert decision_key(s) != decision_key(t)
    hash(decision_key(s))


def test_same_turn_without_draw_is_deterministic():
    s, _ = state([HIT, HIT, HIT])
    s.plays_left = 2
    nxt = next_decision(s, 0)
    assert nxt is not None and not nxt.turn_over and nxt.turn == 1 and sorted(nxt.hand) == [1, 2]


def test_turn_end_draws_whole_pile_only():
    s, _ = state([HIT, HIT], filler=3)   # deck of 3, the turn draws 3: the next hand is known
    nxt = next_decision(s, 0)
    assert nxt is not None and nxt.turn == 2 and sorted(nxt.hand) == sorted(range(2, 5))
    s, _ = state([HIT, HIT], filler=8)   # 3 of 8: luck
    assert next_decision(s, 0) is None


def test_random_generation_is_not_deterministic():
    s, _ = state([GEN, HIT], lib=LIB)
    s.plays_left = 2
    assert next_decision(s, 0) is None
    assert next_decision(s, 1) is not None


def test_last_play_of_the_battle_has_no_next():
    s, _ = state([HIT], turns=(1.0,))
    assert next_decision(s, 0) is None and next_decision(s, REST) is None


def test_speculation_waits_for_player_searches():
    s, _ = state([HIT, HIT, HIT])
    sp = Spec(object(), decision_key(s), s.copy(), 0.1)
    assert len(legal_actions(s)) > 1
    with SPECULATOR.user_search():
        SPECULATOR.submit(sp)
        time.sleep(0.3)
        assert sp.searched == 0
    assert sp.done.wait(10) and sp.searched >= 0.1 and sp.ready
