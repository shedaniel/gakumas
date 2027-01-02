//! Price one Legend final retry. Permission, the on-screen cost, account
//! balance and recording the single use belong to the controller.
use std::{collections::BTreeMap, sync::Arc};

use gk_exam::{
    build_keyed_state, resolve_use_heuristic, CardPool, DistillModel, ExamRng, Objective, Rng,
};
use gk_rules::{Card, Drink};
use serde::{Deserialize, Serialize};

use crate::{
    master::{ProduceMaster, RivalEntry, LEGEND_STAT_CAP},
    pick::{
        battle_utility_for_exam, infer_plan, normalize_stage_spec, resolve_drink_slots,
        should_use_heuristic_for_deck, ProduceError, ProduceStageSpec, RolloutOptions,
    },
    rating::{apply_exam_rank_stat_bonus, eval_legend},
    sim::play_searched_battle,
};

// POLICY[RETRY-01] Fix the per-move budget for retry forecasts.
const SEARCH_ROLLOUTS: usize = 128;

#[derive(Clone, Copy, Debug, Default, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Retention {
    #[default]
    #[serde(alias = "unknown")]
    Last,
}

#[derive(Clone, Debug, Default, Deserialize)]
pub struct FinalObservation {
    #[serde(default)]
    pub score: Option<i64>,
    #[serde(default)]
    pub score_min: Option<i64>,
    #[serde(default)]
    pub score_max: Option<i64>,
    pub rank: u8,
    /// Sorted or unsorted opponent scores, excluding the player. Need at
    /// least the top three to determine every placement bonus.
    pub rivals: Vec<i64>,
    pub pre_final_stats: [i32; 3],
    #[serde(default)]
    pub post_exam_stats_gain: [i32; 3],
    #[serde(default)]
    pub midterm_score: Option<i64>,
    #[serde(default)]
    pub midterm_rank: Option<u8>,
    #[serde(default)]
    pub semantics: Retention,
    #[serde(default)]
    pub rival_mult: Option<f64>,
    /// Optional caller-supplied utility of saving the ticket, in evaluation
    /// points. This never converts currency or approves spending.
    #[serde(default)]
    pub opportunity_cost: f64,
}

#[derive(Debug, Serialize)]
pub struct Scenario {
    pub turns: &'static str,
    pub opponents: &'static str,
    pub mean_score: f64,
    pub last_expected: f64,
    pub best_expected: f64,
    pub expected_evaluation: f64,
    pub delta: f64,
    pub se: f64,
    pub lower_gain: f64,
    pub improve_probability: f64,
    pub worse_probability: f64,
    pub pass_probability: f64,
    pub ss_plus_probability: Option<f64>,
    pub sss_probability: Option<f64>,
}

#[derive(Debug, Serialize)]
pub struct RetryDecision {
    pub retry: bool,
    pub reason: String,
    pub semantics: Retention,
    pub deals: usize,
    pub rollouts_per_move: usize,
    pub current_score_bound: i64,
    pub score_is_bound: bool,
    pub midterm_included: bool,
    pub current_evaluation: i32,
    pub expected_evaluation: f64,
    pub delta: f64,
    pub se: f64,
    pub opportunity_cost: f64,
    pub improve_probability: f64,
    pub lower_gain: f64,
    pub scenarios: Vec<Scenario>,
}

fn invalid(message: &str) -> ProduceError {
    ProduceError::InvalidConfig(message.into())
}

