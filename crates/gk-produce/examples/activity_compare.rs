//! One second-formation decision. Sample independently of the observed world.
use gk_exam::DistillModel;
use gk_produce::{formation, sim::activity, ProduceSimEnv};
use std::{env, path::PathBuf, time::Instant};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let data = env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules")?;
    let model = DistillModel::load(data.join("models/q_v2.npz"))?;
    let mut args = env::args().skip(1);
    let week = args.next().ok_or("missing week")?.parse()?;
    let run_seed = args.next().ok_or("missing run seed")?.parse()?;
    let sample_seed = args
        .next()
        .ok_or("missing independent sample seed")?
        .parse()?;
    let repeats = args.next().ok_or("missing repeat count")?.parse()?;
    if args.next().is_some() {
        return Err("expected WEEK RUN_SEED SAMPLE_SEED REPEATS".into());
    }
    let mut cfg = formation::second(&game)?;
    cfg.deals = 2;
    cfg.exam_rollouts = Some(128);
    cfg.lesson_rollouts = Some(8);
    cfg.inner_workers = 1;
    let start = Instant::now();
    let result = activity::audit(
        &game,
        &cfg,
        Some(&model),
        run_seed,
        week,
        sample_seed,
        repeats,
    )?;
    println!(
        "{}",
        serde_json::json!({
            "week": week, "run_seed": run_seed, "sample_seed": sample_seed, "repeats": repeats,
            "seconds": start.elapsed().as_secs_f64(), "comparison": result,
        })
    );
    Ok(())
}
