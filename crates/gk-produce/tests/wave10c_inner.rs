//! Wave 10C integration tests:
//! - 100% bit-exact `Effort::Lossless` / `InnerPolicy::Full` parity against pre-Wave-10C goldens
//!   (W8/W13/W17 terminal scenarios, greedy battle hoisting, shop `price_drinks_with_options(..., false)`,
//!   `drink_reserve` dedup, and full Sense/Logic/Anomaly campaigns, both with and without `q_v2.npz`)
//! - `InnerPolicy::Screen` and `InnerPolicy::FastInner` determinism, multi-worker determinism,
//!   idol-/plan-agnostic execution across Sense/Logic/Anomaly, and work reduction vs `Full`
//! - `Memo` isolation between `InnerPolicy::Full`, `Screen`, and `FastInner`

use gk_exam::DistillModel;
use gk_produce::loadout::{
    AccountBonus, InvSupport, LoadoutSpec, build_loadout_with_account, resolve_support,
};
use gk_produce::pick::drink_reserve;
use gk_produce::sim::terminal::{self, Report, Request};
use gk_produce::sim::{
    InnerPolicy, ProduceSimConfig, ProduceSimEnv, measure_inner_policy_run_rows,
    run_in_shared_memo_with_inner_policy, simulate_produce_run,
    simulate_produce_run_with_inner_policy,
};
use gk_produce::{ProduceStageSpec, RolloutOptions};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::time::Instant;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf()
}

fn data_dir() -> PathBuf {
    std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| repo_root().join("data"))
}

fn load_env() -> Option<ProduceSimEnv> {
    let data = data_dir();
    if !data.join("master/produce_hajime_legend.json").is_file() {
        return None;
    }
    Some(ProduceSimEnv::load(data.join("master"), repo_root().join("server/gk/exam/rules")).unwrap())
}

fn load_model() -> Option<DistillModel> {
    let p = data_dir().join("models/q_v2.npz");
    p.is_file().then(|| DistillModel::load(p).unwrap())
}

fn first_idol_for_plan(env: &ProduceSimEnv, plan: &str) -> String {
    env.master
        .idols
        .iter()
        .filter(|(_, info)| info.plan == plan && !info.signature_card_name.is_empty())
        .map(|(id, _)| id.clone())
        .min()
        .unwrap()
}

fn assert_report_sig(
    label: &str,
    rep: &Report,
    expected_best: usize,
    expected_ranked: &[(usize, &[i32], usize, u64)],
) {
    assert_eq!(rep.best_index, expected_best, "{label}: best_index mismatch");
    assert_eq!(
        rep.ranked.len(),
        expected_ranked.len(),
        "{label}: ranked len mismatch"
    );
    for (got, &(idx, grades, passes, mean_bits)) in rep.ranked.iter().zip(expected_ranked) {
        assert_eq!(got.index, idx, "{label}: rank index mismatch");
        assert_eq!(got.grades.as_slice(), grades, "{label}: grades mismatch");
        assert_eq!(got.passes, passes, "{label}: passes mismatch");
        assert_eq!(
            got.mean_grade.to_bits(),
            mean_bits,
            "{label}: mean_grade bits mismatch"
        );
    }
}

fn assert_reports_bit_exact(label: &str, a: &Report, b: &Report) {
    assert_eq!(a.best_index, b.best_index, "{label}: best_index");
    assert_eq!(a.ranked.len(), b.ranked.len(), "{label}: ranked.len()");
    for (x, y) in a.ranked.iter().zip(&b.ranked) {
        assert_eq!(x.index, y.index, "{label}: index");
        assert_eq!(x.grades, y.grades, "{label}: grades");
        assert_eq!(x.passes, y.passes, "{label}: passes");
        assert_eq!(
            x.mean_grade.to_bits(),
            y.mean_grade.to_bits(),
            "{label}: mean_grade"
        );
        assert_eq!(
            x.delta_vs_base.to_bits(),
            y.delta_vs_base.to_bits(),
            "{label}: delta_vs_base"
        );
        assert_eq!(
            x.paired_se_vs_base.to_bits(),
            y.paired_se_vs_base.to_bits(),
            "{label}: paired_se_vs_base"
        );
        assert_eq!(
            x.win_rate_vs_base.to_bits(),
            y.win_rate_vs_base.to_bits(),
            "{label}: win_rate_vs_base"
        );
    }
}

fn w8_request(workers: usize) -> Value {
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 4,
            "lesson_rollouts": 4,
            "offer_rerolls": 2
        },
        "week": 8,
        "stats": [620, 410, 710],
        "stamina": 24,
        "max_stamina": 38,
        "p_points": 180,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト", "トークタイム", "無自覚チャーム", "眠気"
        ],
        "drinks": ["初星水", "初星水"],
        "items": [],
        "rerolls_left": 2,
        "seeds": [11, 22],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "save" },
            { "kind": "card", "name": "情熱ターン+", "price": 0 },
            { "kind": "card", "name": "ハイタッチ+", "price": 0 },
            { "kind": "reroll", "allow_skip": true, "family": null }
        ]
    })
}

