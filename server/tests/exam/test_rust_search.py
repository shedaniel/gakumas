"""Parity and integration tests for the Rust PyO3 exam search & coupled deck evaluator (`gk_py`)."""
from __future__ import annotations

import copy
import json
import os
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from gk.exam import _rust, memsets, search, sim
from gk.exam.compiler import compile_text, ensure_compiled
from gk.exam.rulelang import effects_of, load_cards
from gk.exam.stage import build

from tests.exam.test_memsets import BASES as MEMSET_BASES
from tests.exam.test_memsets import FIXTURE as MEMSET_FIXTURE
from tests.exam.test_sim import mk, state as sim_state


def _needs_rust() -> None:
    assert _rust.load() is not None


# ───────────────────────────── 1. Loader & Env Controls ─────────────────────────────

def test_loader_env_override_and_missing_raises(monkeypatch):
    _needs_rust()
    assert _rust.load() is not None
    assert _rust.library() is not None

    # Bad GK_PY_SO raises clear RuntimeError instead of silently falling back
    monkeypatch.setenv("GK_PY_SO", "/nonexistent/path/libgk_py.so")
    _rust.reset_cache()
    with pytest.raises(RuntimeError, match="gk_py extension not built"):
        _rust.load()
    monkeypatch.delenv("GK_PY_SO", raising=False)
    _rust.reset_cache()
    assert _rust.load() is not None


def test_rust_workers_env(monkeypatch):
    monkeypatch.delenv("GK_RUST_WORKERS", raising=False)
    assert _rust.rust_workers(None) in (1, 2)
    assert _rust.rust_workers(3) == 3
    monkeypatch.setenv("GK_RUST_WORKERS", "4")
    assert _rust.rust_workers(None) == 4
    assert _rust.rust_workers(1) == 1


# ───────────────────────────── 2. State Snapshot Fidelity ─────────────────────────────

def test_snapshot_preserves_fresh_unfresh_and_pct_fresh():
    _needs_rust()
    # Playing 好調 + スコア上昇量増加 mid-turn marks them fresh (do NOT tick at this turn's end),
    # while an existing pct entry from earlier ticks down normally.
    c_good = mk("好調カード", ["好調2ターン", "スコア上昇量増加50%（2ターン）"], cost=0, card_type="mental")
    c_hit = mk("打点", ["パラメータ+10"], cost=0)
    s, rng = sim_state((c_good, c_hit))
    s.pct["score_boost"] = ((20.0, 1),)   # old entry (idx 0): should expire at turn end
    s.tbuff["half_cost"] = 1              # old tbuff: should expire at turn end
    s.plays_left = 2
    sim.apply(s, 0, rng)                  # adds fresh good, fresh pct:score_boost:1
    assert "good" in s.fresh
    assert any(f.startswith("pct:score_boost:1") for f in s.fresh)

    exam = _rust.state_to_exam(s, seed=0)
    assert exam is not None
    assert exam.good == s.good == 2
    assert exam.plays_left == 1

    # End turn in both Python and Rust: fresh good stays 2, old half_cost expires, fresh 50% boost stays
    py_after = s.copy()
    sim.end_turn(py_after, random.Random(0))
    exam.end_turn()
    assert exam.good == py_after.good == 2
    assert exam.turn == py_after.turn == 2

    # Next hit uses the remaining 50% boost (not 70% and not 0%)
    py_hit_s = py_after.copy()
    py_hit_s.hand = [1]
    exam2 = _rust.state_to_exam(py_hit_s, seed=0)
    sim.apply(py_hit_s, 1, random.Random(0))
    exam2.apply(1)
    assert exam2.score == py_hit_s.score


def test_snapshot_preserves_whim_meta_debuff_order_and_partial_turn_types():
    _needs_rust()
    c_hit = mk("打点", ["パラメータ+20"], cost=3)
    c_cure = mk("回復", ["低下状態回復1"], cost=0, card_type="mental")
    c_focus = mk("集中札", ["集中+4"], cost=0, card_type="mental")
    s, _ = sim_state((c_hit, c_cure, c_focus), turns=(10.0, 20.0, 30.0, 10.0))
    s.turn = 3
    s.turn_types = ["vo", "", "vi", ""]
    s.whim = {0: 1}                       # whim overrides cost 3 -> 1
    s.meta = sim.META_SHOW                # メタモルフォーゼ(披露): score ×1.25, focus gain -1
    s.meta_half = 2
    s.tbuff["bad"] = 2
    s.tbuff["anxiety"] = 2
    s.debuff_order = ["bad", "anxiety"]   # LIFO cure must remove anxiety first, keeping bad
    s.plays_left = 3

    exam = _rust.state_to_exam(s, seed=0)
    assert exam is not None
    assert exam.turn_types == ["vo", "", "vi", ""]
    assert exam.meta == sim.META_SHOW

    # Cure debuff -> removes anxiety, keeps bad; then focus gain (-1 from META_SHOW); then hit (cost=1 from whim)
    py_s = s.copy()
    for a in (1, 2, 0):
        sim.apply(py_s, a, random.Random(0))
        exam.apply(a)
    assert exam.score == py_s.score
    assert exam.focus == py_s.focus == 3
    assert exam.stamina == py_s.stamina == s.stamina - 1


def test_snapshot_preserves_empty_triggers_and_custom_cards():
    _needs_rust()
    db = load_cards()
    # Pick a real card from cards.json and customise it + add a second copy with different rules
    base_name = next(n for n, c in db.items() if c.card_type == "active" and not c.once and c.cost <= 2)
    base_card = db[base_name]
    custom_strong = copy.deepcopy(base_card)
    object.__setattr__(custom_strong, "effects", effects_of([{"do": "score", "value": 99}]))
    object.__setattr__(custom_strong, "cost", 0)
    object.__setattr__(custom_strong, "conds", ())
    object.__setattr__(custom_strong, "res_costs", ())

    growth_card = next(c for c in db.values() if any(type(e).__name__ == "Growth" for e in c.effects))
    s, _ = sim_state((base_card, custom_strong, growth_card), turns=(10.0, 10.0))
    assert len(s.triggers) >= 1
    s.triggers.clear()   # explicitly cleared (expired) triggers must NOT be resurrected by Rust!

    exam = _rust.state_to_exam(s, seed=0)
    assert exam is not None
    assert exam.trigger_count == 0

    # Playing custom_strong (inst 1) scores 99 * 10 = 990 (not base_card's score)
    py_s = s.copy()
    sim.apply(py_s, 1, random.Random(0))
    exam.apply(1)
    assert exam.score == py_s.score == 990


