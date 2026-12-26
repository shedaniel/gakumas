//! Offline Rust SPSA auto-tuner for Sense `PlanWeights` (`crates/gk-exam/src/search.rs`).
//!
//! Zero hardcoded card or idol names: optimizes Sense's continuous `PlanWeights` scalars in
//! log-space using CRN-paired rollouts across three modes:
//!   - `--mode playout`: fast coupled `playout_with_policy` on captured Sense exam snapshots (~0.1s/eval)
//!   - `--mode race`:    search-aligned `evaluate` (`race r=32`) on captured Sense exam snapshots (~2s/eval)
//!   - `--mode produce`: full 18-week `produce_sim` CRN batches optimizing Mean Eval directly
//!
//! Includes disjoint held-out validation seeds, Polyak-Ruppert averaging, warm-starting
//! (`--init-json`), and standalone candidate evaluation (`--eval-only`).

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;
use std::sync::Arc;
use std::time::Instant;

use gk_exam::{
    CardId, CardPool, ExamRng, ForcedChoice, OptionKey, PlanWeights, Rng, RolloutPolicy,
    SearchConfig, StageSetup, build_keyed_state, evaluate, legal_actions, playout_with_policy,
    set_sense_weights_override, shuffle_pile, step,
};
use gk_produce::loadout::{AccountBonus, load_saved_loadout};
use gk_produce::sim::{
    ProduceRunResult, ProduceSimConfig, ProduceSimEnv, SupportLoadout, compile_gimmicks, run_batch,
};
use gk_rules::{Card, Drink, Effect, TurnType};
use serde::Serialize;

struct SenseParam {
    name: &'static str,
    group: u8, // 0 = core, 1 = wave49a, 2 = aux
    is_neg: bool,
    get: fn(&PlanWeights) -> f64,
    set: fn(&mut PlanWeights, f64),
}

const SENSE_PARAMS: &[SenseParam] = &[
    SenseParam { name: "focus", group: 0, is_neg: false, get: |w| w.focus, set: |w, v| w.focus = v },
    SenseParam { name: "good", group: 0, is_neg: false, get: |w| w.good, set: |w, v| w.good = v },
    SenseParam { name: "perfect", group: 0, is_neg: false, get: |w| w.perfect, set: |w, v| w.perfect = v },
    SenseParam { name: "good_focus", group: 0, is_neg: false, get: |w| w.good_focus, set: |w, v| w.good_focus = v },
    SenseParam { name: "perfect_good", group: 0, is_neg: false, get: |w| w.perfect_good, set: |w, v| w.perfect_good = v },
    SenseParam { name: "good_excess", group: 0, is_neg: false, get: |w| w.good_excess, set: |w, v| w.good_excess = v },
    SenseParam { name: "boost", group: 0, is_neg: false, get: |w| w.boost, set: |w, v| w.boost = v },
    SenseParam { name: "stamina", group: 0, is_neg: false, get: |w| w.stamina, set: |w, v| w.stamina = v },
    SenseParam { name: "low", group: 0, is_neg: true, get: |w| w.low, set: |w, v| w.low = v },
    SenseParam { name: "play", group: 0, is_neg: false, get: |w| w.play, set: |w, v| w.play = v },
    SenseParam { name: "turn_val", group: 0, is_neg: false, get: |w| w.turn_val, set: |w, v| w.turn_val = v },
    SenseParam { name: "buff", group: 0, is_neg: false, get: |w| w.buff, set: |w, v| w.buff = v },
    SenseParam { name: "trig", group: 0, is_neg: false, get: |w| w.trig, set: |w, v| w.trig = v },
    SenseParam { name: "delayed", group: 0, is_neg: false, get: |w| w.delayed, set: |w, v| w.delayed = v },
    SenseParam { name: "trouble", group: 2, is_neg: false, get: |w| w.trouble, set: |w, v| w.trouble = v },
    SenseParam { name: "genki", group: 2, is_neg: false, get: |w| w.genki, set: |w, v| w.genki = v },
    SenseParam { name: "debuff", group: 2, is_neg: false, get: |w| w.debuff, set: |w, v| w.debuff = v },
    SenseParam { name: "trig_extra_play", group: 1, is_neg: false, get: |w| w.trig_extra_play, set: |w, v| w.trig_extra_play = v },
    SenseParam { name: "trig_draw", group: 1, is_neg: false, get: |w| w.trig_draw, set: |w, v| w.trig_draw = v },
    SenseParam { name: "delayed_extra_play", group: 1, is_neg: false, get: |w| w.delayed_extra_play, set: |w, v| w.delayed_extra_play = v },
    SenseParam { name: "delayed_gain_good", group: 1, is_neg: false, get: |w| w.delayed_gain_good, set: |w, v| w.delayed_gain_good = v },
    SenseParam { name: "pct_add_good", group: 1, is_neg: false, get: |w| w.pct_add_good, set: |w, v| w.pct_add_good = v },
    SenseParam { name: "pct_gain_good", group: 1, is_neg: false, get: |w| w.pct_gain_good, set: |w, v| w.pct_gain_good = v },
    SenseParam { name: "pct_boost_sense", group: 1, is_neg: false, get: |w| w.pct_boost_sense, set: |w, v| w.pct_boost_sense = v },
];

