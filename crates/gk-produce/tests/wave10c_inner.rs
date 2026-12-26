//! Wave 10C integration tests:
//! - 100% bit-exact `Effort::Lossless` / `InnerPolicy::Full` parity against pre-Wave-10C goldens
//!   (W8/W13/W17 terminal scenarios, greedy battle hoisting, shop `price_drinks_with_options(..., false)`,
//!   `drink_reserve` dedup, and full Sense/Logic/Anomaly campaigns, both with and without `q_v2.npz`)
//! - `InnerPolicy::Screen` and `InnerPolicy::FastInner` determinism, multi-worker determinism,
//!   idol-/plan-agnostic execution across Sense/Logic/Anomaly, and work reduction vs `Full`
//! - `Memo` isolation between `InnerPolicy::Full`, `Screen`, and `FastInner`

mod common;

use common::{
    assert_report_sig, assert_reports_bit_exact, first_idol_for_plan, load_env, load_model,
    w17_greedy_request, w17_visit_request, w8_request,
};
use gk_produce::pick::drink_reserve;
use gk_produce::sim::terminal::{self, Request};
use gk_produce::sim::{
    InnerPolicy, ProduceSimConfig, ProduceSimEnv, measure_inner_policy_run_rows,
    run_in_shared_memo_with_inner_policy, simulate_produce_run,
    simulate_produce_run_with_inner_policy,
};
use gk_produce::{ProduceStageSpec, RolloutOptions};
use serde_json::Value;
use std::time::Instant;

fn w13_shop_request(env: &ProduceSimEnv, workers: usize) -> Value {
    common::w13_shop_request(env, workers, false)
}

/// Bit-exact parity of `Effort::Lossless` / `InnerPolicy::Full` against pre-Wave-10C goldens
/// captured on `1232b6c8` across W8, W13 (guaranteed drink trigger shop), W17 (consult/training),
/// and W17 greedy (`exam_rollouts = 0`, `lesson_rollouts = 0`), with and without `q_v2.npz`.
#[test]
fn lossless_terminal_w8_w13_w17_and_greedy_bit_exact() {
    let Some(env) = load_env() else {
        return;
    };
    let model = load_model();

    // W8 (exercises offer_rerolls + Arc SimState + SearchWorkspace + Memo)
    let w8_none = terminal::evaluate_with_model(&env, serde_json::from_value(w8_request(4)).unwrap(), None).unwrap();
    assert_report_sig(
        "W8 none",
        &w8_none,
        1,
        &[
            (1, &[11274, 10761], 0, 4667282549007974400),
            (3, &[10394, 10148], 0, 4666872156292907008),
            (2, &[4301, 4489], 0, 4661554368305168384),
            (0, &[4057, 3980], 0, 4661055190026158080),
        ],
    );

    // W13 shop (exercises price_drinks_with_options(..., false) with guaranteed trigger + SearchWorkspace)
    let w13_none = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w13_shop_request(&env, 4)).unwrap(),
        None,
    )
    .unwrap();
    assert_report_sig(
        "W13 none",
        &w13_none,
        5,
        &[
            (5, &[11493, 10309], 0, 4667218502455656448),
            (0, &[10973, 10207], 0, 4667047528397537280),
            (1, &[10804, 10276], 0, 4667020040606842880),
            (4, &[10132, 10356], 0, 4666857312885932032),
            (2, &[9475, 10261], 0, 4666650604699910144),
            (3, &[9475, 10252], 0, 4666648130798747648),
        ],
    );

    // W17 final visit (exercises finish_training + consult + custom_slots + duplicate drinks)
    let w17_none = terminal::evaluate_with_model(&env, serde_json::from_value(w17_visit_request(4)).unwrap(), None).unwrap();
    assert_report_sig(
        "W17 none",
        &w17_none,
        0,
        &[
            (0, &[10738, 10907], 0, 4667175346624266240),
            (1, &[10837, 10787], 0, 4667169574188220416),
        ],
    );

    // W17 greedy (exercises play_greedy_battle hoisted compact PoolVocabMap + DistillScratch)
    let w17g_none =
        terminal::evaluate_with_model(&env, serde_json::from_value(w17_greedy_request(4)).unwrap(), None).unwrap();
    assert_report_sig(
        "W17_GREEDY none",
        &w17g_none,
        2,
        &[
            (2, &[10919, 11220], 0, 4667311136310296576),
            (1, &[11021, 10772], 0, 4667216028554493952),
            (0, &[10736, 10737], 0, 4667128067624271872),
        ],
    );

    if let Some(m) = model.as_ref() {
        let w8_m = terminal::evaluate_with_model(&env, serde_json::from_value(w8_request(4)).unwrap(), Some(m)).unwrap();
        assert_report_sig(
            "W8 model",
            &w8_m,
            1,
            &[
                (1, &[10707, 9995], 0, 4666916136758018048),
                (3, &[8843, 10897], 0, 4666651704211537920),
                (2, &[4547, 4614], 0, 4661758327712120832),
                (0, &[4105, 4205], 0, 4661290485514502144),
            ],
        );

        let w13_m = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(w13_shop_request(&env, 4)).unwrap(),
            Some(m),
        )
        .unwrap();
        assert_report_sig(
            "W13 model",
            &w13_m,
            0,
            &[
                (0, &[11304, 10461], 0, 4667208331973099520),
                (3, &[10714, 10300], 0, 4667001898664984576),
                (2, &[10695, 10058], 0, 4666930155531272192),
                (1, &[10714, 10004], 0, 4666920534804529152),
                (5, &[10647, 9957], 0, 4666889198723137536),
                (4, &[10773, 9710], 0, 4666855938496397312),
            ],
        );

        let w17_m =
            terminal::evaluate_with_model(&env, serde_json::from_value(w17_visit_request(4)).unwrap(), Some(m)).unwrap();
        assert_report_sig(
            "W17 model",
            &w17_m,
            0,
            &[
                (0, &[11014, 11005], 0, 4667278150961463296),
                (1, &[10834, 10793], 0, 4667170398821941248),
            ],
        );

        let w17g_m =
            terminal::evaluate_with_model(&env, serde_json::from_value(w17_greedy_request(4)).unwrap(), Some(m)).unwrap();
        assert_report_sig(
            "W17_GREEDY model",
            &w17g_m,
            1,
            &[
                (1, &[11189, 11197], 0, 4667379031153311744),
                (2, &[10737, 11185], 0, 4667251487804489728),
                (0, &[10742, 10730], 0, 4667127792746364928),
            ],
        );
    }
}

