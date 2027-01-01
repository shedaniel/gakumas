//! Compare observed, mutually exclusive choices using the ordinary Produce runner.
use super::*;
pub use memo::SharedCaches;
use early_shop::future_deck::Action;
use std::collections::HashMap;
use std::hash::{Hash, Hasher};

const RACE_BATCH: usize = 4;
const RACE_MIN_SEEDS: usize = 8;
const RACE_Z: f64 = 2.58;
/// Minimum evaluated paired seeds before early racing may eliminate a candidate
/// with strictly positive `delta_vs_base` (`cand_mean > base_mean`).
const RACE_POS_DELTA_PROTECT_SEEDS: usize = 24;
const ADAPTIVE_DEFAULT_Z: f64 = 1.28;
const ADAPTIVE_DEFAULT_EVPI_EVAL: f64 = 50.0;
const W17_TRAINING_SOLVE_MIN_DEALS: usize = W17_TRAINING_MIN_DEALS;
const W17_TRAINING_SOLVE_SEED_DOMAIN: u64 = 0x5731_3754;

fn is_zero(v: &usize) -> bool {
    *v == 0
}

/// Opt-in speed/accuracy effort tiers for terminal choice comparisons.
/// Default `Lossless` preserves exact Wave 4 bit-exact full evaluation (`0` mismatches).
// POLICY[TERM-01] Configurable approximate speed tiers for terminal comparisons.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Effort {
    #[default]
    Lossless,
    High,
    Balanced,
    #[serde(rename = "semifast")]
    SemiFast,
    Fast,
    #[serde(rename = "turbofast")]
    TurboFast,
}

#[derive(Deserialize)]
pub struct Request {
    pub config: ProduceSimConfig,
    week: u32,
    stats: [i32; 3],
    growth_pct: Option<[f64; 3]>,
    stamina: i32,
    max_stamina: i32,
    p_points: i32,
    deck: Vec<String>,
    drinks: Vec<String>,
    items: Vec<String>,
    #[serde(default)]
    custom_slots: BTreeMap<usize, Vec<usize>>,
    #[serde(default)]
    rests_used: u32,
    #[serde(default)]
    upgrade_count: i32,
    #[serde(default)]
    delete_count: i32,
    #[serde(default)]
    custom_count: usize,
    #[serde(default)]
    rerolls_left: u32,
    #[serde(default)]
    triggers: ChallengeTriggers,
    #[serde(default)]
    support_events: Vec<SupportEventFired>,
    support_counts: Option<Vec<u32>>,
    item_counts: Option<Vec<u32>>,
    midterm_score: Option<i64>,
    midterm_rank: Option<u8>,
    seeds: Vec<u64>,
    choices: Vec<Choice>,
    workers: Option<usize>,
    #[serde(default)]
    training_used: HashSet<usize>,
    /// Opt-in paired sequential racing across root choices (default `false` for bit-exact full evaluation).
    #[serde(default)]
    race_choices: bool,
    /// Optional path to a `produce_value.json` MLP for unbiased control-variate diagnostics.
    #[serde(default)]
    value_model_path: Option<String>,
    /// Opt-in effort tier (`"lossless" | "high" | "balanced" | "semifast" | "fast" | "turbofast"`, default `"lossless"`).
    #[serde(default)]
    pub effort: Effort,
    /// Optional adaptive paired-SE / EVPI refinement cap (total seeds, e.g. `32` or `48`).
    /// When `Some(max_seeds)` with `max_seeds > seeds.len()`, if any surviving contender
    /// after `seeds.len()` is neither separated from the leader by `adaptive_z` paired SE
    /// (default `1.28`) nor within the `adaptive_evpi_eval` expected-regret indifference
    /// zone (default `50.0` Eval), incrementally extend only the leader and remaining close
    /// contenders in paired batches up to `max_seeds` using contiguous continuation seeds
    /// and warm `SharedCaches`.
    // POLICY[TERM-02] Adaptive paired-SE / EVPI deal refinement on close terminal comparisons.
    #[serde(default)]
    pub adaptive_max_seeds: Option<usize>,
    /// Paired-SE separation threshold for adaptive refinement (default `1.28`).
    #[serde(default)]
    pub adaptive_z: Option<f64>,
    /// Expected-value-of-perfect-information (expected-regret) indifference stop threshold
    /// in `評価値` units (default `50.0`; `<= 0.0` disables EVPI and uses `adaptive_z` only).
    #[serde(default)]
    pub adaptive_evpi_eval: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Deserialize)]
#[serde(untagged)]
enum TroubleSpec {
    Flag(bool),
    Name(String),
}