impl FinalObservation {
    fn score_bound(&self) -> Result<i64, ProduceError> {
        if !(1..=6).contains(&self.rank)
            || !(3..=5).contains(&self.rivals.len())
            || self.rivals.iter().any(|&r| r < 0)
            || self.rivals.iter().all(|&r| r == 0)
            || self.pre_final_stats == [0; 3]
            || self
                .pre_final_stats
                .iter()
                .any(|v| !(0..=LEGEND_STAT_CAP).contains(v))
            || self
                .post_exam_stats_gain
                .iter()
                .any(|v| !(0..=LEGEND_STAT_CAP).contains(v))
            || self.midterm_rank.is_some_and(|r| !(1..=3).contains(&r))
            || self.midterm_score.is_some_and(|s| s < 0)
            || self.rival_mult.is_some_and(|v| !v.is_finite() || v <= 0.0)
            || !self.opportunity_cost.is_finite()
            || self.opportunity_cost < 0.0
        {
            return Err(invalid("invalid final ranking, stats or cost"));
        }
        let mut sorted = self.rivals.clone();
        sorted.sort_unstable_by(|a, b| b.cmp(a));
        let above = usize::from(self.rank - 1);
        let ceiling = if above == 0 {
            None
        } else {
            Some(sorted[above.min(sorted.len()) - 1])
        };
        let floor = sorted
            .get(above)
            .copied()
            .unwrap_or(0)
            .max(self.score_min.unwrap_or(0));
        let max = self
            .score_max
            .or(ceiling)
            .map(|s| s.min(ceiling.unwrap_or(s)));
        let score = self
            .score
            .or(max)
            .ok_or_else(|| invalid("missing first-place score"))?;
        if score < floor || max.is_some_and(|m| score > m) {
            return Err(invalid("score conflicts with rank or bounds"));
        }
        Ok(score)
    }

    fn grade(&self, score: i64, rank: u8) -> i32 {
        // The midterm stat award is already present. Add exam-end trigger
        // stats only here so they cannot raise the simulated turn multipliers.
        let stats = std::array::from_fn(|i| self.pre_final_stats[i] + self.post_exam_stats_gain[i]);
        let (mid, place) = self
            .midterm_score
            .zip(self.midterm_rank)
            .unwrap_or_default();
        eval_legend(
            apply_exam_rank_stat_bonus(stats, 0, rank),
            mid,
            place,
            score,
            rank,
        )
        .total
    }
}

/// The player confirmed a worse result replaces the first. Report the
/// best-of-two counterfactual only to expose the bias of ignoring losses.
pub fn price_retry(
    obs: &FinalObservation,
    same: &[i64],
    shuffled: &[i64],
    fresh: &[Vec<i64>],
) -> Result<RetryDecision, ProduceError> {
    let bound = obs.score_bound()?;
    let current = obs.grade(bound, obs.rank);
    let n = same.len();
    if n < 2
        || (!shuffled.is_empty() && shuffled.len() != n)
        || (!fresh.is_empty()
            && (fresh.len() != n
                || fresh
                    .iter()
                    .any(|r| !(3..=5).contains(&r.len()) || r.iter().any(|v| *v < 0))))
    {
        return Err(invalid("incomplete or unmatched retry samples"));
    }
    let mut scenarios = Vec::new();
    let nf = n as f64;
    for (turns, scores) in [("recorded", same), ("reshuffled", shuffled)] {
        if scores.is_empty() {
            continue;
        }
        for opponents in ["observed", "resampled"] {
            if opponents == "resampled" && fresh.is_empty() {
                continue;
            }
            let mut changes = Vec::with_capacity(n);
            let mut passes = 0;
            let mut ss = 0;
            let mut sss = 0;
            for (i, &score) in scores.iter().enumerate() {
                if score < 0 {
                    return Err(invalid("negative retry score"));
                }
                let rivals = if opponents == "observed" {
                    &obs.rivals
                } else {
                    &fresh[i]
                };
                let rank = 1 + rivals.iter().filter(|&&s| s >= score).count() as u8;
                let value = obs.grade(score, rank);
                passes += usize::from(rank <= 3);
                ss += usize::from(value >= 18_000);
                sss += usize::from(value >= 20_000);
                changes.push(f64::from(value - current));
            }
            let mean = changes.iter().sum::<f64>() / nf;
            let positive = changes.iter().map(|x| x.max(0.0)).sum::<f64>() / nf;
            let gain = mean;
            let variance = changes.iter().map(|&x| (x - gain).powi(2)).sum::<f64>() / (nf - 1.0);
            let se = (variance / nf).sqrt();
            scenarios.push(Scenario {
                turns,
                opponents,
                mean_score: scores.iter().map(|v| *v as f64).sum::<f64>() / nf,
                last_expected: current as f64 + mean,
                best_expected: current as f64 + positive,
                expected_evaluation: current as f64 + gain,
                delta: gain,
                se,
                // POLICY[RETRY-01] Discount uncertain gains before comparing the limiting scenario.
                lower_gain: gain - 1.96 * se - obs.opportunity_cost,
                improve_probability: changes.iter().filter(|&&x| x > 0.).count() as f64 / nf,
                worse_probability: changes.iter().filter(|&&x| x < 0.).count() as f64 / nf,
                pass_probability: passes as f64 / nf,
                ss_plus_probability: obs
                    .midterm_score
                    .zip(obs.midterm_rank)
                    .map(|_| ss as f64 / nf),
                sss_probability: obs
                    .midterm_score
                    .zip(obs.midterm_rank)
                    .map(|_| sss as f64 / nf),
            });
        }
    }
    let limiting = scenarios
        .iter()
        .min_by(|a, b| a.lower_gain.total_cmp(&b.lower_gain))
        .unwrap();
    let retry = limiting.lower_gain > 0.;
    let cost_note = if obs.opportunity_cost > 0. {
        format!(", cost {:.0}", obs.opportunity_cost)
    } else {
        String::new()
    };
    Ok(RetryDecision {
        retry,
        reason: format!(
            "{}: limiting {} turns / {} opponents, mean gain {:+.1}, SE {:.1}{}, lower net gain {:+.1}",
            if retry { "retry" } else { "keep" },
            limiting.turns,
            limiting.opponents,
            limiting.delta,
            limiting.se,
            cost_note,
            limiting.lower_gain,
        ),
        semantics: obs.semantics,
        deals: n,
        rollouts_per_move: SEARCH_ROLLOUTS,
        current_score_bound: bound,
        score_is_bound: obs.score.is_none(),
        current_evaluation: current,
        midterm_included: obs.midterm_score.zip(obs.midterm_rank).is_some(),
        expected_evaluation: limiting.expected_evaluation,
        delta: limiting.delta,
        se: limiting.se,
        opportunity_cost: obs.opportunity_cost,
        lower_gain: limiting.lower_gain,
        improve_probability: limiting.improve_probability,
        scenarios,
    })
}

