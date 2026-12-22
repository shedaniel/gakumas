//! Wave 10D integration tests:
//! - 100% bit-exact `Effort::Lossless` parity with cross-seed/stage `SharedCaches` + LPT ordering
//!   against pre-Wave-10D goldens across 1-worker and multi-worker runs
//! - Two-step Stage-1 successive halving (`S1a -> S1b`) on wide menus (`> 14` unique choices):
//!   S1a-eliminated rows have `s1a_seeds` grades and exact paired `delta_vs_base` against the
//!   Stage-1 baseline prefix, S1b-eliminated rows have `s1b_seeds` grades, Stage-2 survivors run
//!   with `InnerPolicy::FastInner` (`Screen` for `TurboFast`), and multi-worker determinism holds
//!   across all 6 effort tiers (`Lossless`, `High`, `Balanced`, `SemiFast`, `Fast`, `TurboFast`)
//!   and all 3 plans (Sense / Logic / Anomaly)
//! - Release-mode matched benchmarks (`--ignored`) measuring `Lossless` vs `Balanced` vs `SemiFast`
//!   vs `Fast` vs `TurboFast` wall/CPU time, Stage-1/Stage-2 breakdown, and true EV regret

use gk_exam::DistillModel;
use gk_produce::loadout::{
    AccountBonus, InvSupport, LoadoutSpec, build_loadout_with_account, resolve_support,
};
use gk_produce::pick::paired_stats;
use gk_produce::sim::terminal::{self, Effort, Report, Request};
use gk_produce::sim::{InnerPolicy, ProduceSimEnv};
use gk_rules::CardType;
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
    assert_eq!(a.effort, b.effort, "{label}: effort");
    assert_eq!(
        a.exam_rollouts_used, b.exam_rollouts_used,
        "{label}: exam_rollouts_used"
    );
    assert_eq!(
        a.stage1_survivors, b.stage1_survivors,
        "{label}: stage1_survivors"
    );
    assert_eq!(a.ranked.len(), b.ranked.len(), "{label}: ranked.len()");
    for (x, y) in a.ranked.iter().zip(&b.ranked) {
        assert_eq!(x.index, y.index, "{label}: index");
        assert_eq!(x.grades, y.grades, "{label}: grades");
        assert_eq!(x.passes, y.passes, "{label}: passes");
        assert_eq!(x.seeds_evaluated, y.seeds_evaluated, "{label}: seeds_evaluated");
        assert_eq!(x.eliminated, y.eliminated, "{label}: eliminated");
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

fn w13_shop_request(env: &ProduceSimEnv, workers: usize, reversed_prices: bool) -> Value {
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
    let choices = if reversed_prices {
        json!([
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "delete", "index": 1, "price": 100 },
            { "kind": "upgrade", "index": 0, "price": 100 },
            { "kind": "drink", "name": "フレッシュビネガー", "index": 0, "price": 75 },
            { "kind": "drink", "name": "ブーストエキス", "index": 0, "price": 75 },
            { "kind": "save" }
        ])
    } else {
        json!([
            { "kind": "save" },
            { "kind": "drink", "name": "ブーストエキス", "index": 0, "price": 75 },
            { "kind": "drink", "name": "フレッシュビネガー", "index": 0, "price": 75 },
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "upgrade", "index": 0, "price": 100 },
            { "kind": "delete", "index": 1, "price": 100 }
        ])
    };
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
        "choices": choices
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

fn wide_event_choices() -> Vec<Value> {
    // 16 distinct choices (> 14) with a clear performance gradient plus baseline Save at index 0.
    // Mixes stat deltas, HP changes, and P changes so every choice is provably unique at both
    // W13 and W17 and exercises LPT ordering (`Save` < `points < 0`).
    let mut choices = vec![json!({ "kind": "save" })];
    let specs: &[([i32; 3], i32, i32)] = &[
        ([360, 360, 360], 0, 0),
        ([300, 300, 300], 0, 0),
        ([250, 250, 250], 0, 0),
        ([200, 200, 200], 0, 0),
        ([160, 160, 160], 0, 0),
        ([120, 120, 120], 0, 0),
        ([85, 85, 85], 0, 0),
        ([50, 50, 50], 0, 0),
        ([25, 25, 25], 0, 0),
        ([0, 0, 0], -17, 0),
        ([0, 0, 0], -19, 0),
        ([0, 0, 0], -21, 0),
        ([0, 0, 0], -23, 0),
        ([0, 0, 0], -25, 0),
        ([0, 0, 0], -26, -50),
    ];
    for &(stats, hp, points) in specs {
        choices.push(json!({
            "kind": "event",
            "stats": stats,
            "hp": hp,
            "points": points
        }));
    }
    choices
}

fn wide_w17_request(
    idol: &str,
    effort: &str,
    workers: usize,
    seed_count: usize,
    exam_rollouts: usize,
) -> Value {
    let seeds: Vec<u64> = (1001..1001 + seed_count as u64).collect();
    json!({
        "config": {
            "idol": idol,
            "deals": 2,
            "exam_rollouts": exam_rollouts,
            "lesson_rollouts": exam_rollouts
        },
        "week": 17,
        "stats": [1000, 1150, 1100],
        "stamina": 28,
        "max_stamina": 38,
        "p_points": 200,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "眠気", "楽観的+", "情熱ターン+", "存在感+"
        ],
        "drinks": ["センブリソーダ"],
        "items": [],
        "midterm_score": 28000,
        "midterm_rank": 1,
        "seeds": seeds,
        "workers": workers,
        "effort": effort,
        "choices": wide_event_choices()
    })
}

