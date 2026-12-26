//! Wave 47D: Matched-CRN Final Exam benchmark for `endgame_evaluate` (`rem_turns <= 2` and `<= 3`)
//! across all 3 archetypes:
//! - Sense (`Agitato`)
//! - Logic `好印象` (`葛城リーリヤ【白線】`)
//! - Logic `やる気` (`花海佑芽【The Rolling Riceball】`)
//!
//! Run with:
//! `CARGO_BUILD_JOBS=4 cargo test --profile dev-release -p gk-exam --test endgame_bench -- --ignored --nocapture`

mod common;

use std::collections::BTreeMap;
use std::time::Instant;

use common::{
    build_agitato_sense_state, build_hakusen_imp_state, load_deck, load_drink_list,
    load_item_effects, mults_for_turns, rules_dir, standard_12_turn_types,
};
use gk_exam::{
    Action, EndgameConfig, ExamRng, ForcedChoice, Nested2Config, Objective, OptionKey, Rng,
    SearchConfig, SearchWorkspace, State, add_stage, apply, begin, endgame_evaluate,
    legal_actions, nested2_evaluate, new_state, shuffle_pile,
};
use gk_rules::{
    Card, CmpOp, Cond, Drink, Effect, Resource, ValueSource, load_cards, load_drinks,
    load_item_db,
};