def test_snapshot_preserves_known_fixed_deal_order():
    _needs_rust()
    # Deck top 3 cards are known (s.known = 3): a huge finisher is guaranteed next turn if we save good/focus!
    c_build = mk("準備", ["好調2ターン"], cost=0, card_type="mental")
    c_small = mk("小打点", ["パラメータ+5"], cost=0)
    c_finisher = mk("フィニッシュ", ["パラメータ+100"], cost=0)
    c_filler = mk("空", ["元気+1"], cost=0, card_type="mental")

    rng = random.Random(0)
    deck = [c_build, c_small, c_filler, c_filler, c_filler, c_finisher]
    s = sim.new_state(deck, [1.0, 10.0], 20, rng, start=False)
    s.hand = [0, 1]
    s.deck = [2, 3, 4, 5]   # top of deck is end of list -> inst 5 (finisher) is drawn next turn
    s.known = 3

    exam = _rust.state_to_exam(s, seed=0)
    assert exam is not None
    assert exam.known == 3
    for sd in range(10):
        e2 = exam.clone_exam(sd)
        e2.shuffle_pile(sd + 1)
        assert e2.deck[-3:] == [3, 4, 5]   # top `known=3` cards never move!

    # Rust search exploits the known finisher on turn 2 (10x mult) -> builds 好調 (inst 0) over small hit (inst 1)
    stats = search.evaluate(s.copy(), max_rollouts=60, rng=random.Random(7), workers=1)
    assert search.best(stats) == 0


# ───────────────────────────── 3. Search Parity (Python vs Rust) ─────────────────────────────

def _sample_battle_state():
    cards = [
        mk("hit", ["パラメータ+12"], cost=4),
        mk("focus", ["集中+3"], cost=3, card_type="mental"),
        mk("good", ["好調2ターン"], cost=2, card_type="mental"),
        mk("big", ["パラメータ+25"], cost=8),
        mk("heal", ["体力回復5"], cost=0, card_type="mental"),
        mk("cheap", ["パラメータ+4"], cost=1),
    ]
    rng = random.Random(0)
    deck = [cards[i % len(cards)] for i in range(10)]
    return sim.new_state(deck, [3.0] * 6, 20, rng)


@pytest.mark.parametrize("objective,target", [
    ("mean", None),
    ("target", 100.0),
    ("upside", None),
    ("safe", None),
    ("mean", 100.0),
])
def test_evaluate_shape_and_determinism(objective, target):
    _needs_rust()
    s = _sample_battle_state()

    rs = search.evaluate(s.copy(), max_rollouts=80, rng=random.Random(11), target=target,
                         objective=objective, workers=2)
    rs_repeat = search.evaluate(s.copy(), max_rollouts=80, rng=random.Random(11), target=target,
                                objective=objective, workers=2)
    assert rs == rs_repeat   # deterministic even with workers=2

    assert isinstance(rs, search.Stats)
    assert set(rs.keys()) == set(sim.legal_actions(s))
    assert rs.objective == objective
    assert set(rs.value.keys()) == set(rs.keys())
    for a in rs:
        assert len(rs[a]) == (3 if target is not None else 2)
        assert len(rs.samples[a]) == rs[a][1]
        assert len(rs.traces[a]) == rs[a][1]
        assert all(isinstance(tr, tuple) for tr in rs.traces[a])
        assert [tr[-1] for tr in rs.traces[a]] == rs.samples[a]

    # Projection, spread, and pool all work on Rust Stats
    best_a = search.best(rs)
    proj = search.projection(rs, best_a, s.turn)
    assert proj is not None and proj["rollouts"] == rs[best_a][1]
    sp = search.spread(rs)
    assert sp[best_a]["p10"] <= sp[best_a]["p50"] <= sp[best_a]["p90"]
    if target is None:
        pooled = search.pool([rs, rs_repeat])
        assert pooled[best_a][1] == 2 * rs[best_a][1]


def test_evaluate_spread_and_forced_move():
    _needs_rust()
    s = _sample_battle_state()
    rs_rows = search.evaluate_spread(s.copy(), max_rollouts=60, rng=random.Random(4), workers=2)
    assert set(rs_rows.keys()) == set(sim.legal_actions(s))
    for r in rs_rows.values():
        assert {"mean", "calibrated", "rollouts", "p10", "p50", "p90", "sd", "se"} <= set(r)
        assert r["p10"] <= r["p50"] <= r["p90"]

    # Forced single action (only REST)
    s.hand = []
    rs_forced = search.evaluate_spread(s.copy(), max_rollouts=24, rng=random.Random(4), workers=1)
    assert list(rs_forced.keys()) == [sim.REST]
    assert rs_forced[sim.REST]["rollouts"] == 24
    assert search.projection(rs_forced, sim.REST, s.turn)["rollouts"] == 24


def test_evaluate_choices():
    _needs_rust()
    copy_item = "アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製(試験・ステージ内5回)"
    a_card = mk("攻め", ["パラメータ+10"], cost=2)
    b_card = mk("守り", ["元気+5"], cost=1, card_type="mental")
    c_card = mk("貯め", ["集中+5"], cost=1)
    s, _ = sim_state((a_card, b_card, c_card), turns=(5.0,) * 6)
    sim.add_stage(s, items=[effects_of(compile_text(copy_item)[0])], now=1)
    expected_vs = set(search.variants(s, 0))
    assert len(expected_vs) == 3

    rs_stats = search.evaluate(s.copy(), max_rollouts=90, rng=random.Random(3), workers=2)
    assert rs_stats.choices[0] in expected_vs
    assert set(k for k in rs_stats.variants if k[0] == 0) == {(0, v) for v in expected_vs}
    assert set(rs_stats.vsamples.keys()) == set(rs_stats.variants.keys())
    rs_rows = search.evaluate_choices(s.copy(), 0, max_rollouts=20, rng=random.Random(5), workers=2)

    assert {r[0] for r in rs_rows} == expected_vs
    assert [len(r) for r in rs_rows] == [4] * len(expected_vs)
    assert rs_rows[0][3] >= rs_rows[-1][3]
    # Mental card (inst 1) meets no choice point -> []
    assert search.evaluate_choices(s.copy(), 1, max_rollouts=10, rng=random.Random(5), workers=1) == []