impl TroubleSpec {
    fn card_name(&self) -> Option<&str> {
        match self {
            Self::Flag(true) => Some("眠気"),
            Self::Flag(false) => None,
            Self::Name(s) if !s.is_empty() => Some(s.as_str()),
            Self::Name(_) => None,
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
enum Choice {
    Save,
    Reroll {
        allow_skip: bool,
        family: Option<String>,
    },
    Card {
        name: String,
        #[serde(default)]
        price: i32,
    },
    Change {
        #[serde(default)]
        index: Option<usize>,
        #[serde(default)]
        name: Option<String>,
        #[serde(default)]
        card: Option<String>,
        #[serde(default)]
        family: Option<String>,
    },
    Upgrade {
        index: usize,
        #[serde(default)]
        price: i32,
    },
    Delete {
        index: usize,
        #[serde(default)]
        price: i32,
    },
    Activity {
        name: String,
    },
    Lesson {
        stat: String,
        #[serde(default)]
        sp: bool,
    },
    Training {
        index: usize,
        picks: Vec<usize>,
        price: i32,
    },
    Item {
        name: String,
        #[serde(default)]
        price: i32,
    },
    Drink {
        name: String,
        index: Option<usize>,
        #[serde(default)]
        price: i32,
    },
    Event {
        #[allow(dead_code)]
        #[serde(default)]
        label: Option<String>,
        #[serde(default, alias = "stat_deltas")]
        stats: [i32; 3],
        #[serde(default, alias = "stamina_delta")]
        hp: i32,
        #[serde(default)]
        stamina_pct: f64,
        #[serde(default, alias = "p_points_delta")]
        points: i32,
        #[serde(default)]
        add_trouble: Option<TroubleSpec>,
        #[serde(default)]
        add_random_drink: bool,
        #[serde(default)]
        drink_sr_plus: bool,
        #[serde(default)]
        add_random_card: bool,
        #[serde(default)]
        card_family: Option<String>,
        #[serde(default)]
        card_change: bool,
        #[serde(default)]
        card_change_family: Option<String>,
        #[serde(default)]
        event_kind: Option<String>,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Report {
    pub best_index: usize,
    pub ranked: Vec<Estimate>,
    #[serde(default)]
    pub effort: Effort,
    #[serde(default)]
    pub exam_rollouts_used: usize,
    #[serde(default)]
    pub stage1_survivors: Option<usize>,
    #[serde(default)]
    pub stage1_seconds: f64,
    #[serde(default)]
    pub stage2_seconds: f64,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub extra_seeds: Vec<u64>,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub adaptive_rounds: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Estimate {
    pub index: usize,
    pub mean_grade: f64,
    pub delta_vs_base: f64,
    pub paired_se_vs_base: f64,
    pub win_rate_vs_base: f64,
    pub grades: Vec<i32>,
    pub passes: usize,
    #[serde(default)]
    pub seeds_evaluated: usize,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub eliminated: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cv_mean_grade: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cv_paired_se: Option<f64>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub strictly_dominates_base: bool,
}

fn choice_strictly_dominates_base(observed: &SimState<'_>, r: &Request, index: usize) -> bool {
    if index == 0 || !matches!(r.choices.first(), Some(Choice::Save)) {
        return false;
    }
    let Choice::Training {
        index: card_idx,
        picks,
        price,
    } = &r.choices[index]
    else {
        return false;
    };
    if *card_idx >= observed.deck.len() {
        return false;
    }
    let Some(cur_rule) = observed
        .trained
        .get(card_idx)
        .map(|(_, rule)| rule)
        .or_else(|| observed.env.card_rules.get(&observed.deck[*card_idx]))
    else {
        return false;
    };
    observed
        .priced_edits(*card_idx)
        .into_iter()
        .find(|(edit, _)| edit.picks == *picks && edit.cost == *price)
        .is_some_and(|(_, target_rule)| training::rule_strictly_dominates(cur_rule, &target_rule))
}

fn invalid(reason: &str) -> ProduceError {
    ProduceError::InvalidConfig(format!("terminal: {reason}"))
}

fn resolve_change_index(
    deck: &[String],
    index: Option<usize>,
    card: Option<&str>,
) -> Result<usize, ProduceError> {
    match (index, card) {
        (Some(i), Some(expected)) => {
            if deck.get(i).is_some_and(|n| n == expected) {
                Ok(i)
            } else {
                Err(invalid("change index does not match card"))
            }
        }
        (Some(i), None) => {
            if i < deck.len() {
                Ok(i)
            } else {
                Err(invalid("change index out of bounds"))
            }
        }
        (None, Some(expected)) => deck
            .iter()
            .position(|n| n == expected)
            .ok_or_else(|| invalid("change card missing from deck")),
        (None, None) => Err(invalid("change requires index or card")),
    }
}

fn sample_change_replacement(
    s: &mut SimState<'_>,
    index: usize,
    family: Option<&str>,
) -> Result<String, ProduceError> {
    let old = s
        .deck
        .get(index)
        .ok_or_else(|| invalid("change index out of bounds"))?
        .clone();
    if s.env
        .cards
        .get(old.as_str())
        .is_none_or(|c| c.card_type == CardType::Trouble)
    {
        return Err(invalid("trouble card cannot be changed"));
    }
    let old_base = base_name(&old);
    let old_upgraded = old.ends_with('+');
    let source = family.map_or(OfferSource::Plan, OfferSource::Family);
    let offerings = s
        .card_pools
        .sample_3(&mut s.world_rng, source, &s.deck, &s.env.cards);
    let picked_base = offerings
        .iter()
        .map(|cand| base_name(cand))
        .find(|base| *base != old_base && s.env.cards.contains_key(*base))
        .ok_or_else(|| invalid("unavailable change pool"))?;
    if old_upgraded {
        let plus = format!("{picked_base}+");
        if s.env.cards.contains_key(&plus) {
            return Ok(plus);
        }
    }
    Ok(picked_base.to_string())
}

impl Choice {
    fn is_simple_event(&self) -> bool {
        match self {
            Self::Event {
                stamina_pct,
                add_trouble,
                add_random_drink,
                drink_sr_plus,
                add_random_card,
                card_change,
                event_kind,
                ..
            } => {
                *stamina_pct == 0.0
                    && add_trouble.as_ref().and_then(TroubleSpec::card_name).is_none()
                    && !*add_random_drink
                    && !*drink_sr_plus
                    && !*add_random_card
                    && !*card_change
                    && event_kind.is_none()
            }
            _ => false,
        }
    }

    /// Lower value = higher expected remaining work (more remaining P-points / follow-up
    /// shop/training branching), used for Longest-Processing-Time-First (LPT) scheduling.
    fn lpt_key(&self) -> i32 {
        match self {
            Self::Activity { name } => match name.as_str() {
                "consult" | "training" => -2,
                "allowance" => -1,
                "rest" => 1,
                _ => 0,
            },
            Self::Reroll { .. } => -1,
            Self::Event { points, .. } => -*points,
            Self::Save | Self::Change { .. } | Self::Lesson { .. } => 0,
            Self::Card { price, .. }
            | Self::Upgrade { price, .. }
            | Self::Delete { price, .. }
            | Self::Training { price, .. }
            | Self::Item { price, .. }
            | Self::Drink { price, .. } => *price,
        }
    }

    fn is_fast_root(&self) -> bool {
        match self {
            Self::Save | Self::Change { .. } | Self::Item { .. } => true,
            Self::Event { .. } => self.is_simple_event(),
            Self::Card { price, .. }
            | Self::Upgrade { price, .. }
            | Self::Delete { price, .. }
            | Self::Drink { price, .. } => *price == 0,
            Self::Activity { name } => name == "rest",
            Self::Reroll { .. } | Self::Training { .. } | Self::Lesson { .. } => false,
        }
    }

    fn apply(&self, s: &mut SimState) -> Result<(), ProduceError> {
        let week = s.week;
        match self {
            Self::Save => {}
            Self::Reroll { family, allow_skip } if s.rerolls_left > 0 => {
                let (source, origin) = match family.as_deref() {
                    Some(f) => (OfferSource::Family(f), OfferOrigin::School),
                    None => (OfferSource::Plan, OfferOrigin::LessonOrConsult),
                };
                let offers = s.offer_cards_from(source, origin);
                if offers.len() != 3 {
                    return Err(invalid("unavailable redraw pool"));
                }
                s.rerolls_left -= 1;
                s.pick_card_from_3_with_origin(week, &offers, *allow_skip, None, origin);
            }
            Self::Card { name, price } => {
                let action = if *price == 0 {
                    Action::Take { card: name.clone() }
                } else {
                    Action::Buy {
                        card: name.clone(),
                        price: *price,
                    }
                };
                action.apply(s)?;
            }
            Self::Change {
                index,
                name,
                card,
                family,
            } => {
                let idx = resolve_change_index(&s.deck, *index, card.as_deref())?;
                let replacement = match name {
                    Some(n) => n.clone(),
                    None => sample_change_replacement(s, idx, family.as_deref())?,
                };
                Action::Change {
                    index: idx,
                    card: replacement,
                }
                .apply(s)?;
            }
            Self::Upgrade { index, price } => {
                Action::Upgrade {
                    index: *index,
                    price: *price,
                }
                .apply(s)?;
            }
            Self::Delete { index, price } => {
                if *price > 0
                    && s.deck.get(*index).is_some_and(|name| {
                        s.env
                            .cards
                            .get(name.as_str())
                            .is_some_and(|c| c.card_type == CardType::Trouble)
                    })
                {
                    return Err(invalid("trouble card is non-deletable in consult"));
                }
                Action::Remove {
                    index: *index,
                    price: *price,
                }
                .apply(s)?;
            }
            Self::Activity { name } => {
                let steps = &s
                    .env
                    .master
                    .week_schedule(week)
                    .ok_or_else(|| invalid("missing schedule"))?
                    .steps;
                if steps.iter().any(|x| x == "special_guidance") {
                    match name.as_str() {
                        "training" => {
                            s.execute_special_guidance(week);
                        }
                        "consult" if steps.iter().any(|x| x == "consult") => {
                            s.execute_consult(week);
                        }
                        _ => return Err(invalid("unavailable final venue")),
                    }
                } else if steps.iter().any(|x| x == "school") {
                    match name.as_str() {
                        "class" => {
                            s.execute_school_week(week);
                        }
                        "rest" if s.stamina < s.max_stamina && s.rests_left() > 0 => {
                            s.execute_activity(week, activity::Venue::Rest, None)?;
                        }
                        _ => return Err(invalid("unavailable school venue")),
                    }
                } else if steps.iter().any(|x| x == "legend_lesson") {
                    match name.as_str() {
                        "rest" if s.stamina < s.max_stamina && s.rests_left() > 0 => {
                            s.execute_activity(week, activity::Venue::Rest, None)?;
                        }
                        _ => return Err(invalid("unavailable lesson venue")),
                    }
                } else if name == "rest" && s.stamina < s.max_stamina && s.rests_left() > 0 {
                    s.execute_activity(week, activity::Venue::Rest, None)?;
                } else {
                    let venue = activity::menu(s, steps, false)?
                        .into_iter()
                        .find(|v| v.kind() == name)
                        .ok_or_else(|| invalid("unavailable venue"))?;
                    s.execute_activity(week, venue, None)?;
                }
            }
            Self::Lesson { stat, sp } => {
                let steps = &s
                    .env
                    .master
                    .week_schedule(week)
                    .ok_or_else(|| invalid("missing schedule"))?
                    .steps;
                if !steps.iter().any(|x| x == "legend_lesson") {
                    return Err(invalid("unavailable lesson week"));
                }
                s.execute_observed_lesson(week, stat, *sp)?;
            }
            Self::Training {
                index,
                picks,
                price,
            } if *index < s.deck.len() => {
                let (edit, rule) = s
                    .priced_edits(*index)
                    .into_iter()
                    .find(|(e, _)| e.picks == *picks && e.cost == *price)
                    .ok_or_else(|| invalid("unsupported edit or price"))?;
                s.apply_edit(edit, rule);
            }
            Self::Item { name, price }
                if (0..=s.p_points).contains(price) && s.env.items.contains_key(name) =>
            {
                s.p_points -= price;
                s.gain_item(name);
            }
            Self::Drink { name, index, price }
                if (0..=s.p_points).contains(price) && s.env.drinks.contains_key(name) =>
            {
                s.p_points -= price;
                if let Some(i) = index {
                    *s.drinks
                        .get_mut(*i)
                        .ok_or_else(|| invalid("missing drink"))? = name.clone();
                } else if s.drinks.len() < DEFAULT_MAX_DRINK_SLOTS {
                    s.drinks.push(name.clone());
                } else {
                    return Err(invalid("full inventory"));
                }
                s.fire(MapEvent::DrinkGet);
                if *price > 0 {
                    s.fire(MapEvent::ShopBuyDrink);
                }
            }
            Self::Event {
                label: _,
                stats,
                hp,
                stamina_pct,
                points,
                add_trouble,
                add_random_drink,
                drink_sr_plus,
                add_random_card,
                card_family,
                card_change,
                card_change_family,
                event_kind,
            } if *points >= -s.p_points && *hp >= -s.stamina && *stamina_pct >= 0.0 => {
                let trouble_name = add_trouble.as_ref().and_then(TroubleSpec::card_name);
                if let Some(t) = trouble_name {
                    if !s.env.cards.contains_key(t) {
                        return Err(invalid("unknown trouble card"));
                    }
                }
                let change_plan = if *card_change {
                    let has_non_trouble = s.deck.iter().any(|n| {
                        s.env
                            .cards
                            .get(n.as_str())
                            .is_some_and(|c| c.card_type != CardType::Trouble)
                    });
                    if !has_non_trouble {
                        return Err(invalid("no changeable non-trouble card in deck"));
                    }
                    Some(
                        s.event_change_replacement(week, card_change_family.as_deref(), false)
                            .ok_or_else(|| invalid("unavailable event change pool"))?,
                    )
                } else {
                    None
                };
                for (key, n) in ["vo", "da", "vi"].into_iter().zip(stats) {
                    s.add_stat(key, *n);
                }
                s.apply_stamina_delta(*hp);
                if *stamina_pct > 0.0 {
                    s.recover_pct(*stamina_pct);
                }
                s.p_points += points;
                if let Some(t) = trouble_name {
                    s.acquire_card_from(t, "event");
                }
                if *add_random_drink || *drink_sr_plus {
                    let drinks = s.drink_pools.sample_3(&mut s.world_rng, *drink_sr_plus, false);
                    if !drinks.is_empty() {
                        s.pick_drink_from_3(week, &drinks);
                    }
                }
                if let Some((pos, new_card)) = change_plan {
                    s.change_card(pos, &new_card);
                }
                if *add_random_card {
                    let origin = match event_kind.as_deref() {
                        Some("school") => OfferOrigin::School,
                        Some("activity") => OfferOrigin::Activity,
                        _ => OfferOrigin::LessonOrConsult,
                    };
                    let source = card_family
                        .as_deref()
                        .map_or(OfferSource::Plan, OfferSource::Family);
                    let page = s.card_pools.sample_3_with_upgrade_p(
                        &mut s.world_rng,
                        source,
                        &s.deck,
                        &s.env.cards,
                        origin.upgraded_p(s.legacy_mechanics),
                    );
                    if !page.is_empty() {
                        s.log_offers(&page);
                        s.pick_card_from_3_with_origin(week, &page, true, Some(source), origin);
                    }
                }
                match event_kind.as_deref() {
                    Some("school") => {
                        s.fire(MapEvent::SchoolEnd);
                        if let Some(ref sc_fam) = s.challenge.school_end_family.clone() {
                            if s.triggers.on_school_end(&s.challenge) {
                                let offers = s.offer_cards_from(
                                    OfferSource::Family(sc_fam),
                                    OfferOrigin::School,
                                );
                                s.pick_card_from_3_with_origin(
                                    week,
                                    &offers,
                                    false,
                                    Some(OfferSource::Family(sc_fam)),
                                    OfferOrigin::School,
                                );
                            }
                        }
                    }
                    Some("activity") => {
                        s.fire(MapEvent::ActivityEnd);
                    }
                    _ => {}
                }
            }
            _ => return Err(invalid("invalid choice or insufficient resources")),
        }
        Ok(())
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
enum CanonicalChoice {
    Save,
    Reroll {
        allow_skip: bool,
        family: Option<String>,
    },
    Card {
        name: String,
        price: i32,
    },
    Change {
        index: usize,
        name: Option<String>,
        family: Option<String>,
    },
    Upgrade {
        index: usize,
        price: i32,
    },
    Delete {
        run_start: usize,
        price: i32,
    },
    Activity {
        name: String,
    },
    Lesson {
        stat: String,
        sp: bool,
    },
    Training {
        index: usize,
        picks: Vec<usize>,
        price: i32,
    },
    Item {
        name: String,
        price: i32,
    },
    Drink {
        name: String,
        index: Option<usize>,
        price: i32,
    },
    Event {
        stats: [i32; 3],
        hp: i32,
        points: i32,
    },
    EventRich {
        stats: [i32; 3],
        hp: i32,
        stamina_pct_bps: i32,
        points: i32,
        add_trouble: Option<String>,
        add_random_drink: bool,
        drink_sr_plus: bool,
        add_random_card: bool,
        card_family: Option<String>,
        card_change: bool,
        card_change_family: Option<String>,
        event_kind: Option<String>,
    },
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum PreSimKey {
    Choice(CanonicalChoice),
    /// Deterministic post-root state immediately preceding the final exam week.
    FinalExam(Box<memo::WeekKey>),
}

impl Hash for PreSimKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        std::mem::discriminant(self).hash(state);
        match self {
            Self::Choice(c) => c.hash(state),
            Self::FinalExam(k) => k.hash(state),
        }
    }
}

impl Request {
    fn contiguous_untrained_run_start(&self, observed: &SimState<'_>, index: usize) -> usize {
        if index >= observed.deck.len()
            || observed.trained.contains_key(&index)
            || self.training_used.contains(&index)
        {
            return index;
        }
        let target = &observed.deck[index];
        let mut start = index;
        while start > 0
            && observed.deck[start - 1] == *target
            && !observed.trained.contains_key(&(start - 1))
            && !self.training_used.contains(&(start - 1))
        {
            start -= 1;
        }
        start
    }

    /// Compute a provably bit-exact pre-simulation equivalence key for choice `index`.
    /// Returns `None` if the choice may be invalid (so it runs individually and reports errors).
    fn pre_sim_key(&self, observed: &SimState<'_>, index: usize) -> Option<PreSimKey> {
        let env = observed.env;
        let next_week = observed.week + 1;
        let final_exam_next = next_week == env.master.final_week()
            && env
                .master
                .week_schedule(next_week)
                .is_some_and(|sc| sc.steps.iter().any(|st| st == "final_exam"));

        let choice = &self.choices[index];

        // At W17 (immediately before W18 final exam), any deterministic, trigger-free root choice
        // can be projected directly onto its canonical W18 final-exam entry key (handling e.g.
        // `save == rest`, `save == event { hp: 25 }`, `save == event { points: 50 }`, and
        // trigger-free self-drink replacement).
        if final_exam_next {
            let deterministic_trigger_free = match choice {
                Choice::Save => true,
                Choice::Event { .. } => choice.is_simple_event(),
                Choice::Activity { name } if name == "rest" => {
                    !observed.has_active_trigger(MapEvent::Rest)
                }
                Choice::Drink { price: 0, .. } => !observed.has_active_trigger(MapEvent::DrinkGet),
                _ => false,
            };
            if deterministic_trigger_free {
                let mut probe = observed.clone();
                if choice.apply(&mut probe).is_ok() {
                    probe.week = next_week;
                    return Some(PreSimKey::FinalExam(Box::new(memo::WeekKey::from_state(
                        &probe,
                        self.config.effective_base_sp_rate(),
                        None,
                    ))));
                }
                return None;
            }
        }

        let canonical = match choice {
            Choice::Save => CanonicalChoice::Save,
            Choice::Reroll { allow_skip, family } => {
                if observed.rerolls_left == 0 {
                    return None;
                }
                CanonicalChoice::Reroll {
                    allow_skip: *allow_skip,
                    family: family.clone(),
                }
            }
            Choice::Card { name, price } => {
                if !(0..=observed.p_points).contains(price) || !env.cards.contains_key(name) {
                    return None;
                }
                CanonicalChoice::Card {
                    name: name.clone(),
                    price: *price,
                }
            }
            Choice::Change {
                index: idx_opt,
                name,
                card,
                family,
            } => {
                let Ok(idx) = resolve_change_index(&observed.deck, *idx_opt, card.as_deref()) else {
                    return None;
                };
                if env
                    .cards
                    .get(observed.deck[idx].as_str())
                    .is_none_or(|c| c.card_type == CardType::Trouble)
                {
                    return None;
                }
                if let Some(n) = name {
                    if !env.cards.contains_key(n) {
                        return None;
                    }
                }
                CanonicalChoice::Change {
                    index: idx,
                    name: name.clone(),
                    family: family.clone(),
                }
            }
            Choice::Upgrade { index: idx, price } => {
                if *idx >= observed.deck.len()
                    || !(0..=observed.p_points).contains(price)
                    || !can_upgrade(env, &observed.deck[*idx])
                {
                    return None;
                }
                CanonicalChoice::Upgrade {
                    index: *idx,
                    price: *price,
                }
            }
            Choice::Delete { index: idx, price } => {
                if *idx >= observed.deck.len()
                    || !(0..=observed.p_points).contains(price)
                    || (*price > 0
                        && env
                            .cards
                            .get(observed.deck[*idx].as_str())
                            .is_some_and(|c| c.card_type == CardType::Trouble))
                {
                    return None;
                }
                CanonicalChoice::Delete {
                    run_start: self.contiguous_untrained_run_start(observed, *idx),
                    price: *price,
                }
            }
            Choice::Activity { name } => CanonicalChoice::Activity { name: name.clone() },
            Choice::Lesson { stat, sp } => {
                let is_lesson_week = env
                    .master
                    .week_schedule(observed.week)
                    .is_some_and(|sc| sc.steps.iter().any(|x| x == "legend_lesson"));
                if !is_lesson_week || !matches!(stat.as_str(), "vo" | "da" | "vi") {
                    return None;
                }
                CanonicalChoice::Lesson {
                    stat: stat.clone(),
                    sp: *sp,
                }
            }
            Choice::Training {
                index: idx,
                picks,
                price,
            } => {
                if *idx >= observed.deck.len() || self.training_used.contains(idx) {
                    return None;
                }
                CanonicalChoice::Training {
                    index: *idx,
                    picks: picks.clone(),
                    price: *price,
                }
            }
            Choice::Item { name, price } => {
                if !(0..=observed.p_points).contains(price) || !env.items.contains_key(name) {
                    return None;
                }
                CanonicalChoice::Item {
                    name: name.clone(),
                    price: *price,
                }
            }
            Choice::Drink { name, index: slot, price } => {
                if !(0..=observed.p_points).contains(price) || !env.drinks.contains_key(name) {
                    return None;
                }
                if let Some(i) = *slot {
                    if i >= observed.drinks.len() {
                        return None;
                    }
                    // Replacing a held drink with the exact same drink at price 0 is a no-op
                    // whenever no active DrinkGet trigger can fire.
                    if *price == 0
                        && observed.drinks[i] == *name
                        && !observed.has_active_trigger(MapEvent::DrinkGet)
                    {
                        return Some(PreSimKey::Choice(CanonicalChoice::Save));
                    }
                } else if observed.drinks.len() >= DEFAULT_MAX_DRINK_SLOTS {
                    return None;
                }
                CanonicalChoice::Drink {
                    name: name.clone(),
                    index: *slot,
                    price: *price,
                }
            }
            Choice::Event {
                label: _,
                stats,
                hp,
                stamina_pct,
                points,
                add_trouble,
                add_random_drink,
                drink_sr_plus,
                add_random_card,
                card_family,
                card_change,
                card_change_family,
                event_kind,
            } => {
                if *points < -observed.p_points || *hp < -observed.stamina || *stamina_pct < 0.0 {
                    return None;
                }
                let trouble_name = add_trouble.as_ref().and_then(TroubleSpec::card_name);
                if let Some(t) = trouble_name {
                    if !env.cards.contains_key(t) {
                        return None;
                    }
                }
                if *card_change
                    && !observed.deck.iter().any(|n| {
                        env.cards
                            .get(n.as_str())
                            .is_some_and(|c| c.card_type != CardType::Trouble)
                    })
                {
                    return None;
                }
                if choice.is_simple_event() {
                    let eff_hp =
                        (observed.stamina + *hp).clamp(0, observed.max_stamina) - observed.stamina;
                    if *stats == [0, 0, 0] && eff_hp == 0 && *points == 0 {
                        CanonicalChoice::Save
                    } else {
                        CanonicalChoice::Event {
                            stats: *stats,
                            hp: eff_hp,
                            points: *points,
                        }
                    }
                } else {
                    CanonicalChoice::EventRich {
                        stats: *stats,
                        hp: *hp,
                        stamina_pct_bps: (*stamina_pct * 100.0).round() as i32,
                        points: *points,
                        add_trouble: trouble_name.map(str::to_string),
                        add_random_drink: *add_random_drink,
                        drink_sr_plus: *drink_sr_plus,
                        add_random_card: *add_random_card,
                        card_family: card_family.clone(),
                        card_change: *card_change,
                        card_change_family: card_change_family.clone(),
                        event_kind: event_kind.clone(),
                    }
                }
            }
        };
        Some(PreSimKey::Choice(canonical))
    }

    /// Partition choices into exact equivalence classes before running any campaign.
    /// Returns `(rep_of, unique_reps)` where `rep_of[i] <= i` and `unique_reps` lists
    /// each distinct representative in input order.
    fn equivalence_classes(&self, observed: &SimState<'_>) -> (Vec<usize>, Vec<usize>) {
        let mut seen: HashMap<PreSimKey, usize> = HashMap::with_capacity(self.choices.len());
        let mut rep_of = Vec::with_capacity(self.choices.len());
        let mut unique = Vec::with_capacity(self.choices.len());
        for i in 0..self.choices.len() {
            if let Some(key) = self.pre_sim_key(observed, i) {
                if let Some(&rep) = seen.get(&key) {
                    rep_of.push(rep);
                    continue;
                }
                seen.insert(key, i);
            }
            rep_of.push(i);
            unique.push(i);
        }
        (rep_of, unique)
    }

    fn apply_root(&self, index: usize, s: &mut SimState) -> Result<(), ProduceError> {
        let root = &self.choices[index];
        root.apply(s)?;
        match root {
            Choice::Training { index, .. } => {
                let mut used = self.training_used.clone();
                let limit = s
                    .env
                    .master
                    .consult
                    .customize
                    .as_ref()
                    .ok_or_else(|| invalid("missing training limit"))?
                    .max_per_visit;
                if !used.insert(*index) || used.len() > limit as usize {
                    return Err(invalid("training limit"));
                }
                s.finish_training(s.week, used);
            }
            Choice::Card { price, .. }
            | Choice::Drink { price, .. }
            | Choice::Upgrade { price, .. }
            | Choice::Delete { price, .. }
                if *price > 0 =>
            {
                // Continue on the observed shelf only. Never redraw or fire ShopStart twice.
                let mut shelf = shop_replay::Shelf {
                    cards: BTreeMap::new(),
                    drinks: BTreeMap::new(),
                    delete: i32::MAX,
                    upgrade: i32::MAX,
                    mode: shop_replay::Pricing::ExchangeAndAcquisition,
                };
                for c in &self.choices {
                    match c {
                        Choice::Card { name, price }
                            if *price > 0 && !matches!(root,Choice::Card{name:n,..} if n==name) =>
                        {
                            shelf.cards.insert(name.clone(), *price);
                        }
                        Choice::Drink { name, price, .. }
                            if *price > 0
                                && !matches!(root,Choice::Drink{name:n,..} if n==name) =>
                        {
                            shelf.drinks.insert(name.clone(), *price);
                        }
                        Choice::Delete { price, .. }
                            if *price > 0 && !matches!(root, Choice::Delete { .. }) =>
                        {
                            shelf.delete = *price
                        }
                        Choice::Upgrade { price, .. }
                            if *price > 0 && !matches!(root, Choice::Upgrade { .. }) =>
                        {
                            shelf.upgrade = *price
                        }
                        _ => {}
                    }
                }
                s.shop_stock(
                    s.week,
                    Some(&shelf),
                    shelf.cards.keys().cloned().collect(),
                    shelf.drinks.keys().cloned().collect(),
                )?;
            }
            _ => {}
        }
        Ok(())
    }

    fn observed<'a>(
        &self,
        env: &'a ProduceSimEnv,
        model: Option<&'a DistillModel>,
    ) -> Result<SimState<'a>, ProduceError> {
        let mut s = initial_state(env, &self.config, model, self.seeds[0])?;
        if self.config.legacy_mechanics
            || self.week >= env.master.final_week()
            || self.deck.is_empty()
            || self.deck.iter().any(|n| !env.cards.contains_key(n))
            || self.drinks.len() > DEFAULT_MAX_DRINK_SLOTS
            || self.drinks.iter().any(|n| !env.drinks.contains_key(n))
            || self.items.iter().any(|n| !env.items.contains_key(n))
            || self.max_stamina <= 0
            || !(0..=self.max_stamina).contains(&self.stamina)
            || self.p_points < 0
            || self.stats.iter().any(|v| !(0..=s.stat_cap).contains(v))
            || self.upgrade_count < 0
            || self.delete_count < 0
        {
            return Err(invalid("inconsistent snapshot"));
        }
        s.week = self.week;
        s.stats = self.stats;
        if let Some(growth) = self.growth_pct {
            let support = s.support.make_mut();
            for (key, value) in ["vo", "da", "vi"].into_iter().zip(growth) {
                support
                    .para_bonus_pct
                    .set(key, value - s.info.growth_rate_permil.get(key) as f64 / 10.);
            }
        }
        s.inner_policy = InnerPolicy::Full;
        s.stamina = self.stamina;
        s.min_hp_reached = self.stamina;
        s.max_stamina = self.max_stamina;
        s.p_points = self.p_points;
        s.rests_used = self.rests_used;
        s.rerolls_left = self.rerolls_left;
        s.upgrade_count = self.upgrade_count;
        s.delete_count = self.delete_count;
        s.custom_count = self.custom_count;
        s.triggers = self.triggers;
        s.deck.clone_from(&self.deck);
        s.drinks.clone_from(&self.drinks);
        s.trained.clear();
        for (&i, levels) in &self.custom_slots {
            let name = self
                .deck
                .get(i)
                .ok_or_else(|| invalid("missing trained copy"))?;
            let rule = env
                .customs
                .as_ref()
                .and_then(|db| db.rule_for_picks(name, env.card_rules.get(name)?, levels))
                .ok_or_else(|| invalid("unknown training"))?;
            s.trained.insert(i, (levels.clone(), rule));
        }
        s.signature_item_upgraded = self.items.contains(&s.info.signature_item_upgraded_name);
        s.support.make_mut().support_items.clear();
        s.held_items.clear();
        s.item_triggers.clear();
        s.item_counts.clear();
        for name in &self.items {
            if name != &s.info.signature_item_name
                && name != &s.info.signature_item_upgraded_name
                && !s.challenge.items.contains(name)
            {
                s.held_items.push(name.clone());
                s.install_map_item(name);
            }
        }
        s.support_events.clone_from(&self.support_events);
        for (counts, observed) in [
            (&mut s.trig_counts, &self.support_counts),
            (&mut s.item_counts, &self.item_counts),
        ] {
            if let Some(v) = observed {
                if v.len() != counts.len() {
                    return Err(invalid("trigger count mismatch"));
                }
                counts.clone_from(v);
            } else {
                counts.fill(0);
            }
        }
        let mid = env.master.midterm_week();
        match (self.midterm_rank, self.midterm_score) {
            (Some(rank @ 1..=3), Some(score)) if self.week >= mid && score >= 0 => {
                s.exam_log.push(ExamTrace {
                    kind: "midterm".into(),
                    rank,
                    score,
                    ..Default::default()
                })
            }
            (None, None) if self.week < mid => {}
            _ => return Err(invalid("missing or incompatible midterm result")),
        }
        Ok(s)
    }
}

// Seed, reward, environment, model and immutable configuration are scoped by
// the cache. Shelf and training exclusions expire inside apply_root. Include
// the remaining mutable state, excluding derived pool and write-only traces.
fn continuation_key(s: &SimState<'_>) -> memo::ContinuationKey {
    memo::ContinuationKey::from_state(s)
}

fn cheap_control_value(
    observed: &SimState<'_>,
    r: &Request,
    choice_idx: usize,
    seed: u64,
    value_model: &value_cv::ProduceValueModel,
) -> f64 {
    let mut s = observed.clone();
    s.seed = seed;
    s.event_weeks.clear();
    s.begin_week(r.week);
    s.schedule_support_events();
    if r.choices[choice_idx].is_fast_root() {
        let _ = r.choices[choice_idx].apply(&mut s);
    }
    let next_week = r.week + 1;
    if next_week < observed.env.master.final_week() {
        s.begin_week(next_week);
    }
    value_model.predict_state(&s)
}

#[derive(Clone)]
struct PreSolvedW17Training {
    p_points: i32,
    trained: BTreeMap<usize, (Vec<usize>, CardRule)>,
    custom_count: usize,
}

impl PreSolvedW17Training {
    fn apply(&self, s: &mut SimState<'_>) {
        s.p_points = self.p_points;
        s.trained = self.trained.clone();
        s.custom_count = self.custom_count;
    }
}

/// Pre-solve W17 `特別指導` (`Choice::Activity { name: "training" }`) ONCE before the outer
/// seed loop whenever the training visit is fully deterministic (no active `CustomizeStart`
/// or `Customize` map triggers), using a fixed seed and higher precision (`deals >= 24`).
/// Reusing the resulting post-training state across all outer exam seeds eliminates 63×
/// redundant inner solves and removes cross-seed customization policy noise.
fn pre_solve_w17_training(
    env: &ProduceSimEnv,
    r: &Request,
    base_obs: &SimState<'_>,
    active_reps: &[usize],
    shared: &Arc<memo::SharedCaches>,
) -> Option<PreSolvedW17Training> {
    if r.week + 1 != env.master.final_week()
        || base_obs.legacy_mechanics
        || base_obs.has_active_trigger(MapEvent::CustomizeStart)
        || base_obs.has_active_trigger(MapEvent::Customize)
    {
        return None;
    }
    let has_guidance = env
        .master
        .week_schedule(r.week)
        .is_some_and(|sc| sc.steps.iter().any(|x| x == "special_guidance"));
    let final_exam_next = env
        .master
        .week_schedule(r.week + 1)
        .is_some_and(|sc| sc.steps.iter().any(|x| x == "final_exam"));
    let has_training_choice = active_reps
        .iter()
        .any(|&idx| matches!(&r.choices[idx], Choice::Activity { name } if name == "training"));
    if !has_guidance || !final_exam_next || !has_training_choice {
        return None;
    }
    let mut probe = base_obs.clone();
    probe.seed = mix_seed(W17_TRAINING_SOLVE_SEED_DOMAIN, r.week as u64, 1);
    probe.event_weeks.clear();
    probe.begin_week(r.week);
    probe.deals = probe.deals.max(W17_TRAINING_SOLVE_MIN_DEALS);
    probe.inner_policy = InnerPolicy::Full;
    probe.inner_workers = gk_exam::clamp_workers(
        r.workers
            .unwrap_or_else(|| std::thread::available_parallelism().map_or(1, usize::from)),
    );
    let cache = Arc::new(memo::Memo::with_shared(shared.clone()));
    memo::enter(cache, || {
        probe.finish_training(r.week, HashSet::new());
    });
    Some(PreSolvedW17Training {
        p_points: probe.p_points,
        trained: probe.trained,
        custom_count: probe.custom_count,
    })
}

fn run_batch<'a>(
    r: &Request,
    worlds: &[(SimState<'a>, Option<&'a str>)],
    seed_range: std::ops::Range<usize>,
    active_reps: &[usize],
    workers_limit: Option<usize>,
    shared: &Arc<memo::SharedCaches>,
    pre_solved_training: Option<&PreSolvedW17Training>,
) -> Result<Vec<Vec<(i32, bool)>>, ProduceError> {
    use std::sync::{
        Mutex, OnceLock,
        atomic::{AtomicUsize, Ordering},
    };
    let batch_seeds = seed_range.len();
    let m = active_reps.len();
    let jobs = batch_seeds * m;
    if jobs == 0 {
        return Ok(vec![Vec::new(); m]);
    }
    let workers = gk_exam::clamp_workers(
        workers_limit
            .unwrap_or_else(|| std::thread::available_parallelism().map_or(1, usize::from)),
    )
    .min(jobs);
    let seed_offset = seed_range.start;
    // Order choices by Longest-Processing-Time-First (LPT): lowest spend / highest
    // remaining-P branches start first so workers avoid single-worker tail stalls.
    let mut ordered: Vec<(usize, usize)> = active_reps.iter().copied().enumerate().collect();
    ordered.sort_by_key(|&(_orig_pos, choice_idx)| (r.choices[choice_idx].lpt_key(), choice_idx));
    // Drop each seed's per-seed memo (`roots`/`weeks`/`battles`) as soon as all its active
    // jobs have claimed a reference, while sharing `SharedCaches` (`prepared`/`pools`/`rows`)
    // across all seeds, stages, and racing batches.
    let caches: Vec<_> = (0..batch_seeds)
        .map(|_| Mutex::new((m, Some(Arc::new(memo::Memo::with_shared(shared.clone()))))))
        .collect();
    let run = |job: usize| {
        let local_seed = job / m;
        let (_orig_pos, choice_idx) = ordered[job % m];
        let (s, reward) = &worlds[seed_offset + local_seed];
        let cache = {
            let mut c = caches[local_seed].lock().unwrap();
            c.0 -= 1;
            if c.0 == 0 {
                c.1.take().unwrap()
            } else {
                c.1.as_ref().unwrap().clone()
            }
        };
        memo::enter(cache.clone(), || {
            let mut branch = s.clone();
            if let (Some(pre), Choice::Activity { name }) =
                (pre_solved_training, &r.choices[choice_idx])
            {
                if name == "training" {
                    pre.apply(&mut branch);
                } else {
                    r.apply_root(choice_idx, &mut branch)?;
                }
            } else {
                r.apply_root(choice_idx, &mut branch)?;
            }
            let slot = cache.roots.slot(continuation_key(&branch));
            slot.get_or_init(|| finish_outcome(branch, r.config.effective_base_sp_rate(), *reward))
                .clone()
        })
    };

    let results: Vec<Result<(i32, bool), ProduceError>> = if workers <= 1 {
        (0..jobs).map(&run).collect()
    } else {
        let next = AtomicUsize::new(0);
        let slots: Vec<_> = (0..jobs).map(|_| OnceLock::new()).collect();
        std::thread::scope(|scope| {
            let handles: Vec<_> = (0..workers)
                .map(|_| {
                    scope.spawn(|| {
                        loop {
                            let j = next.fetch_add(1, Ordering::Relaxed);
                            if j >= jobs {
                                break;
                            }
                            slots[j].set(run(j)).unwrap();
                        }
                    })
                })
                .collect();
            for handle in handles {
                handle.join().map_err(|_| invalid("worker panicked"))?;
            }
            Ok::<_, ProduceError>(())
        })?;
        slots
            .into_iter()
            .map(|slot| slot.into_inner().unwrap())
            .collect()
    };

    let mut out = vec![vec![(0i32, false); batch_seeds]; m];
    for (job, res) in results.into_iter().enumerate() {
        let local_seed = job / m;
        let (orig_pos, _choice_idx) = ordered[job % m];
        out[orig_pos][local_seed] = res?;
    }
    Ok(out)
}

#[derive(Debug, Clone, Copy)]
struct Stage1CoarseSpec {
    min_unique_choices: usize,
    max_seeds: usize,
    keep_top: usize,
    se_margin: f64,
    max_survivors: usize,
}

#[derive(Debug, Clone, Copy)]
struct Stage1Spec {
    min_unique_choices: usize,
    max_seeds: usize,
    exam_rollouts: usize,
    lesson_rollouts: usize,
    inner_deals: usize,
    inner_policy: InnerPolicy,
    disable_future_rerolls: bool,
    keep_top: usize,
    se_margin: f64,
    max_survivors: usize,
    coarse: Option<Stage1CoarseSpec>,
}

#[derive(Debug, Clone, Copy)]
struct RaceSpec {
    batch: usize,
    min_seeds: usize,
    elim_z: f64,
    early_stop_min_seeds: Option<usize>,
    early_stop_z: f64,
}

#[derive(Debug, Clone, Copy)]
struct TierPlan {
    stage1: Option<Stage1Spec>,
    stage2_exam_rollouts: Option<usize>,
    stage2_lesson_rollouts: Option<usize>,
    stage2_deals: usize,
    stage2_inner_policy: InnerPolicy,
    race: Option<RaceSpec>,
}

fn effective_exam_rollouts(cfg: &ProduceSimConfig) -> usize {
    cfg.exam_rollouts.unwrap_or_else(|| {
        cfg.lesson_rollouts
            .unwrap_or((cfg.deals.max(1) * 2).clamp(16, 48))
            .max(1)
    })
}

fn effective_lesson_rollouts(cfg: &ProduceSimConfig) -> usize {
    cfg.lesson_rollouts
        .unwrap_or_else(|| (cfg.deals.max(1) * 2).clamp(16, 48))
        .max(1)
}

/// Small choice sets (`<= 4` unique choices, e.g. `card_pick`, `drink_pick`, `event_choice`,
/// `week_schedule`) must never be pruned by Stage-1 `exam_rollouts == 0` greedy screening
/// or by Stage-2 mid-race elimination (`elim_z`) in approximate effort tiers.
const SMALL_CHOICE_NO_ELIM_MAX: usize = 4;

fn stage1_should_run(s1: Stage1Spec, unique_choices: usize) -> bool {
    if s1.exam_rollouts == 0 && unique_choices <= SMALL_CHOICE_NO_ELIM_MAX {
        return false;
    }
    unique_choices > s1.min_unique_choices
}

// POLICY[TERM-01] Stage-1 CRN proxy screening (two-step S1a->S1b halving), InnerPolicy wiring, Stage-2 rollout scaling, and paired racing schedules.
fn tier_plan(r: &Request, final_week: u32) -> TierPlan {
    let base_exam = effective_exam_rollouts(&r.config);
    let base_lesson = effective_lesson_rollouts(&r.config);
    let base_deals = r.config.deals.max(1);
    let mid_campaign = r.week + 1 < final_week;

    match r.effort {
        Effort::Lossless => TierPlan {
            stage1: None,
            stage2_exam_rollouts: r.config.exam_rollouts,
            stage2_lesson_rollouts: r.config.lesson_rollouts,
            stage2_deals: base_deals,
            stage2_inner_policy: InnerPolicy::Full,
            race: r.race_choices.then_some(RaceSpec {
                batch: RACE_BATCH,
                min_seeds: RACE_MIN_SEEDS,
                elim_z: RACE_Z,
                early_stop_min_seeds: None,
                early_stop_z: 0.0,
            }),
        },
        Effort::High => TierPlan {
            stage1: Some(Stage1Spec {
                min_unique_choices: 12,
                max_seeds: 16,
                exam_rollouts: base_exam.min(16),
                lesson_rollouts: base_lesson.min(8),
                inner_deals: base_deals.min(4),
                inner_policy: InnerPolicy::Full,
                disable_future_rerolls: false,
                keep_top: 10,
                se_margin: 2.5,
                max_survivors: 16,
                coarse: None,
            }),
            stage2_exam_rollouts: r.config.exam_rollouts,
            stage2_lesson_rollouts: r.config.lesson_rollouts,
            stage2_deals: base_deals,
            stage2_inner_policy: InnerPolicy::Full,
            race: Some(RaceSpec {
                batch: 4,
                min_seeds: 8,
                elim_z: 2.58,
                early_stop_min_seeds: None,
                early_stop_z: 0.0,
            }),
        },
        Effort::Balanced => {
            let s2_deals = base_deals.min(3);
            let s2_exam = if base_exam == 0 {
                0
            } else {
                (base_exam / 4).clamp(16, 24).min(base_exam)
            };
            let s2_lesson = (base_lesson / 2).clamp(8, 16).min(base_lesson);
            TierPlan {
                stage1: Some(Stage1Spec {
                    min_unique_choices: 6,
                    max_seeds: if mid_campaign { 8 } else { 12 },
                    exam_rollouts: 0,
                    lesson_rollouts: 0,
                    inner_deals: base_deals.min(if mid_campaign { 1 } else { 2 }),
                    inner_policy: InnerPolicy::Screen,
                    disable_future_rerolls: mid_campaign,
                    keep_top: if mid_campaign { 5 } else { 8 },
                    se_margin: 1.5,
                    max_survivors: if mid_campaign { 7 } else { 12 },
                    coarse: Some(Stage1CoarseSpec {
                        min_unique_choices: 14,
                        max_seeds: if mid_campaign { 4 } else { 6 },
                        keep_top: 10,
                        se_margin: 1.5,
                        max_survivors: 14,
                    }),
                }),
                stage2_exam_rollouts: Some(s2_exam),
                stage2_lesson_rollouts: Some(s2_lesson),
                stage2_deals: s2_deals,
                stage2_inner_policy: InnerPolicy::FastInner,
                race: Some(RaceSpec {
                    batch: 4,
                    min_seeds: 6,
                    elim_z: 2.0,
                    early_stop_min_seeds: Some(12),
                    early_stop_z: 2.33,
                }),
            }
        }
        Effort::SemiFast => {
            let s2_deals = if mid_campaign {
                base_deals.min(2)
            } else {
                base_deals.min(8)
            };
            let s2_exam = if base_exam == 0 {
                0
            } else {
                base_exam.min(16)
            };
            let s2_lesson = base_lesson.min(8);
            TierPlan {
                stage1: Some(Stage1Spec {
                    min_unique_choices: 6,
                    max_seeds: if mid_campaign { 8 } else { 10 },
                    exam_rollouts: 0,
                    lesson_rollouts: 0,
                    inner_deals: base_deals.min(if mid_campaign { 1 } else { 2 }),
                    inner_policy: InnerPolicy::Screen,
                    disable_future_rerolls: mid_campaign,
                    keep_top: if mid_campaign { 4 } else { 6 },
                    se_margin: 1.0,
                    max_survivors: if mid_campaign { 6 } else { 10 },
                    coarse: Some(Stage1CoarseSpec {
                        min_unique_choices: 14,
                        max_seeds: if mid_campaign { 4 } else { 5 },
                        keep_top: 9,
                        se_margin: 1.0,
                        max_survivors: 12,
                    }),
                }),
                stage2_exam_rollouts: Some(s2_exam),
                stage2_lesson_rollouts: Some(s2_lesson),
                stage2_deals: s2_deals,
                stage2_inner_policy: InnerPolicy::FastInner,
                race: Some(RaceSpec {
                    batch: 4,
                    min_seeds: 6,
                    elim_z: 1.85,
                    early_stop_min_seeds: Some(12),
                    early_stop_z: 2.15,
                }),
            }
        }
        Effort::Fast => {
            let s2_deals = base_deals.min(2);
            let s2_exam = base_exam.min(12);
            let s2_lesson = base_lesson.min(8);
            TierPlan {
                stage1: Some(Stage1Spec {
                    min_unique_choices: 6,
                    max_seeds: 8,
                    exam_rollouts: 0,
                    lesson_rollouts: 0,
                    inner_deals: base_deals.min(1),
                    inner_policy: InnerPolicy::Screen,
                    disable_future_rerolls: mid_campaign,
                    keep_top: 4,
                    se_margin: 0.0,
                    max_survivors: 5,
                    coarse: Some(Stage1CoarseSpec {
                        min_unique_choices: 14,
                        max_seeds: 4,
                        keep_top: 8,
                        se_margin: 0.0,
                        max_survivors: 10,
                    }),
                }),
                stage2_exam_rollouts: Some(s2_exam),
                stage2_lesson_rollouts: Some(s2_lesson),
                stage2_deals: s2_deals,
                stage2_inner_policy: InnerPolicy::FastInner,
                race: Some(RaceSpec {
                    batch: 4,
                    min_seeds: 6,
                    elim_z: 1.65,
                    early_stop_min_seeds: Some(10),
                    early_stop_z: 1.96,
                }),
            }
        }
        Effort::TurboFast => TierPlan {
            stage1: Some(Stage1Spec {
                min_unique_choices: 4,
                max_seeds: 4,
                exam_rollouts: 0,
                lesson_rollouts: 0,
                inner_deals: base_deals.min(1),
                inner_policy: InnerPolicy::Screen,
                disable_future_rerolls: true,
                keep_top: 2,
                se_margin: 0.0,
                max_survivors: 3,
                coarse: Some(Stage1CoarseSpec {
                    min_unique_choices: 12,
                    max_seeds: 2,
                    keep_top: 5,
                    se_margin: 0.0,
                    max_survivors: 6,
                }),
            }),
            stage2_exam_rollouts: Some(0),
            stage2_lesson_rollouts: Some(0),
            stage2_deals: base_deals.min(1),
            stage2_inner_policy: InnerPolicy::Screen,
            race: Some(RaceSpec {
                batch: 4,
                min_seeds: 4,
                elim_z: 1.28,
                early_stop_min_seeds: Some(6),
                early_stop_z: 1.5,
            }),
        },
    }
}

/// Pure Stage-1 CRN proxy selection helper (unit-testable).
/// Always retains baseline `base_rep` plus top finalists (and any within `se_margin` paired SE
/// of the Stage-1 leader), capped at `max_survivors` while preserving original `unique_reps` order.
fn select_survivors_with(
    candidates: &[usize],
    base_rep: usize,
    stage1_grades: &[Vec<i32>],
    keep_top: usize,
    se_margin: f64,
    max_survivors: usize,
) -> Vec<usize> {
    if candidates.len() <= keep_top {
        return candidates.to_vec();
    }
    let mut ranked: Vec<(usize, f64)> = candidates
        .iter()
        .map(|&rep| {
            let g = &stage1_grades[rep];
            let mean = g.iter().map(|&v| f64::from(v)).sum::<f64>() / g.len().max(1) as f64;
            (rep, mean)
        })
        .collect();
    ranked.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    let leader = ranked[0].0;
    let leader_scores: Vec<f64> = stage1_grades[leader].iter().map(|&v| f64::from(v)).collect();

    let mut chosen: Vec<usize> = Vec::new();
    for (rank_pos, &(rep, _)) in ranked.iter().enumerate() {
        if rank_pos < keep_top {
            chosen.push(rep);
        } else if se_margin > 0.0 {
            let cand_scores: Vec<f64> = stage1_grades[rep].iter().map(|&v| f64::from(v)).collect();
            let (_, mean_diff, _, paired_se) = crate::pick::paired_stats(&leader_scores, &cand_scores);
            if (mean_diff - se_margin * paired_se) <= 0.0 {
                chosen.push(rep);
            }
        }
    }

    if !chosen.contains(&base_rep) {
        chosen.push(base_rep);
    }

    if chosen.len() > max_survivors && max_survivors > 0 {
        let mut trimmed: Vec<usize> = Vec::with_capacity(max_survivors);
        let reserve_base = !chosen[..max_survivors].contains(&base_rep);
        let non_base_slots = if reserve_base {
            max_survivors.saturating_sub(1)
        } else {
            max_survivors
        };
        for &rep in &chosen {
            if trimmed.len() >= non_base_slots {
                break;
            }
            trimmed.push(rep);
        }
        if !trimmed.contains(&base_rep) {
            trimmed.push(base_rep);
        }
        chosen = trimmed;
    }

    let keep_set: HashSet<usize> = chosen.into_iter().collect();
    candidates
        .iter()
        .copied()
        .filter(|rep| keep_set.contains(rep))
        .collect()
}

fn select_stage1_survivors(
    unique_reps: &[usize],
    base_rep: usize,
    stage1_grades: &[Vec<i32>],
    spec: Stage1Spec,
) -> Vec<usize> {
    select_survivors_with(
        unique_reps,
        base_rep,
        stage1_grades,
        spec.keep_top,
        spec.se_margin,
        spec.max_survivors,
    )
}

/// Pure racing elimination helper (also directly unit-testable).
/// Returns indices in `active_reps` that should be eliminated after `evaluated` paired seeds.
/// During early racing rounds (`evaluated < RACE_POS_DELTA_PROTECT_SEEDS`), candidates with
/// strictly positive `delta_vs_base` (`cand_mean > base_mean`) are protected from premature
/// elimination by a noisy temporary leader.
fn racing_eliminations_with(
    active_reps: &[usize],
    rep_grades: &[Vec<i32>],
    evaluated: usize,
    min_seeds: usize,
    elim_z: f64,
) -> Vec<usize> {
    if evaluated < min_seeds || active_reps.len() <= 2 {
        return Vec::new();
    }
    let mean_of = |g: &[i32]| g.iter().map(|&v| f64::from(v)).sum::<f64>() / g.len().max(1) as f64;
    let mut ranked_active: Vec<(usize, f64)> = active_reps
        .iter()
        .map(|&rep| (rep, mean_of(&rep_grades[rep])))
        .collect();
    ranked_active.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    let leader = ranked_active[0].0;
    let runner_up = ranked_active[1].0;
    let leader_scores: Vec<f64> = rep_grades[leader].iter().map(|&v| f64::from(v)).collect();
    let base_mean = (!rep_grades[0].is_empty() && rep_grades[0].len() == rep_grades[leader].len())
        .then(|| mean_of(&rep_grades[0]));

    let mut eliminated = Vec::new();
    for &(rep, cand_mean) in &ranked_active[2..] {
        if rep == 0 || rep == leader || rep == runner_up {
            continue;
        }
        if evaluated < RACE_POS_DELTA_PROTECT_SEEDS
            && base_mean.is_some_and(|bm| cand_mean > bm)
        {
            continue;
        }
        let cand_scores: Vec<f64> = rep_grades[rep].iter().map(|&v| f64::from(v)).collect();
        let (_, mean_diff, _, paired_se) = crate::pick::paired_stats(&leader_scores, &cand_scores);
        if mean_diff > 0.0 && (mean_diff - elim_z * paired_se) > 0.0 {
            eliminated.push(rep);
        }
    }
    eliminated
}

#[cfg(test)]
fn racing_eliminations(
    active_reps: &[usize],
    rep_grades: &[Vec<i32>],
    evaluated: usize,
) -> Vec<usize> {
    racing_eliminations_with(active_reps, rep_grades, evaluated, RACE_MIN_SEEDS, RACE_Z)
}

/// Pure leader early-stopping check (unit-testable).
/// Returns `true` once `evaluated >= min_seeds` if the #1 active contender leads EVERY other
/// surviving contender (including #2 and baseline 0) by `mean_diff - z * paired_se > 0`.
fn leader_early_stop(
    active_reps: &[usize],
    rep_grades: &[Vec<i32>],
    evaluated: usize,
    min_seeds: usize,
    z: f64,
) -> bool {
    if evaluated < min_seeds || active_reps.len() < 2 {
        return false;
    }
    let mut ranked_active: Vec<(usize, f64)> = active_reps
        .iter()
        .map(|&rep| {
            let g = &rep_grades[rep];
            let mean = g.iter().map(|&v| f64::from(v)).sum::<f64>() / g.len().max(1) as f64;
            (rep, mean)
        })
        .collect();
    ranked_active.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    let leader = ranked_active[0].0;
    let leader_scores: Vec<f64> = rep_grades[leader].iter().map(|&v| f64::from(v)).collect();

    for &(rep, _) in &ranked_active[1..] {
        let cand_scores: Vec<f64> = rep_grades[rep].iter().map(|&v| f64::from(v)).collect();
        let (_, mean_diff, _, paired_se) = crate::pick::paired_stats(&leader_scores, &cand_scores);
        if !(mean_diff > 0.0 && (mean_diff - z * paired_se) > 0.0) {
            return false;
        }
    }
    true
}

/// Complementary error function `erfc(x)` for `x >= 0` via Abramowitz & Stegun 7.1.26
/// (max absolute error `< 1.5e-7`, zero external dependencies).
fn erfc_nonneg(x: f64) -> f64 {
    let t = 1.0 / (1.0 + 0.3275911 * x);
    let poly = t
        * (0.254829592
            + t * (-0.284496736
                + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))));
    poly * (-x * x).exp()
}

/// Standard normal upper tail probability `Phi(-z) = P(Z >= z)`.
fn normal_tail_cdf(z: f64) -> f64 {
    if z >= 0.0 {
        0.5 * erfc_nonneg(z * std::f64::consts::FRAC_1_SQRT_2)
    } else {
        1.0 - 0.5 * erfc_nonneg((-z) * std::f64::consts::FRAC_1_SQRT_2)
    }
}

/// Exact normal expected-value-of-perfect-information (expected regret) in `評価値`
/// when choosing the current leader over a contender with mean gap `gap = leader - contender`
/// and paired standard error `se`: `E[max(0, X)] = se * phi(z) - gap * Phi(-z)` where `z = gap / se`.
pub(crate) fn normal_expected_regret(gap: f64, se: f64) -> f64 {
    if !gap.is_finite() || !se.is_finite() {
        return f64::INFINITY;
    }
    if se <= 0.0 {
        return (-gap).max(0.0);
    }
    let z = gap / se;
    let phi = (-0.5 * z * z).exp() / (2.0 * std::f64::consts::PI).sqrt();
    let tail = normal_tail_cdf(z);
    (se * phi - gap * tail).max(0.0)
}

/// Pure adaptive paired-SE / EVPI contender selection helper (unit-testable).
/// Given active contenders that all have `evaluated` paired grades, returns the subset
/// (leader + unpruned contenders) that still need additional paired seeds.
/// A contender is pruned when EITHER:
/// - `mean_diff > 0.0 && mean_diff >= z * paired_se` (paired-SE separation), OR
/// - `evpi_eval > 0.0 && normal_expected_regret(mean_diff, paired_se) <= evpi_eval`
///   (expected Eval lost by picking the leader is within the indifference zone).
/// Clearly-losing choices (including `base_rep` when not close to the leader) are pruned;
/// `delta_vs_base` / `paired_se_vs_base` remain strictly paired over `min(len, base_len)`.
/// Returns an empty `Vec` when `active_reps.len() < 2`, `evaluated < 2`, `z <= 0.0`,
/// or no contender remains unpruned.
fn adaptive_close_contenders(
    active_reps: &[usize],
    rep_grades: &[Vec<i32>],
    evaluated: usize,
    z: f64,
    evpi_eval: f64,
) -> Vec<usize> {
    if active_reps.len() < 2
        || evaluated < 2
        || !z.is_finite()
        || z <= 0.0
        || !evpi_eval.is_finite()
    {
        return Vec::new();
    }
    let mut ranked_active: Vec<(usize, f64)> = active_reps
        .iter()
        .map(|&rep| {
            let g = &rep_grades[rep][..evaluated.min(rep_grades[rep].len())];
            let mean = g.iter().map(|&v| f64::from(v)).sum::<f64>() / g.len().max(1) as f64;
            (rep, mean)
        })
        .collect();
    ranked_active.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    let leader = ranked_active[0].0;
    let leader_scores: Vec<f64> = rep_grades[leader][..evaluated.min(rep_grades[leader].len())]
        .iter()
        .map(|&v| f64::from(v))
        .collect();

    let mut close_set = HashSet::new();
    for &(rep, _) in &ranked_active[1..] {
        let cand_scores: Vec<f64> = rep_grades[rep][..evaluated.min(rep_grades[rep].len())]
            .iter()
            .map(|&v| f64::from(v))
            .collect();
        let pair_len = leader_scores.len().min(cand_scores.len());
        if pair_len < 2 {
            close_set.insert(rep);
            continue;
        }
        let (_, mean_diff, _, paired_se) =
            crate::pick::paired_stats(&leader_scores[..pair_len], &cand_scores[..pair_len]);
        let z_separated = mean_diff > 0.0 && (mean_diff - z * paired_se) >= 0.0;
        let evpi_indifferent =
            evpi_eval > 0.0 && normal_expected_regret(mean_diff, paired_se) <= evpi_eval;
        if !(z_separated || evpi_indifferent) {
            close_set.insert(rep);
        }
    }
    if close_set.is_empty() {
        return Vec::new();
    }
    close_set.insert(leader);
    active_reps
        .iter()
        .copied()
        .filter(|rep| close_set.contains(rep))
        .collect()
}

fn build_worlds_for_seeds<'a>(
    env: &'a ProduceSimEnv,
    r: &Request,
    base: &SimState<'a>,
    seeds: &[u64],
) -> Result<Vec<(SimState<'a>, Option<&'a str>)>, ProduceError> {
    let mut worlds = Vec::with_capacity(seeds.len());
    for &seed in seeds {
        let mut s = base.clone();
        s.seed = seed;
        s.event_weeks.clear();
        // Reset randomness without replaying this week's entry effects.
        s.begin_week(r.week);
        s.schedule_support_events();
        let reward = if r.week < env.master.midterm_week()
            && !r
                .items
                .iter()
                .any(|n| env.items.get(n).is_some_and(removes_basics))
        {
            midterm_reward(
                &env.items,
                &s.info.plan,
                r.config.midterm_item.as_deref(),
                seed,
            )?
        } else {
            None
        };
        worlds.push((s, reward));
    }
    Ok(worlds)
}

fn build_worlds<'a>(
    env: &'a ProduceSimEnv,
    r: &Request,
    base: &SimState<'a>,
    seed_count: usize,
) -> Result<Vec<(SimState<'a>, Option<&'a str>)>, ProduceError> {
    build_worlds_for_seeds(env, r, base, &r.seeds[..seed_count])
}

