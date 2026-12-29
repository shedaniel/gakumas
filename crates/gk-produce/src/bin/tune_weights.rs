//! Plan-generic per-loadout SPSA weight auto-tuner CLI (`tune_weights`).
//!
//! Reads any saved `loadout_<idol>.json`, tunes its plan-appropriate [`PlanWeights`]
//! via log-space SPSA (passing candidate weights directly through `ProduceSimConfig.plan_weights`
//! and `SearchConfig.weights` with zero global override mutexes), gates promotion on disjoint
//! held-out CRN-paired full-produce seeds, and atomically merges `"plan_weights"` (and optional
//! `"battle_policy"`) while preserving every existing key in the loadout JSON.

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;
use std::sync::Arc;
use web_time::Instant;

use gk_exam::{
    BattlePolicyMode, CardId, CardPool, DistillModel, ExamRng, ForcedChoice, OptionKey,
    PlanWeights, Rng, RolloutPolicy, SearchConfig, StageSetup, build_keyed_state, evaluate,
    legal_actions, playout_with_policy, shuffle_pile, step, weights_for_with_base,
};
use gk_produce::loadout::{AccountBonus, load_saved_loadout_json_file};
use gk_produce::sim::{
    ProduceRunResult, ProduceSimConfig, ProduceSimEnv, SupportLoadout, compile_gimmicks, run_batch,
};
use gk_produce::weight_tune::{
    CrnGateConfig, CrnGateResult, SpsaConfig, SpsaOptimizer, baseline_weights, evaluate_crn_gate,
    geom_pct_gain, merge_loadout_json, plan_params, shrink_log_space, validate_disjoint_seed_ranges,
};
use gk_rules::{Card, Drink, Effect, TurnType};
use serde::Serialize;

#[derive(Clone, Copy, PartialEq, Eq)]
enum TuneMode {
    Playout,
    Race,
    Produce,
}

impl TuneMode {
    fn as_str(self) -> &'static str {
        match self {
            TuneMode::Playout => "playout",
            TuneMode::Race => "race",
            TuneMode::Produce => "produce",
        }
    }
}

struct Cli {
    loadout_path: PathBuf,
    mode: TuneMode,
    iters: usize,
    train_seeds: usize,
    val_seeds: usize,
    train_seed0: u64,
    val_seed0: u64,
    deals: usize,
    val_deals: usize,
    exam_rollouts: usize,
    lesson_rollouts: usize,
    val_exam_rollouts: usize,
    val_lesson_rollouts: usize,
    offer_rerolls: u32,
    val_every: usize,
    workers: usize,
    spsa: SpsaConfig,
    shrink_alpha: f64,
    include_midterm: bool,
    midterm_weight: f64,
    min_se_ratio: f64,
    battle_policy: Option<BattlePolicyMode>,
    no_warm_start: bool,
    no_account_bonus: bool,
    write_in_place: bool,
    out: Option<PathBuf>,
    force_write: bool,
    report_out: Option<PathBuf>,
    model_path: Option<PathBuf>,
    data_dir: Option<PathBuf>,
    rules_dir: Option<PathBuf>,
}

fn print_help() {
    println!(
        "tune_weights — Plan-generic per-loadout SPSA weight auto-tuner\n\
         USAGE:\n\
           tune_weights --loadout <PATH> [OPTIONS]\n\n\
         OPTIONS:\n\
           --loadout <PATH>              Saved loadout JSON (required)\n\
           --mode <race|produce|playout> Optimization mode (default: race)\n\
           --iters <N>                   SPSA iterations (default: 30)\n\
           --train-seeds <N>             Training produce seeds (default: 12)\n\
           --val-seeds <N>               Disjoint held-out CRN produce seeds (default: 24)\n\
           --train-seed0 <N>             First training seed (default: 1000)\n\
           --val-seed0 <N>               First held-out validation seed (default: 10000)\n\
           --deals <N>                   Coupled deals per snapshot / pick decision (default: 4)\n\
           --val-deals <N>               Held-out produce pick deals (default: 4)\n\
           --exam-rollouts <N>           Race rollouts per exam decision (default: 32)\n\
           --lesson-rollouts <N>         Lesson rollouts during training (default: 12)\n\
           --val-exam-rollouts <N>       Held-out produce exam rollouts (default: 64)\n\
           --val-lesson-rollouts <N>     Held-out produce lesson rollouts (default: 16)\n\
           --offer-rerolls <N>           Card-offer rerolls (default: 5)\n\
           --val-every <N>               Track candidate every N iterations (default: 5)\n\
           --workers <N>                 Worker threads (default: 4)\n\
           --c0 <F>                      Initial SPSA log-space perturbation (default: 0.14)\n\
           --a0 <F>                      Initial SPSA log-space step size (default: 0.14)\n\
           --max-log-shift <F>           Max |ln(w/w0)| bound (default: 0.85)\n\
           --max-step <F>                Max per-iter |dtheta_i| clip (default: 0.10)\n\
           --eval-scale <F>              Paired dy normalization scale (default: 2.0)\n\
           --spsa-seed <N>               PRNG seed for Rademacher vectors (default: 51001)\n\
           --shrink-alpha <F>            Geometric log-space shrinkage toward baseline in [0,1] (default: 1.0)\n\
           --include-midterm <bool>      Include W10 midterm snapshots in exam modes (default: true)\n\
           --midterm-weight <F>          Weight on midterm geom_pct vs final (default: 0.25)\n\
           --min-se-ratio <F>            CRN promotion gate threshold mean_delta > r * se (default: 1.0)\n\
           --battle-policy <auto|heuristic|distilled>  Optional battle_policy override\n\
           --no-warm-start               Ignore saved.plan_weights and start from plan baseline\n\
           --no-account-bonus            Disable AccountBonus::live_default()\n\
           --write-in-place              Atomically update --loadout when CRN gate passes\n\
           --out <PATH>                  Atomically write merged loadout JSON to PATH\n\
           --force-write                 Write output JSON even if CRN gate fails (offline experiments)\n\
           --report-out <PATH>           Write full tuning trajectory + CRN gate JSON report\n\
           --model <PATH>                Optional distilled model (.npz)\n\
           --data-dir <PATH>             Master data directory\n\
           --rules-dir <PATH>            Exam rules directory"
    );
}