def test_concurrent_threads_mimicking_road_ahead():
    """Concurrent evaluate + evaluate_choices from threads (like road.py's ahead + start_choice)."""
    _needs_rust()
    s = _sample_battle_state()

    def run_eval(i: int):
        st = search.evaluate(s.copy(), budget=0.05, rng=random.Random(i), workers=2)
        return search.best(st), sum(v[1] for v in st.values())

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(run_eval, range(8)))
    assert all(a in sim.legal_actions(s) and n > 0 for a, n in results)


# ───────────────────────────── 4. Real Stage Snapshots & Traces ─────────────────────────────

def _real_stages_dir() -> Path | None:
    d = os.environ.get("GK_DATA")
    if not d:
        return None
    p = Path(d) / "road" / "stages"
    return p if p.is_dir() else None


def test_real_stage_snapshots_value_and_search():
    _needs_rust()
    sdir = _real_stages_dir()
    if sdir is None:
        pytest.skip("GK_DATA/road/stages not available")
    files = sorted(sdir.glob("*.json"))[:6]
    if not files:
        pytest.skip("no saved stage snapshots")

    checked = 0
    for f in files:
        cfg = ensure_compiled(json.loads(f.read_text()))
        try:
            s, rng = build(cfg, seed=0)
        except Exception:
            continue
        w = search.weights_for(s)
        for _ in range(5):
            if s.done:
                break
            exam = _rust.state_to_exam(s, seed=0)
            assert exam is not None
            assert exam.legal_actions() == sim.legal_actions(s)
            assert abs(exam.heuristic_value() - search.value(s, w)) < 1e-6
            checked += 1
            sim.step(s, rng.choice(sim.legal_actions(s)), rng)

        s0, _ = build(cfg, seed=1)
        rs = search.evaluate(s0.copy(), max_rollouts=80, rng=random.Random(9), workers=2)
        assert set(rs.keys()) == set(sim.legal_actions(s0))
        assert search.best(rs) in sim.legal_actions(s0)
    assert checked >= 10


def test_real_trace_snapshot_mid_battle_search():
    _needs_rust()
    d = os.environ.get("GK_DATA")
    if not d:
        pytest.skip("GK_DATA not set")
    tdir = Path(d) / "road" / "traces"
    cfgs = sorted(tdir.glob("*.config.json"))[:3] if tdir.is_dir() else []
    if not cfgs:
        pytest.skip("no saved trace snapshots")
    for cf in cfgs:
        cfg = ensure_compiled(json.loads(cf.read_text()))
        s, rng = build(cfg, seed=2)
        for _ in range(4):
            if s.done:
                break
            sim.step(s, rng.choice(sim.legal_actions(s)), rng)
        if not s.done:
            st = search.evaluate(s.copy(), max_rollouts=40, rng=random.Random(1), workers=2)
            assert set(st.keys()) == set(sim.legal_actions(s))
            assert search.best(st) in sim.legal_actions(s)


# ───────────────────────────── 5. Memsets Coupled Deck Evaluator ─────────────────────────────

def test_memsets_rollout_decks():
    _needs_rust()
    cat = json.loads(MEMSET_FIXTURE.read_text())
    mems = memsets.memories(cat)
    model = memsets.StatModel.fit(mems)
    cfg = memsets.set_config(mems, memsets.MemSet("世界一可愛い私#0", ("世界一可愛い私#1",)), MEMSET_BASES, model)
    assert cfg is not None
    good_deck = list(cfg["deck"])
    weak_deck = ["アピールの基本"] * len(good_deck)

    rs_rows = memsets.rollout_decks(cfg, [good_deck, weak_deck], n_deals=16, seed0=100, coupled=True, workers=2)
    rs_again = memsets.rollout_decks(cfg, [good_deck, weak_deck], n_deals=16, seed0=100, coupled=True, workers=2)
    assert rs_rows == rs_again   # deterministic
    assert len(rs_rows) == 2
    assert rs_rows[0]["mean"] > 1.5 * rs_rows[1]["mean"]
    assert all({"mean", "p10", "p50", "p90", "sd", "scores"} <= set(r) and len(r["scores"]) == 16 for r in rs_rows)


def test_memsets_rank():
    _needs_rust()
    cat = json.loads(MEMSET_FIXTURE.read_text())
    kw = dict(subs=2, seeds=16, n0=8, race_seeds=2, race_block=2, rollouts=8, jobs=2)

    r1 = memsets.rank(cat, MEMSET_BASES, **kw)
    r2 = memsets.rank(cat, MEMSET_BASES, **kw)
    r1_cmp, r2_cmp = copy.deepcopy(r1), copy.deepcopy(r2)
    r1_cmp["stability"].pop("seconds")
    r2_cmp["stability"].pop("seconds")
    assert r1_cmp == r2_cmp   # deterministic with Rust + jobs=2
    assert r1["sets"][0]["race"]["n"] == 2 and r1["sets"][0]["greedy"]["n"] == 16


# ───────────────────────────── 6. Backward-FY Reshuffle Prediction Parity ─────────────────────────────