struct OverrideGuard;
impl Drop for OverrideGuard {
    fn drop(&mut self) {
        set_sense_weights_override(None);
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
    Wave49a,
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

struct Cli {
    mode: Mode,
    idols: Vec<String>,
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
    final_pt_tiebreak: f64,
    spsa_seed: u64,
    subset: Subset,
    loadout_path: Option<PathBuf>,
    preset_agitato_live: bool,
    init_json: Option<PathBuf>,
    eval_only: Option<PathBuf>,
    out: Option<PathBuf>,
    data_dir: Option<PathBuf>,
    rules_dir: Option<PathBuf>,
}

fn parse_cli() -> Result<Cli, String> {
    let default_idol = ProduceSimConfig::default().idol;
    let mut cli = Cli {
        mode: Mode::Race,
        idols: vec![default_idol],
        iters: 40,
        runs: 16,
        deals: 4,
        exam_rollouts: 32,
        lesson_rollouts: 12,
        offer_rerolls: 5,
        train_seed: 1000,
        batches: 1,
        val_runs: 16,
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
        final_pt_tiebreak: 0.0005,
        spsa_seed: 51001,
        subset: Subset::Core,
        loadout_path: None,
        preset_agitato_live: false,
        init_json: None,
        eval_only: None,
        out: None,
        data_dir: None,
        rules_dir: None,
    };

    let args: Vec<String> = env::args().skip(1).collect();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "-h" | "--help" => {
                println!(
                    "tune_sense_weights — Offline Rust SPSA auto-tuner for Sense PlanWeights\n\
                     OPTIONS:\n\
                       --mode <playout|race|produce> Optimization mode (default: race)\n\
                       --idol <NAME[,NAME...]>   Sense idol(s) (default: ProduceSimConfig::default().idol)\n\
                       --iters <N>               SPSA iterations (default: 40)\n\
                       --runs <N>                Snapshots (exam modes) or CRN runs (produce) (default: 16)\n\
                       --deals <N>               Coupled deals per snapshot or pick deals (default: 4)\n\
                       --exam-rollouts <N>       Race rollouts per decision (default: 32)\n\
                       --lesson-rollouts <N>     Lesson rollouts (produce mode, default: 12)\n\
                       --offer-rerolls <N>       Card-offer rerolls (default: 5)\n\
                       --train-seed <N>          Training seed start (default: 1000)\n\
                       --batches <N>             Rotating seed batches in produce mode (default: 1)\n\
                       --val-runs <N>            Held-out validation snapshots/runs (default: 16)\n\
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
                       --spsa-seed <N>           PRNG seed for Rademacher vectors (default: 51001)\n\
                       --subset <all|core|wave49a> Parameter subset (default: core)\n\
                       --loadout <PATH>          Saved loadout JSON\n\
                       --preset <default|agitato-live> Support preset when --loadout is omitted\n\
                       --init-json <PATH>        Warm-start PlanWeights JSON (or TuneReport JSON)\n\
                       --eval-only <PATH>        Evaluate candidate PlanWeights JSON vs baseline on val set\n\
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
                    "--idol" | "--idols" => {
                        cli.idols = val
                            .split(',')
                            .map(|s| s.trim().to_string())
                            .filter(|s| !s.is_empty())
                            .collect();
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
                            "wave49a" => Subset::Wave49a,
                            _ => return Err(format!("unknown --subset `{val}`")),
                        }
                    }
                    "--loadout" => cli.loadout_path = Some(PathBuf::from(val)),
                    "--preset" => {
                        cli.preset_agitato_live = match val.as_str() {
                            "default" | "bare" => false,
                            "agitato-live" | "agitato_live" => true,
                            _ => return Err(format!("unknown --preset `{val}`")),
                        }
                    }
                    "--init-json" => cli.init_json = Some(PathBuf::from(val)),
                    "--eval-only" => cli.eval_only = Some(PathBuf::from(val)),
                    "--out" => cli.out = Some(PathBuf::from(val)),
                    "--data-dir" => cli.data_dir = Some(PathBuf::from(val)),
                    "--rules-dir" => cli.rules_dir = Some(PathBuf::from(val)),
                    other => return Err(format!("unknown argument `{other}`")),
                }
            }
        }
        i += 1;
    }
    if cli.idols.is_empty() {
        return Err("at least one idol is required".into());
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
    SENSE_PARAMS
        .iter()
        .enumerate()
        .filter(|(_, p)| match subset {
            Subset::All => true,
            Subset::Core => p.group <= 1,
            Subset::Wave49a => {
                p.group == 1
                    || matches!(
                        p.name,
                        "focus" | "good" | "perfect" | "perfect_good" | "stamina" | "low" | "boost"
                    )
            }
        })
        .map(|(idx, _)| idx)
        .collect()
}

