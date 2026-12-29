//! CLI benchmark for the 18-week **定期公演『初』 レジェンド** Produce Emulator.

use std::env;
use std::path::{Path, PathBuf};
use std::process;

use gk_exam::DistillModel;
use gk_produce::pick::WeekHeuristicParams;
use gk_produce::rating::PRODUCE_GRADE_THRESHOLDS;
use gk_produce::loadout::{
    AccountBonus, Inventory, attach_rental_to_loadout, load_saved_loadout_file,
    parse_rental_support,
};
use gk_produce::loadout_search::{
    SearchOptions, SearchReport, candidates, fast_search_loadout, noise_study,
    search_loadout,
};

/// Default `--noise-base`: the fixture inventory's search winner (docs/architecture.md, Produce
/// loadouts, fixture run of 2026-12-12).
const NOISE_BASE: &str = "s_card-3-0093,s_card-3-0020,s_card-3-0041,s_card-3-0087,s_card-3-0100:9,2,0,4";
use gk_produce::sim::{
    BatchSummary, ChallengeLoadout, ProduceRunResult, ProduceSimConfig, ProduceSimEnv,
    RewardPolicy, SupportLoadout, run_batch,
};

#[derive(Clone, Copy, PartialEq, Eq)]
enum SupportPreset {
    Default,
    AgitatoLive,
}

impl SupportPreset {
    fn from_str(s: &str) -> Result<Self, String> {
        match s.trim().to_lowercase().as_str() {
            "default" | "bare" => Ok(Self::Default),
            "agitato-live" | "agitato_live" => Ok(Self::AgitatoLive),
            other => Err(format!(
                "unknown --preset `{other}` (expected default or agitato-live)"
            )),
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Default => "default",
            Self::AgitatoLive => "agitato-live (+250 stats, 36 HP, +45% SP, +15% para, 3 Sense SSR memories)",
        }
    }
}

struct CliArgs {
    idol: String,
    runs: usize,
    deals: usize,
    seed: u64,
    workers: usize,
    model_path: Option<PathBuf>,
    data_dir: Option<PathBuf>,
    rules_dir: Option<PathBuf>,
    preset: SupportPreset,
    preset_explicit: bool,
    loadout_path: Option<PathBuf>,
    no_account_bonus: bool,
    trace: bool,
    search_loadout: bool,
    slow_loadout: bool,
    compare_formation: Option<String>,
    inventory: Option<PathBuf>,
    rental_support: Option<String>,
    final_runs: usize,
    search_deals: usize,
    first_rung: usize,
    rungs: usize,
    swap_rounds: usize,
    confirm_runs: usize,
    plv: u32,
    noise_study: bool,
    noise_base: String,
    noise_swaps: usize,
    out: Option<PathBuf>,
    no_challenge_items: bool,
    midterm_item: Option<String>,
    offer_rerolls: u32,
    reward_policy: RewardPolicy,
    no_hp_opt: bool,
    compare_hp_opt: bool,
    no_stat_plan: bool,
    rank_by_evaluation: bool,
    legacy_mechanics: bool,
    compare_stat_plan: bool,
    dump: Option<PathBuf>,
    exam_rollouts: Option<usize>,
    lesson_rollouts: Option<usize>,
}

fn print_help() {
    println!(
        "\
produce_sim — Fast 18-week 初 レジェンド Produce Emulator Benchmark

USAGE:
    produce_sim [OPTIONS]

OPTIONS:
    --idol <NAME>            Idol name, card name, or ID (default: 葛城リーリヤ【Agitato】)
    --runs <N>               Number of simulated 18-week runs (default: 50)
    --deals <N>              Coupled rollout deals per pick decision (default: 8)
    --seed <N>               Starting RNG seed (default: 42)
    --workers <N>            Worker threads, 0 = all CPUs (default: 0)
    --model <PATH>           Path to q_v2.npz (auto-detected if omitted)
    --data-dir <PATH>        Path to data/ or data/master/ containing produce_hajime_legend.json
    --rules-dir <PATH>       Path to rules/ containing cards.json/drinks.json/items.json
    --preset <NAME>          Support preset: default | agitato-live (default: default)
    --loadout <PATH>         Load a saved loadout JSON (SearchReport or LoadoutSpec)
    --rental-support <SPEC>  Equip a 6th rental support: <id>[:level[:limit_break]]
    --no-account-bonus       Disable live account/idol-training bonuses on loaded/searched loadouts
    --trace                  Print the 18-week trace for run 0
    --card-rewards <POLICY>  Skip eligibility: observed (default), legacy or mandatory
    --offer-rerolls <N>      Scenario budget for ordinary card reward redraws (default: 5)
    --midterm-item <NAME>    Replay a specific midterm reward (default: rotate by seed)
    --no-challenge-items     Disable +90 Challenge P-items (ablation mode)
    --no-hp-opt              Disable BattleUtility & dynamic v_hp (baseline ablation mode)
    --compare-hp-opt         Run CRN-paired A/B comparison (baseline vs BattleUtility + v_hp)
    --legacy-mechanics       Restore pre-reconciliation mechanics for historical comparisons
    --rank-by-evaluation     Rank W11+ picks by projected final evaluation (experimental)
    --no-stat-plan           Weekly stat choice by the old balance rule instead of the StatPlanner
    --compare-stat-plan      Run CRN-paired A/B comparison (old balance rule vs StatPlanner)
    --exam-rollouts <N>      Search rollouts per decision in the midterm and final (default: 128)
    --lesson-rollouts <N>    Search rollouts per decision in lessons (default: deals x 2, 16-48)
    --plv <N>                Producer level: cards unlocked above it are never offered (default: 60)
    --dump <PATH>            Write every run (week trace + per-exam ExamTrace) as JSON lines to PATH

LOADOUT SEARCH (support cards + memories from the scraped inventory):
    --search-loadout         Search the best 5 own support cards + 4 memories (plan-filtered)
                             Race at most 6 formations at up to 24 exam / 8 lesson rollouts
    --slow-loadout           Original per-slot search, confirmations and swaps
    --compare-formation <S:M> Compare owned support IDs : memory indices (comma-separated)
                             Both formations share --rental-support, omit it from the IDs
    --inventory <DIR>        Inventory dir with supports.json / memories.json
                             (default: $GK_DATA/inventory)
    --rental-support <SPEC>  Also equip a rental support: <id>[:level[:limit_break]]
    --first-rung <N>         Seeds per candidate in the first racing rung (default: 4, slow: 6)
    --rungs <N>              Racing rungs, top third kept per rung, seeds x3 (default: 2, slow: 3)
    --swap-rounds <N>        Single-swap refinement rounds (slow only, default: 1)
    --confirm-runs <N>       Fresh held-out seeds re-racing each memory take / swap (slow only, default: 48)
    --search-deals <N>       Pick deals during the search (default: 1, slow: 2; final runs use --deals)
    --final-runs <N>         Winner vs preset runs on fresh seeds (default: 12, slow: 64)
    --out <PATH>             Write the JSON report there (default: stdout)
                             The comparison preset is --preset (agitato-live when not given)
    --noise-study            CRN noise study: paired vs unpaired SD of 評価値 differences between
                             a base formation and Vi+1 / one-support variants (--runs seeds)
    --noise-base <S:M>       Base formation: comma-separated support ids : memory idx
                             (default: the fixture search winner)
    --noise-swaps <N>        Support variants in the noise study (default: 3)
    -h, --help               Show this help"
    );
}

