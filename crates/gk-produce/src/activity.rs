//! Weekly activity menu and offline, paired end-of-Produce comparisons.
use super::*;
use crate::pick::{paired_stats, WeekActionScore};

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Venue {
    Outing,
    Allowance,
    Consult,
    Rest,
}

impl Venue {
    pub(super) fn kind(self) -> &'static str {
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

/// Stamina after the automatic pre-exam recovery (`before_audition_refresh_stamina_recovery_permil`).
pub fn pre_exam_stamina_after(stamina: i32, max_stamina: i32, master: &ProduceMaster) -> i32 {
    if max_stamina <= 0 {
        return 0;
    }
    let pre_rec_permil = master
        .scenario
        .settings
        .before_audition_refresh_stamina_recovery_permil;
    let permil = if pre_rec_permil > 0 {
        pre_rec_permil
    } else {
        700
    };
    let amt = ((i64::from(max_stamina) * i64::from(permil)) / 1000) as i32;
    stamina.saturating_add(amt).clamp(0, max_stamina)
}

/// Schedule-driven check for whether resting at `week` is a mathematical no-op before the next exam:
/// 1. Walk `w = week + 1 ..= total_weeks` using `master.week_schedule(w)`:
///    - Stop at the first exam week (`midterm_exam` or `final_exam`).
///    - Return `false` if no exam week is found, or if any intervening week before that exam
///      contains a stamina-costing step (anything other than `special_guidance`, `consult`, `allowance`).
/// 2. Return `true` iff `!has_rest_trigger` AND
///    `stamina + floor(max_stamina * before_audition_refresh_stamina_recovery_permil / 1000) >= max_stamina`.
pub fn is_noop_pre_exam_rest(
    week: u32,
    stamina: i32,
    max_stamina: i32,
    master: &ProduceMaster,
    has_rest_trigger: bool,
) -> bool {
    if has_rest_trigger || max_stamina <= 0 {
        return false;
    }
    let total_weeks = master.total_weeks();
    let mut found_exam = false;
    for w in (week + 1)..=total_weeks {
        let Some(entry) = master.week_schedule(w) else {
            return false;
        };
        if entry
            .steps
            .iter()
            .any(|s| s == "midterm_exam" || s == "final_exam")
        {
            found_exam = true;
            break;
        }
        if entry.steps.is_empty()
            || !entry
                .steps
                .iter()
                .all(|s| matches!(s.as_str(), "special_guidance" | "consult" | "allowance"))
        {
            return false;
        }
    }
    if !found_exam {
        return false;
    }
    pre_exam_stamina_after(stamina, max_stamina, master) >= max_stamina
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
    // eligibility checks as on ordinary multi-venue weeks, but prune rest when
    // pre-exam recovery already fills stamina and no Rest trigger can fire.
    let noop_pre_exam_rest = !legacy
        && venues.iter().any(|v| matches!(v, Venue::Consult))
        && is_noop_pre_exam_rest(
            s.week,
            s.stamina,
            s.max_stamina,
            &s.env.master,
            s.has_active_trigger(MapEvent::Rest),
        );
    if !(legacy && venues == [Venue::Consult])
        && !noop_pre_exam_rest
        && s.stamina < s.max_stamina
        && s.rests_left() > 0
    {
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
    let base_sp_rate = cfg.effective_base_sp_rate();
    finish_observed(
        sim,
        base_sp_rate,
        false,
        reward,
        None,
        Some(&mut recorder),
    )?;
    recorder
        .observed
        .as_ref()
        .map(|s| compare(s, base_sp_rate, sample_seed, repeats))
        .transpose()
}

/// Matched samples are aligned by index, including failed campaigns.
/// Grade totals avoid rounding ties, and all actions within a stage have
/// the same number of worlds. SS+ is a diagnostic, not a bonus.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Rollouts {
    pub venue: Venue,
    pub grades: Vec<i32>,
    pub ss_plus: usize,
}

impl Rollouts {
    fn total(&self) -> i64 {
        self.grades.iter().map(|&g| i64::from(g)).sum()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Decision {
    pub heuristic: Venue,
    pub chosen: Venue,
    pub screen: Vec<Rollouts>,
    pub validation: Vec<Rollouts>,
}

#[derive(Clone, Copy)]
enum Stage {
    Screen,
    Validate,
}

// POLICY[WEEK-14] Bound the independent screening and validation workloads.
// The real campaign retains its configured budget, redraws and search.
const SCREEN_WORLDS: usize = 2;
const VALIDATION_WORLDS: usize = 4;

fn trial_world<'a>(s: &SimState<'a>, stage: Stage, sample: usize) -> SimState<'a> {
    // Use only publicly visible inputs. Two otherwise identical game states
    // receive the same comparison even if hidden drops or real RNG differ.
    let domain = match stage {
        Stage::Screen => 0x574b_5343_524e,
        Stage::Validate => 0x574b_5641_4c49,
    };
    let mut key = mix_seed(domain, fnv1a(&s.info.id), s.week.into());
    for v in [s.stats[0], s.stats[1], s.stats[2], s.stamina, s.p_points] {
        key = mix_seed(key, v as u64, 17);
    }
    let mut world = early_shop::future(s, mix_seed(key, sample as u64, 19));
    world.projecting = true;
    world.activity_sp = None;
    world.activity_decision = None;
    world.rerolls_left = 0;
    world.activity_validation = matches!(stage, Stage::Validate);
    world.exam_rollouts = Some(8);
    world.lesson_rollouts = Some(2);
    world
}

fn price(
    observed: &SimState,
    options: &[Venue],
    sp: f64,
    stage: Stage,
) -> Result<Vec<Rollouts>, ProduceError> {
    let mut samples = options
        .iter()
        .map(|&venue| Rollouts {
            venue,
            grades: vec![],
            ss_plus: 0,
        })
        .collect::<Vec<_>>();
    let budget = match stage {
        Stage::Screen => SCREEN_WORLDS,
        Stage::Validate => VALIDATION_WORLDS,
    };
    for sample in 0..budget {
        let world = trial_world(observed, stage, sample);
        for option in &mut samples {
            let mut branch = world.clone();
            let (_, receipt) = branch.execute_activity(observed.week, option.venue, None)?;
            if receipt.contains("unresolved menu") {
                return Err(invalid("missing activity receipt during projection"));
            }
            let outcome = finish_run(branch, sp, false, None, None)?;
            option.grades.push(outcome.eval_score);
            option.ss_plus += usize::from(outcome.eval_score >= 18_000);
        }
    }
    Ok(samples)
}

fn leader(options: &[Rollouts], incumbent: Venue) -> Venue {
    let mut best = options
        .iter()
        .find(|row| row.venue == incumbent)
        .expect("incumbent is legal");
    for row in options {
        if row.total() > best.total() {
            best = row;
        }
    }
    best.venue
}

/// POLICY[WEEK-14] Race one challenger against the current recommendation.
/// Only a screening winner different from the incumbent pays for the second
/// stage. Validation uses independent worlds and low-budget battle search.
pub(super) fn plan(
    observed: &SimState,
    options: &[Venue],
    heuristic: Venue,
    sp: f64,
) -> Result<Decision, ProduceError> {
    if observed.projecting
        || observed.legacy_mechanics
        || !options.contains(&heuristic)
        || observed.week <= observed.env.master.midterm_week()
        || !observed
            .exam_log
            .iter()
            .any(|e| e.kind == "midterm" && e.score > 0 && (1..=3).contains(&e.rank))
    {
        return Err(invalid("invalid weekly planner context"));
    }
    let screen = price(observed, options, sp, Stage::Screen)?;
    let challenger = leader(&screen, heuristic);
    let (chosen, validation) = if challenger == heuristic {
        (heuristic, Vec::new())
    } else {
        let validation = price(observed, &[heuristic, challenger], sp, Stage::Validate)?;
        (leader(&validation, heuristic), validation)
    };
    Ok(Decision {
        heuristic,
        chosen,
        screen,
        validation,
    })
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
        // Low stamina: W8 rest is NOT a no-op before W10 midterm.
        s.stamina = 3;
        s.max_stamina = 45;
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
        // High stamina at W8 (14/45 -> 14 + 31 == 45): pre-exam recovery fills HP, so no-op Rest is pruned.
        s.week = 8;
        s.stamina = 14;
        let w8_steps = &env.master.week_schedule(8).unwrap().steps;
        assert_eq!(menu(&s, w8_steps, false).unwrap(), vec![Consult]);
        // At W8 with 13/45 (13 + 31 == 44 < 45): Rest remains available.
        s.stamina = 13;
        assert_eq!(menu(&s, w8_steps, false).unwrap(), vec![Consult, Rest]);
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
    fn noop_pre_exam_rest_schedule_and_triggers() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let m = &env.master;
        // W08 (before W09 special_guidance -> W10 midterm_exam): 14/45 fills (14+31=45), 13/45 does not.
        assert!(is_noop_pre_exam_rest(8, 14, 45, m, false));
        assert!(is_noop_pre_exam_rest(8, 37, 45, m, false));
        assert!(!is_noop_pre_exam_rest(8, 13, 45, m, false));
        // Active MapEvent::Rest trigger must NEVER be pruned.
        assert!(!is_noop_pre_exam_rest(8, 37, 45, m, true));
        // W17 (before W18 final_exam): exact parity with W08.
        assert!(is_noop_pre_exam_rest(17, 14, 45, m, false));
        assert!(!is_noop_pre_exam_rest(17, 13, 45, m, false));
        assert!(!is_noop_pre_exam_rest(17, 37, 45, m, true));
        // Intervening stamina-costing weeks (W05 has W06 school + W07 lesson; W13 has W14/W16 lessons + W15 school) -> false.
        assert!(!is_noop_pre_exam_rest(5, 44, 45, m, false));
        assert!(!is_noop_pre_exam_rest(11, 44, 45, m, false));
        assert!(!is_noop_pre_exam_rest(13, 44, 45, m, false));
        // Final week itself (no subsequent exam) and invalid max_stamina -> false.
        assert!(!is_noop_pre_exam_rest(18, 44, 45, m, false));
        assert!(!is_noop_pre_exam_rest(8, 14, 0, m, false));

        // Verify activity::menu keeps Rest at W8 when a Rest trigger is active.
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 11).unwrap();
        s.week = 8;
        s.stamina = 37;
        s.max_stamina = 45;
        let w8_steps = &m.week_schedule(8).unwrap().steps;
        assert_eq!(menu(&s, w8_steps, false).unwrap(), vec![Consult]);
        s.item_triggers.push(
            parse_map_item_text("test_rest", "休む選択時、ボーカル上昇+10").unwrap(),
        );
        s.item_counts.push(0);
        assert!(s.has_active_trigger(MapEvent::Rest));
        assert_eq!(menu(&s, w8_steps, false).unwrap(), vec![Consult, Rest]);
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
    fn activity_worlds_are_blind_nonrecursive_and_independent() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut cfg = ProduceSimConfig::default();
        assert!(serde_json::to_value(&cfg)
            .unwrap()
            .get("plan_activities")
            .is_none());
        cfg.plan_activities = true;
        let mut s = initial_state(&env, &cfg, None, 1).unwrap();
        s.begin_week(11);
        assert!(s.activity_sp.is_some());
        assert!(plan(&s, &[Rest, Outing], Rest, cfg.base_sp_rate).is_err());
        let mut altered = s.clone();
        altered.seed = 1234;
        altered.event_weeks.insert(13, vec![usize::MAX]);
        altered.world_rng.next_u64();
        altered.proc_rng.next_u64();
        let mut a = trial_world(&s, Stage::Screen, 0);
        let mut b = trial_world(&altered, Stage::Screen, 0);
        let c = trial_world(&s, Stage::Validate, 0);
        assert_eq!(a.event_weeks, b.event_weeks);
        assert_eq!(a.world_rng.next_u64(), b.world_rng.next_u64());
        assert_eq!(a.proc_rng.next_u64(), b.proc_rng.next_u64());
        assert_eq!(a.rollout_opts().seed0, b.rollout_opts().seed0);
        assert!(a.projecting && c.projecting && a.activity_sp.is_none() && c.activity_sp.is_none());
        assert!(!a.activity_validation && c.activity_validation);
        assert_ne!(a.seed, c.seed);
        assert_ne!(a.seed, trial_world(&s, Stage::Screen, 1).seed);
    }

    #[test]
    fn activity_leader_uses_expected_grade_with_incumbent_ties() {
        let mut rows = [
            Rollouts {
                venue: Allowance,
                grades: vec![19000, 11000],
                ss_plus: 1,
            },
            Rollouts {
                venue: Rest,
                grades: vec![15000, 15000],
                ss_plus: 0,
            },
        ];
        assert_eq!(leader(&rows, Rest), Rest);
        rows[0].grades[1] += 1;
        assert_eq!(leader(&rows, Rest), Allowance);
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
