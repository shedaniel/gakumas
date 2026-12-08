"""Exam search: solvers are deterministic under a seed, only return legal actions, and report targets."""
import random

import pytest

from gk.exam import search
from gk.exam.sim import legal_actions, new_state, playable, step

from test_sim import mk

CARDS = [
    mk("hit", ["パラメータ+12"], cost=4),
    mk("focus", ["集中+3"], cost=3, card_type="mental"),
    mk("good", ["好調2ターン"], cost=2, card_type="mental"),
    mk("big", ["パラメータ+25"], cost=8),
    mk("rest", ["体力回復5"], cost=0, card_type="mental"),
    mk("cheap", ["パラメータ+4"], cost=1),
]
SOLVERS = sorted(search.SOLVERS)


def game_state(seed=0, turns=6):
    rng = random.Random(seed)
    deck = [CARDS[i % len(CARDS)] for i in range(10)]
    return new_state(deck, [3.0] * turns, 20, rng), rng


@pytest.mark.parametrize("solver", SOLVERS)
def test_seeded_evaluate_is_deterministic(solver):
    s, _ = game_state()
    a = search.evaluate(s.copy(), rng=random.Random(5), max_rollouts=60, solver=solver)
    b = search.evaluate(s.copy(), rng=random.Random(5), max_rollouts=60, solver=solver)
    assert a == b
    assert set(a) == set(legal_actions(s))


@pytest.mark.parametrize("solver", SOLVERS)
def test_choose_only_returns_legal_actions(solver):
    for seed in range(3):
        s, rng = game_state(seed)
        while not s.done:
            acts = legal_actions(s)
            a = search.choose(s.copy(), rng=random.Random(seed), max_rollouts=24, solver=solver)
            assert a in acts or (a in s.hand and playable(s, a))
            step(s, a, rng)


@pytest.mark.parametrize("solver", SOLVERS)
def test_target_reports_probabilities(solver):
    s, _ = game_state()
    sure = search.evaluate(s.copy(), rng=random.Random(1), max_rollouts=40, target=0, solver=solver)
    assert all(len(v) == 3 and v[2] == 1.0 for v in sure.values())
    never = search.evaluate(s.copy(), rng=random.Random(1), max_rollouts=40, target=10 ** 9, solver=solver)
    assert all(v[2] == 0.0 for v in never.values())
    plain = search.evaluate(s.copy(), rng=random.Random(1), max_rollouts=40, solver=solver)
    assert all(len(v) == 2 for v in plain.values())


def test_workers_pool_results():
    s, _ = game_state()
    stats = search.evaluate(s, budget=0.3, rng=random.Random(2), workers=2)
    assert set(stats) == set(legal_actions(s))
    assert search.best(stats) in legal_actions(s)
    assert sum(v[1] for v in stats.values()) > 0
