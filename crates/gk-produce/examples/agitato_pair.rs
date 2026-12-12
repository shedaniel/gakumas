//! Matched-seed midterm reward sensitivity on the December 12 Agitato formation proxy.
//! Run from the repository root. See docs/setup.md for inputs and limits.
use std::{env, path::PathBuf, time::Instant};

use gk_exam::DistillModel;
use gk_produce::loadout::{build_loadout, resolve_support, InvSupport, LoadoutSpec};
use gk_produce::sim::{simulate_produce_run, ChallengeLoadout, ProduceSimConfig, ProduceSimEnv};

#[derive(serde::Deserialize)]
struct RecordedSetup {
    rental: InvSupport,
    week_one_stats: [i32; 3],
    max_stamina: i32,
    p_points: i32,
    confirmed_memory_cards: Vec<String>,
}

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
    let seed = env::args()
        .nth(1)
        .unwrap_or_else(|| "12080000".into())
        .parse::<u64>()?;
    if let Some(flag) = env::args().nth(2) {
        if flag != "--rental-range" {
            return Err(format!("unexpected argument {flag}").into());
        }
        let observed: RecordedSetup = serde_json::from_reader(std::io::stdin())?;
        // Replay confirmed inputs. The two corners vary only an unresolved
        // rental's level and corresponding limit break, never the RNG seed.
        for (level, lb) in [(40, 0), (60, 4)] {
            let mut selected = formation.clone();
            let rental = InvSupport {
                level: Some(level),
                limit_break: Some(lb),
                ..observed.rental.clone()
            };
            let card = resolve_support(catalogs, &rental).ok_or("rental missing")?;
            if card.level != level {
                return Err("unexpected rental level cap".into());
            }
            eprintln!("Rental {} Lv{} LB{}", card.name, level, lb);
            selected.supports.push(card);
            let mut loadout = build_loadout(catalogs, &selected, &info.plan)?;
            loadout.bonus_max_stamina = observed.max_stamina - info.stamina;
            loadout.initial_p_points =
                observed.p_points - game.master.scenario.settings.initial_produce_point;
            let [vo, da, vi] = observed.week_one_stats;
            loadout.initial_stats.vo = vo - info.base_stats.vo;
            loadout.initial_stats.da = da - info.base_stats.da;
            loadout.initial_stats.vi = vi - info.base_stats.vi;
            loadout.memory_cards = observed.confirmed_memory_cards.clone();
            let cfg = ProduceSimConfig {
                support: Some(loadout),
                challenge: Some(challenge.clone()),
                midterm_item: Some("ガラスはつみ（橙）".into()),
                deals: 8,
                exam_rollouts: Some(128),
                lesson_rollouts: Some(16),
                record_trace: true,
                ..config.clone()
            };
            let start = Instant::now();
            let run = simulate_produce_run(&game, &cfg, Some(&model), seed)?;
            eprintln!(
                "seed={seed} level={level} {:?} evaluation={}",
                start.elapsed(),
                run.eval_score
            );
            println!("{}", serde_json::to_string(&run)?);
        }
        return Ok(());
    }
    let mut support = build_loadout(catalogs, &formation, &info.plan)?;
    support.bonus_max_stamina = 45 - info.stamina;
    support.initial_p_points = 110 - game.master.scenario.settings.initial_produce_point;
    support.initial_stats.vo = 140 - info.base_stats.vo;
    support.initial_stats.vi = 323 - info.base_stats.vi;
    // Preserve the original control from before the W1 Da audit.
    // Plausible memory cards from observed hands, NOT verified memory identities or enchants.
    support.memory_cards = vec!["存在感+".into()];
    support.memory_cards_after_midterm =
        ["至高のエンタメ+", "シュプレヒコール+", "国民的アイドル+"]
            .map(String::from)
            .to_vec();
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
