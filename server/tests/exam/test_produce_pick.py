"""Tests and Rust speed benchmarks for `gk.exam.produce_pick`."""
from __future__ import annotations

import ast
import time
from pathlib import Path

import pytest

from gk.exam import _rust, produce_pick, rulelang


def _sense_produce_cfg(*, drinks: list[str] | None = None, deck_size: int = 20) -> dict:
    """Realistic mid-to-late 定期公演『初』 センス produce exam config (15–25 cards)."""
    db = rulelang.card_db()
    base = [
        "表情の基本", "リアクションの基本", "ステージングの基本", "振る舞いの基本",
        "アピールの基本", "アピールの基本", "アピールの基本",
        "ポーズの基本", "ポーズの基本", "ポーズの基本",
        "ファンサ", "軽い足取り", "挑戦", "試行錯誤",
        "魅惑の視線", "ハイタッチ", "深呼吸", "静かな意志",
        "バズワード", "シュプレヒコール", "スタンドプレー", "国民的アイドル",
    ]
    deck = [c for c in base if c in db][:deck_size]
    while len(deck) < deck_size:
        deck.append("アピールの基本")
    cfg = {
        "plan": "センス",
        "stamina": 36,
        "max_stamina": 36,
        "mults": {"vo": 4.2, "da": 2.8, "vi": 3.5},
        "turns": ["vo", "da", "vi", "vo", "vi", "da", "vo", "vi", "vo", "da", "vi", "vo"],
        "deck": deck,
        "items": [],
        "events": {},
        "extra_draw": 0,
    }
    if drinks is not None:
        cfg["drinks"] = list(drinks)
    return cfg


def _logic_produce_cfg() -> dict:
    db = rulelang.card_db()
    base = [
        "目線の基本", "盛り上げの基本", "意識の基本", "アイコンタクトの基本",
        "アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
        "可愛い仕草", "気分転換", "手拍子", "元気な挨拶",
        "今日もおはよう", "世界一可愛い私", "届いて！", "ハートの合図",
    ]
    deck = [c for c in base if c in db]
    return {
        "plan": "ロジック",
        "stamina": 38,
        "max_stamina": 38,
        "stats": {"vo": 650, "da": 900, "vi": 720},
        "turn_count": 10,
        "deck": deck,
        "items": [],
        "events": {},
    }


# ───────────────────────────── purity & normalisation ─────────────────────────────

