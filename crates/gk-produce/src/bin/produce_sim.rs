//! CLI benchmark for the 18-week **定期公演『初』 レジェンド** Produce Emulator.

use std::env;
use std::path::{Path, PathBuf};
use std::process;

use gk_exam::DistillModel;
use gk_produce::rating::PRODUCE_GRADE_THRESHOLDS;
use gk_produce::sim::{
    ChallengeLoadout, ProduceSimConfig, ProduceSimEnv, run_batch,
};

struct CliArgs {
    idol: String,
    runs: usize,
    deals: usize,
    seed: u64,
    workers: usize,
    model_path: Option<PathBuf>,
    data_dir: Option<PathBuf>,
    rules_dir: Option<PathBuf>,
    trace: bool,
    no_challenge_items: bool,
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
    --trace                  Print the 18-week trace for run 0
    --no-challenge-items     Disable +90 Challenge P-items (ablation mode)
    -h, --help               Show this help"
    );
}

fn parse_args() -> Result<CliArgs, String> {
    let mut cfg = CliArgs {
        idol: "葛城リーリヤ【Agitato】".to_string(),
        runs: 50,
        deals: 8,
        seed: 42,
        workers: 0,
        model_path: None,
        data_dir: None,
        rules_dir: None,
        trace: false,
        no_challenge_items: false,
    };

    let args: Vec<String> = env::args().skip(1).collect();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "-h" | "--help" => {
                print_help();
                process::exit(0);
            }
            "--trace" => cfg.trace = true,
            "--no-challenge-items" => cfg.no_challenge_items = true,
            flag @ ("--idol" | "--runs" | "--deals" | "--seed" | "--workers" | "--model"
            | "--data-dir" | "--rules-dir") => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| format!("missing value for {flag}"))?;
                match flag {
                    "--idol" => cfg.idol = val.clone(),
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
                    _ => unreachable!(),
                }
            }
            other => return Err(format!("unknown argument `{other}` (use --help)")),
        }
        i += 1;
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

    let cfg = ProduceSimConfig {
        idol: args.idol.clone(),
        challenge: if args.no_challenge_items {
            Some(ChallengeLoadout::disabled())
        } else {
            None
        },
        deals: args.deals.max(1),
        record_trace: args.trace,
        ..ProduceSimConfig::default()
    };

    let (results, summary) = match run_batch(
        &env,
        &cfg,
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

    let policy_label = match (&model, &model_path) {
        (Some(_), Some(p)) => format!("Distilled ({})", p.display()),
        _ => "Heuristic".to_string(),
    };
    let challenge_label = if args.no_challenge_items {
        "DISABLED (+0 lesson cap, 1.00x rivals)".to_string()
    } else if let Some(info) = env.master.idol_plan(&args.idol) {
        let ch = ChallengeLoadout::recommended_for(info);
        format!(
            "{} (+{} lesson cap, {:.2}x rivals)",
            ch.items.join(" + "),
            ch.lesson_limit_up,
            ch.rival_score_mult
        )
    } else {
        "enabled".to_string()
    };

    println!("=== 初 レジェンド Produce Simulator ===");
    println!("Idol:      {}", results.first().map(|r| r.idol.as_str()).unwrap_or(&args.idol));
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

    println!();
    print!("Grades:    ");
    let mut first = true;
    for &(_, label) in PRODUCE_GRADE_THRESHOLDS.iter().rev() {
        if let Some(&cnt) = summary.grade_counts.get(label) {
            if !first {
                print!(" | ");
            }
            print!("{label}: {cnt}");
            first = false;
        }
    }
    println!();

    if args.trace {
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
}
