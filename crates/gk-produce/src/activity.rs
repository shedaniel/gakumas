//! Weekly activity menu and offline, paired end-of-Produce comparisons.
use super::*;
use crate::pick::{paired_stats, WeekActionScore};

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Venue {
    Outing,
    Allowance,
    Consult,
    Rest,
}

impl Venue {
    fn kind(self) -> &'static str {
        match self {
            Self::Outing => "outing",
            Self::Allowance => "allowance",
            Self::Consult => "consult",
            Self::Rest => "rest",
        }
    }
}

fn invalid(reason: &str) -> ProduceError {
    ProduceError::InvalidConfig(format!("activity menu: {reason}"))
}

/// Only ordinary activity weeks enter here. A class, exam, lesson or special
/// guidance week has a different dispatcher and cannot inherit these actions.
pub(super) fn menu(
    s: &SimState,
    steps: &[String],
    legacy: bool,
) -> Result<Vec<Venue>, ProduceError> {
    let mut venues = vec![];
    for step in steps {
        let v = match step.as_str() {
            "activity" => Venue::Outing,
            "allowance" => Venue::Allowance,
            "consult" => Venue::Consult,
            _ => return Err(invalid("unexpected schedule step")),
        };
        if venues.contains(&v) {
            return Err(invalid("duplicate schedule step"));
        }
        venues.push(v);
    }
    if venues.is_empty() {
        return Err(invalid("missing schedule"));
    }
    // POLICY[WEEK-10] Older simulations forced 相談 on consult-only weeks.
    // The W8 receipt includes 休む. Retain the same HP and remaining-use
    // eligibility checks as on ordinary multi-venue weeks.
    if !(legacy && venues == [Venue::Consult]) && s.stamina < s.max_stamina && s.rests_left() > 0 {
        venues.push(Venue::Rest);
    }
    Ok(venues)
}

pub(super) fn recommend(
    s: &SimState,
    options: &[Venue],
    params: WeekHeuristicParams,
) -> Result<(Venue, Vec<WeekActionScore>), ProduceError> {
    let inputs: Vec<_> = options
        .iter()
        .map(|v| WeekOptionInput {
            kind: Some(v.kind().into()),
            ..Default::default()
        })
        .collect();
    let ranked =
        recommend_week_action(&s.week_status(s.week), &inputs, Some(&s.env.master), params)?;
    Ok((options[ranked.best_index], ranked.ranked))
}

pub(super) struct Recorder<'a> {
    week: u32,
    observed: Option<SimState<'a>>,
}