fn weights_to_theta(w: &PlanWeights, indices: &[usize]) -> Vec<f64> {
    indices
        .iter()
        .map(|&idx| {
            let p = &SENSE_PARAMS[idx];
            let v = (p.get)(w);
            let mag = if p.is_neg { (-v).max(1e-6) } else { v.max(1e-6) };
            mag.ln()
        })
        .collect()
}

fn theta_to_weights(base: &PlanWeights, indices: &[usize], theta: &[f64]) -> PlanWeights {
    let mut w = *base;
    for (&idx, &th) in indices.iter().zip(theta.iter()) {
        let p = &SENSE_PARAMS[idx];
        let mag = th.exp();
        let val = if p.is_neg { -mag } else { mag };
        (p.set)(&mut w, val);
    }
    w
}

struct ExamSnapshot {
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
    idols: &[String],
    support: Option<&SupportLoadout>,
    runs: usize,
    offer_rerolls: u32,
    seed0: u64,
    workers: usize,
) -> Result<Vec<ExamSnapshot>, String> {
    set_sense_weights_override(None);
    let mut snaps = Vec::new();
    for idol in idols {
        let info = env
            .master
            .idol_plan(idol)
            .ok_or_else(|| format!("unknown idol `{idol}`"))?;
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
        cfg.idol = idol.clone();
        cfg.support = support.cloned();
        cfg.deals = 4;
        cfg.offer_rerolls = offer_rerolls;
        cfg.exam_rollouts = Some(64);
        cfg.lesson_rollouts = Some(12);
        cfg.record_trace = true;
        let (results, _) = run_batch(env, &cfg, None, runs, seed0, workers)
            .map_err(|e| format!("snapshot capture failed: {e}"))?;

        for (r_idx, res) in results.iter().enumerate() {
            for ex in &res.exams {
                if ex.kind != "final" {
                    continue;
                }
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
                let stage = StageSetup {
                    mults,
                    turn_types,
                    stamina: ex.stamina,
                    max_stamina: Some(ex.max_stamina),
                    extra_draw: 0,
                    events: final_events.clone(),
                    items: items.clone(),
                    type_counts: None,
                    mult_by_type: ex.mults,
                };
                snaps.push(ExamSnapshot {
                    pool: Arc::new(pool),
                    deck_ids,
                    stage,
                    drinks,
                    seed_base: seed0
                        .wrapping_mul(1009)
                        .wrapping_add((r_idx as u64) * 131 + 17),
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
                            let policy = RolloutPolicy::Heuristic {
                                weights: w,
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
                                    scfg.weights = Some(w);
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

struct ProduceMetrics {
    mean_eval: f64,
    mean_final_pt: f64,
    mid_pass_rate: f64,
    final_pass_rate: f64,
    sss_rate: f64,
    mean_rests: f64,
    mean_stats_sum: f64,
    mean_customs: f64,
    per_run_eval: Vec<f64>,
    per_run_pt: Vec<f64>,
}

fn eval_produce(
    env: &ProduceSimEnv,
    idols: &[String],
    support: Option<&SupportLoadout>,
    w: &PlanWeights,
    runs: usize,
    deals: usize,
    exam_rollouts: usize,
    lesson_rollouts: usize,
    offer_rerolls: u32,
    seed0: u64,
    workers: usize,
) -> Result<ProduceMetrics, String> {
    set_sense_weights_override(Some(*w));
    let mut all_runs: Vec<ProduceRunResult> = Vec::with_capacity(runs * idols.len());
    for idol in idols {
        let mut cfg = ProduceSimConfig::default();
        cfg.idol = idol.clone();
        cfg.support = support.cloned();
        cfg.deals = deals;
        cfg.offer_rerolls = offer_rerolls;
        cfg.exam_rollouts = Some(exam_rollouts);
        cfg.lesson_rollouts = Some(lesson_rollouts);
        let (res, _sum) = run_batch(env, &cfg, None, runs, seed0, workers)
            .map_err(|e| format!("run_batch({idol}) failed: {e}"))?;
        all_runs.extend(res);
    }
    let n = all_runs.len().max(1) as f64;
    let per_run_eval: Vec<f64> = all_runs.iter().map(|r| r.eval_score as f64).collect();
    let per_run_pt: Vec<f64> = all_runs.iter().map(|r| r.final_score as f64).collect();
    Ok(ProduceMetrics {
        mean_eval: per_run_eval.iter().sum::<f64>() / n,
        mean_final_pt: per_run_pt.iter().sum::<f64>() / n,
        mid_pass_rate: all_runs.iter().filter(|r| r.midterm_rank <= 3).count() as f64 / n,
        final_pass_rate: all_runs.iter().filter(|r| r.final_rank <= 3).count() as f64 / n,
        sss_rate: all_runs.iter().filter(|r| r.eval_score >= 20_000).count() as f64 / n,
        mean_rests: all_runs.iter().map(|r| r.rests_used as f64).sum::<f64>() / n,
        mean_stats_sum: all_runs
            .iter()
            .map(|r| (r.stats[0] + r.stats[1] + r.stats[2]) as f64)
            .sum::<f64>()
            / n,
        mean_customs: all_runs.iter().map(|r| r.custom_count as f64).sum::<f64>() / n,
        per_run_eval,
        per_run_pt,
    })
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
    score: f64,
    delta: f64,
    se: f64,
    t: f64,
    geom_pct: f64,
    wins: usize,
    losses: usize,
    ties: usize,
}

#[derive(Serialize)]
struct TuneReport {
    mode: String,
    idols: Vec<String>,
    iters: usize,
    base_val_score: f64,
    best_val_score: f64,
    best_val_geom_pct: f64,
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
        let p = &SENSE_PARAMS[idx];
        let v = round4((p.get)(&w));
        (p.set)(&mut w, v);
    }
    w
}

fn print_weight_diff(base: &PlanWeights, best: &PlanWeights, indices: &[usize]) {
    println!("\n=== Tuned Sense PlanWeights Diff ===");
    println!("{:<20} {:>10} {:>10} {:>9}", "Field", "Base", "Tuned", "Ratio");
    for &idx in indices {
        let p = &SENSE_PARAMS[idx];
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

    let support: Option<SupportLoadout> = if let Some(ref path) = cli.loadout_path {
        let cats = env
            .catalogs
            .as_ref()
            .expect("supports.json / memories.json missing in master dir");
        let info = env
            .master
            .idol_plan(&cli.idols[0])
            .expect("unknown idol for --loadout");
        let lo = load_saved_loadout(path, cats, &info.plan, None, AccountBonus::live_default())
            .expect("failed to load --loadout");
        Some(lo)
    } else if cli.preset_agitato_live {
        Some(SupportLoadout::agitato_live_preset())
    } else {
        None
    };

    let _guard = OverrideGuard;
    let base_w = PlanWeights::sense();
    let indices = active_indices(cli.subset);

    if let Some(ref cand_path) = cli.eval_only {
        let cand_w = load_weights_json(cand_path);
        match cli.mode {
            Mode::Produce => {
                let base_m = eval_produce(
                    &env, &cli.idols, support.as_ref(), &base_w, cli.val_runs, cli.val_deals,
                    cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
                ).expect("baseline eval failed");
                let cand_m = eval_produce(
                    &env, &cli.idols, support.as_ref(), &cand_w, cli.val_runs, cli.val_deals,
                    cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
                ).expect("candidate eval failed");
                let (de, se, te, w, l, t) = paired_stats(&cand_m.per_run_eval, &base_m.per_run_eval);
                let (dp, _, _, _, _, _) = paired_stats(&cand_m.per_run_pt, &base_m.per_run_pt);
                println!(
                    "Base: eval={:.1} pt={:.0} mid={:.0}% fin={:.0}% SSS={:.0}% rests={:.2} stats={:.0} cust={:.2}",
                    base_m.mean_eval, base_m.mean_final_pt, base_m.mid_pass_rate * 100.0,
                    base_m.final_pass_rate * 100.0, base_m.sss_rate * 100.0,
                    base_m.mean_rests, base_m.mean_stats_sum, base_m.mean_customs
                );
                println!(
                    "Cand: eval={:.1} ({:+.1} +/- {:.1}, t={:+.2}, {}W-{}L-{}T) pt={:.0} ({:+.0}) mid={:.0}% fin={:.0}% SSS={:.0}% rests={:.2} stats={:.0} cust={:.2}",
                    cand_m.mean_eval, de, se, te, w, l, t, cand_m.mean_final_pt, dp,
                    cand_m.mid_pass_rate * 100.0, cand_m.final_pass_rate * 100.0, cand_m.sss_rate * 100.0,
                    cand_m.mean_rests, cand_m.mean_stats_sum, cand_m.mean_customs
                );
            }
            Mode::Playout | Mode::Race => {
                let snaps = capture_exam_snapshots(
                    &env, &cli.idols, support.as_ref(), cli.val_runs, cli.offer_rerolls, cli.val_seed, cli.workers,
                ).expect("snapshot capture failed");
                let base_s = eval_exam_snapshots(&snaps, cli.mode, base_w, cli.val_deals, cli.val_exam_rollouts, cli.workers);
                let cand_s = eval_exam_snapshots(&snaps, cli.mode, cand_w, cli.val_deals, cli.val_exam_rollouts, cli.workers);
                let (d, se, t, w, l, ti) = paired_stats(&cand_s, &base_s);
                let g = geom_pct_gain(&cand_s, &base_s);
                let bm = base_s.iter().sum::<f64>() / base_s.len().max(1) as f64;
                let cm = cand_s.iter().sum::<f64>() / cand_s.len().max(1) as f64;
                println!(
                    "[eval-only {} snaps={} deals={}] base={:.0} cand={:.0} ({:+.0} +/- {:.0}, t={:+.2}, geom={:+.2}%, {}W-{}L-{}T)",
                    cli.mode.as_str(), snaps.len(), cli.val_deals, bm, cm, d, se, t, g, w, l, ti
                );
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
    println!(
        "=== Sense PlanWeights SPSA Auto-Tuner (mode={}) ===\n\
         idols={:?} dims={} iters={} workers={} c0={:.3} a0={:.3} max_log_shift={:.2} max_step={:.3} eval_scale={:.2}",
        cli.mode.as_str(), cli.idols, indices.len(), cli.iters, cli.workers,
        cli.c0, cli.a0, cli.max_log_shift, cli.max_step, cli.eval_scale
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
                &env, &cli.idols, support.as_ref(), cli.runs, cli.offer_rerolls, cli.train_seed, cli.workers,
            ).expect("train snapshot capture failed");
            let val_snaps = capture_exam_snapshots(
                &env, &cli.idols, support.as_ref(), cli.val_runs, cli.offer_rerolls, cli.val_seed, cli.workers,
            ).expect("val snapshot capture failed");
            println!(
                "Captured {} train Final Exam snapshots & {} held-out val snapshots in {:.1}s",
                train_snaps.len(), val_snaps.len(), cap_t0.elapsed().as_secs_f64()
            );

            let base_train_scores = eval_exam_snapshots(
                &train_snaps, cli.mode, base_w, cli.deals, cli.exam_rollouts, cli.workers,
            );
            let base_val_scores = eval_exam_snapshots(
                &val_snaps, cli.mode, base_w, cli.val_deals, cli.val_exam_rollouts, cli.workers,
            );
            let base_val_mean = base_val_scores.iter().sum::<f64>() / base_val_scores.len().max(1) as f64;
            println!(
                "[val iter=0 base] mean_pt={:.0} ({} pairs, {:.1}s)",
                base_val_mean, base_val_scores.len(), t_start.elapsed().as_secs_f64()
            );

            let mut best_val_obj = 0.0f64; // geom_pct vs base
            let mut best_val_score = base_val_mean;
            let mut best_weights = base_w;
            let mut best_iter = 0usize;
            let mut best_kind = "base".to_string();

            // If warm-started from --init-json, evaluate init on val first!
            if cli.init_json.is_some() {
                let init_val = eval_exam_snapshots(
                    &val_snaps, cli.mode, init_w, cli.val_deals, cli.val_exam_rollouts, cli.workers,
                );
                let (d, se, t, w, l, ti) = paired_stats(&init_val, &base_val_scores);
                let g = geom_pct_gain(&init_val, &base_val_scores);
                let m = init_val.iter().sum::<f64>() / init_val.len().max(1) as f64;
                let marker = if g > best_val_obj {
                    best_val_obj = g;
                    best_val_score = m;
                    best_weights = init_w;
                    best_iter = 0;
                    best_kind = "init".to_string();
                    " *NEW BEST*"
                } else { "" };
                println!(
                    "  [val iter= 0 init  ] mean_pt={:.0} ({:+.0} +/- {:.0}, t={:+.2}, geom={:+.2}%, {}W-{}L-{}T){}",
                    m, d, se, t, g, w, l, ti, marker
                );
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

                let y_plus = geom_pct_gain(&s_plus, &base_train_scores);
                let y_minus = geom_pct_gain(&s_minus, &base_train_scores);
                let dy = y_plus - y_minus;

                let g_norm = (dy / cli.eval_scale) / (2.0 * c_k);
                for j in 0..theta.len() {
                    let step = (a_k * g_norm * delta[j]).clamp(-cli.max_step, cli.max_step);
                    theta[j] = (theta[j] + step)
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
                        let (d, se, t, w, l, ti) = paired_stats(&vs, &base_val_scores);
                        let g = geom_pct_gain(&vs, &base_val_scores);
                        let m = vs.iter().sum::<f64>() / vs.len().max(1) as f64;
                        let marker = if g > best_val_obj {
                            best_val_obj = g;
                            best_val_score = m;
                            best_weights = cw;
                            best_iter = k + 1;
                            best_kind = kind.to_string();
                            " *NEW BEST*"
                        } else { "" };
                        println!(
                            "  [val iter={:>2} {:<6}] mean_pt={:.0} ({:+.0} +/- {:.0}, t={:+.2}, geom={:+.2}%, {}W-{}L-{}T){}",
                            k + 1, kind, m, d, se, t, g, w, l, ti, marker
                        );
                        validations.push(ValLog {
                            iter: k + 1, kind: kind.to_string(), score: m, delta: d, se, t,
                            geom_pct: g, wins: w, losses: l, ties: ti,
                        });
                    }
                }
            }

            print_weight_diff(&base_w, &best_weights, &indices);
            println!(
                "\nBest validated ({}): iter={} ({}) mean_pt={:.0} ({:+.0} vs base {:.0}, geom={:+.2}%), total_time={:.1}s",
                cli.mode.as_str(), best_iter, best_kind, best_val_score,
                best_val_score - base_val_mean, base_val_mean, best_val_obj,
                t_start.elapsed().as_secs_f64()
            );

            if let Some(ref out_path) = cli.out {
                let report = TuneReport {
                    mode: cli.mode.as_str().to_string(),
                    idols: cli.idols,
                    iters: cli.iters,
                    base_val_score: base_val_mean,
                    best_val_score,
                    best_val_geom_pct: best_val_obj,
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
            let base_val = eval_produce(
                &env, &cli.idols, support.as_ref(), &base_w, cli.val_runs, cli.val_deals,
                cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
            ).expect("baseline validation failed");
            println!(
                "[val iter=0 base] eval={:.1} pt={:.0} mid={:.0}% fin={:.0}% SSS={:.0}% rests={:.2} stats={:.0} cust={:.2} ({:.1}s)",
                base_val.mean_eval, base_val.mean_final_pt, base_val.mid_pass_rate * 100.0,
                base_val.final_pass_rate * 100.0, base_val.sss_rate * 100.0,
                base_val.mean_rests, base_val.mean_stats_sum, base_val.mean_customs,
                t_start.elapsed().as_secs_f64()
            );

            let mut best_val_eval = base_val.mean_eval;
            let mut best_weights = base_w;
            let mut best_iter = 0usize;
            let mut best_kind = "base".to_string();
            let obj = |m: &ProduceMetrics| m.mean_eval + cli.final_pt_tiebreak * m.mean_final_pt;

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

                let m_plus = eval_produce(
                    &env, &cli.idols, support.as_ref(), &w_plus, cli.runs, cli.deals,
                    cli.exam_rollouts, cli.lesson_rollouts, cli.offer_rerolls, batch_seed, cli.workers,
                ).expect("plus eval failed");
                let m_minus = eval_produce(
                    &env, &cli.idols, support.as_ref(), &w_minus, cli.runs, cli.deals,
                    cli.exam_rollouts, cli.lesson_rollouts, cli.offer_rerolls, batch_seed, cli.workers,
                ).expect("minus eval failed");

                let y_plus = obj(&m_plus);
                let y_minus = obj(&m_minus);
                let dy = y_plus - y_minus;
                let g_norm = (dy / cli.eval_scale) / (2.0 * c_k);
                for j in 0..theta.len() {
                    let step = (a_k * g_norm * delta[j]).clamp(-cli.max_step, cli.max_step);
                    theta[j] = (theta[j] + step)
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
                    k + 1, cli.iters, batch_seed, c_k, a_k, m_plus.mean_eval, m_minus.mean_eval, dy, iter_s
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
                        let vm = eval_produce(
                            &env, &cli.idols, support.as_ref(), &cw, cli.val_runs, cli.val_deals,
                            cli.val_exam_rollouts, cli.val_lesson_rollouts, cli.offer_rerolls, cli.val_seed, cli.workers,
                        ).expect("val eval failed");
                        let (de, se, te, w, l, ti) = paired_stats(&vm.per_run_eval, &base_val.per_run_eval);
                        let marker = if vm.mean_eval > best_val_eval {
                            best_val_eval = vm.mean_eval;
                            best_weights = cw;
                            best_iter = k + 1;
                            best_kind = kind.to_string();
                            " *NEW BEST*"
                        } else { "" };
                        println!(
                            "  [val iter={:>2} {:<6}] eval={:.1} ({:+.1} +/- {:.1}, t={:+.2}, {}W-{}L-{}T) pt={:.0}{}",
                            k + 1, kind, vm.mean_eval, de, se, te, w, l, ti, vm.mean_final_pt, marker
                        );
                        validations.push(ValLog {
                            iter: k + 1, kind: kind.to_string(), score: vm.mean_eval, delta: de, se, t: te,
                            geom_pct: 0.0, wins: w, losses: l, ties: ti,
                        });
                    }
                }
            }

            print_weight_diff(&base_w, &best_weights, &indices);
            println!(
                "\nBest validated (produce): iter={} ({}) val_eval={:.1} ({:+.1} vs base {:.1}), total_time={:.1}s",
                best_iter, best_kind, best_val_eval, best_val_eval - base_val.mean_eval,
                base_val.mean_eval, t_start.elapsed().as_secs_f64()
            );

            if let Some(ref out_path) = cli.out {
                let report = TuneReport {
                    mode: "produce".to_string(),
                    idols: cli.idols,
                    iters: cli.iters,
                    base_val_score: base_val.mean_eval,
                    best_val_score: best_val_eval,
                    best_val_geom_pct: 0.0,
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
