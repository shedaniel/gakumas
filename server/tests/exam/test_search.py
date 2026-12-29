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


@pytest.mark.parametrize("solver", SOLVERS)
def test_samples_and_spread(solver):
    s, _ = game_state()
    stats = search.evaluate(s.copy(), rng=random.Random(3), max_rollouts=60, solver=solver, workers=1)
    assert all(len(stats.samples[a]) == v[1] for a, v in stats.items())
    sp = search.spread(stats)
    for a, v in stats.items():
        q = sp[a]
        assert q["p10"] <= q["p50"] <= q["p90"]
        assert q["p10"] - 1e-6 <= v[0] <= q["p90"] + 1e-6 or q["sd"] > 0
        assert q["se"] <= q["sd"]


def test_pooled_samples_match_rollouts():
    s, _ = game_state()
    stats = search.evaluate(s, budget=0.3, rng=random.Random(2), workers=2)
    assert all(len(stats.samples[a]) == v[1] for a, v in stats.items())


def test_evaluate_spread_rows_and_forced_move():
    s, _ = game_state()
    rows = search.evaluate_spread(s.copy(), rng=random.Random(4), max_rollouts=40, workers=1)
    assert set(rows) == set(legal_actions(s))
    assert all({"mean", "rollouts", "p10", "p50", "p90", "sd", "se"} <= set(r) for r in rows.values())
    s.hand = []   # only REST is legal: evaluate does not search it, evaluate_spread still predicts
    rows = search.evaluate_spread(s, rng=random.Random(4), max_rollouts=20, workers=1)
    (r,) = rows.values()
    assert r["rollouts"] == 20 and r["p10"] <= r["mean"] + r["sd"] and r["p90"] >= s.score


def test_traces_and_projection():
    s, _ = game_state(turns=6)
    stats = search.evaluate(s.copy(), rng=random.Random(3), max_rollouts=60, solver="race", workers=1)
    a = search.best(stats)
    assert all(len(tr) == s.max_turns - s.turn + 1 for tr in stats.traces[a])
    assert [tr[-1] for tr in stats.traces[a]] == stats.samples[a]
    p = search.projection(stats, a, s.turn)
    assert p["rollouts"] == stats[a][1] and [t["turn"] for t in p["turns"]] == list(range(s.turn, s.max_turns + 1))
    for t in p["turns"]:
        assert t["p10"] <= t["p25"] <= t["p50"] <= t["p75"] <= t["p90"]
    assert all(x["p50"] <= y["p50"] for x, y in zip(p["turns"], p["turns"][1:]))   # scores only grow
    assert search.projection(search.Stats({a: (0.0, 0)}), a, 1) is None


def test_pooled_traces_and_forced_move_projection():
    s, _ = game_state()
    stats = search.evaluate(s, budget=0.3, rng=random.Random(2), workers=2)
    assert all(len(stats.traces[a]) == v[1] for a, v in stats.items())
    s, _ = game_state()
    s.hand = []
    rows = search.evaluate_spread(s, rng=random.Random(4), max_rollouts=20, workers=1)
    (a,) = rows
    assert search.projection(rows, a, s.turn)["rollouts"] == 20


def test_calibrated_mean_shrinks_to_the_raw_mean_at_the_end():
    s, _ = game_state(turns=8)
    early = search.calibrated(s, 1000.0)
    s.turn = s.max_turns
    late = search.calibrated(s, 1000.0)
    assert early > late >= 1000.0
    assert search.calibrated(s, 1000.0, solver="beam") == 1000.0
    rows = search.evaluate_spread(s, rng=random.Random(1), max_rollouts=20, workers=1)
    assert all(r["calibrated"] >= r["mean"] for r in rows.values())


@pytest.mark.parametrize("objective", ["mean", "upside", "safe"])
def test_objectives_rank_by_their_value(objective):
    s, _ = game_state()
    stats = search.evaluate(s.copy(), rng=random.Random(2), max_rollouts=120, objective=objective)
    assert stats.objective == objective and set(stats.value) == set(stats)
    a = search.best(stats)
    assert stats.value[a] == max(stats.value.values())
    if objective != "mean":   # percentiles: no early drop-out, every action rolled in the same worlds
        assert len({v[1] for v in stats.values()}) == 1
    assert a == search.choose(s.copy(), rng=random.Random(2), max_rollouts=120, objective=objective)


def test_target_objective_needs_a_target_and_reports_p_reach():
    s, _ = game_state()
    with pytest.raises(ValueError):
        search.evaluate(s.copy(), max_rollouts=10, objective="target")
    with pytest.raises(ValueError):
        search.evaluate(s.copy(), max_rollouts=10, objective="best")
    stats = search.evaluate(s.copy(), rng=random.Random(1), max_rollouts=60, target=10 ** 9, objective="mean")
    assert stats.objective == "mean" and all(len(v) == 3 and v[2] == 0.0 for v in stats.values())