fn parse_args() -> Result<CliArgs, String> {
    let args: Vec<String> = env::args().skip(1).collect();
    let slow = args.iter().any(|a| a == "--slow-loadout" || a == "--noise-study");
    let mut cfg = CliArgs {
        idol: "葛城リーリヤ【Agitato】".to_string(),
        runs: 50,
        deals: 8,
        seed: 42,
        workers: 0,
        model_path: None,
        data_dir: None,
        rules_dir: None,
        preset: SupportPreset::Default,
        preset_explicit: false,
        loadout_path: None,
        no_account_bonus: false,
        trace: false,
        search_loadout: false,
        slow_loadout: slow,
        compare_formation: None,
        inventory: None,
        rental_support: None,
        final_runs: if slow { 64 } else { 12 },
        search_deals: if slow { 2 } else { 1 },
        first_rung: if slow { 6 } else { 4 },
        rungs: if slow { 3 } else { 2 },
        swap_rounds: if slow { 1 } else { 0 },
        confirm_runs: if slow { 48 } else { 0 },
        plv: gk_produce::sim::DEFAULT_PRODUCER_LEVEL,
        noise_study: false,
        noise_base: NOISE_BASE.to_string(),
        noise_swaps: 3,
        out: None,
        no_challenge_items: false,
        midterm_item: None,
        offer_rerolls: 5,
        reward_policy: RewardPolicy::default(),
        no_hp_opt: false,
        compare_hp_opt: false,
        no_stat_plan: false,
        rank_by_evaluation: false,
        legacy_mechanics: false,
        compare_stat_plan: false,
        dump: None,
        exam_rollouts: None,
        lesson_rollouts: None,
    };

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "-h" | "--help" => {
                print_help();
                process::exit(0);
            }
            "--trace" => cfg.trace = true,
            "--no-account-bonus" => cfg.no_account_bonus = true,
            "--no-challenge-items" => cfg.no_challenge_items = true,
            "--no-hp-opt" => cfg.no_hp_opt = true,
            "--compare-hp-opt" => cfg.compare_hp_opt = true,
            "--legacy-mechanics" => cfg.legacy_mechanics = true,
            "--rank-by-evaluation" => cfg.rank_by_evaluation = true,
            "--no-stat-plan" => cfg.no_stat_plan = true,
            "--compare-stat-plan" => cfg.compare_stat_plan = true,
            "--slow-loadout" | "--search-loadout" => cfg.search_loadout = true,
            "--noise-study" => cfg.noise_study = true,
            flag @ ("--idol" | "--runs" | "--deals" | "--seed" | "--workers" | "--model"
            | "--data-dir" | "--rules-dir" | "--preset" | "--loadout" | "--dump" | "--exam-rollouts" | "--lesson-rollouts"
            | "--compare-formation" | "--inventory" | "--rental-support" | "--final-runs" | "--search-deals" | "--first-rung"
            | "--rungs" | "--swap-rounds" | "--out" | "--confirm-runs" | "--noise-base"
            | "--noise-swaps" | "--plv" | "--midterm-item" | "--offer-rerolls" | "--card-rewards") => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| format!("missing value for {flag}"))?;
                match flag {
                    "--idol" => cfg.idol = val.clone(),
                    "--midterm-item" => cfg.midterm_item = Some(val.clone()),
                    "--card-rewards" => cfg.reward_policy = match val.as_str() {
                        "observed" => RewardPolicy::Observed,
                        "legacy" => RewardPolicy::Legacy,
                        "mandatory" => RewardPolicy::Mandatory,
                        _ => return Err(format!("invalid --card-rewards `{val}`")),
                    },
                    "--offer-rerolls" => {
                        cfg.offer_rerolls = val.parse().map_err(|_| format!("invalid --offer-rerolls `{val}`"))?
                    }
                    "--runs" => {
                        cfg.runs = val
                            .parse()
                            .map_err(|e| format!("invalid --runs `{val}`: {e}"))?;
                    }
                    "--deals" => {
                        cfg.deals = val
                            .parse()
                            .map_err(|e| format!("invalid --deals `{val}`: {e}"))?;
                    }
                    "--seed" => {
                        cfg.seed = val
                            .parse()
                            .map_err(|e| format!("invalid --seed `{val}`: {e}"))?;
                    }
                    "--workers" => {
                        cfg.workers = val
                            .parse()
                            .map_err(|e| format!("invalid --workers `{val}`: {e}"))?;
                    }
                    "--model" => cfg.model_path = Some(PathBuf::from(val)),
                    "--data-dir" => cfg.data_dir = Some(PathBuf::from(val)),
                    "--rules-dir" => cfg.rules_dir = Some(PathBuf::from(val)),
                    "--dump" => cfg.dump = Some(PathBuf::from(val)),
                    "--lesson-rollouts" => {
                        cfg.lesson_rollouts = Some(val.parse().map_err(|_| format!("invalid --lesson-rollouts `{val}`"))?)
                    }
                    "--exam-rollouts" => {
                        cfg.exam_rollouts = Some(val.parse().map_err(|_| format!("invalid --exam-rollouts `{val}`"))?)
                    }
                    "--preset" => {
                        cfg.preset = SupportPreset::from_str(val)?;
                        cfg.preset_explicit = true;
                    }
                    "--loadout" => cfg.loadout_path = Some(PathBuf::from(val)),
                    "--compare-formation" => cfg.compare_formation = Some(val.clone()),
                    "--inventory" => cfg.inventory = Some(PathBuf::from(val)),
                    "--rental-support" => cfg.rental_support = Some(val.clone()),
                    "--out" => cfg.out = Some(PathBuf::from(val)),
                    "--noise-base" => cfg.noise_base = val.clone(),
                    "--plv" => {
                        cfg.plv = val.parse().map_err(|e| format!("invalid --plv `{val}`: {e}"))?;
                    }
                    "--final-runs" | "--search-deals" | "--first-rung" | "--rungs"
                    | "--swap-rounds" | "--confirm-runs" | "--noise-swaps" => {
                        let n: usize = val
                            .parse()
                            .map_err(|e| format!("invalid {flag} `{val}`: {e}"))?;
                        match flag {
                            "--final-runs" => cfg.final_runs = n,
                            "--search-deals" => cfg.search_deals = n,
                            "--first-rung" => cfg.first_rung = n,
                            "--rungs" => cfg.rungs = n,
                            "--confirm-runs" => cfg.confirm_runs = n,
                            "--noise-swaps" => cfg.noise_swaps = n,
                            _ => cfg.swap_rounds = n,
                        }
                    }
                    _ => unreachable!(),
                }
            }
            other => return Err(format!("unknown argument `{other}` (use --help)")),
        }
        i += 1;
    }
    if !slow && (cfg.swap_rounds != 0 || cfg.confirm_runs != 0) {
        return Err("--swap-rounds and --confirm-runs require --slow-loadout".into());
    }
    if cfg.compare_formation.is_some() && (!cfg.search_loadout || cfg.preset_explicit || cfg.noise_study) {
        return Err("--compare-formation replaces --preset in a loadout search".into());
    }
    if cfg.loadout_path.is_some() && cfg.preset_explicit {
        return Err("--loadout cannot be combined with an explicit --preset".into());
    }
    Ok(cfg)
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
            "produce_hajime_legend.json not found in `{}`",
            p.display()
        ));
    }

    let mut cands: Vec<PathBuf> = Vec::new();
    if let Ok(gk) = env::var("GK_DATA") {
        cands.push(PathBuf::from(&gk).join("master"));
        cands.push(PathBuf::from(gk));
    }
    cands.push(PathBuf::from("data/master"));
    cands.push(PathBuf::from("/media/gakumas/data/master"));
    cands.push(PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/master"));

    for c in &cands {
        if c.join("produce_hajime_legend.json").is_file() {
            return Ok(c.clone());
        }
    }
    Err("could not locate produce_hajime_legend.json; pass --data-dir <path> or set GK_DATA".into())
}

