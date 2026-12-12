"""Synthetic checks of the offline final-grade experiment, independent of any saved game."""
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def placement(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools/exam"))
    import agitato_placement
    return agitato_placement


def test_discrete_rival_probabilities_include_ties_and_failure(placement):
    model = object.__new__(placement.Forecast)
    model.factor = 2.25
    model.rivals = [(0, 3), (1, 3), (1, 2), (1, 1)]
    all_rolls = list(product(*[range(lo, hi+1) for lo, hi in model.rivals]))
    for score in range(10):
        counts = [0, 0, 0, 0]
        for roll in all_rolls:
            above = sum(int(v*model.factor+.5) > score for v in roll)
            counts[min(3, above)] += 1
        assert model.probabilities(score) == pytest.approx([n/len(all_rolls) for n in counts])


def test_utility_inverse_and_boundaries(placement):
    for points in (0, 272134, 299999, 300000, 300001, 387597, 499999, 500000, 500001,
                   599999, 600000, 600001, 1078000, 1999999, 2000000):
        assert placement.raw_score(1700+placement.score_component(points)) == points
    with pytest.raises(ValueError):
        placement.raw_score(-1)


def test_ssplus_primary_ranks_legal_choices_including_forced_variants(placement):
    model = SimpleNamespace(utility=lambda score: (int(score >= 280000), score))
    counts = dict(choices=0, switched=0)
    value = lambda score: 1700+placement.score_component(score)

    class Plays(dict):
        samples = {10: [value(700000), value(100000)], 11: [value(50000)]}
        vsamples = {(11, ("first",)): [value(310000), value(310000)],
                    (11, ("second",)): [value(30000), value(310000)]}
        choices = {}

    ranked = Plays({10: (), 11: ()})
    assert placement.rerank(model, "ssplus", counts)(ranked, 10, ()) == (11, ("first",))
    assert placement.rerank(model, "placement", counts)(ranked, 10, ()) == (10, ())
    ranked.samples[10] = []
    assert placement.rerank(model, "ssplus", counts)(ranked, 10, ()) == (10, ())
    assert counts == {"choices": 2, "switched": 1}