fn wide_w13_request(idol: &str, effort: &str, workers: usize, seed_count: usize) -> Value {
    let seeds: Vec<u64> = (2001..2001 + seed_count as u64).collect();
    json!({
        "config": {
            "idol": idol,
            "deals": 1,
            "exam_rollouts": 2,
            "lesson_rollouts": 2,
            "offer_rerolls": 2
        },
        "week": 13,
        "stats": [780, 740, 820],
        "stamina": 28,
        "max_stamina": 38,
        "p_points": 220,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "眠気", "楽観的+", "情熱ターン+", "存在感+"
        ],
        "drinks": ["センブリソーダ"],
        "items": [],
        "rerolls_left": 2,
        "midterm_score": 25000,
        "midterm_rank": 2,
        "seeds": seeds,
        "workers": workers,
        "effort": effort,
        "choices": wide_event_choices()
    })
}

/// 100% bit-exact `Effort::Lossless` parity with `SharedCaches` + LPT ordering against
/// pre-Wave-10D goldens across 1-worker and 4-worker runs, including deliberately reversed
/// choice price order so LPT actively reorders `active_reps`.
#[test]
fn lossless_shared_caches_and_lpt_bit_exact_against_pre_wave10d_goldens() {
    let Some(env) = load_env() else {
        return;
    };
    let model = load_model();

    let w8_4 = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w8_request(4)).unwrap(),
        None,
    )
    .unwrap();
    assert_report_sig(
        "W8 none",
        &w8_4,
        3,
        &[
            (3, &[11612, 10904], 0, 4667414765281214464),
            (1, &[11367, 10757], 0, 4667307013141692416),
            (2, &[4433, 4504], 0, 4661635182409809920),
            (0, &[4057, 4136], 0, 4661226164084277248),
        ],
    );

    let w13_1 = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w13_shop_request(&env, 1, false)).unwrap(),
        None,
    )
    .unwrap();
    let w13_4 = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w13_shop_request(&env, 4, false)).unwrap(),
        None,
    )
    .unwrap();
    assert_reports_bit_exact("W13 shop lossless 1w vs 4w", &w13_1, &w13_4);
    assert_report_sig(
        "W13 none",
        &w13_4,
        4,
        &[
            (4, &[13026, 11423], 0, 4667946104275337216),
            (1, &[12436, 10878], 0, 4667634117850955776),
            (5, &[12655, 10430], 0, 4667571170810265600),
            (2, &[10230, 12480], 0, 4667468091595161600),
            (3, &[10799, 10893], 0, 4667188265885892608),
            (0, &[10144, 11063], 0, 4667054950101024768),
        ],
    );

    // Reversed prices (110, 100, 100, 75, 75, 0) forces LPT to completely invert `active_reps`
    // and map results back to `out[orig_pos][local_seed]`.
    let w13_rev_4 = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w13_shop_request(&env, 4, true)).unwrap(),
        None,
    )
    .unwrap();
    // Index mapping between forward and reversed choices:
    // rev[0] == fwd[3] (card 110), rev[1] == fwd[5] (delete 100), rev[2] == fwd[4] (upgrade 100),
    // rev[3] == fwd[2] (drink 75), rev[4] == fwd[1] (drink 75), rev[5] == fwd[0] (save 0).
    for (rev_idx, fwd_idx) in [(0, 3), (1, 5), (2, 4), (3, 2), (4, 1), (5, 0)] {
        let r_row = w13_rev_4.ranked.iter().find(|e| e.index == rev_idx).unwrap();
        let f_row = w13_4.ranked.iter().find(|e| e.index == fwd_idx).unwrap();
        assert_eq!(r_row.grades, f_row.grades, "LPT grade mismatch rev={rev_idx} fwd={fwd_idx}");
        assert_eq!(r_row.passes, f_row.passes, "LPT passes mismatch rev={rev_idx} fwd={fwd_idx}");
    }

    let w17_4 = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w17_visit_request(4)).unwrap(),
        None,
    )
    .unwrap();
    assert_report_sig(
        "W17 none",
        &w17_4,
        0,
        &[
            (0, &[10991, 10986], 0, 4667266606089371648),
            (1, &[10831, 10817], 0, 4667176171257987072),
        ],
    );

    let w17g_4 = terminal::evaluate_with_model(
        &env,
        serde_json::from_value(w17_greedy_request(4)).unwrap(),
        None,
    )
    .unwrap();
    assert_report_sig(
        "W17_GREEDY none",
        &w17g_4,
        1,
        &[
            (1, &[11113, 10744], 0, 4667233620740538368),
            (2, &[10764, 10746], 0, 4667138238106828800),
            (0, &[10737, 10726], 0, 4667125318845202432),
        ],
    );

    if let Some(m) = model.as_ref() {
        let w8_m4 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(w8_request(4)).unwrap(),
            Some(m),
        )
        .unwrap();
        assert_report_sig(
            "W8 model",
            &w8_m4,
            3,
            &[
                (3, &[11287, 10253], 0, 4667146484444037120),
                (1, &[9925, 8581], 0, 4666312504874369024),
                (2, &[4547, 4614], 0, 4661758327712120832),
                (0, &[4105, 4205], 0, 4661290485514502144),
            ],
        );

        let w13_m4 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(w13_shop_request(&env, 4, false)).unwrap(),
            Some(m),
        )
        .unwrap();
        assert_report_sig(
            "W13 model",
            &w13_m4,
            4,
            &[
                (4, &[11536, 11201], 0, 4667475513298649088),
                (1, &[12550, 10004], 0, 4667425210641678336),
                (3, &[11237, 10870], 0, 4667302340217274368),
                (5, &[11237, 10522], 0, 4667206682705657856),
                (2, &[10963, 10733], 0, 4667189365397520384),
                (0, &[10158, 10728], 0, 4666966714292895744),
            ],
        );

        let w17_m1 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(w17_visit_request(1)).unwrap(),
            Some(m),
        )
        .unwrap();
        let w17_m4 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(w17_visit_request(4)).unwrap(),
            Some(m),
        )
        .unwrap();
        assert_reports_bit_exact("W17 model lossless 1w vs 4w", &w17_m1, &w17_m4);
        assert_report_sig(
            "W17 model",
            &w17_m4,
            0,
            &[
                (0, &[11014, 11005], 0, 4667278150961463296),
                (1, &[10834, 10793], 0, 4667170398821941248),
            ],
        );

        let w17g_m4 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(w17_greedy_request(4)).unwrap(),
            Some(m),
        )
        .unwrap();
        assert_report_sig(
            "W17_GREEDY model",
            &w17g_m4,
            1,
            &[
                (1, &[11189, 11182], 0, 4667374907984707584),
                (2, &[10737, 11185], 0, 4667251487804489728),
                (0, &[10742, 10730], 0, 4667127792746364928),
            ],
        );
    }
}