fn resolve_rules_dir(explicit: Option<&Path>, data_dir: Option<&Path>) -> Result<PathBuf, String> {
    if let Some(p) = explicit {
        if p.join("cards.json").is_file() {
            return Ok(p.to_path_buf());
        }
        return Err(format!("cards.json not found in `{}`", p.display()));
    }
    let mut cands: Vec<PathBuf> = Vec::new();
    if let Some(d) = data_dir {
        if d.join("cards.json").is_file() && d.join("drinks.json").is_file() {
            cands.push(d.to_path_buf());
        }
        if d.join("rules/cards.json").is_file() {
            cands.push(d.join("rules"));
        }
    }
    cands.push(PathBuf::from("server/gk/exam/rules"));
    cands.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules"));

    for c in &cands {
        if c.join("cards.json").is_file() {
            return Ok(c.clone());
        }
    }
    Err("could not locate server/gk/exam/rules/cards.json; pass --rules-dir <path>".into())
}

fn resolve_model_path(explicit: Option<&Path>) -> Option<PathBuf> {
    if let Some(p) = explicit {
        return Some(p.to_path_buf());
    }
    let mut cands: Vec<PathBuf> = Vec::new();
    if let Ok(gk) = env::var("GK_DATA") {
        cands.push(PathBuf::from(gk).join("models/q_v2.npz"));
    }
    cands.push(PathBuf::from("data/models/q_v2.npz"));
    cands.push(PathBuf::from("/media/gakumas/data/models/q_v2.npz"));
    cands.push(PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/models/q_v2.npz"));
    if let Ok(home) = env::var("HOME") {
        cands.push(PathBuf::from(home).join(".cache/gk-research/q_v2.npz"));
    }
    cands.into_iter().find(|p| p.is_file())
}

fn main() {
    let args = match parse_args() {
        Ok(a) => a,
        Err(e) => {
            eprintln!("error: {e}");
            process::exit(2);
        }
    };

    let master_dir = match resolve_master_dir(args.data_dir.as_deref()) {
        Ok(d) => d,
        Err(e) => {
            eprintln!("error: {e}");
            process::exit(1);
        }
    };
    let rules_dir = match resolve_rules_dir(args.rules_dir.as_deref(), args.data_dir.as_deref()) {
        Ok(d) => d,
        Err(e) => {
            eprintln!("error: {e}");
            process::exit(1);
        }
    };

    let env = match ProduceSimEnv::load(&master_dir, &rules_dir) {
        Ok(e) => e,
        Err(e) => {
            eprintln!("error loading sim env: {e}");
            process::exit(1);
        }
    };

    let model_path = resolve_model_path(args.model_path.as_deref());
    let model = model_path.as_ref().and_then(|p| match DistillModel::load(p) {
        Ok(m) => Some(m),
        Err(e) => {
            eprintln!("warning: failed to load model `{}`: {e}; using Heuristic", p.display());
            None
        }
    });

    let account_bonus = if args.no_account_bonus {
        AccountBonus::none()
    } else {
        AccountBonus::live_default()
    };
    let (support, loadout_plan_weights, loadout_battle_policy, loadout_label) = if args.search_loadout || args.noise_study {
        let s = match args.preset {
            SupportPreset::Default => None,
            SupportPreset::AgitatoLive => Some(SupportLoadout::agitato_live_preset()),
        };
        (s, None, None, args.preset.label().to_string())
    } else if let Some(path) = &args.loadout_path {
        let Some(cats) = env.catalogs.as_ref() else {
            eprintln!("error: supports.json / memories.json missing in the master dir; rerun tools/exam/masterdata.py");
            process::exit(1);
        };
        let Some(info) = env.master.idol_plan(&args.idol) else {
            eprintln!("error: unknown idol `{}`", args.idol);
            process::exit(2);
        };
        let rental = args.rental_support.as_ref().map(|spec| {
            parse_rental_support(cats, spec).unwrap_or_else(|e| {
                eprintln!("error: {e}");
                process::exit(2);
            })
        });
        let (lo, saved) = load_saved_loadout_file(path, cats, &info.plan, rental.as_ref(), account_bonus)
            .unwrap_or_else(|e| {
                eprintln!("error: {e}");
                process::exit(2);
            });
        let lbl = match &rental {
            Some(r) => format!("{} + rental {} {} Lv{}", path.display(), r.id, r.name, r.level),
            None => path.display().to_string(),
        };
        (Some(lo), saved.plan_weights, saved.battle_policy, lbl)
    } else if let Some(spec) = &args.rental_support {
        let Some(cats) = env.catalogs.as_ref() else {
            eprintln!("error: supports.json / memories.json missing in the master dir; rerun tools/exam/masterdata.py");
            process::exit(1);
        };
        let Some(info) = env.master.idol_plan(&args.idol) else {
            eprintln!("error: unknown idol `{}`", args.idol);
            process::exit(2);
        };
        let rental = parse_rental_support(cats, spec).unwrap_or_else(|e| {
            eprintln!("error: {e}");
            process::exit(2);
        });
        let mut lo = match args.preset {
            SupportPreset::Default => SupportLoadout::for_idol(info),
            SupportPreset::AgitatoLive => SupportLoadout::agitato_live_preset(),
        };
        if let Err(e) = attach_rental_to_loadout(cats, &mut lo, &rental, &info.plan) {
            eprintln!("error: {e}");
            process::exit(2);
        }
        let lbl = format!("{} + rental {} {} Lv{}", args.preset.label(), rental.id, rental.name, rental.level);
        (Some(lo), None, None, lbl)
    } else {
        let s = match args.preset {
            SupportPreset::Default => None,
            SupportPreset::AgitatoLive => Some(SupportLoadout::agitato_live_preset()),
        };
        (s, None, None, args.preset.label().to_string())
    };
    let base_cfg = ProduceSimConfig {
        idol: args.idol.clone(),
        midterm_item: args.midterm_item.clone(),
        offer_rerolls: args.offer_rerolls,
        reward_policy: args.reward_policy,
        rank_by_evaluation: args.rank_by_evaluation,
        legacy_mechanics: args.legacy_mechanics,
        support,
        plan_weights: loadout_plan_weights,
        battle_policy: loadout_battle_policy,
        challenge: if args.no_challenge_items {
            Some(ChallengeLoadout::disabled())
        } else {
            None
        },
        deals: args.deals.max(1),
        use_battle_utility: !args.no_hp_opt,
        record_trace: args.trace || args.dump.is_some(),
        exam_rollouts: args.exam_rollouts.or(ProduceSimConfig::default().exam_rollouts),
        lesson_rollouts: args.lesson_rollouts,
        producer_level: args.plv,
        week_params: WeekHeuristicParams {
            use_stat_plan: !args.no_stat_plan,
            ..WeekHeuristicParams::legend()
        },
        ..ProduceSimConfig::default()
    };

    let policy_label = match (&model, &model_path) {
        (Some(_), Some(p)) => format!("Distilled ({})", p.display()),
        _ => "Heuristic".to_string(),
    };
    let challenge_label = if args.no_challenge_items {
        "DISABLED (+0 lesson cap, 1.00x rivals)".to_string()
    } else if let Some(info) = env.master.idol_plan(&args.idol) {
        let ch = ChallengeLoadout::recommended_for(info);
        format!(
            "{} (+{} lesson cap, rivals up to {:.2}x)",
            ch.items.join(" + "),
            ch.lesson_limit_up,
            ch.rival_score_mult
        )
    } else {
        "enabled".to_string()
    };

    if args.legacy_mechanics {
        eprintln!("Historical Produce mechanics enabled");
    }
    if args.rank_by_evaluation {
        eprintln!("Experimental W11+ ranking by projected final evaluation enabled");
    }
    if args.search_loadout || args.noise_study {
        run_search(&args, &env, model.as_ref(), &base_cfg);
        return;
    }

    if args.compare_hp_opt || args.compare_stat_plan {
        let mut cfg_base = base_cfg.clone();
        cfg_base.record_trace = args.dump.is_some();
        let mut cfg_opt = base_cfg.clone();
        let (title, base_label, opt_label, base_arm, opt_arm) = if args.compare_stat_plan {
            cfg_base.week_params.use_stat_plan = false;
            cfg_opt.week_params.use_stat_plan = true;
            ("Old balance rule vs StatPlanner", "Old balance rule (--no-stat-plan)", "StatPlanner", "balance", "stat-plan")
        } else {
            cfg_base.use_battle_utility = false;
            cfg_opt.use_battle_utility = true;
            ("Baseline vs BattleUtility + v_hp", "Baseline (--no-hp-opt)", "BattleUtility + v_hp", "baseline", "hp-opt")
        };

        let (res_base, sum_base) = match run_batch(
            &env,
            &cfg_base,
            model.as_ref(),
            args.runs.max(1),
            args.seed,
            args.workers,
        ) {
            Ok(x) => x,
            Err(e) => {
                eprintln!("simulation error ({base_arm}): {e}");
                process::exit(1);
            }
        };
        let (res_opt, sum_opt) = match run_batch(
            &env,
            &cfg_opt,
            model.as_ref(),
            args.runs.max(1),
            args.seed,
            args.workers,
        ) {
            Ok(x) => x,
            Err(e) => {
                eprintln!("simulation error ({opt_arm}): {e}");
                process::exit(1);
            }
        };

        println!("=== 初 レジェンド CRN A/B Ablation ({title}) ===");
        println!("Idol:      {}", res_opt.first().map(|r| r.idol.as_str()).unwrap_or(&args.idol));
        println!("Preset:    {loadout_label}");
        println!("Policy:    {policy_label}");
        println!("Challenge: {challenge_label}");
        println!(
            "Runs:      {} (CRN paired, deals={}, seed={}, workers={})",
            sum_opt.count,
            args.deals.max(1),
            args.seed,
            args.workers
        );
        println!();
        print_summary_block(base_label, &sum_base);
        println!();
        print_summary_block(opt_label, &sum_opt);
        println!();

        let diffs: Vec<f64> = res_opt
            .iter()
            .zip(res_base.iter())
            .map(|(o, b)| (o.eval_score - b.eval_score) as f64)
            .collect();
        let n = diffs.len().max(1) as f64;
        let mean_diff = diffs.iter().sum::<f64>() / n;
        let var = if diffs.len() > 1 {
            diffs.iter().map(|d| (d - mean_diff).powi(2)).sum::<f64>() / (diffs.len() - 1) as f64
        } else {
            0.0
        };
        let se = (var / n).sqrt();
        let wins = diffs.iter().filter(|&&d| d > 0.0).count();
        let ties = diffs.iter().filter(|&&d| d == 0.0).count();
        let losses = diffs.len() - wins - ties;
        println!(
            "CRN Paired Delta ({opt_label} - {base_label}): {mean_diff:+.1} ± {se:.1} 評価値 | W/T/L = {wins}/{ties}/{losses}"
        );
        println!(
            "Midterm Pass Δ: {:+.1}% | Final Pass Δ: {:+.1}% | Mean Rests Δ: {:+.2}",
            (sum_opt.midterm_pass_rate - sum_base.midterm_pass_rate) * 100.0,
            (sum_opt.final_pass_rate - sum_base.final_pass_rate) * 100.0,
            sum_opt.mean_rests_used - sum_base.mean_rests_used,
        );
        if args.trace {
            print_trace(&res_opt);
        }
        if let Some(p) = &args.dump {
            dump_runs(p, &[(base_arm, &res_base), (opt_arm, &res_opt)]);
        }
        return;
    }

    let (results, summary) = match run_batch(
        &env,
        &base_cfg,
        model.as_ref(),
        args.runs.max(1),
        args.seed,
        args.workers,
    ) {
        Ok(x) => x,
        Err(e) => {
            eprintln!("simulation error: {e}");
            process::exit(1);
        }
    };

    println!("=== 初 レジェンド Produce Simulator ===");
    println!("Idol:      {}", results.first().map(|r| r.idol.as_str()).unwrap_or(&args.idol));
    println!("Preset:    {loadout_label}");
    println!(
        "Mode:      {}",
        if base_cfg.use_battle_utility {
            "BattleUtility + v_hp"
        } else {
            "Baseline (--no-hp-opt)"
        }
    );
    println!(
        "Stat pick: {}",
        if base_cfg.week_params.use_stat_plan { "StatPlanner" } else { "old balance rule (--no-stat-plan)" }
    );
    println!("Policy:    {policy_label}");
    println!("Challenge: {challenge_label}");
    println!(
        "Runs:      {} (deals={}, seed={}, workers={})",
        summary.count,
        args.deals.max(1),
        args.seed,
        args.workers
    );
    println!();
    print_summary_block("Results", &summary);

    if args.trace {
        print_trace(&results);
    }
    if let Some(p) = &args.dump {
        dump_runs(p, &[("run", &results)]);
    }
}

fn print_summary_block(label: &str, summary: &BatchSummary) {
    println!("[{label}]");
    println!(
        "Pass Rates: Midterm {:.1}% ({}/{}) | Final {:.1}% ({}/{})",
        summary.midterm_pass_rate * 100.0,
        summary.midterm_pass_count,
        summary.count,
        summary.final_pass_rate * 100.0,
        summary.final_pass_count,
        summary.count,
    );
    println!(
        "評価値:     mean={:.0} | p10={:.0} | p50={:.0} | p90={:.0}",
        summary.mean_eval, summary.p10_eval, summary.p50_eval, summary.p90_eval
    );
    println!(
        "Thresholds: >=S {:.1}% | >=SS {:.1}% | >=SS+ {:.1}% | >=SSS {:.1}% | >=SSS+ {:.1}% | SSSS {:.1}%",
        summary.rate_s_or_above * 100.0,
        summary.rate_ss_or_above * 100.0,
        summary.rate_ss_plus_or_above * 100.0,
        summary.rate_sss_or_above * 100.0,
        summary.rate_sss_plus_or_above * 100.0,
        summary.rate_ssss * 100.0,
    );
    println!(
        "Mean Stats: Vo {:.0} / Da {:.0} / Vi {:.0} (sum {:.0})",
        summary.mean_stats[0],
        summary.mean_stats[1],
        summary.mean_stats[2],
        summary.mean_stats[0] + summary.mean_stats[1] + summary.mean_stats[2],
    );
    println!(
        "Mean Exams: Midterm {:.0} | Final {:.0}",
        summary.mean_midterm_score, summary.mean_final_score
    );
    println!(
        "Mean Run:   rests={:.2} | deck_size={:.1} | customs={:.2}",
        summary.mean_rests_used, summary.mean_deck_size, summary.mean_custom_count
    );
    println!(
        "Wall Time:  {:.3}s ({:.1} runs/s)",
        summary.elapsed_secs,
        summary.count as f64 / summary.elapsed_secs.max(1e-6)
    );
    print!("Grades:     ");
    let mut first = true;
    for &(_, glabel) in PRODUCE_GRADE_THRESHOLDS.iter().rev() {
        if let Some(&cnt) = summary.grade_counts.get(glabel) {
            if !first {
                print!(" | ");
            }
            print!("{glabel}: {cnt}");
            first = false;
        }
    }
    println!();
}

fn dump_runs(path: &Path, arms: &[(&str, &[ProduceRunResult])]) {
    use std::io::Write;
    let mut out = String::new();
    for (arm, results) in arms {
        for r in results.iter() {
            let mut v = serde_json::to_value(r).unwrap_or_default();
            if let Some(o) = v.as_object_mut() {
                o.insert("arm".to_string(), serde_json::Value::from(*arm));
            }
            out.push_str(&v.to_string());
            out.push('\n');
        }
    }
    match std::fs::File::create(path).and_then(|mut f| f.write_all(out.as_bytes())) {
        Ok(()) => eprintln!("wrote {} runs to {}", arms.iter().map(|a| a.1.len()).sum::<usize>(), path.display()),
        Err(e) => eprintln!("--dump {}: {e}", path.display()),
    }
}

fn print_trace(results: &[ProduceRunResult]) {
    if let Some(r0) = results.first() {
        println!();
        println!(
            "=== Run 0 Trace (seed={}, eval={} [{}], mid={} #{}, fin={} #{}) ===",
            r0.seed,
            r0.eval_score,
            r0.grade,
            r0.midterm_score,
            r0.midterm_rank,
            r0.final_score,
            r0.final_rank
        );
        for w in &r0.trace {
            println!(
                "W{:02} [{:<10}] HP {:>2}/{:<2} P={:<4} Deck={:<2} Vo/Da/Vi={}/{}/{} Drinks={:?} | {}",
                w.week,
                w.action,
                w.stamina,
                w.max_stamina,
                w.p_points,
                w.deck_size,
                w.stats[0],
                w.stats[1],
                w.stats[2],
                w.drinks,
                w.detail
            );
        }
    }
}

fn run_search(args: &CliArgs, env: &ProduceSimEnv, model: Option<&DistillModel>, base: &ProduceSimConfig) {
    let inv_dir = args.inventory.clone().or_else(|| {
        env::var("GK_DATA").ok().map(|d| PathBuf::from(d).join("inventory"))
    });
    let Some(inv_dir) = inv_dir else {
        eprintln!("error: pass --inventory <dir> or set GK_DATA");
        process::exit(2);
    };
    let inv = match Inventory::load(&inv_dir) {
        Ok(i) => i,
        Err(e) => {
            eprintln!("error: {e}");
            process::exit(1);
        }
    };
    let Some(cats) = env.catalogs.as_ref() else {
        eprintln!("error: supports.json / memories.json missing in the master dir; rerun tools/exam/masterdata.py");
        process::exit(1);
    };
    let rental = args.rental_support.as_ref().map(|spec| {
        parse_rental_support(cats, spec).unwrap_or_else(|e| {
            eprintln!("error: {e}");
            process::exit(2);
        })
    });
    let info = match env.master.idol_plan(&args.idol) {
        Some(i) => i,
        None => {
            eprintln!("error: unknown idol `{}`", args.idol);
            process::exit(2);
        }
    };
    let account_bonus = if args.no_account_bonus {
        AccountBonus::none()
    } else {
        AccountBonus::live_default()
    };
    let preset = if let Some(spec) = &args.compare_formation {
        let Some((sup, mem)) = spec.split_once(':') else {
            eprintln!("--compare-formation expects owned support IDs : memory indices");
            process::exit(2);
        };
        let ids: Vec<_> = sup.split_terminator(',').map(|x| x.trim().to_owned()).collect();
        let indices: Vec<u32> = mem.split_terminator(',').map(|x| {
            x.trim().parse().unwrap_or_else(|_| {
                eprintln!("invalid memory index {x}");
                process::exit(2);
            })
        }).collect();
        let lo = candidates(env, cats, &inv, &info.plan)
            .comparison_loadout_with_account(cats, &info.plan, &ids, &indices, rental.as_ref(), account_bonus)
            .unwrap_or_else(|e| {
                eprintln!("comparison formation: {e}");
                process::exit(2);
            });
        (spec.clone(), lo)
    } else if args.preset_explicit {
        match args.preset {
            SupportPreset::AgitatoLive => ("agitato-live".to_string(), SupportLoadout::agitato_live_preset()),
            SupportPreset::Default => ("default".to_string(), SupportLoadout::for_idol(info)),
        }
    } else {
        ("agitato-live".to_string(), SupportLoadout::agitato_live_preset())
    };
    let opts = SearchOptions {
        first_rung_runs: args.first_rung.max(2),
        rungs: args.rungs.max(1),
        swap_rounds: args.swap_rounds,
        final_runs: args.final_runs.max(2),
        seed0: args.seed,
        workers: args.workers,
        search_deals: args.search_deals.max(1),
        confirm_runs: args.confirm_runs,
        rental,
        account_bonus,
        ..SearchOptions::default()
    };
    if args.noise_study {
        let (sup, mem) = args.noise_base.split_once(':').unwrap_or((args.noise_base.as_str(), ""));
        let sup: Vec<String> = sup.split(',').filter(|x| !x.is_empty()).map(String::from).collect();
        let mem: Vec<u32> = mem.split(',').filter_map(|x| x.trim().parse().ok()).collect();
        let t0 = std::time::Instant::now();
        match noise_study(env, &inv, base, model, (&sup, &mem), args.runs, args.noise_swaps, &opts) {
            Ok(rows) => {
                eprintln!("=== CRN noise study: {} seeds, search deals {} ===", args.runs, opts.search_deals);
                eprintln!("{:<44} {:>9} {:>10} {:>12}", "variant", "mean Δ", "paired SD", "unpaired SD");
                for r in &rows {
                    eprintln!(
                        "{:<44} {:>+9.0} {:>10.0} {:>12.0}",
                        r.label, r.mean_delta, r.paired_sd, r.unpaired_sd
                    );
                }
                eprintln!("{:.0}s", t0.elapsed().as_secs_f64());
                println!("{}", serde_json::to_string_pretty(&rows).expect("rows serialize"));
            }
            Err(e) => {
                eprintln!("noise study error: {e}");
                process::exit(1);
            }
        }
        return;
    }
    let search = if args.slow_loadout { search_loadout } else { fast_search_loadout };
    let report = match search(env, &inv, base, model, preset, opts) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("search error: {e}");
            process::exit(1);
        }
    };
    print_search_summary(&report);
    let json = serde_json::to_string_pretty(&report).expect("report serializes");
    match &args.out {
        Some(p) => {
            if let Err(e) = std::fs::write(p, json) {
                eprintln!("error writing {}: {e}", p.display());
                process::exit(1);
            }
            eprintln!("report → {}", p.display());
        }
        None => println!("{json}"),
    }
}