fn parse_battle_policy(s: &str) -> Result<BattlePolicyMode, String> {
    match s.trim() {
        "auto" => Ok(BattlePolicyMode::Auto),
        "heuristic" => Ok(BattlePolicyMode::Heuristic),
        "distilled" => Ok(BattlePolicyMode::Distilled),
        other => Err(format!(
            "unknown --battle-policy `{other}` (expected auto, heuristic, or distilled)"
        )),
    }
}

fn parse_cli() -> Result<Cli, String> {
    let mut loadout_path: Option<PathBuf> = None;
    let mut mode = TuneMode::Race;
    let mut iters = 30usize;
    let mut train_seeds = 12usize;
    let mut val_seeds = 24usize;
    let mut train_seed0 = 1000u64;
    let mut val_seed0 = 10_000u64;
    let mut deals = 4usize;
    let mut val_deals = 4usize;
    let mut exam_rollouts = 32usize;
    let mut lesson_rollouts = 12usize;
    let mut val_exam_rollouts = 64usize;
    let mut val_lesson_rollouts = 16usize;
    let mut offer_rerolls = 5u32;
    let mut val_every = 5usize;
    let mut workers = 4usize;
    let mut spsa = SpsaConfig::default();
    let mut shrink_alpha = 1.0f64;
    let mut include_midterm = true;
    let mut midterm_weight = 0.25f64;
    let mut min_se_ratio = 1.0f64;
    let mut battle_policy: Option<BattlePolicyMode> = None;
    let mut no_warm_start = false;
    let mut no_account_bonus = false;
    let mut write_in_place = false;
    let mut out: Option<PathBuf> = None;
    let mut force_write = false;
    let mut report_out: Option<PathBuf> = None;
    let mut model_path: Option<PathBuf> = None;
    let mut data_dir: Option<PathBuf> = None;
    let mut rules_dir: Option<PathBuf> = None;

    let args: Vec<String> = env::args().skip(1).collect();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "-h" | "--help" => {
                print_help();
                process::exit(0);
            }
            "--no-warm-start" => no_warm_start = true,
            "--no-account-bonus" => no_account_bonus = true,
            "--write-in-place" => write_in_place = true,
            "--force-write" => force_write = true,
            flag => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| format!("missing value for {flag}"))?;
                match flag {
                    "--loadout" => loadout_path = Some(PathBuf::from(val)),
                    "--mode" => {
                        mode = match val.as_str() {
                            "playout" => TuneMode::Playout,
                            "race" => TuneMode::Race,
                            "produce" => TuneMode::Produce,
                            _ => return Err(format!("unknown --mode `{val}`")),
                        }
                    }
                    "--iters" => iters = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--train-seeds" => {
                        train_seeds = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--val-seeds" => val_seeds = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--train-seed0" => {
                        train_seed0 = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--val-seed0" => val_seed0 = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--deals" => deals = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-deals" => val_deals = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--exam-rollouts" => {
                        exam_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--lesson-rollouts" => {
                        lesson_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--val-exam-rollouts" => {
                        val_exam_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--val-lesson-rollouts" => {
                        val_lesson_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--offer-rerolls" => {
                        offer_rerolls = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--val-every" => val_every = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--workers" => workers = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--c0" => spsa.c0 = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--a0" => spsa.a0 = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--max-log-shift" => {
                        spsa.max_log_shift = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--max-step" => {
                        spsa.max_step = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--eval-scale" => {
                        spsa.eval_scale = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--spsa-seed" => {
                        spsa.spsa_seed = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--shrink-alpha" => {
                        shrink_alpha = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--include-midterm" => {
                        include_midterm = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--midterm-weight" => {
                        midterm_weight = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--min-se-ratio" => {
                        min_se_ratio = val.parse().map_err(|e| format!("{flag}: {e}"))?
                    }
                    "--battle-policy" => battle_policy = Some(parse_battle_policy(val)?),
                    "--out" => out = Some(PathBuf::from(val)),
                    "--report-out" => report_out = Some(PathBuf::from(val)),
                    "--model" => model_path = Some(PathBuf::from(val)),
                    "--data-dir" => data_dir = Some(PathBuf::from(val)),
                    "--rules-dir" => rules_dir = Some(PathBuf::from(val)),
                    other => return Err(format!("unknown argument `{other}`")),
                }
            }
        }
        i += 1;
    }

    let loadout_path =
        loadout_path.ok_or_else(|| "missing required argument --loadout <PATH>".to_string())?;
    if write_in_place && out.is_some() {
        return Err("--write-in-place and --out are mutually exclusive".to_string());
    }
    if !midterm_weight.is_finite() || !(0.0..=1.0).contains(&midterm_weight) {
        return Err(format!("--midterm-weight must be in [0, 1], got {midterm_weight}"));
    }
    if !min_se_ratio.is_finite() || min_se_ratio < 0.0 {
        return Err(format!("--min-se-ratio must be finite and >= 0, got {min_se_ratio}"));
    }
    spsa.iters = iters;

    Ok(Cli {
        loadout_path,
        mode,
        iters,
        train_seeds,
        val_seeds,
        train_seed0,
        val_seed0,
        deals,
        val_deals,
        exam_rollouts,
        lesson_rollouts,
        val_exam_rollouts,
        val_lesson_rollouts,
        offer_rerolls,
        val_every,
        workers: workers.max(1),
        spsa,
        shrink_alpha,
        include_midterm,
        midterm_weight,
        min_se_ratio,
        battle_policy,
        no_warm_start,
        no_account_bonus,
        write_in_place,
        out,
        force_write,
        report_out,
        model_path,
        data_dir,
        rules_dir,
    })
}