impl<'a> Recorder<'a> {
    pub(super) fn capture(&mut self, sim: &SimState<'a>) {
        if self.week == sim.week {
            self.observed = Some(sim.clone());
        }
    }
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Outcome {
    pub seed: u64,
    pub grade: i32,
    pub passed: bool,
    pub final_points: i64,
    pub midterm_score: i64,
    pub midterm_rank: u8,
    pub after_hp: i32,
    pub after_points: i32,
    pub after_cards: usize,
    pub after_drinks: usize,
    pub receipt: String,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Estimate {
    pub venue: Venue,
    pub value: f64,
    pub delta: f64,
    pub paired_se: f64,
    pub samples: Vec<Outcome>,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Scenario {
    /// Explicit sensitivity only. No probability is assigned to unseen rewards.
    pub item_if_passed: Option<String>,
    pub ranked: Vec<Estimate>,
}

#[derive(Debug, Serialize)]
pub struct Comparison {
    pub status: WeekStatus,
    pub old_choice: Venue,
    pub old_scores: Vec<WeekActionScore>,
    pub aligned_choice: Venue,
    pub aligned_scores: Vec<WeekActionScore>,
    pub scenarios: Vec<Scenario>,
}

fn compare(
    observed: &SimState,
    sp: f64,
    sample_seed: u64,
    repeats: usize,
) -> Result<Comparison, ProduceError> {
    if repeats < 2 || observed.legacy_mechanics || observed.projecting {
        return Err(invalid(
            "need an ordinary nonlegacy state and at least two worlds",
        ));
    }
    let week = observed.week;
    let master = &observed.env.master;
    let steps = &master
        .week_schedule(week)
        .ok_or_else(|| invalid("unknown week"))?
        .steps;
    let options = menu(observed, steps, false)?;
    let (aligned_choice, aligned_scores) = recommend(observed, &options, observed.week_params)?;
    let (old_choice, old_scores) = recommend(
        observed,
        &menu(observed, steps, true)?,
        observed.week_params.for_replay(true),
    )?;
    let reward_cases = if week < master.midterm_week() {
        early_shop::rewards(observed)
    } else {
        if !observed
            .exam_log
            .iter()
            .any(|e| e.kind == "midterm" && (1..=3).contains(&e.rank))
        {
            return Err(invalid("missing passed midterm"));
        }
        vec![None]
    };
    let mut scenarios = vec![];
    for item in reward_cases {
        let mut ranked: Vec<_> = options
            .iter()
            .map(|&venue| Estimate {
                venue,
                value: 0.,
                delta: 0.,
                paired_se: 0.,
                samples: vec![],
            })
            .collect();
        for i in 0..repeats {
            let seed = mix_seed(sample_seed, week.into(), i as u64);
            // The observed state is already after this week's entry effects.
            // Rebuild all hidden randomness, including future support dates.
            let mut world = early_shop::future(observed, seed);
            world.deals = observed.deals;
            world.exam_rollouts = observed.exam_rollouts;
            world.lesson_rollouts = observed.lesson_rollouts;
            for estimate in &mut ranked {
                let mut branch = world.clone();
                let (_, receipt) = branch.execute_activity(week, estimate.venue, None)?;
                let (after_hp, after_points, after_cards, after_drinks) = (
                    branch.stamina,
                    branch.p_points,
                    branch.deck.len(),
                    branch.drinks.len(),
                );
                let run = finish_run(branch, sp, false, item, None)?;
                estimate.samples.push(Outcome {
                    seed,
                    grade: run.eval_score,
                    passed: run.failed_week.is_none(),
                    midterm_score: run.midterm_score,
                    midterm_rank: run.midterm_rank,
                    final_points: run.final_score,
                    after_hp,
                    after_points,
                    after_cards,
                    after_drinks,
                    receipt,
                });
            }
        }
        let grades = |e: &Estimate| e.samples.iter().map(|o| o.grade as f64).collect::<Vec<_>>();
        let baseline = grades(ranked.iter().find(|e| e.venue == aligned_choice).unwrap());
        for estimate in &mut ranked {
            let (value, delta, _, se) = paired_stats(&grades(estimate), &baseline);
            estimate.value = value;
            estimate.delta = delta;
            estimate.paired_se = se;
        }
        ranked.sort_by(|a, b| b.value.total_cmp(&a.value));
        scenarios.push(Scenario {
            item_if_passed: item.map(str::to_owned),
            ranked,
        });
    }
    Ok(Comparison {
        status: observed.week_status(week),
        old_choice,
        old_scores,
        aligned_choice,
        aligned_scores,
        scenarios,
    })
}

/// Observe one simulated decision without changing it. No recommendation from
/// the experiment enters normal play. None means a prior exam ended the run.
pub fn audit(
    env: &ProduceSimEnv,
    cfg: &ProduceSimConfig,
    model: Option<&DistillModel>,
    run_seed: u64,
    week: u32,
    sample_seed: u64,
    repeats: usize,
) -> Result<Option<Comparison>, ProduceError> {
    let sim = initial_state(env, cfg, model, run_seed)?;
    let steps = &env
        .master
        .week_schedule(week)
        .ok_or_else(|| invalid("unknown week"))?
        .steps;
    menu(&sim, steps, false)?;
    let reward = midterm_reward(
        &env.items,
        &sim.info.plan,
        cfg.midterm_item.as_deref(),
        run_seed,
    )?
    .filter(|_| {
        !sim.support
            .support_items
            .iter()
            .any(|name| env.items.get(name).is_some_and(removes_basics))
    });
    let mut recorder = Recorder {
        week,
        observed: None,
    };
    finish_observed(
        sim,
        cfg.base_sp_rate,
        false,
        reward,
        None,
        Some(&mut recorder),
    )?;
    recorder
        .observed
        .as_ref()
        .map(|s| compare(s, cfg.base_sp_rate, sample_seed, repeats))
        .transpose()
}

#[cfg(test)]
mod tests {
    use super::*;
    use Venue::*;

    #[test]
    fn activity_sets_and_remaining_rest_limit() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 11).unwrap();
        s.stamina = s.max_stamina - 1;
        for (week, expected) in [
            (3, vec![Outing, Allowance, Rest]),
            (5, vec![Outing, Consult, Allowance, Rest]),
            (8, vec![Consult, Rest]),
            (11, vec![Outing, Allowance, Rest]),
            (13, vec![Outing, Consult, Allowance, Rest]),
        ] {
            s.week = week;
            let steps = &env.master.week_schedule(week).unwrap().steps;
            assert_eq!(menu(&s, steps, false).unwrap(), expected);
            s.rests_used = env.master.scenario.max_refresh_count as u32;
            assert!(!menu(&s, steps, false).unwrap().contains(&Rest));
            s.rests_used = 0;
        }
        s.stamina = s.max_stamina;
        assert_eq!(menu(&s, &["consult".into()], false).unwrap(), [Consult]);
        for week in [1, 2, 4, 6, 9, 10, 15, 17, 18] {
            assert!(menu(&s, &env.master.week_schedule(week).unwrap().steps, false).is_err());
        }
        assert!(menu(&s, &[], false).is_err());
        assert!(menu(&s, &["activity".into(), "activity".into()], false).is_err());
        s.week = 8;
        let stale = &env.master.week_schedule(5).unwrap().steps;
        assert!(s.execute_choice_week(8, stale, None).is_err());
        assert!(s.execute_choice_week(5, stale, None).is_err());
    }

    #[test]
    fn logged_w8_and_w11_menu_priorities() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 11).unwrap();
        // 143532 step 21. Before the fix, the single scheduled venue
        // suppressed rest even with 3 HP. The next week costs no HP.
        s.week = 8;
        s.p_points = 410;
        s.stamina = 3;
        s.max_stamina = 36;
        s.drinks.clear();
        let steps = &env.master.week_schedule(8).unwrap().steps;
        assert_eq!(menu(&s, steps, true).unwrap(), [Consult]);
        let (choice, scores) =
            recommend(&s, &menu(&s, steps, false).unwrap(), s.week_params).unwrap();
        assert_eq!(choice, Rest);
        assert_eq!(scores[0].score, 305.);
        assert_eq!(scores[1].score, 300.);
        assert_eq!(s.execute_choice_week(8, steps, None).unwrap().0, "休む");
        assert_eq!((s.stamina, s.rests_used), (28, 1));
        // 160414 step 11. The completed W10 puts the next menu in W11.
        s.week = 11;
        s.stamina = 19;
        s.deck.resize(21, "眠気".into());
        let steps = &env.master.week_schedule(11).unwrap().steps;
        let (choice, scores) =
            recommend(&s, &menu(&s, steps, false).unwrap(), s.week_params).unwrap();
        assert_eq!(choice, Outing);
        assert!(scores[0].reason.contains("60% HP"));
        assert_eq!(
            scores.iter().find(|s| s.kind == "allowance").unwrap().score,
            135.
        );
    }

    #[test]
    fn desktop_threshold_and_legacy_replay() {
        let params = ProduceSimConfig::default().week_params;
        assert_eq!(
            (
                params.consult_threshold,
                params.stamina_floor_ratio,
                params.oikomi_floor_ratio
            ),
            (180, 0.32, 0.55)
        );
        assert_eq!(params.for_replay(true), WeekHeuristicParams::default());
        let alternate = WeekHeuristicParams {
            consult_threshold: 190,
            ..params
        };
        assert_eq!(alternate.for_replay(true).consult_threshold, 190);
        assert_eq!(alternate.for_replay(false), alternate);
    }
}