def test_reshuffle_u_python_rust_parity_across_r1_and_r2():
    _needs_rust()
    from gk.exam import deals

    lib = load_cards()
    deck_names = ["アピールの基本", "ポーズの基本", "表情の基本", "目線の基本", "振る舞いの基本", "ステージングの基本"]
    u = [0.21, 0.77, 0.09, 0.61, 0.34, 0.88, 0.15, 0.49, 0.92, 0.11]
    ru = [[x - 0.001, x + 0.001] for x in u]
    deal = {"order": deck_names, "reshuffle_u": ru}

    s_py = sim.new_state([lib[n] for n in deck_names], [2.0] * 8, 30, random.Random(0), lib=lib, start=False)
    s_py.deck = list(reversed(range(len(deck_names))))
    s_py.known = len(deck_names)
    assert deals.apply(s_py, deal) == len(ru)
    sim.begin(s_py, random.Random(0))

    ex = _rust.state_to_exam(s_py, seed=123)
    assert ex is not None
    assert ex.reshuffle_pos == 0

    for t in range(6):
        assert ex.hand == list(s_py.hand), f"T{t+1} hand mismatch"
        assert ex.deck == list(s_py.deck), f"T{t+1} deck mismatch"
        assert ex.discard == list(s_py.discard), f"T{t+1} discard mismatch"
        assert ex.reshuffle_pos == s_py.reshuffle_pos, f"T{t+1} reshuffle_pos mismatch"
        assert ex.score == s_py.score
        sim.step(s_py, sim.REST, random.Random(t + 7))
        ex.step(sim.REST)
    assert s_py.reshuffle_pos == ex.reshuffle_pos == 15

    # Rust race search also preserves reshuffle_u across worlds (all worlds see pinned R1+R2!)
    s_search = sim.new_state([lib[n] for n in deck_names], [2.0] * 6, 30, random.Random(0), lib=lib, start=False)
    s_search.deck = list(reversed(range(len(deck_names))))
    s_search.known = len(deck_names)
    deals.apply(s_search, deal)
    sim.begin(s_search, random.Random(0))
    st = search.evaluate(s_search.copy(), max_rollouts=24, rng=random.Random(1), workers=2)
    assert set(st.keys()) == set(sim.legal_actions(s_search))
    # With pinned opening + pinned R1, greedy playout scores across worlds should have zero variance for REST!
    rest_samples = st.samples[sim.REST]
    assert len(rest_samples) >= 4 and len(set(rest_samples)) == 1


# ───────────────────────────── 7. Multi-Turn Beam Search (`solver="beam"`) ─────────────────────────────

@pytest.mark.parametrize("objective,target", [
    ("mean", None),
    ("target", 100.0),
    ("upside", None),
    ("safe", None),
    ("mean", 100.0),
])
def test_beam_evaluate_shape_objectives_and_determinism(objective, target):
    _needs_rust()
    s = _sample_battle_state()
    s.known = len(s.deck)

    st1 = search.evaluate(
        s.copy(), max_rollouts=120, rng=random.Random(19), target=target,
        objective=objective, solver="beam:width=12,depth=3,worlds=4", workers=2,
    )
    st2 = search.evaluate(
        s.copy(), max_rollouts=120, rng=random.Random(19), target=target,
        objective=objective, solver="beam:width=12,depth=3,worlds=4", workers=2,
    )
    assert st1 == st2
    assert isinstance(st1, search.Stats)
    assert set(st1.keys()) == set(sim.legal_actions(s))
    assert st1.objective == objective
    assert set(st1.value.keys()) == set(st1.keys())
    for a in st1:
        assert len(st1[a]) == (3 if target is not None else 2)
        assert len(st1.samples[a]) == st1[a][1] >= 1
        assert len(st1.traces[a]) == st1[a][1]
        assert all(isinstance(tr, tuple) for tr in st1.traces[a])
        assert [tr[-1] for tr in st1.traces[a]] == st1.samples[a]

    best_a = search.best(st1)
    proj = search.projection(st1, best_a, s.turn)
    assert proj is not None and proj["rollouts"] == st1[best_a][1]
    sp = search.evaluate_spread(s.copy(), max_rollouts=80, rng=random.Random(19),
                                solver="beam:width=8,depth=2,worlds=4", workers=1)
    assert set(sp.keys()) == set(sim.legal_actions(s))
    assert sp[best_a]["p10"] <= sp[best_a]["p50"] <= sp[best_a]["p90"]


def test_beam_exploits_known_deal_and_reshuffle_u_discard_order():
    _needs_rust()
    from gk.exam import deals

    c_build = mk("準備", ["集中+5"], cost=0, card_type="mental")
    c_fin = mk("大打点", ["パラメータ+100"], cost=0)
    c_fill = mk("空", ["パラメータ+1"], cost=0)
    deck = [c_build, c_fin, c_fill, c_fill, c_fill, c_fill]
    s = sim.new_state(deck, [1.0, 1.0, 1.0, 100.0], 30, random.Random(0), start=False)
    s.hand = [0, 1, 2]
    s.deck = [5, 4, 3]
    s.known = 3
    s.plays_left = 1
    # u_0 in [0.04, 0.06) swaps discard[0] to arr[5] (Turn 4 = 100x), u_1..u_4 no-op.
    deals.apply(s, {"reshuffle_u": [[0.04, 0.06], [0.98, 0.999], [0.98, 0.999], [0.98, 0.999], [0.98, 0.999]]})

    st = search.evaluate(s.copy(), max_rollouts=200, rng=random.Random(7),
                         solver="beam:width=16,depth=4,worlds=4", workers=1)
    assert search.best(st) == 1
    assert st[1][0] > 9000.0 and st[1][0] > st[0][0] * 5.0

    # Compatible with deals.explore (both deterministic and multi-world stats)
    deal = {"tries": [{"plays": [[1, "準備"]], "score": 500}]}
    picked, _why = deals.explore(
        st, search.best(st), lambda a: "SKIP" if a == sim.REST else s.cards[a].name,
        deal, [], z=2.5,
    )
    assert picked == 1


def test_beam_choice_points_and_budget():
    _needs_rust()
    import time

    copy_item = "アクティブスキルカード使用時、手札を1枚まで選択し、山札の一番下に複製(試験・ステージ内5回)"
    c_act = mk("攻め", ["パラメータ+10"], cost=0)
    c_big = mk("大打点", ["パラメータ+80"], cost=0)
    c_small = mk("小打点", ["パラメータ+1"], cost=0)
    s, _ = sim_state((c_act, c_big, c_small, c_small, c_small, c_small), turns=(1.0, 2.0, 5.0, 10.0))
    s.hand = [0, 1, 2]
    s.deck = [3, 4, 5]
    s.known = 3
    sim.add_stage(s, items=[effects_of(compile_text(copy_item)[0])], now=1)
    expected_vs = set(search.variants(s, 0))
    assert len(expected_vs) == 3

    st = search.evaluate(s.copy(), max_rollouts=120, rng=random.Random(3),
                         solver="beam:width=12,depth=3,worlds=4", workers=1)
    assert st.variants
    assert 0 in st.choices
    assert st.choices[0] in expected_vs
    assert st.choices[0][0][0] == "大打点"

    # Tight time budget adherence
    sb = _sample_battle_state()
    sb.known = len(sb.deck)
    t0 = time.perf_counter()
    stb = search.evaluate(sb.copy(), budget=0.05, rng=random.Random(5),
                          solver="beam:width=32,depth=8,worlds=8", workers=2)
    dt = time.perf_counter() - t0
    assert dt < 0.40
    assert all(stb[a][1] >= 1 for a in stb)