/// Verify `S1a -> S1b` two-step halving on wide (`> 14` choice) final-week and mid-campaign menus:
/// - S1a-eliminated rows have `s1a_seeds` grades and exact paired stats vs Stage-1 baseline prefix
/// - S1b-eliminated rows have `s1b_seeds` grades and exact paired stats vs full Stage-1 baseline
/// - `stage1_survivors` matches Stage-2 entry count (`<= max_survivors`) and always keeps baseline 0
/// - Stage 2 runs with `InnerPolicy::FastInner` for `Balanced`/`Fast` and `Full` for `High`/`Lossless`
#[test]
fn stage1_two_step_halving_wide_menu_and_fast_inner_wiring() {
    let Some(env) = load_env() else {
        return;
    };
    let idol = "葛城リーリヤ【Agitato】";

    // Helper: run Stage-1 baseline choice alone under Screen policy to verify exact paired stats.
    let run_s1_base = |mut base_val: Value, s1_seeds: usize, s1_deals: usize, mid: bool| -> Vec<f64> {
        let obj = base_val.as_object_mut().unwrap();
        obj.insert("effort".into(), json!("lossless"));
        obj.insert("choices".into(), json!([{ "kind": "save" }]));
        let seeds = obj.get("seeds").unwrap().as_array().unwrap()[..s1_seeds].to_vec();
        obj.insert("seeds".into(), Value::Array(seeds));
        if mid {
            obj.insert("rerolls_left".into(), json!(0));
        }
        let cfg = obj.get_mut("config").unwrap().as_object_mut().unwrap();
        cfg.insert("exam_rollouts".into(), json!(0));
        cfg.insert("lesson_rollouts".into(), json!(0));
        cfg.insert("deals".into(), json!(s1_deals));
        let req: Request = serde_json::from_value(base_val).unwrap();
        let rep = terminal::evaluate_with_inner_policy(&env, req, None, InnerPolicy::Screen).unwrap();
        rep.ranked[0].grades.iter().map(|&g| f64::from(g)).collect()
    };

    // Helper: check exact bit-level paired_stats match against a reference baseline.
    let matches_base = |row: &terminal::Estimate, ref_base: &[f64]| -> bool {
        let scores: Vec<f64> = row.grades.iter().map(|&g| f64::from(g)).collect();
        let k = scores.len().min(ref_base.len());
        let (exp_mean, exp_delta, exp_wr, exp_se) = paired_stats(&scores[..k], &ref_base[..k]);
        row.mean_grade.to_bits() == exp_mean.to_bits()
            && row.delta_vs_base.to_bits() == exp_delta.to_bits()
            && row.win_rate_vs_base.to_bits() == exp_wr.to_bits()
            && row.paired_se_vs_base.to_bits() == exp_se.to_bits()
    };

    // Helper: verify S1a / S1b / Stage-2 elimination accounting and exact paired stats.
    let verify_two_step = |label: &str,
                           rep: &Report,
                           s1_base: &[f64],
                           s1a_seeds: usize,
                           s1b_seeds: usize,
                           s1a_max: usize,
                           s1b_max: usize| {
        let s1_surv = rep.stage1_survivors.expect("wide menu must trigger Stage 1");
        assert!(
            s1_surv <= s1b_max && s1_surv >= 2,
            "{label}: stage1_survivors={s1_surv} out of expected 2..={s1b_max}"
        );

        let base_row = rep.ranked.iter().find(|e| e.index == 0).unwrap();
        assert!(!base_row.eliminated, "{label}: baseline 0 must never be eliminated");
        let s2_base: Vec<f64> = base_row.grades.iter().map(|&g| f64::from(g)).collect();

        let mut n_s1a = 0usize;
        let mut n_s1b = 0usize;
        let mut n_s2_elim = 0usize;
        let mut n_s2_final = 0usize;
        let mut seen_s1a = false;

        // Recall `ranked` sorts non-eliminated first, then Stage-2 eliminated (`rep_stage2`),
        // then Stage-1 eliminated (`!rep_stage2`, ordered by `seeds_evaluated` desc so S1b
        // precedes S1a). So the first `s1_surv` rows in `rep.ranked` are the exact Stage-2
        // entrants, and the remaining `total_choices - s1_surv` rows are the Stage-1
        // eliminations (`S1b` with `s1b_seeds`, then `S1a` with `s1a_seeds`).
        for (rank_i, row) in rep.ranked.iter().enumerate() {
            assert!(row.delta_vs_base.is_finite(), "{label}: non-finite delta");
            assert!(
                row.paired_se_vs_base >= 0.0 && row.paired_se_vs_base.is_finite(),
                "{label}: invalid paired_se"
            );
            assert!(
                (0.0..=1.0).contains(&row.win_rate_vs_base),
                "{label}: invalid win_rate"
            );
            if rank_i < s1_surv {
                assert!(
                    matches_base(row, &s2_base),
                    "{label}: Stage-2 row {} (seeds={}, elim={}) paired stats mismatch vs S2 baseline",
                    row.index,
                    row.seeds_evaluated,
                    row.eliminated
                );
                if row.eliminated {
                    n_s2_elim += 1;
                } else {
                    n_s2_final += 1;
                }
            } else {
                assert!(row.eliminated, "{label}: Stage-1 cut row must be eliminated");
                assert!(
                    matches_base(row, s1_base),
                    "{label}: Stage-1 row {} (seeds={}) paired stats mismatch vs S1 baseline prefix",
                    row.index,
                    row.seeds_evaluated
                );
                if row.seeds_evaluated == s1a_seeds {
                    n_s1a += 1;
                    seen_s1a = true;
                } else if row.seeds_evaluated == s1b_seeds {
                    assert!(
                        !seen_s1a,
                        "{label}: S1b-eliminated row {} appeared after an S1a-eliminated row",
                        row.index
                    );
                    n_s1b += 1;
                } else {
                    panic!(
                        "{label}: Stage-1 row {} has unexpected seeds_evaluated={} (expected {} or {})",
                        row.index, row.seeds_evaluated, s1a_seeds, s1b_seeds
                    );
                }
            }
        }

        let total_choices = rep.ranked.len();
        assert!(
            n_s1a >= total_choices - s1a_max,
            "{label}: expected at least {} S1a eliminations (len={s1a_seeds}), got {n_s1a}",
            total_choices - s1a_max
        );
        assert!(
            n_s1b > 0,
            "{label}: expected S1b eliminations (len={s1b_seeds}), got 0"
        );
        assert_eq!(
            n_s2_elim + n_s2_final,
            s1_surv,
            "{label}: Stage-2 row count must equal stage1_survivors"
        );
        assert_eq!(
            n_s1a + n_s1b + s1_surv,
            total_choices,
            "{label}: total choice accounting"
        );
    };

    // 1. Final-week (W17) wide menu (16 choices, 14 seeds)
    for (
        effort_str,
        expected_effort,
        s1a_seeds,
        s1b_seeds,
        s1_deals,
        s1a_max,
        s1b_max,
        disable_rerolls,
    ) in [
        ("balanced", Effort::Balanced, 6usize, 12usize, 2usize, 14usize, 7usize, false),
        ("semifast", Effort::SemiFast, 5usize, 10usize, 2usize, 12usize, 6usize, false),
        ("fast", Effort::Fast, 4usize, 8usize, 1usize, 10usize, 5usize, false),
        ("turbofast", Effort::TurboFast, 2usize, 4usize, 1usize, 6usize, 3usize, true),
    ] {
        let req_val = wide_w17_request(idol, effort_str, 4, 14, 2);
        let s1_base = run_s1_base(req_val.clone(), s1b_seeds, s1_deals, disable_rerolls);
        assert_eq!(s1_base.len(), s1b_seeds);

        let req: Request = serde_json::from_value(req_val).unwrap();
        let rep = terminal::evaluate_with_model(&env, req, None).unwrap();
        assert_eq!(rep.effort, expected_effort);
        if expected_effort == Effort::TurboFast {
            assert_eq!(rep.exam_rollouts_used, 0);
        }
        assert_eq!(rep.ranked.len(), 16);
        assert!(rep.stage1_seconds >= 0.0 && rep.stage2_seconds >= 0.0);

        verify_two_step(
            &format!("W17 {effort_str}"),
            &rep,
            &s1_base,
            s1a_seeds,
            s1b_seeds,
            s1a_max,
            s1b_max,
        );

        // Top choice (index 1, +360 all stats) should win cleanly.
        assert_eq!(rep.best_index, 1, "W17 {effort_str} should pick best choice");
    }

    // 2. Mid-campaign (W13) wide menu (16 choices, 8 seeds)
    for (effort_str, expected_effort, s1a_seeds, s1b_seeds, s1_deals, s1a_max, s1b_max) in [
        ("balanced", Effort::Balanced, 4usize, 8usize, 1usize, 14usize, 7usize),
        ("semifast", Effort::SemiFast, 4usize, 8usize, 1usize, 12usize, 6usize),
        ("fast", Effort::Fast, 4usize, 8usize, 1usize, 10usize, 5usize),
        ("turbofast", Effort::TurboFast, 2usize, 4usize, 1usize, 6usize, 3usize),
    ] {
        let req_val = wide_w13_request(idol, effort_str, 4, 8);
        let s1_base = run_s1_base(req_val.clone(), s1b_seeds, s1_deals, true);
        assert_eq!(s1_base.len(), s1b_seeds);

        let req: Request = serde_json::from_value(req_val).unwrap();
        let rep = terminal::evaluate_with_model(&env, req, None).unwrap();
        assert_eq!(rep.effort, expected_effort);
        if expected_effort == Effort::TurboFast {
            assert_eq!(rep.exam_rollouts_used, 0);
        }

        verify_two_step(
            &format!("W13 {effort_str}"),
            &rep,
            &s1_base,
            s1a_seeds,
            s1b_seeds,
            s1a_max,
            s1b_max,
        );
    }

    // 3. Verify Stage-2 InnerPolicy wiring: TurboFast -> Screen, Balanced/SemiFast/Fast -> FastInner, High/Lossless -> Full.
    //    Use 4 choices (<= 4 so Stage 1 does not run even in TurboFast) with offer_rerolls=2 on W8 so
    //    FastInner / Screen are cleanly exercised in Stage 2.
    for (effort_str, expected_s2_policy) in [
        ("lossless", InnerPolicy::Full),
        ("high", InnerPolicy::Full),
        ("balanced", InnerPolicy::FastInner),
        ("semifast", InnerPolicy::FastInner),
        ("fast", InnerPolicy::FastInner),
        ("turbofast", InnerPolicy::Screen),
    ] {
        let mut req_val = w8_request(2);
        req_val.as_object_mut().unwrap().insert("effort".into(), json!(effort_str));
        let rep_wired = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(req_val.clone()).unwrap(),
            None,
        )
        .unwrap();
        if effort_str == "turbofast" {
            assert_eq!(rep_wired.stage1_survivors, None);
            assert_eq!(rep_wired.exam_rollouts_used, 0);
        }
        let rep_explicit = terminal::evaluate_with_inner_policy(
            &env,
            serde_json::from_value(req_val).unwrap(),
            None,
            expected_s2_policy,
        )
        .unwrap();
        assert_reports_bit_exact(
            &format!("W8 {effort_str} Stage-2 InnerPolicy == {expected_s2_policy:?}"),
            &rep_wired,
            &rep_explicit,
        );
    }
}