fn print_search_summary(r: &SearchReport) {
    eprintln!("=== Loadout search: {} ({}) ===", r.idol, r.plan);
    eprintln!(
        "Candidates: {} / {} support cards, {} / {} memories ({} rejected)",
        r.candidates.supports.len(),
        r.candidates.supports_total,
        r.candidates.memories.len(),
        r.candidates.memories_total,
        r.candidates.rejected.len()
    );
    for x in &r.candidates.rejected {
        eprintln!("  rejected {} {}: {}", x.kind, x.label, x.reason);
    }
    for st in &r.steps {
        eprintln!(
            "  {} ({} candidates) → {}",
            st.step,
            st.candidates,
            st.chosen.as_deref().unwrap_or("(keep)")
        );
        for (lbl, d, se, n) in st.top.iter().take(3) {
            eprintln!("      {lbl}: {d:+.0} ± {se:.0} ({n} seeds)");
        }
        for (lbl, c) in &st.confirms {
            eprintln!(
                "      fresh seeds: {lbl} − incumbent {:+.0} ± {:.0} ({} seeds, W/T/L {}/{}/{})",
                c.mean, c.se, c.runs, c.wins, c.ties, c.losses
            );
        }
    }
    eprintln!("Winner (preset slot {}):", r.preset_slot);
    for s in &r.supports {
        eprintln!("  support {} {} [{} {} {}] Lv{}", s.id, s.name, s.rarity, s.kind, s.plan, s.level);
    }
    if let Some(s) = &r.rental_support {
        eprintln!("  rental  {} {} Lv{}", s.id, s.name, s.level);
    }
    for m in &r.memories {
        eprintln!(
            "  memory #{} {} [{}] card={}",
            m.idx,
            m.idol_name.as_deref().unwrap_or(""),
            m.plan,
            m.card.as_ref().map(|c| c.name.as_str()).unwrap_or("-")
        );
    }
    let e = &r.expected;
    let p = &r.preset_expected;
    eprintln!(
        "評価値 winner mean {:.0} ± {:.0} | p10 {:.0} p50 {:.0} p90 {:.0} | midterm {:.0}% final {:.0}%",
        e.mean, e.se, e.p10, e.p50, e.p90, e.midterm_pass * 100.0, e.final_pass * 100.0
    );
    eprintln!(
        "評価値 {} mean {:.0} ± {:.0} | p10 {:.0} p50 {:.0} p90 {:.0}",
        r.preset_label, p.mean, p.se, p.p10, p.p50, p.p90
    );
    for (lbl, x) in [("winner", e), (r.preset_label.as_str(), p)] {
        eprintln!(
            "  {lbl}: final pass {:.0}% | final score {:.0} | stats Vo {:.0} / Da {:.0} / Vi {:.0} (sum {:.0}) | deck {:.1}",
            x.final_pass * 100.0,
            x.mean_final_score,
            x.mean_stats[0],
            x.mean_stats[1],
            x.mean_stats[2],
            x.mean_stat_sum,
            x.mean_deck_size
        );
    }
    eprintln!(
        "Sanity: SP-rate cards Vo/Da/Vi {:?} (+{:.1}/{:.1}/{:.1}%), human memory cards (candidate, chosen): {:?}",
        r.sanity.sp_rate_cards,
        r.sanity.sp_rate_pct[0],
        r.sanity.sp_rate_pct[1],
        r.sanity.sp_rate_pct[2],
        r.sanity.human_memory_cards
    );
    let d = &r.delta_vs_preset;
    eprintln!(
        "Paired Δ vs {}: {:+.0} ± {:.0} (W/T/L {}/{}/{}, {} runs)",
        r.preset_label, d.mean, d.se, d.wins, d.ties, d.losses, d.runs
    );
    if r.swaps.is_empty() {
        eprintln!("No swap accepted: the winner is the forward-selection formation");
    } else {
        let q = &r.pre_swap_expected;
        let d = &r.delta_vs_pre_swap;
        let dp = &r.pre_swap_delta_vs_preset;
        eprintln!("Swaps: {}", r.swaps.join("; "));
        eprintln!(
            "評価値 pre-swap mean {:.0} ± {:.0} | final {:.0}% | winner − pre-swap {:+.0} ± {:.0} (W/T/L {}/{}/{}) | pre-swap − {} {:+.0} ± {:.0}",
            q.mean, q.se, q.final_pass * 100.0, d.mean, d.se, d.wins, d.ties, d.losses, r.preset_label, dp.mean, dp.se
        );
    }
    eprintln!("Card acquisition without memory cards (P offered by W9 / W17, P in deck by W17):");
    for row in r.acquisition.iter().take(16) {
        eprintln!(
            "  {}{} [{}{}{}] offered {:.0}% / {:.0}%, acquired {:.0}%{}",
            if row.in_winner_memories { "*" } else { " " },
            row.card,
            row.rarity,
            if row.once { ", once" } else { "" },
            if row.offer_pool { "" } else { ", not in offer pool" },
            row.p_offered.get(&9).copied().unwrap_or(0.0) * 100.0,
            row.p_offered.get(&17).copied().unwrap_or(0.0) * 100.0,
            row.p_acquired.get(&17).copied().unwrap_or(0.0) * 100.0,
            if row.memory_candidates.is_empty() {
                String::new()
            } else {
                format!(" (memories {:?})", row.memory_candidates)
            }
        );
    }
    eprintln!(
        "Runs: {} search + {} final in {:.0}s",
        r.search_runs, r.final_runs, r.elapsed_secs
    );
}