def test_race_intra_turn_expand_solver_and_env_toggle(monkeypatch):
    monkeypatch.delenv("GK_INTRA_TURN_EXPAND", raising=False)
    base, cfg = search.parse_solver("race")
    assert base == "race" and cfg["intra_turn_expand"] is False

    _, cfg_on = search.parse_solver("race:intra_turn_expand=1")
    assert cfg_on["intra_turn_expand"] is True

    monkeypatch.setenv("GK_INTRA_TURN_EXPAND", "1")
    _, cfg_env = search.parse_solver("race")
    assert cfg_env["intra_turn_expand"] is True

    # Explicit solver arg overrides env var.
    _, cfg_override = search.parse_solver("race:intra_turn_expand=0")
    assert cfg_override["intra_turn_expand"] is False

    monkeypatch.setenv("GK_INTRA_TURN_EXPAND", "bogus")
    with pytest.raises(ValueError, match="invalid boolean flag"):
        search.parse_solver("race")

    monkeypatch.delenv("GK_INTRA_TURN_EXPAND", raising=False)
    s, _ = game_state()
    stats = search.evaluate(
        s.copy(), rng=random.Random(7), max_rollouts=24, solver="race:intra_turn_expand=1", workers=1
    )
    assert set(stats) == set(legal_actions(s))
    assert search.best(stats) in legal_actions(s)


def test_battle_policy_and_plan_weights_validation_and_routing(monkeypatch):
    s, _ = game_state(turns=2)
    sentinel = object()
    calls = []

    def fake_resolve(path=None, *, plan="", budget=None, prefer_heuristic=False, all_plans=False):
        calls.append((path, plan, prefer_heuristic, all_plans))
        if all_plans:
            return sentinel
        return None if prefer_heuristic else sentinel

    monkeypatch.setattr(search._rust, "resolve_policy_model", fake_resolve)
    monkeypatch.setattr(search, "_prefer_heuristic", lambda st, ex=None: True)

    # Heuristic mode forces None without calling resolve_policy_model.
    assert search._resolve_search_model(s, {}, None, 1.0, 32, battle_policy="heuristic") is None
    assert calls == []

    # Distilled mode resolves unconditionally via all_plans=True (even when budget < 0.5 / prefer_heuristic=True).
    assert search._resolve_search_model(s, {}, None, 0.1, None, battle_policy="distilled") is sentinel
    assert calls[-1][3] is True

    # Distilled mode fails closed when no distilled model is available.
    monkeypatch.setattr(search._rust, "resolve_policy_model", lambda *a, **kw: None)
    with pytest.raises(RuntimeError, match="battle_policy='distilled' requires a distilled policy model"):
        search._resolve_search_model(s, {}, None, 1.0, 32, battle_policy="distilled")

    # Auto mode delegates to _prefer_heuristic.
    monkeypatch.setattr(search._rust, "resolve_policy_model", fake_resolve)
    assert search._resolve_search_model(s, {}, None, 1.0, 32, battle_policy="auto") is None
    assert calls[-1][2] is True and calls[-1][3] is False

    # Invalid battle_policy fails closed even when endgame_turns would otherwise dispatch early.
    with pytest.raises(ValueError, match="unknown battle_policy"):
        search.evaluate(s.copy(), max_rollouts=16, endgame_turns=2, battle_policy="distiled")
    with pytest.raises(ValueError, match="unknown battle_policy"):
        search._resolve_search_model(s, {}, None, 1.0, 32, battle_policy="bogus")
    with pytest.raises(ValueError, match="unknown plan weights"):
        search._validate_plan_weights("not-a-plan")
    with pytest.raises(ValueError, match="plan_weights must be"):
        search._validate_plan_weights(123)
    assert search._validate_plan_weights({"focus": 9.0, "timed": True}) == {"focus": 9.0, "timed": True}


def test_evaluate_accepts_dict_plan_weights_and_rejects_unknown_fields():
    s, _ = game_state()
    stats = search.evaluate(
        s.copy(),
        rng=random.Random(11),
        max_rollouts=24,
        solver="race",
        workers=1,
        plan_weights={"focus": 9.5, "good": 80.0, "timed": True},
        battle_policy="heuristic",
    )
    assert set(stats) == set(legal_actions(s))
    assert search.best(stats) in legal_actions(s)

    with pytest.raises(ValueError, match="invalid plan_weights"):
        search.evaluate(
            s.copy(),
            rng=random.Random(11),
            max_rollouts=16,
            solver="race",
            workers=1,
            plan_weights={"unknown_weight_key": 1.0},
            battle_policy="heuristic",
        )

    # PyExam.evaluate rejects unknown plan_weights string directly (fail closed).
    ex = search._rust.state_to_exam(s, seed=0)
    with pytest.raises(ValueError, match="unknown plan weights"):
        ex.evaluate(max_rollouts=8, workers=1, seed=1, plan_weights="not-a-plan")