def test_road_known_solver_env(monkeypatch):
    from gk.agent.road import known_solver_for

    s = _sample_battle_state()
    s.known = 0
    s.reshuffle_u = ()
    monkeypatch.delenv("GK_KNOWN_SOLVER", raising=False)
    assert known_solver_for(s) is None

    monkeypatch.setenv("GK_KNOWN_SOLVER", "beam:mode=shared")
    assert known_solver_for(s) is None   # unknown deal still uses default race
    s.known = 3
    assert known_solver_for(s) == "beam:mode=shared"
    s.known = 0
    s.reshuffle_u = ((0.1, 0.2),)
    s.reshuffle_pos = 0
    assert known_solver_for(s) == "beam:mode=shared"
    s.reshuffle_pos = 1
    assert known_solver_for(s) is None   # exhausted reshuffle_u falls back to default race


def test_fired_tracing_and_direct_exam_clone():
    _needs_rust()
    c_delay = mk("遅延札", ["次のターン、パラメータ+5", "好印象+3"], cost=0, card_type="mental")
    s, rng = sim_state((c_delay,), turns=(2.0, 2.0, 2.0))
    sim.add_stage(s, items=[effects_of(compile_text("ターン開始時、集中+2")[0])], now=1)

    sim.trace_fired(s, True)
    sim.apply(s, 0, rng)
    # Copy must NOT inherit fired_log tracing
    c_copy = s.copy()
    sim.end_turn(c_copy, random.Random(0))
    assert sim.take_fired(c_copy) == []

    sim.end_turn(s, rng)
    fired = sim.take_fired(s)
    kinds = [rec[0] for rec in fired]
    assert "impression_hit" in kinds
    assert "delayed" in kinds
    assert "trigger" in kinds
    assert sim.take_fired(s) == []

    # In-place container mutations flush cleanly to direct `to_exam()` clone
    s.tbuff["bad"] = 2
    s.deck.append(0)
    ex = _rust.state_to_exam(s, seed=7)
    assert ex.tbuff.get("bad") == 2
    assert ex.deck[-1] == 0
    sim.trace_fired(s, False)


# ───────────────────────────── 8. Default Distilled Policy (`q_v2.npz`) ─────────────────────────────

def test_distill_policy_discovery_and_env_overrides(monkeypatch, tmp_path):
    fake_data = tmp_path / "data"
    fake_home = tmp_path / "home"
    data_model = fake_data / "models" / "q_v2.npz"
    cache_model = fake_home / ".cache" / "gk-research" / "q_v2.npz"
    explicit_model = tmp_path / "custom_q.npz"

    monkeypatch.setenv("GK_DATA", str(fake_data))
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("GK_DISTILL_POLICY", raising=False)
    monkeypatch.delenv("GK_DISTILL_PLANS", raising=False)

    # Missing everywhere -> graceful None fallback
    assert _rust.default_policy_path() is None
    assert _rust.policy_for_plan("アノマリー", budget=0.25) is None
    assert _rust.resolve_policy_model(plan="アノマリー", budget=0.25) is None

    # Falls back to ~/.cache/gk-research/q_v2.npz when $GK_DATA/models/q_v2.npz is absent
    cache_model.parent.mkdir(parents=True)
    cache_model.write_bytes(b"cache")
    assert _rust.default_policy_path() == cache_model.resolve()

    # Prefers $GK_DATA/models/q_v2.npz over ~/.cache/gk-research/q_v2.npz
    data_model.parent.mkdir(parents=True)
    data_model.write_bytes(b"data")
    assert _rust.default_policy_path() == data_model.resolve()

    # GK_DISTILL_POLICY=none / 0 forces heuristic-only
    for off in ("none", "0", "NONE", "off"):
        monkeypatch.setenv("GK_DISTILL_POLICY", off)
        assert _rust.default_policy_path() is None
        assert _rust.policy_for_plan("アノマリー", budget=1.0) is None

    # Explicit GK_DISTILL_POLICY path overrides discovery; missing explicit path falls back to None
    monkeypatch.setenv("GK_DISTILL_POLICY", str(explicit_model))
    assert _rust.default_policy_path() is None
    explicit_model.write_bytes(b"explicit")
    assert _rust.default_policy_path() == explicit_model.resolve()