/// Bit-exact `simulate_produce_run` parity across Sense, Logic, and Anomaly (idol-agnostic)
/// and `drink_reserve` dedup parity against pre-Wave-10C goldens.
#[test]
fn lossless_sim_run_and_drink_reserve_dedup_bit_exact() {
    let Some(env) = load_env() else {
        return;
    };
    let model = load_model();

    // 1. drink_reserve with duplicate drinks
    let dr_spec = ProduceStageSpec {
        week: Some(12),
        plan: Some("センス".into()),
        exam_kind: Some("final".into()),
        deck: vec![
            "ステップの基本".into(),
            "思考の基本".into(),
            "視線の基本".into(),
            "エキサイト+".into(),
            "情熱ターン+".into(),
            "ハイタッチ+".into(),
            "眠気".into(),
        ],
        drinks: vec!["初星水".into(), "初星水".into(), "ブーストエキス".into()],
        stamina: 34,
        max_stamina: Some(38),
        ..Default::default()
    };
    let dr_opts = RolloutOptions {
        deals: 3,
        seed0: 999,
        workers: 1,
    };
    let dr_none =
        drink_reserve(&dr_spec, &env.cards, &env.drinks, Some(&env.master), dr_opts, None).unwrap();
    assert_eq!(
        dr_none.exam_values.iter().map(|v| v.to_bits()).collect::<Vec<_>>(),
        vec![4604977009477917432, 4604977009477917432, 4606320873360454726]
    );
    assert_eq!(
        dr_none.drink_values.iter().map(|v| v.to_bits()).collect::<Vec<_>>(),
        vec![0, 0, 4589199961266728298]
    );
    if let Some(m) = model.as_ref() {
        let dr_m = drink_reserve(
            &dr_spec,
            &env.cards,
            &env.drinks,
            Some(&env.master),
            dr_opts,
            Some(m),
        )
        .unwrap();
        assert_eq!(
            dr_m.exam_values.iter().map(|v| v.to_bits()).collect::<Vec<_>>(),
            vec![4598485097603795512, 4598485097603795512, 4608190534374526291]
        );
        assert_eq!(
            dr_m.drink_values.iter().map(|v| v.to_bits()).collect::<Vec<_>>(),
            vec![0, 0, 4603652785795879776]
        );
    }

    // 2. Full 18-week sim_run parity across Sense, Logic, and Anomaly
    let expected = [
        (
            "センス",
            (8952, (12726, 3), (31034, 6), [1239, 699, 1476], 24usize),
            (7647, (12668, 3), (5966, 6), [1280, 497, 1197], 25usize),
        ),
        (
            "ロジック",
            // i_card-amao-1-001 (有村麻央【初恋】) is Logic (ロジック);
            // POLICY[PICK-03] routes all Logic decks to the heuristic (same as None).
            (10705, (12851, 3), (47956, 6), [2372, 699, 1052], 25usize),
            (10705, (12851, 3), (47956, 6), [2372, 699, 1052], 25usize),
        ),
        (
            "アノマリー",
            (8625, (12737, 3), (27063, 6), [1800, 590, 897], 26usize),
            (7282, (10855, 3), (6009, 6), [1107, 648, 1114], 24usize),
        ),
    ];

    for (plan, exp_none, exp_model) in expected {
        let idol = first_idol_for_plan(&env, plan);
        let cfg = ProduceSimConfig {
            idol: idol.clone(),
            deals: 2,
            exam_rollouts: Some(4),
            lesson_rollouts: Some(4),
            offer_rerolls: 2,
            ..Default::default()
        };
        let r_none = simulate_produce_run(&env, &cfg, None, 42).unwrap();
        assert_eq!(
            (
                r_none.eval_score,
                (r_none.midterm_score, r_none.midterm_rank),
                (r_none.final_score, r_none.final_rank),
                r_none.stats,
                r_none.deck_size,
            ),
            exp_none,
            "{plan} ({idol}) none mismatch"
        );
        if let Some(m) = model.as_ref() {
            let r_m = simulate_produce_run(&env, &cfg, Some(m), 42).unwrap();
            assert_eq!(
                (
                    r_m.eval_score,
                    (r_m.midterm_score, r_m.midterm_rank),
                    (r_m.final_score, r_m.final_rank),
                    r_m.stats,
                    r_m.deck_size,
                ),
                exp_model,
                "{plan} ({idol}) model mismatch"
            );
        }
    }
}

