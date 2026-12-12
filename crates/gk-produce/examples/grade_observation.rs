//! Audit one Legend result from the last schedule and both observed exam rankings.
use gk_produce::rating::{apply_exam_rank_stat_bonus, eval_legend};
use serde::Deserialize;
use serde_json::json;
use std::io;

#[derive(Deserialize)]
struct Exam {
    score: i64,
    rank: u8,
}

#[derive(Deserialize)]
struct Observation {
    pre_final_stats: [i32; 3],
    midterm: Exam,
    final_exam: Exam,
    evaluation: i32,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let obs: Observation = serde_json::from_reader(io::stdin().lock())?;
    let f = obs.final_exam;
    let m = obs.midterm;
    // The last schedule already reflects any midterm rewards.
    let post = apply_exam_rank_stat_bonus(obs.pre_final_stats, 0, f.rank);
    let calc = eval_legend(post, m.score, m.rank, f.score, f.rank);
    println!(
        "{}",
        json!({
            "estimated_post_final": calc,
            "estimated_grade": calc.grade(),
            "observed_evaluation": obs.evaluation,
            "observed_minus_estimate": obs.evaluation - calc.total,
        })
    );
    Ok(())
}
