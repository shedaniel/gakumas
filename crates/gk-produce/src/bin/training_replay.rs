//! Offline training evaluator. Reads a normalized stage and explicit menu limits.
use gk_exam::DistillModel;
use gk_produce::{
    sim::training, ChallengeLoadout, ProduceSimEnv, ProduceStageSpec, RolloutOptions,
};
use serde::Deserialize;
use std::path::PathBuf;

#[derive(Deserialize)]
struct Input {
    stage: ProduceStageSpec,
    challenge_items: Vec<String>,
    request: training::Request,
    options: RolloutOptions,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let data = PathBuf::from(std::env::var("GK_DATA")?);
    let env = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules")?;
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let mut input: Input = serde_json::from_reader(std::io::stdin().lock())?;
    input.stage.challenge = Some(ChallengeLoadout::from_items(
        input.challenge_items,
        &Default::default(),
    ));
    let result = training::evaluate(
        &env,
        &input.stage,
        &input.request,
        input.options,
        Some(&model),
    )?;
    serde_json::to_writer(std::io::stdout().lock(), &result)?;
    Ok(())
}
