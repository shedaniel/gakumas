use std::path::{Path, PathBuf};

use gk_exam::{
    DistillModel, LEGEND_FINAL_RANK1_EVAL, LEGEND_FINAL_RANK2_EVAL, LEGEND_FINAL_RANK3_EVAL,
    LEGEND_MIDTERM_RANK1_STAT_EVAL, LEGEND_MIDTERM_RANK2_STAT_EVAL,
    LEGEND_MIDTERM_RANK3_STAT_EVAL, ScoreCurve,
};
use gk_produce::rating::{
    PRODUCE_GRADE_THRESHOLDS, apply_exam_rank_stat_bonus, eval_legend, eval_legend_pre_bonus,
    eval_regular_pro_master, final_eval_legend, final_rank_bonus, final_rank_stat_bonus,
    grade_for_eval, marginal_final_eval, marginal_midterm_eval, midterm_eval_legend,
    midterm_rank_stat_bonus,
};
use gk_produce::sim::{
    ChallengeLoadout, ProduceSimConfig, ProduceSimEnv, SupportLoadout, run_batch,
    simulate_produce_run,
};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf()
}

fn rules_dir() -> PathBuf {
    repo_root().join("server/gk/exam/rules")
}

fn find_master_dir() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("master");
        if p.join("produce_hajime_legend.json").is_file() {
            return Some(p);
        }
    }
    let local = repo_root().join("data/master");
    if local.join("produce_hajime_legend.json").is_file() {
        return Some(local);
    }
    let proj = PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/master");
    if proj.join("produce_hajime_legend.json").is_file() {
        return Some(proj);
    }
    None
}