/// `InnerPolicy::Screen` and `InnerPolicy::FastInner` determinism, multi-worker determinism,
/// no panics across Sense/Logic/Anomaly, and deterministic inner-rollout work reduction vs `Full`.
#[test]
fn inner_policy_screen_and_fast_inner_determinism_all_plans_and_speedup() {
    let Some(env) = load_env() else {
        return;
    };

    // 1. Idol-/plan-agnostic determinism & no panics across Sense, Logic, Anomaly
    for plan in ["センス", "ロジック", "アノマリー"] {
        let idol = first_idol_for_plan(&env, plan);
        let cfg = ProduceSimConfig {
            idol: idol.clone(),
            deals: 2,
            exam_rollouts: Some(2),
            lesson_rollouts: Some(2),
            offer_rerolls: 2,
            ..Default::default()
        };
        for policy in [InnerPolicy::Screen, InnerPolicy::FastInner] {
            let r1 =
                simulate_produce_run_with_inner_policy(&env, &cfg, None, 107, policy).unwrap();
            let r2 =
                simulate_produce_run_with_inner_policy(&env, &cfg, None, 107, policy).unwrap();
            assert_eq!(r1, r2, "{plan} ({idol}) {policy:?} must be deterministic");
            assert!(r1.eval_score > 0);
            assert!(r1.deck_size >= 7);
            if policy == InnerPolicy::Screen {
                // Screen skips speculative 8-page reroll sampling completely.
                assert!(
                    r1.offer_rerolls.is_empty(),
                    "{plan}: Screen must skip reroll sampling"
                );
            }
        }
    }

    // 2. Multi-worker determinism on W13 shop & W17 visit under Screen and FastInner
    for policy in [InnerPolicy::Screen, InnerPolicy::FastInner] {
        let req1: Request = serde_json::from_value(w13_shop_request(&env, 1)).unwrap();
        let req4: Request = serde_json::from_value(w13_shop_request(&env, 4)).unwrap();
        let r1 = terminal::evaluate_with_inner_policy(&env, req1, None, policy).unwrap();
        let r4 = terminal::evaluate_with_inner_policy(&env, req4, None, policy).unwrap();
        assert_reports_bit_exact(&format!("W13 {policy:?} 1w vs 4w"), &r1, &r4);

        let v1: Request = serde_json::from_value(w17_visit_request(1)).unwrap();
        let v4: Request = serde_json::from_value(w17_visit_request(4)).unwrap();
        let rv1 = terminal::evaluate_with_inner_policy(&env, v1, None, policy).unwrap();
        let rv4 = terminal::evaluate_with_inner_policy(&env, v4, None, policy).unwrap();
        assert_reports_bit_exact(&format!("W17 {policy:?} 1w vs 4w"), &rv1, &rv4);
    }

    // 3. Deterministic inner rollout work reduction on a multi-week campaign
    //    (offer_rerolls=2 + final visit + training + drink_reserve)
    let bench_cfg = ProduceSimConfig {
        idol: "葛城リーリヤ【Agitato】".into(),
        deals: 4,
        exam_rollouts: Some(4),
        lesson_rollouts: Some(4),
        offer_rerolls: 2,
        ..Default::default()
    };
    let t_full = Instant::now();
    let (r_full, rows_full) =
        measure_inner_policy_run_rows(&env, &bench_cfg, None, 42, InnerPolicy::Full).unwrap();
    let d_full = t_full.elapsed();

    let t_fast = Instant::now();
    let (r_fast, rows_fast) =
        measure_inner_policy_run_rows(&env, &bench_cfg, None, 42, InnerPolicy::FastInner).unwrap();
    let d_fast = t_fast.elapsed();

    let t_screen = Instant::now();
    let (r_screen, rows_screen) =
        measure_inner_policy_run_rows(&env, &bench_cfg, None, 42, InnerPolicy::Screen).unwrap();
    let d_screen = t_screen.elapsed();

    eprintln!(
        "campaign inner rows & timing (none, deals=4, rollouts=4, rerolls=2): Full={} rows ({:.3}s, eval={}) | FastInner={} rows ({:.3}s, eval={}) | Screen={} rows ({:.3}s, eval={})",
        rows_full,
        d_full.as_secs_f64(),
        r_full.eval_score,
        rows_fast,
        d_fast.as_secs_f64(),
        r_fast.eval_score,
        rows_screen,
        d_screen.as_secs_f64(),
        r_screen.eval_score,
    );
    let rpw_full = rows_full as f64 / r_full.failed_week.unwrap_or(18) as f64;
    let rpw_fast = rows_fast as f64 / r_fast.failed_week.unwrap_or(18) as f64;
    let rpw_screen = rows_screen as f64 / r_screen.failed_week.unwrap_or(18) as f64;
    assert!(
        rows_fast * 2 < rows_full && rows_screen * 2 < rows_full,
        "InnerPolicy::FastInner ({rows_fast} rows) and Screen ({rows_screen} rows) should execute strictly fewer than half the inner rollout rows of Full ({rows_full} rows)"
    );
    assert!(
        rpw_fast < rpw_full && rpw_screen < rpw_full,
        "InnerPolicy::FastInner ({rpw_fast:.1} rows/wk) and Screen ({rpw_screen:.1} rows/wk) should execute strictly fewer inner rollout rows per week than Full ({rpw_full:.1} rows/wk)"
    );
    assert!(r_screen.eval_score > 0 && r_fast.eval_score > 0);
}

