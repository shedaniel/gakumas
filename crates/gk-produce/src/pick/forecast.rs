//! Conditional Legend evaluation. Default display estimates reuse bare deals.
//! Opt-in ranking plays the projected exam and grades each paired deal first.
use super::{
    NormalizedStage, ProduceError, ProduceStageSpec, StatPlanInputs, StatPlanner,
    STAT_PLAN_DEFAULT_SP_RATE, STAT_PLAN_FINAL_K, STAT_PLAN_MIDTERM_K,
};
use crate::{
    master::{
        ExamSpec, ProduceMaster, StatMap, LEGEND_FINAL_WEEK, LEGEND_MIDTERM_WEEK, LEGEND_STAT_CAP,
    },
    rating::{apply_exam_rank_stat_bonus, eval_legend},
    sim::rank_against_rivals,
};
use gk_exam::{quantile_sorted, Rng};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct ForecastInput {
    pub midterm_score: i64,
    pub midterm_rank: u8,
    pub growth_pct: Option<StatMap>,
    /// Use evaluation points instead of exam points for all rank_* comparisons.
    #[serde(default)]
    pub rank_by_evaluation: bool,
    /// Optional pre-calibrated Final Exam `K` (`median_score / Σ_t mult_t`) for [`StatPlanner`].
    #[serde(default)]
    pub final_k: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ProduceForecast {
    pub mean: f64,
    pub low: f64,
    pub high: f64,
    pub n: usize,
    pub p10: f64,
    pub p90: f64,
}

// Standard two-sided Student t critical values (rounded up). Conservative
// buckets beyond df=32 keep the short live batches exact to three decimals.
fn t975(df: usize) -> f64 {
    const T: [f64; 26] = [
        2.365, 2.307, 2.263, 2.229, 2.201, 2.179, 2.161, 2.145, 2.132, 2.120, 2.110, 2.101, 2.094,
        2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.049, 2.046, 2.043, 2.040, 2.037,
    ];
    match df {
        7..=32 => T[df - 7],
        33..=39 => 2.035,
        40..=49 => 2.022,
        50..=59 => 2.009,
        60..=99 => 2.001,
        100..=199 => 1.984,
        200..=499 => 1.972,
        _ => 1.965,
    }
}

fn summarize(mut totals: Vec<f64>) -> Option<ProduceForecast> {
    let n = totals.len();
    if n < 8 || totals.iter().any(|v| !v.is_finite()) {
        return None;
    }
    let mean = totals.iter().sum::<f64>() / n as f64;
    let ss = totals.iter().map(|v| (v - mean).powi(2)).sum::<f64>();
    let margin = t975(n - 1) * (ss / (n - 1) as f64 / n as f64).sqrt();
    totals.sort_unstable_by(f64::total_cmp);
    Some(ProduceForecast {
        mean,
        low: mean - margin,
        high: mean + margin,
        n,
        p10: quantile_sorted(&totals, 0.1),
        p90: quantile_sorted(&totals, 0.9),
    })
}

/// One deterministic continuation and common random numbers per decision.
pub(crate) struct Projection {
    input: ForecastInput,
    exam: ExamSpec,
    seed: u64,
    stats: [[i32; 3]; 2],
    scale: [f64; 2],
    rival_mult: [f64; 2],
}

impl Projection {
    /// Explicit requests must never silently fall back to exam points. A shop
    /// compares actions across calls, so a partial fallback would mix units.
    pub(crate) fn prepare(
        spec: &ProduceStageSpec,
        master: Option<&ProduceMaster>,
        norm: &mut NormalizedStage,
        seed: u64,
    ) -> Result<Option<Self>, ProduceError> {
        let projection = Self::new(spec, master, norm, seed);
        if !spec.forecast.is_some_and(|f| f.rank_by_evaluation) {
            return Ok(projection);
        }
        let mut p = projection.ok_or_else(|| {
            ProduceError::InvalidConfig(
                "evaluation ranking requires a verified post-midterm Legend final".into(),
            )
        })?;
        let set_mults = |setup: &mut gk_exam::StageSetup, [vo, da, vi]: [i32; 3]| {
            let m = p.exam.score_mults(vo as f64, da as f64, vi as f64);
            setup.mult_by_type = m.as_array();
            setup.mults = setup
                .turn_types
                .iter()
                .map(|turn| m.get(turn.as_str()))
                .collect();
        };
        set_mults(&mut norm.setup, p.stats[0]);
        // Card 17 can change a stat even when it does not grant a battle passive.
        if p.stats[1] != p.stats[0] || norm.after_acquisition.is_some() {
            set_mults(
                norm.after_acquisition
                    .get_or_insert_with(|| norm.setup.clone()),
                p.stats[1],
            );
        }
        // The policy already played at the future per-turn multipliers.
        p.scale = [1.; 2];
        Ok(Some(p))
    }

    fn new(
        spec: &ProduceStageSpec,
        master: Option<&ProduceMaster>,
        norm: &NormalizedStage,
        seed: u64,
    ) -> Option<Self> {
        let input = spec.forecast?;
        let master = master?;
        let week = spec.week?;
        let current = spec.stats?.as_array();
        let idol = spec.idol.as_deref()?;
        let info = master.idol_plan(idol)?;
        if !(LEGEND_MIDTERM_WEEK + 1..=LEGEND_FINAL_WEEK).contains(&week)
            || master.final_week() != LEGEND_FINAL_WEEK
            || master.midterm_week() != LEGEND_MIDTERM_WEEK
            || spec.exam_kind.as_deref() != Some("final")
            || norm.is_lesson
            || input.midterm_score <= 0
            || !(1..=3).contains(&input.midterm_rank)
            || current
                .iter()
                .any(|v| !(1.0..=LEGEND_STAT_CAP as f64).contains(v))
        {
            return None;
        }
        let exam = master.exam_spec("final", Some(idol), None, None)?;
        if !(3..=5).contains(&exam.rivals.len())
            || exam.rivals.iter().any(|r| r.min < 0 || r.max < r.min)
            || exam.turns as usize != norm.setup.mults.len()
            || exam.curve.is_empty()
        {
            return None;
        }
        let mut rival_mult = [1.0; 2];
        let mut lesson_limit_up = 0.0;
        let mut card_gain = StatMap::default();
        if let Some(loadout) = &spec.challenge {
            let mut triggers = spec.challenge_triggers;
            rival_mult[0] = triggers.rival_mult(loadout);
            let (fire_17, _) = triggers.on_card_acquired(loadout, norm.deck.len() + 1);
            if fire_17 {
                card_gain.set(loadout.stat_on_17_stat.as_deref()?, 15.0);
            }
            rival_mult[1] = triggers.rival_mult(loadout);
            lesson_limit_up = loadout.lesson_limit_up as f64;
        }
        let g = info.growth_rate_permil;
        let growth_pct = input.growth_pct.unwrap_or_else(|| {
            StatMap::new(g.vo as f64 / 10.0, g.da as f64 / 10.0, g.vi as f64 / 10.0)
        });
        if input.rank_by_evaluation
            && growth_pct
                .as_array()
                .iter()
                .any(|g| !(0.0..100.).contains(g))
        {
            return None;
        }
        // POLICY[OFFER-05] Use the default SP assumption for every stat.
        // Callers may supply a calibrated `final_k`; otherwise fall back to `STAT_PLAN_FINAL_K`
        // (matched CRN evidence showed `K=800` protects criteria shortfalls without latency cost).
        let final_k = input
            .final_k
            .filter(|k| k.is_finite() && *k > 0.0)
            .unwrap_or(STAT_PLAN_FINAL_K);
        let planner = StatPlanner::new(
            master,
            Some(idol),
            StatPlanInputs {
                week,
                cap: LEGEND_STAT_CAP as f64,
                growth_pct,
                sp_rate: StatMap::uniform(STAT_PLAN_DEFAULT_SP_RATE),
                lesson_limit_up,
                rival_mult_midterm: 1.0,
                rival_mult_final: rival_mult[0],
                midterm_k: STAT_PLAN_MIDTERM_K,
                final_k,
                score_spread: 1.0,
            },
        )?;
        // Select a single allocation independently of these deals. Never optimize
        // against the sampled rivals or use any later observation from the run.
        // POLICY[OFFER-05] Choose one future allocation before evaluating the alternatives.
        let projected = StatPlanner::sums(&planner.post)
            .into_iter()
            .map(|gain| planner.add_capped(current, gain))
            .map(|s| (s, planner.final_value(s)))
            .max_by(|a, b| a.1.total_cmp(&b.1))?
            .0;
        let alternatives = [
            projected,
            planner.add_capped(projected, card_gain.as_array()),
        ];
        let stats = alternatives.map(|v| v.map(|s| s.floor() as i32));
        // Approximate the same plays at the later HUD multipliers. We have
        // terminal scores, not per-turn contributions, so use the sum ratio.
        let base = norm.setup.mults.iter().sum::<f64>();
        let scale = alternatives.map(|v| planner.fin.mult_sum(v) / base);
        if scale.iter().any(|s| !s.is_finite() || *s <= 0.0) {
            return None;
        }
        Some(Self {
            input,
            exam,
            seed,
            stats,
            scale,
            rival_mult,
        })
    }

    pub(super) fn estimate(&self, scores: &[f64], acquired: bool) -> Option<ProduceForecast> {
        if self.input.rank_by_evaluation {
            // Already converted before the paired comparison.
            return summarize(scores.to_vec());
        }
        summarize(self.totals(scores, acquired)?)
    }

    fn totals(&self, scores: &[f64], acquired: bool) -> Option<Vec<f64>> {
        // Distinct stream from the exam draws. Reuse the rival draws across
        // alternatives, including skip, before applying each trigger multiplier.
        let option = acquired as usize;
        let mut rng = Rng::seed_from_u64(self.seed ^ 0x4652_4341_5354);
        let mut totals = Vec::with_capacity(scores.len());
        for &raw in scores {
            if !raw.is_finite() || raw < 0.0 {
                return None;
            }
            let score = (raw * self.scale[option]).round() as i64;
            let (rank, _) =
                rank_against_rivals(score, &self.exam, self.rival_mult[option], &mut rng);
            // Observed post-W10 stats already contain the midterm award.
            let post = apply_exam_rank_stat_bonus(self.stats[option], 0, rank);
            totals.push(
                eval_legend(
                    post,
                    self.input.midterm_score,
                    self.input.midterm_rank,
                    score,
                    rank,
                )
                .total as f64,
            );
        }
        Some(totals)
    }
}

/// Convert the entire batch, including the unchanged baseline, before computing
/// differences or sorting. A duplicate that didn't grow the deck earns no trigger.
pub(crate) fn grade_rows(
    projection: Option<&Projection>,
    rows: &mut [gk_exam::DeckEvalRow],
    acquired: impl Fn(usize) -> bool,
) -> Result<(), ProduceError> {
    if let Some(p) = projection.filter(|p| p.input.rank_by_evaluation) {
        for (idx, row) in rows.iter_mut().enumerate() {
            let totals = p.totals(&row.scores, acquired(idx)).ok_or_else(|| {
                ProduceError::InvalidConfig("invalid exam score for evaluation ranking".into())
            })?;
            *row = super::summarize_scores(totals);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn awards_are_applied_per_deal_and_w10_stats_are_already_included() {
        use crate::master::RivalEntry;
        let exam = ExamSpec {
            kind: "final".into(),
            week: 18,
            turns: 12,
            rank_threshold: 3,
            parameter_baseline: 0,
            base_score: 0,
            criteria: Default::default(),
            weights: StatMap::default(),
            curve: vec![],
            gimmicks: vec![],
            battle_config_id: String::new(),
            audition_difficulty_id: None,
            rivals: (1..=3)
                .map(|place| RivalEntry {
                    place,
                    min: 100000,
                    max: 100000,
                })
                .collect(),
        };
        let mut p = Projection {
            input: ForecastInput {
                midterm_score: 36833,
                midterm_rank: 1,
                growth_pct: None,
                rank_by_evaluation: false,
                final_k: None,
            },
            exam,
            seed: 7,
            stats: [[2990, 1500, 1100], [2990, 1500, 1115]],
            scale: [1., 1.],
            rival_mult: [1., 1.08],
        };
        let scores = [90000., 105000.].repeat(4);
        let skip = p.estimate(&scores, false).unwrap();
        let fail = eval_legend([2990, 1500, 1100], 36833, 1, 90000, 4).total;
        let win = eval_legend([3000, 1660, 1260], 36833, 1, 105000, 1).total;
        assert_eq!(skip.mean, f64::from(fail + win) / 2.);
        assert_eq!((skip.p10, skip.p90), (fail as f64, win as f64));
        let pick = p.estimate(&scores, true).unwrap();
        assert_eq!(
            pick.p90,
            eval_legend([2990, 1500, 1115], 36833, 1, 105000, 4).total as f64
        );
        assert!(p.estimate(&[f64::INFINITY; 16], false).is_none());

        // The same acquisition can win on raw points but lose expected
        // evaluation by making the rivals harder. A no-op sees the same field.
        p.input.rank_by_evaluation = true;
        let raw = [scores.clone(), [91000., 106000.].repeat(4), scores.clone()];
        let mut rows = raw.map(super::super::summarize_scores);
        assert!(rows[1].mean > rows[0].mean);
        grade_rows(Some(&p), &mut rows, |i| i == 1).unwrap();
        assert_eq!(rows[0].mean, skip.mean);
        assert_eq!(rows[0].scores, rows[2].scores);
        let (mean, delta, win_rate, se) =
            super::super::paired_stats(&rows[1].scores, &rows[0].scores);
        let gain = f64::from(eval_legend([2990, 1500, 1115], 36833, 1, 91000, 4).total - fail);
        let loss = f64::from(eval_legend([2990, 1500, 1115], 36833, 1, 106000, 4).total - win);
        assert_eq!((delta, win_rate), ((gain + loss) / 2., 0.5));
        assert!(delta < 0.);
        assert!((se - (gain - loss) / (2. * 7_f64.sqrt())).abs() < 1e-8);
        assert_eq!(p.estimate(&rows[1].scores, true).unwrap().mean, mean);
    }

    #[test]
    fn small_missing_and_constant_samples() {
        assert!(summarize(vec![]).is_none());
        assert!(summarize(vec![1.; 7]).is_none());
        assert!(summarize(vec![f64::NAN; 8]).is_none());
        let f = summarize(vec![17000.; 16]).unwrap();
        assert_eq!(
            (f.low, f.mean, f.high, f.p10, f.p90),
            (17000., 17000., 17000., 17000., 17000.)
        );
    }

    #[test]
    fn mean_interval_uses_within_option_variance() {
        let f = summarize((1..=8).map(f64::from).collect()).unwrap();
        assert_eq!((f.mean, f.n), (4.5, 8));
        let m = 2.365 * (6.0_f64 / 8.0).sqrt();
        assert_eq!((f.low, f.high), (4.5 - m, 4.5 + m));
        assert!(f.p10 < f.low && f.p90 > f.high);
    }
}
