//! Offline Rust SPSA auto-tuner for Logic `PlanWeights` (`crates/gk-exam/src/search.rs`).
//!
//! Zero hardcoded card or idol names: loadouts are passed via CLI (`--loadout-a` / `--loadout-b`
//! or repeatable `--loadout`), and idol names are read from each loadout JSON.
//!
//! Optimizes Logic's continuous `PlanWeights` scalars in log-space using CRN-paired rollouts
//! with a balanced joint objective across all supplied archetypes (e.g., 50/50 好印象 + やる気)
//! across three modes:
//!   - `--mode playout`: fast coupled `playout_with_policy` on captured Midterm+Final snapshots
//!   - `--mode race`:    search-aligned `evaluate` (`race r=32`) on captured snapshots
//!   - `--mode produce`: full 18-week `produce_sim` CRN batches optimizing balanced Mean Eval
//!
//! Includes disjoint held-out validation seeds, Polyak-Ruppert averaging, warm-starting
//! (`--init-json`), log-space geometric shrinkage (`--shrink-alpha`), and standalone candidate
//! evaluation (`--eval-only`).

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;
use std::sync::Arc;
use std::time::Instant;

use gk_exam::{
    CardId, CardPool, ExamRng, ForcedChoice, OptionKey, PlanWeights, Rng, RolloutPolicy,
    SearchConfig, StageSetup, build_keyed_state, evaluate, legal_actions, playout_with_policy,
    set_logic_weights_override, shuffle_pile, step, weights_for,
};
use gk_produce::loadout::{AccountBonus, load_saved_loadout};
use gk_produce::sim::{
    ProduceRunResult, ProduceSimConfig, ProduceSimEnv, SupportLoadout, compile_gimmicks, run_batch,
};
use gk_rules::{Card, Drink, Effect, TurnType};
use serde::Serialize;

struct LogicParam {
    name: &'static str,
    group: u8, // 0 = core (13), 1 = aux (3)
    get: fn(&PlanWeights) -> f64,
    set: fn(&mut PlanWeights, f64),
}

const LOGIC_PARAMS: &[LogicParam] = &[
    LogicParam { name: "imp", group: 0, get: |w| w.imp, set: |w, v| w.imp = v },
    LogicParam { name: "imp_finisher", group: 0, get: |w| w.imp_finisher, set: |w, v| w.imp_finisher = v },
    LogicParam { name: "imp_rate", group: 0, get: |w| w.imp_rate, set: |w, v| w.imp_rate = v },
    LogicParam { name: "motivation", group: 0, get: |w| w.motivation, set: |w, v| w.motivation = v },
    LogicParam { name: "mot_genki", group: 0, get: |w| w.mot_genki, set: |w, v| w.mot_genki = v },
    LogicParam { name: "genki", group: 0, get: |w| w.genki, set: |w, v| w.genki = v },
    LogicParam { name: "finisher", group: 0, get: |w| w.finisher, set: |w, v| w.finisher = v },
    LogicParam { name: "stamina", group: 0, get: |w| w.stamina, set: |w, v| w.stamina = v },
    LogicParam { name: "play", group: 0, get: |w| w.play, set: |w, v| w.play = v },
    LogicParam { name: "turn_val", group: 0, get: |w| w.turn_val, set: |w, v| w.turn_val = v },
    LogicParam { name: "buff", group: 0, get: |w| w.buff, set: |w, v| w.buff = v },
    LogicParam { name: "trig", group: 0, get: |w| w.trig, set: |w, v| w.trig = v },
    LogicParam { name: "delayed", group: 0, get: |w| w.delayed, set: |w, v| w.delayed = v },
    LogicParam { name: "debuff", group: 1, get: |w| w.debuff, set: |w, v| w.debuff = v },
    LogicParam { name: "trouble", group: 1, get: |w| w.trouble, set: |w, v| w.trouble = v },
    LogicParam { name: "no_genki", group: 1, get: |w| w.no_genki, set: |w, v| w.no_genki = v },
];

struct OverrideGuard;
impl Drop for OverrideGuard {
    fn drop(&mut self) {
        set_logic_weights_override(None);
    }
}

struct SplitMix64(u64);
impl SplitMix64 {
    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        z ^ (z >> 31)
    }
    fn rademacher(&mut self) -> f64 {
        if (self.next_u64() & 1) == 0 { -1.0 } else { 1.0 }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Subset {
    All,
    Core,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Playout,
    Race,
    Produce,
}

impl Mode {
    fn as_str(self) -> &'static str {
        match self {
            Mode::Playout => "playout",
            Mode::Race => "race",
            Mode::Produce => "produce",
        }
    }
}

struct ArmSpec {
    label: String,
    idol: String,
    support: Option<SupportLoadout>,
}

struct Cli {
    mode: Mode,
    loadout_paths: Vec<PathBuf>,
    idols: Vec<String>,
    include_midterm: bool,
    midterm_weight: f64,
    iters: usize,
    runs: usize,
    deals: usize,
    exam_rollouts: usize,
    lesson_rollouts: usize,
    offer_rerolls: u32,
    train_seed: u64,
    batches: usize,
    val_runs: usize,
    val_deals: usize,
    val_exam_rollouts: usize,
    val_lesson_rollouts: usize,
    val_seed: u64,
    val_every: usize,
    workers: usize,
    c0: f64,
    a0: f64,
    max_log_shift: f64,
    max_step: f64,
    eval_scale: f64,
    spsa_seed: u64,
    subset: Subset,
    init_json: Option<PathBuf>,
    eval_only: Option<PathBuf>,
    shrink_alphas: Vec<f64>,
    out: Option<PathBuf>,
    data_dir: Option<PathBuf>,
    rules_dir: Option<PathBuf>,
}

