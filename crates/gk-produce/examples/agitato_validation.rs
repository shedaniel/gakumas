//! One independent second-formation start, or its exact configuration. See docs/setup.md.
use gk_exam::DistillModel;
use gk_produce::{
    formation,
    sim::{
        early_shop::{run, Policy},
        ProduceSimEnv, RewardPolicy,
    },
};
use std::{env, path::PathBuf};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args().skip(1);
    let arm = args.next().ok_or("expected arm")?;
    let policy = match arm.as_str() {
        "Current" | "Evaluation" => Policy::Current,
        "Cheapest" => Policy::Cheapest,
        "Projected" => Policy::Projected,
        _ => return Err("unknown shop policy".into()),
    };
    let request = args.next().ok_or("expected config or seed")?;
    if args.next().is_some() {
        return Err("unexpected argument".into());
    }
    let data = env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules")?;
    if game.customs.is_none() || game.offer_pool.is_none() || game.catalogs.is_none() {
        return Err("incomplete master data".into());
    }
    let mut config = formation::second(&game)?;
    config.rank_by_evaluation = arm == "Evaluation";
    config.reward_policy = RewardPolicy::Observed;
    config.offer_rerolls = 5;
    config.deals = 2;
    config.lesson_rollouts = Some(8);
    config.exam_rollouts = Some(128);
    config.inner_workers = 1;
    config.record_trace = true;
    if config.legacy_mechanics
        || config
            .opening_deck
            .as_ref()
            .is_none_or(|cards| cards.is_empty() || cards.iter().any(|c| c == "眠気"))
    {
        return Err("expected reconciled mechanics and the archived opening deck".into());
    }
    if request == "config" {
        println!("{}", serde_json::to_string(&config)?);
        return Ok(());
    }
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let report = run(
        &game,
        &config,
        Some(&model),
        request.parse()?,
        policy,
        false,
    )?;
    println!("{}", serde_json::to_string(&report)?);
    Ok(())
}