fn resolve_master_dir(explicit: Option<&Path>) -> Result<PathBuf, String> {
    if let Some(p) = explicit {
        if p.join("produce_hajime_legend.json").is_file() {
            return Ok(p.to_path_buf());
        }
        if p.join("master/produce_hajime_legend.json").is_file() {
            return Ok(p.join("master"));
        }
        return Err(format!(
            "produce_hajime_legend.json not found in {}",
            p.display()
        ));
    }
    let mut cands = Vec::new();
    if let Ok(gk) = env::var("GK_DATA") {
        cands.push(PathBuf::from(&gk).join("master"));
        cands.push(PathBuf::from(gk));
    }
    cands.push(PathBuf::from("data/master"));
    cands.push(PathBuf::from("/media/gakumas/data/master"));
    cands
        .into_iter()
        .find(|p| p.join("produce_hajime_legend.json").is_file())
        .ok_or_else(|| "could not locate produce_hajime_legend.json".to_string())
}

fn resolve_rules_dir(explicit: Option<&Path>) -> Result<PathBuf, String> {
    if let Some(p) = explicit {
        if p.join("cards.json").is_file() {
            return Ok(p.to_path_buf());
        }
        return Err(format!("cards.json not found in {}", p.display()));
    }
    let cands = [
        PathBuf::from("server/gk/exam/rules"),
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules"),
    ];
    cands
        .into_iter()
        .find(|p| p.join("cards.json").is_file())
        .ok_or_else(|| "could not locate server/gk/exam/rules/cards.json".to_string())
}

struct ExamSnapshot {
    is_midterm: bool,
    pool: Arc<CardPool>,
    deck_ids: Vec<CardId>,
    stage: StageSetup,
    drinks: Vec<Drink>,
    seed_base: u64,
}

fn parse_turn_type(s: &str) -> TurnType {
    match s {
        "vo" | "Vo" => TurnType::Vo,
        "da" | "Da" => TurnType::Da,
        _ => TurnType::Vi,
    }
}

fn harvest_exam_snapshots(
    env: &ProduceSimEnv,
    idol: &str,
    support: &SupportLoadout,
    battle_policy: Option<BattlePolicyMode>,
    model: Option<&DistillModel>,
    include_midterm: bool,
    runs: usize,
    offer_rerolls: u32,
    seed0: u64,
    workers: usize,
) -> Result<Vec<ExamSnapshot>, String> {
    let info = env
        .master
        .idol_plan(idol)
        .ok_or_else(|| format!("unknown idol `{idol}`"))?;
    let mid_events = env
        .master
        .exam_spec("midterm", Some(&info.id), None, None)
        .map(|ex| compile_gimmicks(&ex.gimmicks))
        .unwrap_or_default();
    let final_ex = env
        .master
        .exam_spec("final", Some(&info.id), None, None)
        .ok_or("missing final exam_spec")?;
    let final_events = compile_gimmicks(&final_ex.gimmicks);

    let mut items = Vec::new();
    let sig_ir = env
        .items
        .get(&info.signature_item_upgraded_name)
        .or_else(|| env.items.get(&info.signature_item_name));
    if let Some(it) = sig_ir {
        let effs: Vec<Effect> = it
            .rules
            .iter()
            .filter(|e| !matches!(e, Effect::Unknown { .. }))
            .cloned()
            .collect();
        if !effs.is_empty() {
            items.push(effs);
        }
    }

    let mut cfg = ProduceSimConfig::default();
    cfg.idol = idol.to_string();
    cfg.support = Some(support.clone());
    cfg.deals = 4;
    cfg.offer_rerolls = offer_rerolls;
    cfg.exam_rollouts = Some(64);
    cfg.lesson_rollouts = Some(12);
    cfg.plan_weights = None;
    cfg.battle_policy = battle_policy;
    cfg.record_trace = true;

    let (results, _) = run_batch(env, &cfg, model, runs, seed0, workers)
        .map_err(|e| format!("snapshot harvest failed: {e}"))?;

    let mut snaps = Vec::new();
    for (r_idx, res) in results.iter().enumerate() {
        for ex in &res.exams {
            let is_midterm = match ex.kind.as_str() {
                "final" => false,
                "midterm" if include_midterm => true,
                _ => continue,
            };
            let deck_cards: Vec<Card> = ex
                .deck
                .iter()
                .filter_map(|name| env.cards.get(name).cloned())
                .collect();
            if deck_cards.is_empty() {
                continue;
            }
            let (pool, deck_ids) = CardPool::build(&deck_cards, &env.cards);
            let turn_types: Vec<TurnType> =
                ex.turn_types.iter().map(|t| parse_turn_type(t)).collect();
            let mults: Vec<f64> = turn_types
                .iter()
                .map(|tt| match tt {
                    TurnType::Vo => ex.mults[0],
                    TurnType::Da => ex.mults[1],
                    TurnType::Vi => ex.mults[2],
                })
                .collect();
            let drinks: Vec<Drink> = ex
                .drinks
                .iter()
                .filter_map(|name| env.drinks.get(name).cloned())
                .collect();
            let events = if is_midterm {
                mid_events.clone()
            } else {
                final_events.clone()
            };
            let stage = StageSetup {
                mults,
                turn_types,
                stamina: ex.stamina,
                max_stamina: Some(ex.max_stamina),
                extra_draw: 0,
                events,
                items: items.clone(),
                type_counts: None,
                mult_by_type: ex.mults,
            };
            snaps.push(ExamSnapshot {
                is_midterm,
                pool: Arc::new(pool),
                deck_ids,
                stage,
                drinks,
                seed_base: seed0
                    .wrapping_mul(1009)
                    .wrapping_add((r_idx as u64) * 131 + if is_midterm { 7 } else { 17 }),
            });
        }
    }
    if snaps.is_empty() {
        return Err("no exam snapshots harvested from training seeds".to_string());
    }
    Ok(snaps)
}