/// Multi-worker determinism (`workers = 1` vs `workers = 4`) across ALL 6 effort tiers
/// (`Lossless`, `High`, `Balanced`, `SemiFast`, `Fast`, `TurboFast`) and idol-/plan-agnostic
/// execution across Sense (`センス`), Logic (`ロジック`), and Anomaly (`アノマリー`).
#[test]
fn multi_worker_determinism_all_effort_tiers_and_all_plans() {
    let Some(env) = load_env() else {
        return;
    };
    let idol = "葛城リーリヤ【Agitato】";

    // 1. All 6 effort tiers on a wide W17 menu (16 choices): 1w == 4w bit-exact.
    for (effort, seeds) in [
        ("lossless", 2usize),
        ("high", 4usize),
        ("balanced", 8usize),
        ("semifast", 8usize),
        ("fast", 8usize),
        ("turbofast", 8usize),
    ] {
        let r1 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(wide_w17_request(idol, effort, 1, seeds, 1)).unwrap(),
            None,
        )
        .unwrap();
        let r4 = terminal::evaluate_with_model(
            &env,
            serde_json::from_value(wide_w17_request(idol, effort, 4, seeds, 1)).unwrap(),
            None,
        )
        .unwrap();
        assert_reports_bit_exact(&format!("W17 wide {effort} 1w vs 4w"), &r1, &r4);
    }

    // 2. Plan-agnostic wide-menu S1a -> S1b -> S2 execution across Sense, Logic, and Anomaly
    //    (plus 1w vs 4w determinism for turbofast across all 3 plans).
    for plan in ["センス", "ロジック", "アノマリー"] {
        let plan_idol = first_idol_for_plan(&env, plan);
        for effort in ["balanced", "semifast", "fast", "turbofast"] {
            let r4 = terminal::evaluate_with_model(
                &env,
                serde_json::from_value(wide_w17_request(&plan_idol, effort, 4, 8, 1)).unwrap(),
                None,
            )
            .unwrap();
            assert!(r4.stage1_survivors.is_some());
            assert!(r4.ranked.iter().all(|e| e.mean_grade > 0.0 && e.grades.len() >= 2));
            assert!(!r4.ranked.iter().find(|e| e.index == 0).unwrap().eliminated);
            if effort == "turbofast" {
                assert_eq!(r4.exam_rollouts_used, 0);
                let r1 = terminal::evaluate_with_model(
                    &env,
                    serde_json::from_value(wide_w17_request(&plan_idol, effort, 1, 8, 1)).unwrap(),
                    None,
                )
                .unwrap();
                assert_reports_bit_exact(&format!("W17 {plan} turbofast 1w vs 4w"), &r1, &r4);
            }
        }
    }
}