/// Scale master rival bands to the observed field using the recorded Challenge
/// multiplier when known, otherwise normalizing the top-three master medians.
fn rival_scale(obs: &FinalObservation, ranges: &[RivalEntry]) -> Option<f64> {
    if !(3..=5).contains(&ranges.len()) {
        return None;
    }
    let mut centers: Vec<f64> = ranges.iter().map(|r| (r.min + r.max) as f64 / 2.).collect();
    centers.sort_by(|a, b| b.total_cmp(a));
    let mut rivals = obs.rivals.clone();
    rivals.sort_unstable_by(|a, b| b.cmp(a));
    // POLICY[RETRY-02] Infer missing rival scale from the observed top three.
    let scale = obs.rival_mult.unwrap_or_else(|| {
        rivals.iter().take(3).map(|x| *x as f64).sum::<f64>() / centers[..3].iter().sum::<f64>()
    });
    (scale.is_finite() && scale > 0.).then_some(scale)
}

/// Build scaled rival score bands for the final exam's [`BattleUtility`] curve so search
/// optimizes against the observed field placements (matching live `road.py`), falling back
/// to observed point rivals when master bands are unavailable.
fn exam_rival_bands(obs: &FinalObservation, ranges: Option<&[RivalEntry]>) -> Vec<(i64, i64)> {
    if let Some(ranges) = ranges {
        if let Some(scale) = rival_scale(obs, ranges) {
            let mut bands: Vec<(i64, i64)> = ranges
                .iter()
                .map(|r| {
                    let lo = (r.min as f64 * scale).round() as i64;
                    let hi = (r.max as f64 * scale).round() as i64;
                    (lo.min(hi), lo.max(hi))
                })
                .collect();
            bands.sort_unstable_by(|a, b| b.1.cmp(&a.1));
            return bands;
        }
    }
    let mut rivals = obs.rivals.clone();
    rivals.sort_unstable_by(|a, b| b.cmp(a));
    rivals.into_iter().map(|r| (r, r)).collect()
}

fn fresh_opponents(
    obs: &FinalObservation,
    ranges: &[RivalEntry],
    opts: RolloutOptions,
) -> Vec<Vec<i64>> {
    let Some(scale) = rival_scale(obs, ranges) else {
        return vec![];
    };
    let mut rng = Rng::seed_from_u64(opts.seed0 ^ 0x726976616c73);
    (0..opts.deals)
        .map(|_| {
            ranges
                .iter()
                .map(|r| {
                    let width = (r.max - r.min).max(0) as usize + 1;
                    ((r.min + rng.gen_range(width) as i64) as f64 * scale).round() as i64
                })
                .collect()
        })
        .collect()
}