fn parse_cli() -> Result<Cli, String> {
    let mut cli = Cli {
        mode: Mode::Race,
        loadout_paths: Vec::new(),
        idols: Vec::new(),
        include_midterm: true,
        midterm_weight: 0.25,
        iters: 40,
        runs: 12,
        deals: 4,
        exam_rollouts: 32,
        lesson_rollouts: 12,
        offer_rerolls: 5,
        train_seed: 1000,
        batches: 1,
        val_runs: 12,
        val_deals: 4,
        val_exam_rollouts: 64,
        val_lesson_rollouts: 16,
        val_seed: 2000,
        val_every: 5,
        workers: 4,
        c0: 0.14,
        a0: 0.14,
        max_log_shift: 0.85,
        max_step: 0.10,
        eval_scale: 2.0,
        spsa_seed: 57001,
        subset: Subset::All,
        init_json: None,
        eval_only: None,
        shrink_alphas: vec![1.0],
        out: None,
        data_dir: None,
        rules_dir: None,
    };

    let mut loadout_a: Option<PathBuf> = None;
    let mut loadout_b: Option<PathBuf> = None;

    let args: Vec<String> = env::args().skip(1).collect();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "-h" | "--help" => {
                println!(
                    "tune_logic_weights — Offline Rust SPSA auto-tuner for Logic PlanWeights\n\
                     OPTIONS:\n\
                       --mode <playout|race|produce> Optimization mode (default: race)\n\
                       --loadout-a <PATH>        First saved Logic loadout JSON\n\
                       --loadout-b <PATH>        Second saved Logic loadout JSON\n\
                       --loadout <PATH>          Add a saved loadout JSON (repeatable)\n\
                       --idol <NAME[,NAME...]>   Bare idol name(s) when --loadout is omitted\n\
                       --include-midterm <bool>  Include Midterm+Final snapshots in exam modes (default: true)\n\
                       --midterm-weight <F>      Weight on Midterm geom_pct vs Final (default: 0.25)\n\
                       --iters <N>               SPSA iterations (default: 40)\n\
                       --runs <N>                Produce runs per loadout to capture snapshots or eval (default: 12)\n\
                       --deals <N>               Coupled deals per snapshot or pick deals (default: 4)\n\
                       --exam-rollouts <N>       Race rollouts per decision (default: 32)\n\
                       --lesson-rollouts <N>     Lesson rollouts (produce mode, default: 12)\n\
                       --offer-rerolls <N>       Card-offer rerolls (default: 5)\n\
                       --train-seed <N>          Training seed start (default: 1000)\n\
                       --batches <N>             Rotating seed batches in produce mode (default: 1)\n\
                       --val-runs <N>            Held-out validation runs per loadout (default: 12)\n\
                       --val-deals <N>           Held-out deals per snapshot / pick deals (default: 4)\n\
                       --val-exam-rollouts <N>   Held-out race rollouts (default: 64)\n\
                       --val-lesson-rollouts <N> Held-out lesson rollouts (default: 16)\n\
                       --val-seed <N>            Held-out seed start (default: 2000)\n\
                       --val-every <N>           Validate every N iterations (default: 5)\n\
                       --workers <N>             Worker threads (default: 4)\n\
                       --c0 <F>                  Initial SPSA perturbation in log-space (default: 0.14)\n\
                       --a0 <F>                  Initial SPSA step size in log-space (default: 0.14)\n\
                       --max-log-shift <F>       Max |ln(w/w0)| bound (default: 0.85)\n\
                       --max-step <F>            Max per-iter |dtheta_i| clip (default: 0.10)\n\
                       --eval-scale <F>          Normalization scale for paired dy (default: 2.0)\n\
                       --spsa-seed <N>           PRNG seed for Rademacher vectors (default: 57001)\n\
                       --subset <all|core>       Parameter subset (default: all)\n\
                       --init-json <PATH>        Warm-start PlanWeights JSON (or TuneReport JSON)\n\
                       --eval-only <PATH>        Evaluate candidate PlanWeights JSON vs baseline\n\
                       --shrink-alpha <F>        Log-space interpolation alpha toward tuned weights (default: 1.0)\n\
                       --out <PATH>              Save best PlanWeights + trajectory JSON\n\
                       --data-dir <PATH>         Master data directory\n\
                       --rules-dir <PATH>        Exam rules directory"
                );
                process::exit(0);
            }
            flag => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| format!("missing value for {flag}"))?;
                match flag {
                    "--mode" => {
                        cli.mode = match val.as_str() {
                            "playout" => Mode::Playout,
                            "race" => Mode::Race,
                            "produce" => Mode::Produce,
                            _ => return Err(format!("unknown --mode `{val}`")),
                        }
                    }
                    "--loadout-a" => loadout_a = Some(PathBuf::from(val)),
                    "--loadout-b" => loadout_b = Some(PathBuf::from(val)),
                    "--loadout" => cli.loadout_paths.push(PathBuf::from(val)),
                    "--idol" | "--idols" => {
                        cli.idols.extend(
                            val.split(',')
                                .map(|s| s.trim().to_string())
                                .filter(|s| !s.is_empty()),
                        );
                    }
                    "--include-midterm" => {
                        cli.include_midterm = val.parse().map_err(|e| format!("{flag}: {e}"))?;
                    }
                    "--midterm-weight" => {
                        cli.midterm_weight = val.parse().map_err(|e| format!("{flag}: {e}"))?;
                    }
                    "--iters" => cli.iters = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--runs" => cli.runs = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--deals" => cli.deals = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--exam-rollouts" => cli.exam_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--lesson-rollouts" => cli.lesson_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--offer-rerolls" => cli.offer_rerolls = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--train-seed" => cli.train_seed = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--batches" => cli.batches = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-runs" => cli.val_runs = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-deals" => cli.val_deals = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-exam-rollouts" => cli.val_exam_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-lesson-rollouts" => cli.val_lesson_rollouts = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-seed" => cli.val_seed = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--val-every" => cli.val_every = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--workers" => cli.workers = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--c0" => cli.c0 = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--a0" => cli.a0 = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--max-log-shift" => cli.max_log_shift = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--max-step" => cli.max_step = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--eval-scale" => cli.eval_scale = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--spsa-seed" => cli.spsa_seed = val.parse().map_err(|e| format!("{flag}: {e}"))?,
                    "--subset" => {
                        cli.subset = match val.as_str() {
                            "all" => Subset::All,
                            "core" => Subset::Core,
                            _ => return Err(format!("unknown --subset `{val}`")),
                        }
                    }
                    "--init-json" => cli.init_json = Some(PathBuf::from(val)),
                    "--eval-only" => cli.eval_only = Some(PathBuf::from(val)),
                    "--shrink-alpha" => {
                        cli.shrink_alphas = val
                            .split(',')
                            .map(|s| s.trim().parse::<f64>())
                            .collect::<Result<Vec<_>, _>>()
                            .map_err(|e| format!("{flag}: {e}"))?;
                    }
                    "--out" => cli.out = Some(PathBuf::from(val)),
                    "--data-dir" => cli.data_dir = Some(PathBuf::from(val)),
                    "--rules-dir" => cli.rules_dir = Some(PathBuf::from(val)),
                    other => return Err(format!("unknown argument `{other}`")),
                }
            }
        }
        i += 1;
    }
    if let Some(p) = loadout_a {
        cli.loadout_paths.insert(0, p);
    }
    if let Some(p) = loadout_b {
        if cli.loadout_paths.is_empty() {
            cli.loadout_paths.push(p);
        } else {
            cli.loadout_paths.insert(1, p);
        }
    }
    if cli.loadout_paths.is_empty() && cli.idols.is_empty() {
        return Err("provide at least one --loadout-a / --loadout-b / --loadout or --idol".into());
    }
    Ok(cli)
}