fn eval_exam_snapshots(
    snaps: &[ExamSnapshot],
    mode: TuneMode,
    w: PlanWeights,
    deals: usize,
    exam_rollouts: usize,
    workers: usize,
) -> Vec<f64> {
    let tasks: Vec<(usize, usize)> = (0..snaps.len())
        .flat_map(|si| (0..deals).map(move |di| (si, di)))
        .collect();
    let total = tasks.len();
    if total == 0 {
        return Vec::new();
    }
    let eff_w = workers.max(1).min(total);
    let chunk = total.div_ceil(eff_w);
    let mut scores = vec![0.0f64; total];
    std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(eff_w);
        for (ci, ch) in tasks.chunks(chunk).enumerate() {
            let offset = ci * chunk;
            handles.push(scope.spawn(move || {
                let mut local = Vec::with_capacity(ch.len());
                for &(si, di) in ch {
                    let snap = &snaps[si];
                    let seed = snap.seed_base.wrapping_add(di as u64 * 9973);
                    let (mut s, mut brng) = build_keyed_state(
                        Arc::clone(&snap.pool),
                        &snap.deck_ids,
                        &snap.stage,
                        seed,
                        true,
                    );
                    s.drinks = snap
                        .drinks
                        .iter()
                        .cloned()
                        .map(|d| Some(Arc::new(d)))
                        .collect();
                    match mode {
                        TuneMode::Playout => {
                            let eff_w = weights_for_with_base(&s, w);
                            let policy = RolloutPolicy::Heuristic {
                                weights: eff_w,
                                eps: 0.0,
                                depth: 1,
                            };
                            playout_with_policy(&mut s, &mut brng, policy, None, None);
                        }
                        TuneMode::Race => {
                            let mut hide_rng = Rng::seed_from_u64(seed ^ 0x6869_6465_5f73_6565);
                            let mut eval_rng = Rng::seed_from_u64(seed ^ 0x7365_6172_6368_5f30);
                            let mut view = s.clone();
                            while !s.done {
                                let acts = legal_actions(&s);
                                if acts.is_empty() {
                                    break;
                                }
                                let chosen = if acts.len() == 1 {
                                    s.forced.clear();
                                    acts[0]
                                } else {
                                    view.clone_from_state(&s);
                                    shuffle_pile(&mut view, &mut hide_rng);
                                    let mut scfg = SearchConfig::default();
                                    scfg.budget_s = 60.0;
                                    scfg.max_rollouts = Some(exam_rollouts);
                                    scfg.workers = 1;
                                    scfg.seed = eval_rng.next_u64();
                                    scfg.weights = Some(w);
                                    let res = evaluate(&view, &scfg, None);
                                    let best = res.best_action;
                                    s.forced = res
                                        .best_choices(best)
                                        .iter()
                                        .map(|k| match k {
                                            OptionKey::None => ForcedChoice::None,
                                            OptionKey::Card { .. } => {
                                                ForcedChoice::Exact(k.clone())
                                            }
                                        })
                                        .collect();
                                    best
                                };
                                step(&mut s, chosen, &mut brng);
                                s.forced.clear();
                            }
                        }
                        TuneMode::Produce => unreachable!(),
                    }
                    local.push(s.score as f64);
                }
                (offset, local)
            }));
        }
        for h in handles {
            let (offset, local) = h.join().unwrap();
            for (k, val) in local.into_iter().enumerate() {
                scores[offset + k] = val;
            }
        }
    });
    scores
}