fn build_ume_mot_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, gk_rules::ItemRule>,
    drinks_db: &BTreeMap<String, Drink>,
    seed: u64,
) -> (State, Rng) {
    let deck_names = [
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "眠気",
        "おっきなおにぎり+",
        "イメトレ+",
        "イメトレ+",
        "あふれる思い出+",
        "あふれる思い出+",
        "えいえいおー+",
        "えいえいおー+",
        "ゆるふわおしゃべり+",
        "ゆるふわおしゃべり+",
        "ありがとうの言葉+",
        "ごきげんスキップ+",
        "ハートの合図+",
        "ハートの合図+",
        "元気な挨拶+",
        "元気な挨拶+",
        "本番前夜+",
        "トキメキ+",
        "私がスター",
        "あのときの約束+",
        "お嬢様の晴れ舞台+",
        "せのびの魔法+",
    ];
    let deck = load_deck(&deck_names, lib);
    let tts = standard_12_turn_types();
    let mults = mults_for_turns(&tts, 10.62, 7.94, 21.06);
    let mut rng = Rng::seed_from_u64(seed);
    let mut s = new_state(&deck, &mults, 45, &mut rng, None, Some(lib), true);
    let drinks = load_drink_list(
        &["厳選初星ブレンド", "特製ハツボシエキス", "初星ホエイプロテイン"],
        drinks_db,
    );
    s.set_drinks(&drinks);

    let mut events = BTreeMap::new();
    events.insert(
        2,
        vec![Effect::Gain {
            res: Resource::Motivation,
            amount: 5.0,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        }],
    );
    events.insert(
        4,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Motivation,
                op: CmpOp::Ge,
                value: 16.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Motivation,
                amount: 10.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    events.insert(
        6,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Motivation,
                op: CmpOp::Ge,
                value: 24.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Genki,
                amount: 8.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    let item_names = [
        "はつぼしメダル（白）",
        "素敵なお仕事",
        "初星チャーム（黄）",
        "初星名刺ケース（白）",
        "メイクアップミラー",
    ];
    let items = load_item_effects(&item_names, items_db);
    add_stage(&mut s, &events, &items, Some(&tts), 0, 1);
    begin(&mut s, &mut rng);
    (s, rng)
}

#[derive(Clone, Copy)]
enum BaseSolver {
    Race(usize),
    Nested2 { worlds: usize, leaf_rollouts: usize },
}

fn pick_action(
    s: &State,
    ws: &mut SearchWorkspace,
    view: &mut State,
    hide_rng: &mut Rng,
    search_rng: &mut Rng,
    base: BaseSolver,
    endgame_cfg: Option<&EndgameConfig>,
) -> (Action, Vec<ForcedChoice>) {
    let acts = legal_actions(s);
    if acts.len() == 1 {
        return (acts[0], Vec::new());
    }
    view.clone_from_state(s);
    shuffle_pile(view, hide_rng);

    let res = if let Some(ecfg) = endgame_cfg {
        if s.turns_left() <= ecfg.max_rem_turns {
            let mut c = ecfg.clone();
            c.seed = search_rng.next_u64();
            endgame_evaluate(view, &c)
        } else {
            run_base(view, ws, search_rng.next_u64(), base)
        }
    } else {
        run_base(view, ws, search_rng.next_u64(), base)
    };

    let forced = res
        .best_choices(res.best_action)
        .iter()
        .map(|k| match k {
            OptionKey::None => ForcedChoice::None,
            OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
        })
        .collect();
    (res.best_action, forced)
}

fn run_base(view: &State, ws: &mut SearchWorkspace, seed: u64, base: BaseSolver) -> gk_exam::SearchResult {
    match base {
        BaseSolver::Race(rollouts) => {
            let cfg = SearchConfig {
                budget_s: 0.0,
                max_rollouts: Some(rollouts),
                objective: Objective::Mean,
                workers: 1,
                seed,
                collect_traces: false,
                ..Default::default()
            };
            ws.evaluate(view, &cfg, None)
        }
        BaseSolver::Nested2 {
            worlds,
            leaf_rollouts,
        } => {
            let cfg = Nested2Config {
                worlds,
                leaf_rollouts,
                objective: Objective::Mean,
                workers: 1,
                seed,
                collect_traces: false,
                ..Default::default()
            };
            nested2_evaluate(view, &cfg, None)
        }
    }
}

fn play_to_end(
    mut s: State,
    mut brng: Rng,
    mut hide_rng: Rng,
    mut search_rng: Rng,
    base: BaseSolver,
    endgame_cfg: Option<&EndgameConfig>,
) -> (i64, f64) {
    let t0 = Instant::now();
    let mut ws = SearchWorkspace::for_state(&s, None);
    let mut view = s.clone();
    while !s.done {
        let acts = legal_actions(&s);
        if acts.is_empty() {
            break;
        }
        let (chosen, forced) = pick_action(
            &s,
            &mut ws,
            &mut view,
            &mut hide_rng,
            &mut search_rng,
            base,
            endgame_cfg,
        );
        if !forced.is_empty() {
            s.forced = forced;
        }
        apply(&mut s, chosen, &mut brng);
        s.forced.clear();
        while s.turn_over && !s.done {
            gk_exam::end_turn(&mut s, &mut brng);
        }
    }
    (s.score, t0.elapsed().as_secs_f64() * 1000.0)
}

fn summarize(
    label: &str,
    base_scores: &[i64],
    cand_scores: &[i64],
    full_ms: &[f64],
    eg_ms: &[f64],
) {
    let n = base_scores.len() as f64;
    let base_mean = base_scores.iter().map(|&x| x as f64).sum::<f64>() / n;
    let cand_mean = cand_scores.iter().map(|&x| x as f64).sum::<f64>() / n;
    let diffs: Vec<f64> = base_scores
        .iter()
        .zip(cand_scores.iter())
        .map(|(&b, &c)| (c - b) as f64)
        .collect();
    let delta = diffs.iter().sum::<f64>() / n;
    let var = if diffs.len() > 1 {
        diffs.iter().map(|d| (d - delta).powi(2)).sum::<f64>() / (n - 1.0)
    } else {
        0.0
    };
    let se = (var / n).sqrt();
    let t_stat = if se > 0.0 { delta / se } else { 0.0 };
    let wins = diffs.iter().filter(|&&d| d > 0.0).count();
    let losses = diffs.iter().filter(|&&d| d < 0.0).count();
    let ties = diffs.len() - wins - losses;

    let mut ms_sorted = full_ms.to_vec();
    ms_sorted.sort_by(|a, b| a.total_cmp(b));
    let mean_ms = ms_sorted.iter().sum::<f64>() / n;
    let p99_idx = ((ms_sorted.len() as f64 * 0.99).ceil() as usize)
        .saturating_sub(1)
        .min(ms_sorted.len() - 1);
    let p99_ms = ms_sorted[p99_idx];

    let mut eg_sorted = eg_ms.to_vec();
    eg_sorted.sort_by(|a, b| a.total_cmp(b));
    let eg_mean = eg_sorted.iter().sum::<f64>() / n;
    let eg_p99 = eg_sorted[p99_idx];

    println!(
        "{label:<38} | base={base_mean:>8.0} | cand={cand_mean:>8.0} | dPt={delta:>+8.0} ± {se:<6.0} (t={t_stat:>+5.2}) | {wins:>2}W-{losses:>2}L-{ties:>2}T | exam {mean_ms:>6.1}ms (p99 {p99_ms:>6.1}ms) | tail3 {eg_mean:>6.1}ms (p99 {eg_p99:>6.1}ms)"
    );
}

fn run_archetype_suite<F>(
    name: &str,
    n_deals: usize,
    base: BaseSolver,
    base_name: &str,
    builder: F,
) where
    F: Fn(u64) -> (State, Rng) + Sync,
{
    println!("\n=== {name} | Baseline: {base_name} | N={n_deals} CRN deals ===");

    let cfg_t2 = EndgameConfig {
        max_rem_turns: 2,
        worlds_t2: 32,
        intra_draw_worlds: 8,
        node_limit: 50_000,
        ..Default::default()
    };
    let cfg_t3 = EndgameConfig {
        max_rem_turns: 3,
        worlds_t2: 32,
        worlds_t3: 8,
        worlds_t2_nested: 4,
        intra_draw_worlds: 8,
        top_k_t3: 4,
        node_limit: 50_000,
        ..Default::default()
    };

    let workers = 4usize.min(n_deals.max(1));
    let indices: Vec<usize> = (0..n_deals).collect();
    let chunk = n_deals.div_ceil(workers);

    let run_one = |i: usize| -> (i64, f64, f64, i64, f64, f64, i64, f64, f64) {
        let seed = 1000 + i as u64;
        let (mut s, mut brng) = builder(seed);
        let mut hide_rng = Rng::seed_from_u64(seed ^ 0x686964655f736565);
        let mut search_rng = Rng::seed_from_u64(seed ^ 0x7365617263685f30);

        let t_pref = Instant::now();
        let mut ws = SearchWorkspace::for_state(&s, None);
        let mut view = s.clone();
        while !s.done && s.turns_left() > 3 {
            let acts = legal_actions(&s);
            if acts.is_empty() {
                break;
            }
            let (chosen, forced) = pick_action(
                &s,
                &mut ws,
                &mut view,
                &mut hide_rng,
                &mut search_rng,
                base,
                None,
            );
            if !forced.is_empty() {
                s.forced = forced;
            }
            apply(&mut s, chosen, &mut brng);
            s.forced.clear();
            while s.turn_over && !s.done {
                gk_exam::end_turn(&mut s, &mut brng);
            }
        }
        let pref_ms = t_pref.elapsed().as_secs_f64() * 1000.0;

        let (sb, mb) = play_to_end(s.clone(), brng.clone(), hide_rng.clone(), search_rng.clone(), base, None);
        let (s2, m2) = play_to_end(s.clone(), brng.clone(), hide_rng.clone(), search_rng.clone(), base, Some(&cfg_t2));
        let (s3, m3) = play_to_end(s, brng, hide_rng, search_rng, base, Some(&cfg_t3));
        (sb, pref_ms + mb, mb, s2, pref_ms + m2, m2, s3, pref_ms + m3, m3)
    };

    let rows: Vec<_> = std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(workers);
        for ch in indices.chunks(chunk) {
            let run_ref = &run_one;
            handles.push(scope.spawn(move || {
                ch.iter().map(|&i| run_ref(i)).collect::<Vec<_>>()
            }));
        }
        handles
            .into_iter()
            .flat_map(|h| h.join().unwrap())
            .collect()
    });

    let mut base_scores = Vec::with_capacity(n_deals);
    let mut base_ms = Vec::with_capacity(n_deals);
    let mut base_eg = Vec::with_capacity(n_deals);
    let mut t2_scores = Vec::with_capacity(n_deals);
    let mut t2_ms = Vec::with_capacity(n_deals);
    let mut t2_eg = Vec::with_capacity(n_deals);
    let mut t3_scores = Vec::with_capacity(n_deals);
    let mut t3_ms = Vec::with_capacity(n_deals);
    let mut t3_eg = Vec::with_capacity(n_deals);

    for (sb, fb, eb, s2, f2, e2, s3, f3, e3) in rows {
        base_scores.push(sb);
        base_ms.push(fb);
        base_eg.push(eb);
        t2_scores.push(s2);
        t2_ms.push(f2);
        t2_eg.push(e2);
        t3_scores.push(s3);
        t3_ms.push(f3);
        t3_eg.push(e3);
    }

    summarize(&format!("{base_name} (baseline)"), &base_scores, &base_scores, &base_ms, &base_eg);
    summarize(&format!("{base_name} + endgame<=2 (W32)"), &base_scores, &t2_scores, &t2_ms, &t2_eg);
    summarize(&format!("{base_name} + endgame<=3 (W8x4,k4)"), &base_scores, &t3_scores, &t3_ms, &t3_eg);
}

