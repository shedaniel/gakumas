"""Search research prototypes (gk.exam.research, gk.exam.learned): deterministic, legal, and the learned
model's fast inference matches its training forward pass."""
import random

import numpy as np
import pytest

from gk.exam import learned, search
from gk.exam.sim import apply, end_turn, legal_actions, playable, step

from test_search import game_state

PROTOS = ["mcts", "mcts:pw=0.5", "sh"]


@pytest.mark.parametrize("solver", PROTOS)
def test_prototype_is_deterministic_and_legal(solver):
    s, _ = game_state()
    a = search.evaluate(s.copy(), rng=random.Random(5), max_rollouts=40, solver=solver, workers=1)
    b = search.evaluate(s.copy(), rng=random.Random(5), max_rollouts=40, solver=solver, workers=1)
    assert a == b
    assert set(a) == set(legal_actions(s))
    s, rng = game_state(1)
    while not s.done:
        x = search.choose(s.copy(), rng=random.Random(1), max_rollouts=16, solver=solver, workers=1)
        assert x in legal_actions(s) or (x in s.hand and playable(s, x))
        step(s, x, rng)


def _states():
    s, rng = game_state(2)
    out = []
    while not s.done:
        if s.turn_over:
            end_turn(s, rng)
            continue
        apply(s, rng.choice(legal_actions(s)), rng)
        if not s.done:
            out.append(s.copy())
    return out


def _model():
    vocab = learned.Vocab([c.name for c in game_state()[0].cards])
    return learned.Model.init(vocab, len(learned.dense(game_state()[0])), d=4, h1=8, h2=4, seed=1)


def test_fast_inference_matches_forward():
    m = _model()
    xs = _states()
    x, idx = learned.encode(xs, m.vocab)
    slow = m.forward(x, idx) * m.p["ysd"][0] + m.p["ymu"][0]
    assert np.allclose(m.raw(xs), slow, rtol=1e-4, atol=1e-4)


def test_model_rollouts_in_race(tmp_path):
    path = tmp_path / "m.npz"
    _model().save(path)
    s, _ = game_state()
    for kw in ("", ",horizon=2"):
        st = search.evaluate(s.copy(), rng=random.Random(3), max_rollouts=30, solver=f"race:model={path}{kw}",
                             workers=1)
        assert set(st) == set(legal_actions(s))
    assert learned.Model.load(path).value(s) == pytest.approx(_model().value(s), rel=1e-5)