fn find_q_v2_npz() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("models/q_v2.npz");
        if p.is_file() {
            return Some(p);
        }
    }
    let local = repo_root().join("data/models/q_v2.npz");
    if local.is_file() {
        return Some(local);
    }
    let proj = PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/models/q_v2.npz");
    if proj.is_file() {
        return Some(proj);
    }
    if let Ok(home) = std::env::var("HOME") {
        let p = Path::new(&home).join(".cache/gk-research/q_v2.npz");
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

#[test]
fn legend_midterm_eval_breakpoints() {
    // Failing ranks (>= 4) use 0.22 * score
    assert_eq!(midterm_eval_legend(0, 4), 0);
    assert_eq!(midterm_eval_legend(10_000, 4), 2200);
    assert_eq!(midterm_eval_legend(15_000, 5), 3300);

    // Passing ranks (1..=3) across every piecewise segment
    assert_eq!(midterm_eval_legend(0, 1), 0);
    assert_eq!(midterm_eval_legend(5_000, 1), 550);
    assert_eq!(midterm_eval_legend(10_000, 1), 1100);
    assert_eq!(midterm_eval_legend(15_000, 2), 1500);
    assert_eq!(midterm_eval_legend(20_000, 2), 1900);
    assert_eq!(midterm_eval_legend(25_000, 3), 2150);
    assert_eq!(midterm_eval_legend(30_000, 1), 2400);
    assert_eq!(midterm_eval_legend(35_000, 1), 2440);
    assert_eq!(midterm_eval_legend(40_000, 1), 2480);
    assert_eq!(midterm_eval_legend(45_000, 1), 2495);
    assert_eq!(midterm_eval_legend(50_000, 1), 2510);
    assert_eq!(midterm_eval_legend(55_000, 1), 2520);
    assert_eq!(midterm_eval_legend(60_000, 1), 2530);
    assert_eq!(midterm_eval_legend(130_000, 1), 2600);
    assert_eq!(midterm_eval_legend(200_000, 1), 2670);
    assert_eq!(midterm_eval_legend(500_000, 1), 2670);
}

#[test]
fn legend_final_eval_breakpoints() {
    assert_eq!(final_eval_legend(-100), 0);
    assert_eq!(final_eval_legend(0), 0);
    assert_eq!(final_eval_legend(100_000), 1500);
    assert_eq!(final_eval_legend(300_000), 4500);
    assert_eq!(final_eval_legend(400_000), 5500);
    assert_eq!(final_eval_legend(500_000), 6500);
    assert_eq!(final_eval_legend(550_000), 6900);
    assert_eq!(final_eval_legend(600_000), 7300);
    assert_eq!(final_eval_legend(1_000_000), 7700);
    assert_eq!(final_eval_legend(2_000_000), 8700);
    assert_eq!(final_eval_legend(5_000_000), 8700);
}

#[test]
fn legend_full_eval_capping_and_bonuses() {
    assert_eq!(final_rank_bonus(1), 1700);
    assert_eq!(final_rank_bonus(2), 900);
    assert_eq!(final_rank_bonus(3), 500);
    assert_eq!(final_rank_bonus(4), 0);

    // Pre-bonus stats [2900, 2000, 2950] with 1st Midterm (+80) and 1st Final (+160) -> +240 each
    // -> [3140, 2240, 3190] -> capped at 3000 -> [3000, 2240, 3000], sum = 8240
    let post = apply_exam_rank_stat_bonus([2900, 2000, 2950], 1, 1);
    assert_eq!(post, [3140, 2240, 3190]);
    let b1 = eval_legend(post, 40_000, 1, 500_000, 1);
    let b2 = eval_legend_pre_bonus([2900, 2000, 2950], 40_000, 1, 500_000, 1);
    assert_eq!(b1, b2);
    assert_eq!(b1.capped_stats, [3000, 2240, 3000]);
    assert_eq!(b1.stats_sum, 8240);
    assert_eq!(b1.stats_eval, 17_304); // 2.1 * 8240
    assert_eq!(b1.midterm_eval, 2480);
    assert_eq!(b1.final_eval, 6500);
    assert_eq!(b1.rank_bonus, 1700);
    assert_eq!(b1.total, 17_304 + 2480 + 6500 + 1700);
    assert_eq!(b1.grade(), "SSSS");

    // Theoretical ceiling: 3000*3 = 9000 -> 18900 + 2670 + 8700 + 1700 = 31970
    let max_b = eval_legend([3500, 3500, 3500], 300_000, 1, 3_000_000, 1);
    assert_eq!(max_b.total, 31_970);
    assert_eq!(max_b.grade(), "SSSS");
}

#[test]
fn regular_pro_master_eval_and_grades() {
    let b = eval_regular_pro_master(1500, [1600, 1200, 1500], 35_000, 1);
    // capped [1500, 1200, 1500] -> sum 4200 -> floor(2.3 * 4200) = 9660
    // final 35_000 -> 0.02*35000 + 2850 = 3550
    // rank 1 -> 1700
    assert_eq!(b.stats_sum, 4200);
    assert_eq!(b.stats_eval, 9660);
    assert_eq!(b.midterm_eval, 0);
    assert_eq!(b.final_eval, 3550);
    assert_eq!(b.rank_bonus, 1700);
    assert_eq!(b.total, 14_910);
    assert_eq!(b.grade(), "S+");

    // Cap at 200k+ -> 5250
    let b_cap = eval_regular_pro_master(1800, [1000, 1000, 1000], 250_000, 2);
    assert_eq!(b_cap.final_eval, 5250);
    assert_eq!(b_cap.rank_bonus, 900);

    // Every ProduceGrade.yaml threshold exact check
    assert_eq!(grade_for_eval(-50), "F");
    for (idx, &(thr, label)) in PRODUCE_GRADE_THRESHOLDS.iter().enumerate() {
        assert_eq!(grade_for_eval(thr), label);
        if idx > 0 {
            assert_eq!(grade_for_eval(thr - 1), PRODUCE_GRADE_THRESHOLDS[idx - 1].1);
        }
    }
}

#[test]
fn marginal_derivatives_match_piecewise_slopes() {
    assert!((marginal_midterm_eval(5_000) - 0.11).abs() < 1e-12);
    assert!((marginal_midterm_eval(15_000) - 0.08).abs() < 1e-12);
    assert!((marginal_midterm_eval(25_000) - 0.05).abs() < 1e-12);
    assert!((marginal_midterm_eval(35_000) - 0.008).abs() < 1e-12);
    assert!((marginal_midterm_eval(45_000) - 0.003).abs() < 1e-12);
    assert!((marginal_midterm_eval(55_000) - 0.002).abs() < 1e-12);
    assert!((marginal_midterm_eval(100_000) - 0.001).abs() < 1e-12);
    assert!((marginal_midterm_eval(250_000) - 0.0).abs() < 1e-12);

    assert!((marginal_final_eval(100_000) - 0.015).abs() < 1e-12);
    assert!((marginal_final_eval(400_000) - 0.01).abs() < 1e-12);
    assert!((marginal_final_eval(550_000) - 0.008).abs() < 1e-12);
    assert!((marginal_final_eval(1_000_000) - 0.001).abs() < 1e-12);
    assert!((marginal_final_eval(2_500_000) - 0.0).abs() < 1e-12);
}

#[test]
fn legend_rating_parity_with_gk_exam_score_curve() {
    let mid_curve = ScoreCurve::legend_midterm_base();
    let final_curve = ScoreCurve::legend_final_base();

    let breakpoints = [
        -100_i64,
        -1,
        0,
        1,
        9_999,
        10_000,
        10_001,
        19_999,
        20_000,
        20_001,
        29_999,
        30_000,
        30_001,
        39_999,
        40_000,
        40_001,
        49_999,
        50_000,
        50_001,
        59_999,
        60_000,
        60_001,
        80_000,
        100_000,
        199_999,
        200_000,
        200_001,
        299_999,
        300_000,
        300_001,
        400_000,
        499_999,
        500_000,
        500_001,
        599_999,
        600_000,
        600_001,
        1_000_000,
        1_999_999,
        2_000_000,
        2_000_001,
        3_000_000,
    ];

    for &s in &breakpoints {
        let expected_mid = if s <= 0 {
            0
        } else {
            mid_curve.eval(s).floor() as i32
        };
        for rank in 1..=3_u8 {
            assert_eq!(
                midterm_eval_legend(s, rank),
                expected_mid,
                "midterm parity mismatch at score={s}, rank={rank}"
            );
        }

        let expected_final = if s <= 0 {
            0
        } else {
            final_curve.eval(s).floor() as i32
        };
        assert_eq!(
            final_eval_legend(s),
            expected_final,
            "final parity mismatch at score={s}"
        );

        // Verify right-derivative matches curve(s+1) - curve(s) for s >= 0.
        if s >= 0 {
            let mid_diff = mid_curve.eval(s + 1) - mid_curve.eval(s);
            assert!(
                (marginal_midterm_eval(s) - mid_diff).abs() < 1e-9,
                "midterm marginal mismatch at score={s}: {} vs {mid_diff}",
                marginal_midterm_eval(s)
            );
            let final_diff = final_curve.eval(s + 1) - final_curve.eval(s);
            assert!(
                (marginal_final_eval(s) - final_diff).abs() < 1e-9,
                "final marginal mismatch at score={s}: {} vs {final_diff}",
                marginal_final_eval(s)
            );
        } else {
            assert_eq!(marginal_midterm_eval(s), 0.0);
            assert_eq!(marginal_final_eval(s), 0.0);
        }
    }

    // Rank-eval constants in gk-exam match gk-produce rank + stat bonuses exactly.
    assert_eq!(
        LEGEND_MIDTERM_RANK1_STAT_EVAL,
        ((3 * midterm_rank_stat_bonus(1) * 21) / 10) as f64
    );
    assert_eq!(
        LEGEND_MIDTERM_RANK2_STAT_EVAL,
        ((3 * midterm_rank_stat_bonus(2) * 21) / 10) as f64
    );
    assert_eq!(
        LEGEND_MIDTERM_RANK3_STAT_EVAL,
        ((3 * midterm_rank_stat_bonus(3) * 21) / 10) as f64
    );
    assert_eq!(
        LEGEND_FINAL_RANK1_EVAL,
        (final_rank_bonus(1) + (3 * final_rank_stat_bonus(1) * 21) / 10) as f64
    );
    assert_eq!(
        LEGEND_FINAL_RANK2_EVAL,
        (final_rank_bonus(2) + (3 * final_rank_stat_bonus(2) * 21) / 10) as f64
    );
    assert_eq!(
        LEGEND_FINAL_RANK3_EVAL,
        (final_rank_bonus(3) + (3 * final_rank_stat_bonus(3) * 21) / 10) as f64
    );
}

#[test]
fn sim_crn_reproducibility_and_smoke() {
    let Some(master_dir) = find_master_dir() else {
        eprintln!("skipping real masterdata sim test (produce_hajime_legend.json not found)");
        return;
    };
    let env = ProduceSimEnv::load(&master_dir, rules_dir()).expect("load ProduceSimEnv");
    let model = find_q_v2_npz().and_then(|p| DistillModel::load(p).ok());

    let cfg = ProduceSimConfig {
        idol: "葛城リーリヤ【Agitato】".to_string(),
        deals: 4,
        record_trace: true,
        ..ProduceSimConfig::default()
    };

    let r1 = simulate_produce_run(&env, &cfg, model.as_ref(), 42).expect("sim run 1");
    let r2 = simulate_produce_run(&env, &cfg, model.as_ref(), 42).expect("sim run 2");
    assert_eq!(r1, r2, "same seed must yield bit-identical ProduceRunResult");

    assert!(!r1.trace.is_empty());
    assert!(r1.stats.iter().all(|&s| s > 0 && s <= 3000));
    assert!(r1.deck_size >= 7);
    assert!(r1.eval_score > 0);
    assert!(!r1.grade.is_empty());

    // 5-run batch smoke test
    let (batch, summary) =
        run_batch(&env, &cfg, model.as_ref(), 5, 100, 0).expect("5-run batch");
    assert_eq!(batch.len(), 5);
    assert_eq!(summary.count, 5);
    assert!(summary.mean_eval > 0.0);
    assert!(summary.elapsed_secs > 0.0);

    // Ablation: no challenge items gives 1.0x rival scaling and +0 lesson cap
    let cfg_no_chal = ProduceSimConfig {
        challenge: Some(ChallengeLoadout::disabled()),
        deals: 4,
        ..ProduceSimConfig::default()
    };
    let r_no_chal =
        simulate_produce_run(&env, &cfg_no_chal, model.as_ref(), 42).expect("no-chal run");
    assert!(r_no_chal.eval_score > 0);

    // `--no-hp-opt` baseline arm and the `agitato-live` support preset both run.
    let cfg_base = ProduceSimConfig {
        use_battle_utility: false,
        support: Some(SupportLoadout::agitato_live_preset()),
        deals: 4,
        ..ProduceSimConfig::default()
    };
    let r_base = simulate_produce_run(&env, &cfg_base, model.as_ref(), 42).expect("baseline run");
    assert!(r_base.eval_score > 0);
}

/// Fidelity checks against the live run of 2026-12-11 (葛城リーリヤ【Agitato】, exam config `vida-03`).
#[test]
fn sim_exam_fidelity_against_live_reads() {
    let Some(master_dir) = find_master_dir() else {
        eprintln!("skipping real masterdata fidelity test (produce_hajime_legend.json not found)");
        return;
    };
    let env = ProduceSimEnv::load(&master_dir, rules_dir()).expect("load ProduceSimEnv");
    let mid = env
        .master
        .exam_spec("midterm", Some("葛城リーリヤ【Agitato】"), None, None)
        .expect("midterm spec");
    // The exam multiplier against every live HUD read (docs/architecture.md, Exam multiplier formula):
    // (exam, run-log stats, HUD %, stats a few points above that give the HUD % exactly; the log lags).
    let fin = env.master.exam_spec("final", Some("葛城リーリヤ【Agitato】"), None, None).expect("final spec");
    let reads: [(&gk_produce::ExamSpec, [f64; 3], [i64; 3], [f64; 3]); 3] = [
        (&mid, [532.0, 372.0, 539.0], [896, 863, 1245], [534.0, 375.0, 539.0]),
        (&mid, [589.0, 264.0, 631.0], [1059, 734, 1449], [624.0, 264.0, 631.0]),
        (&fin, [938.0, 532.0, 1941.0], [750, 561, 1448], [943.0, 572.0, 1941.0]),
    ];
    for (spec, stats, hud, lagged) in reads {
        let pct = |m: gk_produce::StatMap| m.as_array().map(|v| (v * 100.0).round() as i64);
        let at_read = pct(spec.score_mults(stats[0], stats[1], stats[2]));
        let at_lagged = pct(spec.score_mults(lagged[0], lagged[1], lagged[2]));
        assert_eq!(at_lagged, hud, "exact a few stat points above the log {stats:?}");
        for t in 0..3 {
            assert!(lagged[t] >= stats[t] && lagged[t] - stats[t] <= 45.0);
            let err = (hud[t] - at_read[t]) as f64 / hud[t] as f64;
            assert!((0.0..0.055).contains(&err), "{stats:?} type {t}: {} vs HUD {}", at_read[t], hud[t]);
            // The raw curve (no ○/△/× factor, no +100 %, no 1.5) is 14–37 % under every read.
            let raw = gk_produce::interp_curve(&spec.curve, stats[t], t + 1) * 100.0;
            assert!(raw < 0.87 * hud[t] as f64, "raw curve {raw} vs HUD {}", hud[t]);
        }
    }
    assert_eq!(mid.score_mults(589.0, 264.0, 631.0).da, 7.34);
    // Its turns were Vo 2 / Da 3 / Vi 5, ending Vo, Da, Vi; the final's (12 turns) Vo 3 / Da 4 / Vi 5.
    for (spec, want) in [(mid.clone(), [2, 3, 5]), (fin.clone(), [3, 4, 5])] {
        let tt = gk_produce::exam_turns(spec.weights, spec.turns as usize);
        let count = |k: &str| tt.iter().filter(|t| t.as_str() == k).count();
        assert_eq!([count("vo"), count("da"), count("vi")], want);
        let tail: Vec<&str> = tt[tt.len() - 3..].iter().map(|t| t.as_str()).collect();
        assert_eq!(tail, ["vo", "da", "vi"]);
    }

    // Challenge P-items raise rivals per trigger: none yet → 1.0, all fired → 2.25 (+125 %, as guides say).
    let info = env.master.idol_plan("葛城リーリヤ【Agitato】").unwrap();
    let ch = ChallengeLoadout::recommended_for(info);
    assert!((ch.rival_mult_after(0, 0, 0) - 1.0).abs() < 1e-9);
    assert!((ch.rival_mult_after(5, 3, 5) - 2.25).abs() < 1e-9);
    assert!((ch.rival_score_mult - 2.25).abs() < 1e-9);

    // The shared trigger counter (emulator and live agent): 17-card item needs a 17+ card deck, the 3-card item
    // fires on every 3rd card, the 授業 item per 授業; each is capped (5 / 3 / 5) and a rival boost of 8 / 15 / 8 %.
    let mut t = gk_produce::ChallengeTriggers::default();
    assert_eq!(t.on_card_acquired(&ch, 16), (false, false));
    assert_eq!(t.on_card_acquired(&ch, 17), (true, false));
    assert_eq!(t.on_card_acquired(&ch, 18), (true, true));
    assert!(t.on_school_end(&ch));
    assert_eq!((t.slot1, t.school_end, t.every3), (2, 1, 1));
    assert!((t.rival_mult(&ch) - (1.0 + 0.08 * 2.0 + 0.15 + 0.08)).abs() < 1e-9);
    for _ in 0..30 {
        t.on_card_acquired(&ch, 30);
        t.on_school_end(&ch);
    }
    assert_eq!((t.slot1, t.school_end, t.every3), (5, 3, 5));
    assert!((t.rival_mult(&ch) - 2.25).abs() < 1e-9);
    let off = ChallengeLoadout::disabled();
    let mut t2 = gk_produce::ChallengeTriggers::default();
    assert_eq!(t2.on_card_acquired(&off, 20), (false, false));
    assert!(!t2.on_school_end(&off));
    assert!((t2.rival_mult(&off) - 1.0).abs() < 1e-9);

    // The run records each exam; Legend lessons split the score past clear over all three stats.
    let cfg = ProduceSimConfig { deals: 4, record_trace: true, exam_rollouts: Some(16), ..ProduceSimConfig::default() };
    let r = simulate_produce_run(&env, &cfg, None, 42).expect("sim run");
    let ex = r.exams.first().expect("midterm recorded");
    assert_eq!(ex.kind, "midterm");
    assert_eq!(ex.turn_types.len(), 10);
    assert!(ex.rival_mult >= 1.0 && ex.rival_mult <= 2.25);
    assert!(ex.pass_line > 0);
    let w3 = r.trace.iter().find(|w| w.week == 3).unwrap();
    let w4 = r.trace.iter().find(|w| w.week == 4).unwrap();
    let grew = (0..3).filter(|&i| w4.stats[i] > w3.stats[i]).count();
    if w4.detail.contains("score=") && !w4.detail.contains("(+0") {
        let perfect = w4
            .detail
            .split("score=")
            .nth(1)
            .and_then(|t| t.split_once('/'))
            .map(|(a, b)| a.parse::<i64>().unwrap_or(0) >= b.split(' ').next().unwrap_or("0").parse::<i64>().unwrap_or(i64::MAX))
            .unwrap_or(false);
        if perfect {
            assert_eq!(grew, 3, "a PERFECT legend lesson raises all three stats: {:?} -> {:?}", w3.stats, w4.stats);
        }
    }
}

/// The StatPlanner on the real 初 Legend master (葛城リーリヤ【Agitato】, `vida-03`: final criteria Vo 1062 /
/// Da 1360 / Vi 1827, turns Vo 3 / Da 4 / Vi 5): at W16 it sends the lesson to the stat it carries past its
/// criterion, and values a point at ≥ 2.1 評価値 everywhere.
#[test]
fn stat_planner_on_real_master_w16() {
    use gk_produce::{
        ProduceMaster, StatMap, WeekHeuristicParams, WeekOptionInput, WeekStatus, recommend_week_action,
    };
    let Some(master_dir) = find_master_dir() else {
        eprintln!("skipping stat planner test (produce_hajime_legend.json not found)");
        return;
    };
    let m = ProduceMaster::from_file(master_dir.join("produce_hajime_legend.json")).unwrap();
    let idol = m.idol_plan("葛城リーリヤ【Agitato】").unwrap().id.clone();
    let opts: Vec<WeekOptionInput> = ["vo", "da", "vi"]
        .iter()
        .map(|s| WeekOptionInput {
            kind: Some("lesson".into()),
            stat: Some(s.to_string()),
            expected_gain: Some(720.0),
            ..Default::default()
        })
        .collect();
    let status = |stats: StatMap| WeekStatus {
        week: 16,
        total_weeks: Some(18),
        midterm_week: Some(10),
        difficulty: Some("legend".into()),
        idol: Some(idol.clone()),
        stamina: Some(30),
        max_stamina: Some(36),
        stats,
        lesson_limit_up: Some(90.0),
        ..Default::default()
    };
    // Vi 1500 + 395 clear + 108 → past 1827; Da is already past 1360.
    let rec = recommend_week_action(&status(StatMap::new(1100.0, 1400.0, 1500.0)), &opts, Some(&m), WeekHeuristicParams::default())
        .unwrap();
    assert_eq!(rec.stat.as_deref(), Some("vi"), "{rec:?}");
    // Vi 1200 cannot reach 1827 with this lesson, Da 1100 crosses 1360 with it.
    let rec = recommend_week_action(&status(StatMap::new(1100.0, 1100.0, 1200.0)), &opts, Some(&m), WeekHeuristicParams::default())
        .unwrap();
    assert_eq!(rec.stat.as_deref(), Some("da"), "{rec:?}");
    for r in &rec.ranked {
        assert!(r.reason.contains("Δ評価値"), "{}", r.reason);
    }
}