def test_distill_policy_hybrid_plan_selection(monkeypatch, tmp_path):
    fake_model = tmp_path / "q_v2.npz"
    fake_model.write_bytes(b"x")
    monkeypatch.setenv("GK_DISTILL_POLICY", str(fake_model))
    monkeypatch.delenv("GK_DISTILL_PLANS", raising=False)

    # Timed search at budget < 0.5s: hybrid (アノマリー uses q_v2; センス and ロジック use heuristic)
    assert _rust.policy_for_plan("アノマリー", budget=0.25) == fake_model.resolve()
    assert _rust.policy_for_plan("anomaly", budget=0.25) == fake_model.resolve()
    assert _rust.policy_for_plan("センス", budget=0.25) is None
    assert _rust.policy_for_plan("sense", budget=0.25) is None
    assert _rust.policy_for_plan("ロジック", budget=0.25) is None
    assert _rust.policy_for_plan("logic", budget=0.25) is None
    assert _rust.policy_for_plan("", budget=0.25) is None

    # budget >= 0.5s or budget=None (greedy / fixed max_rollouts): all 3 plans use q_v2 when prefer_heuristic=False
    for b in (0.5, 1.0, None):
        assert _rust.policy_for_plan("アノマリー", budget=b) == fake_model.resolve()
        assert _rust.policy_for_plan("センス", budget=b) == fake_model.resolve()
        assert _rust.policy_for_plan("ロジック", budget=b) == fake_model.resolve()
    assert _rust.policy_for_plan(None, budget=None) == fake_model.resolve()
    assert _rust.policy_for_plan("", budget=1.0) is None

    # prefer_heuristic=True bypasses q_v2 across all budgets when GK_DISTILL_PLANS is unset
    for b in (0.25, 0.5, 1.0, None):
        assert _rust.policy_for_plan("ロジック", budget=b, prefer_heuristic=True) is None
        assert _rust.policy_for_plan("センス", budget=b, prefer_heuristic=True) is None

    # GK_DISTILL_PLANS=all enables ロジック and センス even at budget < 0.5s or prefer_heuristic=True
    monkeypatch.setenv("GK_DISTILL_PLANS", "all")
    assert _rust.policy_for_plan("ロジック", budget=0.25) == fake_model.resolve()
    assert _rust.policy_for_plan("ロジック", budget=1.0, prefer_heuristic=True) == fake_model.resolve()
    assert _rust.policy_for_plan("センス", budget=0.25) == fake_model.resolve()
    assert _rust.policy_for_plan("センス", budget=1.0, prefer_heuristic=True) == fake_model.resolve()
    assert _rust.policy_for_plan("", budget=0.25) == fake_model.resolve()

    # GK_DISTILL_PLANS=ロジック restricts to ロジック (and overrides prefer_heuristic=True)
    monkeypatch.setenv("GK_DISTILL_PLANS", "ロジック")
    assert _rust.policy_for_plan("ロジック", budget=0.25) == fake_model.resolve()
    assert _rust.policy_for_plan("ロジック", budget=1.0, prefer_heuristic=True) == fake_model.resolve()
    assert _rust.policy_for_plan("センス", budget=0.25) is None

    # GK_DISTILL_PLANS=none disables all plans
    monkeypatch.setenv("GK_DISTILL_PLANS", "none")
    assert _rust.policy_for_plan("アノマリー", budget=1.0) is None


def test_search_distill_policy_wiring_cache_and_determinism(monkeypatch):
    _needs_rust()
    policy_path = _rust.default_policy_path()
    if policy_path is None:
        pytest.skip("q_v2.npz not present on this box")

    # Caching: repeated distill_model loads return the exact same Rust Arc handle (zero disk I/O)
    m1 = _rust.distill_model(policy_path)
    m2 = _rust.distill_model(policy_path)
    assert m1 is not None and m1 is m2

    # Build a real アノマリー state so plan_of(s) == "アノマリー" (which still defaults to q_v2.npz)
    lib = load_cards()
    anom_cards = [c for c in lib.values() if c.plan == "アノマリー" and not c.unique][:6]
    s = sim.new_state(anom_cards, [3.0] * 6, 30, random.Random(0), lib=lib)
    assert search.plan_of(s) == "アノマリー"

    # Default policy is deterministic and matches explicit policy_path=q_v2.npz
    st_default = search.evaluate(s.copy(), max_rollouts=64, rng=random.Random(13), workers=2)
    st_explicit = search.evaluate(s.copy(), max_rollouts=64, rng=random.Random(13), workers=2,
                                  policy_path=policy_path)
    assert st_default == st_explicit

    # Explicit policy_path="none" matches GK_DISTILL_POLICY=none (heuristic-only)
    st_none = search.evaluate(s.copy(), max_rollouts=64, rng=random.Random(13), workers=2,
                              policy_path="none")
    monkeypatch.setenv("GK_DISTILL_POLICY", "none")
    st_env_none = search.evaluate(s.copy(), max_rollouts=64, rng=random.Random(13), workers=2)
    assert st_none == st_env_none

    # playout, evaluate_spread, and evaluate_choices also accept policy_path cleanly
    monkeypatch.delenv("GK_DISTILL_POLICY", raising=False)
    p1 = search.playout(s.copy(), rng=random.Random(21))
    p2 = search.playout(s.copy(), rng=random.Random(21), policy_path=policy_path)
    assert p1 == p2
    sp1 = search.evaluate_spread(s.copy(), max_rollouts=32, rng=random.Random(7), workers=1)
    sp2 = search.evaluate_spread(s.copy(), max_rollouts=32, rng=random.Random(7), workers=1,
                                 policy_path=policy_path)
    assert sp1 == sp2
    assert search.evaluate_choices(s.copy(), sim.REST, max_rollouts=16, rng=random.Random(7),
                                   workers=1, policy_path="none") == []