/// Search independent complete games with the captured deck, custom rules,
/// restored drinks, stage events and items. Pair the same draws on the
/// observed order and a permuted prefix preserving the last three turns.
pub fn evaluate_final_retry(
    spec: &ProduceStageSpec,
    obs: &FinalObservation,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<RetryDecision, ProduceError> {
    obs.score_bound()?;
    if opts.deals < 2 || spec.exam_kind.as_deref() != Some("final") {
        return Err(invalid(
            "need a final exam, at least two deals and the search policy",
        ));
    }
    let norm = normalize_stage_spec(spec, master)?;
    if norm.is_lesson || norm.setup.turn_types.len() != 12 || spec.stamina <= 0 {
        return Err(invalid("need the complete twelve-turn Legend exam start"));
    }
    let plan = infer_plan(&norm, &[], cards);
    // POLICY[PICK-03] Align final retry rollouts with live road.py / sim.rs policy routing.
    let default_heuristic = should_use_heuristic_for_deck(plan, &norm.deck, cards, &norm.custom_cards);
    let uses_heuristic = resolve_use_heuristic(spec.battle_policy.unwrap_or_default(), default_heuristic);
    if !uses_heuristic && model.is_none() {
        return Err(invalid(
            "need a final exam, at least two deals and the search policy",
        ));
    }
    let battle_model = if uses_heuristic { None } else { model };
    let deck = norm.resolve_deck(&norm.deck, cards)?;
    let (pool, ids) = CardPool::build(&deck, cards);
    let pool = Arc::new(pool);
    let slots = resolve_drink_slots(&norm.drinks, drinks)?;
    let exam_spec = master.and_then(|m| m.exam_spec("final", spec.idol.as_deref(), None, None));
    let rival_bands = exam_rival_bands(obs, exam_spec.as_ref().map(|ex| ex.rivals.as_slice()));
    let util = battle_utility_for_exam(18, 18, &rival_bands, 0, None);
    let deal = |i: usize| {
        let seed = opts.seed0.wrapping_add(i as u64);
        let mut stage = norm.setup.clone();
        let mut play = |randomize| {
            if randomize {
                let mut rng = Rng::seed_from_u64(seed ^ 0x6f72646572);
                let n = stage.turn_types.len() - 3;
                for k in (1..n).rev() {
                    let j = rng.gen_range(k + 1);
                    stage.turn_types.swap(k, j);
                    stage.mults.swap(k, j);
                }
            }
            let (mut state, rng) = build_keyed_state(Arc::clone(&pool), &ids, &stage, seed, true);
            state.set_drink_slots(slots.clone());
            state.set_utility(Some(util.clone()));
            play_searched_battle(
                state,
                rng,
                seed,
                Objective::Mean,
                SEARCH_ROLLOUTS,
                battle_model,
                spec.plan_weights,
            )
            .score
        };
        (play(false), play(true))
    };
    let workers = gk_exam::clamp_workers(
        opts.workers
            .max(1)
            .min(opts.deals)
            .min(std::thread::available_parallelism().map_or(1, usize::from)),
    );
    let results = if workers <= 1 {
        (0..opts.deals).map(&deal).collect::<Vec<_>>()
    } else {
        std::thread::scope(|scope| {
            let mut jobs = Vec::new();
            for chunk in (0..opts.deals).step_by(opts.deals.div_ceil(workers)) {
                let end = opts.deals.min(chunk + opts.deals.div_ceil(workers));
                let f = &deal;
                jobs.push(scope.spawn(move || (chunk..end).map(f).collect::<Vec<_>>()));
            }
            jobs.into_iter()
                .flat_map(|j| j.join().unwrap())
                .collect::<Vec<_>>()
        })
    };
    let (same, shuffled): (Vec<_>, Vec<_>) = results.into_iter().unzip();
    let fresh = exam_spec
        .map(|ex| fresh_opponents(obs, &ex.rivals, opts))
        .unwrap_or_default();
    price_retry(obs, &same, &shuffled, &fresh)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn observed() -> FinalObservation {
        FinalObservation {
            score: Some(175135),
            rank: 3,
            rivals: vec![387596, 256693, 143025, 121901, 60000],
            pre_final_stats: [1361, 928, 2422],
            post_exam_stats_gain: [0, 0, 37],
            midterm_score: Some(74393),
            midterm_rank: Some(1),
            ..Default::default()
        }
    }

    #[test]
    fn final_retry_counts_losing_the_first_result() {
        let d = price_retry(&observed(), &[185000, 100000, 120000, 80000], &[], &[]).unwrap();
        assert_eq!(d.current_evaluation, 15893);
        assert!(d.scenarios[0].best_expected > d.current_evaluation as f64);
        assert!(d.scenarios[0].last_expected < d.current_evaluation as f64);
        assert!(!d.retry);
        assert_eq!(d.scenarios[0].worse_probability, 0.75);
    }

    #[test]
    fn final_retry_needs_upside_after_variance_cost_and_risk() {
        let mut o = observed();
        let scores = [300000; 8];
        let favorable = price_retry(&o, &scores, &scores, &[]).unwrap();
        assert!(favorable.retry);
        assert!(favorable.lower_gain > 0.);
        assert_eq!(favorable.scenarios[0].ss_plus_probability, Some(1.));
        assert!(!price_retry(&o, &scores, &[50000; 8], &[]).unwrap().retry);
        assert!(
            !price_retry(
                &o,
                &[210000; 8],
                &[],
                &vec![vec![450000, 400000, 350000]; 8]
            )
            .unwrap()
            .retry
        );
        let noisy = price_retry(&o, &[500000, 100000], &[], &[]).unwrap();
        assert!(noisy.delta > 0. && !noisy.retry);
        o.opportunity_cost = favorable.delta;
        assert!(!price_retry(&o, &scores, &[], &[]).unwrap().retry);
    }

    #[test]
    fn final_retry_accepts_bounded_failure_and_rejects_incoherent_rankings() {
        let mut o = observed();
        o.score = None;
        o.rank = 4;
        let d = price_retry(&o, &[200000; 8], &[], &[]).unwrap();
        assert!(d.retry && d.score_is_bound);
        assert_eq!(d.current_score_bound, 143025);
        o.midterm_score = None;
        let partial = price_retry(&o, &[200000; 8], &[], &[]).unwrap();
        assert!(!partial.midterm_included);
        assert_eq!(partial.delta, d.delta);
        o.rank = 1;
        assert!(o.score_bound().is_err());
        o.rank = 4;
        o.score = Some(200000);
        assert!(o.score_bound().is_err());
        o.rivals.truncate(2);
        assert!(o.score_bound().is_err());
    }

    #[test]
    fn final_retry_aligns_heuristic_routing_with_live_policy() {
        let mut cards = BTreeMap::new();
        for (name, plan) in [
            ("sense_card", "センス"),
            ("logic_card", "ロジック"),
            ("anom_card", "アノマリー"),
        ] {
            cards.insert(
                name.to_string(),
                Card {
                    name: name.to_string(),
                    plan: plan.to_string(),
                    card_type: gk_rules::CardType::Active,
                    rarity: "R".to_string(),
                    upgraded: false,
                    cost: 1,
                    direct: false,
                    res_costs: vec![],
                    conds: vec![],
                    effects: vec![gk_rules::Effect::Score {
                        value: 10,
                        times: 1,
                        focus_mult: 1.0,
                        good_mult: 1.0,
                        enth_mult: 1.0,
                        fp_pct: 0,
                        per_used: None,
                    }],
                    once: false,
                    unique: false,
                    start_in_hand: false,
                    lines: vec![],
                    unknown: vec![],
                    tags: std::collections::BTreeSet::new(),
                },
            );
        }
        let drinks = BTreeMap::new();
        let make_spec = |card: &str, plan: &str| -> ProduceStageSpec {
            serde_json::from_value(serde_json::json!({
                "plan": plan,
                "exam_kind": "final",
                "deck": vec![card; 6],
                "stamina": 30,
                "max_stamina": 30,
                "turns": vec!["vo", "da", "vi", "vo", "da", "vi", "vo", "da", "vi", "vo", "da", "vi"],
                "mults": {"vo": 10.0, "da": 10.0, "vi": 10.0}
            }))
            .unwrap()
        };
        let opts = RolloutOptions {
            deals: 2,
            seed0: 42,
            workers: 1,
        };
        // All plans (Sense, Logic, Anomaly) route to heuristic playouts (`None`) by default.
        let sense_res =
            evaluate_final_retry(&make_spec("sense_card", "センス"), &observed(), &cards, &drinks, None, opts, None);
        assert!(sense_res.is_ok(), "Sense final retry should use heuristic: {sense_res:?}");
        let logic_res =
            evaluate_final_retry(&make_spec("logic_card", "ロジック"), &observed(), &cards, &drinks, None, opts, None);
        assert!(logic_res.is_ok(), "Logic final retry should use heuristic: {logic_res:?}");
        let anom_res =
            evaluate_final_retry(&make_spec("anom_card", "アノマリー"), &observed(), &cards, &drinks, None, opts, None);
        assert!(anom_res.is_ok(), "Anomaly final retry should use heuristic: {anom_res:?}");

        // Per-loadout battle_policy overrides default routing cleanly.
        let mut anom_heur = make_spec("anom_card", "アノマリー");
        anom_heur.battle_policy = Some(gk_exam::BattlePolicyMode::Heuristic);
        anom_heur.plan_weights = Some(gk_exam::PlanWeights::default_plan());
        let anom_heur_res =
            evaluate_final_retry(&anom_heur, &observed(), &cards, &drinks, None, opts, None);
        assert!(
            anom_heur_res.is_ok(),
            "battle_policy=heuristic should bypass distilled model: {anom_heur_res:?}"
        );

        let mut sense_distilled = make_spec("sense_card", "センス");
        sense_distilled.battle_policy = Some(gk_exam::BattlePolicyMode::Distilled);
        let sense_distilled_res =
            evaluate_final_retry(&sense_distilled, &observed(), &cards, &drinks, None, opts, None);
        assert!(
            sense_distilled_res.is_err(),
            "battle_policy=distilled must fail closed when model is None"
        );
    }

    #[test]
    fn final_retry_exam_rival_bands_scales_master_and_falls_back_to_observed() {
        let mut o = observed();
        let ranges = vec![
            RivalEntry { place: 1, min: 120_000, max: 140_000 },
            RivalEntry { place: 2, min: 80_000, max: 90_000 },
            RivalEntry { place: 3, min: 45_000, max: 55_000 },
        ];
        // Explicit rival_mult scales master bands directly and sorts descending.
        o.rival_mult = Some(2.5);
        let explicit = exam_rival_bands(&o, Some(&ranges));
        assert_eq!(explicit, vec![(300_000, 350_000), (200_000, 225_000), (112_500, 137_500)]);

        // Missing rival_mult infers scale from top-3 observed rivals / top-3 master centers.
        o.rival_mult = None;
        let inferred = exam_rival_bands(&o, Some(&ranges));
        let expected_scale: f64 =
            (387_596.0 + 256_693.0 + 143_025.0) / (130_000.0 + 85_000.0 + 50_000.0);
        assert_eq!(
            inferred[0],
            (
                (120_000.0 * expected_scale).round() as i64,
                (140_000.0 * expected_scale).round() as i64
            )
        );

        // Missing master falls back to sorted observed point bands.
        let fallback = exam_rival_bands(&o, None);
        assert_eq!(
            fallback,
            vec![
                (387_596, 387_596),
                (256_693, 256_693),
                (143_025, 143_025),
                (121_901, 121_901),
                (60_000, 60_000),
            ]
        );
    }

    #[test]
    fn final_retry_opportunity_cost_separates_free_and_ticket_decisions() {
        let mut o = observed();
        // Scores that improve modestly (~+448 Eval with zero SE): free approves, ticket rejects.
        let marginal_scores = [205_000; 8];
        let free = price_retry(&o, &marginal_scores, &marginal_scores, &[]).unwrap();
        assert_eq!(free.opportunity_cost, 0.0);
        assert!(free.retry && free.lower_gain > 0.0 && free.lower_gain < 600.0);
        assert!(!free.reason.contains("cost "));

        o.opportunity_cost = 600.0;
        let ticket_marginal = price_retry(&o, &marginal_scores, &marginal_scores, &[]).unwrap();
        assert_eq!(ticket_marginal.opportunity_cost, 600.0);
        assert!(!ticket_marginal.retry);
        assert!((ticket_marginal.lower_gain - (free.lower_gain - 600.0)).abs() < 1e-6);
        assert!(ticket_marginal.reason.contains("cost 600"));

        // Strong rescue (1st place) still clears the ticket opportunity cost.
        let strong_scores = [420_000; 8];
        let ticket_strong = price_retry(&o, &strong_scores, &strong_scores, &[]).unwrap();
        assert!(ticket_strong.retry && ticket_strong.lower_gain > 0.0);
    }

    #[test]
    fn final_retry_does_not_repeat_legend_card_and_uses_observed_rivals() {
        // Wave 78H: evaluate_final_retry must parameterize BattleUtility with obs.rivals
        // (not generic legend_final()) and must respect Legend RepeatNext immunity.
        let mut cards = BTreeMap::new();
        cards.insert(
            "国民的アイドル+".to_string(),
            Card {
                name: "国民的アイドル+".to_string(),
                plan: "センス".to_string(),
                card_type: gk_rules::CardType::Mental,
                rarity: "SSR".to_string(),
                upgraded: true,
                cost: 0,
                direct: false,
                res_costs: vec![],
                conds: vec![],
                effects: vec![
                    gk_rules::Effect::RepeatNext {
                        n: 1,
                        active_only: false,
                        turns: None,
                        uses: 1,
                        filter: String::new(),
                    },
                    gk_rules::Effect::ExtraPlay { n: 1 },
                ],
                once: true,
                unique: false,
                start_in_hand: false,
                lines: vec![],
                unknown: vec![],
                tags: std::collections::BTreeSet::new(),
            },
        );
        cards.insert(
            "最高傑作".to_string(),
            Card {
                name: "最高傑作".to_string(),
                plan: "センス".to_string(),
                card_type: gk_rules::CardType::Active,
                rarity: "legend".to_string(),
                upgraded: false,
                cost: 0,
                direct: false,
                res_costs: vec![],
                conds: vec![],
                effects: vec![gk_rules::Effect::Score {
                    value: 100,
                    times: 1,
                    focus_mult: 1.0,
                    good_mult: 1.0,
                    enth_mult: 1.0,
                    fp_pct: 0,
                    per_used: None,
                }],
                once: true,
                unique: false,
                start_in_hand: false,
                lines: vec![],
                unknown: vec![],
                tags: std::collections::BTreeSet::new(),
            },
        );
        let drinks = BTreeMap::new();
        // Deck of 1x 国民的アイドル+ + 5x 最高傑作 (all once, 12 turns at 10x mult):
        // With Legend RepeatNext immunity, max total score across the whole battle is 5 * 100 * 10 = 5,000.
        // Without immunity, 国民的アイドル+ would double one 最高傑作 to 6,000!
        let spec: ProduceStageSpec = serde_json::from_value(serde_json::json!({
            "plan": "センス",
            "exam_kind": "final",
            "deck": ["国民的アイドル+", "最高傑作", "最高傑作", "最高傑作", "最高傑作", "最高傑作"],
            "stamina": 30,
            "max_stamina": 30,
            "turns": vec!["vo", "da", "vi", "vo", "da", "vi", "vo", "da", "vi", "vo", "da", "vi"],
            "mults": {"vo": 10.0, "da": 10.0, "vi": 10.0}
        }))
        .unwrap();
        let obs = FinalObservation {
            score: Some(5_000),
            rank: 4,
            rivals: vec![400_000, 270_000, 140_000, 4_000],
            pre_final_stats: [1500, 1200, 2000],
            rival_mult: Some(2.25),
            ..Default::default()
        };
        let opts = RolloutOptions {
            deals: 4,
            seed0: 7,
            workers: 1,
        };
        let res = evaluate_final_retry(&spec, &obs, &cards, &drinks, None, opts, None).unwrap();
        for sc in &res.scenarios {
            assert!(
                sc.mean_score <= 5_000.0,
                "Legend card must not repeat under 国民的アイドル+ (got mean_score={})",
                sc.mean_score
            );
        }
        assert!(!res.retry, "cannot beat 5,000 ceiling without Legend repeat hallucination");
    }
}
