//! Matched-seed midterm reward sensitivity on the December 12 Agitato formation proxy.
//! Run from the repository root. See docs/setup.md for inputs and limits.
use std::{env, path::PathBuf, time::Instant};

use gk_exam::DistillModel;
use gk_produce::loadout::{InvSupport, LoadoutSpec, build_loadout, resolve_support};
use gk_produce::sim::{ChallengeLoadout, ProduceSimConfig, ProduceSimEnv, simulate_produce_run};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let data = env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules")?;
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let catalogs = game
        .catalogs
        .as_ref()
        .ok_or("missing support and memory catalogs")?;
    let config = ProduceSimConfig::default();
    let info = game
        .master
        .idol_plan(&config.idol)
        .ok_or("missing Agitato")?;
    let mut formation = LoadoutSpec::default();
    // Five named slots in the setup, levels and limit breaks from the dated inventory.
    for (number, level, lb) in [
        (111, 40, 0),
        (7, 40, 0),
        (25, 40, 0),
        (70, 40, 0),
        (17, 50, 2),
    ] {
        let inv = InvSupport {
            id: Some(format!("s_card-3-{number:04}")),
            level: Some(level),
            limit_break: Some(lb),
            ..Default::default()
        };
        let owned = resolve_support(catalogs, &inv).ok_or("support missing")?;
        eprintln!("{} Lv{} LB{}", owned.name, owned.level, lb);
        formation.supports.push(owned);
    }
    let mut support = build_loadout(catalogs, &formation, &info.plan)?;
    support.bonus_max_stamina = 45 - info.stamina;
    support.initial_p_points = 110 - game.master.scenario.settings.initial_produce_point;
    support.initial_stats.vo = 140 - info.base_stats.vo;
    support.initial_stats.vi = 323 - info.base_stats.vi;
    // W1 Da OCR read 3186, beyond the cap. Leave the five-support estimate intact.
    // Plausible memory cards from observed hands, NOT verified memory identities or enchants.
    support.memory_cards = vec!["存在感+".into()];
    support.memory_cards_after_midterm =
        ["至高のエンタメ+", "シュプレヒコール+", "国民的アイドル+"]
            .map(String::from)
            .to_vec();
    let challenge = ChallengeLoadout::from_items(
        [
            "メイクアップミラー",
            "はつぼし手鏡（紫）",
            "初星名刺ケース（橙）",
        ]
        .map(String::from)
        .to_vec(),
        info,
    );
    let config = ProduceSimConfig {
        support: Some(support),
        challenge: Some(challenge),
        // Preserve the original comparison's action set.
        reward_policy: gk_produce::sim::RewardPolicy::Legacy,
        deals: 32,
        exam_rollouts: Some(128),
        lesson_rollouts: Some(48),
        record_trace: true,
        ..config
    };
    let seed = env::args()
        .nth(1)
        .unwrap_or_else(|| "12080000".into())
        .parse::<u64>()?;
    let mut mid = None;
    for item in ["ガラスはつみ（橙）", "はつぼしメダル（橙）"] {
        let cfg = ProduceSimConfig {
            midterm_item: Some(item.to_string()),
            ..config.clone()
        };
        let start = Instant::now();
        let run = simulate_produce_run(&game, &cfg, Some(&model), seed)?;
        let observed = (run.midterm_score, run.midterm_rank);
        if let Some(baseline) = mid {
            assert_eq!(
                observed, baseline,
                "choice of midterm reward changed earlier exam"
            );
        }
        mid = Some(observed);
        eprintln!(
            "seed={seed} item={item} {:?} mid={observed:?} final=({}, {}) grade={} {}",
            start.elapsed(),
            run.final_score,
            run.final_rank,
            run.eval_score,
            run.grade
        );
        println!("{}", serde_json::to_string(&run)?);
        if run.midterm_rank > 3 {
            eprintln!("Failed midterm. No reward comparison possible with this seed.");
            break;
        }
    }
    Ok(())
}
