//! Compare affordable consultation choices against holding points, over
//! attainable future R+ counts. No probability is assigned to an unknown drop.
use std::collections::{BTreeMap, BTreeSet};

use gk_exam::DistillModel;
use gk_rules::{Card, CmpOp, Cond, Drink, Effect};
use serde::{Deserialize, Serialize};

use crate::pick::{
    ProduceError, ProduceStageSpec, RolloutOptions, add_card_to_deck, eval_deck,
    normalize_stage_spec, paired_stats,
};
use crate::reroll::{offer_pool, sample_pool};

use crate::ProduceMaster;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct ShopAction {
    pub kind: String,
    pub target: String,
    pub price: i32,
}

#[derive(Debug, Serialize)]
pub struct PathValue {
    pub future_net: usize,
    pub rare: usize,
    pub active: bool,
    pub mean_score: f64,
    pub delta: f64,
    pub se: f64,
}

#[derive(Debug, Serialize)]
pub struct ShopPlan {
    pub actions: Vec<ShopAction>,
    pub price: i32,
    pub paths: Vec<PathValue>,
    pub worst_regret: f64,
}

#[derive(Debug, Serialize)]
pub struct ShopForecast {
    pub threshold: usize,
    pub rare: usize,
    pub reward_weeks: Vec<u32>,
    pub scheduled_ceiling: usize,
    pub affordable_ceiling: usize,
    pub sample_cards: Vec<String>,
    pub deals_per_path: usize,
    pub plans: Vec<ShopPlan>,
    pub recommended: Option<ShopAction>,
    pub advantage_over_hold: f64,
}

fn threshold(spec: &ProduceStageSpec) -> Option<usize> {
    removal_threshold(&spec.items)
}

pub(crate) fn removal_threshold(items: &[Vec<Effect>]) -> Option<usize> {
    // Require the actual compiled item condition and effect together.
    for item in items {
        for effect in item {
            if let Effect::StageStart { then } = effect {
                for nested in then {
                    if let Effect::If {
                        cond:
                            Cond::DeckRarityGe {
                                name,
                                op: CmpOp::Ge,
                                value,
                                negate: false,
                            },
                        then: effects,
                    } = nested
                    {
                        if *value > 0
                            && name.eq_ignore_ascii_case("R")
                            && effects.iter().any(
                                |e| matches!(e, Effect::Zone { op, .. } if op == "remove_basic"),
                            )
                        {
                            return Some(*value as usize);
                        }
                    }
                }
            }
        }
    }
    None
}

pub(crate) fn rare(card: &Card) -> bool {
    matches!(
        card.rarity.to_ascii_uppercase().as_str(),
        "R" | "SR" | "SSR" | "LEGEND"
    )
}

// POLICY[SHOP-01] Approximate the remaining opportunity to grow the deck.
fn future_weeks(spec: &ProduceStageSpec, master: &ProduceMaster) -> Vec<u32> {
    let mut weeks = vec![];
    let mut triggers = spec.challenge_triggers;
    for week in spec.week.unwrap_or_default() + 1..master.total_weeks() {
        let Some(slot) = master.week_schedule(week) else {
            continue;
        };
        let has = |kind| slot.steps.iter().any(|s| s == kind);
        if has("legend_lesson") || has("school") || (has("allowance") && !has("consult")) {
            weeks.push(week);
        }
        if has("school")
            && spec
                .challenge
                .as_ref()
                .is_some_and(|c| triggers.on_school_end(c))
        {
            weeks.push(week);
        }
    }
    weeks
}

fn add(
    spec: &mut ProduceStageSpec,
    name: &str,
    cards: &BTreeMap<String, Card>,
    custom: &BTreeMap<String, Card>,
) -> bool {
    let deck = add_card_to_deck(&spec.deck, name, cards, custom);
    if deck == spec.deck {
        return false;
    }
    if deck.len() > spec.deck.len() {
        if let Some(c) = &spec.challenge {
            spec.challenge_triggers.on_card_acquired(c, deck.len());
        }
    }
    spec.deck = deck;
    true
}