fn build_realistic_wide_shop_choices(
    env: &ProduceSimEnv,
    plan: &str,
    deck: &[&str],
    drinks_held: &[&str],
    max_choices: usize,
) -> Vec<Value> {
    let mut choices = vec![json!({ "kind": "save" })];

    // Add realistic paid drinks from the plan / free pool
    let mut shop_drinks: Vec<&String> = env
        .drinks
        .iter()
        .filter(|(_, d)| d.plan == "free" || d.plan == plan)
        .map(|(name, _)| name)
        .collect();
    shop_drinks.sort();
    for (i, name) in shop_drinks.into_iter().take(4).enumerate() {
        let price = 40 + (i as i32) * 15;
        for slot in 0..drinks_held.len() {
            if choices.len() >= max_choices {
                break;
            }
            choices.push(json!({
                "kind": "drink",
                "name": name,
                "index": slot,
                "price": price
            }));
        }
    }

    // Add realistic paid shop cards from the plan
    let mut shop_cards: Vec<&String> = env
        .cards
        .iter()
        .filter(|(name, c)| {
            c.plan == plan
                && c.card_type != CardType::Trouble
                && !name.ends_with("の基本")
                && name.ends_with('+')
        })
        .map(|(name, _)| name)
        .collect();
    shop_cards.sort();
    for (i, name) in shop_cards.into_iter().take(8).enumerate() {
        if choices.len() >= max_choices {
            break;
        }
        let price = 70 + ((i % 4) as i32) * 20;
        choices.push(json!({
            "kind": "card",
            "name": name,
            "price": price
        }));
    }

    // Add paid upgrades and deletes for every eligible deck slot
    for (idx, &card_name) in deck.iter().enumerate() {
        if choices.len() < max_choices && terminal::can_upgrade(env, card_name) {
            choices.push(json!({
                "kind": "upgrade",
                "index": idx,
                "price": 100
            }));
        }
    }
    for (idx, &card_name) in deck.iter().enumerate() {
        if choices.len() < max_choices
            && env
                .cards
                .get(card_name)
                .is_some_and(|c| c.card_type != CardType::Trouble)
        {
            choices.push(json!({
                "kind": "delete",
                "index": idx,
                "price": 100
            }));
        }
    }

    choices
}

fn process_cpu_seconds() -> f64 {
    let Ok(stat) = std::fs::read_to_string("/proc/self/stat") else {
        return 0.0;
    };
    let Some((_, rest)) = stat.rsplit_once(") ") else {
        return 0.0;
    };
    let fields: Vec<&str> = rest.split_whitespace().collect();
    // Fields after ') ': state is 0, utime is 11, stime is 12 (100 ticks/sec on Linux).
    let utime: f64 = fields.get(11).and_then(|s| s.parse().ok()).unwrap_or(0.0);
    let stime: f64 = fields.get(12).and_then(|s| s.parse().ok()).unwrap_or(0.0);
    (utime + stime) / 100.0
}

