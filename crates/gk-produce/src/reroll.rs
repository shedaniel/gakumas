//! Skill-card offer reroll decision (`take` / `skip` / `reroll`).
//!
//! The live offer screen shows 3 cards plus a `再抽選` button with a small per-run count.
//! A reroll replaces all three offers with a fresh draw. We value it by Monte Carlo over the
//! offer pool:
//!
//! 1. Evaluate the current offers and a deterministic sample of the pool in ONE coupled
//!    [`rank_cards`] call, so every Δ (deck value gain vs not adding a card) shares the same deals.
//! 2. `ev_reroll` = expected best-of-3 Δ over a fresh draw, computed exactly from the sampled pool
//!    Δs (draw without replacement, floored at 0 when skipping is allowed).
//! 3. Reroll iff `ev_reroll - best_here > cost + se_k * se(best)`, where `cost` is the option value
//!    of the reroll we would no longer hold (only charged when it is our last one).
//!
//! The reroll itself is free of jewels/items (enforced separately by the guard); only the
//! limited per-run count is spent.

use std::collections::{BTreeMap, BTreeSet};

use gk_exam::DistillModel;
use gk_rules::{Card, CardType, Drink};
use serde::{Deserialize, Serialize};

use crate::master::ProduceMaster;
use crate::pick::{
    PickEval, ProduceError, ProduceStageSpec, RolloutOptions, infer_plan, normalize_stage_spec,
    rank_cards,
};

/// Tunables for [`decide_offer_reroll`].
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct RerollParams {
    /// Pool cards evaluated to estimate the reroll value.
    pub pool_sample: usize,
    /// Cards per offer page.
    pub draws: usize,
    /// Rerolls allowed per page (hiro: at most 1).
    pub max_per_page: u32,
    /// Required margin in standard errors of the best current offer.
    pub se_k: f64,
    /// Scale on the reserve option value charged when spending the last reroll.
    pub reserve_scale: f64,
}

impl Default for RerollParams {
    fn default() -> Self {
        Self {
            // POLICY[OFFER-01] Bound the pool and approximate a replacement with three draws.
            pool_sample: 24,
            draws: 3,
            // POLICY[OFFER-02] Limit page-level redraw opportunities in the scorer.
            max_per_page: 1,
            // POLICY[OFFER-02] Charge for noisy current estimates and scarce redraws.
            se_k: 0.5,
            reserve_scale: 1.0,
        }
    }
}

/// Outcome of one offer-page decision.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RerollDecision {
    /// `take`, `skip` or `reroll`.
    pub action: String,
    /// Card to take when `action == "take"`.
    pub pick: Option<String>,
    /// Best Δ available now (0 when skipping is the best).
    pub best_delta: f64,
    /// Expected best-of-draw Δ after a reroll (0 when not evaluated).
    pub ev_reroll: f64,
    /// Option value of the reroll we would give up (0 unless it is our last).
    pub reserve_cost: f64,
    /// Margin the gain had to clear.
    pub threshold: f64,
    pub rerolls_left: u32,
    pub pool_size: usize,
    pub reason: String,
    pub ranked: Vec<PickEval>,
}

/// `E[max]` of `k` cards drawn without replacement from `deltas`, each floored at `floor`.
/// Also returns the `(value, probability)` support of the best-of-`k` distribution.
pub fn best_of_distribution(deltas: &[f64], k: usize, floor: Option<f64>) -> Vec<(f64, f64)> {
    let n = deltas.len();
    if n == 0 || k == 0 {
        return Vec::new();
    }
    let mut xs: Vec<f64> = deltas.to_vec();
    xs.sort_by(|a, b| a.total_cmp(b));
    let k = k.min(n);
    // P(max is the i-th smallest, 1-based) = C(i-1, k-1) / C(n, k).
    let c_nk = binom(n, k);
    xs.iter()
        .enumerate()
        .map(|(i, &x)| {
            let p = binom(i, k - 1) / c_nk;
            (floor.map_or(x, |f| x.max(f)), p)
        })
        .collect()
}