fn legal_next(
    spec: &ProduceStageSpec,
    action: &ShopAction,
    cards: &BTreeMap<String, Card>,
    custom: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    capacity: usize,
) -> Option<ProduceStageSpec> {
    let mut state = spec.clone();
    let name = &action.target;
    match action.kind.as_str() {
        "buy_card" => {
            let card = cards.get(name)?;
            if !rare(card)
                || spec
                    .plan
                    .as_ref()
                    .is_some_and(|p| card.plan != *p && card.plan != "フリー")
                || !add(&mut state, name, cards, custom)
            {
                return None;
            }
        }
        "delete" if state.deck.len() > 1 => {
            let i = state.deck.iter().position(|n| n == name)?;
            state.deck.remove(i);
        }
        "upgrade" => {
            let i = state.deck.iter().position(|n| n == name)?;
            let upgraded = format!("{name}+");
            if !cards.contains_key(&upgraded) {
                return None;
            }
            state.deck[i] = upgraded;
        }
        "buy_drink" if state.drinks.len() < capacity && drinks.contains_key(name) => {
            state.drinks.push(name.clone());
        }
        _ => return None,
    }
    Some(state)
}

// POLICY[SHOP-02] Minimize worst regret after a one-error discount, favoring lower cost.
fn choose(plans: &mut [ShopPlan]) -> (Option<ShopAction>, f64) {
    // One paired standard error of caution. Compare worst shortfall across
    // possible net gains, including no gains, rather than guessing their odds.
    let bound = |v: &PathValue| v.delta - v.se;
    let best: Vec<_> = (0..plans[0].paths.len())
        .map(|i| plans.iter().map(|p| bound(&p.paths[i])).fold(0., f64::max))
        .collect();
    for plan in plans.iter_mut() {
        plan.worst_regret = plan
            .paths
            .iter()
            .zip(&best)
            .map(|(value, high)| high - bound(value))
            .fold(0., f64::max);
    }
    let hold = plans[0].worst_regret;
    plans.sort_by(|a, b| {
        a.worst_regret
            .total_cmp(&b.worst_regret)
            .then(a.price.cmp(&b.price))
    });
    (
        plans[0].actions.first().cloned(),
        hold - plans[0].worst_regret,
    )
}