#[test]
#[ignore]
fn wave47d_endgame_crn_benchmark() {
    let rdir = rules_dir();
    let lib = load_cards(&rdir).expect("load cards");
    let items_db = load_item_db(&rdir).expect("load items");
    let drinks_db = load_drinks(&rdir).expect("load drinks");

    let n_deals: usize = std::env::var("GK_BENCH_DEALS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(50);

    // 1. Sense Agitato (baseline: race r=256)
    run_archetype_suite(
        "Sense Agitato",
        n_deals,
        BaseSolver::Race(256),
        "race r=256",
        |seed| build_agitato_sense_state(&lib, &items_db, Some(&drinks_db), seed),
    );

    // 2. Logic 好印象 白線 (baselines: race r=256 and nested2 W16xR4)
    run_archetype_suite(
        "Logic 好印象 (白線)",
        n_deals,
        BaseSolver::Race(256),
        "race r=256",
        |seed| build_hakusen_imp_state(&lib, &items_db, Some(&drinks_db), seed),
    );
    run_archetype_suite(
        "Logic 好印象 (白線)",
        n_deals,
        BaseSolver::Nested2 {
            worlds: 16,
            leaf_rollouts: 4,
        },
        "nested2 W16xR4",
        |seed| build_hakusen_imp_state(&lib, &items_db, Some(&drinks_db), seed),
    );

    // 3. Logic やる気 Ume (baselines: race r=256 and nested2 W16xR4)
    run_archetype_suite(
        "Logic やる気 (Ume)",
        n_deals,
        BaseSolver::Race(256),
        "race r=256",
        |seed| build_ume_mot_state(&lib, &items_db, &drinks_db, seed),
    );
    run_archetype_suite(
        "Logic やる気 (Ume)",
        n_deals,
        BaseSolver::Nested2 {
            worlds: 16,
            leaf_rollouts: 4,
        },
        "nested2 W16xR4",
        |seed| build_ume_mot_state(&lib, &items_db, &drinks_db, seed),
    );
}

fn run_wave51c_suite<F>(
    name: &str,
    n_deals: usize,
    base: BaseSolver,
    base_name: &str,
    candidates: &[(&str, EndgameConfig)],
    builder: F,
) where
    F: Fn(u64) -> (State, Rng) + Sync,
{
    println!("\n=== Wave 51C | {name} | Baseline: {base_name} + endgame<=2 (W32, w=4) | N={n_deals} CRN deals ===");

    let cfg_t2 = EndgameConfig {
        max_rem_turns: 2,
        worlds_t2: 32,
        intra_draw_worlds: 8,
        node_limit: 50_000,
        workers: 4,
        ..Default::default()
    };

    // 3 outer deal threads x 4 inner solver workers = 12 threads (no oversubscription on 12-core box).
    let outer_workers = 3usize.min(n_deals.max(1));
    let indices: Vec<usize> = (0..n_deals).collect();
    let chunk = n_deals.div_ceil(outer_workers);

    let run_one = |i: usize| -> (i64, f64, f64, Vec<(i64, f64, f64)>) {
        let seed = 1000 + i as u64;
        let (mut s, mut brng) = builder(seed);
        let mut hide_rng = Rng::seed_from_u64(seed ^ 0x686964655f736565);
        let mut search_rng = Rng::seed_from_u64(seed ^ 0x7365617263685f30);

        let t_pref = Instant::now();
        let mut ws = SearchWorkspace::for_state(&s, None);
        let mut view = s.clone();
        while !s.done && s.turns_left() > 3 {
            let acts = legal_actions(&s);
            if acts.is_empty() {
                break;
            }
            let (chosen, forced) = pick_action(
                &s,
                &mut ws,
                &mut view,
                &mut hide_rng,
                &mut search_rng,
                base,
                None,
            );
            if !forced.is_empty() {
                s.forced = forced;
            }
            apply(&mut s, chosen, &mut brng);
            s.forced.clear();
            while s.turn_over && !s.done {
                gk_exam::end_turn(&mut s, &mut brng);
            }
        }
        let pref_ms = t_pref.elapsed().as_secs_f64() * 1000.0;

        let (s2, m2) = play_to_end(
            s.clone(),
            brng.clone(),
            hide_rng.clone(),
            search_rng.clone(),
            base,
            Some(&cfg_t2),
        );
        let mut cand_res = Vec::with_capacity(candidates.len());
        for (_, ccfg) in candidates {
            let (sc, mc) = play_to_end(
                s.clone(),
                brng.clone(),
                hide_rng.clone(),
                search_rng.clone(),
                base,
                Some(ccfg),
            );
            cand_res.push((sc, pref_ms + mc, mc));
        }
        (s2, pref_ms + m2, m2, cand_res)
    };

    let rows: Vec<_> = std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(outer_workers);
        for ch in indices.chunks(chunk) {
            let run_ref = &run_one;
            handles.push(scope.spawn(move || {
                ch.iter().map(|&i| run_ref(i)).collect::<Vec<_>>()
            }));
        }
        handles
            .into_iter()
            .flat_map(|h| h.join().unwrap())
            .collect()
    });

    let mut base_scores = Vec::with_capacity(n_deals);
    let mut base_ms = Vec::with_capacity(n_deals);
    let mut base_eg = Vec::with_capacity(n_deals);
    let mut cand_scores: Vec<Vec<i64>> = vec![Vec::with_capacity(n_deals); candidates.len()];
    let mut cand_ms: Vec<Vec<f64>> = vec![Vec::with_capacity(n_deals); candidates.len()];
    let mut cand_eg: Vec<Vec<f64>> = vec![Vec::with_capacity(n_deals); candidates.len()];

    for (sb, fb, eb, cres) in rows {
        base_scores.push(sb);
        base_ms.push(fb);
        base_eg.push(eb);
        for (j, (sc, fc, ec)) in cres.into_iter().enumerate() {
            cand_scores[j].push(sc);
            cand_ms[j].push(fc);
            cand_eg[j].push(ec);
        }
    }

    summarize(
        &format!("{base_name} + eg<=2 (W32) [base]"),
        &base_scores,
        &base_scores,
        &base_ms,
        &base_eg,
    );
    for (j, (label, _)) in candidates.iter().enumerate() {
        summarize(
            label,
            &base_scores,
            &cand_scores[j],
            &cand_ms[j],
            &cand_eg[j],
        );
    }
}