fn binom(n: usize, r: usize) -> f64 {
    if r > n {
        return 0.0;
    }
    let r = r.min(n - r);
    let mut v = 1.0;
    for i in 0..r {
        v *= (n - i) as f64 / (i + 1) as f64;
    }
    v
}

/// Expected best-of-`k` Δ and the option value of holding one more reroll
/// (`E[max(0, ev - B)]` for a future best-of-`k` draw `B`).
pub fn reroll_values(deltas: &[f64], k: usize, floor: Option<f64>) -> (f64, f64) {
    let dist = best_of_distribution(deltas, k, floor);
    let ev: f64 = dist.iter().map(|(v, p)| v * p).sum();
    let opt: f64 = dist.iter().map(|(v, p)| (ev - v).max(0.0) * p).sum();
    (ev, opt)
}

/// Pure decision from already-evaluated values.
///
/// `offers` are the ranked current offers (includes the `None` skip row when allowed),
/// `pool_deltas` are Δs of sampled pool cards from the same coupled evaluation.
pub fn decide_from_values(
    offers: &[PickEval],
    pool_deltas: &[f64],
    allow_skip: bool,
    rerolls_left: u32,
    rerolled_this_page: u32,
    params: RerollParams,
) -> RerollDecision {
    let best = offers
        .iter()
        .max_by(|a, b| a.delta_vs_base.total_cmp(&b.delta_vs_base))
        .cloned();
    let (best_delta, best_se, best_pick) = match &best {
        Some(b) => (b.delta_vs_base, b.se, b.candidate.clone()),
        None => (0.0, 0.0, None),
    };
    let mut d = RerollDecision {
        action: if best_pick.is_some() { "take" } else { "skip" }.to_string(),
        pick: best_pick,
        best_delta,
        ev_reroll: 0.0,
        reserve_cost: 0.0,
        threshold: 0.0,
        rerolls_left,
        pool_size: pool_deltas.len(),
        reason: String::new(),
        ranked: offers.to_vec(),
    };
    if rerolls_left == 0 {
        d.reason = "no rerolls left".into();
        return d;
    }
    if rerolled_this_page >= params.max_per_page {
        d.reason = "per-page reroll cap reached".into();
        return d;
    }
    if pool_deltas.len() < params.draws.max(1) {
        d.reason = "offer pool too small to value a reroll".into();
        return d;
    }
    let floor = allow_skip.then_some(0.0);
    let (ev, opt) = reroll_values(pool_deltas, params.draws, floor);
    // POLICY[OFFER-02] Hold a reserve only for the final roll.
    let cost = if rerolls_left <= 1 { opt * params.reserve_scale } else { 0.0 };
    let threshold = cost + params.se_k * best_se;
    d.ev_reroll = ev;
    d.reserve_cost = cost;
    d.threshold = threshold;
    if ev - best_delta > threshold {
        d.action = "reroll".into();
        d.pick = None;
        d.reason = format!(
            "reroll: E[best of {}]={ev:+.1} beats best offer {best_delta:+.1} by more than {threshold:.1}",
            params.draws
        );
    } else {
        d.reason = format!(
            "keep best offer {best_delta:+.1}: reroll E[best]={ev:+.1} does not clear +{threshold:.1}"
        );
    }
    d
}