fn w13_shop_request(env: &ProduceSimEnv, workers: usize) -> Value {
    let cats = env.catalogs.as_ref().unwrap();
    let trig_support = build_loadout_with_account(
        cats,
        &LoadoutSpec {
            supports: vec![
                resolve_support(
                    cats,
                    &InvSupport {
                        id: Some("s_card-3-0070".into()),
                        level: Some(40),
                        ..Default::default()
                    },
                )
                .unwrap(),
            ],
            memories: vec![],
        },
        "センス",
        AccountBonus::none(),
    )
    .unwrap();
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "support": trig_support,
            "deals": 2,
            "exam_rollouts": 4,
            "lesson_rollouts": 4,
            "offer_rerolls": 2
        },
        "week": 13,
        "stats": [980, 720, 1120],
        "stamina": 28,
        "max_stamina": 38,
        "p_points": 240,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト+", "エキサイト+", "無自覚チャーム+",
            "情熱ターン+", "ハイタッチ+", "眠気"
        ],
        "drinks": ["初星水", "初星水", "アイスコーヒー"],
        "items": [],
        "rerolls_left": 2,
        "midterm_score": 42000,
        "midterm_rank": 1,
        "seeds": [31, 32],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "save" },
            { "kind": "drink", "name": "ブーストエキス", "index": 0, "price": 75 },
            { "kind": "drink", "name": "フレッシュビネガー", "index": 0, "price": 75 },
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "upgrade", "index": 0, "price": 100 },
            { "kind": "delete", "index": 1, "price": 100 }
        ]
    })
}

fn w17_visit_request(workers: usize) -> Value {
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 4,
            "lesson_rollouts": 4
        },
        "week": 17,
        "stats": [1450, 920, 1520],
        "stamina": 32,
        "max_stamina": 38,
        "p_points": 260,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト+", "エキサイト+", "無自覚チャーム+",
            "情熱ターン+", "ハイタッチ+", "眠気"
        ],
        "drinks": ["初星水", "初星水"],
        "items": [],
        "custom_slots": { "3": [1, 0, 1] },
        "midterm_score": 45000,
        "midterm_rank": 1,
        "seeds": [51, 52],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "activity", "name": "consult" },
            { "kind": "activity", "name": "training" }
        ]
    })
}

fn w17_greedy_request(workers: usize) -> Value {
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 0,
            "lesson_rollouts": 0
        },
        "week": 17,
        "stats": [1450, 920, 1520],
        "stamina": 32,
        "max_stamina": 38,
        "p_points": 220,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト+", "無自覚チャーム+", "情熱ターン+", "ハイタッチ+", "眠気"
        ],
        "drinks": ["初星水", "アイスコーヒー"],
        "items": [],
        "midterm_score": 45000,
        "midterm_rank": 1,
        "seeds": [71, 72],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "save" },
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "upgrade", "index": 0, "price": 100 }
        ]
    })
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
        3,
        &[
            (3, &[10536, 11668], 0, 4667329003374247936),
            (1, &[8590, 10284], 0, 4666413659944124416),
            (2, &[4433, 4504], 0, 4661635182409809920),
            (0, &[4057, 4136], 0, 4661226164084277248),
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
        3,
        &[
            (3, &[10541, 11689], 0, 4667336150199828480),
            (4, &[11107, 10155], 0, 4667070068385906688),
            (5, &[10881, 10271], 0, 4667039831816142848),
            (2, &[10855, 10105], 0, 4666987055258009600),
            (1, &[10855, 10052], 0, 4666972486728941568),
            (0, &[9845, 10353], 0, 4666777598292918272),
        ],
    );

    // W17 final visit (exercises finish_training + consult + custom_slots + duplicate drinks)
    let w17_none = terminal::evaluate_with_model(&env, serde_json::from_value(w17_visit_request(4)).unwrap(), None).unwrap();
    assert_report_sig(
        "W17 none",
        &w17_none,
        0,
        &[
            (0, &[11164, 10986], 0, 4667314159967272960),
            (1, &[10831, 10817], 0, 4667176171257987072),
        ],
    );

    // W17 greedy (exercises play_greedy_battle hoisted compact PoolVocabMap + DistillScratch)
    let w17g_none =
        terminal::evaluate_with_model(&env, serde_json::from_value(w17_greedy_request(4)).unwrap(), None).unwrap();
    assert_report_sig(
        "W17_GREEDY none",
        &w17g_none,
        1,
        &[
            (1, &[11113, 10744], 0, 4667233620740538368),
            (2, &[10764, 10746], 0, 4667138238106828800),
            (0, &[10737, 10726], 0, 4667125318845202432),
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
        vec![4604405166160721303, 4604405166160721303, 4609747777076845732]
    );
    assert_eq!(
        dr_none.drink_values.iter().map(|v| v.to_bits()).collect::<Vec<_>>(),
        vec![0, 0, 4603263376080616187]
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
            (10148, (18400, 2), (28586, 6), [2249, 599, 937], 25usize),
            (7647, (12668, 3), (5966, 6), [1280, 497, 1197], 25usize),
        ),
        (
            "ロジック",
            // i_card-amao-1-001 (有村麻央【初恋】) is Logic Impression (好印象);
            // POLICY[PICK-03] routes Logic Impression to the heuristic (same as None).
            (9770, (8774, 3), (63656, 6), [2233, 585, 921], 23usize),
            (9770, (8774, 3), (63656, 6), [2233, 585, 921], 23usize),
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
    assert!(
        rows_fast < rows_full,
        "InnerPolicy::FastInner ({rows_fast} rows) should execute strictly fewer inner rollout rows than Full ({rows_full} rows)"
    );
    assert!(
        rows_screen < rows_fast,
        "InnerPolicy::Screen ({rows_screen} rows) should execute strictly fewer inner rollout rows than FastInner ({rows_fast} rows)"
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