def test_logic_and_sense_decks_bypass_distill_in_live_battle_search(monkeypatch):
    """Wave 42A + Wave 54A: Logic (ロジック: 好印象 & やる気) and Sense (センス) decks bypass
    q_v2.npz in live battle search, while アノマリー and explicit GK_DISTILL_PLANS / policy_path
    overrides still load q_v2.npz."""
    _needs_rust()
    monkeypatch.delenv("GK_DISTILL_POLICY", raising=False)
    monkeypatch.delenv("GK_DISTILL_PLANS", raising=False)
    policy_path = _rust.default_policy_path()
    if policy_path is None:
        pytest.skip("q_v2.npz not present on this box")

    lib = load_cards()

    # 1. Logic 好印象 (Impression) deck: should_use_heuristic() is True -> default matches policy_path="none"
    imp_deck = [
        "笑顔の基本", "笑顔の基本", "セリフの基本", "ファンサの基本", "目線の基本",
        "もう怖くないから", "ラブリーウインク+", "みんな大好き+",
    ]
    s_imp = sim.new_state([lib[n] for n in imp_deck], [3.0] * 6, 30, random.Random(0), lib=lib)
    assert search.plan_of(s_imp) == "ロジック"
    exam_imp = _rust.state_to_exam(s_imp, seed=0)
    assert exam_imp.logic_specialty() == "impression"
    assert exam_imp.should_use_heuristic() is True

    st_imp_default = search.evaluate(s_imp.copy(), max_rollouts=48, rng=random.Random(19), workers=1)
    st_imp_none = search.evaluate(
        s_imp.copy(), max_rollouts=48, rng=random.Random(19), workers=1, policy_path="none"
    )
    assert st_imp_default == st_imp_none

    p_imp_default = search.playout(s_imp.copy(), rng=random.Random(23))
    p_imp_none = search.playout(s_imp.copy(), rng=random.Random(23), policy_path="none")
    assert p_imp_default == p_imp_none

    # 2. Logic やる気 (Motivation) deck: should_use_heuristic() is True (Wave 42A) -> default matches policy_path="none"
    mot_deck = [
        "笑顔の基本", "笑顔の基本", "セリフの基本", "ファンサの基本", "目線の基本",
        "イメトレ+", "元気な挨拶+", "ハートの合図+",
    ]
    s_mot = sim.new_state([lib[n] for n in mot_deck], [3.0] * 6, 30, random.Random(0), lib=lib)
    assert search.plan_of(s_mot) == "ロジック"
    exam_mot = _rust.state_to_exam(s_mot, seed=0)
    assert exam_mot.logic_specialty() == "motivation"
    assert exam_mot.should_use_heuristic() is True

    st_mot_default = search.evaluate(s_mot.copy(), max_rollouts=48, rng=random.Random(19), workers=1)
    st_mot_none = search.evaluate(
        s_mot.copy(), max_rollouts=48, rng=random.Random(19), workers=1, policy_path="none"
    )
    assert st_mot_default == st_mot_none

    p_mot_default = search.playout(s_mot.copy(), rng=random.Random(23))
    p_mot_none = search.playout(s_mot.copy(), rng=random.Random(23), policy_path="none")
    assert p_mot_default == p_mot_none

    # 3. Explicit GK_DISTILL_PLANS=ロジック / all still overrides the Logic bypass for both specialties
    for env_val in ("ロジック", "all"):
        monkeypatch.setenv("GK_DISTILL_PLANS", env_val)
        st_imp_forced = search.evaluate(s_imp.copy(), max_rollouts=48, rng=random.Random(19), workers=1)
        st_imp_explicit = search.evaluate(
            s_imp.copy(), max_rollouts=48, rng=random.Random(19), workers=1, policy_path=policy_path
        )
        assert st_imp_forced == st_imp_explicit

        st_mot_forced = search.evaluate(s_mot.copy(), max_rollouts=48, rng=random.Random(19), workers=1)
        st_mot_explicit = search.evaluate(
            s_mot.copy(), max_rollouts=48, rng=random.Random(19), workers=1, policy_path=policy_path
        )
        assert st_mot_forced == st_mot_explicit
    monkeypatch.delenv("GK_DISTILL_PLANS", raising=False)

    # 4. センス also bypasses q_v2.npz by default (Wave 54A: should_use_heuristic() is True),
    #    while explicit GK_DISTILL_PLANS=センス / all and policy_path=q_v2.npz still load q_v2.npz.
    sense_deck = [
        "表情の基本", "リアクションの基本", "ステージングの基本", "振る舞いの基本",
        "アピールの基本", "ポーズの基本", "ファンサ", "軽い足取り", "魅惑の視線", "国民的アイドル",
    ]
    s_sense = sim.new_state([lib[n] for n in sense_deck], [3.0] * 6, 30, random.Random(0), lib=lib)
    assert search.plan_of(s_sense) == "センス"
    assert _rust.state_to_exam(s_sense, seed=0).should_use_heuristic() is True
    assert search.evaluate(s_sense.copy(), max_rollouts=32, rng=random.Random(19), workers=1) == search.evaluate(
        s_sense.copy(), max_rollouts=32, rng=random.Random(19), workers=1, policy_path="none"
    )
    assert search.playout(s_sense.copy(), rng=random.Random(23)) == search.playout(
        s_sense.copy(), rng=random.Random(23), policy_path="none"
    )
    for env_val in ("センス", "all"):
        monkeypatch.setenv("GK_DISTILL_PLANS", env_val)
        assert search.evaluate(s_sense.copy(), max_rollouts=32, rng=random.Random(19), workers=1) == search.evaluate(
            s_sense.copy(), max_rollouts=32, rng=random.Random(19), workers=1, policy_path=policy_path
        )
    monkeypatch.delenv("GK_DISTILL_PLANS", raising=False)

    # 5. アノマリー retains q_v2.npz (should_use_heuristic() is False)
    anom_cards = [c for c in lib.values() if c.plan == "アノマリー" and not c.unique][:6]
    s_anom = sim.new_state(anom_cards, [3.0] * 6, 30, random.Random(0), lib=lib)
    assert search.plan_of(s_anom) == "アノマリー"
    assert _rust.state_to_exam(s_anom, seed=0).should_use_heuristic() is False
    assert search.evaluate(s_anom.copy(), max_rollouts=32, rng=random.Random(19), workers=1) == search.evaluate(
        s_anom.copy(), max_rollouts=32, rng=random.Random(19), workers=1, policy_path=policy_path
    )


def test_nested2_solver_through_gk_py_and_search_evaluate():
    _needs_rust()
    lib = load_cards()
    deck_names = [
        "笑顔の基本", "セリフの基本", "ファンサの基本", "目線の基本",
        "ラブリーウインク+", "イメトレ+", "元気な挨拶+", "ハートの合図+",
    ]
    s = sim.new_state([lib[n] for n in deck_names], [2.0, 2.5, 3.0, 4.0], 30, random.Random(7), lib=lib)
    assert "nested2" in search.SOLVERS

    base, cfg = search.parse_solver("nested2:worlds=16,rollouts=4")
    assert base == "nested2"
    assert cfg["worlds"] == 16
    assert cfg["leaf_rollouts"] == 4

    # Determinism across repeated calls and worker counts
    st1 = search.evaluate(s.copy(), solver="nested2:worlds=6,rollouts=2", rng=random.Random(55), workers=1)
    st1_rep = search.evaluate(s.copy(), solver="nested2:worlds=6,rollouts=2", rng=random.Random(55), workers=1)
    st2 = search.evaluate(s.copy(), solver="nested2:worlds=6,rollouts=2", rng=random.Random(55), workers=2)
    assert dict(st1) == dict(st1_rep) == dict(st2)
    assert st1.value == st1_rep.value == st2.value
    assert search.best(st1) == search.best(st2)
    for a, (mean, n) in st1.items():
        assert n == 6
        assert len(st1.samples[a]) == 6
        assert abs(mean - sum(st1.samples[a]) / 6.0) < 1e-6

    # BattleUtility respected via PyExam.nested2_evaluate
    s_util = s.copy()
    sim.set_battle_utility(s_util, {"kind": "final", "hp_weight": 0.0, "drink_weight": 0.0})
    st_util = search.evaluate(s_util, solver="nested2:worlds=4,rollouts=2", rng=random.Random(55), workers=2)
    assert abs(st_util[sim.REST][0] - st1[sim.REST][0]) > 1.0

    # Single-action fast path
    s_single = s.copy()
    s_single.hand = []
    st_single = search.evaluate(s_single, solver="nested2:worlds=16,rollouts=4", rng=random.Random(1), workers=2)
    assert list(st_single.keys()) == [sim.REST]
    assert st_single[sim.REST][1] == 0

    # 2-stage nested2 parsing and determinism across worker counts
    base2, cfg2 = search.parse_solver("nested2:worlds=32,rollouts=4,stage1=64,topk=3,model=none")
    assert base2 == "nested2"
    assert cfg2["worlds"] == 32
    assert cfg2["leaf_rollouts"] == 4
    assert cfg2["stage1_rollouts"] == 64
    assert cfg2["top_k"] == 3
    assert cfg2["model_disabled"] is True

    st2_w1 = search.evaluate(
        s.copy(),
        solver="nested2:worlds=6,rollouts=2,stage1=32,topk=2,model=none",
        rng=random.Random(77),
        workers=1,
    )
    st2_w2 = search.evaluate(
        s.copy(),
        solver="nested2:worlds=6,rollouts=2,stage1=32,topk=2,model=none",
        rng=random.Random(77),
        workers=2,
    )
    assert dict(st2_w1) == dict(st2_w2)
    assert st2_w1.value == st2_w2.value
    assert search.best(st2_w1) == search.best(st2_w2)