fn filter_trouble_deletes(env: &ProduceSimEnv, req: &mut Value) {
    let deck: Vec<String> = req["deck"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect();
    let choices = req["choices"].as_array_mut().unwrap();
    choices.retain(|c| {
        if c.get("kind").and_then(|k| k.as_str()) == Some("delete") {
            let price = c.get("price").and_then(|p| p.as_i64()).unwrap_or(0);
            if price > 0 {
                if let Some(idx) = c.get("index").and_then(|i| i.as_u64()) {
                    if let Some(name) = deck.get(idx as usize) {
                        if env
                            .cards
                            .get(name.as_str())
                            .is_some_and(|card| card.card_type == CardType::Trouble)
                        {
                            return false;
                        }
                    }
                }
            }
        }
        true
    });
}

fn describe_choice(req: &Value, idx: usize) -> String {
    let Some(c) = req["choices"].as_array().and_then(|a| a.get(idx)) else {
        return format!("#{idx}");
    };
    let kind = c["kind"].as_str().unwrap_or("?");
    match kind {
        "save" => "save".into(),
        "card" | "drink" | "item" => format!("{kind} {}", c["name"].as_str().unwrap_or("?")),
        "activity" => format!("activity {}", c["name"].as_str().unwrap_or("?")),
        "delete" | "upgrade" => {
            let di = c["index"].as_u64().unwrap_or(0) as usize;
            let name = req["deck"]
                .as_array()
                .and_then(|d| d.get(di))
                .and_then(|v| v.as_str())
                .unwrap_or("?");
            format!("{kind} [{di}] {name}")
        }
        _ => c.to_string(),
    }
}

fn load_wave4_case(env: &ProduceSimEnv, path: &str) -> Option<(Value, String)> {
    let raw = std::fs::read_to_string(path).ok()?;
    let doc: Value = serde_json::from_str(&raw).ok()?;
    let mut req = doc["request"].clone();
    filter_trouble_deletes(env, &mut req);
    let setup_json = serde_json::to_string(&doc["setup"]).unwrap();
    Some((req, setup_json))
}

fn load_live_dec15_case(
    env: &ProduceSimEnv,
    data: &std::path::Path,
    run_id: &str,
    step_num: usize,
) -> Option<(Value, String)> {
    let ev_path = data
        .join("produce/evidence")
        .join(run_id)
        .join("events.jsonl");
    let ev_raw = std::fs::read_to_string(ev_path).ok()?;
    let mut cp: Option<Value> = None;
    for line in ev_raw.lines() {
        let row: Value = serde_json::from_str(line).ok()?;
        if row.get("event").and_then(|v| v.as_str()) == Some("checkpoint")
            && row.get("step").and_then(|v| v.as_u64()) == Some((step_num - 1) as u64)
        {
            cp = Some(row["snapshot"].clone());
            break;
        }
    }
    let cp = cp?;
    let run_raw =
        std::fs::read_to_string(data.join("produce/runs").join(format!("{run_id}.json"))).ok()?;
    let run: Value = serde_json::from_str(&run_raw).ok()?;
    let hist = &run["history"][step_num - 1];
    let sf = hist
        .get("parsed")
        .and_then(|p| p.get("shop_forecast"))
        .or_else(|| {
            hist.get("recommendation")
                .and_then(|r| r.get("shop_forecast"))
        })?;
    let origin_id = cp["campaign_origin"].as_str()?;
    let origin_raw =
        std::fs::read_to_string(data.join("produce/runs").join(format!("{origin_id}.json")))
            .ok()?;
    let origin: Value = serde_json::from_str(&origin_raw).ok()?;
    let setup_json = serde_json::to_string(&origin["terminal_setup"]).unwrap();

    let deck: Vec<String> = cp["deck"]
        .as_array()?
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect();
    let mut custom_slots = serde_json::Map::new();
    if let Some(cc) = cp.get("custom_cards").and_then(|v| v.as_object()) {
        for (name, rec) in cc {
            if let Some(pos) = deck.iter().position(|c| c == name) {
                if let Some(pc) = rec.get("pick_counts") {
                    custom_slots.insert(pos.to_string(), pc.clone());
                }
            }
        }
    }
    let seeds = sf["seeds"].clone();
    let deals = seeds.as_array().map_or(32, Vec::len);
    let stats = &cp["stats"];
    let rerolls_used = cp["offer_rerolls_used"].as_u64().unwrap_or(0);
    let mut req = json!({
        "config": {
            "idol": cp["idol"],
            "deals": deals,
            "exam_rollouts": 128,
            "rank_by_evaluation": true
        },
        "week": cp["week"],
        "stats": [stats["vo"], stats["da"], stats["vi"]],
        "stamina": cp["stamina"],
        "max_stamina": cp["max_stamina"],
        "p_points": cp["p_points"],
        "deck": cp["deck"],
        "drinks": cp["drinks"],
        "items": cp["items"],
        "custom_slots": Value::Object(custom_slots),
        "rests_used": cp["rest_weeks"].as_array().map_or(0, Vec::len),
        "upgrade_count": cp["consult_upgrade_count"],
        "delete_count": cp["consult_delete_count"],
        "custom_count": cp["tokubetsu_customize_count"],
        "triggers": cp["challenge_triggers"],
        "rerolls_left": 5u64.saturating_sub(rerolls_used),
        "seeds": seeds,
        "choices": sf["choices"]
    });
    if let Some(gr) = cp
        .get("growth_reading")
        .and_then(|g| g.get("growth_pct"))
    {
        req["growth_pct"] = json!([gr["vo"], gr["da"], gr["vi"]]);
    }
    if let Some(mr) = cp.get("midterm_result").and_then(|m| m.as_object()) {
        if let Some(rank) = mr.get("midterm_rank") {
            req["midterm_rank"] = rank.clone();
        }
        if let Some(score) = mr.get("midterm_score") {
            req["midterm_score"] = score.clone();
        }
    }
    filter_trouble_deletes(env, &mut req);
    Some((req, setup_json))
}

/// Matched release-mode benchmark (`Lossless` vs `Balanced` vs `SemiFast` vs `Fast` vs `TurboFast`)
/// on realistic wide W13 and W17 `相談` shop menus with `q_v2.npz`, reporting wall/CPU time,
/// Stage-1/Stage-2 breakdown, speedup, and true lossless EV regret.
/// Run with:
/// `GK_DATA=/media/gakumas/data cargo test --release --offline --locked -p gk-produce --test wave10d_schedule bench_wave10d_matched_lossless_balanced_fast -- --ignored --nocapture`
#[test]
#[ignore]
fn bench_wave10d_matched_lossless_balanced_fast() {
    let Some(env) = load_env() else {
        eprintln!("missing GK_DATA");
        return;
    };
    let model = load_model();
    let deck = [
        "ステップの基本",
        "思考の基本",
        "視線の基本",
        "表現の基本",
        "エキサイト",
        "トークタイム",
        "無自覚チャーム+",
        "情熱ターン+",
        "ハイタッチ+",
        "眠気",
    ];
    let drinks = ["初星水", "アイスコーヒー", "ブーストエキス"];
    let choices = build_realistic_wide_shop_choices(&env, "センス", &deck, &drinks, 32);
    let workers = std::thread::available_parallelism()
        .map_or(4, usize::from)
        .min(12);

    for (label, week, stats, deals, exam_r, lesson_r, n_seeds) in [
        ("W13 wide shop", 13u32, [960, 740, 1080], 8usize, 64usize, 16usize, 16usize),
        ("W17 wide shop", 17u32, [1420, 960, 1500], 8usize, 64usize, 16usize, 16usize),
    ] {
        let seeds: Vec<u64> = (5000..5000 + n_seeds as u64).collect();
        let mk = |effort: &str| -> Request {
            serde_json::from_value(json!({
                "config": {
                    "idol": "葛城リーリヤ【Agitato】",
                    "deals": deals,
                    "exam_rollouts": exam_r,
                    "lesson_rollouts": lesson_r,
                    "offer_rerolls": 2
                },
                "week": week,
                "stats": stats,
                "stamina": 28,
                "max_stamina": 38,
                "p_points": 220,
                "deck": deck,
                "drinks": drinks,
                "items": [],
                "rerolls_left": 2,
                "midterm_score": 42000,
                "midterm_rank": 1,
                "seeds": seeds,
                "workers": workers,
                "effort": effort,
                "choices": choices
            }))
            .unwrap()
        };

        let t0 = Instant::now();
        let c0 = process_cpu_seconds();
        let lossless = terminal::evaluate_with_model(&env, mk("lossless"), model.as_ref()).unwrap();
        let loss_s = t0.elapsed().as_secs_f64();
        let loss_cpu = process_cpu_seconds() - c0;
        let true_means: std::collections::HashMap<usize, f64> = lossless
            .ranked
            .iter()
            .map(|e| (e.index, e.mean_grade))
            .collect();
        let loss_best_mean = true_means[&lossless.best_index];

        eprintln!(
            "\n=== {label} ({} choices, {} seeds, deals={}, exam={}, lesson={}, workers={}, model={}) ===",
            choices.len(),
            n_seeds,
            deals,
            exam_r,
            lesson_r,
            workers,
            model.is_some()
        );
        eprintln!(
            "  lossless : wall={loss_s:.3}s cpu={loss_cpu:.2}s s1={:.3}s s2={:.3}s best={} true_ev={loss_best_mean:.1}",
            lossless.stage1_seconds, lossless.stage2_seconds, lossless.best_index
        );

        for effort in ["balanced", "semifast", "fast", "turbofast"] {
            let t = Instant::now();
            let c = process_cpu_seconds();
            let rep = terminal::evaluate_with_model(&env, mk(effort), model.as_ref()).unwrap();
            let wall = t.elapsed().as_secs_f64();
            let cpu = process_cpu_seconds() - c;
            let pick_true = true_means[&rep.best_index];
            let regret = loss_best_mean - pick_true;
            eprintln!(
                "  {effort:<9} : wall={wall:.3}s ({:.2}x) cpu={cpu:.2}s ({:.2}x) s1={:.3}s s2={:.3}s s1_surv={:?} best={} true_ev={pick_true:.1} regret={regret:+.1}",
                loss_s / wall,
                loss_cpu / cpu.max(1e-6),
                rep.stage1_seconds,
                rep.stage2_seconds,
                rep.stage1_survivors,
                rep.best_index
            );
        }
    }
}

/// Full matched release benchmark suite comparing `balanced` vs `semifast` vs `fast` vs `turbofast`
/// (12 workers, `q_v2.npz`) across Wave 4 baselines (`w17_venue`, `w8_shop`, `w17_shop`) and
/// reconstructed live Dec 15 `相談` wide-shop snapshots.
/// Set `GK_BENCH_FILTER=<substr>` to subset cases, or `GK_BENCH_REF=high|lossless` to also run
/// an exact reference tier on matching cases.
/// Run with:
/// `GK_DATA=/media/gakumas/data cargo test --release --offline --locked -p gk-produce --test wave10d_schedule bench_semifast_matched_suite -- --ignored --nocapture`
#[test]
#[ignore]
fn bench_semifast_matched_suite() {
    let Some(env) = load_env() else {
        eprintln!("missing GK_DATA");
        return;
    };
    let model = load_model();
    let data = data_dir();
    let inv_dir = data.join("inventory");
    let workers = 12usize;
    let filter = std::env::var("GK_BENCH_FILTER").ok();
    let ref_tier = std::env::var("GK_BENCH_REF").ok();

    let mut cases: Vec<(&str, Option<(Value, String)>)> = vec![
        (
            "w17_venue",
            load_wave4_case(
                &env,
                "/home/shedaniel/.t3/projects/gakumas/tmp/wave4-baseline/w17_venue.json",
            ),
        ),
        (
            "w8_shop",
            load_wave4_case(
                &env,
                "/home/shedaniel/.t3/projects/gakumas/tmp/wave4-baseline/w8_shop.json",
            ),
        ),
        (
            "w17_shop",
            load_wave4_case(
                &env,
                "/home/shedaniel/.t3/projects/gakumas/tmp/wave4-baseline/w17_shop.json",
            ),
        ),
        (
            "live_w13_shop",
            load_live_dec15_case(
                &env,
                &data,
                "20261215-053530-初-legend-葛城リーリヤ_Agitato_",
                1,
            ),
        ),
        (
            "live_w17_highp",
            load_live_dec15_case(
                &env,
                &data,
                "20261215-065826-初-legend-葛城リーリヤ_Agitato_",
                3,
            ),
        ),
        (
            "live_w17_postbuy",
            load_live_dec15_case(
                &env,
                &data,
                "20261215-065826-初-legend-葛城リーリヤ_Agitato_",
                12,
            ),
        ),
    ];

    for (name, loaded) in cases.drain(..) {
        if let Some(ref f) = filter {
            if !name.contains(f.as_str()) {
                continue;
            }
        }
        let Some((base_req, setup_json)) = loaded else {
            eprintln!("\n=== {name}: SKIPPED (source missing) ===");
            continue;
        };
        let n_choices = base_req["choices"].as_array().map_or(0, Vec::len);
        let n_seeds = base_req["seeds"].as_array().map_or(0, Vec::len);
        let p_pts = base_req["p_points"].as_i64().unwrap_or(0);
        let week = base_req["week"].as_u64().unwrap_or(0);
        eprintln!(
            "\n=== {name} (W{week}, {n_choices} choices x {n_seeds} seeds, {p_pts} P, workers={workers}, model={}) ===",
            model.is_some()
        );

        let build_req = |effort: &str| -> Request {
            let mut v = base_req.clone();
            v["workers"] = json!(workers);
            v["effort"] = json!(effort);
            let mut req: Request = serde_json::from_value(v).unwrap();
            gk_produce::formation::restore_setup(&env, &inv_dir, &mut req.config, &setup_json)
                .unwrap();
            req
        };

        let mut ref_means: Option<(usize, std::collections::HashMap<usize, f64>)> = None;
        if let Some(ref rt) = ref_tier {
            let t = Instant::now();
            let c = process_cpu_seconds();
            let rep = terminal::evaluate_with_model(&env, build_req(rt), model.as_ref()).unwrap();
            let wall = t.elapsed().as_secs_f64();
            let cpu = process_cpu_seconds() - c;
            let map: std::collections::HashMap<usize, f64> =
                rep.ranked.iter().map(|e| (e.index, e.mean_grade)).collect();
            let best_ev = map[&rep.best_index];
            eprintln!(
                "  {rt:<8} : wall={wall:.2}s cpu={cpu:.2}s s1={:.2}s s2={:.2}s s1_surv={:?} best={} ({}) ev={best_ev:.2}",
                rep.stage1_seconds,
                rep.stage2_seconds,
                rep.stage1_survivors,
                rep.best_index,
                describe_choice(&base_req, rep.best_index)
            );
            for row in rep.ranked.iter().take(16) {
                if !row.eliminated || row.seeds_evaluated >= 16 {
                    eprintln!(
                        "    ref row {:>2} ({:<24}): mean={:.2} delta={:+.2} se={:.2} seeds={} elim={}",
                        row.index,
                        describe_choice(&base_req, row.index),
                        row.mean_grade,
                        row.delta_vs_base,
                        row.paired_se_vs_base,
                        row.seeds_evaluated,
                        row.eliminated
                    );
                }
            }
            ref_means = Some((rep.best_index, map));
        }

        let mut bal_wall = 0.0f64;
        let mut bal_cpu = 0.0f64;
        for effort in ["balanced", "semifast", "fast", "turbofast"] {
            let t = Instant::now();
            let c = process_cpu_seconds();
            let rep =
                terminal::evaluate_with_model(&env, build_req(effort), model.as_ref()).unwrap();
            let wall = t.elapsed().as_secs_f64();
            let cpu = process_cpu_seconds() - c;
            if effort == "balanced" {
                bal_wall = wall;
                bal_cpu = cpu;
            }
            let seeds_eval: usize = rep.ranked.iter().map(|e| e.seeds_evaluated).sum();
            let regret_str = if let Some((ref_best, ref map)) = ref_means {
                let reg = map[&ref_best] - map[&rep.best_index];
                format!(" regret_vs_ref={reg:+.2}")
            } else {
                String::new()
            };
            let top3: Vec<String> = rep
                .ranked
                .iter()
                .take(3)
                .map(|r| format!("{}:{:.1}(n={})", r.index, r.mean_grade, r.seeds_evaluated))
                .collect();
            eprintln!(
                "  {effort:<9} : wall={wall:.2}s ({:.2}x vs bal) cpu={cpu:.2}s ({:.2}x vs bal) s1={:.2}s s2={:.2}s s1_surv={:?} seeds={seeds_eval} best={} ({}){regret_str} | top3=[{}]",
                bal_wall / wall.max(1e-6),
                bal_cpu / cpu.max(1e-6),
                rep.stage1_seconds,
                rep.stage2_seconds,
                rep.stage1_survivors,
                rep.best_index,
                describe_choice(&base_req, rep.best_index),
                top3.join(", ")
            );
        }
    }
}