fn snapshot_objective(
    snaps: &[ExamSnapshot],
    deals: usize,
    midterm_weight: f64,
    cand: &[f64],
    base: &[f64],
) -> (f64, f64, f64) {
    let mut mid_c = Vec::new();
    let mut mid_b = Vec::new();
    let mut fin_c = Vec::new();
    let mut fin_b = Vec::new();
    for (si, snap) in snaps.iter().enumerate() {
        let start = si * deals;
        let end = (start + deals).min(cand.len()).min(base.len());
        if snap.is_midterm {
            mid_c.extend_from_slice(&cand[start..end]);
            mid_b.extend_from_slice(&base[start..end]);
        } else {
            fin_c.extend_from_slice(&cand[start..end]);
            fin_b.extend_from_slice(&base[start..end]);
        }
    }
    let mid_g = geom_pct_gain(&mid_c, &mid_b);
    let fin_g = geom_pct_gain(&fin_c, &fin_b);
    let comb = if !mid_c.is_empty() && !fin_c.is_empty() {
        midterm_weight * mid_g + (1.0 - midterm_weight) * fin_g
    } else if !fin_c.is_empty() {
        fin_g
    } else {
        mid_g
    };
    (comb, mid_g, fin_g)
}

struct ProduceEvalSummary {
    mean_eval: f64,
    mean_final_pt: f64,
    mid_pass_rate: f64,
    final_pass_rate: f64,
    ss_plus_rate: f64,
    sss_rate: f64,
    per_run_eval: Vec<f64>,
}

#[allow(clippy::too_many_arguments)]
fn eval_produce_batch(
    env: &ProduceSimEnv,
    idol: &str,
    support: &SupportLoadout,
    plan_weights: Option<PlanWeights>,
    battle_policy: Option<BattlePolicyMode>,
    model: Option<&DistillModel>,
    runs: usize,
    deals: usize,
    exam_rollouts: usize,
    lesson_rollouts: usize,
    offer_rerolls: u32,
    seed0: u64,
    workers: usize,
) -> Result<ProduceEvalSummary, String> {
    let mut cfg = ProduceSimConfig::default();
    cfg.idol = idol.to_string();
    cfg.support = Some(support.clone());
    cfg.deals = deals;
    cfg.offer_rerolls = offer_rerolls;
    cfg.exam_rollouts = Some(exam_rollouts);
    cfg.lesson_rollouts = if lesson_rollouts == 0 {
        None
    } else {
        Some(lesson_rollouts)
    };
    cfg.plan_weights = plan_weights;
    cfg.battle_policy = battle_policy;

    let (res, _sum): (Vec<ProduceRunResult>, _) = run_batch(env, &cfg, model, runs, seed0, workers)
        .map_err(|e| format!("run_batch failed: {e}"))?;
    let n = res.len().max(1) as f64;
    let per_run_eval: Vec<f64> = res.iter().map(|r| r.eval_score as f64).collect();
    let mean_eval = per_run_eval.iter().sum::<f64>() / n;
    let mean_final_pt = res.iter().map(|r| r.final_score as f64).sum::<f64>() / n;
    Ok(ProduceEvalSummary {
        mean_eval,
        mean_final_pt,
        mid_pass_rate: res.iter().filter(|r| r.midterm_rank <= 3).count() as f64 / n,
        final_pass_rate: res.iter().filter(|r| r.final_rank <= 3).count() as f64 / n,
        ss_plus_rate: res.iter().filter(|r| r.eval_score >= 18_000).count() as f64 / n,
        sss_rate: res.iter().filter(|r| r.eval_score >= 20_000).count() as f64 / n,
        per_run_eval,
    })
}

fn print_weight_diff(plan: &str, base: &PlanWeights, tuned: &PlanWeights) {
    let Ok(params) = plan_params(plan) else {
        return;
    };
    println!("\n=== Tuned {plan} PlanWeights Diff ===");
    println!("{:<20} {:>10} {:>10} {:>9}", "Field", "Base", "Tuned", "Ratio");
    for p in params {
        let b = (p.get)(base);
        let t = (p.get)(tuned);
        let ratio = if b.abs() > 1e-9 { t / b } else { 1.0 };
        println!("{:<20} {:>10.4} {:>10.4} {:>8.3}x", p.name, b, t, ratio);
    }
}

fn write_atomic(dest: &Path, contents: &str) -> Result<(), String> {
    let parent = dest.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)
        .map_err(|e| format!("failed to create parent dir {}: {e}", parent.display()))?;
    let fname = dest
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("loadout.json");
    let tmp = parent.join(format!(".{fname}.tmp.{}", process::id()));
    if let Err(e) = fs::write(&tmp, contents) {
        let _ = fs::remove_file(&tmp);
        return Err(format!("failed to write temp file {}: {e}", tmp.display()));
    }
    if let Err(e) = fs::rename(&tmp, dest) {
        let _ = fs::remove_file(&tmp);
        return Err(format!(
            "failed to atomically rename {} -> {}: {e}",
            tmp.display(),
            dest.display()
        ));
    }
    Ok(())
}

#[derive(Serialize)]
struct IterLog {
    iter: usize,
    c_k: f64,
    a_k: f64,
    y_plus: f64,
    y_minus: f64,
    dy: f64,
    elapsed_s: f64,
}

#[derive(Serialize)]
struct TuneReport {
    loadout: String,
    idol: String,
    plan: String,
    mode: String,
    iters: usize,
    train_seed0: u64,
    train_seeds: usize,
    val_seed0: u64,
    val_seeds: usize,
    shrink_alpha: f64,
    best_iter: usize,
    best_kind: String,
    base_weights: PlanWeights,
    tuned_weights: PlanWeights,
    crn_gate: CrnGateResult,
    wrote_output: bool,
    trajectory: Vec<IterLog>,
}