def test_endgame_solver_through_gk_py_and_search_evaluate():
    _needs_rust()
    lib = load_cards()
    deck_names = [
        "笑顔の基本", "セリフの基本", "ファンサの基本", "目線の基本",
        "ラブリーウインク+", "イメトレ+", "元気な挨拶+", "ハートの合図+",
    ]
    # 4-turn exam starting at turn 1 -> rem_turns == 4 (> 2)
    s4 = sim.new_state([lib[n] for n in deck_names], [2.0, 2.5, 3.0, 4.0], 30, random.Random(11), lib=lib)
    ex4 = _rust.state_to_exam(s4, seed=0)
    assert ex4.can_use_endgame(2) is False
    assert ex4.can_use_endgame(4) is True

    # 2-turn exam starting at turn 1 -> rem_turns == 2 (<= 2)
    s2 = sim.new_state([lib[n] for n in deck_names], [3.0, 4.0], 30, random.Random(11), lib=lib)
    ex2 = _rust.state_to_exam(s2, seed=0)
    assert ex2.can_use_endgame(2) is True
    assert ex2.can_use_endgame(1) is False

    # parse_solver supports endgame=2 on race, beam, and nested2
    base_r, cfg_r = search.parse_solver("race:endgame=2")
    assert base_r == "race"
    assert cfg_r["endgame_turns"] == 2
    assert cfg_r["endgame_worlds"] == 32
    assert cfg_r["endgame_node_limit"] == 50_000

    base_n, cfg_n = search.parse_solver("nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2,endgame_worlds=16")
    assert base_n == "nested2"
    assert cfg_n["worlds"] == 32
    assert cfg_n["stage1_rollouts"] == 64
    assert cfg_n["top_k"] == 3
    assert cfg_n["endgame_turns"] == 2
    assert cfg_n["endgame_worlds"] == 16

    # Direct PyExam.endgame_evaluate determinism across workers and matching search.evaluate(endgame_turns=2)
    direct = ex2.endgame_evaluate(max_turns=2, worlds_t2=16, node_limit=50_000, workers=1, seed=12345)
    direct_w2 = ex2.endgame_evaluate(max_turns=2, worlds_t2=16, node_limit=50_000, workers=2, seed=12345)
    assert direct["best"] == direct_w2["best"]
    assert direct["stats"] == direct_w2["stats"]
    assert direct["value"] == direct_w2["value"]

    # Dispatch via solver token `endgame=2` vs explicit `endgame_turns=2` parameter on rem_turns <= 2
    st_tok = search.evaluate(s2.copy(), max_rollouts=8, solver="race:endgame=2", rng=random.Random(99), workers=2)
    st_kw = search.evaluate(s2.copy(), max_rollouts=8, solver="race", rng=random.Random(99), workers=2, endgame_turns=2)
    st_n2 = search.evaluate(
        s2.copy(),
        solver="nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2",
        rng=random.Random(99),
        workers=2,
    )
    assert dict(st_tok) == dict(st_kw) == dict(st_n2)
    assert st_tok.value == st_kw.value == st_n2.value
    assert search.best(st_tok) == search.best(st_kw) == search.best(st_n2)

    # Automatic fallback to base solver when rem_turns > endgame_turns
    st_fb_tok = search.evaluate(s4.copy(), max_rollouts=12, solver="race:endgame=2", rng=random.Random(42), workers=1)
    st_fb_base = search.evaluate(s4.copy(), max_rollouts=12, solver="race", rng=random.Random(42), workers=1)
    assert dict(st_fb_tok) == dict(st_fb_base)
    assert st_fb_tok.value == st_fb_base.value

    st_fb_kw = search.evaluate(
        s4.copy(), max_rollouts=12, solver="race", rng=random.Random(42), workers=1, endgame_turns=2
    )
    assert dict(st_fb_kw) == dict(st_fb_base)

    # BattleUtility respected via PyExam.endgame_evaluate
    s2_util = s2.copy()
    sim.set_battle_utility(s2_util, {"kind": "final", "hp_weight": 0.0, "drink_weight": 0.0})
    st_util = search.evaluate(s2_util, solver="race:endgame=2", rng=random.Random(99), workers=2)
    assert abs(st_util[sim.REST][0] - st_tok[sim.REST][0]) > 1.0

    # evaluate_spread forwards endgame_turns cleanly
    sp = search.evaluate_spread(s2.copy(), solver="race", rng=random.Random(99), workers=2, endgame_turns=2)
    assert set(sp.keys()) == set(st_kw.keys())
    for a in st_kw:
        assert abs(sp[a]["mean"] - st_kw[a][0]) < 1e-6