/// Call only on an observed, priced shelf. The first action alone is eligible
/// for execution. A proposed second purchase requires a new shelf observation.
pub fn forecast(
    spec: &ProduceStageSpec,
    budget: i32,
    offers: &[ShopAction],
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: &ProduceMaster,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Option<ShopForecast>, ProduceError> {
    let Some(threshold) = threshold(spec) else {
        return Ok(None);
    };
    if spec.exam_kind.as_deref() != Some("final")
        || spec.week.is_none()
        || spec.week >= Some(master.total_weeks())
        || spec.is_lesson
        || budget <= 0
    {
        return Ok(None);
    }
    // The screen exposes at most four card slots. Do not enumerate
    // subsets of a malformed, unbounded stock list.
    if offers.iter().filter(|a| a.kind == "buy_card").count() > 4 {
        return Err(ProduceError::InvalidConfig(
            "unverified consultation stock".into(),
        ));
    }
    let norm = normalize_stage_spec(spec, Some(master))?;
    let custom = &norm.custom_cards;
    let count = |deck: &[String]| {
        deck.iter()
            .filter(|n| custom.get(*n).or_else(|| cards.get(*n)).is_some_and(rare))
            .count()
    };
    let rare = count(&spec.deck);
    let reward_weeks = future_weeks(spec, master);
    let capacity = master.scenario.settings.drink_limit.max(0) as usize;
    let mut baskets = vec![(Vec::<ShopAction>::new(), spec.clone(), 0)];
    let mut seen = BTreeSet::new();
    // Enumerate only the distinct, actually observed card slots. Fold
    // duplicate labels to a single cheapest copy when slot IDs are unknown.
    // POLICY[SHOP-01] Keep the cheapest duplicate and restrict bundles to trigger paths.
    let mut sorted = offers.to_vec();
    sorted.sort_by_key(|a| a.price);
    for action in sorted {
        if action.price <= 0
            || action.price > budget
            || !seen.insert((action.kind.clone(), action.target.clone()))
        {
            continue;
        }
        let Some(next) = legal_next(spec, &action, cards, custom, drinks, capacity) else {
            continue;
        };
        if action.kind == "buy_card" {
            let end = baskets.len();
            for i in 1..end {
                let (prior, state, price) = &baskets[i];
                if *price > budget - action.price || prior[0].kind != "buy_card" {
                    continue;
                }
                let Some(joined) = legal_next(state, &action, cards, custom, drinks, capacity)
                else {
                    continue;
                };
                // Only add a multi-purchase plan if every bought copy counts
                // and the combination can activate the item with scheduled gains.
                if count(&joined.deck) != rare + prior.len() + 1 {
                    continue;
                }
                let mut actions = prior.clone();
                actions.push(action.clone());
                baskets.push((actions, joined, price + action.price));
            }
        }
        baskets.push((vec![action.clone()], next, action.price));
    }
    let scheduled_ceiling = rare + reward_weeks.len();
    let affordable_ceiling = baskets
        .iter()
        .map(|(_, s, _)| count(&s.deck) + reward_weeks.len())
        .max()
        .unwrap_or(scheduled_ceiling);
    // No threshold transition is possible using this shelf. Keep the ordinary
    // ranker rather than pricing an invented future shop or event.
    if affordable_ceiling < threshold {
        return Ok(Some(ShopForecast {
            threshold,
            rare,
            reward_weeks,
            scheduled_ceiling,
            affordable_ceiling,
            sample_cards: vec![],
            deals_per_path: 0,
            plans: vec![],
            recommended: None,
            advantage_over_hold: 0.,
        }));
    }
    baskets.retain(|(a, s, _)| {
        a.len() <= 1
            || (scheduled_ceiling < threshold && count(&s.deck) + reward_weeks.len() >= threshold)
    });
    let pool = offer_pool(norm.plan.as_deref(), &[], cards, Some(master));
    let available: Vec<_> = pool
        .into_iter()
        .filter(|n| {
            add_card_to_deck(&spec.deck, n, cards, custom).len() > spec.deck.len()
                && !offers
                    .iter()
                    .any(|o| o.kind == "buy_card" && o.target.trim_end_matches('+') == n)
        })
        .collect();
    // POLICY[SHOP-01] Use one sampled reward sequence across all basket sizes.
    let sample_cards = sample_pool(&available, reward_weeks.len(), opts.seed0);
    if sample_cards.len() != reward_weeks.len() {
        return Ok(None);
    }
    let mut plans: Vec<_> = baskets
        .iter()
        .map(|(a, _, price)| ShopPlan {
            actions: a.clone(),
            price: *price,
            paths: vec![],
            worst_regret: 0.,
        })
        .collect();
    for n in 0..=reward_weeks.len() {
        let mut base = vec![];
        for ((_, state, _), plan) in baskets.iter_mut().zip(plans.iter_mut()) {
            if n > 0 {
                add(state, &sample_cards[n - 1], cards, custom);
            }
            let row = eval_deck(state, cards, drinks, Some(master), opts, model)?;
            if base.is_empty() {
                base = row.scores.clone();
            }
            let (_, delta, _, se) = paired_stats(&row.scores, &base);
            let active = count(&state.deck) >= threshold;
            plan.paths.push(PathValue {
                future_net: n,
                rare: count(&state.deck),
                active,
                mean_score: row.mean,
                delta,
                se,
            });
        }
    }
    let (recommended, advantage_over_hold) = choose(&mut plans);
    Ok(Some(ShopForecast {
        threshold,
        rare,
        reward_weeks,
        scheduled_ceiling,
        affordable_ceiling,
        sample_cards,
        deals_per_path: opts.deals.max(1),
        plans,
        recommended,
        advantage_over_hold,
    }))
}