#[test]
#[ignore]
fn wave51c_capped_endgame_crn_benchmark() {
    let rdir = rules_dir();
    let lib = load_cards(&rdir).expect("load cards");
    let items_db = load_item_db(&rdir).expect("load items");
    let drinks_db = load_drinks(&rdir).expect("load drinks");

    let n_deals: usize = std::env::var("GK_BENCH_DEALS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(50);

    let candidates: Vec<(&str, EndgameConfig)> = vec![
        (
            "eg<=3 W8x4 k4 nl3=50k ms=0",
            EndgameConfig {
                max_rem_turns: 3,
                worlds_t2: 32,
                worlds_t3: 8,
                worlds_t2_nested: 4,
                intra_draw_worlds: 8,
                top_k_t3: 4,
                node_limit: 50_000,
                node_limit_t3: 50_000,
                max_ms: 0,
                workers: 4,
                ..Default::default()
            },
        ),
        (
            "eg<=3 W8x4 k4 nl3=4k ms=0",
            EndgameConfig {
                max_rem_turns: 3,
                worlds_t2: 32,
                worlds_t3: 8,
                worlds_t2_nested: 4,
                intra_draw_worlds: 8,
                top_k_t3: 4,
                node_limit: 50_000,
                node_limit_t3: 4_000,
                max_ms: 0,
                workers: 4,
                ..Default::default()
            },
        ),
        (
            "eg<=3 W8x4 k4 nl3=4k ms=400",
            EndgameConfig {
                max_rem_turns: 3,
                worlds_t2: 32,
                worlds_t3: 8,
                worlds_t2_nested: 4,
                intra_draw_worlds: 8,
                top_k_t3: 4,
                node_limit: 50_000,
                node_limit_t3: 4_000,
                max_ms: 400,
                workers: 4,
                ..Default::default()
            },
        ),
        (
            "eg<=3 W8x4 k4 nl3=8k ms=500",
            EndgameConfig {
                max_rem_turns: 3,
                worlds_t2: 32,
                worlds_t3: 8,
                worlds_t2_nested: 4,
                intra_draw_worlds: 8,
                top_k_t3: 4,
                node_limit: 50_000,
                node_limit_t3: 8_000,
                max_ms: 500,
                workers: 4,
                ..Default::default()
            },
        ),
        (
            "eg<=3 W12x4 k4 nl3=6k ms=600",
            EndgameConfig {
                max_rem_turns: 3,
                worlds_t2: 32,
                worlds_t3: 12,
                worlds_t2_nested: 4,
                intra_draw_worlds: 8,
                top_k_t3: 4,
                node_limit: 50_000,
                node_limit_t3: 6_000,
                max_ms: 600,
                workers: 4,
                ..Default::default()
            },
        ),
        (
            "eg<=3 W8x4 k0 nl3=4k ms=500",
            EndgameConfig {
                max_rem_turns: 3,
                worlds_t2: 32,
                worlds_t3: 8,
                worlds_t2_nested: 4,
                intra_draw_worlds: 8,
                top_k_t3: 0,
                node_limit: 50_000,
                node_limit_t3: 4_000,
                max_ms: 500,
                workers: 4,
                ..Default::default()
            },
        ),
    ];

    // 1. Sense Agitato (live baseline: race r=256 + endgame<=2 W32)
    run_wave51c_suite(
        "Sense Agitato",
        n_deals,
        BaseSolver::Race(256),
        "race r=256",
        &candidates,
        |seed| build_agitato_sense_state(&lib, &items_db, Some(&drinks_db), seed),
    );

    // 2. Logic 好印象 (白線) (race r=256 + endgame<=2 W32)
    run_wave51c_suite(
        "Logic 好印象 (白線)",
        n_deals,
        BaseSolver::Race(256),
        "race r=256",
        &candidates,
        |seed| build_hakusen_imp_state(&lib, &items_db, Some(&drinks_db), seed),
    );

    // 3. Logic やる気 (Ume) (race r=256 + endgame<=2 W32)
    run_wave51c_suite(
        "Logic やる気 (Ume)",
        n_deals,
        BaseSolver::Race(256),
        "race r=256",
        &candidates,
        |seed| build_ume_mot_state(&lib, &items_db, &drinks_db, seed),
    );
}
