//! Second Agitato formation proxy. The forecast never sees the realized world seed.
use gk_exam::DistillModel;
use gk_produce::{
    formation,
    sim::early_shop::{run, Policy},
    ProduceSimEnv,
};
use std::{env, path::PathBuf};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let data = env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules")?;
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let mut cfg = formation::second(&game)?;
    let deck = cfg.opening_deck.as_ref().ok_or("missing opening deck")?;
    if deck.len() != 7 || deck.iter().any(|c| c == "眠気") || cfg.legacy_mechanics {
        return Err("expected the corrected second opening".into());
    }
    cfg.deals = 2;
    cfg.exam_rollouts = Some(128);
    cfg.lesson_rollouts = Some(8);
    cfg.record_trace = true;
    cfg.midterm_item = None;
    let mut args = env::args().skip(1);
    let mode = args.next().ok_or("missing mode")?;
    if mode == "snapshot" {
        use gk_produce::sim::early_shop::future_deck::{evaluate, Design, Observation};
        let obs: Observation = serde_json::from_reader(std::io::stdin())?;
        let repeats = args.next().ok_or("missing repeats")?.parse()?;
        let comparison = evaluate(
            &game,
            &cfg,
            Some(&model),
            &obs,
            Design {
                repeats,
                ..Design::default()
            },
        )?;
        println!("{}", serde_json::to_string(&comparison)?);
        return Ok(());
    }
    let first = args.next().ok_or("missing seed")?.parse::<u64>()?;
    let starts = args.next().ok_or("missing starts")?.parse::<u64>()?;
    let policies: &[Policy] = match mode.as_str() {
        "controls" => &[Policy::Current, Policy::Cheapest, Policy::Forecast],
        "projected" => &[Policy::Projected],
        _ => return Err("unknown mode".into()),
    };
    for seed in first..first.checked_add(starts).ok_or("seed overflow")? {
        let mut runs = vec![];
        for &policy in policies {
            let report = run(&game, &cfg, Some(&model), seed, policy, seed % 4 == 3)?;
            eprintln!(
                "{seed} {policy:?} {} {:.2}s",
                report.run.eval_score, report.seconds
            );
            runs.push(report);
        }
        println!("{}", serde_json::to_string(&runs)?);
    }
    Ok(())
}
