//! Offline, no-spend formation comparison. Emits one JSON row per arm and stage.
use gk_exam::DistillModel;
use gk_produce::{
    formation::{inferred_memories, second, with_account},
    loadout::{resolve_support, InvSupport, Inventory},
    loadout_search::{candidates, eval_stats, paired_delta, run_jobs},
    sim::{ProduceRunResult, ProduceSimEnv},
};
use serde_json::json;
use std::{env, path::PathBuf, sync::Arc};

#[derive(serde::Deserialize)]
struct Slots {
    supports: [InvSupport; 5],
    rental: InvSupport,
    memories: [u32; 4],
}

// Independent ranges fixed before screening. Each arm uses the same starts.
const SCREEN: std::ops::Range<u64> = 13_711_000..13_711_008;
const HOLDOUT: std::ops::Range<u64> = 13_720_000..13_720_048;

fn ss_plus(run: &ProduceRunResult) -> bool {
    run.failed_week.is_none() && run.eval_score >= 18_000
}

#[derive(serde::Deserialize)]
struct Entry {
    seed_start: u64,
    supports: [String; 5],
    memories: [u32; 4],
    rental: String,
    evaluation: Vec<f64>,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let data = env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let game = ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules"))?;
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let mut cfg = second(&game)?;
    cfg.record_trace = true;
    cfg.deals = 2;
    cfg.lesson_rollouts = Some(8);
    cfg.exam_rollouts = Some(128);
    let cats = game.catalogs.as_ref().ok_or("missing catalogs")?;
    let plan = &game.master.idol_plan(&cfg.idol).ok_or("unknown idol")?.plan;
    let inv = Inventory::load(data.join("inventory"))?;
    let mut pool = candidates(&game, cats, &inv, plan);
    if (pool.supports_total, pool.memories_total) != (99, 177)
        || inv.supports.scraped_at.as_deref() != Some("2026-12-12T12:27:27+0900")
        || inv.memories.scraped_at.as_deref() != Some("2026-12-12T12:39:30+0900")
    {
        return Err("expected the December 12 inventory".into());
    }
    for m in inferred_memories()? {
        let slot = pool
            .memories
            .iter_mut()
            .find(|v| v.idx == m.idx)
            .ok_or("memory missing")?;
        if slot.card != m.card {
            return Err("archived memory card or phase mismatch".into());
        }
        *slot = m;
    }
    let slots: Slots = serde_json::from_str(include_str!("../fixtures/agitato/second.json"))?;
    let rental = resolve_support(cats, &slots.rental).ok_or("rental missing")?;
    pool.supports.retain(|s| s.id != rental.id);
    if (pool.supports.len(), pool.memories.len()) != (63, 58) {
        return Err("unexpected eligible inventory".into());
    }
    let current = slots.supports.map(|s| s.id.unwrap());
    let mut dance = current.clone();
    dance[4] = "s_card-3-0017".into();
    let mut visual = current.clone();
    visual[2] = "s_card-2-0000".into();
    let early = [174, 4, 172, 81];
    let arms = [
        ("current", &current, slots.memories),
        ("early", &current, early),
        ("early_performance", &current, [174, 4, 172, 46]),
        ("early_soul", &current, [174, 4, 172, 56]),
        ("saved_memories", &current, [174, 172, 56, 82]),
        ("dance", &dance, slots.memories),
        ("dance_early", &dance, early),
        ("visual", &visual, slots.memories),
        ("visual_early", &visual, early),
    ];
    // Keep the original lineup commands. All policy arms use the verified
    // Dance + early memory lineup and exactly the same ordinary shop policy.
    if let Some(arm) = env::args().nth(1).filter(|s| {
        matches!(
            s.as_str(),
            "current" | "dance_early" | "Control" | "Weekly" | "Deck" | "Combined"
        )
    }) {
        let formation = if arm == "current" {
            "current"
        } else {
            "dance_early"
        };
        let (_, ids, memories) = arms.iter().find(|(n, _, _)| *n == formation).unwrap();
        cfg.plan_activities = matches!(arm.as_str(), "Weekly" | "Combined");
        cfg.plan_deck = matches!(arm.as_str(), "Deck" | "Combined");
        let s = with_account(pool.comparison_loadout(cats, plan, *ids, memories, Some(&rental))?);
        cfg.support = Some(s);
        let request = env::args().nth(2).ok_or("expected config or seed")?;
        if request == "config" {
            println!("{}", serde_json::to_string(&cfg)?);
        } else {
            use gk_produce::sim::early_shop::{run, Policy};
            let report = run(
                &game,
                &cfg,
                Some(&model),
                request.parse()?,
                Policy::Current,
                false,
            )?;
            println!("{}", serde_json::to_string(&report)?);
        }
        return Ok(());
    }
    // Check all threshold crossings separately against the campaign pass flags.
    if let Some(path) = env::args_os().nth(1) {
        let mut jobs = Vec::new();
        let mut expected = Vec::new();
        for line in std::fs::read_to_string(path)?.lines() {
            let row: Entry = serde_json::from_str(line)?;
            if row.rental != rental.id {
                return Err("rental mismatch".into());
            }
            let s = Arc::new(with_account(pool.comparison_loadout(
                cats,
                plan,
                &row.supports,
                &row.memories,
                Some(&rental),
            )?));
            for (j, score) in row.evaluation.into_iter().enumerate() {
                if score >= 18_000. {
                    jobs.push((s.clone(), row.seed_start + j as u64));
                    expected.push(score);
                }
            }
        }
        if jobs.is_empty() {
            return Err("no threshold crossings to verify".into());
        }
        for (run, score) in run_jobs(&game, &cfg, Some(&model), &jobs, 2)?
            .iter()
            .zip(expected)
        {
            if run.eval_score as f64 != score || !ss_plus(run) {
                return Err(format!("threshold replay mismatch on {}", run.seed).into());
            }
        }
        eprintln!("Verified {} passing SS+ results", jobs.len());
        return Ok(());
    }
    let mut best = (i64::MIN, 0);
    for (stage, seeds) in [("screen", SCREEN), ("holdout", HOLDOUT)] {
        let mut baseline = Vec::new();
        let mut baseline_ss = Vec::new();
        for (i, (label, ids, memories)) in arms.iter().enumerate() {
            if stage == "holdout" && i != 0 && i != best.1 {
                continue;
            }
            let s =
                with_account(pool.comparison_loadout(cats, plan, *ids, memories, Some(&rental))?);
            if i == 0 && Some(&s) != cfg.support.as_ref() {
                return Err("control failed to reconstruct archived opening".into());
            }
            let support = Arc::new(s);
            let jobs: Vec<_> = seeds.clone().map(|seed| (support.clone(), seed)).collect();
            let runs = run_jobs(&game, &cfg, Some(&model), &jobs, 2)?;
            let total = runs.iter().map(|r| i64::from(r.eval_score)).sum::<i64>();
            if stage == "screen" && i != 0 && total > best.0 {
                best = (total, i);
            }
            let values: Vec<_> = runs.iter().map(|r| r.eval_score as f64).collect();
            let ss: Vec<_> = runs
                .iter()
                .map(|r| if ss_plus(r) { 1. } else { 0. })
                .collect();
            if i == 0 {
                baseline = values.clone();
                baseline_ss = ss.clone();
            }
            let stats = eval_stats(&runs);
            eprintln!(
                "{stage} {label} mean {:.1} SS+ {}/{}",
                stats.mean,
                ss.iter().sum::<f64>(),
                runs.len()
            );
            println!(
                "{}",
                json!({"stage":stage,"arm":label,"supports":ids,"rental":rental.id,"memories":memories,
                "seed_start":seeds.start,"evaluation":values,"stats":stats,
                "paired_eval":paired_delta(&values,&baseline),"paired_ss_plus":paired_delta(&ss,&baseline_ss)})
            );
        }
    }
    Ok(())
}