fn mix(mut z: u64) -> u64 {
    z = z.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

// POLICY[OFFER-01] Approximate replacement eligibility from the current page.
/// Cards that can appear in an offer: same plan (or フリー), not upgraded / trouble / 基本 /
/// idol-signature / legend, in the rarities of the current offers, excluding the offers.
pub fn offer_pool(
    plan: Option<&str>,
    offers: &[String],
    cards: &BTreeMap<String, Card>,
    master: Option<&ProduceMaster>,
) -> Vec<String> {
    let sig: BTreeSet<String> = master
        .map(|m| {
            m.idols
                .values()
                .filter(|i| !i.signature_card_name.is_empty())
                .flat_map(|i| [i.signature_card_name.clone(), format!("{}+", i.signature_card_name)])
                .collect()
        })
        .unwrap_or_default();
    let rars: BTreeSet<String> = offers
        .iter()
        .filter_map(|n| cards.get(n))
        .map(|c| c.rarity.to_ascii_uppercase())
        .collect();
    cards
        .iter()
        .filter(|(name, c)| {
            !c.upgraded
                && c.card_type != CardType::Trouble
                && !name.contains("の基本")
                && !sig.contains(name.as_str())
                && !offers.contains(name)
                && matches!(c.rarity.to_ascii_uppercase().as_str(), "R" | "SR" | "SSR")
                && (rars.is_empty() || rars.contains(&c.rarity.to_ascii_uppercase()))
                && plan.is_none_or(|p| c.plan == p || c.plan == "フリー")
        })
        .map(|(n, _)| n.clone())
        .collect()
}

/// Deterministic sample (seeded by `seed` and the offers) of at most `n` pool cards.
pub fn sample_pool(pool: &[String], n: usize, seed: u64) -> Vec<String> {
    let mut keyed: Vec<(u64, &String)> = pool
        .iter()
        .map(|c| {
            let h = c.bytes().fold(seed, |a, b| mix(a ^ u64::from(b)));
            (h, c)
        })
        .collect();
    keyed.sort();
    keyed.into_iter().take(n).map(|(_, c)| c.clone()).collect()
}

/// Decide take / skip / reroll for one skill-card offer page via coupled-deal rollouts.
#[allow(clippy::too_many_arguments)]
pub fn decide_offer_reroll(
    spec: &ProduceStageSpec,
    offers: &[String],
    allow_skip: bool,
    rerolls_left: u32,
    rerolled_this_page: u32,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
    params: RerollParams,
) -> Result<RerollDecision, ProduceError> {
    let can_reroll = rerolls_left > 0 && rerolled_this_page < params.max_per_page;
    let mut cands: Vec<String> = offers.to_vec();
    let mut pool_names: Vec<String> = Vec::new();
    if can_reroll {
        let norm = normalize_stage_spec(spec, master)?;
        let plan = infer_plan(&norm, offers, cards);
        let pool = offer_pool(plan, offers, cards, master);
        let seed = offers.iter().fold(opts.seed0, |a, n| {
            n.bytes().fold(a, |h, b| mix(h ^ u64::from(b)))
        });
        pool_names = sample_pool(&pool, params.pool_sample, seed);
        cands.extend(pool_names.iter().cloned());
    }
    let ranked_all = rank_cards(spec, &cands, allow_skip, cards, drinks, master, opts, model)?;
    let offer_rows: Vec<PickEval> = ranked_all
        .iter()
        .filter(|r| match &r.candidate {
            None => true,
            Some(c) => offers.contains(c),
        })
        .cloned()
        .collect();
    let pool_deltas: Vec<f64> = ranked_all
        .iter()
        .filter(|r| r.candidate.as_ref().is_some_and(|c| pool_names.contains(c)))
        .map(|r| r.delta_vs_base)
        .collect();
    Ok(decide_from_values(
        &offer_rows,
        &pool_deltas,
        allow_skip,
        rerolls_left,
        rerolled_this_page,
        params,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ev(c: Option<&str>, d: f64, se: f64) -> PickEval {
        PickEval {
            produce_forecast: None,
            candidate: c.map(str::to_string),
            mean_score: 100.0 + d,
            delta_vs_base: d,
            win_rate_vs_base: 0.5,
            se,
        }
    }

    #[test]
    fn best_of_distribution_sums_to_one_and_matches_enumeration() {
        let xs = [1.0, 5.0, 2.0, 9.0, 4.0];
        let dist = best_of_distribution(&xs, 3, None);
        let total: f64 = dist.iter().map(|(_, p)| p).sum();
        assert!((total - 1.0).abs() < 1e-12);
        // brute force over all 3-subsets
        let mut sum = 0.0;
        let mut cnt = 0.0;
        for a in 0..5 {
            for b in a + 1..5 {
                for c in b + 1..5 {
                    sum += xs[a].max(xs[b]).max(xs[c]);
                    cnt += 1.0;
                }
            }
        }
        let e: f64 = dist.iter().map(|(v, p)| v * p).sum();
        assert!((e - sum / cnt).abs() < 1e-12);
    }

    #[test]
    fn floor_models_skip() {
        let (ev_floor, _) = reroll_values(&[-5.0, -4.0, -3.0, -2.0], 3, Some(0.0));
        assert_eq!(ev_floor, 0.0);
        let (ev_nofloor, _) = reroll_values(&[-5.0, -4.0, -3.0, -2.0], 3, None);
        assert!(ev_nofloor < 0.0);
    }

    #[test]
    fn weak_offers_with_strong_pool_reroll() {
        let offers = [ev(None, 0.0, 0.0), ev(Some("a"), 1.0, 1.0), ev(Some("b"), -2.0, 1.0)];
        let pool: Vec<f64> = (0..20).map(|i| 5.0 + i as f64).collect();
        let d = decide_from_values(&offers, &pool, true, 2, 0, RerollParams::default());
        assert_eq!(d.action, "reroll", "{}", d.reason);
        assert!(d.ev_reroll > 10.0);
    }

    #[test]
    fn strong_offer_is_taken() {
        let offers = [ev(None, 0.0, 0.0), ev(Some("a"), 40.0, 1.0)];
        let pool: Vec<f64> = (0..20).map(|i| -5.0 + i as f64).collect();
        let d = decide_from_values(&offers, &pool, true, 3, 0, RerollParams::default());
        assert_eq!(d.action, "take");
        assert_eq!(d.pick.as_deref(), Some("a"));
    }

    #[test]
    fn all_negative_offers_skip_when_pool_is_no_better() {
        let offers = [ev(None, 0.0, 0.0), ev(Some("a"), -3.0, 1.0)];
        let pool = vec![-9.0; 10];
        let d = decide_from_values(&offers, &pool, true, 2, 0, RerollParams::default());
        assert_eq!(d.action, "skip");
        assert_eq!(d.pick, None);
    }

    #[test]
    fn no_rerolls_left_or_page_cap_never_rerolls() {
        let offers = [ev(Some("a"), -1.0, 0.0)];
        let pool = vec![50.0; 10];
        let p = RerollParams::default();
        assert_eq!(decide_from_values(&offers, &pool, false, 0, 0, p).action, "take");
        assert_eq!(decide_from_values(&offers, &pool, false, 3, 1, p).action, "take");
    }

    #[test]
    fn last_reroll_is_held_for_marginal_gains() {
        // Spread pool: a modest edge over the offer is not worth burning the only reroll,
        // but is worth it when two remain.
        let offers = [ev(Some("a"), 6.0, 0.0)];
        let pool: Vec<f64> = (0..30).map(|i| i as f64 * 0.5).collect(); // 0..14.5
        let p = RerollParams::default();
        let (ev_r, opt) = reroll_values(&pool, 3, None);
        assert!(ev_r > 6.0 && opt > 0.0);
        let two = decide_from_values(&offers, &pool, false, 2, 0, p);
        let one = decide_from_values(&offers, &pool, false, 1, 0, p);
        assert_eq!(two.action, "reroll");
        assert!(one.reserve_cost > 0.0);
        assert!(one.threshold > two.threshold);
    }

    #[test]
    fn sample_pool_is_deterministic_and_bounded() {
        let pool: Vec<String> = (0..50).map(|i| format!("c{i}")).collect();
        let a = sample_pool(&pool, 10, 7);
        assert_eq!(a, sample_pool(&pool, 10, 7));
        assert_eq!(a.len(), 10);
        assert_ne!(a, sample_pool(&pool, 10, 8));
    }
}