def test_produce_pick_stays_pure_exam_layer():
    src = Path(produce_pick.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = ("agent", "gamehost", "gateway")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not any(f in alias.name.split(".") for f in forbidden), alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not any(f in mod.split(".") for f in forbidden), mod


def test_normalize_state_cfg_from_stats_and_turn_count():
    cfg = produce_pick.normalize_state_cfg(_logic_produce_cfg())
    assert len(cfg["turns"]) == 10
    assert cfg["mults"]["da"] > cfg["mults"]["vi"] > cfg["mults"]["vo"] > 1.0
    # Final 3 turns end lo -> mid -> hi as the game does.
    assert cfg["turns"][-3:] == ["vo", "vi", "da"]
    assert "rules" in cfg


# ───────────────────────────── card picks ─────────────────────────────

def test_rank_card_picks_coupled_and_fast():
    cfg = _sense_produce_cfg(deck_size=20)
    db = rulelang.card_db()
    candidates = [c for c in ("国民的アイドル+", "魅惑の視線+", "アピールの基本") if c in db]
    assert len(candidates) == 3

    # Warmup library load once so timing measures pure evaluation latency.
    produce_pick.rank_card_picks(cfg, candidates[:1], deals=4)

    t0 = time.perf_counter()
    ranked = produce_pick.rank_card_picks(cfg, candidates, allow_skip=True, deals=32)
    elapsed = time.perf_counter() - t0

    assert len(ranked) == len(candidates) + 1
    # Tuple unpacking matches (candidate, mean_score, delta_vs_base, win_rate_vs_base, se).
    cand, mean_score, delta, wr, se = ranked[0]
    assert isinstance(mean_score, float) and mean_score > 0
    assert 0.0 <= wr <= 1.0
    assert se >= 0.0

    # Sorted descending by delta_vs_base.
    deltas = [r.delta_vs_base for r in ranked]
    assert deltas == sorted(deltas, reverse=True)

    # Skip option has exact zero delta / 0.5 tie win-rate / zero SE.
    skip = next(r for r in ranked if r.candidate is None)
    assert skip.delta_vs_base == 0.0
    assert skip.win_rate_vs_base == 0.5
    assert skip.se == 0.0

    # Strong upgraded SSR card strictly beats adding a weak basic card.
    by_name = {r.candidate: r for r in ranked}
    assert by_name["国民的アイドル+"].delta_vs_base > by_name["アピールの基本"].delta_vs_base
    assert by_name["国民的アイドル+"].win_rate_vs_base > 0.5

    # Speed requirement: real Rust coupled evaluation << 0.5s (target < 0.15s).
    assert elapsed < 0.5, f"rank_card_picks took {elapsed:.3f}s (expected < 0.5s)"


def test_rank_card_picks_without_skip_and_with_drinks():
    cfg = _sense_produce_cfg(deck_size=16, drinks=["初星水"])
    ranked = produce_pick.rank_card_picks(
        cfg, ["国民的アイドル+", "アピールの基本"], allow_skip=False, deals=12,
    )
    assert len(ranked) == 2
    assert all(r.candidate is not None for r in ranked)
    assert ranked[0].delta_vs_base >= ranked[1].delta_vs_base


# ───────────────────────────── upgrades ─────────────────────────────

def test_rank_upgrades_explicit_and_auto():
    cfg = _sense_produce_cfg(deck_size=18)
    db = rulelang.card_db()
    upgradable = [c for c in ("ファンサ", "魅惑の視線", "アピールの基本") if c in cfg["deck"] and f"{c}+" in db]
    assert len(upgradable) >= 2

    ranked = produce_pick.rank_upgrades(cfg, upgradable, deals=32)
    assert len(ranked) == len(upgradable)
    assert [r.delta_vs_base for r in ranked] == sorted((r.delta_vs_base for r in ranked), reverse=True)
    # Upgrading cards in a deck should yield non-negative (generally positive) best delta.
    assert ranked[0].delta_vs_base > 0
    assert ranked[0].win_rate_vs_base >= 0.5

    # Auto-discovery when upgradable=None works without error.
    auto = produce_pick.rank_upgrades(cfg, None, deals=8)
    assert len(auto) >= len(upgradable)

    with pytest.raises(ValueError, match="not in the current deck"):
        produce_pick.rank_upgrades(cfg, ["存在しないカードではないが未所持" if False else "可愛い仕草"], deals=4)


# ───────────────────────────── customizations ─────────────────────────────

def test_rank_customs_compiles_variants_and_ranks_above_base():
    from gk.exam import compiler

    cfg = _sense_produce_cfg(deck_size=18)
    assert "ファンサ" in cfg["deck"]
    db = rulelang.card_db()

    # Mix all supported variant input formats:
    # 1. Raw master variant dict (compiled via compiler.compile_custom)
    # 2. Customisation effects record dict (compiled via compiler.compile_custom)
    # 3. Pre-compiled CardRule dict (passed straight through)
    # 4. Raw line list (compiled via compiler.compile_custom)
    # 5. Wrapped {"variant": ..., "base": ...} dict (identical to base -> 0 delta)
    variants = [
        (
            "パラメータ+",
            {"picks": [1], "lines": ["パラメータ+24"], "flags": [], "stamina": 2, "force_stamina": 0, "cost": None},
        ),
        (
            "消費体力減少",
            {"effects": [{"kind": "cost", "stamina": 0}]},
        ),
        (
            "元気+",
            compiler.compile_custom("ファンサ", ["パラメータ+10", "元気+10"], db),
        ),
        (
            "パラメータ+微",
            ["パラメータ+14"],
        ),
        (
            "無変更",
            {"base": "ファンサ", "variant": {"lines": ["パラメータ+10"], "flags": [], "stamina": 2}},
        ),
    ]

    # Warmup
    produce_pick.rank_customs(cfg, "ファンサ", variants[:1], deals=4)

    t0 = time.perf_counter()
    ranked = produce_pick.rank_customs(cfg, "ファンサ", variants, allow_skip=True, deals=24, seed0=5000)
    elapsed = time.perf_counter() - t0
    ranked_repeat = produce_pick.rank_customs(cfg, "ファンサ", variants, allow_skip=True, deals=24, seed0=5000)
    assert ranked == ranked_repeat

    assert len(ranked) == len(variants) + 1
    assert [r.delta_vs_base for r in ranked] == sorted((r.delta_vs_base for r in ranked), reverse=True)

    by_name = {r.candidate: r for r in ranked}
    assert by_name[None].delta_vs_base == 0.0
    assert by_name[None].win_rate_vs_base == 0.5
    assert by_name[None].se == 0.0

    # Identical-to-base variant matches base identically on coupled deals.
    assert by_name["無変更"].delta_vs_base == 0.0
    assert by_name["無変更"].win_rate_vs_base == 0.5
    assert by_name["無変更"].se == 0.0

    # Strong customization ranks clearly above base.
    assert by_name["パラメータ+"].delta_vs_base > 0.0
    assert by_name["パラメータ+"].win_rate_vs_base > 0.5
    assert by_name["パラメータ+"].delta_vs_base > by_name["パラメータ+微"].delta_vs_base

    # Mapping input format and allow_skip=False work too.
    ranked_map = produce_pick.rank_customs(
        cfg, "ファンサ", dict(variants[:2]), allow_skip=False, deals=12, seed0=5000,
    )
    assert len(ranked_map) == 2
    assert all(r.candidate is not None for r in ranked_map)

    with pytest.raises(ValueError, match="not in the current deck"):
        produce_pick.rank_customs(cfg, "可愛い仕草", variants[:1], deals=4)

    assert elapsed < 0.5, f"rank_customs took {elapsed:.3f}s (expected < 0.5s)"


# ───────────────────────────── deletions ─────────────────────────────

def test_rank_deletions_prefers_removing_weak_over_core():
    cfg = _sense_produce_cfg(deck_size=22)
    removable = ["アピールの基本", "ポーズの基本", "国民的アイドル" if "国民的アイドル" in cfg["deck"] else "ファンサ"]
    removable = [c for c in removable if c in cfg["deck"]]

    ranked = produce_pick.rank_deletions(cfg, removable, allow_skip=True, deals=64)
    assert len(ranked) == len(removable) + 1
    assert [r.delta_vs_base for r in ranked] == sorted((r.delta_vs_base for r in ranked), reverse=True)

    by_name = {r.candidate: r for r in ranked}
    # Removing a weak basic card should beat removing a strong card.
    core = "国民的アイドル" if "国民的アイドル" in by_name else "ファンサ"
    assert by_name["アピールの基本"].delta_vs_base > by_name[core].delta_vs_base


# ───────────────────────────── P-drink picks ─────────────────────────────

def test_drink_reserve_preserves_rust_slot_values_through_state_copy():
    import random

    from gk.exam import sim

    names = ["ブーストエキス", "ビタミンドリンク"]
    cfg = {**_sense_produce_cfg(drinks=names), "week": 14, "exam_kind": "final"}
    result = produce_pick.drink_reserve(cfg)
    assert result["drinks"] == names
    assert result["offer_weeks"] == [14, 16]
    assert len(result["drink_values"]) == len(names)
    assert all(0 <= v <= raw for v, raw in zip(result["drink_values"], result["exam_values"]))
    utility = produce_pick.battle_utility_for_week(
        14, is_lesson=True, stamina=25, max_stamina=36, clear_score=380, perfect_score=680,
    )
    assert utility["lesson_eval"]["eval_delta_perfect"] > utility["lesson_eval"]["eval_delta_clear"] > 0
    utility["drink_values"] = result["drink_values"]
    s = sim.new_state([], [1.0] * 8, 25, random.Random(0), start=False, is_lesson=True,
                      drinks=[sim.load_drinks()[n] for n in names])
    sim.set_battle_utility(s, utility)
    copied = sim.battle_utility(s.copy())
    assert copied["drink_values"] == result["drink_values"]
    assert copied["lesson_eval"] == utility["lesson_eval"]

    # Multi-tier Final Exam rival cliffs round-trip cleanly through PyExam
    final_util = produce_pick.battle_utility_for_week(
        18,
        is_lesson=False,
        stamina=36,
        max_stamina=36,
        rivals=[{"min": 320_000, "max": 376_000}, {"min": 208_000, "max": 248_000}, {"min": 78_000, "max": 176_000}],
    )
    assert final_util["kind"] == "final"
    assert final_util["clear_bonus"] == 0.0
    assert len(final_util["segments"]) > 5
    sf = sim.new_state([], [1.0] * 12, 36, random.Random(0), start=False, is_lesson=False)
    sim.set_battle_utility(sf, final_util)
    assert sim.battle_utility(sf.copy())["segments"] == final_util["segments"]


def test_rank_drink_picks_empty_slot_and_speed():
    cfg = _sense_produce_cfg(deck_size=20, drinks=[])
    candidates = ["初星水", "ブーストエキス", "センブリソーダ"]

    # Warmup
    produce_pick.rank_drink_picks(cfg, candidates[:1], deals=4)

    t0 = time.perf_counter()
    ranked = produce_pick.rank_drink_picks(cfg, candidates, max_slots=3, deals=32)
    elapsed = time.perf_counter() - t0

    assert len(ranked) == len(candidates) + 1
    assert [r.delta_vs_base for r in ranked] == sorted((r.delta_vs_base for r in ranked), reverse=True)

    # Best drink strictly beats skipping (empty slots -> free positive exam value).
    best = ranked[0]
    assert best.candidate is not None
    assert best.replace_slot is None
    assert best.replaced is None
    assert best.resulting_drinks == (best.candidate,)
    assert best.delta_vs_base > 0
    assert best.win_rate_vs_base > 0.5

    # Skip row is present and neutral.
    skip = next(r for r in ranked if r.candidate is None)
    assert skip.delta_vs_base == 0.0
    assert skip.resulting_drinks == ()

    assert elapsed < 0.5, f"rank_drink_picks took {elapsed:.3f}s (expected < 0.5s)"


def test_rank_drink_picks_full_slots_evaluates_replacements():
    # Hold 3 low-offense drinks, then offer strong offensive exam drinks.
    cfg = _sense_produce_cfg(deck_size=18, drinks=["烏龍茶", "烏龍茶", "リカバリドリンク"])
    ranked = produce_pick.rank_drink_picks(
        cfg, ["ブーストエキス", "センブリソーダ"], max_slots=3, deals=24,
    )
    # 2 distinct existing drinks (烏龍茶, リカバリドリンク) x 2 candidates + skip = 5 options.
    assert len(ranked) == 5
    best = ranked[0]
    assert best.candidate in ("ブーストエキス", "センブリソーダ")
    assert best.replace_slot in (0, 2)
    assert best.replaced in ("烏龍茶", "リカバリドリンク")
    assert len(best.resulting_drinks) == 3
    assert best.candidate in best.resulting_drinks
    assert best.delta_vs_base > 0

    with pytest.raises(ValueError, match="unknown P-drink"):
        produce_pick.rank_drink_picks(cfg, ["存在しないドリンク"], deals=4)


# ───────────────────────────── weekly schedule heuristic ─────────────────────────────

def test_recommend_week_action_low_stamina_picks_rest():
    status = {
        "week": 4, "total_weeks": 12,
        "stamina": 8, "max_stamina": 40,
        "stats": {"vo": 300, "da": 250, "vi": 280},
        "p_points": 90,
    }
    options = [
        {"kind": "lesson", "stat": "vo", "sp": True},
        {"kind": "lesson", "stat": "da", "sp": False},
        {"kind": "consult"},
        {"kind": "rest"},
    ]
    rec = produce_pick.recommend_week_action(status, options)
    assert rec.kind == "rest"
    assert rec.action == {"kind": "rest"}
    assert "floor" in rec.reason


def test_recommend_week_action_sp_lesson_priority_when_healthy():
    status = {
        "week": 3, "total_weeks": 12,
        "stamina": 34, "max_stamina": 40,
        "stats": {"vo": 240, "da": 220, "vi": 230},
        "stat_weights": {"vo": 1.2, "da": 1.0, "vi": 1.1},
        "p_points": 80,
    }
    options = [
        {"kind": "lesson", "stat": "vo", "sp": False},
        {"kind": "lesson", "stat": "vi", "sp": True},
        {"kind": "allowance"},
        {"kind": "rest"},
    ]
    rec = produce_pick.recommend_week_action(status, options)
    assert rec.kind == "lesson"
    assert rec.stat == "vi"
    assert rec.ranked[0].sp is True


def test_recommend_week_action_stat_cap_balance_avoids_capped_stat():
    status = {
        "week": 9, "total_weeks": 12,
        "stamina": 32, "max_stamina": 40,
        "stats": {"vo": 1485, "da": 500, "vi": 820},
        "stat_caps": {"vo": 1500, "da": 1500, "vi": 1500},
        "stat_weights": {"vo": 1.2, "da": 1.0, "vi": 1.15},
        "p_points": 70,
    }
    options = [
        {"kind": "lesson", "stat": "vo", "sp": True},   # almost capped (15 headroom)
        {"kind": "lesson", "stat": "vi", "sp": False},  # 680 headroom
        {"kind": "rest"},
    ]
    rec = produce_pick.recommend_week_action(status, options)
    assert rec.kind == "lesson"
    assert rec.stat == "vi"


def test_recommend_week_action_oikomi_prep_and_oikomi_choice():
    # Week before 追い込み with middling stamina -> rest to prepare.
    prep_status = {
        "week": 4, "total_weeks": 12,
        "stamina": 16, "max_stamina": 40,
        "stats": {"vo": 300, "da": 260, "vi": 280},
        "next_is_oikomi": True,
        "p_points": 90,
    }
    options = [
        {"kind": "lesson", "stat": "vo", "sp": False},
        {"kind": "rest"},
    ]
    rec = produce_pick.recommend_week_action(prep_status, options)
    assert rec.kind == "rest"
    assert "追い込み" in rec.reason

    # On 追い込み week itself -> pick highest weighted uncapped stat.
    oikomi_status = {
        "week": 5, "total_weeks": 12,
        "stamina": 34, "max_stamina": 40,
        "stats": {"vo": 400, "da": 350, "vi": 420},
        "stat_weights": {"vo": 1.3, "da": 0.9, "vi": 1.0},
    }
    rec2 = produce_pick.recommend_week_action(
        oikomi_status, ["追い込みレッスンVo", "追い込みレッスンDa", "追い込みレッスンVi"],
    )
    assert rec2.kind == "oikomi"
    assert rec2.stat == "vo"


def test_recommend_week_action_consult_when_ppoints_above_threshold():
    status = {
        "week": 10, "total_weeks": 12, "weeks_to_exam": 2,
        "stamina": 32, "max_stamina": 40,
        "stats": {"vo": 850, "da": 700, "vi": 800},
        "p_points": 240,
        "drinks_count": 1, "max_drinks": 3,
        "deck_size": 20,
    }
    options = [
        {"kind": "lesson", "stat": "da", "sp": False},
        {"kind": "consult"},
        {"kind": "allowance"},
        {"kind": "rest"},
    ]
    rec = produce_pick.recommend_week_action(status, options)
    assert rec.kind == "consult"
    assert "Pポイント" in rec.reason

    # With very low P-points, 相談 should lose to a normal lesson.
    poor = {**status, "p_points": 40}
    rec_poor = produce_pick.recommend_week_action(poor, options)
    assert rec_poor.kind != "consult"


def test_recommend_week_action_no_rest_right_before_exam():
    status = {
        "week": 11, "total_weeks": 12, "next_is_exam": True,
        "stamina": 12, "max_stamina": 40,
        "stats": {"vo": 900, "da": 850, "vi": 880},
        "p_points": 200,
    }
    options = [{"kind": "consult"}, {"kind": "rest"}]
    rec = produce_pick.recommend_week_action(status, options)
    assert rec.kind == "consult"


# ───────────────────────────── distilled policy integration ─────────────────────────────

def test_produce_pick_uses_q_v2_on_all_plans_and_respects_overrides(monkeypatch, tmp_path):
    policy_path = _rust.default_policy_path()
    if policy_path is None:
        pytest.skip("q_v2.npz not present on this box")

    # Even on ロジック, produce_pick uses q_v2 by default (0s greedy q_v2 wins all 3 plans & is faster)
    cfg = _logic_produce_cfg()
    db = rulelang.card_db()
    strong_logic = next(c for c in ("ハートの合図+", "可愛い仕草+", "元気な挨拶+", "手拍子+") if c in db)
    cands = [strong_logic, "アピールの基本"]

    # Warmup
    produce_pick.rank_card_picks(cfg, cands[:1], deals=4)

    t0 = time.perf_counter()
    r_default = produce_pick.rank_card_picks(cfg, cands, deals=32, seed0=5000)
    elapsed = time.perf_counter() - t0
    r_explicit = produce_pick.rank_card_picks(cfg, cands, deals=32, seed0=5000, policy_path=policy_path)
    assert r_default == r_explicit
    assert elapsed < 0.5, f"q_v2 rank_card_picks on ロジック took {elapsed:.3f}s (expected < 0.5s)"

    # Explicit policy_path="none" matches GK_DISTILL_POLICY=none (heuristic fallback)
    r_heur_arg = produce_pick.rank_card_picks(cfg, cands, deals=16, seed0=5000, policy_path="none")
    monkeypatch.setenv("GK_DISTILL_POLICY", "none")
    r_heur_env = produce_pick.rank_card_picks(cfg, cands, deals=16, seed0=5000)
    assert r_heur_arg == r_heur_env

    # Graceful fallback when model file is missing
    monkeypatch.delenv("GK_DISTILL_POLICY", raising=False)
    monkeypatch.setenv("GK_DATA", str(tmp_path / "empty_data"))
    monkeypatch.setenv("HOME", str(tmp_path / "empty_home"))
    r_missing = produce_pick.rank_card_picks(cfg, cands, deals=16, seed0=5000)
    assert r_missing == r_heur_arg


# ───────────────────────────── produce_master integration ─────────────────────────────

def test_recommend_week_action_legend_3000_cap_and_idol_weights():
    # Without explicit stat_caps/total_weeks, Legend masterdata supplies cap=3000, W10 midterm, W18 final.
    status_capped = {
        "week": 14,
        "difficulty": "legend",
        "idol": "月村手毬",  # Vo-biased センス idol
        "stamina": 32,
        "max_stamina": 40,
        "stats": {"vo": 2980, "da": 1400, "vi": 1350},
        "p_points": 80,
    }
    options = [
        {"kind": "lesson", "stat": "vo", "sp": True},   # only 20 headroom below 3000 cap
        {"kind": "lesson", "stat": "da", "sp": False},  # 1600 headroom
        {"kind": "rest"},
    ]
    rec = produce_pick.recommend_week_action(status_capped, options)
    assert rec.kind == "lesson"
    assert rec.stat == "da"
    assert "Δ評価値" in rec.reason

    # When Vo is already at the 3000 cap, an SP Vo lesson keeps only the part past clear that the Legend lesson
    # splits over all three stats, so a normal Da lesson beats it.
    at_cap = {**status_capped, "stats": {"vo": 3000, "da": 1400, "vi": 1350}}
    rec_at_cap = produce_pick.recommend_week_action(
        at_cap,
        [{"kind": "lesson", "stat": "vo", "sp": True}, {"kind": "lesson", "stat": "da", "sp": False}],
    )
    assert rec_at_cap.stat == "da"

    # With equal stats at W16 (the last lesson) the idol's final exam decides through the StatPlanner: the gain
    # goes to the stat with the most turns and the highest criterion. 月村手毬 → Vo; 藤田ことね → Da
    # (final 審査基準 weight 0.45 Da > 0.30 Vi > 0.25 Vo).
    equal_stats = {"vo": 1500, "da": 1500, "vi": 1500}
    lesson_opts = [
        {"kind": "lesson", "stat": "vo", "sp": False},
        {"kind": "lesson", "stat": "da", "sp": False},
        {"kind": "lesson", "stat": "vi", "sp": False},
    ]
    rec_temari = produce_pick.recommend_week_action(
        {"week": 16, "difficulty": "legend", "idol": "月村手毬", "stamina": 32, "max_stamina": 40, "stats": equal_stats},
        lesson_opts,
    )
    assert rec_temari.stat == "vo"
    rec_kotone = produce_pick.recommend_week_action(
        {"week": 16, "difficulty": "legend", "idol": "藤田ことね", "stamina": 32, "max_stamina": 40, "stats": equal_stats},
        lesson_opts,
    )
    assert rec_kotone.stat == "da"


def test_recommend_week_action_legend_schedule_knows_w10_midterm_and_w18_final():
    # Week 9 -> W10 midterm is next week (from week_schedule(10).exam_kind == 'midterm'),
    # so resting right before midterm is discouraged even with modest stamina.
    w9_status = {
        "week": 9,
        "difficulty": "legend",
        "stamina": 11,
        "max_stamina": 40,
        "stats": {"vo": 900, "da": 850, "vi": 880},
        "p_points": 220,
    }
    rec_w9 = produce_pick.recommend_week_action(w9_status, [{"kind": "consult"}, {"kind": "rest"}])
    assert rec_w9.kind == "consult"

    # Week 17 -> W18 final is next week (from week_schedule(18).exam_kind == 'final').
    w17_status = {**w9_status, "week": 17}
    rec_w17 = produce_pick.recommend_week_action(w17_status, [{"kind": "consult"}, {"kind": "rest"}])
    assert rec_w17.kind == "consult"


def test_normalize_state_cfg_auto_detects_idol_plan_and_exam_curve():
    cfg_raw = _logic_produce_cfg()
    cfg_raw.pop("plan")
    cfg_raw.pop("turn_count")
    cfg_raw["idol"] = "藤田ことね"
    cfg_raw["week"] = 18
    cfg = produce_pick.normalize_state_cfg(cfg_raw)
    assert cfg["plan"] == "ロジック"
    assert cfg["turn_count"] == 12 and "turns" not in cfg
    # Exact exam curve multipliers for 藤田ことね (Da > Vi > Vo)
    assert cfg["mults"]["da"] > cfg["mults"]["vi"] > cfg["mults"]["vo"] > 1.0


def test_produce_pick_graceful_fallback_when_masterdata_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("GK_DATA", str(tmp_path / "no_master"))
    assert produce_pick.idol_stat_weights("藤田ことね") is None
    rec = produce_pick.recommend_week_action(
        {
            "week": 14,
            "difficulty": "legend",
            "idol": "月村手毬",
            "stamina": 32,
            "max_stamina": 40,
            "stats": {"vo": 2980, "da": 1400, "vi": 1350},
        },
        [{"kind": "lesson", "stat": "vo", "sp": True}, {"kind": "lesson", "stat": "da", "sp": False}],
    )
    assert rec.kind == "lesson"
    assert rec.stat == "da"


@pytest.mark.parametrize("qualifying", [20, 21, 22])
def test_medal_rechecks_candidate_deck(qualifying):
    basic = "視線の基本"
    rare = (["ファンサ", "ハイタッチ", "静かな意志"] * 8)[:qualifying]
    cfg = dict(deck=[basic, *rare], items=["はつぼしメダル（橙）"], turns=["vo"] * 8)
    deletes = {r.candidate: r for r in produce_pick.rank_deletions(cfg, [basic, rare[0]], deals=16)}
    upgrade, = produce_pick.rank_upgrades(cfg, [basic], deals=16)
    for row in (deletes[basic], upgrade):
        assert (row.delta_vs_base == row.se == 0) == (qualifying >= 21)

    # Compare with the same reduced deck without any item. A 21→20 deletion
    # must lose both the exclusion and the five turns of good condition.
    reduced = dict(cfg, deck=[basic, *rare[1:]], items=[])
    plain = produce_pick.eval_deck(reduced, deals=16)
    assert (deletes[rare[0]].mean_score == plain["mean"]) == (qualifying <= 21)
