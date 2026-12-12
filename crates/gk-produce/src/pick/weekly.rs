//! Week-entry estimate of the final Legend evaluation. Unlike a card-specific
//! forecast, this must work before any reliable deck or exam result exists.
use super::{
    STAT_PLAN_DEFAULT_SP_RATE, STAT_PLAN_FINAL_K, STAT_PLAN_MIDTERM_K, STAT_PLAN_RIVAL_MULT_FINAL,
    STAT_PLAN_RIVAL_MULT_MIDTERM, StatPlanInputs, StatPlanner,
};
use crate::{
    master::{LEGEND_FINAL_WEEK, LEGEND_MIDTERM_WEEK, LEGEND_STAT_CAP, ProduceMaster, StatMap},
    rating::{apply_exam_rank_stat_bonus, eval_legend, midterm_rank_stat_bonus},
    sim::{ChallengeLoadout, ChallengeTriggers, rank_against_rivals},
};
use gk_exam::{Rng, quantile_sorted};
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Deserialize)]
pub struct Midterm {
    pub midterm_score: i64,
    pub midterm_rank: u8,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Observation {
    pub idol: String,
    pub week: u32,
    pub stats: StatMap,
    pub before_midterm: Option<StatMap>,
    pub midterm: Option<Midterm>,
    pub growth_pct: Option<StatMap>,
    #[serde(default)]
    pub challenge_items: Vec<String>,
    #[serde(default)]
    pub challenge_triggers: ChallengeTriggers,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Distribution {
    pub mean: f64,
    pub p10: f64,
    pub p90: f64,
    pub n: usize,
    pub midterm_failures: usize,
    pub effective_stats: [i32; 3],
    pub assumptions: Vec<&'static str>,
}

fn valid(stats: StatMap) -> bool {
    stats
        .as_array()
        .iter()
        .all(|x| (1.0..=LEGEND_STAT_CAP as f64).contains(x))
}

/// Select the allocation using expected value before any of the sampled
/// exam outcomes. Only a revealed midterm placement can change later plans.
fn allocation(planner: &StatPlanner, start: [f64; 3]) -> [f64; 3] {
    let mut remaining = planner.clone();
    remaining.pre.clear();
    StatPlanner::sums(&planner.pre)
        .into_iter()
        .map(|gain| planner.add_capped(start, gain))
        .map(|s| (s, remaining.value(s)))
        .max_by(|a, b| a.1.total_cmp(&b.1))
        .map_or(start, |p| p.0)
}

pub fn project(master: &ProduceMaster, obs: &Observation) -> Option<Distribution> {
    if master.midterm_week() != LEGEND_MIDTERM_WEEK
        || master.final_week() != LEGEND_FINAL_WEEK
        || !(1..=master.final_week()).contains(&obs.week)
        || !valid(obs.stats)
        || (obs.week > master.midterm_week()) != obs.midterm.is_some()
    {
        return None;
    }
    let idol = master.idol_plan(&obs.idol)?;
    if obs.idol != idol.id && obs.idol != idol.full_name {
        return None;
    }
    let mut notes = vec!["stat_planner", "expected_sp_gains", "empirical_exam_spread"];
    let mut current = obs.stats.as_array();
    if let Some(mid) = obs.midterm {
        if !(1..=3).contains(&mid.midterm_rank) || mid.midterm_score <= 0 {
            return None;
        }
        if let Some(before) = obs.before_midterm {
            if !valid(before) {
                return None;
            }
            let guaranteed = midterm_rank_stat_bonus(mid.midterm_rank) as f64;
            for (stat, prior) in current.iter_mut().zip(before.as_array()) {
                *stat = stat.max((prior + guaranteed).min(LEGEND_STAT_CAP as f64));
            }
            if current != obs.stats.as_array() {
                notes.push("midterm_award_floor");
            }
        }
    }
    let growth_pct = obs.growth_pct.unwrap_or_else(|| {
        notes.push("idol_growth");
        let g = idol.growth_rate_permil;
        StatMap::new(g.vo as f64 / 10., g.da as f64 / 10., g.vi as f64 / 10.)
    });
    if growth_pct
        .as_array()
        .iter()
        .any(|g| !(0.0..100.).contains(g))
    {
        return None;
    }
    let gear = ChallengeLoadout::from_items(obs.challenge_items.clone(), idol);
    let confirmed = obs.challenge_triggers.rival_mult(&gear);
    let mid_scale = STAT_PLAN_RIVAL_MULT_MIDTERM.max(confirmed);
    let final_scale = if obs.week == master.final_week() && !obs.challenge_items.is_empty() {
        confirmed
    } else {
        notes.push("planner_rival_prior");
        STAT_PLAN_RIVAL_MULT_FINAL.max(confirmed)
    };
    let planner = StatPlanner::new(
        master,
        Some(&obs.idol),
        StatPlanInputs {
            // The map precedes this week's choice, so include its gain.
            week: obs.week - 1,
            cap: LEGEND_STAT_CAP as f64,
            growth_pct,
            sp_rate: StatMap::uniform(STAT_PLAN_DEFAULT_SP_RATE),
            lesson_limit_up: gear.lesson_limit_up as f64,
            rival_mult_midterm: mid_scale,
            rival_mult_final: final_scale,
            midterm_k: STAT_PLAN_MIDTERM_K,
            final_k: STAT_PLAN_FINAL_K,
            score_spread: 1.,
        },
    )?;
    let mid = master.exam_spec("midterm", Some(&obs.idol), None, None)?;
    let fin = master.exam_spec("final", Some(&obs.idol), None, None)?;
    if [&mid, &fin]
        .iter()
        .any(|e| e.rivals.is_empty() || e.rivals.iter().any(|r| r.min < 0 || r.max < r.min))
    {
        return None;
    }
    let before = if obs.midterm.is_none() {
        allocation(&planner, current)
    } else {
        current
    };
    let post = StatPlanner::sums(&planner.post);
    let at_final = |rank| {
        let award = if obs.midterm.is_none() {
            midterm_rank_stat_bonus(rank)
        } else {
            0
        };
        let start = planner.add_capped(before, [award as f64; 3]);
        post.iter()
            .map(|g| planner.add_capped(start, *g))
            .map(|s| (s, planner.final_value(s)))
            .max_by(|a, b| a.1.total_cmp(&b.1))
            .map_or(start, |p| p.0)
    };
    let stats = [at_final(1), at_final(2), at_final(3)];
    let multipliers = stats.map(|v| planner.fin.k * planner.fin.mult_sum(v));
    // Pair the 32 equally weighted residual bins of each exam and draw
    // independent master rivals. Fixed streams avoid noisy week-to-week drift.
    let mut mid_rng = Rng::seed_from_u64(0x5745454b4d4944);
    let mut final_rng = Rng::seed_from_u64(0x5745454b46494e);
    let mut totals = Vec::new();
    let mut failures = 0;
    for i in 0..planner.fin.factors.len() {
        for &factor in &planner.fin.factors {
            let (score, rank) = match obs.midterm {
                Some(actual) => (actual.midterm_score, actual.midterm_rank),
                None => {
                    let m = planner.mid.as_ref()?;
                    let score = (m.k * m.mult_sum(before) * m.factors[i]).round() as i64;
                    (
                        score,
                        rank_against_rivals(score, &mid, mid_scale, &mut mid_rng).0,
                    )
                }
            };
            if rank as i32 > mid.rank_threshold || rank > 3 {
                failures += 1;
                totals.push(
                    eval_legend(before.map(|s| s.floor() as i32), score, rank, 0, 0).total as f64,
                );
                continue;
            }
            let j = rank as usize - 1;
            let final_score = (multipliers[j] * factor).round() as i64;
            let (placement, _) =
                rank_against_rivals(final_score, &fin, final_scale, &mut final_rng);
            let after =
                apply_exam_rank_stat_bonus(stats[j].map(|s| s.floor() as i32), 0, placement);
            totals.push(eval_legend(after, score, rank, final_score, placement).total as f64);
        }
    }
    totals.sort_unstable_by(f64::total_cmp);
    Some(Distribution {
        mean: totals.iter().sum::<f64>() / totals.len() as f64,
        p10: quantile_sorted(&totals, 0.1),
        p90: quantile_sorted(&totals, 0.9),
        n: totals.len(),
        midterm_failures: failures,
        effective_stats: current.map(|s| s.floor() as i32),
        assumptions: notes,
    })
}