fn load_weights_json(path: &Path) -> PlanWeights {
    let text = fs::read_to_string(path).expect("failed to read weights JSON");
    if let Ok(w) = serde_json::from_str::<PlanWeights>(&text) {
        return w;
    }
    let v: serde_json::Value = serde_json::from_str(&text).expect("invalid JSON");
    if let Some(bw) = v.get("best_weights") {
        return serde_json::from_value(bw.clone()).expect("invalid best_weights in report JSON");
    }
    panic!("JSON {} is neither PlanWeights nor TuneReport", path.display());
}

fn read_loadout_idol(path: &Path) -> Result<String, String> {
    let text = fs::read_to_string(path)
        .map_err(|e| format!("failed to read loadout {}: {e}", path.display()))?;
    let v: serde_json::Value = serde_json::from_str(&text)
        .map_err(|e| format!("invalid JSON in {}: {e}", path.display()))?;
    v.get("idol")
        .and_then(|s| s.as_str())
        .map(|s| s.to_string())
        .ok_or_else(|| format!("loadout {} missing string field `idol`", path.display()))
}

fn resolve_master_dir(explicit: Option<&Path>) -> Result<PathBuf, String> {
    if let Some(p) = explicit {
        if p.join("produce_hajime_legend.json").is_file() {
            return Ok(p.to_path_buf());
        }
        if p.join("master/produce_hajime_legend.json").is_file() {
            return Ok(p.join("master"));
        }
        return Err(format!("produce_hajime_legend.json not found in {}", p.display()));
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
        .ok_or_else(|| "could not locate produce_hajime_legend.json".into())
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
        .ok_or_else(|| "could not locate server/gk/exam/rules/cards.json".into())
}

fn active_indices(subset: Subset) -> Vec<usize> {
    LOGIC_PARAMS
        .iter()
        .enumerate()
        .filter(|(_, p)| match subset {
            Subset::All => true,
            Subset::Core => p.group == 0,
        })
        .map(|(idx, _)| idx)
        .collect()
}

fn weights_to_theta(w: &PlanWeights, indices: &[usize]) -> Vec<f64> {
    indices
        .iter()
        .map(|&idx| {
            let p = &LOGIC_PARAMS[idx];
            (p.get)(w).max(1e-6).ln()
        })
        .collect()
}

fn theta_to_weights(base: &PlanWeights, indices: &[usize], theta: &[f64]) -> PlanWeights {
    let mut w = *base;
    for (&idx, &th) in indices.iter().zip(theta.iter()) {
        let p = &LOGIC_PARAMS[idx];
        (p.set)(&mut w, th.exp());
    }
    w
}

fn shrink_log_space(base: &PlanWeights, cand: &PlanWeights, indices: &[usize], alpha: f64) -> PlanWeights {
    let mut w = *base;
    for &idx in indices {
        let p = &LOGIC_PARAMS[idx];
        let b = (p.get)(base).max(1e-6);
        let c = (p.get)(cand).max(1e-6);
        let v = (b.ln() * (1.0 - alpha) + c.ln() * alpha).exp();
        (p.set)(&mut w, round4(v));
    }
    w
}

struct ExamSnapshot {
    arm_idx: usize,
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

fn capture_exam_snapshots(
    env: &ProduceSimEnv,
    arms: &[ArmSpec],
    include_midterm: bool,
    runs: usize,
    offer_rerolls: u32,
    seed0: u64,
    workers: usize,
) -> Result<Vec<ExamSnapshot>, String> {
    set_logic_weights_override(None);
    let mut snaps = Vec::new();
    for (arm_idx, arm) in arms.iter().enumerate() {
        let info = env
            .master
            .idol_plan(&arm.idol)
            .ok_or_else(|| format!("unknown idol `{}`", arm.idol))?;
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
        cfg.idol = arm.idol.clone();
        cfg.support = arm.support.clone();
        cfg.deals = 4;
        cfg.offer_rerolls = offer_rerolls;
        cfg.exam_rollouts = Some(64);
        cfg.lesson_rollouts = Some(12);
        cfg.record_trace = true;
        let (results, _) = run_batch(env, &cfg, None, runs, seed0, workers)
            .map_err(|e| format!("snapshot capture failed for {}: {e}", arm.label))?;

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
                    arm_idx,
                    is_midterm,
                    pool: Arc::new(pool),
                    deck_ids,
                    stage,
                    drinks,
                    seed_base: seed0
                        .wrapping_mul(1009)
                        .wrapping_add((arm_idx as u64) * 31337)
                        .wrapping_add((r_idx as u64) * 131 + if is_midterm { 7 } else { 17 }),
                });
            }
        }
    }
    Ok(snaps)
}

fn eval_exam_snapshots(
    snaps: &[ExamSnapshot],
    mode: Mode,
    w: PlanWeights,
    deals: usize,
    exam_rollouts: usize,
    workers: usize,
) -> Vec<f64> {
    set_logic_weights_override(Some(w));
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
                        Mode::Playout => {
                            // Uses weights_for(&s) so deck-adaptive Logic scaling matches live search.
                            let eff_w = weights_for(&s);
                            let policy = RolloutPolicy::Heuristic {
                                weights: eff_w,
                                eps: 0.0,
                                depth: 1,
                            };
                            playout_with_policy(&mut s, &mut brng, policy, None, None);
                        }
                        Mode::Race => {
                            let mut hide_rng = Rng::seed_from_u64(seed ^ 0x686964655f736565);
                            let mut eval_rng = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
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
                                    // Leave scfg.weights = None so evaluate() calls weights_for(&view).
                                    scfg.weights = None;
                                    let res = evaluate(&view, &scfg, None);
                                    let best = res.best_action;
                                    s.forced = res
                                        .best_choices(best)
                                        .iter()
                                        .map(|k| match k {
                                            OptionKey::None => ForcedChoice::None,
                                            OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
                                        })
                                        .collect();
                                    best
                                };
                                step(&mut s, chosen, &mut brng);
                                s.forced.clear();
                            }
                        }
                        Mode::Produce => unreachable!(),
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