pub fn evaluate(env: &ProduceSimEnv, r: Request) -> Result<Report, ProduceError> {
    evaluate_with_model(env, r, None)
}

pub fn evaluate_with_model(
    env: &ProduceSimEnv,
    r: Request,
    model: Option<&DistillModel>,
) -> Result<Report, ProduceError> {
    evaluate_inner(env, r, model, None, None)
}

pub fn evaluate_with_model_and_shared(
    env: &ProduceSimEnv,
    r: Request,
    model: Option<&DistillModel>,
    shared: Option<Arc<SharedCaches>>,
) -> Result<Report, ProduceError> {
    evaluate_inner(env, r, model, None, shared)
}

#[doc(hidden)]
pub fn evaluate_with_inner_policy(
    env: &ProduceSimEnv,
    r: Request,
    model: Option<&DistillModel>,
    inner_policy: InnerPolicy,
) -> Result<Report, ProduceError> {
    evaluate_inner(env, r, model, Some(inner_policy), None)
}

fn evaluate_inner(
    env: &ProduceSimEnv,
    r: Request,
    model: Option<&DistillModel>,
    inner_policy_override: Option<InnerPolicy>,
    shared: Option<Arc<memo::SharedCaches>>,
) -> Result<Report, ProduceError> {
    if r.seeds.is_empty() || r.choices.is_empty() {
        return Err(invalid("empty comparison"));
    }
    let value_model = match &r.value_model_path {
        Some(path) => Some(value_cv::ProduceValueModel::from_file(path)?),
        None => None,
    };
    let mut observed = r.observed(env, model)?;
    observed.inner_policy = inner_policy_override.unwrap_or(InnerPolicy::Full);
    observed.prepare_battle_pool();
    let (rep_of, unique_reps) = r.equivalence_classes(&observed);
    let plan = tier_plan(&r, env.master.final_week());
    let shared = shared.unwrap_or_else(|| Arc::new(memo::SharedCaches::default()));

    let n = r.choices.len();
    let total_seeds = r.seeds.len();
    let base_rep = rep_of[0];

    let mut rep_grades: Vec<Vec<i32>> = vec![Vec::new(); n];
    let mut rep_passes: Vec<usize> = vec![0; n];
    let mut rep_eliminated: Vec<bool> = vec![false; n];
    let mut rep_stage2: Vec<bool> = vec![false; n];

    let mut stage1_survivors: Option<usize> = None;
    let mut stage1_seconds = 0.0f64;
    let mut stage1_base_grades: Option<Vec<i32>> = None;

    let stage2_reps: Vec<usize> = match plan.stage1 {
        Some(s1) if stage1_should_run(s1, unique_reps.len()) => {
            let t1 = Instant::now();
            let s1_seeds = s1.max_seeds.min(total_seeds);
            let mut s1_obs = observed.clone();
            s1_obs.exam_rollouts = Some(s1.exam_rollouts);
            s1_obs.lesson_rollouts = Some(s1.lesson_rollouts);
            s1_obs.deals = s1.inner_deals;
            s1_obs.inner_policy = inner_policy_override.unwrap_or(s1.inner_policy);
            if s1.disable_future_rerolls
                && !r.choices.iter().any(|c| matches!(c, Choice::Reroll { .. }))
            {
                s1_obs.rerolls_left = 0;
            }
            let s1_worlds = build_worlds(env, &r, &s1_obs, s1_seeds)?;
            let mut s1_grades: Vec<Vec<i32>> = vec![Vec::new(); n];
            let mut s1_passes: Vec<usize> = vec![0; n];
            let use_coarse = s1
                .coarse
                .filter(|c| unique_reps.len() > c.min_unique_choices && c.max_seeds < s1_seeds);
            let survivors = if let Some(coarse) = use_coarse {
                // S1a (coarse): evaluate all unique choices on seeds 0..s1a_seeds.
                let s1a_seeds = coarse.max_seeds;
                let s1a_out = run_batch(
                    &r,
                    &s1_worlds,
                    0..s1a_seeds,
                    &unique_reps,
                    r.workers,
                    &shared,
                    None,
                )?;
                for (pos, &rep) in unique_reps.iter().enumerate() {
                    let mut grades = Vec::with_capacity(s1_seeds);
                    let mut passes = 0usize;
                    for &(grade, passed) in &s1a_out[pos] {
                        grades.push(grade);
                        passes += usize::from(passed);
                    }
                    s1_grades[rep] = grades;
                    s1_passes[rep] = passes;
                }
                let s1a_survivors = select_survivors_with(
                    &unique_reps,
                    base_rep,
                    &s1_grades,
                    coarse.keep_top,
                    coarse.se_margin,
                    coarse.max_survivors,
                );
                // S1b (refine): evaluate S1a survivors on additional seeds s1a_seeds..s1_seeds
                // and append to their 0..s1a_seeds grades without recomputation.
                let s1b_out = run_batch(
                    &r,
                    &s1_worlds,
                    s1a_seeds..s1_seeds,
                    &s1a_survivors,
                    r.workers,
                    &shared,
                    None,
                )?;
                for (pos, &rep) in s1a_survivors.iter().enumerate() {
                    for &(grade, passed) in &s1b_out[pos] {
                        s1_grades[rep].push(grade);
                        s1_passes[rep] += usize::from(passed);
                    }
                }
                select_stage1_survivors(&s1a_survivors, base_rep, &s1_grades, s1)
            } else {
                let s1_out = run_batch(
                    &r,
                    &s1_worlds,
                    0..s1_seeds,
                    &unique_reps,
                    r.workers,
                    &shared,
                    None,
                )?;
                for (pos, &rep) in unique_reps.iter().enumerate() {
                    let mut grades = Vec::with_capacity(s1_seeds);
                    let mut passes = 0usize;
                    for &(grade, passed) in &s1_out[pos] {
                        grades.push(grade);
                        passes += usize::from(passed);
                    }
                    s1_grades[rep] = grades;
                    s1_passes[rep] = passes;
                }
                select_stage1_survivors(&unique_reps, base_rep, &s1_grades, s1)
            };
            let survivor_set: HashSet<usize> = survivors.iter().copied().collect();
            for &rep in &unique_reps {
                if !survivor_set.contains(&rep) {
                    rep_grades[rep] = std::mem::take(&mut s1_grades[rep]);
                    rep_passes[rep] = s1_passes[rep];
                    rep_eliminated[rep] = true;
                }
            }
            stage1_base_grades = Some(std::mem::take(&mut s1_grades[base_rep]));
            stage1_survivors = Some(survivors.len());
            stage1_seconds = t1.elapsed().as_secs_f64();
            survivors
        }
        _ => unique_reps.clone(),
    };

    let t2 = Instant::now();
    let mut s2_obs = observed.clone();
    if r.effort != Effort::Lossless {
        s2_obs.exam_rollouts = plan.stage2_exam_rollouts;
        s2_obs.lesson_rollouts = plan.stage2_lesson_rollouts;
        s2_obs.deals = plan.stage2_deals;
        s2_obs.inner_policy = inner_policy_override.unwrap_or(plan.stage2_inner_policy);
    }
    let exam_rollouts_used = s2_obs.exam_rollouts.unwrap_or_else(|| {
        s2_obs
            .lesson_rollouts
            .unwrap_or((s2_obs.deals.max(1) * 2).clamp(16, 48))
            .max(1)
    });
    let worlds = build_worlds(env, &r, &s2_obs, total_seeds)?;
    let pre_solved_training = pre_solve_w17_training(env, &r, &s2_obs, &stage2_reps, &shared);

    for &rep in &stage2_reps {
        rep_stage2[rep] = true;
    }

    let mut active = stage2_reps.clone();
    let mut early_stopped = false;
    let allow_race_elim =
        r.effort == Effort::Lossless || stage2_reps.len() > SMALL_CHOICE_NO_ELIM_MAX;
    match plan.race {
        None => {
            let batch_out = run_batch(
                &r,
                &worlds,
                0..total_seeds,
                &stage2_reps,
                r.workers,
                &shared,
                pre_solved_training.as_ref(),
            )?;
            for (pos, &rep) in stage2_reps.iter().enumerate() {
                let mut grades = Vec::with_capacity(total_seeds);
                let mut passes = 0usize;
                for &(grade, passed) in &batch_out[pos] {
                    grades.push(grade);
                    passes += usize::from(passed);
                }
                rep_grades[rep] = grades;
                rep_passes[rep] = passes;
            }
        }
        Some(race) => {
            let mut batch_start = 0usize;
            while batch_start < total_seeds {
                // Skip barrier syncs across seeds where neither elimination nor early-stopping can fire.
                let protected_floor = if active.contains(&base_rep) { 3 } else { 2 };
                let can_elim = allow_race_elim && active.len() > protected_floor;
                let batch_end = if !can_elim {
                    match race.early_stop_min_seeds {
                        None => total_seeds,
                        Some(early_min) if batch_start < early_min => early_min.min(total_seeds),
                        Some(_) => (batch_start + race.batch.max(8)).min(total_seeds),
                    }
                } else if batch_start < race.min_seeds {
                    race.min_seeds.min(total_seeds)
                } else {
                    (batch_start + race.batch).min(total_seeds)
                };
                let batch_out = run_batch(
                    &r,
                    &worlds,
                    batch_start..batch_end,
                    &active,
                    r.workers,
                    &shared,
                    pre_solved_training.as_ref(),
                )?;
                for (pos, &rep) in active.iter().enumerate() {
                    for &(grade, passed) in &batch_out[pos] {
                        rep_grades[rep].push(grade);
                        rep_passes[rep] += usize::from(passed);
                    }
                }
                if batch_end < total_seeds {
                    if allow_race_elim {
                        let to_elim = racing_eliminations_with(
                            &active,
                            &rep_grades,
                            batch_end,
                            race.min_seeds,
                            race.elim_z,
                        );
                        if !to_elim.is_empty() {
                            for &rep in &to_elim {
                                rep_eliminated[rep] = true;
                            }
                            active.retain(|rep| !rep_eliminated[*rep]);
                        }
                    }
                    if let Some(early_min) = race.early_stop_min_seeds {
                        if leader_early_stop(
                            &active,
                            &rep_grades,
                            batch_end,
                            early_min,
                            race.early_stop_z,
                        ) {
                            early_stopped = true;
                            break;
                        }
                    }
                }
                batch_start = batch_end;
            }
        }
    }

    // POLICY[TERM-02] Adaptive paired-SE / EVPI deal refinement: when enabled and top contenders
    // remain within `adaptive_z` paired SE and above `adaptive_evpi_eval` expected regret after
    // `total_seeds`, incrementally extend only the leader and close contenders with contiguous
    // continuation seeds reusing `SharedCaches`.
    let mut all_seeds = r.seeds.clone();
    let mut extra_seeds: Vec<u64> = Vec::new();
    let mut adaptive_rounds = 0usize;
    if !early_stopped {
        if let Some(max_seeds) = r.adaptive_max_seeds.filter(|&m| m > total_seeds) {
            let z = r.adaptive_z.unwrap_or(ADAPTIVE_DEFAULT_Z);
            let evpi_eval = r.adaptive_evpi_eval.unwrap_or(ADAPTIVE_DEFAULT_EVPI_EVAL);
            let step = total_seeds.clamp(4, 16);
            let mut current_seeds = total_seeds;
            let mut adaptive_active = active;
            while current_seeds < max_seeds && adaptive_active.len() >= 2 {
                let close = adaptive_close_contenders(
                    &adaptive_active,
                    &rep_grades,
                    current_seeds,
                    z,
                    evpi_eval,
                );
                if close.is_empty() {
                    break;
                }
                let next_target = (current_seeds + step).min(max_seeds);
                let add_count = next_target - current_seeds;
                let seed_start = all_seeds.iter().copied().max().unwrap_or(0).wrapping_add(1);
                let new_seeds: Vec<u64> = (0..add_count)
                    .map(|k| seed_start.wrapping_add(k as u64))
                    .collect();
                let extra_worlds = build_worlds_for_seeds(env, &r, &s2_obs, &new_seeds)?;
                let extra_out = run_batch(
                    &r,
                    &extra_worlds,
                    0..add_count,
                    &close,
                    r.workers,
                    &shared,
                    pre_solved_training.as_ref(),
                )?;
                for (pos, &rep) in close.iter().enumerate() {
                    for &(grade, passed) in &extra_out[pos] {
                        rep_grades[rep].push(grade);
                        rep_passes[rep] += usize::from(passed);
                    }
                }
                all_seeds.extend_from_slice(&new_seeds);
                extra_seeds.extend_from_slice(&new_seeds);
                current_seeds = next_target;
                adaptive_active = close;
                adaptive_rounds += 1;
            }
        }
    }
    let stage2_seconds = t2.elapsed().as_secs_f64();

    // Optional unbiased control-variate metadata (leaves raw `grades` untouched).
    let mut rep_cv_mean: Vec<Option<f64>> = vec![None; n];
    let mut rep_cv_paired_se: Vec<Option<f64>> = vec![None; n];
    if let Some(vm) = &value_model {
        let aux_count = (total_seeds * 4).clamp(64, 256);
        let mut seed_fp = 0x5643_5641_5558u64 ^ (r.week as u64);
        for &s in &r.seeds {
            seed_fp = mix_seed(seed_fp, s, 31);
        }
        let aux_seeds: Vec<u64> = (0..aux_count)
            .map(|m| mix_seed(seed_fp, m as u64, 97))
            .collect();

        let mut rep_ctrl: HashMap<usize, Vec<f64>> = HashMap::with_capacity(unique_reps.len());
        let mut rep_aux: HashMap<usize, Vec<f64>> = HashMap::with_capacity(unique_reps.len());
        for &rep in &unique_reps {
            let eval_n = rep_grades[rep].len();
            let ctrl: Vec<f64> = all_seeds[..eval_n]
                .iter()
                .map(|&sd| cheap_control_value(&observed, &r, rep, sd, vm))
                .collect();
            let aux: Vec<f64> = aux_seeds
                .iter()
                .map(|&sd| cheap_control_value(&observed, &r, rep, sd, vm))
                .collect();
            let y: Vec<f64> = rep_grades[rep].iter().map(|&g| f64::from(g)).collect();
            let single = value_cv::control_variate_estimate(&y, &ctrl, Some(&aux), None, None);
            rep_cv_mean[rep] = Some(single.mean);
            rep_ctrl.insert(rep, ctrl);
            rep_aux.insert(rep, aux);
        }
        let base_y: Vec<f64> = rep_grades[base_rep].iter().map(|&g| f64::from(g)).collect();
        let base_ctrl = &rep_ctrl[&base_rep];
        let base_aux = &rep_aux[&base_rep];
        for &rep in &unique_reps {
            if rep == base_rep {
                rep_cv_paired_se[rep] = Some(0.0);
                continue;
            }
            let y: Vec<f64> = rep_grades[rep].iter().map(|&g| f64::from(g)).collect();
            let k = y.len().min(base_y.len());
            let paired = value_cv::paired_control_variate_estimate(
                &y[..k],
                &base_y[..k],
                &rep_ctrl[&rep][..k],
                &base_ctrl[..k],
                Some(&rep_aux[&rep]),
                Some(base_aux),
                None,
                None,
            );
            rep_cv_paired_se[rep] = Some(paired.se);
        }
    }

    let mut ranked: Vec<_> = (0..n)
        .map(|index| {
            let rep = rep_of[index];
            let grades = rep_grades[rep].clone();
            let seeds_evaluated = grades.len();
            Estimate {
                index,
                mean_grade: 0.,
                delta_vs_base: 0.,
                paired_se_vs_base: 0.,
                win_rate_vs_base: 0.,
                grades,
                passes: rep_passes[rep],
                seeds_evaluated,
                eliminated: rep_eliminated[rep],
                cv_mean_grade: rep_cv_mean[rep],
                cv_paired_se: rep_cv_paired_se[rep],
                strictly_dominates_base: choice_strictly_dominates_base(&observed, &r, index),
            }
        })
        .collect();

    let to_f64 = |gs: &[i32]| gs.iter().map(|&g| f64::from(g)).collect::<Vec<_>>();
    let baseline = to_f64(&ranked[0].grades);
    let stage1_baseline = stage1_base_grades.as_deref().map(to_f64);
    for e in &mut ranked {
        let rep = rep_of[e.index];
        let ref_base = if rep_stage2[rep] {
            baseline.as_slice()
        } else {
            stage1_baseline.as_deref().unwrap_or(baseline.as_slice())
        };
        let scores = to_f64(&e.grades);
        let pair_len = scores.len().min(ref_base.len());
        (
            e.mean_grade,
            e.delta_vs_base,
            e.win_rate_vs_base,
            e.paired_se_vs_base,
        ) = crate::pick::paired_stats(&scores[..pair_len], &ref_base[..pair_len]);
        if scores.len() > pair_len {
            e.mean_grade = scores.iter().sum::<f64>() / scores.len() as f64;
        }
    }
    ranked.sort_by(|a, b| {
        let a_s2 = rep_stage2[rep_of[a.index]];
        let b_s2 = rep_stage2[rep_of[b.index]];
        a.eliminated
            .cmp(&b.eliminated)
            .then_with(|| b_s2.cmp(&a_s2))
            .then_with(|| b.seeds_evaluated.cmp(&a.seeds_evaluated))
            .then_with(|| b.mean_grade.total_cmp(&a.mean_grade))
            .then_with(|| a.index.cmp(&b.index))
    });
    Ok(Report {
        best_index: ranked[0].index,
        ranked,
        effort: r.effort,
        exam_rollouts_used,
        stage1_survivors,
        stage1_seconds,
        stage2_seconds,
        extra_seeds,
        adaptive_rounds,
    })
}