/// `Memo` isolation across `InnerPolicy::Full`, `Screen`, and `FastInner`:
/// running `Screen` and `FastInner` in a shared `Memo` must never collide with or alter `Full`.
#[test]
fn memo_isolates_inner_policies() {
    let Some(env) = load_env() else {
        return;
    };
    let cfg = ProduceSimConfig {
        idol: "葛城リーリヤ【Agitato】".into(),
        deals: 1,
        exam_rollouts: Some(2),
        lesson_rollouts: Some(2),
        offer_rerolls: 2,
        ..Default::default()
    };

    let fresh_screen =
        simulate_produce_run_with_inner_policy(&env, &cfg, None, 333, InnerPolicy::Screen)
            .unwrap();
    let fresh_fast =
        simulate_produce_run_with_inner_policy(&env, &cfg, None, 333, InnerPolicy::FastInner)
            .unwrap();
    let fresh_full =
        simulate_produce_run_with_inner_policy(&env, &cfg, None, 333, InnerPolicy::Full).unwrap();

    let (shared_runs, counts) = run_in_shared_memo_with_inner_policy(
        &env,
        &cfg,
        None,
        333,
        &[InnerPolicy::Screen, InnerPolicy::FastInner, InnerPolicy::Full],
    )
    .unwrap();

    assert_eq!(shared_runs[0], fresh_screen, "Screen must match fresh run");
    assert_eq!(shared_runs[1], fresh_fast, "FastInner must match fresh run");
    assert_eq!(shared_runs[2], fresh_full, "Full must not be polluted by Screen/FastInner");

    // Each policy must populate distinct battle keys in the shared Memo.
    let (_w0, b0, _r0) = counts[0];
    let (_w1, b1, _r1) = counts[1];
    let (_w2, b2, _r2) = counts[2];
    assert!(b0 > 0, "expected battles recorded for Screen");
    assert!(
        b1 > b0,
        "FastInner must insert distinct BattleKey entries (b0={b0}, b1={b1})"
    );
    assert!(
        b2 > b1,
        "Full must insert distinct BattleKey entries (b1={b1}, b2={b2})"
    );
}