fn geom_pct_gain(cand: &[f64], base: &[f64]) -> f64 {
    let n = cand.len().min(base.len());
    if n == 0 {
        return 0.0;
    }
    let sum: f64 = (0..n)
        .map(|i| ((cand[i].max(0.0) + 1000.0) / (base[i].max(0.0) + 1000.0)).ln())
        .sum();
    100.0 * sum / n as f64
}

struct ArmExamBreakdown {
    mid_geom: f64,
    fin_geom: f64,
    combined_geom: f64,
    fin_mean_cand: f64,
    fin_mean_base: f64,
    mid_mean_cand: f64,
    mid_mean_base: f64,
    fin_wins: usize,
    fin_losses: usize,
    fin_ties: usize,
}

/// Balanced joint objective: equal average across all arms, where each arm blends
/// `midterm_weight * mid_geom + (1 - midterm_weight) * fin_geom` (or `fin_geom` when no midterms).
fn balanced_exam_objective(
    snaps: &[ExamSnapshot],
    deals: usize,
    n_arms: usize,
    midterm_weight: f64,
    cand: &[f64],
    base: &[f64],
) -> (f64, Vec<ArmExamBreakdown>) {
    let mut breakdowns = Vec::with_capacity(n_arms);
    let mut sum_obj = 0.0;
    let mut active_arms = 0usize;
    for arm in 0..n_arms {
        let mut mid_c = Vec::new();
        let mut mid_b = Vec::new();
        let mut fin_c = Vec::new();
        let mut fin_b = Vec::new();
        for (si, snap) in snaps.iter().enumerate() {
            if snap.arm_idx != arm {
                continue;
            }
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
        let mid_geom = geom_pct_gain(&mid_c, &mid_b);
        let fin_geom = geom_pct_gain(&fin_c, &fin_b);
        let combined_geom = if !mid_c.is_empty() && !fin_c.is_empty() {
            midterm_weight * mid_geom + (1.0 - midterm_weight) * fin_geom
        } else if !fin_c.is_empty() {
            fin_geom
        } else {
            mid_geom
        };
        if !mid_c.is_empty() || !fin_c.is_empty() {
            sum_obj += combined_geom;
            active_arms += 1;
        }
        let (_, _, _, fw, fl, ft) = paired_stats(&fin_c, &fin_b);
        breakdowns.push(ArmExamBreakdown {
            mid_geom,
            fin_geom,
            combined_geom,
            fin_mean_cand: fin_c.iter().sum::<f64>() / fin_c.len().max(1) as f64,
            fin_mean_base: fin_b.iter().sum::<f64>() / fin_b.len().max(1) as f64,
            mid_mean_cand: mid_c.iter().sum::<f64>() / mid_c.len().max(1) as f64,
            mid_mean_base: mid_b.iter().sum::<f64>() / mid_b.len().max(1) as f64,
            fin_wins: fw,
            fin_losses: fl,
            fin_ties: ft,
        });
    }
    let joint = if active_arms > 0 {
        sum_obj / active_arms as f64
    } else {
        0.0
    };
    (joint, breakdowns)
}

struct ArmProduceMetrics {
    label: String,
    mean_eval: f64,
    p50_eval: f64,
    p90_eval: f64,
    mean_final_pt: f64,
    mid_pass_rate: f64,
    final_pass_rate: f64,
    ss_plus_rate: f64,
    sss_rate: f64,
    per_run_eval: Vec<f64>,
    per_run_pt: Vec<f64>,
}

fn quantile(vals: &[f64], q: f64) -> f64 {
    if vals.is_empty() {
        return 0.0;
    }
    let mut s = vals.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let idx = ((s.len() - 1) as f64 * q).round() as usize;
    s[idx.min(s.len() - 1)]
}

fn eval_produce_arms(
    env: &ProduceSimEnv,
    arms: &[ArmSpec],
    w: &PlanWeights,
    runs: usize,
    deals: usize,
    exam_rollouts: usize,
    lesson_rollouts: usize,
    offer_rerolls: u32,
    seed0: u64,
    workers: usize,
) -> Result<Vec<ArmProduceMetrics>, String> {
    set_logic_weights_override(Some(*w));
    let mut out = Vec::with_capacity(arms.len());
    for arm in arms {
        let mut cfg = ProduceSimConfig::default();
        cfg.idol = arm.idol.clone();
        cfg.support = arm.support.clone();
        cfg.deals = deals;
        cfg.offer_rerolls = offer_rerolls;
        cfg.exam_rollouts = Some(exam_rollouts);
        cfg.lesson_rollouts = if lesson_rollouts == 0 {
            None
        } else {
            Some(lesson_rollouts)
        };
        let (res, _sum): (Vec<ProduceRunResult>, _) =
            run_batch(env, &cfg, None, runs, seed0, workers)
                .map_err(|e| format!("run_batch({}) failed: {e}", arm.label))?;
        let n = res.len().max(1) as f64;
        let per_run_eval: Vec<f64> = res.iter().map(|r| r.eval_score as f64).collect();
        let per_run_pt: Vec<f64> = res.iter().map(|r| r.final_score as f64).collect();
        out.push(ArmProduceMetrics {
            label: arm.label.clone(),
            mean_eval: per_run_eval.iter().sum::<f64>() / n,
            p50_eval: quantile(&per_run_eval, 0.50),
            p90_eval: quantile(&per_run_eval, 0.90),
            mean_final_pt: per_run_pt.iter().sum::<f64>() / n,
            mid_pass_rate: res.iter().filter(|r| r.midterm_rank <= 3).count() as f64 / n,
            final_pass_rate: res.iter().filter(|r| r.final_rank <= 3).count() as f64 / n,
            ss_plus_rate: res.iter().filter(|r| r.eval_score >= 18_000).count() as f64 / n,
            sss_rate: res.iter().filter(|r| r.eval_score >= 20_000).count() as f64 / n,
            per_run_eval,
            per_run_pt,
        });
    }
    Ok(out)
}

fn paired_stats(cand: &[f64], base: &[f64]) -> (f64, f64, f64, usize, usize, usize) {
    let n = cand.len().min(base.len());
    if n == 0 {
        return (0.0, 0.0, 0.0, 0, 0, 0);
    }
    let mut diffs = Vec::with_capacity(n);
    let (mut wins, mut losses, mut ties) = (0usize, 0usize, 0usize);
    for i in 0..n {
        let d = cand[i] - base[i];
        diffs.push(d);
        if d > 1e-9 {
            wins += 1;
        } else if d < -1e-9 {
            losses += 1;
        } else {
            ties += 1;
        }
    }
    let mean = diffs.iter().sum::<f64>() / n as f64;
    let se = if n > 1 {
        let var = diffs.iter().map(|d| (d - mean).powi(2)).sum::<f64>() / (n - 1) as f64;
        (var / n as f64).sqrt()
    } else {
        0.0
    };
    let t = if se > 1e-12 { mean / se } else { 0.0 };
    (mean, se, t, wins, losses, ties)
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
struct ValLog {
    iter: usize,
    kind: String,
    joint_geom_pct: f64,
    arm_geoms: Vec<f64>,
    arm_fin_geoms: Vec<f64>,
    arm_mid_geoms: Vec<f64>,
}

#[derive(Serialize)]
struct TuneReport {
    mode: String,
    arms: Vec<String>,
    iters: usize,
    best_val_joint_geom_pct: f64,
    best_iter: usize,
    best_kind: String,
    base_weights: PlanWeights,
    best_weights: PlanWeights,
    trajectory: Vec<IterLog>,
    validations: Vec<ValLog>,
}

fn round4(v: f64) -> f64 {
    (v * 10_000.0).round() / 10_000.0
}

fn round_weights(mut w: PlanWeights, indices: &[usize]) -> PlanWeights {
    for &idx in indices {
        let p = &LOGIC_PARAMS[idx];
        let v = round4((p.get)(&w));
        (p.set)(&mut w, v);
    }
    w
}

fn print_weight_diff(base: &PlanWeights, best: &PlanWeights, indices: &[usize]) {
    println!("\n=== Tuned Logic PlanWeights Diff ===");
    println!("{:<20} {:>10} {:>10} {:>9}", "Field", "Base", "Tuned", "Ratio");
    for &idx in indices {
        let p = &LOGIC_PARAMS[idx];
        let b = (p.get)(base);
        let t = (p.get)(best);
        let ratio = if b.abs() > 1e-9 { t / b } else { 1.0 };
        println!("{:<20} {:>10.4} {:>10.4} {:>8.3}x", p.name, b, t, ratio);
    }
}

fn main() {
    let cli = match parse_cli() {
        Ok(c) => c,
        Err(e) => {
            eprintln!("error: {e}");
            process::exit(2);
        }
    };

    let master_dir = resolve_master_dir(cli.data_dir.as_deref()).unwrap_or_else(|e| {
        eprintln!("error: {e}");
        process::exit(1);
    });
    let rules_dir = resolve_rules_dir(cli.rules_dir.as_deref()).unwrap_or_else(|e| {
        eprintln!("error: {e}");
        process::exit(1);
    });
    let env = ProduceSimEnv::load(&master_dir, &rules_dir).unwrap_or_else(|e| {
        eprintln!("error loading ProduceSimEnv: {e}");
        process::exit(1);
    });

    let mut arms: Vec<ArmSpec> = Vec::new();
    if !cli.loadout_paths.is_empty() {
        let cats = env
            .catalogs
            .as_ref()
            .expect("supports.json / memories.json missing in master dir");
        for path in &cli.loadout_paths {
            let idol = read_loadout_idol(path).unwrap_or_else(|e| {
                eprintln!("error: {e}");
                process::exit(1);
            });
            let info = env
                .master
                .idol_plan(&idol)
                .unwrap_or_else(|| panic!("unknown idol `{idol}` in {}", path.display()));
            let lo = load_saved_loadout(path, cats, &info.plan, None, AccountBonus::live_default())
                .unwrap_or_else(|e| panic!("failed to load {}: {e}", path.display()));
            let label = path
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("loadout")
                .to_string();
            arms.push(ArmSpec {
                label,
                idol,
                support: Some(lo),
            });
        }
    } else {
        for idol in &cli.idols {
            arms.push(ArmSpec {
                label: idol.clone(),
                idol: idol.clone(),
                support: None,
            });
        }
    }

    let _guard = OverrideGuard;
    let base_w = PlanWeights::logic();
    let indices = active_indices(cli.subset);

    if let Some(ref cand_path) = cli.eval_only {
        let raw_cand_w = load_weights_json(cand_path);
        match cli.mode {
            Mode::Produce => {
                let base_ms = eval_produce_arms(
                    &env, &arms, &base_w, cli.val_runs, cli.val_deals,
                    cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
                ).expect("baseline produce eval failed");
                for &alpha in &cli.shrink_alphas {
                    let cand_w = if (alpha - 1.0).abs() > 1e-9 {
                        shrink_log_space(&base_w, &raw_cand_w, &indices, alpha)
                    } else {
                        raw_cand_w
                    };
                    println!(
                        "\n=== Logic PlanWeights Eval-Only (mode=produce, alpha={:.2}) ===",
                        alpha
                    );
                    print_weight_diff(&base_w, &cand_w, &indices);
                    let cand_ms = eval_produce_arms(
                        &env, &arms, &cand_w, cli.val_runs, cli.val_deals,
                        cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
                    ).expect("candidate produce eval failed");
                    let mut pooled_base = Vec::new();
                    let mut pooled_cand = Vec::new();
                    let mut pooled_base_pt = Vec::new();
                    let mut pooled_cand_pt = Vec::new();
                    for (bm, cm) in base_ms.iter().zip(cand_ms.iter()) {
                        let (de, se, te, w, l, t) = paired_stats(&cm.per_run_eval, &bm.per_run_eval);
                        let (dp, _, _, _, _, _) = paired_stats(&cm.per_run_pt, &bm.per_run_pt);
                        println!(
                            "\n[{}]\n  Base: eval={:.1} p50={:.0} p90={:.0} pt={:.0} mid={:.1}% fin={:.1}% SS+={:.1}% SSS={:.1}%\n  Cand: eval={:.1} ({:+.1} +/- {:.1}, t={:+.2}, {}W-{}L-{}T) p50={:.0} p90={:.0} pt={:.0} ({:+.0}) mid={:.1}% fin={:.1}% SS+={:.1}% SSS={:.1}%",
                            bm.label,
                            bm.mean_eval, bm.p50_eval, bm.p90_eval, bm.mean_final_pt,
                            bm.mid_pass_rate * 100.0, bm.final_pass_rate * 100.0,
                            bm.ss_plus_rate * 100.0, bm.sss_rate * 100.0,
                            cm.mean_eval, de, se, te, w, l, t,
                            cm.p50_eval, cm.p90_eval, cm.mean_final_pt, dp,
                            cm.mid_pass_rate * 100.0, cm.final_pass_rate * 100.0,
                            cm.ss_plus_rate * 100.0, cm.sss_rate * 100.0,
                        );
                        pooled_base.extend_from_slice(&bm.per_run_eval);
                        pooled_cand.extend_from_slice(&cm.per_run_eval);
                        pooled_base_pt.extend_from_slice(&bm.per_run_pt);
                        pooled_cand_pt.extend_from_slice(&cm.per_run_pt);
                    }
                    if arms.len() > 1 {
                        let (de, se, te, w, l, t) = paired_stats(&pooled_cand, &pooled_base);
                        let (dp, _, _, _, _, _) = paired_stats(&pooled_cand_pt, &pooled_base_pt);
                        let bm_e = pooled_base.iter().sum::<f64>() / pooled_base.len().max(1) as f64;
                        let cm_e = pooled_cand.iter().sum::<f64>() / pooled_cand.len().max(1) as f64;
                        println!(
                            "\n[POOLED n={}] Base={:.1} Cand={:.1} ({:+.1} +/- {:.1}, t={:+.2}, {}W-{}L-{}T) dPt={:+.0}",
                            pooled_base.len(), bm_e, cm_e, de, se, te, w, l, t, dp
                        );
                    }
                    if cli.shrink_alphas.len() == 1 {
                        if let Some(ref out_path) = cli.out {
                            fs::write(out_path, serde_json::to_string_pretty(&cand_w).unwrap()).expect("write --out");
                            println!("Wrote PlanWeights JSON to {}", out_path.display());
                        }
                    }
                }
            }
            Mode::Playout | Mode::Race => {
                let snaps = capture_exam_snapshots(
                    &env, &arms, cli.include_midterm, cli.val_runs, cli.offer_rerolls, cli.val_seed, cli.workers,
                ).expect("snapshot capture failed");
                let base_s = eval_exam_snapshots(&snaps, cli.mode, base_w, cli.val_deals, cli.val_exam_rollouts, cli.workers);
                for &alpha in &cli.shrink_alphas {
                    let cand_w = if (alpha - 1.0).abs() > 1e-9 {
                        shrink_log_space(&base_w, &raw_cand_w, &indices, alpha)
                    } else {
                        raw_cand_w
                    };
                    let cand_s = eval_exam_snapshots(&snaps, cli.mode, cand_w, cli.val_deals, cli.val_exam_rollouts, cli.workers);
                    let (joint, bds) = balanced_exam_objective(&snaps, cli.val_deals, arms.len(), cli.midterm_weight, &cand_s, &base_s);
                    println!("\n[eval-only {} alpha={:.2} joint_geom={:+.2}%]", cli.mode.as_str(), alpha, joint);
                    for (arm, bd) in arms.iter().zip(bds.iter()) {
                        println!(
                            "  {:<24} comb={:+.2}% | fin={:+.2}% ({:.0}->{:.0}, {}W-{}L-{}T) | mid={:+.2}% ({:.0}->{:.0})",
                            arm.label, bd.combined_geom, bd.fin_geom, bd.fin_mean_base, bd.fin_mean_cand,
                            bd.fin_wins, bd.fin_losses, bd.fin_ties, bd.mid_geom, bd.mid_mean_base, bd.mid_mean_cand
                        );
                    }
                }
            }
        }
        return;
    }

    let init_w = cli
        .init_json
        .as_deref()
        .map(load_weights_json)
        .unwrap_or(base_w);
    let theta0 = weights_to_theta(&base_w, &indices);
    let mut theta = weights_to_theta(&init_w, &indices);
    let mut theta_sum = vec![0.0; theta.len()];
    let mut avg_count = 0usize;
    let avg_start = cli.iters / 3;

    let t_start = Instant::now();
    let arm_labels: Vec<String> = arms.iter().map(|a| a.label.clone()).collect();
    println!(
        "=== Logic PlanWeights Joint SPSA Auto-Tuner (mode={}) ===\n\
         arms={:?} include_midterm={} mid_w={:.2} dims={} iters={} workers={} c0={:.3} a0={:.3} max_log_shift={:.2} max_step={:.3} eval_scale={:.2}",
        cli.mode.as_str(), arm_labels, cli.include_midterm, cli.midterm_weight,
        indices.len(), cli.iters, cli.workers, cli.c0, cli.a0, cli.max_log_shift, cli.max_step, cli.eval_scale
    );

    let mut trajectory = Vec::with_capacity(cli.iters);
    let mut validations = Vec::new();
    let mut rng = SplitMix64(cli.spsa_seed);
    let big_a = (0.1 * cli.iters as f64).max(1.0);
    let alpha = 0.602;
    let gamma = 0.101;

    match cli.mode {
        Mode::Playout | Mode::Race => {
            let cap_t0 = Instant::now();
            let train_snaps = capture_exam_snapshots(
                &env, &arms, cli.include_midterm, cli.runs, cli.offer_rerolls, cli.train_seed, cli.workers,
            ).expect("train snapshot capture failed");
            let val_snaps = capture_exam_snapshots(
                &env, &arms, cli.include_midterm, cli.val_runs, cli.offer_rerolls, cli.val_seed, cli.workers,
            ).expect("val snapshot capture failed");
            println!(
                "Captured {} train & {} held-out val exam snapshots across {} arms in {:.1}s",
                train_snaps.len(), val_snaps.len(), arms.len(), cap_t0.elapsed().as_secs_f64()
            );

            let base_train_scores = eval_exam_snapshots(
                &train_snaps, cli.mode, base_w, cli.deals, cli.exam_rollouts, cli.workers,
            );
            let base_val_scores = eval_exam_snapshots(
                &val_snaps, cli.mode, base_w, cli.val_deals, cli.val_exam_rollouts, cli.workers,
            );
            let (_, base_bds) = balanced_exam_objective(
                &val_snaps, cli.val_deals, arms.len(), cli.midterm_weight, &base_val_scores, &base_val_scores,
            );
            print!("[val iter=0 base]");
            for (arm, bd) in arms.iter().zip(base_bds.iter()) {
                print!(" {}: fin={:.0} mid={:.0} |", arm.label, bd.fin_mean_base, bd.mid_mean_base);
            }
            println!(" ({:.1}s)", t_start.elapsed().as_secs_f64());

            let mut best_val_obj = 0.0f64;
            let mut best_weights = base_w;
            let mut best_iter = 0usize;
            let mut best_kind = "base".to_string();

            if cli.init_json.is_some() {
                let init_val = eval_exam_snapshots(
                    &val_snaps, cli.mode, init_w, cli.val_deals, cli.val_exam_rollouts, cli.workers,
                );
                let (joint, bds) = balanced_exam_objective(
                    &val_snaps, cli.val_deals, arms.len(), cli.midterm_weight, &init_val, &base_val_scores,
                );
                let marker = if joint > best_val_obj {
                    best_val_obj = joint;
                    best_weights = init_w;
                    best_iter = 0;
                    best_kind = "init".to_string();
                    " *NEW BEST*"
                } else { "" };
                print!("  [val iter= 0 init  ] joint={:+.2}% |", joint);
                for (arm, bd) in arms.iter().zip(bds.iter()) {
                    print!(" {}: {:+.2}% (fin={:+.2}% mid={:+.2}%) |", arm.label, bd.combined_geom, bd.fin_geom, bd.mid_geom);
                }
                println!("{marker}");
            }

            for k in 0..cli.iters {
                let iter_t0 = Instant::now();
                let kf = (k + 1) as f64;
                let c_k = cli.c0 / kf.powf(gamma);
                let a_k = cli.a0 / (kf + big_a).powf(alpha);

                let delta: Vec<f64> = (0..theta.len()).map(|_| rng.rademacher()).collect();
                let theta_plus: Vec<f64> = theta.iter().enumerate().map(|(j, &th)| {
                    (th + c_k * delta[j]).clamp(theta0[j] - cli.max_log_shift, theta0[j] + cli.max_log_shift)
                }).collect();
                let theta_minus: Vec<f64> = theta.iter().enumerate().map(|(j, &th)| {
                    (th - c_k * delta[j]).clamp(theta0[j] - cli.max_log_shift, theta0[j] + cli.max_log_shift)
                }).collect();

                let w_plus = theta_to_weights(&base_w, &indices, &theta_plus);
                let w_minus = theta_to_weights(&base_w, &indices, &theta_minus);

                let s_plus = eval_exam_snapshots(&train_snaps, cli.mode, w_plus, cli.deals, cli.exam_rollouts, cli.workers);
                let s_minus = eval_exam_snapshots(&train_snaps, cli.mode, w_minus, cli.deals, cli.exam_rollouts, cli.workers);

                let (y_plus, _) = balanced_exam_objective(&train_snaps, cli.deals, arms.len(), cli.midterm_weight, &s_plus, &base_train_scores);
                let (y_minus, _) = balanced_exam_objective(&train_snaps, cli.deals, arms.len(), cli.midterm_weight, &s_minus, &base_train_scores);
                let dy = y_plus - y_minus;

                let g_norm = (dy / cli.eval_scale) / (2.0 * c_k);
                for j in 0..theta.len() {
                    let step_j = (a_k * g_norm * delta[j]).clamp(-cli.max_step, cli.max_step);
                    theta[j] = (theta[j] + step_j)
                        .clamp(theta0[j] - cli.max_log_shift, theta0[j] + cli.max_log_shift);
                }

                if k >= avg_start {
                    for j in 0..theta.len() {
                        theta_sum[j] += theta[j];
                    }
                    avg_count += 1;
                }

                let iter_s = iter_t0.elapsed().as_secs_f64();
                println!(
                    "[iter {:>2}/{}] c={:.3} a={:.3} g+={:+.2}% g-={:+.2}% dy={:+.2}% ({:.2}s)",
                    k + 1, cli.iters, c_k, a_k, y_plus, y_minus, dy, iter_s
                );
                trajectory.push(IterLog { iter: k + 1, c_k, a_k, y_plus, y_minus, dy, elapsed_s: iter_s });

                let should_val = (cli.val_every > 0 && (k + 1) % cli.val_every == 0) || (k + 1 == cli.iters);
                if should_val {
                    let mut cands: Vec<(&str, Vec<f64>)> = vec![("curr", theta.clone())];
                    if avg_count >= 3 {
                        let avg_th: Vec<f64> = theta_sum.iter().map(|&s| s / avg_count as f64).collect();
                        cands.push(("polyak", avg_th));
                    }
                    for (kind, th) in cands {
                        let cw = round_weights(theta_to_weights(&base_w, &indices, &th), &indices);
                        let vs = eval_exam_snapshots(&val_snaps, cli.mode, cw, cli.val_deals, cli.val_exam_rollouts, cli.workers);
                        let (joint, bds) = balanced_exam_objective(&val_snaps, cli.val_deals, arms.len(), cli.midterm_weight, &vs, &base_val_scores);
                        // Require no severe regression (< -1.5%) on any individual arm when picking best.
                        let min_arm = bds.iter().map(|b| b.combined_geom).fold(f64::INFINITY, f64::min);
                        let marker = if joint > best_val_obj && min_arm >= -1.5 {
                            best_val_obj = joint;
                            best_weights = cw;
                            best_iter = k + 1;
                            best_kind = kind.to_string();
                            " *NEW BEST*"
                        } else { "" };
                        print!("  [val iter={:>2} {:<6}] joint={:+.2}% |", k + 1, kind, joint);
                        for (arm, bd) in arms.iter().zip(bds.iter()) {
                            print!(" {}: {:+.2}% (fin={:+.2}% mid={:+.2}%) |", arm.label, bd.combined_geom, bd.fin_geom, bd.mid_geom);
                        }
                        println!("{marker}");
                        validations.push(ValLog {
                            iter: k + 1,
                            kind: kind.to_string(),
                            joint_geom_pct: joint,
                            arm_geoms: bds.iter().map(|b| b.combined_geom).collect(),
                            arm_fin_geoms: bds.iter().map(|b| b.fin_geom).collect(),
                            arm_mid_geoms: bds.iter().map(|b| b.mid_geom).collect(),
                        });
                    }
                }
            }

            print_weight_diff(&base_w, &best_weights, &indices);
            println!(
                "\nBest validated ({}): iter={} ({}) joint_geom={:+.2}%, total_time={:.1}s",
                cli.mode.as_str(), best_iter, best_kind, best_val_obj, t_start.elapsed().as_secs_f64()
            );

            if let Some(ref out_path) = cli.out {
                let report = TuneReport {
                    mode: cli.mode.as_str().to_string(),
                    arms: arm_labels,
                    iters: cli.iters,
                    best_val_joint_geom_pct: best_val_obj,
                    best_iter,
                    best_kind,
                    base_weights: base_w,
                    best_weights,
                    trajectory,
                    validations,
                };
                fs::write(out_path, serde_json::to_string_pretty(&report).unwrap()).expect("write --out");
                println!("Wrote report to {}", out_path.display());
            }
        }
        Mode::Produce => {
            let base_val = eval_produce_arms(
                &env, &arms, &base_w, cli.val_runs, cli.val_deals,
                cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
            ).expect("baseline produce validation failed");
            let base_mean = base_val.iter().map(|m| m.mean_eval).sum::<f64>() / base_val.len().max(1) as f64;
            print!("[val iter=0 base] mean_eval={:.1} |", base_mean);
            for m in &base_val {
                print!(" {}: {:.1} (mid={:.0}% fin={:.0}%) |", m.label, m.mean_eval, m.mid_pass_rate * 100.0, m.final_pass_rate * 100.0);
            }
            println!(" ({:.1}s)", t_start.elapsed().as_secs_f64());

            let mut best_val_eval = base_mean;
            let mut best_weights = base_w;
            let mut best_iter = 0usize;
            let mut best_kind = "base".to_string();

            for k in 0..cli.iters {
                let iter_t0 = Instant::now();
                let kf = (k + 1) as f64;
                let c_k = cli.c0 / kf.powf(gamma);
                let a_k = cli.a0 / (kf + big_a).powf(alpha);

                let delta: Vec<f64> = (0..theta.len()).map(|_| rng.rademacher()).collect();
                let theta_plus: Vec<f64> = theta.iter().enumerate().map(|(j, &th)| {
                    (th + c_k * delta[j]).clamp(theta0[j] - cli.max_log_shift, theta0[j] + cli.max_log_shift)
                }).collect();
                let theta_minus: Vec<f64> = theta.iter().enumerate().map(|(j, &th)| {
                    (th - c_k * delta[j]).clamp(theta0[j] - cli.max_log_shift, theta0[j] + cli.max_log_shift)
                }).collect();

                let w_plus = theta_to_weights(&base_w, &indices, &theta_plus);
                let w_minus = theta_to_weights(&base_w, &indices, &theta_minus);
                let batch_idx = if cli.batches > 1 { k % cli.batches } else { 0 };
                let batch_seed = cli.train_seed + (batch_idx * cli.runs) as u64;

                let m_plus = eval_produce_arms(
                    &env, &arms, &w_plus, cli.runs, cli.deals,
                    cli.exam_rollouts, cli.lesson_rollouts, cli.offer_rerolls, batch_seed, cli.workers,
                ).expect("plus produce eval failed");
                let m_minus = eval_produce_arms(
                    &env, &arms, &w_minus, cli.runs, cli.deals,
                    cli.exam_rollouts, cli.lesson_rollouts, cli.offer_rerolls, batch_seed, cli.workers,
                ).expect("minus produce eval failed");

                let y_plus = m_plus.iter().map(|m| m.mean_eval).sum::<f64>() / m_plus.len().max(1) as f64;
                let y_minus = m_minus.iter().map(|m| m.mean_eval).sum::<f64>() / m_minus.len().max(1) as f64;
                let dy = y_plus - y_minus;

                let g_norm = (dy / cli.eval_scale) / (2.0 * c_k);
                for j in 0..theta.len() {
                    let step_j = (a_k * g_norm * delta[j]).clamp(-cli.max_step, cli.max_step);
                    theta[j] = (theta[j] + step_j)
                        .clamp(theta0[j] - cli.max_log_shift, theta0[j] + cli.max_log_shift);
                }

                if k >= avg_start {
                    for j in 0..theta.len() {
                        theta_sum[j] += theta[j];
                    }
                    avg_count += 1;
                }

                let iter_s = iter_t0.elapsed().as_secs_f64();
                println!(
                    "[iter {:>2}/{}] seed={} c={:.3} a={:.3} eval+={:.1} eval-={:.1} dy={:+.1} ({:.1}s)",
                    k + 1, cli.iters, batch_seed, c_k, a_k, y_plus, y_minus, dy, iter_s
                );
                trajectory.push(IterLog { iter: k + 1, c_k, a_k, y_plus, y_minus, dy, elapsed_s: iter_s });

                let should_val = (cli.val_every > 0 && (k + 1) % cli.val_every == 0) || (k + 1 == cli.iters);
                if should_val {
                    let mut cands: Vec<(&str, Vec<f64>)> = vec![("curr", theta.clone())];
                    if avg_count >= 3 {
                        let avg_th: Vec<f64> = theta_sum.iter().map(|&s| s / avg_count as f64).collect();
                        cands.push(("polyak", avg_th));
                    }
                    for (kind, th) in cands {
                        let cw = round_weights(theta_to_weights(&base_w, &indices, &th), &indices);
                        let vm = eval_produce_arms(
                            &env, &arms, &cw, cli.val_runs, cli.val_deals,
                            cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
                        ).expect("val produce eval failed");
                        let mean_e = vm.iter().map(|m| m.mean_eval).sum::<f64>() / vm.len().max(1) as f64;
                        let marker = if mean_e > best_val_eval {
                            best_val_eval = mean_e;
                            best_weights = cw;
                            best_iter = k + 1;
                            best_kind = kind.to_string();
                            " *NEW BEST*"
                        } else { "" };
                        print!("  [val iter={:>2} {:<6}] mean_eval={:.1} ({:+.1}) |", k + 1, kind, mean_e, mean_e - base_mean);
                        for (bm, cm) in base_val.iter().zip(vm.iter()) {
                            print!(" {}: {:+.1} |", bm.label, cm.mean_eval - bm.mean_eval);
                        }
                        println!("{marker}");
                    }
                }
            }

            print_weight_diff(&base_w, &best_weights, &indices);
            if let Some(ref out_path) = cli.out {
                let report = TuneReport {
                    mode: "produce".to_string(),
                    arms: arm_labels,
                    iters: cli.iters,
                    best_val_joint_geom_pct: best_val_eval - base_mean,
                    best_iter,
                    best_kind,
                    base_weights: base_w,
                    best_weights,
                    trajectory,
                    validations,
                };
                fs::write(out_path, serde_json::to_string_pretty(&report).unwrap()).expect("write --out");
                println!("Wrote report to {}", out_path.display());
            }
        }
    }
}