pub fn can_upgrade(env: &ProduceSimEnv, name: &str) -> bool {
    !name.ends_with('+')
        && env
            .cards
            .get(name)
            .is_some_and(|c| c.card_type != CardType::Trouble)
        && env.cards.contains_key(&format!("{name}+"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn w8() -> Request {
        serde_json::from_value(json!({
          "config":{"midterm_item":"はつぼしメダル（橙）","exam_rollouts":128},
          "week":8,"stats":[710,590,410],"max_stamina":40,"stamina":32,
          "p_points":100,"deck":["視線の基本","ステップの基本","ステージングの基本","思考の基本","タイミングの基本","眠気","楽観的+"],
          "items":[],"drinks":[],"seeds":[15],
          "choices":[{"kind":"save"},{"kind":"card","name":"情熱ターン","price":50},{"kind":"delete","index":0,"price":100}]
        })).unwrap()
    }

    #[test]
    fn continuation_requires_identical_streams_order_and_growth() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let base = w8().observed(&env, None).unwrap();
        let key = continuation_key(&base);
        let mut same = base.clone();
        Choice::Save.apply(&mut same).unwrap();
        assert_eq!(key, continuation_key(&same));
        for change in [
            (|s: &mut SimState| {
                s.rng.next_u64();
            }) as fn(&mut SimState),
            |s| {
                s.world_rng.next_u64();
            },
            |s| {
                s.proc_rng.next_u64();
            },
            |s| s.deck.swap(0, 1),
            |s| s.decision_counter += 1,
            |s| s.support.para_bonus_pct.vo += 0.01,
            |s| s.min_hp_reached -= 1,
            |s| s.item_counts.push(1),
        ] {
            let mut changed = base.clone();
            change(&mut changed);
            assert_ne!(key, continuation_key(&changed));
        }
    }

    #[test]
    fn w8_saving_and_purchases_preserve_budgets_and_future_medal() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let r = w8();
        let base = r.observed(&env, None).unwrap();
        for (i, (points, size)) in [(100, 7), (50, 8), (0, 6)].into_iter().enumerate() {
            let mut s = base.clone();
            r.apply_root(i, &mut s).unwrap();
            assert_eq!((s.p_points, s.deck.len()), (points, size));
            assert_eq!(
                (s.deals, s.exam_rollouts, s.lesson_rollouts),
                (8, Some(128), None)
            );
            assert!(!s.projecting);
            assert!(s.held_items.is_empty());
            assert_eq!(
                midterm_reward(
                    &env.items,
                    &s.info.plan,
                    r.config.midterm_item.as_deref(),
                    s.seed
                )
                .unwrap(),
                Some("はつぼしメダル（橙）")
            );
        }
    }

    #[test]
    fn w8_full_length() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let r = w8();
        let expected = finish_run(
            r.observed(&env, None).unwrap(),
            r.config.effective_base_sp_rate(),
            false,
            r.config.midterm_item.as_deref(),
            None,
        )
        .unwrap();
        let report = evaluate(&env, r).unwrap();
        let save = report.ranked.iter().find(|e| e.index == 0).unwrap();
        assert_eq!(save.grades, [expected.eval_score]);
        assert_eq!(save.passes, usize::from(expected.failed_week.is_none()));
        assert_eq!(save.seeds_evaluated, 1);
        assert!(!save.eliminated);
        assert!(
            report
                .ranked
                .windows(2)
                .all(|w| w[0].mean_grade >= w[1].mean_grade)
        );
    }

    #[test]
    fn equivalence_classes_deduplicate_w17_save_rest_basic_dups_and_trigger_free_self_drink() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        // 1. W17 save == rest (event +25 HP) + duplicate basic upgrades/deletes + trigger-free self-drink
        let r_w17: Request = serde_json::from_value(json!({
          "config":{"exam_rollouts":16},
          "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
          "p_points":300,
          "deck":["ステップの基本","ステップの基本","視線の基本","眠気","楽観的+"],
          "items":[],"drinks":["センブリソーダ","リカバリドリンク"],
          "midterm_score":25000,"midterm_rank":1,
          "seeds":[1],
          "choices":[
            {"kind":"save"},
            {"kind":"event","hp":25},
            {"kind":"upgrade","index":0,"price":100},
            {"kind":"upgrade","index":1,"price":100},
            {"kind":"delete","index":0,"price":125},
            {"kind":"delete","index":1,"price":125},
            {"kind":"drink","name":"センブリソーダ","index":0,"price":0},
            {"kind":"event","hp":-16}
          ]
        }))
        .unwrap();
        let obs = r_w17.observed(&env, None).unwrap();
        let (rep_of, unique) = r_w17.equivalence_classes(&obs);
        // choice 1 (event +25hp) saturates to same W18 HP (36) as choice 0 (save)
        assert_eq!(rep_of[1], 0);
        // KeyedRng copy numbering and deck order keep duplicate Upgrade indices distinct.
        assert_ne!(rep_of[3], 2);
        // choice 5 (delete idx 1) deduplicates with choice 4 (delete idx 0)
        assert_eq!(rep_of[5], 4);
        // choice 6 (trigger-free self-drink replace at price 0) deduplicates with choice 0 (save)
        assert_eq!(rep_of[6], 0);
        // choice 7 (-16 HP -> stamina 1 -> W18 pre-exam heal 1+25=26 < 36) MUST NOT deduplicate with save!
        assert_ne!(rep_of[7], 0);
        assert_eq!(unique, vec![0, 2, 3, 4, 7]);

        // 2. When a DrinkGet trigger IS active, self-drink replacement MUST NOT deduplicate with Save!
        let mut obs_with_trig = obs.clone();
        obs_with_trig.support.triggers.push(
            serde_json::from_value(json!({
                "source": "support:test",
                "text": "drink get +10 vo",
                "on": "drink_get",
                "gains": [10, 0, 0],
                "rate": 1.0,
                "max_count": 3
            }))
            .unwrap(),
        );
        obs_with_trig.trig_counts.push(0);
        let (rep_trig, _) = r_w17.equivalence_classes(&obs_with_trig);
        assert_ne!(
            rep_trig[6], 0,
            "active DrinkGet trigger must prevent self-drink dedup"
        );
    }

    #[test]
    fn racing_eliminates_dominated_choices_and_protects_baseline_top_two_and_early_positive_delta() {
        // 6 unique choices, 8 seeds evaluated so far (< RACE_POS_DELTA_PROTECT_SEEDS = 24):
        // choice 0 (baseline):          ~18000 (clearly worse than leader, MUST stay protected!)
        // choice 1 (leader):            ~21000
        // choice 2 (runner_up):         ~20400 (worse than leader, MUST stay protected as top 2!)
        // choice 3 (neg-delta dom):     ~17000 (below baseline & dominated -> MUST be eliminated!)
        // choice 4 (close noisy):       ~20200 with high noise (not significantly worse -> MUST survive!)
        // choice 5 (early pos-delta):   ~19000 (above baseline at n=8 < 24 -> MUST be protected!)
        let active = vec![0, 1, 2, 3, 4, 5];
        let rep_grades = vec![
            vec![18000, 18100, 17900, 18050, 17950, 18020, 17980, 18000],
            vec![21000, 21100, 20900, 21050, 20950, 21020, 20980, 21000],
            vec![20400, 20500, 20300, 20450, 20350, 20420, 20380, 20400],
            vec![17000, 17090, 16910, 17040, 16960, 17010, 16990, 17000],
            vec![21500, 19500, 21200, 19400, 21400, 19300, 21100, 19200],
            vec![19000, 19090, 18910, 19040, 18960, 19010, 18990, 19000],
        ];
        // Before min_seeds (8), nothing eliminated.
        assert!(racing_eliminations(&active, &rep_grades, 4).is_empty());
        // At n=8 (< 24), negative-delta choice 3 is eliminated while positive-delta choice 5 is protected.
        let elim_early = racing_eliminations(&active, &rep_grades, 8);
        assert_eq!(
            elim_early,
            vec![3],
            "only negative-delta dominated choice 3 eliminated before n=24"
        );
        // Once evaluated >= 24, clearly dominated positive-delta choice 5 may also be eliminated.
        let rep_grades_24: Vec<Vec<i32>> = rep_grades
            .iter()
            .map(|g| g.iter().copied().cycle().take(24).collect())
            .collect();
        let elim_late = racing_eliminations(&active, &rep_grades_24, 24);
        assert!(
            elim_late.contains(&5) && elim_late.contains(&3),
            "at n=24 clearly dominated positive-delta choice 5 and negative-delta choice 3 are eliminated: {elim_late:?}"
        );
        assert!(
            !elim_late.contains(&0) && !elim_late.contains(&1) && !elim_late.contains(&2),
            "baseline 0 and top-2 (1, 2) must remain protected at n=24: {elim_late:?}"
        );
        // Negative test: equal-to-baseline (delta_vs_base == 0.0) dominated choice IS eliminated early.
        let mut rep_zero_delta = rep_grades.clone();
        rep_zero_delta[5] = rep_grades[0].clone();
        let elim_zero = racing_eliminations(&active, &rep_zero_delta, 8);
        assert_eq!(
            elim_zero,
            vec![5, 3],
            "zero-delta (not strictly positive) dominated choice 5 is not protected"
        );
    }

    #[test]
    fn week_boundary_memo_caches_converging_tails_bit_exact() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        // Two W17 choices that differ only in consumed RNG before W18 (so memo.roots misses,
        // while memo.weeks hits after begin_week(18) reseeds streams).
        let r: Request = serde_json::from_value(json!({
          "config":{"exam_rollouts":4},
          "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
          "p_points":300,
          "deck":["ステップの基本","視線の基本","眠気","楽観的+","情熱ターン+","存在感+"],
          "items":[],"drinks":["センブリソーダ"],
          "midterm_score":25000,"midterm_rank":1,
          "seeds":[42],
          "choices":[{"kind":"save"}]
        }))
        .unwrap();
        let obs = r.observed(&env, None).unwrap();
        let memo = Arc::new(memo::Memo::default());
        let (a_score, a_pass) = memo::enter(memo.clone(), || {
            finish_outcome(obs.clone(), r.config.effective_base_sp_rate(), None).unwrap()
        });
        assert_eq!(memo.weeks.len(), 1);

        let mut converged = obs.clone();
        converged.rng.next_u64();
        converged.world_rng.next_u64();
        converged.stamina = 36; // saturates to same W18 HP (36) as stamina=17
        converged.p_points = 0;
        let (b_score, b_pass) = memo::enter(memo.clone(), || {
            finish_outcome(converged, r.config.effective_base_sp_rate(), None).unwrap()
        });
        assert_eq!((a_score, a_pass), (b_score, b_pass));
        assert_eq!(
            memo.weeks.len(),
            1,
            "second converging branch must hit memo.weeks without adding a new entry"
        );
    }

    #[test]
    fn terminal_race_choices_and_value_cv_end_to_end() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let model_path = std::env::temp_dir().join(format!(
            "gk_test_produce_value_{}.json",
            std::process::id()
        ));
        std::fs::write(
            &model_path,
            value_cv::tests::synthetic_value_model_json(12000.0, 2.1, 150.0),
        )
        .unwrap();

        let make_req = |race: bool, vm: Option<String>| -> Request {
            serde_json::from_value(json!({
              "config":{"exam_rollouts":4},
              "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
              "p_points":300,
              "deck":["ステップの基本","ステップの基本","視線の基本","眠気","楽観的+","情熱ターン+","存在感+"],
              "items":[],"drinks":["センブリソーダ"],
              "midterm_score":25000,"midterm_rank":1,
              "seeds":[1,2,3,4,5,6,7,8,9,10,11,12],
              "workers":4,
              "race_choices":race,
              "value_model_path":vm,
              "choices":[
                {"kind":"save"},
                {"kind":"event","stats":[400,400,400]},
                {"kind":"event","stats":[250,250,250]},
                {"kind":"event","stats":[0,0,0],"hp":-16},
                {"kind":"event","hp":25}
              ]
            }))
            .unwrap()
        };

        let full = evaluate(&env, make_req(false, None)).unwrap();
        let full_cv = evaluate(
            &env,
            make_req(false, Some(model_path.to_string_lossy().into_owned())),
        )
        .unwrap();
        let raced = evaluate(&env, make_req(true, None)).unwrap();

        let _ = std::fs::remove_file(&model_path);

        // Enabling value_model_path leaves raw grades and ranking 100% untouched, while attaching CV metadata.
        assert_eq!(full.best_index, full_cv.best_index);
        for (a, b) in full.ranked.iter().zip(&full_cv.ranked) {
            assert_eq!(a.index, b.index);
            assert_eq!(a.grades, b.grades);
            assert_eq!(a.passes, b.passes);
            assert!(a.cv_mean_grade.is_none());
            assert!(b.cv_mean_grade.is_some());
            assert!(b.cv_paired_se.is_some());
        }

        // Racing finds the exact same winner and eliminates dominated choice 3 early (fewer seeds evaluated).
        assert_eq!(raced.best_index, full.best_index);
        let base_raced = raced.ranked.iter().find(|e| e.index == 0).unwrap();
        assert!(!base_raced.eliminated);
        assert_eq!(base_raced.seeds_evaluated, 12);
        let dom_raced = raced.ranked.iter().find(|e| e.index == 3).unwrap();
        assert!(dom_raced.eliminated, "dominated choice 3 should be eliminated");
        assert_eq!(dom_raced.seeds_evaluated, RACE_MIN_SEEDS);
        let raced_total: usize = raced.ranked.iter().map(|e| e.seeds_evaluated).sum();
        let full_total: usize = full.ranked.iter().map(|e| e.seeds_evaluated).sum();
        assert!(raced_total < full_total, "raced {raced_total} vs full {full_total}");
        // Save (index 0) and event +25hp (index 4) must match bit-exact.
        let save_full = full.ranked.iter().find(|e| e.index == 0).unwrap();
        let rest_full = full.ranked.iter().find(|e| e.index == 4).unwrap();
        assert_eq!(save_full.grades, rest_full.grades);
    }

    #[test]
    fn duplicate_untrained_delete_dedups_bit_exact_while_upgrade_stays_distinct() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let req: Request = serde_json::from_value(json!({
          "config":{"exam_rollouts":4},
          "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
          "p_points":300,
          "deck":["ステップの基本","ステップの基本","視線の基本","表現の基本","眠気","楽観的+","情熱ターン+","存在感+"],
          "items":[],"drinks":["センブリソーダ"],
          "midterm_score":25000,"midterm_rank":1,
          "seeds":[1,2,3],
          "choices":[
            {"kind":"delete","index":0,"price":125},
            {"kind":"delete","index":1,"price":125},
            {"kind":"upgrade","index":0,"price":100},
            {"kind":"upgrade","index":1,"price":100}
          ]
        }))
        .unwrap();
        let obs = req.observed(&env, None).unwrap();
        let (rep_of, unique) = req.equivalence_classes(&obs);
        assert_eq!(rep_of[1], 0);
        assert_ne!(rep_of[3], 2);
        assert_eq!(unique, vec![0, 2, 3]);

        let single_d1_req: Request = serde_json::from_value(json!({
          "config":{"exam_rollouts":4},
          "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
          "p_points":300,
          "deck":["ステップの基本","ステップの基本","視線の基本","表現の基本","眠気","楽観的+","情熱ターン+","存在感+"],
          "items":[],"drinks":["センブリソーダ"],
          "midterm_score":25000,"midterm_rank":1,
          "seeds":[1,2,3],
          "choices":[
            {"kind":"delete","index":1,"price":125},
            {"kind":"upgrade","index":0,"price":100},
            {"kind":"upgrade","index":1,"price":100}
          ]
        }))
        .unwrap();
        let single_d1 = evaluate(&env, single_d1_req).unwrap();
        let single_d1_row = single_d1.ranked.iter().find(|e| e.index == 0).unwrap();

        let out = evaluate(&env, req).unwrap();
        let d0 = out.ranked.iter().find(|e| e.index == 0).unwrap();
        let d1 = out.ranked.iter().find(|e| e.index == 1).unwrap();
        assert_eq!(d0.grades, d1.grades);
        assert_eq!(d0.passes, d1.passes);
        assert_eq!(single_d1_row.grades, d0.grades);
        assert_eq!(single_d1_row.passes, d0.passes);
    }

    #[test]
    fn effort_defaults_to_lossless_and_deserializes_all_variants() {
        let base = w8();
        assert_eq!(base.effort, Effort::Lossless);
        for (raw, expected) in [
            ("lossless", Effort::Lossless),
            ("high", Effort::High),
            ("balanced", Effort::Balanced),
            ("semifast", Effort::SemiFast),
            ("fast", Effort::Fast),
            ("turbofast", Effort::TurboFast),
        ] {
            let parsed: Effort = serde_json::from_value(json!(raw)).unwrap();
            assert_eq!(parsed, expected);
            assert_eq!(serde_json::to_value(parsed).unwrap(), json!(raw));
        }
        assert!(serde_json::from_value::<Effort>(json!("turbo_fast")).is_err());
    }

    #[test]
    fn stage1_selection_keeps_baseline_and_respects_cap_and_se_margin() {
        let unique: Vec<usize> = (0..10).collect();
        // Choice 0 (baseline) is ranked last; choices 1..=9 are ranked descending.
        let mut s1_grades: Vec<Vec<i32>> = vec![Vec::new(); 10];
        s1_grades[0] = vec![15000; 8]; // baseline (worst, must still survive!)
        s1_grades[1] = vec![22000, 22100, 21900, 22050, 21950, 22020, 21980, 22000]; // leader
        s1_grades[2] = vec![21800, 21900, 21700, 21850, 21750, 21820, 21780, 21800];
        s1_grades[3] = vec![21600, 21700, 21500, 21650, 21550, 21620, 21580, 21600];
        s1_grades[4] = vec![21400, 21500, 21300, 21450, 21350, 21420, 21380, 21400];
        // Choice 5 has lower mean (21300 < 21400) but high variance -> within 1.5 SE of leader!
        s1_grades[5] = vec![23300, 19300, 23300, 19300, 23300, 19300, 23300, 19300];
        // Choices 6..=9 are clearly worse
        for i in 6..10 {
            s1_grades[i] = vec![18000 - (i as i32) * 200; 8];
        }

        let spec = Stage1Spec {
            min_unique_choices: 6,
            max_seeds: 8,
            exam_rollouts: 0,
            lesson_rollouts: 0,
            inner_deals: 4,
            inner_policy: InnerPolicy::Screen,
            disable_future_rerolls: false,
            keep_top: 4,
            se_margin: 1.5,
            max_survivors: 6,
            coarse: None,
        };
        let surv = select_stage1_survivors(&unique, 0, &s1_grades, spec);
        assert!(surv.contains(&0), "baseline 0 must always survive Stage 1");
        assert!(surv.contains(&1) && surv.contains(&2) && surv.contains(&3) && surv.contains(&4));
        assert!(surv.contains(&5), "noisy choice within 1.5 SE must survive");
        assert!(surv.len() <= spec.max_survivors);
        // Tight cap of 4 must still reserve baseline 0.
        let tight = Stage1Spec { max_survivors: 4, ..spec };
        let surv_tight = select_stage1_survivors(&unique, 0, &s1_grades, tight);
        assert_eq!(surv_tight.len(), 4);
        assert!(surv_tight.contains(&0));
        assert!(surv_tight.contains(&1));
    }

    #[test]
    fn leader_early_stop_requires_margin_over_every_contender_including_baseline() {
        let active = vec![0, 1, 2];
        // Close top-2 (choice 1 vs choice 2): must NOT stop early.
        let close = vec![
            vec![18000; 16],
            vec![21000, 20800, 21200, 20900, 21100, 20850, 21150, 20950,
                 21000, 20800, 21200, 20900, 21100, 20850, 21150, 20950],
            vec![20950, 20850, 21150, 20950, 21050, 20900, 21100, 20900,
                 20950, 20850, 21150, 20950, 21050, 20900, 21100, 20900],
        ];
        assert!(!leader_early_stop(&active, &close, 16, 16, 2.58));

        // Clear leader (choice 1 beats both choice 0 and choice 2 by >1000 with tiny variance).
        let clear = vec![
            vec![18000, 18050, 17950, 18020, 17980, 18010, 17990, 18030,
                 17970, 18040, 17960, 18015, 17985, 18025, 17975, 18000],
            vec![21500, 21540, 21460, 21510, 21490, 21520, 21480, 21530,
                 21470, 21535, 21465, 21515, 21485, 21525, 21475, 21500],
            vec![19800, 19840, 19760, 19810, 19790, 19820, 19780, 19830,
                 19770, 19835, 19765, 19815, 19785, 19825, 19775, 19800],
        ];
        assert!(!leader_early_stop(&active, &clear, 12, 16, 2.58), "must wait for min_seeds");
        assert!(leader_early_stop(&active, &clear, 16, 16, 2.58), "must stop early when clear");
    }

    #[test]
    fn zero_rollout_greedy_battle_plays_cleanly() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let req: Request = serde_json::from_value(json!({
          "config":{"exam_rollouts":0,"lesson_rollouts":0,"deals":2},
          "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
          "p_points":300,
          "deck":["ステップの基本","視線の基本","眠気","楽観的+","情熱ターン+","存在感+"],
          "items":[],"drinks":["センブリソーダ"],
          "midterm_score":25000,"midterm_rank":1,
          "seeds":[1,2,3],
          "workers":2,
          "choices":[{"kind":"save"},{"kind":"event","stats":[300,300,300]}]
        }))
        .unwrap();
        let rep1 = evaluate(&env, req).unwrap();
        assert_eq!(rep1.exam_rollouts_used, 0);
        assert_eq!(rep1.ranked.len(), 2);
        assert!(rep1.ranked.iter().all(|e| e.grades.len() == 3 && e.grades.iter().all(|&g| g > 0)));
        assert_eq!(rep1.best_index, 1, "massive stat boost should win in greedy battle too");
    }

    #[test]
    fn effort_tiers_screen_race_and_early_stop_end_to_end() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let make_req = |effort: &str| -> Request {
            serde_json::from_value(json!({
              "config":{"exam_rollouts":4,"deals":2},
              "week":17,"stats":[1000,1500,1500],"max_stamina":36,"stamina":17,
              "p_points":300,
              "deck":["ステップの基本","視線の基本","眠気","楽観的+","情熱ターン+","存在感+"],
              "items":[],"drinks":["センブリソーダ"],
              "midterm_score":25000,"midterm_rank":1,
              "seeds":[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20],
              "workers":4,
              "effort": effort,
              "choices":[
                {"kind":"save"},
                {"kind":"event","stats":[600,600,600]},
                {"kind":"event","stats":[200,200,200]},
                {"kind":"event","stats":[150,150,150]},
                {"kind":"event","stats":[100,100,100]},
                {"kind":"event","stats":[50,50,50]},
                {"kind":"event","stats":[25,25,25]},
                {"kind":"event","stats":[0,0,0],"hp":-16}
              ]
            }))
            .unwrap()
        };

        let lossless = evaluate(&env, make_req("lossless")).unwrap();
        let balanced = evaluate(&env, make_req("balanced")).unwrap();
        let semifast = evaluate(&env, make_req("semifast")).unwrap();
        let fast = evaluate(&env, make_req("fast")).unwrap();
        let turbofast = evaluate(&env, make_req("turbofast")).unwrap();

        assert_eq!(lossless.effort, Effort::Lossless);
        assert_eq!(lossless.stage1_survivors, None);
        assert_eq!(lossless.exam_rollouts_used, 4);
        assert_eq!(lossless.best_index, 1);

        assert_eq!(turbofast.exam_rollouts_used, 0);

        for (rep, expected_effort) in [
            (&balanced, Effort::Balanced),
            (&semifast, Effort::SemiFast),
            (&fast, Effort::Fast),
            (&turbofast, Effort::TurboFast),
        ] {
            assert_eq!(rep.effort, expected_effort);
            assert!(rep.stage1_survivors.is_some(), "8 unique choices should trigger Stage 1");
            assert_eq!(rep.best_index, 1, "clear winner should still win in {expected_effort:?}");
            assert_eq!(rep.ranked.len(), 8);
            assert!(
                rep.ranked.iter().all(|e| e.grades.len() >= 2
                    && e.mean_grade.is_finite()
                    && e.delta_vs_base.is_finite()
                    && e.paired_se_vs_base.is_finite()
                    && e.paired_se_vs_base >= 0.0),
                "all rows in {expected_effort:?} must have >=2 grades and finite paired stats"
            );
            // Baseline 0 and winner 1 must never be marked eliminated.
            let base_row = rep.ranked.iter().find(|e| e.index == 0).unwrap();
            let win_row = rep.ranked.iter().find(|e| e.index == 1).unwrap();
            assert!(!base_row.eliminated);
            assert!(!win_row.eliminated);
            // Early-stopping should finish before all 20 seeds on a runaway +1800 stat winner.
            assert!(
                win_row.seeds_evaluated < 20,
                "expected leader early-stop on runaway winner in {expected_effort:?}, got {} seeds",
                win_row.seeds_evaluated
            );
            // Non-eliminated rows must appear before eliminated rows and be sorted by mean_grade desc.
            let non_elim: Vec<_> = rep.ranked.iter().filter(|e| !e.eliminated).collect();
            assert!(non_elim.windows(2).all(|w| w[0].mean_grade >= w[1].mean_grade));
            assert_eq!(rep.ranked[0].index, rep.best_index);
        }
    }

    #[test]
    fn mid_campaign_tier_plan_scales_stage1_while_preserving_w17_and_lossless() {
        let make = |week: u32, effort: &str| -> Request {
            serde_json::from_value(json!({
                "config": {"deals": 32, "exam_rollouts": 128},
                "week": week,
                "stats": [630, 832, 973],
                "max_stamina": 45,
                "stamina": 40,
                "p_points": 200,
                "deck": ["ステップの基本", "視線の基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"],
                "items": [],
                "drinks": [],
                "midterm_score": 14442,
                "midterm_rank": 3,
                "seeds": (5000..5032).collect::<Vec<u64>>(),
                "effort": effort,
                "choices": [{"kind": "save"}]
            }))
            .unwrap()
        };

        let w13_bal = tier_plan(&make(13, "balanced"), 18);
        let s1_w13 = w13_bal.stage1.expect("Balanced has Stage 1");
        assert_eq!(s1_w13.max_seeds, 8);
        assert_eq!(s1_w13.inner_deals, 1);
        assert_eq!(s1_w13.inner_policy, InnerPolicy::Screen);
        assert!(s1_w13.disable_future_rerolls);
        assert_eq!(s1_w13.exam_rollouts, 0);
        assert_eq!(s1_w13.lesson_rollouts, 0);
        assert_eq!(s1_w13.keep_top, 5);
        assert_eq!(s1_w13.max_survivors, 7);
        let c_w13 = s1_w13.coarse.expect("Balanced has S1a coarse pass");
        assert_eq!(c_w13.min_unique_choices, 14);
        assert_eq!(c_w13.max_seeds, 4);
        assert_eq!(c_w13.keep_top, 10);
        assert_eq!(c_w13.max_survivors, 14);
        assert_eq!(w13_bal.stage2_deals, 3);
        assert_eq!(w13_bal.stage2_exam_rollouts, Some(24));
        assert_eq!(w13_bal.stage2_lesson_rollouts, Some(16));
        assert_eq!(w13_bal.stage2_inner_policy, InnerPolicy::FastInner);
        let r_bal = w13_bal.race.expect("Balanced races Stage 2");
        assert_eq!(r_bal.batch, 4);
        assert_eq!(r_bal.min_seeds, 6);
        assert_eq!(r_bal.early_stop_min_seeds, Some(12));

        let w17_bal = tier_plan(&make(17, "balanced"), 18);
        let s1_w17 = w17_bal.stage1.expect("W17 Balanced has Stage 1");
        assert_eq!(s1_w17.max_seeds, 12);
        assert_eq!(s1_w17.inner_deals, 2);
        assert_eq!(s1_w17.inner_policy, InnerPolicy::Screen);
        assert!(!s1_w17.disable_future_rerolls);
        let c_w17 = s1_w17.coarse.expect("W17 Balanced has S1a coarse pass");
        assert_eq!(c_w17.max_seeds, 6);

        let w13_semi = tier_plan(&make(13, "semifast"), 18);
        let s1_w13_semi = w13_semi.stage1.expect("SemiFast has Stage 1");
        assert_eq!(s1_w13_semi.min_unique_choices, 6);
        assert_eq!(s1_w13_semi.max_seeds, 8);
        assert_eq!(s1_w13_semi.inner_deals, 1);
        assert_eq!(s1_w13_semi.inner_policy, InnerPolicy::Screen);
        assert!(s1_w13_semi.disable_future_rerolls);
        assert_eq!(s1_w13_semi.exam_rollouts, 0);
        assert_eq!(s1_w13_semi.lesson_rollouts, 0);
        assert_eq!(s1_w13_semi.keep_top, 4);
        assert_eq!(s1_w13_semi.se_margin, 1.0);
        assert_eq!(s1_w13_semi.max_survivors, 6);
        let c_w13_semi = s1_w13_semi.coarse.expect("SemiFast has S1a coarse pass");
        assert_eq!(c_w13_semi.min_unique_choices, 14);
        assert_eq!(c_w13_semi.max_seeds, 4);
        assert_eq!(c_w13_semi.keep_top, 9);
        assert_eq!(c_w13_semi.se_margin, 1.0);
        assert_eq!(c_w13_semi.max_survivors, 12);
        assert_eq!(w13_semi.stage2_deals, 2);
        assert_eq!(w13_semi.stage2_exam_rollouts, Some(16));
        assert_eq!(w13_semi.stage2_lesson_rollouts, Some(8));
        assert_eq!(w13_semi.stage2_inner_policy, InnerPolicy::FastInner);
        let r_semi = w13_semi.race.expect("SemiFast races Stage 2");
        assert_eq!(r_semi.batch, 4);
        assert_eq!(r_semi.min_seeds, 6);
        assert_eq!(r_semi.elim_z, 1.85);
        assert_eq!(r_semi.early_stop_min_seeds, Some(12));
        assert_eq!(r_semi.early_stop_z, 2.15);

        let w17_semi = tier_plan(&make(17, "semifast"), 18);
        let s1_w17_semi = w17_semi.stage1.expect("W17 SemiFast has Stage 1");
        assert_eq!(s1_w17_semi.max_seeds, 10);
        assert_eq!(s1_w17_semi.inner_deals, 2);
        assert_eq!(s1_w17_semi.inner_policy, InnerPolicy::Screen);
        assert!(!s1_w17_semi.disable_future_rerolls);
        let c_w17_semi = s1_w17_semi.coarse.expect("W17 SemiFast has S1a coarse pass");
        assert_eq!(c_w17_semi.max_seeds, 5);
        assert_eq!(w17_semi.stage2_deals, 8);

        let w13_fast = tier_plan(&make(13, "fast"), 18);
        let s1_fast = w13_fast.stage1.expect("Fast has Stage 1");
        assert_eq!(s1_fast.max_seeds, 8);
        assert_eq!(s1_fast.inner_deals, 1);
        assert!(s1_fast.inner_deals <= w13_fast.stage2_deals);
        assert_eq!(s1_fast.inner_policy, InnerPolicy::Screen);
        assert_eq!(s1_fast.keep_top, 4);
        assert_eq!(s1_fast.max_survivors, 5);
        let c_fast = s1_fast.coarse.expect("Fast has S1a coarse pass");
        assert_eq!(c_fast.min_unique_choices, 14);
        assert_eq!(c_fast.max_seeds, 4);
        assert_eq!(c_fast.keep_top, 8);
        assert_eq!(c_fast.max_survivors, 10);
        assert_eq!(w13_fast.stage2_deals, 2);
        assert_eq!(w13_fast.stage2_exam_rollouts, Some(12));
        assert_eq!(w13_fast.stage2_lesson_rollouts, Some(8));
        assert_eq!(w13_fast.stage2_inner_policy, InnerPolicy::FastInner);
        let r_fast = w13_fast.race.expect("Fast races Stage 2");
        assert_eq!(r_fast.batch, 4);
        assert_eq!(r_fast.min_seeds, 6);
        assert_eq!(r_fast.early_stop_min_seeds, Some(10));

        let w17_fast = tier_plan(&make(17, "fast"), 18);
        let s1_w17_fast = w17_fast.stage1.expect("W17 Fast has Stage 1");
        assert_eq!(s1_w17_fast.max_seeds, 8);
        assert_eq!(s1_w17_fast.inner_deals, 1);
        assert!(s1_w17_fast.inner_deals <= w17_fast.stage2_deals);

        for week in [13u32, 17u32] {
            let tf = tier_plan(&make(week, "turbofast"), 18);
            let s1_tf = tf.stage1.expect("TurboFast has Stage 1");
            assert_eq!(s1_tf.min_unique_choices, 4);
            assert_eq!(s1_tf.max_seeds, 4);
            assert_eq!(s1_tf.exam_rollouts, 0);
            assert_eq!(s1_tf.lesson_rollouts, 0);
            assert_eq!(s1_tf.inner_deals, 1);
            assert_eq!(s1_tf.inner_policy, InnerPolicy::Screen);
            assert!(s1_tf.disable_future_rerolls);
            assert_eq!(s1_tf.keep_top, 2);
            assert_eq!(s1_tf.se_margin, 0.0);
            assert_eq!(s1_tf.max_survivors, 3);
            let c_tf = s1_tf.coarse.expect("TurboFast has S1a coarse pass");
            assert_eq!(c_tf.min_unique_choices, 12);
            assert_eq!(c_tf.max_seeds, 2);
            assert_eq!(c_tf.keep_top, 5);
            assert_eq!(c_tf.se_margin, 0.0);
            assert_eq!(c_tf.max_survivors, 6);
            assert_eq!(tf.stage2_exam_rollouts, Some(0));
            assert_eq!(tf.stage2_lesson_rollouts, Some(0));
            assert_eq!(tf.stage2_deals, 1);
            assert_eq!(tf.stage2_inner_policy, InnerPolicy::Screen);
            let r_tf = tf.race.expect("TurboFast races Stage 2");
            assert_eq!(r_tf.batch, 4);
            assert_eq!(r_tf.min_seeds, 4);
            assert_eq!(r_tf.elim_z, 1.28);
            assert_eq!(r_tf.early_stop_min_seeds, Some(6));
            assert_eq!(r_tf.early_stop_z, 1.5);
        }

        let w13_high = tier_plan(&make(13, "high"), 18);
        let s1_high = w13_high.stage1.expect("High has Stage 1");
        assert_eq!(s1_high.inner_policy, InnerPolicy::Full);
        assert!(s1_high.coarse.is_none());
        assert_eq!(w13_high.stage2_deals, 32);
        assert_eq!(w13_high.stage2_exam_rollouts, Some(128));
        assert_eq!(w13_high.stage2_inner_policy, InnerPolicy::Full);

        let w13_loss = tier_plan(&make(13, "lossless"), 18);
        assert!(w13_loss.stage1.is_none());
        assert_eq!(w13_loss.stage2_deals, 32);
        assert_eq!(w13_loss.stage2_exam_rollouts, Some(128));
        assert_eq!(w13_loss.stage2_inner_policy, InnerPolicy::Full);
    }

    #[test]
    fn turbofast_small_menu_threshold_and_stage2_racing() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let make = |choices: serde_json::Value| -> Request {
            serde_json::from_value(json!({
                "config": {"exam_rollouts": 16, "lesson_rollouts": 8, "deals": 4},
                "week": 17,
                "stats": [1000, 1500, 1500],
                "max_stamina": 36,
                "stamina": 17,
                "p_points": 300,
                "deck": ["ステップの基本", "視線の基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"],
                "items": [],
                "drinks": ["センブリソーダ"],
                "midterm_score": 25000,
                "midterm_rank": 1,
                "seeds": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
                "workers": 4,
                "effort": "turbofast",
                "choices": choices
            }))
            .unwrap()
        };

        // 4 unique choices (<= min_unique_choices: 4): skips Stage 1, races in Stage 2 (min_seeds=4).
        let rep4 = evaluate(
            &env,
            make(json!([
                {"kind": "save"},
                {"kind": "event", "stats": [600, 600, 600]},
                {"kind": "event", "stats": [150, 150, 150]},
                {"kind": "event", "stats": [0, 0, 0], "hp": -16}
            ])),
        )
        .unwrap();
        assert_eq!(rep4.effort, Effort::TurboFast);
        assert_eq!(rep4.exam_rollouts_used, 0);
        assert_eq!(rep4.stage1_survivors, None);
        assert_eq!(rep4.best_index, 1);
        assert!(rep4.ranked.iter().all(|e| e.grades.len() >= 4
            && e.mean_grade.is_finite()
            && e.delta_vs_base.is_finite()
            && e.paired_se_vs_base.is_finite()));

        // 5 unique choices (> min_unique_choices: 4, <= coarse 12): single-pass Stage 1 (4 seeds -> <=3 survivors).
        let rep5 = evaluate(
            &env,
            make(json!([
                {"kind": "save"},
                {"kind": "event", "stats": [600, 600, 600]},
                {"kind": "event", "stats": [200, 200, 200]},
                {"kind": "event", "stats": [100, 100, 100]},
                {"kind": "event", "stats": [0, 0, 0], "hp": -16}
            ])),
        )
        .unwrap();
        assert_eq!(rep5.effort, Effort::TurboFast);
        assert_eq!(rep5.exam_rollouts_used, 0);
        let surv = rep5.stage1_survivors.expect("5 unique choices must trigger TurboFast Stage 1");
        assert!((2..=3).contains(&surv), "expected 2..=3 Stage-1 survivors, got {surv}");
        assert_eq!(rep5.best_index, 1);
        let s1_elim: Vec<_> = rep5.ranked.iter().filter(|e| e.eliminated).collect();
        assert_eq!(s1_elim.len(), 5 - surv);
        assert!(s1_elim.iter().all(|e| e.seeds_evaluated == 4));
        assert!(rep5.ranked.iter().all(|e| e.grades.len() >= 2
            && e.mean_grade.is_finite()
            && e.delta_vs_base.is_finite()
            && e.paired_se_vs_base.is_finite()
            && e.paired_se_vs_base >= 0.0));
    }

    #[test]
    fn normal_expected_regret_properties_and_edge_cases() {
        // Exact analytical value at gap = 0: se * phi(0) = se / sqrt(2 * pi).
        let at_zero = normal_expected_regret(0.0, 100.0);
        let expected_zero = 100.0 / (2.0 * std::f64::consts::PI).sqrt();
        assert!(
            (at_zero - expected_zero).abs() < 1e-6,
            "at gap=0 expected {expected_zero}, got {at_zero}"
        );

        // Monotonically decreasing in gap for fixed se > 0.
        let r0 = normal_expected_regret(0.0, 200.0);
        let r1 = normal_expected_regret(100.0, 200.0);
        let r2 = normal_expected_regret(250.0, 200.0);
        let r3 = normal_expected_regret(600.0, 200.0);
        assert!(r0 > r1 && r1 > r2 && r2 > r3 && r3 >= 0.0);

        // Monotonically increasing in se for fixed gap >= 0.
        let s1 = normal_expected_regret(150.0, 100.0);
        let s2 = normal_expected_regret(150.0, 200.0);
        let s3 = normal_expected_regret(150.0, 400.0);
        assert!(s1 < s2 && s2 < s3);

        // se == 0 edge cases: clear winner -> 0.0; tie -> 0.0; negative gap -> -gap.
        assert_eq!(normal_expected_regret(500.0, 0.0), 0.0);
        assert_eq!(normal_expected_regret(0.0, 0.0), 0.0);
        assert_eq!(normal_expected_regret(-120.0, 0.0), 120.0);
        assert_eq!(normal_expected_regret(100.0, -5.0), 0.0);

        // Non-finite inputs fail safe (infinite regret -> do not prune).
        assert!(normal_expected_regret(f64::NAN, 100.0).is_infinite());
        assert!(normal_expected_regret(100.0, f64::INFINITY).is_infinite());
    }

    #[test]
    fn adaptive_close_contenders_selects_only_unseparated_contenders() {
        // Case 1: Leader (rep 1) beats rep 0 (base) and rep 2 by >> z paired SE -> empty.
        let clear = vec![
            vec![14000, 14100, 13900, 14050],
            vec![15000, 15100, 14900, 15050], // +1000 every seed (SE = 0)
            vec![13500, 13600, 13400, 13550],
        ];
        assert!(adaptive_close_contenders(&[0, 1, 2], &clear, 4, 1.28, 50.0).is_empty());

        // Case 2: Rep 1 leads rep 2 by noisy small margin (< z SE, EVPI > 50), while
        // base_rep (0) and non-base rep 3 are both far behind (> z SE).
        // Clearly-losing base_rep (0) and rep 3 are both pruned; only [1, 2] refine.
        let close_top2_with_base_and_dominated = vec![
            vec![12000, 12100, 11900, 12050], // rep 0 (base): -2500 behind leader every seed
            vec![14800, 14200, 14900, 14100], // rep 1 (leader): mean 14500
            vec![14300, 14600, 14400, 14500], // rep 2 (close): mean 14450, diffs [+500,-400,+500,-400], SE ~259.8 -> EVPI ~80.5 > 50
            vec![11800, 11900, 11700, 11850], // rep 3 (dominated non-base): -2700 behind leader
        ];
        assert_eq!(
            adaptive_close_contenders(&[0, 1, 2, 3], &close_top2_with_base_and_dominated, 4, 1.28, 50.0),
            vec![1, 2]
        );

        // Case 3: Small noisy gap with low SE -> EVPI <= 50 stops even though z < 1.28!
        let low_evpi_pair = vec![
            vec![14600, 14400, 14700, 14300], // mean 14500
            vec![14400, 14500, 14500, 14400], // mean 14450, diffs [+200,-100,+200,-100], SE ~86.6 -> z=0.58 < 1.28, EVPI ~15.4 <= 50
        ];
        assert!(
            adaptive_close_contenders(&[0, 1], &low_evpi_pair, 4, 1.28, 50.0).is_empty(),
            "EVPI <= 50 Eval must stop early even when z < 1.28"
        );
        // With EVPI disabled (0.0), z=0.58 < 1.28 keeps refining.
        assert_eq!(
            adaptive_close_contenders(&[0, 1], &low_evpi_pair, 4, 1.28, 0.0),
            vec![0, 1]
        );

        // Case 4: Exact tie (gap=0, SE=0) -> EVPI=0 stops when evpi_eval > 0; keeps both when evpi_eval == 0.
        let tied = vec![vec![14500, 14600, 14400, 14550], vec![14500, 14600, 14400, 14550]];
        assert!(adaptive_close_contenders(&[0, 1], &tied, 4, 1.28, 50.0).is_empty());
        assert_eq!(adaptive_close_contenders(&[0, 1], &tied, 4, 2.0, 0.0), vec![0, 1]);

        // Guard cases: < 2 contenders, < 2 evaluated seeds, non-positive z, NaN evpi.
        assert!(adaptive_close_contenders(&[0], &close_top2_with_base_and_dominated, 4, 1.28, 50.0).is_empty());
        assert!(adaptive_close_contenders(&[1, 2], &close_top2_with_base_and_dominated, 1, 1.28, 50.0).is_empty());
        assert!(adaptive_close_contenders(&[1, 2], &close_top2_with_base_and_dominated, 4, 0.0, 50.0).is_empty());
        assert!(adaptive_close_contenders(&[1, 2], &close_top2_with_base_and_dominated, 4, 1.28, f64::NAN).is_empty());
    }

    #[test]
    fn adaptive_close_contenders_prunes_clearly_losing_base_rep_at_16_seeds() {
        // At 16 seeds, leader (rep 1) beats base_rep (rep 0, `save`) by > 1.28 SE,
        // while a 3rd contender (rep 2) has high paired variance (EVPI > 50 Eval, z < 1.28)
        // and a 4th contender (rep 3) is far behind.
        // Only [1, 2] refine; clearly-losing base_rep (0) and rep 3 are pruned.
        let base_save: Vec<i32> = (0..16).map(|i| 15500 + (i % 4) * 50).collect();
        let leader: Vec<i32> = (0..16)
            .map(|i| 16600 + (i % 4) * 50 + if i % 2 == 0 { 400 } else { -360 })
            .collect();
        let close_contender: Vec<i32> = (0..16)
            .map(|i| 16590 + (i % 4) * 50 + if i % 2 == 0 { -360 } else { 400 })
            .collect();
        let dominated_other: Vec<i32> = (0..16).map(|i| 15200 + (i % 4) * 50).collect();

        let to_f64 = |v: &[i32]| v.iter().map(|&g| f64::from(g)).collect::<Vec<_>>();
        let (_, diff_base, _, se_base) = crate::pick::paired_stats(&to_f64(&leader), &to_f64(&base_save));
        assert!(diff_base > 1.28 * se_base, "leader must beat base_save by > 1.28 SE");
        let (_, diff_close, _, se_close) = crate::pick::paired_stats(&to_f64(&leader), &to_f64(&close_contender));
        assert!(
            normal_expected_regret(diff_close, se_close) > 50.0,
            "close_contender must have EVPI > 50 Eval"
        );

        let grades = vec![base_save, leader, close_contender, dominated_other];
        let batch = adaptive_close_contenders(&[0, 1, 2, 3], &grades, 16, 1.28, 50.0);
        assert_eq!(
            batch,
            vec![1, 2],
            "adaptive batch must prune clearly-losing base_rep (0) and rep 3, refining only [1, 2]"
        );
    }

    #[test]
    fn adaptive_refinement_triggers_on_close_week_schedule_and_skips_clear_winner() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };

        // 1. Clear winner (> 2 SE lead on initial 4 seeds): adaptive refinement MUST NOT run.
        let clear_req: Request = serde_json::from_value(json!({
            "config": {"exam_rollouts": 0, "lesson_rollouts": 0, "deals": 2},
            "week": 17,
            "stats": [1000, 1500, 1500],
            "max_stamina": 36,
            "stamina": 17,
            "p_points": 300,
            "deck": ["ステップの基本", "視線の基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"],
            "items": [],
            "drinks": ["センブリソーダ"],
            "midterm_score": 25000,
            "midterm_rank": 1,
            "seeds": [10, 11, 12, 13],
            "workers": 2,
            "adaptive_max_seeds": 12,
            "adaptive_z": 2.0,
            "choices": [
                {"kind": "save"},
                {"kind": "event", "stats": [600, 600, 600]}
            ]
        }))
        .unwrap();
        let clear_rep = evaluate(&env, clear_req).unwrap();
        assert_eq!(clear_rep.best_index, 1);
        assert_eq!(
            clear_rep.adaptive_rounds, 0,
            "clear winner must not waste extra adaptive deals"
        );
        assert!(clear_rep.extra_seeds.is_empty());
        assert!(clear_rep.ranked.iter().all(|e| e.seeds_evaluated == 4));

        // 2. Close week_schedule lesson contenders (with baseline choice 0):
        // adaptive refinement must trigger on the close top-2, retain baseline choice 0
        // on all paired continuation seeds, extend with contiguous seeds, and compute
        // full paired mean_grade and delta_vs_base across all evaluated seeds.
        let close_req: Request = serde_json::from_value(json!({
            "config": {"exam_rollouts": 0, "lesson_rollouts": 0, "deals": 2},
            "week": 12,
            "stats": [900, 900, 1400],
            "max_stamina": 45,
            "stamina": 35,
            "p_points": 200,
            "deck": ["ステップの基本", "視線の基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"],
            "items": [],
            "drinks": ["センブリソーダ"],
            "midterm_score": 18000,
            "midterm_rank": 1,
            "seeds": [100, 101, 102, 103],
            "workers": 2,
            "adaptive_max_seeds": 12,
            "adaptive_z": 2.0,
            "adaptive_evpi_eval": 0.0,
            "choices": [
                {"kind": "activity", "name": "rest"},
                {"kind": "lesson", "stat": "da", "sp": true},
                {"kind": "lesson", "stat": "vi", "sp": true}
            ]
        }))
        .unwrap();
        let close_rep = evaluate(&env, close_req).unwrap();
        assert!(
            close_rep.adaptive_rounds >= 1,
            "expected adaptive refinement on close W12 SP lesson pair"
        );
        assert!(!close_rep.extra_seeds.is_empty());
        assert_eq!(close_rep.extra_seeds[0], 104);
        assert!(close_rep
            .extra_seeds
            .windows(2)
            .all(|w| w[1] == w[0] + 1));
        let top_row = &close_rep.ranked[0];
        let base_row = close_rep
            .ranked
            .iter()
            .find(|e| e.index == 0)
            .expect("baseline choice 0 present");
        assert!(
            top_row.seeds_evaluated > 4 && top_row.seeds_evaluated <= 12,
            "expected refined winner seeds in 5..=12, got {}",
            top_row.seeds_evaluated
        );
        let expected_mean =
            top_row.grades.iter().map(|&g| f64::from(g)).sum::<f64>() / top_row.grades.len() as f64;
        assert!(
            (top_row.mean_grade - expected_mean).abs() < 1e-6,
            "refined mean_grade {} must match full grades mean {}",
            top_row.mean_grade,
            expected_mean
        );
        let pair_len = top_row.grades.len().min(base_row.grades.len());
        let expected_delta = top_row.grades[..pair_len]
            .iter()
            .zip(&base_row.grades[..pair_len])
            .map(|(&a, &b)| f64::from(a - b))
            .sum::<f64>()
            / pair_len as f64;
        assert!(
            (top_row.delta_vs_base - expected_delta).abs() < 1e-6,
            "refined delta_vs_base {} must match paired mean diff {} over {} shared seeds",
            top_row.delta_vs_base,
            expected_delta,
            pair_len
        );
    }

    #[test]
    fn small_choice_sets_skip_stage1_greedy_and_midrace_elimination() {
        // Unit check: even if a Stage1Spec has min_unique_choices < 4, exam_rollouts == 0
        // MUST skip Stage-1 screening whenever unique_choices <= 4.
        let greedy_s1 = Stage1Spec {
            min_unique_choices: 2,
            max_seeds: 6,
            exam_rollouts: 0,
            lesson_rollouts: 0,
            inner_deals: 1,
            inner_policy: InnerPolicy::Screen,
            disable_future_rerolls: true,
            keep_top: 2,
            se_margin: 0.0,
            max_survivors: 2,
            coarse: None,
        };
        for n in 1..=4 {
            assert!(
                !stage1_should_run(greedy_s1, n),
                "exam_rollouts=0 Stage 1 must skip n_candidates={n} <= 4"
            );
        }
        assert!(stage1_should_run(greedy_s1, 5));

        // End-to-end check: a 4-choice SemiFast evaluation skips Stage-1 screening AND
        // never eliminates any candidate via Stage-2 mid-race `elim_z=1.85` at 6 seeds.
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let req: Request = serde_json::from_value(json!({
            "config": {"exam_rollouts": 16, "lesson_rollouts": 8, "deals": 4},
            "week": 17,
            "stats": [1000, 1500, 1500],
            "max_stamina": 36,
            "stamina": 17,
            "p_points": 300,
            "deck": ["ステップの基本", "視線の基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"],
            "items": [],
            "drinks": ["センブリソーダ"],
            "midterm_score": 25000,
            "midterm_rank": 1,
            "seeds": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
            "workers": 4,
            "effort": "semifast",
            "choices": [
                {"kind": "save"},
                {"kind": "event", "stats": [600, 600, 600]},
                {"kind": "event", "stats": [200, 200, 200]},
                {"kind": "event", "stats": [0, 0, 0], "hp": -16}
            ]
        }))
        .unwrap();
        let rep = evaluate(&env, req).unwrap();
        assert_eq!(rep.effort, Effort::SemiFast);
        assert_eq!(rep.stage1_survivors, None);
        assert!(
            rep.ranked.iter().all(|e| !e.eliminated),
            "no candidate in a <=4-choice SemiFast menu should be eliminated mid-race"
        );
        assert!(
            rep.ranked.iter().all(|e| e.seeds_evaluated == 12),
            "all <=4 candidates should receive the same Stage-2 seed count (got {:?})",
            rep.ranked.iter().map(|e| e.seeds_evaluated).collect::<Vec<_>>()
        );
    }

    #[test]
    fn persistent_shared_caches_is_bit_exact_and_populates_tables() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let make_req = || -> Request {
            serde_json::from_value(json!({
                "config": {"exam_rollouts": 16, "lesson_rollouts": 8, "deals": 4},
                "week": 8,
                "stats": [710, 590, 410],
                "max_stamina": 40,
                "stamina": 32,
                "p_points": 150,
                "deck": ["視線の基本", "ステップの基本", "ステージングの基本", "思考の基本", "タイミングの基本", "眠気", "楽観的+"],
                "items": [],
                "drinks": [],
                "seeds": [15, 16, 17, 18],
                "workers": 4,
                "effort": "semifast",
                "choices": [
                    {"kind": "save"},
                    {"kind": "card", "name": "情熱ターン", "price": 50},
                    {"kind": "delete", "index": 0, "price": 100}
                ]
            }))
            .unwrap()
        };

        let shared = Arc::new(SharedCaches::default());
        assert_eq!(shared.pools_len(), 0);
        assert_eq!(shared.rows_len(), 0);

        let cold = evaluate_with_model_and_shared(&env, make_req(), None, Some(Arc::clone(&shared))).unwrap();
        assert!(shared.pools_len() > 0, "cold run must populate compiled pools");
        assert!(shared.rows_len() > 0, "cold run must populate rollout rows");

        let warm = evaluate_with_model_and_shared(&env, make_req(), None, Some(Arc::clone(&shared))).unwrap();
        let fresh = evaluate(&env, make_req()).unwrap();

        for (label, other) in [("warm", &warm), ("fresh", &fresh)] {
            assert_eq!(cold.best_index, other.best_index, "{label}: best_index mismatch");
            assert_eq!(cold.ranked.len(), other.ranked.len(), "{label}: ranked len mismatch");
            for (a, b) in cold.ranked.iter().zip(&other.ranked) {
                assert_eq!(a.index, b.index, "{label}: index mismatch");
                assert_eq!(a.grades, b.grades, "{label}: grades mismatch");
                assert_eq!(a.passes, b.passes, "{label}: passes mismatch");
                assert_eq!(a.mean_grade.to_bits(), b.mean_grade.to_bits(), "{label}: mean_grade mismatch");
                assert_eq!(a.delta_vs_base.to_bits(), b.delta_vs_base.to_bits(), "{label}: delta mismatch");
            }
        }
    }

    #[test]
    fn w17_deterministic_training_single_solve_matches_direct_and_respects_triggers() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let req: Request = serde_json::from_value(json!({
            "config": {"exam_rollouts": 8, "lesson_rollouts": 4, "deals": 4},
            "week": 17,
            "stats": [1450, 920, 1520],
            "stamina": 32,
            "max_stamina": 38,
            "p_points": 260,
            "deck": [
                "ステップの基本", "思考の基本", "視線の基本",
                "エキサイト+", "エキサイト+", "無自覚チャーム+",
                "情熱ターン+", "ハイタッチ+", "眠気"
            ],
            "drinks": ["初星水", "初星水"],
            "items": [],
            "custom_slots": {"3": [1, 0, 1]},
            "midterm_score": 45000,
            "midterm_rank": 1,
            "seeds": [51, 52, 53, 54],
            "workers": 2,
            "effort": "balanced",
            "choices": [
                {"kind": "save"},
                {"kind": "activity", "name": "training"},
                {"kind": "activity", "name": "consult"}
            ]
        }))
        .unwrap();

        let obs = req.observed(&env, None).unwrap();
        let shared = Arc::new(SharedCaches::default());
        let pre1 = pre_solve_w17_training(&env, &req, &obs, &[0, 1, 2], &shared)
            .expect("trigger-free W17 training should pre-solve once");
        let pre2 = pre_solve_w17_training(&env, &req, &obs, &[0, 1, 2], &shared)
            .expect("second pre-solve should also succeed");
        assert_eq!(pre1.p_points, pre2.p_points);
        assert_eq!(pre1.custom_count, pre2.custom_count);
        assert_eq!(pre1.trained.len(), pre2.trained.len());
        for (idx, (picks1, _)) in &pre1.trained {
            assert_eq!(picks1, &pre2.trained[idx].0, "deterministic trained picks");
        }

        // Active CustomizeStart trigger disables single-solve shortcut (fail-closed).
        let mut obs_trig = obs.clone();
        obs_trig.item_triggers.push(
            parse_map_item_text("test_cust_start", "特別指導開始時、ダンス上昇+10").unwrap(),
        );
        obs_trig.item_counts.push(0);
        assert!(pre_solve_w17_training(&env, &req, &obs_trig, &[0, 1, 2], &shared).is_none());

        // End-to-end evaluation with single-solve W17 training is deterministic across runs.
        let r1 = evaluate(&env, serde_json::from_value(json!({
            "config": {"exam_rollouts": 8, "lesson_rollouts": 4, "deals": 4},
            "week": 17,
            "stats": [1450, 920, 1520],
            "stamina": 32,
            "max_stamina": 38,
            "p_points": 260,
            "deck": [
                "ステップの基本", "思考の基本", "視線の基本",
                "エキサイト+", "エキサイト+", "無自覚チャーム+",
                "情熱ターン+", "ハイタッチ+", "眠気"
            ],
            "drinks": ["初星水", "初星水"],
            "items": [],
            "custom_slots": {"3": [1, 0, 1]},
            "midterm_score": 45000,
            "midterm_rank": 1,
            "seeds": [51, 52, 53, 54],
            "workers": 2,
            "effort": "balanced",
            "choices": [
                {"kind": "save"},
                {"kind": "activity", "name": "training"},
                {"kind": "activity", "name": "consult"}
            ]
        })).unwrap()).unwrap();
        let r2 = evaluate(&env, req).unwrap();
        assert_eq!(r1.best_index, r2.best_index);
        for (a, b) in r1.ranked.iter().zip(&r2.ranked) {
            assert_eq!(a.grades, b.grades);
        }
    }

    #[test]
    fn training_choice_annotates_strictly_dominates_base() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        // 1. After InitialAdd [1,0,0], Motivation +5 -> +6 ([1,0,1]) strictly dominates base.
        let req_dom: Request = serde_json::from_value(json!({
            "config": {"idol": "藤田ことね【ガラクタロード】", "exam_rollouts": 4, "lesson_rollouts": 4, "deals": 2},
            "week": 17,
            "stats": [895, 2029, 1806],
            "stamina": 30,
            "max_stamina": 36,
            "p_points": 320,
            "deck": ["距離感の基本+", "意識の基本", "セルフケアの基本", "ゆめみごこち+", "ワクワクが止まらない+"],
            "drinks": [],
            "items": [],
            "custom_slots": {"3": [1, 0], "4": [1, 0, 0]},
            "training_used": [3],
            "midterm_score": 57883,
            "midterm_rank": 1,
            "seeds": [5000, 5001],
            "workers": 1,
            "choices": [
                {"kind": "save"},
                {"kind": "training", "index": 4, "picks": [1, 0, 1], "price": 40}
            ]
        }))
        .unwrap();
        let rep_dom = evaluate(&env, req_dom).unwrap();
        let save_row = rep_dom.ranked.iter().find(|e| e.index == 0).unwrap();
        let dom_row = rep_dom.ranked.iter().find(|e| e.index == 1).unwrap();
        assert!(!save_row.strictly_dominates_base);
        assert!(dom_row.strictly_dominates_base);

        // 2. InitialAdd [1,0,0] from [0,0,0] changes StartInHand flag -> NOT strictly dominating.
        let req_init: Request = serde_json::from_value(json!({
            "config": {"idol": "藤田ことね【ガラクタロード】", "exam_rollouts": 4, "lesson_rollouts": 4, "deals": 2},
            "week": 17,
            "stats": [895, 2029, 1806],
            "stamina": 30,
            "max_stamina": 36,
            "p_points": 390,
            "deck": ["距離感の基本+", "意識の基本", "セルフケアの基本", "ゆめみごこち+", "ワクワクが止まらない+"],
            "drinks": [],
            "items": [],
            "custom_slots": {"3": [1, 0]},
            "training_used": [3],
            "midterm_score": 57883,
            "midterm_rank": 1,
            "seeds": [5000, 5001],
            "workers": 1,
            "choices": [
                {"kind": "save"},
                {"kind": "training", "index": 4, "picks": [1, 0, 0], "price": 70}
            ]
        }))
        .unwrap();
        let rep_init = evaluate(&env, req_init).unwrap();
        let init_row = rep_init.ranked.iter().find(|e| e.index == 1).unwrap();
        assert!(!init_row.strictly_dominates_base);
    }
}