fn run() -> Result<(), String> {
    let cli = parse_cli()?;
    validate_disjoint_seed_ranges(cli.train_seed0, cli.train_seeds, cli.val_seed0, cli.val_seeds)
        .map_err(|e| e.to_string())?;

    let master_dir = resolve_master_dir(cli.data_dir.as_deref())?;
    let rules_dir = resolve_rules_dir(cli.rules_dir.as_deref())?;
    let env = ProduceSimEnv::load(&master_dir, &rules_dir)
        .map_err(|e| format!("failed to load ProduceSimEnv: {e}"))?;
    let model = match cli.model_path.as_deref() {
        Some(p) => Some(
            DistillModel::load(p)
                .map_err(|e| format!("failed to load distilled model {}: {e}", p.display()))?,
        ),
        None => None,
    };

    let raw_json = fs::read_to_string(&cli.loadout_path).map_err(|e| {
        format!(
            "failed to read loadout {}: {e}",
            cli.loadout_path.display()
        )
    })?;
    let raw_val: serde_json::Value = serde_json::from_str(&raw_json).map_err(|e| {
        format!(
            "invalid JSON in {}: {e}",
            cli.loadout_path.display()
        )
    })?;
    let idol = raw_val
        .get("idol")
        .and_then(|s| s.as_str())
        .map(|s| s.to_string())
        .ok_or_else(|| {
            format!(
                "loadout {} missing string field `idol`",
                cli.loadout_path.display()
            )
        })?;
    let info = env
        .master
        .idol_plan(&idol)
        .ok_or_else(|| format!("unknown idol `{idol}` in {}", cli.loadout_path.display()))?;
    let plan = info.plan.as_str();
    let base_w = baseline_weights(plan).map_err(|e| e.to_string())?;

    let cats = env
        .catalogs
        .as_ref()
        .ok_or("supports.json / memories.json missing in master dir")?;
    let account = if cli.no_account_bonus {
        AccountBonus::none()
    } else {
        AccountBonus::live_default()
    };
    let (support, saved) = load_saved_loadout_json_file(&raw_json, cats, plan, None, account)
        .map_err(|e| format!("failed to build loadout {}: {e}", cli.loadout_path.display()))?;

    if let Some(ref sp) = saved.plan {
        if !sp.trim().is_empty() && sp.trim() != plan {
            return Err(format!(
                "loadout plan mismatch: file says `{sp}`, masterdata idol `{idol}` is `{plan}`"
            ));
        }
    }

    let effective_policy = cli.battle_policy.or(saved.battle_policy);
    let init_w = if cli.no_warm_start {
        None
    } else {
        saved.plan_weights
    };
    let mut opt =
        SpsaOptimizer::new(plan, init_w, cli.spsa.clone()).map_err(|e| e.to_string())?;

    let t_start = Instant::now();
    println!(
        "=== Per-Loadout SPSA Weight Auto-Tuner (mode={}) ===\n\
         loadout={} idol={} plan={} dims={} warm_start={} iters={} train={}..{} val={}..{} shrink_alpha={:.2} workers={}",
        cli.mode.as_str(),
        cli.loadout_path.display(),
        idol,
        opt.plan(),
        opt.dims(),
        init_w.is_some(),
        cli.iters,
        cli.train_seed0,
        cli.train_seed0 + cli.train_seeds as u64,
        cli.val_seed0,
        cli.val_seed0 + cli.val_seeds as u64,
        cli.shrink_alpha,
        cli.workers
    );

    let mut trajectory = Vec::with_capacity(cli.iters);
    let mut best_weights = init_w.unwrap_or(base_w);
    let mut best_iter = 0usize;
    let mut best_kind = if init_w.is_some() { "warm" } else { "base" }.to_string();

    match cli.mode {
        TuneMode::Playout | TuneMode::Race => {
            let cap_t0 = Instant::now();
            let snaps = harvest_exam_snapshots(
                &env,
                &idol,
                &support,
                effective_policy,
                model.as_ref(),
                cli.include_midterm,
                cli.train_seeds,
                cli.offer_rerolls,
                cli.train_seed0,
                cli.workers,
            )?;
            println!(
                "Harvested {} exam snapshots from {} produce seeds in {:.1}s",
                snaps.len(),
                cli.train_seeds,
                cap_t0.elapsed().as_secs_f64()
            );
            let base_scores = eval_exam_snapshots(
                &snaps,
                cli.mode,
                base_w,
                cli.deals,
                cli.exam_rollouts,
                cli.workers,
            );
            let mut best_obj = if let Some(iw) = init_w {
                let s = eval_exam_snapshots(
                    &snaps,
                    cli.mode,
                    iw,
                    cli.deals,
                    cli.exam_rollouts,
                    cli.workers,
                );
                let (comb, _, _) =
                    snapshot_objective(&snaps, cli.deals, cli.midterm_weight, &s, &base_scores);
                comb
            } else {
                0.0
            };

            for k in 0..cli.iters {
                let iter_t0 = Instant::now();
                let step_k = opt.next_perturbation();
                let s_plus = eval_exam_snapshots(
                    &snaps,
                    cli.mode,
                    step_k.w_plus,
                    cli.deals,
                    cli.exam_rollouts,
                    cli.workers,
                );
                let s_minus = eval_exam_snapshots(
                    &snaps,
                    cli.mode,
                    step_k.w_minus,
                    cli.deals,
                    cli.exam_rollouts,
                    cli.workers,
                );
                let (y_plus, _, _) =
                    snapshot_objective(&snaps, cli.deals, cli.midterm_weight, &s_plus, &base_scores);
                let (y_minus, _, _) = snapshot_objective(
                    &snaps,
                    cli.deals,
                    cli.midterm_weight,
                    &s_minus,
                    &base_scores,
                );
                let dy = opt.apply_update(&step_k, y_plus, y_minus);
                let iter_s = iter_t0.elapsed().as_secs_f64();
                println!(
                    "[iter {:>2}/{}] c={:.3} a={:.3} g+={:+.2}% g-={:+.2}% dy={:+.2}% ({:.2}s)",
                    step_k.iter, cli.iters, step_k.c_k, step_k.a_k, y_plus, y_minus, dy, iter_s
                );
                trajectory.push(IterLog {
                    iter: step_k.iter,
                    c_k: step_k.c_k,
                    a_k: step_k.a_k,
                    y_plus,
                    y_minus,
                    dy,
                    elapsed_s: iter_s,
                });

                let should_check =
                    (cli.val_every > 0 && (k + 1) % cli.val_every == 0) || (k + 1 == cli.iters);
                if should_check {
                    let mut cands = vec![("curr", opt.current_weights())];
                    if let Some(pw) = opt.polyak_weights() {
                        cands.push(("polyak", pw));
                    }
                    for (kind, cw) in cands {
                        let s = eval_exam_snapshots(
                            &snaps,
                            cli.mode,
                            cw,
                            cli.deals,
                            cli.exam_rollouts,
                            cli.workers,
                        );
                        let (comb, mid_g, fin_g) = snapshot_objective(
                            &snaps,
                            cli.deals,
                            cli.midterm_weight,
                            &s,
                            &base_scores,
                        );
                        let marker = if comb > best_obj {
                            best_obj = comb;
                            best_weights = cw;
                            best_iter = k + 1;
                            best_kind = kind.to_string();
                            " *NEW BEST*"
                        } else {
                            ""
                        };
                        println!(
                            "  [check iter={:>2} {:<6}] comb={:+.2}% (fin={:+.2}% mid={:+.2}%){marker}",
                            k + 1,
                            kind,
                            comb,
                            fin_g,
                            mid_g
                        );
                    }
                }
            }
        }
        TuneMode::Produce => {
            let base_train = eval_produce_batch(
                &env,
                &idol,
                &support,
                None,
                effective_policy,
                model.as_ref(),
                cli.train_seeds,
                cli.deals,
                cli.exam_rollouts,
                cli.lesson_rollouts,
                cli.offer_rerolls,
                cli.train_seed0,
                cli.workers,
            )?;
            let mut best_train_eval = base_train.mean_eval;
            println!(
                "[train iter=0 base] mean_eval={:.1} fin_pt={:.0} mid={:.0}% fin={:.0}%",
                base_train.mean_eval,
                base_train.mean_final_pt,
                base_train.mid_pass_rate * 100.0,
                base_train.final_pass_rate * 100.0
            );

            for k in 0..cli.iters {
                let iter_t0 = Instant::now();
                let step_k = opt.next_perturbation();
                let m_plus = eval_produce_batch(
                    &env,
                    &idol,
                    &support,
                    Some(step_k.w_plus),
                    effective_policy,
                    model.as_ref(),
                    cli.train_seeds,
                    cli.deals,
                    cli.exam_rollouts,
                    cli.lesson_rollouts,
                    cli.offer_rerolls,
                    cli.train_seed0,
                    cli.workers,
                )?;
                let m_minus = eval_produce_batch(
                    &env,
                    &idol,
                    &support,
                    Some(step_k.w_minus),
                    effective_policy,
                    model.as_ref(),
                    cli.train_seeds,
                    cli.deals,
                    cli.exam_rollouts,
                    cli.lesson_rollouts,
                    cli.offer_rerolls,
                    cli.train_seed0,
                    cli.workers,
                )?;
                let dy = opt.apply_update(&step_k, m_plus.mean_eval, m_minus.mean_eval);
                let iter_s = iter_t0.elapsed().as_secs_f64();
                println!(
                    "[iter {:>2}/{}] c={:.3} a={:.3} eval+={:.1} eval-={:.1} dy={:+.1} ({:.1}s)",
                    step_k.iter,
                    cli.iters,
                    step_k.c_k,
                    step_k.a_k,
                    m_plus.mean_eval,
                    m_minus.mean_eval,
                    dy,
                    iter_s
                );
                trajectory.push(IterLog {
                    iter: step_k.iter,
                    c_k: step_k.c_k,
                    a_k: step_k.a_k,
                    y_plus: m_plus.mean_eval,
                    y_minus: m_minus.mean_eval,
                    dy,
                    elapsed_s: iter_s,
                });

                let should_check =
                    (cli.val_every > 0 && (k + 1) % cli.val_every == 0) || (k + 1 == cli.iters);
                if should_check {
                    let mut cands = vec![("curr", opt.current_weights())];
                    if let Some(pw) = opt.polyak_weights() {
                        cands.push(("polyak", pw));
                    }
                    for (kind, cw) in cands {
                        let m = eval_produce_batch(
                            &env,
                            &idol,
                            &support,
                            Some(cw),
                            effective_policy,
                            model.as_ref(),
                            cli.train_seeds,
                            cli.deals,
                            cli.exam_rollouts,
                            cli.lesson_rollouts,
                            cli.offer_rerolls,
                            cli.train_seed0,
                            cli.workers,
                        )?;
                        let marker = if m.mean_eval > best_train_eval {
                            best_train_eval = m.mean_eval;
                            best_weights = cw;
                            best_iter = k + 1;
                            best_kind = kind.to_string();
                            " *NEW BEST*"
                        } else {
                            ""
                        };
                        println!(
                            "  [check iter={:>2} {:<6}] mean_eval={:.1} ({:+.1}){marker}",
                            k + 1,
                            kind,
                            m.mean_eval,
                            m.mean_eval - base_train.mean_eval
                        );
                    }
                }
            }
        }
    }

    let final_weights = shrink_log_space(plan, &base_w, &best_weights, cli.shrink_alpha)
        .map_err(|e| e.to_string())?;
    print_weight_diff(plan, &base_w, &final_weights);

    // Strict held-out CRN promotion gate on disjoint full-produce seeds.
    println!(
        "\n=== Held-Out CRN Promotion Gate (n={} seeds={}..{}, deals={}, exam_r={}, min_se_ratio={:.2}) ===",
        cli.val_seeds,
        cli.val_seed0,
        cli.val_seed0 + cli.val_seeds as u64,
        cli.val_deals,
        cli.val_exam_rollouts,
        cli.min_se_ratio
    );
    let base_val = eval_produce_batch(
        &env,
        &idol,
        &support,
        None,
        effective_policy,
        model.as_ref(),
        cli.val_seeds,
        cli.val_deals,
        cli.val_exam_rollouts,
        cli.val_lesson_rollouts,
        cli.offer_rerolls,
        cli.val_seed0,
        cli.workers,
    )?;
    let cand_val = eval_produce_batch(
        &env,
        &idol,
        &support,
        Some(final_weights),
        effective_policy,
        model.as_ref(),
        cli.val_seeds,
        cli.val_deals,
        cli.val_exam_rollouts,
        cli.val_lesson_rollouts,
        cli.offer_rerolls,
        cli.val_seed0,
        cli.workers,
    )?;
    let gate = evaluate_crn_gate(
        &cand_val.per_run_eval,
        &base_val.per_run_eval,
        CrnGateConfig {
            min_se_ratio: cli.min_se_ratio,
        },
    );
    println!(
        "  Base: mean_eval={:.1} fin_pt={:.0} mid={:.1}% fin={:.1}% SS+={:.1}% SSS={:.1}%\n\
         \x20 Cand: mean_eval={:.1} ({:+.1} +/- {:.1} SE, t={:+.2}, {}W-{}L-{}T) fin_pt={:.0} mid={:.1}% fin={:.1}% SS+={:.1}% SSS={:.1}%\n\
         \x20 Gate: {} (total_time={:.1}s)",
        base_val.mean_eval,
        base_val.mean_final_pt,
        base_val.mid_pass_rate * 100.0,
        base_val.final_pass_rate * 100.0,
        base_val.ss_plus_rate * 100.0,
        base_val.sss_rate * 100.0,
        cand_val.mean_eval,
        gate.mean_delta,
        gate.se,
        gate.t_stat,
        gate.wins,
        gate.losses,
        gate.ties,
        cand_val.mean_final_pt,
        cand_val.mid_pass_rate * 100.0,
        cand_val.final_pass_rate * 100.0,
        cand_val.ss_plus_rate * 100.0,
        cand_val.sss_rate * 100.0,
        if gate.passed { "PASS" } else { "REJECTED" },
        t_start.elapsed().as_secs_f64()
    );

    let target_path = if cli.write_in_place {
        Some(cli.loadout_path.clone())
    } else {
        cli.out.clone()
    };
    let mut wrote_output = false;
    if let Some(ref dest) = target_path {
        if gate.passed || cli.force_write {
            let merged = merge_loadout_json(&raw_json, &final_weights, cli.battle_policy)
                .map_err(|e| e.to_string())?;
            write_atomic(dest, &merged)?;
            wrote_output = true;
            println!(
                "Wrote merged loadout JSON to {}{}",
                dest.display(),
                if !gate.passed { " (--force-write)" } else { "" }
            );
        } else {
            println!(
                "Did NOT write {} (held-out CRN gate rejected: delta={:+.1}, se={:.1}, threshold={:.2}*SE; pass --force-write for offline experiments)",
                dest.display(),
                gate.mean_delta,
                gate.se,
                gate.min_se_ratio
            );
        }
    }

    if let Some(ref report_path) = cli.report_out {
        let report = TuneReport {
            loadout: cli.loadout_path.display().to_string(),
            idol,
            plan: opt.plan().to_string(),
            mode: cli.mode.as_str().to_string(),
            iters: cli.iters,
            train_seed0: cli.train_seed0,
            train_seeds: cli.train_seeds,
            val_seed0: cli.val_seed0,
            val_seeds: cli.val_seeds,
            shrink_alpha: cli.shrink_alpha,
            best_iter,
            best_kind,
            base_weights: base_w,
            tuned_weights: final_weights,
            crn_gate: gate,
            wrote_output,
            trajectory,
        };
        let mut json = serde_json::to_string_pretty(&report)
            .map_err(|e| format!("failed to serialize report: {e}"))?;
        json.push('\n');
        write_atomic(report_path, &json)?;
        println!("Wrote tuning report to {}", report_path.display());
    }

    Ok(())
}

fn main() {
    if let Err(e) = run() {
        eprintln!("error: {e}");
        process::exit(1);
    }
}
