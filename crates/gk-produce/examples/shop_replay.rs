//! Read an archived W5 checkpoint from stdin. No game, network or account input.
use gk_exam::DistillModel;
use gk_produce::loadout::InvSupport;
use gk_produce::sim::ProduceSimEnv;
use gk_produce::sim::shop_replay::{Checkpoint, Pricing, replay};
use std::{env, path::PathBuf};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let data = env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules")?;
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let capture: Checkpoint = serde_json::from_reader(std::io::stdin())?;
    let deals = env::args()
        .nth(1)
        .unwrap_or_else(|| "32".into())
        .parse::<usize>()?;
    let seed = env::args()
        .nth(2)
        .unwrap_or_else(|| "12170000".into())
        .parse::<u64>()?;
    if deals == 0 {
        return Err("deals must be positive".into());
    }
    let card = |id, level, lb| InvSupport {
        id: Some(format!("s_card-3-{id:04}")),
        level: Some(level),
        limit_break: lb,
        ..Default::default()
    };
    for (label, supports) in [
        ("owned_0070", vec![card(70, 40, Some(0))]),
        (
            "historical_effects_only",
            vec![
                card(27, 60, Some(4)),
                card(69, 45, None),
                card(64, 60, Some(4)),
            ],
        ),
    ] {
        for mode in [
            Pricing::InventoryOnly,
            Pricing::ExchangeOnly,
            Pricing::ExchangeAndAcquisition,
        ] {
            let receipt = replay(&game, &capture, &supports, mode, deals, seed, Some(&model))?;
            println!(
                "{}",
                serde_json::json!({"case":label,"seed":seed,"deals":deals,"receipt":receipt})
            );
        }
    }
    Ok(())
}
