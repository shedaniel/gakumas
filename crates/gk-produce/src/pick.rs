//! Pure Rust coupled-deal deck/card/upgrade/delete/drink ranking and
//! weekly schedule / event-choice recommendation engine for 定期公演『初』.
//!
//! Calls `gk_exam::rollout_decks`, `gk_exam::build_keyed_state`, and
//! `gk_exam::playout_with_policy` directly with optional `&DistillModel`
//! (zero Python round-trips, multi-threaded across `workers`, 100% portable
//! for desktop PyO3 and Android JNI/UniFFI).

pub mod forecast;
pub mod instances;
pub mod weekly;

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::Arc;

use gk_exam::{
    BattlePolicyMode, BattleUtility, DeckEvalRow, DistillModel, DistillScratch, Objective,
    PlanWeights, RolloutPolicy, ScoreCurve, StageSetup, build_keyed_state, playout_with_policy,
    quantile_sorted, resolve_use_heuristic, rollout_decks_with_weights, weights_for,
    weights_for_with_base,
};
use gk_rules::{Card, CardRule, CardType, Drink, Effect, Resource, TurnType};
use serde::{Deserialize, Serialize};
use thiserror::Error;

use crate::sim::{ChallengeLoadout, ChallengeTriggers};
use crate::master::{
    EventSuggestionRecord, IdolPlanInfo, LEGEND_MIDTERM_WEEK, LEGEND_STAT_CAP, LEGEND_TOTAL_WEEKS,
    ProduceMaster, StatMap,
};

pub const DEFAULT_DEALS: usize = 32;
pub const DEFAULT_SEED0: u64 = 5000;
pub const DEFAULT_MAX_DRINK_SLOTS: usize = 3;

pub const DEFAULT_TOTAL_WEEKS: u32 = 12;
pub const DEFAULT_MIDTERM_WEEK: u32 = 6;
pub const DEFAULT_STAT_CAP: f64 = 1500.0;
pub const DEFAULT_CONSULT_THRESHOLD: i32 = 150;
pub const DEFAULT_STAMINA_FLOOR_RATIO: f64 = 0.30;
pub const DEFAULT_OIKOMI_FLOOR_RATIO: f64 = 0.55;

const TYPES: [&str; 3] = ["vo", "da", "vi"];

/// Errors returned by produce decision & evaluation routines.
#[derive(Debug, Clone, Error)]
pub enum ProduceError {
    #[error("state_cfg must contain a non-empty `deck`")]
    EmptyDeck,
    #[error("unknown card(s): {}", .0.join(", "))]
    UnknownCards(Vec<String>),
    #[error("unknown P-drink(s): {}", .0.join(", "))]
    UnknownDrinks(Vec<String>),
    #[error("upgraded card not in rule DB: `{0}`")]
    UpgradedCardNotFound(String),
    #[error("card `{0}` is not in the current deck")]
    CardNotInDeck(String),
    #[error("options must be non-empty")]
    EmptyOptions,
    #[error("invalid produce config: {0}")]
    InvalidConfig(String),
}

use gk_rules::{round2, round4};

fn dedup_preserve_order(items: &[String]) -> Vec<String> {
    let mut seen = HashSet::with_capacity(items.len());
    let mut out = Vec::with_capacity(items.len());
    for item in items {
        if !item.is_empty() && seen.insert(item.as_str()) {
            out.push(item.clone());
        }
    }
    out
}

// ───────────────────────────── result & config types ─────────────────────────────

/// Rollout parameters for coupled-deal deck/drink ranking.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct RolloutOptions {
    pub deals: usize,
    pub seed0: u64,
    pub workers: usize,
}

impl Default for RolloutOptions {
    fn default() -> Self {
        Self {
            deals: DEFAULT_DEALS,
            seed0: DEFAULT_SEED0,
            workers: 1,
        }
    }
}

/// Ranked outcome for one card pick, upgrade, or deletion option.
/// `candidate == None` denotes skipping / keeping the deck unchanged.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PickEval {
    pub candidate: Option<String>,
    pub mean_score: f64,
    pub delta_vs_base: f64,
    pub win_rate_vs_base: f64,
    pub se: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub produce_forecast: Option<forecast::ProduceForecast>,
}

/// Ranked outcome for one P-drink pick / replacement / skip option.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DrinkPickEval {
    pub candidate: Option<String>,
    pub mean_score: f64,
    pub delta_vs_base: f64,
    pub win_rate_vs_base: f64,
    pub se: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub produce_forecast: Option<forecast::ProduceForecast>,
    pub replace_slot: Option<usize>,
    pub replaced: Option<String>,
    pub resulting_drinks: Vec<String>,
}

/// Portable produce battle/exam evaluation configuration.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ProduceStageSpec {
    #[serde(default)]
    pub deck: Vec<String>,
    #[serde(default)]
    pub stamina: i32,
    #[serde(default)]
    pub max_stamina: Option<i32>,
    #[serde(default)]
    pub extra_draw: i32,
    /// Explicit Vo/Da/Vi exam multipliers (takes precedence over `stats`).
    #[serde(default)]
    pub mults: Option<StatMap>,
    /// Raw produce Vo/Da/Vi stats used when `mults` is omitted.
    #[serde(default)]
    pub stats: Option<StatMap>,
    /// Explicit turn-type sequence. When empty and `type_counts` is `None`, derived from `mults` + `turn_count`.
    #[serde(default)]
    pub turns: Vec<TurnType>,
    /// Optional explicit per-turn multipliers (parallel to `turns`).
    #[serde(default)]
    pub turn_mults: Vec<f64>,
    /// Optional `[hi, mid, lo]` turn-type counts for seeded coupled turn draws.
    #[serde(default)]
    pub type_counts: Option<[usize; 3]>,
    #[serde(default)]
    pub turn_count: Option<usize>,
    #[serde(default)]
    pub events: BTreeMap<usize, Vec<Effect>>,
    #[serde(default)]
    pub items: Vec<Vec<Effect>>,
    /// Challenge passives are derived separately from the static rules, since
    /// an actual acquisition can fire the next "every three cards" trigger.
    #[serde(default)]
    pub challenge: Option<ChallengeLoadout>,
    #[serde(default)]
    pub challenge_triggers: ChallengeTriggers,
    #[serde(default)]
    pub custom: BTreeMap<String, CardRule>,
    #[serde(default)]
    pub custom_instances: BTreeMap<usize, instances::InstanceRule>,
    #[serde(default)]
    pub drinks: Vec<String>,
    #[serde(default)]
    pub is_lesson: bool,
    #[serde(default)]
    pub clear_score: Option<i64>,
    #[serde(default)]
    pub perfect_score: Option<i64>,
    #[serde(default)]
    pub idol: Option<String>,
    #[serde(default)]
    pub plan: Option<String>,
    #[serde(default)]
    pub week: Option<u32>,
    #[serde(default)]
    pub midterm_week: Option<u32>,
    #[serde(default)]
    pub exam_kind: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub forecast: Option<forecast::ForecastInput>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_weights: Option<PlanWeights>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub battle_policy: Option<BattlePolicyMode>,
}

/// Resolved stage parameters returned by `normalize_stage_spec`.
#[derive(Debug, Clone)]
pub struct NormalizedStage {
    pub setup: StageSetup,
    /// Alternate exam setup only when gaining a card changes an exam passive.
    pub after_acquisition: Option<StageSetup>,
    pub deck: Vec<String>,
    pub drinks: Vec<String>,
    pub mults: StatMap,
    pub turns: Vec<TurnType>,
    pub plan: Option<String>,
    pub idol_logic_specialty: Option<LogicSpecialty>,
    pub custom_cards: BTreeMap<String, Card>,
    pub custom_instances: BTreeMap<usize, Card>,
    pub is_lesson: bool,
    pub clear_score: Option<i64>,
    pub perfect_score: Option<i64>,
    pub plan_weights: Option<PlanWeights>,
    pub battle_policy: Option<BattlePolicyMode>,
}

// ───────────────────────────── config normalisation ─────────────────────────────

/// Derive normalised Vo/Da/Vi target weights (mean 1.0) from an `IdolPlanInfo` + `ProduceMaster`.
pub fn idol_stat_weights_from_info(info: &IdolPlanInfo, master: &ProduceMaster) -> Option<StatMap> {
    let aud_opt = if info.audition_difficulty_id.is_empty() {
        None
    } else {
        Some(info.audition_difficulty_id.as_str())
    };
    let idol_opt = if aud_opt.is_none() && !info.id.is_empty() {
        Some(info.id.as_str())
    } else {
        None
    };
    if let Some(ex) = master.exam_spec("final", idol_opt, aud_opt, None) {
        let vo = ex.weights.vo.max(0.0);
        let da = ex.weights.da.max(0.0);
        let vi = ex.weights.vi.max(0.0);
        let tot = vo + da + vi;
        if tot > 0.0 {
            return Some(StatMap::new(
                round4(3.0 * vo / tot),
                round4(3.0 * da / tot),
                round4(3.0 * vi / tot),
            ));
        }
    }
    let gr = info.growth_rate_permil;
    if gr.vo > 0 || gr.da > 0 || gr.vi > 0 {
        let r_vo = 1.0 + (gr.vo.max(0) as f64) / 1000.0;
        let r_da = 1.0 + (gr.da.max(0) as f64) / 1000.0;
        let r_vi = 1.0 + (gr.vi.max(0) as f64) / 1000.0;
        let mean = (r_vo + r_da + r_vi) / 3.0;
        return Some(StatMap::new(
            round4(r_vo / mean),
            round4(r_da / mean),
            round4(r_vi / mean),
        ));
    }
    if info.stat_bias.len() == 3 {
        let scale = [1.25, 1.0, 0.75];
        let mut out = StatMap::uniform(1.0);
        for (i, k) in info.stat_bias.iter().enumerate() {
            out.set(k, scale[i]);
        }
        return Some(out);
    }
    None
}

/// Derive normalised Vo/Da/Vi target weights (mean 1.0) for an idol name/ID from `ProduceMaster`.
pub fn idol_stat_weights(idol: &str, master: &ProduceMaster) -> Option<StatMap> {
    let info = master.idol_plan(idol)?;
    idol_stat_weights_from_info(info, master)
}

/// Fallback Vo/Da/Vi exam multipliers derived from raw produce stats when no score curve is available.
// POLICY[PICK-01] See docs/decision-policy.md.
pub fn fallback_stat_mults(stats: StatMap) -> StatMap {
    let scale = |raw: f64| round4((1.0 + raw.max(0.0) / 300.0).max(1.0));
    StatMap::new(scale(stats.vo), scale(stats.da), scale(stats.vi))
}

/// Build a deterministic balanced turn-type list ending with `[lo, mid, hi]` (as the game does).
pub fn default_turns(mults: StatMap, turn_count: usize) -> Vec<TurnType> {
    const KINDS: [TurnType; 3] = [TurnType::Vo, TurnType::Da, TurnType::Vi];
    let vals = mults.as_array();
    let mut order = [0usize, 1, 2];
    order.sort_by(|&a, &b| vals[b].total_cmp(&vals[a]).then_with(|| a.cmp(&b)));

    let n = turn_count.max(1);
    if n <= 3 {
        let tail = [KINDS[order[2]], KINDS[order[1]], KINDS[order[0]]];
        return tail[3 - n..].to_vec();
    }
    let mut hi = ((n as f64) * 0.42).round_ties_even().max(1.0) as usize;
    let mut mid = ((n as f64) * 0.33).round_ties_even().max(1.0) as usize;
    let lo = n.saturating_sub(hi + mid).max(1);
    while hi + mid + lo > n {
        hi = hi.saturating_sub(1).max(1);
        if hi + mid + lo > n && mid > 1 {
            mid -= 1;
        } else if hi == 1 && mid == 1 {
            break;
        }
    }
    while hi + mid + lo < n {
        hi += 1;
    }
    let mut body = Vec::with_capacity(n);
    let mut rem = [hi - 1, mid - 1, lo - 1];
    while rem[0] + rem[1] + rem[2] > 0 {
        for idx in 0..3 {
            if rem[idx] > 0 {
                body.push(KINDS[order[idx]]);
                rem[idx] -= 1;
            }
        }
    }
    body.push(KINDS[order[2]]);
    body.push(KINDS[order[1]]);
    body.push(KINDS[order[0]]);
    body
}

/// The turn types of a 初 midterm/final from the exam's 審査基準 `weights` (not the player's multipliers).
///
/// The lowest- and middle-weight types get `round(n · w)` turns, the top one the rest; the last three turns are
/// `[lo, mid, hi]`. Matches both live exams of 2026-12-11 (`vida-03`, weights .25/.32/.43): midterm 10 turns
/// Vo 2 / Da 3 / Vi 5, final 12 turns Vo 3 / Da 4 / Vi 5, each ending Vo, Da, Vi. The order of the earlier
/// turns is random in the game; here it is a fixed interleave, hi first.
pub fn exam_turns(weights: StatMap, turn_count: usize) -> Vec<TurnType> {
    const KINDS: [TurnType; 3] = [TurnType::Vo, TurnType::Da, TurnType::Vi];
    let w = weights.as_array();
    let mut order = [0usize, 1, 2];
    order.sort_by(|&a, &b| w[b].total_cmp(&w[a]).then_with(|| a.cmp(&b)));
    let n = turn_count.max(1);
    if n <= 3 {
        let tail = [KINDS[order[2]], KINDS[order[1]], KINDS[order[0]]];
        return tail[3 - n..].to_vec();
    }
    let lo = ((n as f64) * w[order[2]]).round().max(1.0) as usize;
    let mid = ((n as f64) * w[order[1]]).round().max(1.0) as usize;
    let hi = n.saturating_sub(lo + mid).max(1);
    let mut rem = [hi - 1, mid.saturating_sub(1), lo.saturating_sub(1)];
    let mut body = Vec::with_capacity(n);
    while rem.iter().sum::<usize>() > 0 {
        for idx in 0..3 {
            if rem[idx] > 0 {
                body.push(KINDS[order[idx]]);
                rem[idx] -= 1;
            }
        }
    }
    body.push(KINDS[order[2]]);
    body.push(KINDS[order[1]]);
    body.push(KINDS[order[0]]);
    body
}

/// Normalise a `ProduceStageSpec` into a `NormalizedStage` ready for `gk_exam`.
// POLICY[PICK-01] See docs/decision-policy.md.
pub fn normalize_stage_spec(
    spec: &ProduceStageSpec,
    master: Option<&ProduceMaster>,
) -> Result<NormalizedStage, ProduceError> {
    if spec.deck.is_empty() {
        return Err(ProduceError::EmptyDeck);
    }

    let stamina = if spec.stamina > 0 { spec.stamina } else { 30 };
    let max_stamina = spec.max_stamina.unwrap_or(stamina).max(stamina);

    let idol_name = spec.idol.as_deref().map(str::trim).unwrap_or("");
    let idol_info = if !idol_name.is_empty() {
        master.and_then(|m| m.idol_plan(idol_name))
    } else {
        None
    };
    let mut plan = spec.plan.clone().filter(|p| !p.is_empty());
    if plan.is_none() {
        if let Some(info) = idol_info {
            if !info.plan.is_empty() {
                plan = Some(info.plan.clone());
            }
        }
    }
    let idol_logic_specialty = idol_info.and_then(logic_specialty_from_idol_info);

    let inferred_kind: Option<String> = match spec.exam_kind.as_deref().filter(|s| !s.is_empty()) {
        Some(k) => Some(k.to_string()),
        None if !idol_name.is_empty() && spec.week.is_some() => {
            let wk = spec.week.unwrap();
            let mid_wk = spec.midterm_week.unwrap_or(LEGEND_MIDTERM_WEEK);
            Some(if wk <= mid_wk { "midterm" } else { "final" }.to_string())
        }
        None => None,
    };
    let exam_spec = match (inferred_kind.as_deref(), master) {
        (Some(ek), Some(m)) => m.exam_spec(
            ek,
            if idol_name.is_empty() {
                None
            } else {
                Some(idol_name)
            },
            None,
            None,
        ),
        _ => None,
    };

    let mults = if let Some(m) = spec.mults {
        m
    } else if let Some(st) = spec.stats {
        if let Some(ex) = exam_spec.as_ref().filter(|e| !e.curve.is_empty()) {
            ex.score_mults(st.vo, st.da, st.vi)
        } else {
            fallback_stat_mults(st)
        }
    } else {
        StatMap::uniform(1.0)
    };

    let (turns, turn_mults, active_type_counts) = if !spec.turns.is_empty() {
        let tm = if spec.turn_mults.len() == spec.turns.len() {
            spec.turn_mults.clone()
        } else {
            spec.turns
                .iter()
                .map(|tt| match tt {
                    TurnType::Vo => mults.vo,
                    TurnType::Da => mults.da,
                    TurnType::Vi => mults.vi,
                })
                .collect()
        };
        (spec.turns.clone(), tm, None)
    } else if let Some(tc) = spec.type_counts {
        (Vec::new(), Vec::new(), Some(tc))
    } else {
        let tc = spec
            .turn_count
            .or_else(|| exam_spec.as_ref().map(|e| e.turns as usize))
            .unwrap_or(12);
        let tt = match exam_spec.as_ref() {
            Some(ex) => exam_turns(ex.weights, tc),
            None => default_turns(mults, tc),
        };
        let tm = tt
            .iter()
            .map(|t| match t {
                TurnType::Vo => mults.vo,
                TurnType::Da => mults.da,
                TurnType::Vi => mults.vi,
            })
            .collect();
        (tt, tm, None)
    };

    let mut custom_cards = BTreeMap::new();
    for (name, rule) in &spec.custom {
        custom_cards.insert(name.clone(), rule.to_card(name.clone()));
    }

    let is_lesson = spec.is_lesson || spec.clear_score.is_some() || spec.perfect_score.is_some();

    let mut setup = StageSetup {
        mults: turn_mults,
        turn_types: turns.clone(),
        stamina,
        max_stamina: Some(max_stamina),
        extra_draw: spec.extra_draw,
        events: spec.events.clone(),
        items: spec.items.clone(),
        type_counts: active_type_counts,
        mult_by_type: mults.as_array(),
    };

    let mut after_acquisition = None;
    if let Some(challenge) = spec.challenge.as_ref().filter(|_| !is_lesson) {
        let mut projected = spec.challenge_triggers;
        let (_, fires) = projected.on_card_acquired(challenge, spec.deck.len() + 1);
        if fires {
            let mut acquired = setup.clone();
            acquired.items.push(projected.exam_effects(challenge));
            after_acquisition = Some(acquired);
        }
        let current = spec.challenge_triggers.exam_effects(challenge);
        if !current.is_empty() {
            setup.items.push(current);
        }
    }

    Ok(NormalizedStage {
        setup,
        after_acquisition,
        deck: spec.deck.clone(),
        drinks: spec
            .drinks
            .iter()
            .filter(|d| !d.is_empty())
            .cloned()
            .collect(),
        mults,
        turns,
        plan,
        idol_logic_specialty,
        custom_instances: instances::compile_instances(&spec.deck, &custom_cards, &spec.custom_instances)?,
        custom_cards,
        is_lesson,
        clear_score: spec.clear_score,
        perfect_score: spec.perfect_score,
        plan_weights: spec.plan_weights,
        battle_policy: spec.battle_policy,
    })
}

fn validate_cards(
    names: &[String],
    cards: &BTreeMap<String, Card>,
    custom: &BTreeMap<String, Card>,
) -> Result<(), ProduceError> {
    let mut missing = Vec::new();
    let mut seen = HashSet::new();
    for n in names {
        if !cards.contains_key(n) && !custom.contains_key(n) && seen.insert(n.as_str()) {
            missing.push(n.clone());
        }
    }
    if !missing.is_empty() {
        return Err(ProduceError::UnknownCards(missing));
    }
    Ok(())
}

fn validate_drinks(
    names: &[String],
    drinks: &BTreeMap<String, Drink>,
) -> Result<(), ProduceError> {
    let mut missing = Vec::new();
    let mut seen = HashSet::new();
    for n in names {
        if !drinks.contains_key(n) && seen.insert(n.as_str()) {
            missing.push(n.clone());
        }
    }
    if !missing.is_empty() {
        return Err(ProduceError::UnknownDrinks(missing));
    }
    Ok(())
}

/// Return deck after adding `card_name`, respecting `重複不可` (`unique`) rules.
pub fn add_card_to_deck(
    deck: &[String],
    card_name: &str,
    cards: &BTreeMap<String, Card>,
    custom: &BTreeMap<String, Card>,
) -> Vec<String> {
    let mut out = deck.to_vec();
    let lookup = |name: &str| custom.get(name).or_else(|| cards.get(name));
    let entry = lookup(card_name);
    if entry.is_some_and(|c| c.unique) {
        let base = card_name.trim_end_matches('+');
        let upgraded = entry.is_some_and(|c| c.upgraded) || card_name.ends_with('+');
        for existing in &mut out {
            let ebase = existing.trim_end_matches('+');
            if ebase == base {
                let e_up = lookup(existing).is_some_and(|c| c.upgraded) || existing.ends_with('+');
                if upgraded && !e_up {
                    *existing = card_name.to_string();
                }
                return out;
            }
        }
    }
    out.push(card_name.to_string());
    out
}

// ───────────────────────────── paired statistics ─────────────────────────────

/// Return `(mean_score, delta_vs_base, win_rate_vs_base, se)` over paired deals.
pub fn paired_stats(scores: &[f64], base_scores: &[f64]) -> (f64, f64, f64, f64) {
    let n = scores.len().min(base_scores.len());
    if n == 0 {
        return (0.0, 0.0, 0.5, 0.0);
    }
    let nf = n as f64;
    let mean_score = scores[..n].iter().sum::<f64>() / nf;
    let mut sum_diff = 0.0;
    let mut wins = 0usize;
    let mut ties = 0usize;
    for i in 0..n {
        let d = scores[i] - base_scores[i];
        sum_diff += d;
        if d > 0.0 {
            wins += 1;
        } else if d == 0.0 {
            ties += 1;
        }
    }
    let delta = sum_diff / nf;
    let win_rate = (wins as f64 + 0.5 * ties as f64) / nf;
    let se = if n >= 2 {
        let var = (0..n)
            .map(|i| {
                let d = (scores[i] - base_scores[i]) - delta;
                d * d
            })
            .sum::<f64>()
            / (n - 1) as f64;
        var.sqrt() / nf.sqrt()
    } else {
        0.0
    };
    (mean_score, delta, win_rate, se)
}

fn summarize_scores(scores: Vec<f64>) -> DeckEvalRow {
    let n = scores.len();
    let mean = if n > 0 {
        scores.iter().sum::<f64>() / n as f64
    } else {
        0.0
    };
    let mut sorted = scores.clone();
    sorted.sort_by(|a, b| a.total_cmp(b));
    let sd = if n > 1 {
        (scores
            .iter()
            .map(|&x| (x - mean) * (x - mean))
            .sum::<f64>()
            / (n - 1) as f64)
            .sqrt()
    } else {
        0.0
    };
    let (p10, p50, p90) = if sorted.is_empty() {
        (0.0, 0.0, 0.0)
    } else {
        (
            quantile_sorted(&sorted, 0.1),
            quantile_sorted(&sorted, 0.5),
            quantile_sorted(&sorted, 0.9),
        )
    };
    DeckEvalRow {
        mean,
        p10,
        p50,
        p90,
        sd,
        scores,
    }
}

// ───────────────────────────── coupled rollout engines ─────────────────────────────

pub(crate) fn resolve_drink_slots(
    names: &[String],
    drink_db: &BTreeMap<String, Drink>,
) -> Result<Vec<Option<Arc<Drink>>>, ProduceError> {
    validate_drinks(names, drink_db)?;
    Ok(names
        .iter()
        .map(|n| Some(Arc::new(drink_db[n].clone())))
        .collect())
}

pub(crate) fn rollout_resolved_decks_coupled(
    norm: &NormalizedStage,
    resolved_decks: &[Vec<Card>],
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<DeckEvalRow>, ProduceError> {
    if resolved_decks.is_empty() {
        return Ok(Vec::new());
    }
    let deals = opts.deals.max(1);
    let workers = gk_exam::clamp_workers(opts.workers);

    let merged_lib;
    let effective_lib = if norm.custom_cards.is_empty() {
        cards
    } else {
        merged_lib = {
            let mut m = cards.clone();
            for (k, v) in &norm.custom_cards {
                m.insert(k.clone(), v.clone());
            }
            m
        };
        &merged_lib
    };

    let plan = infer_plan(norm, &[], cards);
    let default_heur = should_use_heuristic_for_deck(plan, &norm.deck, cards, &norm.custom_cards);
    let model = if resolve_use_heuristic(norm.battle_policy.unwrap_or_default(), default_heur) {
        None
    } else {
        model
    };

    // Fast direct delegation to `gk_exam::rollout_decks_with_weights` when no drinks or lesson flags apply.
    if crate::sim::memo::active().is_none()
        && norm.drinks.is_empty()
        && !norm.is_lesson
        && norm.after_acquisition.is_none()
    {
        return Ok(rollout_decks_with_weights(
            effective_lib,
            resolved_decks,
            &norm.setup,
            deals,
            opts.seed0,
            true,
            workers,
            model,
            None,
            norm.plan_weights,
        ));
    }

    let drink_slots = resolve_drink_slots(&norm.drinks, drinks)?;

    let cache = crate::sim::memo::active();
    let (compiled, all_ids) = crate::sim::memo::prepare(
        cache.as_deref(),
        resolved_decks,
        effective_lib,
        &norm.custom_cards,
        model,
    );
    let pool = compiled.pool.clone();
    let pool_map = compiled.map.as_ref();

    let mut deck_id_slices: Vec<&[gk_exam::CardId]> = Vec::with_capacity(resolved_decks.len());
    let mut off = 0;
    for d in resolved_decks {
        deck_id_slices.push(&all_ids[off..off + d.len()]);
        off += d.len();
    }

    let is_lesson = norm.is_lesson;
    let clear_score = norm.clear_score;
    let perfect_score = norm.perfect_score;
    let setup = &norm.setup;
    let seed0 = opts.seed0;

    let eval_one = |deck_ids: &[gk_exam::CardId]| -> DeckEvalRow {
        // An unchanged duplicate, upgrade, deletion or skip doesn't advance
        // acquisition counters. Only the actual added copy gets the next buff.
        let setup = norm
            .after_acquisition
            .as_ref()
            .filter(|_| deck_ids.len() > norm.deck.len())
            .unwrap_or(setup);
        let compute = || {
            let mut scratch = model.map(DistillScratch::new);
            let deck_map = match (model, pool_map) {
                (Some(m), Some(map)) => Some(map.with_compact_for_cards(&pool, deck_ids, m)),
                _ => None,
            };
            let mut scores = Vec::with_capacity(deals);
            for k in 0..deals {
                let (mut s, mut rng) =
                    build_keyed_state(Arc::clone(&pool), deck_ids, setup, seed0 + k as u64, true);
                if !drink_slots.is_empty() {
                    s.set_drink_slots(drink_slots.clone());
                }
                if is_lesson {
                    s.set_lesson(clear_score, perfect_score);
                }
                let policy = match (model, deck_map.as_ref()) {
                    (Some(m), Some(map)) => RolloutPolicy::Distilled {
                        model: m,
                        map,
                        eps: 0.0,
                        horizon: 0,
                    },
                    _ => RolloutPolicy::Heuristic {
                        weights: norm
                            .plan_weights
                            .map(|b| weights_for_with_base(&s, b))
                            .unwrap_or_else(|| weights_for(&s)),
                        eps: 0.0,
                        depth: 1,
                    },
                };
                let v = playout_with_policy(&mut s, &mut rng, policy, scratch.as_mut(), None);
                scores.push(v);
            }
            summarize_scores(scores)
        };
        if let Some(cache) = &cache {
            cache.row(
                &compiled,
                deck_ids,
                setup,
                &drink_slots,
                (is_lesson, clear_score, perfect_score),
                seed0,
                deals,
                compute,
            )
        } else {
            compute()
        }
    };

    let eff_workers = workers.min(resolved_decks.len());
    if eff_workers <= 1 {
        return Ok(deck_id_slices.into_iter().map(eval_one).collect());
    }

    let chunk = resolved_decks.len().div_ceil(eff_workers);
    Ok(std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(eff_workers);
        for slice_chunk in deck_id_slices.chunks(chunk) {
            let eval_ref = &eval_one;
            handles
                .push(scope.spawn(move || slice_chunk.iter().map(|ids| eval_ref(ids)).collect::<Vec<_>>()));
        }
        handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
    }))
}

fn rollout_decks_coupled(
    norm: &NormalizedStage,
    decks: &[Vec<String>],
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<DeckEvalRow>, ProduceError> {
    if decks.is_empty() {
        return Ok(Vec::new());
    }
    let mut resolved_decks: Vec<Vec<Card>> = Vec::with_capacity(decks.len());
    for deck_names in decks {
        resolved_decks.push(norm.resolve_deck(deck_names, cards)?);
    }
    rollout_resolved_decks_coupled(norm, &resolved_decks, cards, drinks, opts, model)
}

/// All values use true `評価値` (`E[Eval]`) units (including exam placement cliffs).
/// Each slot remains tied to its original index.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct DrinkReserve {
    pub exam_kind: String,
    pub offer_weeks: Vec<u32>,
    pub capacity: usize,
    pub deals: usize,
    pub drinks: Vec<String>,
    pub exam_values: Vec<f64>,
    pub drink_values: Vec<f64>,
    pub replacement_chance: Vec<f64>,
    /// Sorted expected best-of-3 values of the scheduled future refill offers (for exact
    /// submodular bag valuation when multiple drinks are considered in one lesson).
    #[serde(default)]
    pub refill_values: Vec<f64>,
}

/// For each slot compare the best bag at the exam with vs without this drink.
/// The capacity-th best *other* drink is the marginal substitute, not necessarily
/// the best new offer. When a slot stays empty this threshold is zero.
fn discount_drinks(held: &[f64], capacity: usize, worlds: &[Vec<f64>]) -> (Vec<f64>, Vec<f64>) {
    let mut values = vec![0.0; held.len()];
    let mut replaced = vec![0.0; held.len()];
    for future in worlds {
        for (i, &v) in held.iter().enumerate() {
            let mut others = future.clone();
            others.extend_from_slice(&held[..i]);
            others.extend_from_slice(&held[i + 1..]);
            others.sort_unstable_by(|a, b| b.total_cmp(a));
            let threshold = others.get(capacity - 1).copied().unwrap_or(0.0);
            values[i] += (v - threshold).max(0.0) / worlds.len() as f64;
            if threshold > v {
                replaced[i] += 1.0 / worlds.len() as f64;
            }
        }
    }
    (values, replaced)
}

/// Forecast a lesson drink's marginal value at the next exam. Each carried drink
/// is priced by leaving it out of the actual loadout in coupled deals. Price each
/// possible future drink once in isolation and reuse across all reward worlds.
// POLICY[PICK-02] See docs/decision-policy.md.
pub fn drink_reserve(
    spec: &ProduceStageSpec,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<DrinkReserve, ProduceError> {
    let mut norm = normalize_stage_spec(spec, master)?;
    norm.is_lesson = false;
    validate_cards(&norm.deck, cards, &norm.custom_cards)?;
    validate_drinks(&norm.drinks, drinks)?;
    let week = spec.week.unwrap_or(0);
    let midterm = spec.midterm_week.unwrap_or_else(|| {
        master.map_or(LEGEND_MIDTERM_WEEK, ProduceMaster::midterm_week)
    });
    let final_exam = spec.exam_kind.as_deref().map_or(week > midterm, |k| k == "final");
    let exam_kind = if final_exam { "final" } else { "midterm" };
    let exam_week = if final_exam {
        master.map_or(LEGEND_TOTAL_WEEKS, ProduceMaster::total_weeks)
    } else {
        midterm
    };
    let rival_mult = spec
        .challenge
        .as_ref()
        .map(|c| {
            c.rival_mult_after(
                spec.challenge_triggers.slot1,
                spec.challenge_triggers.school_end,
                spec.challenge_triggers.every3,
            )
        })
        .unwrap_or(1.0);
    let exam_spec_opt =
        master.and_then(|m| m.exam_spec(exam_kind, spec.idol.as_deref(), None, None));
    // Project current stats forward through the remaining scheduled lessons/classes in
    // `week..exam_week` (including this lesson) so drinks are priced at actual upcoming exam
    // multipliers & placement cliffs instead of depressed mid-campaign stats.
    if let (Some(m), Some(ex), Some(cur_stats)) = (master, exam_spec_opt.as_ref(), spec.stats) {
        if week > 0 && week < exam_week && !ex.curve.is_empty() && !norm.setup.turn_types.is_empty() {
            let cap = m.stat_cap() as f64;
            let mut proj = cur_stats.as_array();
            let weights = ex.weights.as_array();
            let w_sum = (weights[0] + weights[1] + weights[2]).max(1e-6);
            let lesson_limit_up = spec.challenge.as_ref().map_or(0, |c| c.lesson_limit_up) as f64;
            for wk in week..exam_week {
                let Some(row) = m.week_schedule(wk) else {
                    continue;
                };
                let add_total = if row.steps.iter().any(|s| s == "legend_lesson") {
                    m.lesson_spec(Some(wk), false, None, None)
                        .map(|ls| ls.perfect_score as f64 + lesson_limit_up)
                        .unwrap_or(0.0)
                } else if row.steps.iter().any(|s| s == "school") {
                    match row.event_phase.as_deref().unwrap_or("early") {
                        "final" => 200.0,
                        "middle" => 150.0,
                        _ => 100.0,
                    }
                } else {
                    0.0
                };
                if add_total > 0.0 {
                    for i in 0..3 {
                        proj[i] = (proj[i] + add_total * (weights[i] / w_sum)).min(cap.max(proj[i]));
                    }
                }
            }
            let pm = ex.score_mults(proj[0], proj[1], proj[2]);
            norm.setup.mult_by_type = pm.as_array();
            norm.setup.mults = norm
                .setup
                .turn_types
                .iter()
                .map(|tt| match tt {
                    TurnType::Vo => pm.vo,
                    TurnType::Da => pm.da,
                    TurnType::Vi => pm.vi,
                })
                .collect();
        }
    }
    let rival_bands: Vec<(i64, i64)> = exam_spec_opt
        .as_ref()
        .map(|ex| exam_rival_bands(ex, rival_mult))
        .unwrap_or_default();
    let curve = if final_exam {
        if rival_bands.is_empty() {
            ScoreCurve::legend_final()
        } else {
            ScoreCurve::legend_final_for_rivals(&rival_bands)
        }
    } else if rival_bands.is_empty() {
        ScoreCurve::legend_midterm(0)
    } else {
        ScoreCurve::legend_midterm_for_rivals(
            &rival_bands,
            gk_exam::state::LEGEND_MIDTERM_PASS_CONTINUATION,
        )
    };
    let capacity = master.map_or(DEFAULT_MAX_DRINK_SLOTS, |m| {
        m.scenario.settings.drink_limit.max(DEFAULT_MAX_DRINK_SLOTS as i32) as usize
    });
    // Only count the current and later scheduled lesson rewards. An optional
    // outing, paid shop purchase or support proc is not a guaranteed refill.
    let offer_weeks: Vec<_> = (week..exam_week)
        .filter(|&w| week > 0 && (w == week || master.and_then(|m| m.week_schedule(w))
            .is_some_and(|row| row.steps.iter().any(|s| s == "legend_lesson"))))
        .collect();
    let plan = infer_plan(&norm, &[], cards).unwrap_or_default();
    let pools = crate::sim::DrinkPools::build(plan, drinks);
    let mut rng = gk_exam::Rng::seed_from_u64(opts.seed0);
    // Each reward is one choice out of three, not three additions. Standard
    // rarity weights give no speculative SP boost. Reuse the simulator's pool.
    let mut offers = Vec::new();
    let mut candidates = BTreeSet::new();
    if !norm.drinks.is_empty() && norm.drinks.len() + offer_weeks.len() > capacity {
        for _ in 0..64 {
            let mut world = Vec::new();
            for _ in &offer_weeks {
                let offer = pools.sample_3(&mut rng, false, false);
                candidates.extend(offer.iter().cloned());
                world.push(offer);
            }
            offers.push(world);
        }
    }
    let mut unique_bags: Vec<Vec<String>> = Vec::new();
    let mut bag_index: HashMap<Vec<String>, usize> = HashMap::new();
    let mut intern_bag = |bag: Vec<String>| -> usize {
        if let Some(&idx) = bag_index.get(&bag) {
            idx
        } else {
            let idx = unique_bags.len();
            bag_index.insert(bag.clone(), idx);
            unique_bags.push(bag);
            idx
        }
    };
    let full_idx = intern_bag(norm.drinks.clone());
    let empty_idx = intern_bag(Vec::new());
    let solo_idx: Vec<usize> = norm
        .drinks
        .iter()
        .map(|name| intern_bag(vec![name.clone()]))
        .collect();
    let cand_idx: Vec<usize> = candidates
        .iter()
        .map(|name| intern_bag(vec![name.clone()]))
        .collect();
    let rows = rollout_drinks_coupled(&norm, &unique_bags, cards, drinks, opts, model)?;
    // Project remaining deck-maturity growth and smooth across future-week exam uncertainty so
    // early-campaign drinks are priced on realistic W10/W18 score distributions without
    // immature-deck cliff spikes or single-deal step jitter.
    let weeks_left = if week > 0 {
        exam_week.saturating_sub(week)
    } else {
        0
    };
    let deck_mult = if final_exam {
        (1.0 + 0.08 * weeks_left.saturating_sub(1) as f64).min(1.50)
    } else {
        (1.0 + 0.10 * weeks_left.saturating_sub(1) as f64).min(1.65)
    };
    let spread = if weeks_left == 0 {
        0.0
    } else {
        (0.12 + 0.03 * weeks_left as f64).min(0.32)
    };
    let eval_smoothed = |raw_score: f64| -> f64 {
        let base = (raw_score * deck_mult).max(0.0);
        if spread <= 1e-9 {
            return curve.eval(base.round() as i64);
        }
        const OFFSETS: [f64; 5] = [-1.25, -0.60, 0.0, 0.60, 1.25];
        const WEIGHTS: [f64; 5] = [0.12, 0.23, 0.30, 0.23, 0.12];
        let mut acc = 0.0;
        for (&off, &w) in OFFSETS.iter().zip(&WEIGHTS) {
            let s = (base * (1.0 + off * spread)).max(0.0).round() as i64;
            acc += w * curve.eval(s);
        }
        acc
    };
    let delta = |with: usize, without: usize| {
        let sum: f64 = rows[with]
            .scores
            .iter()
            .zip(&rows[without].scores)
            .map(|(&a, &b)| eval_smoothed(a) - eval_smoothed(b))
            .sum();
        // True E[Eval] (評価値) marginal value including Final/Midterm placement cliffs
        // (not divided by 2.1). A drink with negative estimated impact can be left unused.
        (sum / opts.deals.max(1) as f64).max(0.0)
    };
    // Symmetric basis for held bottles AND future refills: evaluate every single bottle against
    // `empty_idx`, then apply the shared bag-concavity factor `eff_bag_total / sum_solo` to BOTH
    // held bottles and refill candidates so an identical bottle in inventory vs refill pool always
    // has the exact same value and total held value conserves `eff_bag_total`.
    let solo_vals: Vec<f64> = solo_idx.iter().map(|&idx| delta(idx, empty_idx)).collect();
    let bag_total = delta(full_idx, empty_idx);
    let max_solo = solo_vals.iter().copied().fold(0.0_f64, f64::max);
    let eff_bag_total = bag_total.max(max_solo);
    let sum_solo: f64 = solo_vals.iter().sum();
    let bag_scale = if norm.drinks.len() <= 1 || sum_solo <= 1e-6 {
        1.0
    } else {
        (eff_bag_total / sum_solo).clamp(1.0 / norm.drinks.len() as f64, 1.5)
    };
    let exam_values: Vec<f64> = if sum_solo <= 1e-6 && bag_total > 0.0 && !norm.drinks.is_empty() {
        vec![bag_total / norm.drinks.len() as f64; norm.drinks.len()]
    } else {
        solo_vals.iter().map(|&v| v * bag_scale).collect()
    };
    let prices: BTreeMap<_, _> = candidates
        .iter()
        .zip(&cand_idx)
        .map(|(key, &idx)| (key, delta(idx, empty_idx) * bag_scale))
        .collect();
    let worlds: Vec<Vec<f64>> = offers
        .iter()
        .map(|world| {
            let mut vals: Vec<f64> = world
                .iter()
                .map(|offer| offer.iter().map(|key| prices[key]).fold(0.0, f64::max))
                .collect();
            vals.sort_unstable_by(|a, b| b.total_cmp(a));
            vals
        })
        .collect();
    let mut refill_values = vec![0.0; offer_weeks.len()];
    if !worlds.is_empty() {
        for w in &worlds {
            for (k, &v) in w.iter().enumerate() {
                if k < refill_values.len() {
                    refill_values[k] += v / worlds.len() as f64;
                }
            }
        }
    }
    let (drink_values, replacement_chance) = if worlds.is_empty() {
        (exam_values.clone(), vec![0.0; exam_values.len()])
    } else {
        discount_drinks(&exam_values, capacity, &worlds)
    };
    Ok(DrinkReserve {
        exam_kind: exam_kind.into(),
        offer_weeks,
        capacity,
        deals: opts.deals.max(1),
        drinks: norm.drinks,
        exam_values,
        drink_values,
        replacement_chance,
        refill_values,
    })
}

fn rollout_drinks_coupled(
    norm: &NormalizedStage,
    drink_lists: &[Vec<String>],
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<DeckEvalRow>, ProduceError> {
    if drink_lists.is_empty() {
        return Ok(Vec::new());
    }
    let deals = opts.deals.max(1);
    let workers = gk_exam::clamp_workers(opts.workers);

    let deck_cards = norm.resolve_deck(&norm.deck, cards)?;

    let merged_lib;
    let effective_lib = if norm.custom_cards.is_empty() {
        cards
    } else {
        merged_lib = {
            let mut m = cards.clone();
            for (k, v) in &norm.custom_cards {
                m.insert(k.clone(), v.clone());
            }
            m
        };
        &merged_lib
    };

    let plan = infer_plan(norm, &[], cards);
    let default_heur = should_use_heuristic_for_deck(plan, &norm.deck, cards, &norm.custom_cards);
    let model = if resolve_use_heuristic(norm.battle_policy.unwrap_or_default(), default_heur) {
        None
    } else {
        model
    };

    let mut resolved_slots: Vec<Vec<Option<Arc<Drink>>>> = Vec::with_capacity(drink_lists.len());
    for dl in drink_lists {
        resolved_slots.push(resolve_drink_slots(dl, drinks)?);
    }

    let cache = crate::sim::memo::active();
    let (compiled, deck_ids) = crate::sim::memo::prepare(
        cache.as_deref(),
        std::slice::from_ref(&deck_cards),
        effective_lib,
        &norm.custom_cards,
        model,
    );
    let pool = compiled.pool.clone();
    let pool_map = compiled.map.as_ref();

    let is_lesson = norm.is_lesson;
    let clear_score = norm.clear_score;
    let perfect_score = norm.perfect_score;
    let setup = &norm.setup;
    let seed0 = opts.seed0;
    let deck_ids_ref = deck_ids.as_slice();
    let compact_map = match (model, pool_map) {
        (Some(m), Some(map)) => Some(map.with_compact_for_cards(&pool, deck_ids_ref, m)),
        _ => None,
    };

    let eval_loadout = |slots: &[Option<Arc<Drink>>]| -> DeckEvalRow {
        let compute = || {
            let mut scratch = model.map(DistillScratch::new);
            let mut scores = Vec::with_capacity(deals);
            for k in 0..deals {
                let (mut s, mut rng) =
                    build_keyed_state(Arc::clone(&pool), deck_ids_ref, setup, seed0 + k as u64, true);
                if !slots.is_empty() {
                    s.set_drink_slots(slots.to_vec());
                }
                if is_lesson {
                    s.set_lesson(clear_score, perfect_score);
                }
                let policy = match (model, compact_map.as_ref()) {
                    (Some(m), Some(map)) => RolloutPolicy::Distilled {
                        model: m,
                        map,
                        eps: 0.0,
                        horizon: 0,
                    },
                    _ => RolloutPolicy::Heuristic {
                        weights: norm
                            .plan_weights
                            .map(|b| weights_for_with_base(&s, b))
                            .unwrap_or_else(|| weights_for(&s)),
                        eps: 0.0,
                        depth: 1,
                    },
                };
                let v = playout_with_policy(&mut s, &mut rng, policy, scratch.as_mut(), None);
                scores.push(v);
            }
            summarize_scores(scores)
        };
        if let Some(cache) = &cache {
            cache.row(
                &compiled,
                deck_ids_ref,
                setup,
                slots,
                (is_lesson, clear_score, perfect_score),
                seed0,
                deals,
                compute,
            )
        } else {
            compute()
        }
    };

    let eff_workers = workers.min(resolved_slots.len());
    if eff_workers <= 1 {
        return Ok(resolved_slots.iter().map(|sl| eval_loadout(sl)).collect());
    }

    let chunk = resolved_slots.len().div_ceil(eff_workers);
    Ok(std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(eff_workers);
        for slot_chunk in resolved_slots.chunks(chunk) {
            let eval_ref = &eval_loadout;
            handles.push(scope.spawn(move || slot_chunk.iter().map(|sl| eval_ref(sl)).collect::<Vec<_>>()));
        }
        handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
    }))
}

// ───────────────────────────── deck-level pick rankers ─────────────────────────────

/// Evaluate a single deck over `opts.deals` coupled deals.
pub fn eval_deck(
    spec: &ProduceStageSpec,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<DeckEvalRow, ProduceError> {
    let norm = normalize_stage_spec(spec, master)?;
    validate_cards(&norm.deck, cards, &norm.custom_cards)?;
    let rows = rollout_decks_coupled(&norm, &[norm.deck.clone()], cards, drinks, opts, model)?;
    Ok(rows.into_iter().next().unwrap_or_else(|| summarize_scores(Vec::new())))
}

const SENSE_MATURE_PROXIES: &[&str] = &[
    "始まりの合図+",
    "バランス感覚+",
    "深呼吸+",
    "アドリブ+",
    "情熱ターン+",
    "ハイタッチ+",
];

pub use gk_exam::LogicSpecialty;

const ANOMALY_MATURE_PROXIES: &[&str] = &[
    "カウントダウン+",
    "アッチェレランド+",
    "オープニングアクト+",
    "積み重ね+",
    "せーのっ！+",
];

pub(crate) fn infer_plan(
    norm: &NormalizedStage,
    cands: &[String],
    cards: &BTreeMap<String, Card>,
) -> Option<&'static str> {
    if let Some(p) = norm.plan.as_deref() {
        match p {
            "センス" => return Some("センス"),
            "ロジック" => return Some("ロジック"),
            "アノマリー" => return Some("アノマリー"),
            _ => {}
        }
    }
    let mut counts = [0usize; 3];
    let lookup = |name: &str| norm.custom_cards.get(name).or_else(|| cards.get(name));
    for name in norm.deck.iter().chain(cands.iter()) {
        if let Some(c) = lookup(name) {
            match c.plan.as_str() {
                "センス" => counts[0] += 1,
                "ロジック" => counts[1] += 1,
                "アノマリー" => counts[2] += 1,
                _ => {}
            }
        }
    }
    let (idx, &best) = counts.iter().enumerate().max_by_key(|&(_, v)| v)?;
    if best == 0 {
        None
    } else {
        Some(["センス", "ロジック", "アノマリー"][idx])
    }
}

/// Map an idol's `specialty` or `family` string (`やる気`/`card_play_aggressive`,
/// `好印象`/`review`) to `LogicSpecialty` when recognized.
pub fn logic_specialty_from_label(label: &str) -> Option<LogicSpecialty> {
    match crate::master::specialty_to_family(label.trim()) {
        "card_play_aggressive" => Some(LogicSpecialty::Motivation),
        "review" => Some(LogicSpecialty::Impression),
        _ => None,
    }
}

/// Read the Logic sub-specialty directly from `IdolPlanInfo` (`specialty` / `family`).
pub fn logic_specialty_from_idol_info(info: &IdolPlanInfo) -> Option<LogicSpecialty> {
    logic_specialty_from_label(&info.specialty)
        .or_else(|| logic_specialty_from_label(&info.family))
}

/// Infer Logic specialty (`Impression` / `Motivation` / `Mixed`) from the current deck's
/// non-basic card effects (weighting idol-unique cards 3× so W1–W3 decks resolve cleanly).
pub fn infer_logic_specialty_from_deck(
    deck: &[String],
    cards: &BTreeMap<String, Card>,
    custom_cards: &BTreeMap<String, Card>,
) -> LogicSpecialty {
    gk_exam::infer_logic_specialty_from_cards(
        deck.iter()
            .filter_map(|name| custom_cards.get(name).or_else(|| cards.get(name))),
    )
}

/// Infer Logic specialty for a normalized stage, combining deck cards and equipped P-items,
/// and falling back to `norm.idol_logic_specialty` when the deck+item signal is `Mixed`.
pub fn infer_logic_specialty_for_stage(
    norm: &NormalizedStage,
    cards: &BTreeMap<String, Card>,
) -> LogicSpecialty {
    let spec = gk_exam::infer_logic_specialty_from_cards_and_items(
        norm.deck
            .iter()
            .filter_map(|name| norm.custom_cards.get(name).or_else(|| cards.get(name))),
        &norm.setup.items,
    );
    if spec != LogicSpecialty::Mixed {
        spec
    } else {
        norm.idol_logic_specialty.unwrap_or(LogicSpecialty::Mixed)
    }
}

/// Return `true` when `plan` is Logic (`ロジック`, covering both `好印象` and `やる気` plus `Mixed`)
/// or Sense (`センス`), where `gk_exam::weights_for` (schedule- and finisher-aware Logic heuristic /
/// Wave 51B SPSA-tuned `PlanWeights::sense()`) outperforms `q_v2.npz` (Wave 18D + Wave 41A + Wave 51B
/// 50-run CRN evidence) while leaving Anomaly on `q_v2.npz`.
// POLICY[PICK-03] See docs/decision-policy.md.
pub fn should_use_heuristic_for_deck(
    plan: Option<&str>,
    _deck: &[String],
    _cards: &BTreeMap<String, Card>,
    _custom_cards: &BTreeMap<String, Card>,
) -> bool {
    matches!(plan, Some("ロジック" | "センス"))
}

/// Count specialty-matched finisher cards (`%好印象` for Impression, `%元気`/`%やる気` for Motivation)
/// already present in `deck`.
fn count_logic_finishers_in_deck(
    specialty: LogicSpecialty,
    deck: &[String],
    cards: &BTreeMap<String, Card>,
    custom_cards: &BTreeMap<String, Card>,
) -> usize {
    let lookup = |name: &str| custom_cards.get(name).or_else(|| cards.get(name));
    deck.iter()
        .filter(|name| {
            if name.contains("の基本") {
                return false;
            }
            let Some(card) = lookup(name) else {
                return false;
            };
            if card.card_type == CardType::Trouble {
                return false;
            }
            let mut is_finisher = false;
            gk_rules::walk_effects(&card.effects, &mut |eff| match (specialty, eff) {
                (
                    LogicSpecialty::Impression,
                    Effect::ScorePct {
                        res: gk_rules::ValueSource::Impression,
                        pct,
                        ..
                    },
                ) if *pct > 0.0 => {
                    is_finisher = true;
                }
                (
                    LogicSpecialty::Motivation,
                    Effect::ScorePct {
                        res: gk_rules::ValueSource::Genki | gk_rules::ValueSource::Motivation,
                        pct,
                        ..
                    },
                ) if *pct > 0.0 => {
                    is_finisher = true;
                }
                _ => {}
            });
            is_finisher
        })
        .count()
}

/// Derive upgraded non-unique R/SR Logic mature proxy cards directly from `cards`
/// matching `specialty` (zero hardcoded Logic proxy card names).
pub fn select_logic_mature_proxies<'a>(
    specialty: LogicSpecialty,
    cand_bases: &HashSet<&str>,
    cards: &'a BTreeMap<String, Card>,
) -> Vec<String> {
    let empty_custom = BTreeMap::new();
    select_logic_mature_proxies_for_deck(specialty, &[], cand_bases, cards, &empty_custom)
}

/// Deficit-aware Logic mature proxy selection: pads builders so finisher candidates see mature
/// resource stacks, and injects at most 1 finisher proxy *only* when the deck currently has 0
/// finishers (preventing fake proxy finishers from saturating finisher slots and suppressing real
/// finisher drafts in W1–W10).
pub fn select_logic_mature_proxies_for_deck<'a>(
    specialty: LogicSpecialty,
    deck: &[String],
    cand_bases: &HashSet<&str>,
    cards: &'a BTreeMap<String, Card>,
    custom_cards: &BTreeMap<String, Card>,
) -> Vec<String> {
    let mut imp_builders: Vec<(f64, &'a str, &'a Vec<Effect>)> = Vec::new();
    let mut imp_finishers: Vec<(f64, &'a str, &'a Vec<Effect>)> = Vec::new();
    let mut mot_builders: Vec<(f64, &'a str, &'a Vec<Effect>)> = Vec::new();
    let mut mot_finishers: Vec<(f64, &'a str, &'a Vec<Effect>)> = Vec::new();

    for (name, card) in cards {
        if card.plan != "ロジック"
            || !card.upgraded
            || card.unique
            || card.card_type == CardType::Trouble
            || name.contains("の基本")
            || !matches!(card.rarity.as_str(), "R" | "SR")
        {
            continue;
        }
        if cand_bases.contains(name.trim_end_matches('+')) {
            continue;
        }
        let mut imp_b = 0.0_f64;
        let mut imp_f = 0.0_f64;
        let mut mot_b = 0.0_f64;
        let mut mot_f = 0.0_f64;
        gk_rules::walk_effects(&card.effects, &mut |eff| match eff {
            Effect::Gain {
                res: Resource::Impression,
                amount,
                ..
            } if *amount > 0.0 => imp_b += *amount,
            Effect::ScorePct {
                res: gk_rules::ValueSource::Impression,
                pct,
                ..
            } if *pct > 0.0 => imp_f += *pct / 100.0,
            Effect::Gain {
                res: Resource::Motivation,
                amount,
                ..
            } if *amount > 0.0 => mot_b += *amount,
            Effect::Gain {
                res: Resource::Genki,
                amount,
                ..
            } if *amount > 0.0 => mot_b += *amount * 0.35,
            Effect::ScorePct {
                res: gk_rules::ValueSource::Genki | gk_rules::ValueSource::Motivation,
                pct,
                ..
            } if *pct > 0.0 => mot_f += *pct / 100.0,
            _ => {}
        });

        if imp_b > 0.0 && mot_b == 0.0 && mot_f == 0.0 {
            imp_builders.push((imp_b, name.as_str(), &card.effects));
        }
        if imp_f > 0.0 && mot_f == 0.0 {
            imp_finishers.push((imp_f, name.as_str(), &card.effects));
        }
        if mot_b > 0.0 && imp_b == 0.0 && imp_f == 0.0 {
            mot_builders.push((mot_b, name.as_str(), &card.effects));
        }
        if mot_f > 0.0 && imp_f == 0.0 {
            mot_finishers.push((mot_f, name.as_str(), &card.effects));
        }
    }

    let sort_desc = |v: &mut Vec<(f64, &str, &Vec<Effect>)>| {
        v.sort_by(|a, b| b.0.total_cmp(&a.0).then_with(|| a.1.cmp(b.1)));
    };
    sort_desc(&mut imp_builders);
    sort_desc(&mut imp_finishers);
    sort_desc(&mut mot_builders);
    sort_desc(&mut mot_finishers);

    let mut out: Vec<String> = Vec::with_capacity(5);
    let mut seen_names: HashSet<&'a str> = HashSet::new();
    let mut seen_effects: Vec<&'a Vec<Effect>> = Vec::new();
    let mut push_top = |src: &[(f64, &'a str, &'a Vec<Effect>)], limit: usize| {
        let mut taken = 0usize;
        for &(_, name, effs) in src {
            if taken >= limit || out.len() >= 5 {
                break;
            }
            if !seen_names.insert(name) {
                continue;
            }
            if seen_effects.iter().any(|prev| *prev == effs) {
                continue;
            }
            seen_effects.push(effs);
            out.push(name.to_string());
            taken += 1;
        }
    };

    let existing_finishers = count_logic_finishers_in_deck(specialty, deck, cards, custom_cards);
    let finisher_proxy_cap = if existing_finishers == 0 { 1 } else { 0 };
    match specialty {
        LogicSpecialty::Impression => {
            push_top(&imp_builders, 4);
            push_top(&imp_finishers, finisher_proxy_cap);
            push_top(&imp_builders, 5);
        }
        LogicSpecialty::Motivation => {
            push_top(&mot_builders, 4);
            push_top(&mot_finishers, finisher_proxy_cap);
            push_top(&mot_builders, 5);
        }
        LogicSpecialty::Mixed => {
            push_top(&imp_builders, 2);
            push_top(&imp_finishers, 1);
            push_top(&mot_builders, 1);
            push_top(&mot_finishers, 1);
        }
    }
    out
}

pub fn is_plan_engine_card_for_specialty(
    card: &Card,
    plan: &str,
    logic_specialty: LogicSpecialty,
) -> bool {
    if card.name.contains("の基本") {
        return false;
    }
    let mut has_engine = false;
    gk_rules::walk_effects(&card.effects, &mut |eff| match (plan, eff) {
        (
            "センス",
            Effect::Gain {
                res: Resource::Focus | Resource::Good | Resource::Perfect,
                amount,
                ..
            },
        ) if *amount > 0.0 => {
            has_engine = true;
        }
        ("ロジック", eff) => match (logic_specialty, eff) {
            (
                LogicSpecialty::Impression,
                Effect::Gain {
                    res: Resource::Impression,
                    amount,
                    ..
                },
            ) if *amount > 0.0 => {
                has_engine = true;
            }
            (
                LogicSpecialty::Impression,
                Effect::ScorePct {
                    res: gk_rules::ValueSource::Impression,
                    pct,
                    ..
                },
            ) if *pct > 0.0 => {
                has_engine = true;
            }
            (LogicSpecialty::Impression, Effect::Buff { kind, .. })
                if matches!(
                    kind.as_str(),
                    "boost_impression" | "gain_impression" | "impression_extra"
                ) =>
            {
                has_engine = true;
            }
            (
                LogicSpecialty::Motivation,
                Effect::Gain {
                    res: Resource::Motivation,
                    amount,
                    ..
                },
            ) if *amount > 0.0 => {
                has_engine = true;
            }
            (
                LogicSpecialty::Motivation,
                Effect::ScorePct {
                    res: gk_rules::ValueSource::Genki | gk_rules::ValueSource::Motivation,
                    pct,
                    ..
                },
            ) if *pct > 0.0 => {
                has_engine = true;
            }
            (LogicSpecialty::Motivation, Effect::Buff { kind, .. })
                if matches!(kind.as_str(), "gain_motivation" | "gain_genki") =>
            {
                has_engine = true;
            }
            (
                LogicSpecialty::Mixed,
                Effect::Gain {
                    res: Resource::Impression | Resource::Motivation | Resource::Genki,
                    amount,
                    ..
                },
            ) if *amount > 0.0 => {
                has_engine = true;
            }
            _ => {}
        },
        (
            "アノマリー",
            Effect::Gain {
                res: Resource::Fullpower,
                amount,
                ..
            },
        ) if *amount > 0.0 => {
            has_engine = true;
        }
        ("アノマリー", Effect::Stance { .. }) => {
            has_engine = true;
        }
        _ => {}
    });
    has_engine
}

// POLICY[PICK-03] See docs/decision-policy.md.
fn mature_blend_weight(
    norm: &NormalizedStage,
    plan: Option<&str>,
    cards: &BTreeMap<String, Card>,
) -> f64 {
    if norm.is_lesson {
        return 0.0;
    }
    let Some(plan) = plan else {
        return 0.0;
    };
    let size_deficit = ((16.0 - norm.deck.len() as f64) / 8.0).clamp(0.0, 1.0);
    let lookup = |name: &str| norm.custom_cards.get(name).or_else(|| cards.get(name));
    let logic_spec = if plan == "ロジック" {
        infer_logic_specialty_for_stage(norm, cards)
    } else {
        LogicSpecialty::Mixed
    };
    let engine_count = norm
        .deck
        .iter()
        .filter(|name| {
            lookup(name).is_some_and(|c| is_plan_engine_card_for_specialty(c, plan, logic_spec))
        })
        .count();
    let engine_deficit = ((4.0 - engine_count as f64) / 4.0).clamp(0.0, 1.0);
    let w = (0.70 * size_deficit.max(0.60 * engine_deficit)).clamp(0.0, 0.70);
    if w < 0.05 { 0.0 } else { w }
}

fn build_projected_mature_stage(
    norm: &NormalizedStage,
    plan: &str,
    cands: &[String],
    cards: &BTreeMap<String, Card>,
) -> Option<NormalizedStage> {
    let cand_bases: HashSet<&str> = cands.iter().map(|c| c.trim_end_matches('+')).collect();
    let dynamic_logic: Vec<String>;
    let proxies: Vec<&str> = match plan {
        "センス" => SENSE_MATURE_PROXIES.to_vec(),
        "ロジック" => {
            let spec = infer_logic_specialty_for_stage(norm, cards);
            dynamic_logic = select_logic_mature_proxies_for_deck(
                spec,
                &norm.deck,
                &cand_bases,
                cards,
                &norm.custom_cards,
            );
            dynamic_logic.iter().map(String::as_str).collect()
        }
        "アノマリー" => ANOMALY_MATURE_PROXIES.to_vec(),
        _ => return None,
    };
    let mut mature_deck = norm.deck.clone();
    let mut added = 0usize;
    for proxy in proxies {
        if cand_bases.contains(proxy.trim_end_matches('+')) {
            continue;
        }
        if !cards.contains_key(proxy) && !norm.custom_cards.contains_key(proxy) {
            continue;
        }
        let next = add_card_to_deck(&mature_deck, proxy, cards, &norm.custom_cards);
        if next.len() > mature_deck.len() {
            mature_deck = next;
            added += 1;
        }
    }
    if added == 0 {
        return None;
    }
    let mut mature = norm.clone();
    mature.deck = mature_deck;
    let stamina = mature.setup.stamina.max(36);
    mature.setup.stamina = stamina;
    mature.setup.max_stamina = Some(mature.setup.max_stamina.unwrap_or(stamina).max(36));
    if mature.setup.type_counts.is_none() && mature.turns.len() < 12 {
        let tt = default_turns(mature.mults, 12);
        let tm: Vec<f64> = tt
            .iter()
            .map(|t| match t {
                TurnType::Vo => mature.mults.vo,
                TurnType::Da => mature.mults.da,
                TurnType::Vi => mature.mults.vi,
            })
            .collect();
        mature.turns = tt.clone();
        mature.setup.turn_types = tt;
        mature.setup.mults = tm;
    }
    if let Some(ref mut acquired) = mature.after_acquisition {
        let items = std::mem::take(&mut acquired.items);
        *acquired = mature.setup.clone();
        acquired.items = items;
    }
    Some(mature)
}

/// Rank adding each candidate skill card vs skipping (`None`) via coupled-deal rollouts.
#[allow(clippy::too_many_arguments)]
pub fn rank_cards(
    spec: &ProduceStageSpec,
    candidates: &[String],
    allow_skip: bool,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<PickEval>, ProduceError> {
    let mut norm = normalize_stage_spec(spec, master)?;
    let projection = forecast::Projection::prepare(spec, master, &mut norm, opts.seed0)?;
    let cands = dedup_preserve_order(candidates);
    let mut check_names = norm.deck.clone();
    check_names.extend(cands.iter().cloned());
    validate_cards(&check_names, cards, &norm.custom_cards)?;
    if cands.is_empty() && !allow_skip {
        return Ok(Vec::new());
    }

    let mut decks = Vec::with_capacity(cands.len() + 1);
    decks.push(norm.deck.clone());
    for c in &cands {
        decks.push(add_card_to_deck(&norm.deck, c, cards, &norm.custom_cards));
    }

    let plan = infer_plan(&norm, &cands, cards);
    let raw_w = mature_blend_weight(&norm, plan, cards);
    let projected = if raw_w > 0.0 && !spec.forecast.is_some_and(|f| f.rank_by_evaluation) {
        plan.and_then(|p| build_projected_mature_stage(&norm, p, &cands, cards))
    } else {
        None
    };

    let (mut bare_rows, mature_eval) = if let Some(ref mature_norm) = projected {
        let total_deals = opts.deals.max(1);
        let (bare_deals, mature_deals) = if total_deals >= 2 {
            let md = ((total_deals as f64) * raw_w).round_ties_even() as usize;
            let md = md.clamp(1, total_deals - 1);
            (total_deals - md, md)
        } else {
            (1, 1)
        };
        let bare_opts = RolloutOptions {
            deals: bare_deals,
            ..opts
        };
        let mature_opts = RolloutOptions {
            deals: mature_deals,
            seed0: opts.seed0.wrapping_add(100_003),
            ..opts
        };
        let mut mature_decks = Vec::with_capacity(cands.len() + 1);
        mature_decks.push(mature_norm.deck.clone());
        for c in &cands {
            mature_decks.push(add_card_to_deck(
                &mature_norm.deck,
                c,
                cards,
                &mature_norm.custom_cards,
            ));
        }
        let b_rows = rollout_decks_coupled(&norm, &decks, cards, drinks, bare_opts, model)?;
        let m_rows =
            rollout_decks_coupled(mature_norm, &mature_decks, cards, drinks, mature_opts, model)?;
        (b_rows, Some((raw_w, m_rows)))
    } else {
        let b_rows = rollout_decks_coupled(&norm, &decks, cards, drinks, opts, model)?;
        (b_rows, None)
    };

    forecast::grade_rows(projection.as_ref(), &mut bare_rows, |i| decks[i].len() > norm.deck.len())?;
    let base_scores = &bare_rows[0].scores;
    let base_mean = bare_rows[0].mean;

    let mut ranked = Vec::with_capacity(cands.len() + usize::from(allow_skip));
    if allow_skip {
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(base_scores, false)),
            candidate: None,
            mean_score: base_mean,
            delta_vs_base: 0.0,
            win_rate_vs_base: 0.5,
            se: 0.0,
        });
    }
    for (idx, c) in cands.into_iter().enumerate() {
        let (mut mean_score, mut delta_vs_base, mut win_rate_vs_base, mut se) =
            paired_stats(&bare_rows[idx + 1].scores, base_scores);
        if let Some((w, ref m_rows)) = mature_eval {
            let m_base_scores = &m_rows[0].scores;
            let m_base_mean = m_rows[0].mean;
            let (_m_mean, m_delta, m_wr, m_se) =
                paired_stats(&m_rows[idx + 1].scores, m_base_scores);
            let scale = if m_base_mean.abs() > 1e-6 && base_mean.abs() > 1e-6 {
                base_mean / m_base_mean
            } else {
                1.0
            };
            delta_vs_base = (1.0 - w) * delta_vs_base + w * (m_delta * scale);
            mean_score = base_mean + delta_vs_base;
            win_rate_vs_base = (1.0 - w) * win_rate_vs_base + w * m_wr;
            se = (((1.0 - w) * se).powi(2) + (w * m_se * scale.abs()).powi(2)).sqrt();
        }
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(&bare_rows[idx + 1].scores, decks[idx + 1].len() > norm.deck.len())),
            candidate: Some(c),
            mean_score,
            delta_vs_base,
            win_rate_vs_base,
            se,
        });
    }

    ranked.sort_by(|a, b| {
        b.delta_vs_base
            .total_cmp(&a.delta_vs_base)
            .then_with(|| b.mean_score.total_cmp(&a.mean_score))
            .then_with(|| b.win_rate_vs_base.total_cmp(&a.win_rate_vs_base))
    });
    Ok(ranked)
}

/// Recompare the screened actions on complete matched campaign outcomes.
/// The screen only breaks exact ties. Never mix its raw points with grades,
/// or keep a partial comparison after a failed continuation.
pub(crate) fn paired_finalist(
    ranked: &[PickEval],
    width: usize,
    deals: usize,
    mut evaluate: impl FnMut(usize, &[Option<&str>]) -> Result<Vec<i32>, ProduceError>,
) -> Result<usize, ProduceError> {
    let choices: Vec<_> = ranked.iter().take(width).map(|r| r.candidate.as_deref()).collect();
    if choices.len() < 2 {
        return Ok(0);
    }
    let mut totals = vec![0i64; choices.len()];
    for i in 0..deals {
        let scores = evaluate(i, &choices)?;
        if scores.len() != choices.len() {
            return Err(ProduceError::InvalidConfig("incomplete paired deck comparison".into()));
        }
        for (sum, score) in totals.iter_mut().zip(scores) {
            *sum += i64::from(score);
        }
    }
    Ok((0..totals.len()).rev().max_by_key(|&i| totals[i]).unwrap())
}

/// Rank upgrading each un-upgraded card (`name -> name+`) in the deck via coupled-deal rollouts.
#[allow(clippy::too_many_arguments)]
pub fn rank_upgrades(
    spec: &ProduceStageSpec,
    upgradable: Option<&[String]>,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<PickEval>, ProduceError> {
    let mut norm = normalize_stage_spec(spec, master)?;
    let projection = forecast::Projection::prepare(spec, master, &mut norm, opts.seed0)?;
    validate_cards(&norm.deck, cards, &norm.custom_cards)?;

    let targets: Vec<String> = match upgradable {
        None => {
            let unup: Vec<String> = norm
                .deck
                .iter()
                .filter(|c| {
                    !c.ends_with('+') && {
                        let up = format!("{c}+");
                        cards.contains_key(&up) || norm.custom_cards.contains_key(&up)
                    }
                })
                .cloned()
                .collect();
            dedup_preserve_order(&unup)
        }
        Some(list) => dedup_preserve_order(list),
    };

    let explicit = upgradable.is_some();
    let mut valid_targets = Vec::with_capacity(targets.len());
    let mut upgraded_decks = Vec::with_capacity(targets.len());

    for name in targets {
        let base_name = name.trim_end_matches('+').to_string();
        let up_name = format!("{base_name}+");
        if !cards.contains_key(&up_name) && !norm.custom_cards.contains_key(&up_name) {
            if explicit {
                return Err(ProduceError::UpgradedCardNotFound(up_name));
            }
            continue;
        }
        let Some(idx) = norm.deck.iter().position(|c| c == &base_name) else {
            if explicit {
                return Err(ProduceError::CardNotInDeck(base_name));
            }
            continue;
        };
        let mut new_deck = norm.deck.clone();
        new_deck[idx] = up_name;
        valid_targets.push(base_name);
        upgraded_decks.push(new_deck);
    }

    if valid_targets.is_empty() {
        return Ok(Vec::new());
    }

    let mut decks = Vec::with_capacity(upgraded_decks.len() + 1);
    decks.push(norm.deck.clone());
    decks.extend(upgraded_decks);

    let mut rows = rollout_decks_coupled(&norm, &decks, cards, drinks, opts, model)?;
    forecast::grade_rows(projection.as_ref(), &mut rows, |_| false)?;
    let base_scores = &rows[0].scores;

    let mut ranked = Vec::with_capacity(valid_targets.len());
    for (name, row) in valid_targets.into_iter().zip(rows.iter().skip(1)) {
        let (mean_score, delta_vs_base, win_rate_vs_base, se) =
            paired_stats(&row.scores, base_scores);
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(&row.scores, false)),
            candidate: Some(name),
            mean_score,
            delta_vs_base,
            win_rate_vs_base,
            se,
        });
    }

    ranked.sort_by(|a, b| {
        b.delta_vs_base
            .total_cmp(&a.delta_vs_base)
            .then_with(|| b.mean_score.total_cmp(&a.mean_score))
            .then_with(|| b.win_rate_vs_base.total_cmp(&a.win_rate_vs_base))
    });
    Ok(ranked)
}

/// Rank applying each customization variant `(label, CardRule)` to `card_name` in the deck
/// vs keeping the deck unchanged (`None` when `allow_skip` is true) via coupled-deal rollouts.
///
/// Each customized variant preserves `Card.name = card_name` so `DistillModel::map_pool`
/// maps natively to the card's base vocabulary embedding and `KeyedRng` couples draw order
/// identically to the base card, while `CardPool::build` assigns a distinct `CardId` for
/// the customized rule set.
#[allow(clippy::too_many_arguments)]
pub fn rank_customs(
    spec: &ProduceStageSpec,
    card_name: &str,
    variants: &[(String, CardRule)],
    allow_skip: bool,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<PickEval>, ProduceError> {
    let mut norm = normalize_stage_spec(spec, master)?;
    let projection = forecast::Projection::prepare(spec, master, &mut norm, opts.seed0)?;
    validate_cards(&norm.deck, cards, &norm.custom_cards)?;

    let Some(idx) = norm.deck.iter().position(|c| c == card_name) else {
        return Err(ProduceError::CardNotInDeck(card_name.to_string()));
    };

    let mut seen_labels: HashSet<&str> = HashSet::with_capacity(variants.len());
    let mut valid_variants: Vec<(&str, &CardRule)> = Vec::with_capacity(variants.len());
    for (label, rule) in variants {
        if !label.is_empty() && seen_labels.insert(label.as_str()) {
            valid_variants.push((label.as_str(), rule));
        }
    }

    if valid_variants.is_empty() && !allow_skip {
        return Ok(Vec::new());
    }

    if norm.custom_instances.values().any(|c| c.name == card_name)
        && norm.deck.iter().filter(|n| *n == card_name).count() > 1
    {
        return Err(ProduceError::InvalidConfig(format!("ambiguous customization of {card_name}")));
    }
    let base_cards = norm.resolve_deck(&norm.deck, cards)?;
    let base_card = &base_cards[idx];

    let mut resolved_decks: Vec<Vec<Card>> = Vec::with_capacity(valid_variants.len() + 1);
    resolved_decks.push(base_cards.clone());
    for &(_label, rule) in &valid_variants {
        let mut custom_card = rule.to_card(card_name.to_string());
        if custom_card.plan.is_empty() {
            custom_card.plan = base_card.plan.clone();
        }
        if custom_card.rarity.is_empty() {
            custom_card.rarity = base_card.rarity.clone();
        }
        let mut var_deck = base_cards.clone();
        var_deck[idx] = custom_card;
        resolved_decks.push(var_deck);
    }

    let mut rows = rollout_resolved_decks_coupled(&norm, &resolved_decks, cards, drinks, opts, model)?;
    forecast::grade_rows(projection.as_ref(), &mut rows, |_| false)?;
    let base_scores = &rows[0].scores;
    let base_mean = rows[0].mean;

    let mut ranked = Vec::with_capacity(valid_variants.len() + usize::from(allow_skip));
    if allow_skip {
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(base_scores, false)),
            candidate: None,
            mean_score: base_mean,
            delta_vs_base: 0.0,
            win_rate_vs_base: 0.5,
            se: 0.0,
        });
    }
    for ((label, _rule), row) in valid_variants.into_iter().zip(rows.iter().skip(1)) {
        let (mean_score, delta_vs_base, win_rate_vs_base, se) =
            paired_stats(&row.scores, base_scores);
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(&row.scores, false)),
            candidate: Some(label.to_string()),
            mean_score,
            delta_vs_base,
            win_rate_vs_base,
            se,
        });
    }

    ranked.sort_by(|a, b| {
        b.delta_vs_base
            .total_cmp(&a.delta_vs_base)
            .then_with(|| b.mean_score.total_cmp(&a.mean_score))
            .then_with(|| b.win_rate_vs_base.total_cmp(&a.win_rate_vs_base))
    });
    Ok(ranked)
}

/// Rank removing one copy of each card (`removable`) vs keeping the deck unchanged (`None`).
#[allow(clippy::too_many_arguments)]
pub fn rank_deletes(
    spec: &ProduceStageSpec,
    removable: Option<&[String]>,
    allow_skip: bool,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<PickEval>, ProduceError> {
    let mut norm = normalize_stage_spec(spec, master)?;
    let projection = forecast::Projection::prepare(spec, master, &mut norm, opts.seed0)?;
    validate_cards(&norm.deck, cards, &norm.custom_cards)?;

    if norm.deck.len() <= 1 {
        if !allow_skip {
            return Ok(Vec::new());
        }
        let mut rows = rollout_decks_coupled(&norm, &[norm.deck.clone()], cards, drinks, opts, model)?;
        forecast::grade_rows(projection.as_ref(), &mut rows, |_| false)?;
        return Ok(vec![PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(&rows[0].scores, false)),
            candidate: None,
            mean_score: rows[0].mean,
            delta_vs_base: 0.0,
            win_rate_vs_base: 0.5,
            se: 0.0,
        }]);
    }

    let targets = match removable {
        None => dedup_preserve_order(&norm.deck),
        Some(list) => dedup_preserve_order(list),
    };
    let explicit = removable.is_some();

    let mut valid_targets = Vec::with_capacity(targets.len());
    let mut reduced_decks = Vec::with_capacity(targets.len());
    for name in targets {
        if norm.custom_instances.values().any(|c| c.name == name)
            && norm.deck.iter().filter(|n| **n == name).count() > 1
        {
            continue;
        }
        let Some(idx) = norm.deck.iter().position(|c| c == &name) else {
            if explicit {
                return Err(ProduceError::CardNotInDeck(name));
            }
            continue;
        };
        let mut new_deck = Vec::with_capacity(norm.deck.len() - 1);
        new_deck.extend_from_slice(&norm.deck[..idx]);
        new_deck.extend_from_slice(&norm.deck[idx + 1..]);
        valid_targets.push(name);
        reduced_decks.push(new_deck);
    }

    let mut decks = Vec::with_capacity(reduced_decks.len() + 1);
    decks.push(norm.deck.clone());
    decks.extend(reduced_decks);

    let plan = infer_plan(&norm, &valid_targets, cards);
    let raw_w = mature_blend_weight(&norm, plan, cards);
    let projected = if raw_w > 0.0 && !spec.forecast.is_some_and(|f| f.rank_by_evaluation) {
        plan.and_then(|p| build_projected_mature_stage(&norm, p, &valid_targets, cards))
    } else {
        None
    };

    let (mut bare_rows, mature_eval) = if let Some(ref mature_norm) = projected {
        let total_deals = opts.deals.max(1);
        let (bare_deals, mature_deals) = if total_deals >= 2 {
            let md = ((total_deals as f64) * raw_w).round_ties_even() as usize;
            let md = md.clamp(1, total_deals - 1);
            (total_deals - md, md)
        } else {
            (1, 1)
        };
        let bare_opts = RolloutOptions {
            deals: bare_deals,
            ..opts
        };
        let mature_opts = RolloutOptions {
            deals: mature_deals,
            seed0: opts.seed0.wrapping_add(100_003),
            ..opts
        };
        let mut mature_decks = Vec::with_capacity(valid_targets.len() + 1);
        mature_decks.push(mature_norm.deck.clone());
        for name in &valid_targets {
            if let Some(idx) = mature_norm.deck.iter().position(|c| c == name) {
                let mut m_deck = Vec::with_capacity(mature_norm.deck.len() - 1);
                m_deck.extend_from_slice(&mature_norm.deck[..idx]);
                m_deck.extend_from_slice(&mature_norm.deck[idx + 1..]);
                mature_decks.push(m_deck);
            } else {
                mature_decks.push(mature_norm.deck.clone());
            }
        }
        let b_rows = rollout_decks_coupled(&norm, &decks, cards, drinks, bare_opts, model)?;
        let m_rows =
            rollout_decks_coupled(mature_norm, &mature_decks, cards, drinks, mature_opts, model)?;
        (b_rows, Some((raw_w, m_rows)))
    } else {
        let b_rows = rollout_decks_coupled(&norm, &decks, cards, drinks, opts, model)?;
        (b_rows, None)
    };

    forecast::grade_rows(projection.as_ref(), &mut bare_rows, |_| false)?;
    let base_scores = &bare_rows[0].scores;
    let base_mean = bare_rows[0].mean;

    let mut ranked = Vec::with_capacity(valid_targets.len() + usize::from(allow_skip));
    if allow_skip {
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(base_scores, false)),
            candidate: None,
            mean_score: base_mean,
            delta_vs_base: 0.0,
            win_rate_vs_base: 0.5,
            se: 0.0,
        });
    }
    for (idx, name) in valid_targets.into_iter().enumerate() {
        let (mut mean_score, mut delta_vs_base, mut win_rate_vs_base, mut se) =
            paired_stats(&bare_rows[idx + 1].scores, base_scores);
        if let Some((w, ref m_rows)) = mature_eval {
            let m_base_scores = &m_rows[0].scores;
            let m_base_mean = m_rows[0].mean;
            let (_m_mean, m_delta, m_wr, m_se) =
                paired_stats(&m_rows[idx + 1].scores, m_base_scores);
            let scale = if m_base_mean.abs() > 1e-6 && base_mean.abs() > 1e-6 {
                base_mean / m_base_mean
            } else {
                1.0
            };
            delta_vs_base = (1.0 - w) * delta_vs_base + w * (m_delta * scale);
            mean_score = base_mean + delta_vs_base;
            win_rate_vs_base = (1.0 - w) * win_rate_vs_base + w * m_wr;
            se = (((1.0 - w) * se).powi(2) + (w * m_se * scale.abs()).powi(2)).sqrt();
        }
        ranked.push(PickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(&bare_rows[idx + 1].scores, false)),
            candidate: Some(name),
            mean_score,
            delta_vs_base,
            win_rate_vs_base,
            se,
        });
    }

    ranked.sort_by(|a, b| {
        b.delta_vs_base
            .total_cmp(&a.delta_vs_base)
            .then_with(|| b.mean_score.total_cmp(&a.mean_score))
            .then_with(|| b.win_rate_vs_base.total_cmp(&a.win_rate_vs_base))
    });
    Ok(ranked)
}

/// Rank taking each P-drink candidate (into an empty slot, or replacing each distinct slot if full) vs skipping.
#[allow(clippy::too_many_arguments)]
pub fn rank_drinks(
    spec: &ProduceStageSpec,
    candidates: &[String],
    max_slots: usize,
    allow_skip: bool,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<DrinkPickEval>, ProduceError> {
    let mut norm = normalize_stage_spec(spec, master)?;
    let projection = forecast::Projection::prepare(spec, master, &mut norm, opts.seed0)?;
    validate_cards(&norm.deck, cards, &norm.custom_cards)?;
    let current = norm.drinks.clone();
    let cands = dedup_preserve_order(candidates);

    let mut check_drinks = current.clone();
    check_drinks.extend(cands.iter().cloned());
    validate_drinks(&check_drinks, drinks)?;

    let cap = max_slots.max(1);
    let mut options: Vec<(Option<String>, Option<usize>, Option<String>, Vec<String>)> =
        vec![(None, None, None, current.clone())];

    let mut base_sorted = current.clone();
    base_sorted.sort();
    let mut seen_multisets: BTreeSet<Vec<String>> = BTreeSet::new();
    seen_multisets.insert(base_sorted);

    for cand in &cands {
        if current.len() < cap {
            let mut nxt = current.clone();
            nxt.push(cand.clone());
            options.push((Some(cand.clone()), None, None, nxt));
        } else {
            let mut seen_replaced: HashSet<&str> = HashSet::new();
            for (slot_idx, old) in current.iter().enumerate() {
                if old == cand || !seen_replaced.insert(old.as_str()) {
                    continue;
                }
                let mut nxt = current.clone();
                nxt[slot_idx] = cand.clone();
                let mut key = nxt.clone();
                key.sort();
                if !seen_multisets.insert(key) {
                    continue;
                }
                options.push((Some(cand.clone()), Some(slot_idx), Some(old.clone()), nxt));
            }
        }
    }

    let drink_lists: Vec<Vec<String>> = options.iter().map(|o| o.3.clone()).collect();
    let mut rows = rollout_drinks_coupled(&norm, &drink_lists, cards, drinks, opts, model)?;
    forecast::grade_rows(projection.as_ref(), &mut rows, |_| false)?;
    let base_scores = &rows[0].scores;
    let base_mean = rows[0].mean;

    let mut ranked = Vec::with_capacity(options.len());
    if allow_skip {
        ranked.push(DrinkPickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(base_scores, false)),
            candidate: None,
            mean_score: base_mean,
            delta_vs_base: 0.0,
            win_rate_vs_base: 0.5,
            se: 0.0,
            replace_slot: None,
            replaced: None,
            resulting_drinks: current,
        });
    }

    for ((cand, slot_idx, old, nxt), row) in options.into_iter().skip(1).zip(rows.iter().skip(1)) {
        let (mean_score, delta_vs_base, win_rate_vs_base, se) =
            paired_stats(&row.scores, base_scores);
        ranked.push(DrinkPickEval {
            produce_forecast: projection.as_ref().and_then(|p| p.estimate(&row.scores, false)),
            candidate: cand,
            mean_score,
            delta_vs_base,
            win_rate_vs_base,
            se,
            replace_slot: slot_idx,
            replaced: old,
            resulting_drinks: nxt,
        });
    }

    ranked.sort_by(|a, b| {
        b.delta_vs_base
            .total_cmp(&a.delta_vs_base)
            .then_with(|| b.mean_score.total_cmp(&a.mean_score))
            .then_with(|| b.win_rate_vs_base.total_cmp(&a.win_rate_vs_base))
    });
    Ok(ranked)
}

// ───────────────────────────── weekly schedule heuristic ─────────────────────────────

/// Tunable thresholds for `recommend_week_action`.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct WeekHeuristicParams {
    pub consult_threshold: i32,
    pub stamina_floor_ratio: f64,
    pub oikomi_floor_ratio: f64,
    #[serde(default = "default_true")]
    pub use_hp_opt: bool,
    /// Value lesson / 授業 / 追い込み stat gains with [`StatPlanner`] (expected final 評価値 over the remaining
    /// schedule) instead of the old `stat_marginal_value` balance factors. Needs Legend master data with the
    /// exam configs; falls back to the old rule without them.
    #[serde(default = "default_true")]
    pub use_stat_plan: bool,
    #[serde(default = "default_midterm_k")]
    pub stat_plan_midterm_k: f64,
    #[serde(default = "default_final_k")]
    pub stat_plan_final_k: f64,
    #[serde(default = "default_score_spread")]
    pub stat_plan_score_spread: f64,
    /// Dynamically calibrate `StatPlanner` exam `K` from a lightweight rollout probe on the
    /// idol's active deck/loadout (cached in `ProduceSimEnv`). Disabled by default to preserve
    /// bit-exact historical replay goldens until promoted on matched CRN evidence.
    #[serde(default)]
    pub dynamic_stat_plan_k: bool,
}

fn default_midterm_k() -> f64 {
    STAT_PLAN_MIDTERM_K
}

fn default_final_k() -> f64 {
    STAT_PLAN_FINAL_K
}

fn default_score_spread() -> f64 {
    1.0
}

#[inline]
fn default_true() -> bool {
    true
}

impl Default for WeekHeuristicParams {
    fn default() -> Self {
        Self {
            consult_threshold: DEFAULT_CONSULT_THRESHOLD,
            stamina_floor_ratio: DEFAULT_STAMINA_FLOOR_RATIO,
            oikomi_floor_ratio: DEFAULT_OIKOMI_FLOOR_RATIO,
            use_hp_opt: true,
            use_stat_plan: true,
            stat_plan_midterm_k: STAT_PLAN_MIDTERM_K,
            stat_plan_final_k: STAT_PLAN_FINAL_K,
            stat_plan_score_spread: 1.0,
            dynamic_stat_plan_k: false,
        }
    }
}

impl WeekHeuristicParams {
    /// POLICY[WEEK-01] Match the desktop Legend adapter. The generic API
    /// retains its original parameters for other scenarios.
    pub fn legend() -> Self {
        Self {
            consult_threshold: 180,
            stamina_floor_ratio: 0.32,
            ..Self::default()
        }
    }

    pub(crate) fn for_replay(mut self, legacy: bool) -> Self {
        if legacy {
            let old = Self::default();
            let current = Self::legend();
            if self.consult_threshold == current.consult_threshold {
                self.consult_threshold = old.consult_threshold;
            }
            if self.stamina_floor_ratio == current.stamina_floor_ratio {
                self.stamina_floor_ratio = old.stamina_floor_ratio;
            }
        }
        self
    }
}

/// Current produce status passed to `recommend_week_action`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct WeekStatus {
    pub week: u32,
    pub total_weeks: Option<u32>,
    pub midterm_week: Option<u32>,
    pub difficulty: Option<String>,
    pub idol: Option<String>,
    pub stamina: Option<i32>,
    pub max_stamina: Option<i32>,
    pub stamina_floor: Option<i32>,
    #[serde(default)]
    pub rests_left: Option<u32>,
    pub stats: StatMap,
    pub stat_caps: Option<StatMap>,
    pub stat_weights: Option<StatMap>,
    pub p_points: i32,
    pub drinks_count: usize,
    pub max_drinks: Option<usize>,
    pub deck_size: Option<usize>,
    pub weeks_to_exam: Option<u32>,
    pub next_is_oikomi: bool,
    pub next_is_exam: bool,
    /// Per-stat parameter bonus % on lesson gains (idol growth + support cards). Default: the idol's growth.
    #[serde(default)]
    pub growth_pct: Option<StatMap>,
    /// Per-stat chance that a lesson of that stat is SP. Default [`STAT_PLAN_DEFAULT_SP_RATE`].
    #[serde(default)]
    pub sp_rate: Option<StatMap>,
    /// `+N` on every Legend lesson's PERFECT (Challenge P-items). Default: read off a lesson option's
    /// `expected_gain` minus the master PERFECT, else 0.
    #[serde(default)]
    pub lesson_limit_up: Option<f64>,
    /// Expected rival multiplier at the midterm / final. Default [`STAT_PLAN_RIVAL_MULT_MIDTERM`] /
    /// [`STAT_PLAN_RIVAL_MULT_FINAL`] (the three Challenge P-items).
    #[serde(default)]
    pub rival_mult_midterm: Option<f64>,
    #[serde(default)]
    pub rival_mult_final: Option<f64>,
}

/// One candidate weekly schedule option (structured or raw label string).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct WeekOptionInput {
    #[serde(default)]
    pub raw_label: Option<String>,
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub stat: Option<String>,
    #[serde(default)]
    pub sp: bool,
    #[serde(default)]
    pub stamina_cost: Option<i32>,
    #[serde(default)]
    pub expected_gain: Option<f64>,
}

/// One scored weekly schedule option.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WeekActionScore {
    pub option_index: usize,
    pub kind: String,
    pub stat: Option<String>,
    pub sp: bool,
    pub score: f64,
    pub reason: String,
}

/// Recommended weekly schedule action with full ranked breakdown.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WeekRecommendation {
    pub best_index: usize,
    pub kind: String,
    pub stat: Option<String>,
    pub score: f64,
    pub reason: String,
    pub ranked: Vec<WeekActionScore>,
}

const STAT_ALIASES: &[(&str, &str)] = &[
    ("ボーカルレッスン", "vo"),
    ("ボーカル", "vo"),
    ("voレッスン", "vo"),
    ("vocal", "vo"),
    ("vo", "vo"),
    ("ダンスレッスン", "da"),
    ("ダンス", "da"),
    ("daレッスン", "da"),
    ("dance", "da"),
    ("da", "da"),
    ("ビジュアルレッスン", "vi"),
    ("ビジュアル", "vi"),
    ("viレッスン", "vi"),
    ("visual", "vi"),
    ("vi", "vi"),
];

fn lookup_stat_exact(raw: &str) -> Option<&'static str> {
    let trimmed = raw.trim();
    let low = trimmed.to_lowercase();
    for &(alias, canonical) in STAT_ALIASES {
        if low == alias || trimmed == alias {
            return Some(canonical);
        }
    }
    None
}

fn find_stat_alias(raw: &str, low: &str) -> Option<&'static str> {
    for &(alias, canonical) in STAT_ALIASES {
        if low.contains(alias) || raw.contains(alias) {
            return Some(canonical);
        }
    }
    None
}

fn parse_week_option(opt: &WeekOptionInput) -> (String, Option<String>, bool, Option<i32>, Option<f64>) {
    if let Some(ref raw_label) = opt.raw_label {
        let raw = raw_label.trim();
        let low = raw.to_lowercase();
        let sp = opt.sp || low.contains("sp") || raw.contains("ＳＰ");
        let stat = opt
            .stat
            .as_deref()
            .and_then(lookup_stat_exact)
            .or_else(|| find_stat_alias(raw, &low))
            .map(|s| s.to_string());
        if raw.contains("休む") || low == "rest" {
            return ("rest".into(), None, false, Some(0), None);
        }
        if matches!(low.as_str(), "special_guidance" | "特別指導" | "特别指導") {
            return ("special_guidance".into(), None, false, Some(0), None);
        }
        if raw.contains("相談") || low == "consult" || low == "shop" {
            return ("consult".into(), None, false, Some(0), None);
        }
        if raw.contains("活動支給") || low == "allowance" {
            return ("allowance".into(), None, false, Some(0), None);
        }
        if raw.contains("おでかけ") || low == "outing" {
            return ("outing".into(), None, false, Some(0), None);
        }
        if raw.contains("追い込み") || raw.contains("おいこみ") || low.starts_with("oikomi") {
            return ("oikomi".into(), stat, false, Some(0), None);
        }
        if raw.contains("授業") || low == "class" {
            return ("class".into(), stat, false, Some(4), None);
        }
        if stat.is_some() || raw.contains("レッスン") || low.contains("lesson") {
            return ("lesson".into(), stat, sp, Some(if sp { 8 } else { 7 }), None);
        }
        return (low, stat, sp, opt.stamina_cost, opt.expected_gain);
    }

    let raw_kind = opt.kind.as_deref().unwrap_or("").trim();
    let low = raw_kind.to_lowercase();
    if matches!(low.as_str(), "special_guidance" | "特別指導" | "特别指導") {
        return ("special_guidance".into(), None, false, Some(0), None);
    }
    let sp = opt.sp || low.contains("sp") || raw_kind.contains("ＳＰ");
    let stat = opt
        .stat
        .as_deref()
        .and_then(lookup_stat_exact)
        .or_else(|| find_stat_alias(raw_kind, &low))
        .map(|s| s.to_string());

    let kind = if low == "rest" || low == "休む" || raw_kind.contains("休む") {
        "rest".to_string()
    } else if matches!(low.as_str(), "consult" | "shop" | "相談") || raw_kind.contains("相談") {
        "consult".to_string()
    } else if matches!(low.as_str(), "allowance" | "活動支給") || raw_kind.contains("活動支給") {
        "allowance".to_string()
    } else if matches!(low.as_str(), "outing" | "おでかけ") || raw_kind.contains("おでかけ") {
        "outing".to_string()
    } else if matches!(low.as_str(), "oikomi" | "追い込み" | "追い込みレッスン" | "おいこみ")
        || raw_kind.contains("追い込み")
        || raw_kind.contains("おいこみ")
    {
        "oikomi".to_string()
    } else if matches!(low.as_str(), "class" | "授業") || raw_kind.contains("授業") {
        "class".to_string()
    } else if matches!(low.as_str(), "lesson" | "sp_lesson" | "レッスン" | "spレッスン")
        || raw_kind.contains("レッスン")
        || stat.is_some()
    {
        "lesson".to_string()
    } else if low.is_empty() {
        "unknown".to_string()
    } else {
        low
    };

    let stamina_cost = opt.stamina_cost.or(match kind.as_str() {
        "rest" | "consult" | "allowance" | "outing" => Some(0),
        "class" => Some(4),
        "lesson" => Some(if sp { 8 } else { 7 }),
        _ => None,
    });
    (kind, stat, sp, stamina_cost, opt.expected_gain)
}

/// Dynamic expected-`評価値` marginal value of 1 HP at `week` in 定期公演『初』 レジェンド
/// (or generic `total_weeks`/`midterm_week` runs).
///
/// Accounts for:
/// - **Pre-Midterm (W1..9):** remaining pre-W10 HP drains (`W6 class: 6 HP`, `W7 lesson: ~14 HP`,
///   `W4 lesson: ~12 HP`, `W1/W2 class: 5 HP`) and the W10 pre-exam `+floor(0.70 * max_stamina)`
///   heal cap (so excess HP above `max_stamina - floor(0.70 * max_stamina)` immediately before
///   W10 has near-zero marginal value).
/// - **W10 Midterm:** zero post-Midterm recovery and W11–W16 HP budget (~53 HP).
/// - **Post-Midterm (W11..17):** remaining W12–W16 HP budget with zero recovery weeks after W13,
///   plus the W18 pre-exam `+floor(0.70 * max_stamina)` heal cap after W16.
/// - **W18 Final:** `0.0` (spend 100% of HP).
// POLICY[WEEK-02] See docs/decision-policy.md.
pub fn marginal_hp_eval(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    stamina: i32,
    max_stamina: i32,
    rests_left: i32,
) -> f64 {
    let max_hp = max_stamina.max(1);
    let hp = stamina.clamp(0, max_hp);
    let tw = total_weeks.max(2);
    let mw = midterm_week.clamp(2, tw - 1);
    let rests = rests_left.max(0);

    if week >= tw {
        return 0.0;
    }

    let pre_exam_heal = ((max_hp as f64) * 0.70).floor() as i32;
    let free_cap = (max_hp - pre_exam_heal).max(0);
    let rest_scarcity = match rests {
        0 => 1.35,
        1 => 1.12,
        _ => 1.0,
    };

    if week < mw {
        let rem_to_mid = mw - week;
        if rem_to_mid <= 2 {
            // W8..W9: 0 HP drain before W10; excess HP above `free_cap` is erased by W10 +70% heal.
            if hp >= free_cap {
                return 0.5;
            }
            let deficit_frac = (free_cap - hp) as f64 / free_cap.max(1) as f64;
            return round2((10.0 + 8.0 * deficit_frac) * rest_scarcity);
        }
        if rem_to_mid == 3 {
            // W7 lesson (~14 HP spend), then 0 drain before W10.
            let comfort = free_cap + 14;
            if hp >= comfort {
                let excess = (hp - comfort) as f64 / (max_hp - comfort).max(1) as f64;
                return round2((6.0 - 4.0 * excess).max(1.5));
            }
            if hp <= free_cap {
                return round2(
                    (26.0 + 8.0 * ((free_cap - hp) as f64 / free_cap.max(1) as f64))
                        * rest_scarcity,
                );
            }
            let frac = (comfort - hp) as f64 / 14.0;
            return round2((8.0 + 18.0 * frac) * rest_scarcity);
        }

        // W1..W6: remaining pre-W10 HP needs (W6 class: 6 HP, W7 lesson: ~14 HP).
        let rem_drain = if mw == 10 {
            match week {
                ..=1 => 42.0,
                2 => 37.0,
                3 => 32.0,
                4 | 5 => 20.0,
                _ => 14.0,
            }
        } else {
            (rem_to_mid - 2).max(1) as f64 * 6.0
        };
        let target_hp = (rem_drain + 0.5 * free_cap as f64).min(max_hp as f64);
        if hp as f64 >= target_hp {
            let excess = (hp as f64 - target_hp) / (max_hp as f64 - target_hp).max(1.0);
            return round2((10.0 - 4.0 * excess).max(4.0));
        }
        let deficit = (target_hp - hp as f64) / target_hp.max(1.0);
        let base = if week == mw - 4 || week == mw - 5 {
            14.0 + 32.0 * deficit
        } else {
            12.0 + 24.0 * deficit
        };
        return round2((base * rest_scarcity).min(55.0));
    }

    if week == mw {
        // W10 Midterm: zero post-Midterm recovery; W11..W16 budget is ~53 HP.
        let low_frac = ((26 - hp).max(0) as f64 / 26.0).clamp(0.0, 1.0);
        let v = (20.0 + 14.0 * low_frac) * rest_scarcity;
        return round2(v.min(44.0));
    }

    // Post-Midterm (W11..W17)
    let rem_to_final = tw - week;
    if rem_to_final <= 1 {
        // W17: 0 HP drain before W18 Final (+70% pre-exam heal).
        if hp >= free_cap {
            return 0.5;
        }
        let deficit_frac = (free_cap - hp) as f64 / free_cap.max(1) as f64;
        return round2(5.0 + 7.0 * deficit_frac);
    }
    if rem_to_final == 2 {
        // W16 lesson: 0 drain after W16 before W18 (+70% pre-exam heal).
        let comfort = free_cap + 12;
        if hp >= comfort {
            return 3.0;
        }
        if hp <= free_cap {
            return round2(16.0 + 6.0 * ((free_cap - hp) as f64 / free_cap.max(1) as f64));
        }
        let frac = (comfort - hp) as f64 / 12.0;
        return round2(4.0 + 12.0 * frac);
    }

    // W11..W15: remaining drains (W12 ~15 + W14 ~17 + W15 class 8 + W16 ~15 = 55 HP).
    let (rem_drain, has_recovery_ahead) = if tw == 18 && mw == 10 {
        match week {
            11 => (55.0, true),
            12 => (40.0, true),
            13 => (40.0, false),
            14 => (23.0, false),
            _ => (15.0, false),
        }
    } else {
        let rem = (rem_to_final - 2).max(1) as f64 * 11.0;
        (rem, rem_to_final >= 6)
    };

    let expected_future_heal = if has_recovery_ahead && rests > 0 {
        (max_hp as f64 * 0.60).floor()
    } else {
        0.0
    };
    let effective_need = (rem_drain - expected_future_heal + 0.5 * free_cap as f64)
        .clamp(16.0, max_hp as f64);

    if hp as f64 >= effective_need {
        let excess = (hp as f64 - effective_need) / (max_hp as f64 - effective_need).max(1.0);
        let floor_v = if has_recovery_ahead { 12.0 } else { 15.0 };
        return round2((22.0 - 8.0 * excess).max(floor_v));
    }

    let deficit = (effective_need - hp as f64) / effective_need.max(1.0);
    let urgency = if has_recovery_ahead {
        22.0 + 22.0 * deficit
    } else {
        26.0 + 28.0 * deficit
    };
    round2((urgency * rest_scarcity).min(60.0))
}

/// Integrated expected-`評価値` of recovering `heal_amount` HP starting from `stamina`.
fn hp_recovery_eval(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    stamina: i32,
    max_stamina: i32,
    rests_left: i32,
    heal_amount: i32,
) -> f64 {
    let max_hp = max_stamina.max(1);
    let start_hp = stamina.clamp(0, max_hp);
    let end_hp = (start_hp + heal_amount.max(0)).min(max_hp);
    let gained = (end_hp - start_hp).max(0);
    if gained == 0 {
        return 0.0;
    }
    let steps = 4;
    let mut sum = 0.0;
    for k in 0..steps {
        let frac = (k as f64 + 0.5) / steps as f64;
        let sample_hp = (start_hp as f64 + frac * gained as f64).round() as i32;
        sum += marginal_hp_eval(week, total_weeks, midterm_week, sample_hp, max_hp, rests_left);
    }
    (gained as f64) * (sum / steps as f64)
}

/// Scale `ExamSpec::rivals` by `rival_mult` into `(lo, hi)` score bands for [`ScoreCurve`].
pub fn exam_rival_bands(ex: &crate::master::ExamSpec, rival_mult: f64) -> Vec<(i64, i64)> {
    let m = if rival_mult.is_finite() && rival_mult > 0.0 {
        rival_mult
    } else {
        1.0
    };
    ex.rivals
        .iter()
        .map(|r| {
            let lo = ((r.min as f64) * m).round() as i64;
            let hi = ((r.max as f64) * m).round() as i64;
            (lo.max(0), hi.max(lo).max(0))
        })
        .collect()
}

/// Piecewise continuation `E[Eval]` of surviving HP after a lesson at `week`.
///
/// Returns `(hp_free_cap, hp_eval_below_cap, hp_eval_above_cap)` derived from
/// `marginal_hp_eval(week + 1, ...)` and the pre-exam `+70%` heal cap:
/// - Immediately before an exam (W7..W9 before Midterm; W16..W17 before Final), HP above
///   `max_stamina - floor(0.70 * max_stamina)` is completely erased by the pre-exam heal
///   (`hp_eval_above_cap = 0.0`), while HP below `free_cap` carries modest exam-entry value.
/// - Earlier lesson weeks (W3, W4, W12, W14) value surviving HP up to the remaining-drain
///   cushion (`hp_eval_below_cap`) for rest avoidance & survival without ever overriding PERFECT.
pub fn lesson_hp_continuation(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    max_stamina: i32,
    rests_left: i32,
) -> (i32, f64, f64) {
    let max_hp = max_stamina.max(1);
    let tw = total_weeks.max(2);
    let mw = midterm_week.clamp(2, tw - 1);
    let w_next = (week + 1).min(tw);
    if w_next >= tw {
        return (0, 0.0, 0.0);
    }
    let pre_exam_heal = ((max_hp as f64) * 0.70).floor() as i32;
    let free_cap = (max_hp - pre_exam_heal).max(0);
    let low_sample = (free_cap / 2).max(1);

    if week < mw && mw - week <= 3 {
        // W7..W9: 0 HP drain before W10 (+70% heal erases HP above `free_cap`).
        let below = round2(
            (0.06 * marginal_hp_eval(w_next, tw, mw, low_sample, max_hp, rests_left))
                .clamp(0.4, 1.2),
        );
        return (free_cap, below, 0.0);
    }
    if week > mw && tw - week <= 2 {
        // W16..W17: 0 HP drain before W18 (+70% heal erases HP above `free_cap`).
        let below = round2(
            (0.06 * marginal_hp_eval(w_next, tw, mw, low_sample, max_hp, rests_left))
                .clamp(0.3, 1.0),
        );
        return (free_cap, below, 0.0);
    }

    // Earlier lesson weeks: price only the low-HP survival buffer (`free_cap`..`14`), with
    // `0.0` marginal HP value at healthy HP so high-cost Sense cards never trade away a
    // PERFECT clear (+300–900 Eval) to hoard HP that W5/W8/W13 outing/rest recovers cheaply.
    let cap = if tw == 18 && mw == 10 && week >= 14 {
        16.min(max_hp).max(free_cap) // W14: W15 class (-8) + W16 entry buffer
    } else {
        12.min(max_hp).max(free_cap)
    };
    let below_hp = (cap / 2).max(1);
    let (scale_lo, max_lo) = if tw == 18 && mw == 10 && week >= 14 {
        (0.04, 1.8)
    } else {
        (0.03, 1.2)
    };
    let below = round2(
        (scale_lo * marginal_hp_eval(w_next, tw, mw, below_hp, max_hp, rests_left))
            .clamp(0.4, max_lo),
    );
    (cap, below, 0.0)
}

/// Exact per-stat capped gain vector `[d_vo, d_da, d_vi]` for one lesson earning `raw_gain` raw
/// points with optional `equal_all_three` overflow split past `clear_score`.
fn lesson_stat_gain_vec(
    stats: [f64; 3],
    growth_mult: [f64; 3],
    stat_cap: f64,
    trained: usize,
    clear_score: i64,
    overflow_split: bool,
    raw_gain: i64,
) -> [f64; 3] {
    let raw = raw_gain.max(0);
    let overflow = if overflow_split {
        (raw - clear_score.max(0)).max(0)
    } else {
        0
    };
    let share = overflow / 3;
    let cap = stat_cap.max(1.0);
    let mut out = [0.0; 3];
    for i in 0..3 {
        let base = if i == trained.min(2) {
            raw - overflow + share
        } else {
            share
        };
        let g = (base as f64) * growth_mult[i].max(0.0);
        let before = stats[i].clamp(0.0, cap);
        let after = (stats[i] + g).clamp(0.0, cap);
        out[i] = (after - before).max(0.0);
    }
    out
}

/// Full `E[Eval]` value of lesson stat gains: direct `2.1 * capped_stat_gain` PLUS exam-multiplier
/// marginal `E[Eval]` (exact via `StatPlanner` when supplied, or smooth Legend multiplier lift
/// when no master/planner is available).
fn lesson_stat_eval_gain(
    week: i32,
    midterm_week: i32,
    stats: [f64; 3],
    growth_mult: [f64; 3],
    stat_cap: f64,
    trained: usize,
    clear_score: i64,
    overflow_split: bool,
    raw_gain: i64,
    planner: Option<(&StatPlanner, f64)>,
) -> f64 {
    let gain = lesson_stat_gain_vec(
        stats,
        growth_mult,
        stat_cap,
        trained,
        clear_score,
        overflow_split,
        raw_gain,
    );
    let direct = 2.1 * (gain[0] + gain[1] + gain[2]);
    if let Some((sp, base_j)) = planner {
        return (sp.value_after(stats, gain) - base_j).max(direct);
    }
    // Analytical Legend exam-multiplier lift when `StatPlanner` is unavailable:
    // +1 stat boosts Final (and pre-midterm, Midterm) turn multipliers, tapering near `stat_cap`.
    let cap = stat_cap.max(1.0);
    let base_mult_lift = if week < midterm_week { 1.6 } else { 1.2 };
    let mut exam_lift = 0.0;
    for i in 0..3 {
        if gain[i] > 0.0 {
            let mid_stat = (stats[i] + 0.5 * gain[i]).clamp(0.0, cap);
            let taper = (1.0 - 0.5 * (mid_stat / cap)).max(0.25);
            exam_lift += gain[i] * base_mult_lift * taper;
        }
    }
    direct + exam_lift
}

fn default_lesson_targets_for_week(week: i32, midterm_week: i32) -> (i64, i64) {
    if week <= 3 {
        (60, 120)
    } else if week <= 5 {
        (110, 220)
    } else if week <= midterm_week {
        (200, 350)
    } else if week <= 13 {
        (300, 550)
    } else if week <= 15 {
        (380, 680)
    } else {
        (455, 800)
    }
}

/// Build a unified `E[Eval]` [`BattleUtility`] for a produce lesson using full `E[Eval]` stat
/// gains (direct `2.1 * capped_stat_gain` at `LEGEND_STAT_CAP = 3000` plus exam-multiplier
/// continuation from `planner` when supplied, zero marginal value for overkill past
/// `perfect_score`), piecewise HP continuation value, and true `E[Eval]` drink carry-over pricing.
#[allow(clippy::too_many_arguments)]
pub fn battle_utility_for_lesson_with_planner(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    max_stamina: i32,
    rests_left: i32,
    clear_score: Option<i64>,
    perfect_score: Option<i64>,
    stats: Option<[f64; 3]>,
    growth_mult: Option<[f64; 3]>,
    stat_cap: Option<i32>,
    lesson_stat: Option<usize>,
    overflow_split: bool,
    planner: Option<&StatPlanner>,
) -> BattleUtility {
    let tw = total_weeks.max(2);
    let mw = midterm_week.clamp(2, tw - 1);
    let (def_c, def_p) = default_lesson_targets_for_week(week, mw);
    let c = clear_score.filter(|&v| v > 0).unwrap_or(def_c);
    let p = perfect_score.filter(|&v| v > 0).unwrap_or(def_p.max(c));
    let cur_stats = stats.unwrap_or([0.0, 0.0, 0.0]);
    let growth = growth_mult.unwrap_or([1.0, 1.0, 1.0]);
    let cap = stat_cap.unwrap_or(LEGEND_STAT_CAP).max(1) as f64;
    let trained = lesson_stat.unwrap_or(0).min(2);
    let planner_base = planner.map(|sp| (sp, sp.value(cur_stats)));

    let eval_delta_clear = lesson_stat_eval_gain(
        week,
        mw,
        cur_stats,
        growth,
        cap,
        trained,
        c,
        overflow_split,
        c,
        planner_base,
    );
    let eval_delta_perfect = lesson_stat_eval_gain(
        week,
        mw,
        cur_stats,
        growth,
        cap,
        trained,
        c,
        overflow_split,
        p,
        planner_base,
    );
    let fail_half_eval = lesson_stat_eval_gain(
        week,
        mw,
        cur_stats,
        growth,
        cap,
        trained,
        c,
        false,
        (c / 2).max(1),
        planner_base,
    );
    let eval_fail_slope = if c > 0 {
        fail_half_eval / c as f64
    } else {
        1.05
    };
    let (hp_free_cap, hp_eval_below_cap, hp_eval_above_cap) =
        lesson_hp_continuation(week, tw, mw, max_stamina, rests_left);
    // Realistic E[Eval] fallback per bottle when `drink_values` forecast is unavailable.
    let default_drink_eval = if week > mw { 260.0 } else { 180.0 };

    let lesson_eval = gk_exam::state::LessonUtility {
        eval_delta_clear,
        eval_delta_perfect,
        eval_fail_slope,
        hp_free_cap,
        hp_eval_below_cap,
        hp_eval_above_cap,
        default_drink_eval,
        drink_exam_values: Vec::new(),
        refill_values: Vec::new(),
        drink_capacity: DEFAULT_MAX_DRINK_SLOTS,
    };
    BattleUtility {
        hp_weight: hp_eval_below_cap,
        drink_weight: default_drink_eval,
        drink_values: None,
        score_curve: ScoreCurve::Linear,
        clear_bonus: eval_delta_perfect,
        lesson_eval: Some(lesson_eval),
    }
}

/// Build a unified `E[Eval]` [`BattleUtility`] for a produce lesson without an explicit
/// [`StatPlanner`] (uses direct `2.1 * capped_stat_gain` plus analytical exam-multiplier lift).
#[allow(clippy::too_many_arguments)]
pub fn battle_utility_for_lesson(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    max_stamina: i32,
    rests_left: i32,
    clear_score: Option<i64>,
    perfect_score: Option<i64>,
    stats: Option<[f64; 3]>,
    growth_mult: Option<[f64; 3]>,
    stat_cap: Option<i32>,
    lesson_stat: Option<usize>,
    overflow_split: bool,
) -> BattleUtility {
    battle_utility_for_lesson_with_planner(
        week,
        total_weeks,
        midterm_week,
        max_stamina,
        rests_left,
        clear_score,
        perfect_score,
        stats,
        growth_mult,
        stat_cap,
        lesson_stat,
        overflow_split,
        None,
    )
}

/// Build a rival-aware multi-tier [`BattleUtility`] for W10 Midterm or W18 Final Exam in `E[Eval]`.
pub fn battle_utility_for_exam(
    week: i32,
    total_weeks: i32,
    rivals: &[(i64, i64)],
    fail_score: i64,
    clear_bonus: Option<f64>,
) -> BattleUtility {
    let tw = total_weeks.max(2);
    if week >= tw {
        let score_curve = if !rivals.is_empty() {
            ScoreCurve::legend_final_for_rivals(rivals)
        } else if fail_score > 0 {
            let r3 = fail_score;
            let r2 = ((r3 as f64) * 1.90).round() as i64;
            let r1 = ((r3 as f64) * 2.90).round() as i64;
            ScoreCurve::legend_final_with_thresholds(r3, r2, r1)
        } else {
            ScoreCurve::legend_final()
        };
        return BattleUtility {
            hp_weight: 0.0,
            drink_weight: 0.0,
            drink_values: None,
            score_curve,
            clear_bonus: clear_bonus.unwrap_or(0.0),
            lesson_eval: None,
        };
    }
    let score_curve = if !rivals.is_empty() {
        ScoreCurve::legend_midterm_for_rivals(
            rivals,
            gk_exam::state::LEGEND_MIDTERM_PASS_CONTINUATION,
        )
    } else {
        ScoreCurve::legend_midterm(fail_score.max(0))
    };
    // Pass continuation + 1st/2nd/3rd stat bonuses are embedded inside `score_curve` whenever
    // rivals or a positive `fail_score` are provided; avoid double-counting via `clear_bonus`.
    let default_clear = if !rivals.is_empty() || fail_score > 0 {
        0.0
    } else {
        504.0
    };
    BattleUtility {
        hp_weight: 0.0,
        drink_weight: 0.0,
        drink_values: None,
        score_curve,
        clear_bonus: clear_bonus.unwrap_or(default_clear),
        lesson_eval: None,
    }
}

/// Build a week-aware [`BattleUtility`] for produce lessons, W10 Midterm, or W18 Final exams.
#[allow(clippy::too_many_arguments)]
// POLICY[PICK-07] See docs/decision-policy.md.
pub fn battle_utility_for_week(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    is_lesson: bool,
    stamina: i32,
    max_stamina: i32,
    rests_left: i32,
    fail_score: i64,
    clear_bonus: Option<f64>,
) -> BattleUtility {
    let _ = stamina;
    if is_lesson {
        return battle_utility_for_lesson(
            week,
            total_weeks,
            midterm_week,
            max_stamina,
            rests_left,
            None,
            None,
            None,
            None,
            None,
            None,
            true,
        );
    }
    battle_utility_for_exam(week, total_weeks, &[], fail_score, clear_bonus)
}

// ───────────────────────────── stat value planner ─────────────────────────────

/// Median exam score per unit of Σ_turns multiplier (`score ≈ K · Σ_t mult(type_t)`) at the 初 Legend midterm.
///
/// Fitted on `produce_sim --runs 50 --deals 8 --seed 42` on `293f5f9` (masterdata offer model; `q_v2.npz`,
/// 128 exam rollouts, both stat rules): default preset 246–263, agitato-live 308–320; this is the pooled
/// median. Weighting later turns more (the score ramps up) fits no better than every turn alike.
// POLICY[WEEK-03] See docs/decision-policy.md.
pub const STAT_PLAN_MIDTERM_K: f64 = 280.0;
/// Median final score per unit of Σ_turns multiplier; same fit as [`STAT_PLAN_MIDTERM_K`] (default 679–742,
/// agitato-live 867–898).
pub const STAT_PLAN_FINAL_K: f64 = 800.0;
/// ln(score / (K · Σ mult)) of the emulator's midterms: the means of 32 equal-count bins of 800 midterms
/// (`293f5f9`, default and agitato-live presets, both stat rules, seeds 42 ×50 and 1000 ×150; each arm's median
/// removed). The left tail is fatter than a log-normal's (3 % score under 0.28 × the median: weak decks and
/// draws), and that tail is what fails a midterm.
pub const STAT_PLAN_MIDTERM_RESIDUALS: [f64; 32] = [
    -1.461, -0.979, -0.753, -0.641, -0.548, -0.477, -0.416, -0.358, -0.308, -0.265, -0.218, -0.180, -0.129,
    -0.077, -0.039, -0.012, 0.013, 0.058, 0.102, 0.144, 0.179, 0.212, 0.256, 0.301, 0.342, 0.388, 0.430, 0.485,
    0.541, 0.616, 0.712, 0.963,
];
/// The same for the 793 finals of those runs.
pub const STAT_PLAN_FINAL_RESIDUALS: [f64; 32] = [
    -1.090, -0.820, -0.668, -0.569, -0.502, -0.417, -0.362, -0.310, -0.261, -0.217, -0.168, -0.129, -0.100,
    -0.076, -0.043, -0.012, 0.011, 0.042, 0.070, 0.098, 0.130, 0.160, 0.187, 0.221, 0.262, 0.310, 0.358, 0.405,
    0.442, 0.495, 0.581, 0.761,
];
/// Expected rival multiplier at the midterm with the three Challenge P-items (emulator mean 1.67× on `293f5f9`).
pub const STAT_PLAN_RIVAL_MULT_MIDTERM: f64 = 1.67;
/// Expected rival multiplier at the final with the three Challenge P-items (emulator mean 2.01×).
pub const STAT_PLAN_RIVAL_MULT_FINAL: f64 = 2.01;
/// SP lesson chance per stat when the caller gives none (base 25 % + a typical loadout's SP-rate cards).
pub const STAT_PLAN_DEFAULT_SP_RATE: f64 = 0.5;
/// 授業 stat gain by event phase (early W1/W2, middle W6, final W15), as the emulator gives it.
const STAT_PLAN_CLASS_GAIN: [(&str, f64); 3] = [("early", 100.0), ("middle", 150.0), ("final", 200.0)];

/// One exam as the planner sees it: the score model `K · Σ_t mult(type_t) · e^{spread · r}` over the exam's
/// residuals `r` ([`STAT_PLAN_MIDTERM_RESIDUALS`], [`STAT_PLAN_FINAL_RESIDUALS`]), and the rivals.
#[derive(Debug, Clone)]
struct PlanExam {
    curve: Vec<[i32; 4]>,
    criteria: crate::master::StatInts,
    /// Turns of each type (Vo, Da, Vi) from the 審査基準 weights ([`exam_turns`]).
    turn_counts: [f64; 3],
    k: f64,
    /// Rival score ranges, already multiplied by the expected Challenge-item rival multiplier.
    rivals: Vec<(f64, f64)>,
    rank_threshold: u8,
    /// Score factors `e^{spread · r}`, equally likely.
    factors: [f64; 32],
}

impl PlanExam {
    fn new(
        spec: &crate::master::ExamSpec,
        k: f64,
        rival_mult: f64,
        residuals: &[f64; 32],
        spread: f64,
    ) -> Option<Self> {
        if spec.curve.is_empty() {
            return None;
        }
        let mut counts = [0.0; 3];
        for t in exam_turns(spec.weights, spec.turns as usize) {
            match t {
                TurnType::Vo => counts[0] += 1.0,
                TurnType::Da => counts[1] += 1.0,
                TurnType::Vi => counts[2] += 1.0,
            }
        }
        Some(Self {
            curve: spec.curve.clone(),
            criteria: spec.criteria,
            turn_counts: counts,
            k,
            rivals: spec
                .rivals
                .iter()
                .map(|r| (r.min as f64 * rival_mult, r.max as f64 * rival_mult))
                .collect(),
            rank_threshold: spec.rank_threshold.clamp(1, 255) as u8,
            factors: residuals.map(|r| (spread.max(0.0) * r).exp()),
        })
    }

    /// Σ_t mult(type_t) at `stats` (the game's HUD multipliers, shortfall factor included).
    fn mult_sum(&self, stats: [f64; 3]) -> f64 {
        let m = crate::master::exam_score_mults(&self.curve, self.criteria, stats[0], stats[1], stats[2]);
        self.turn_counts[0] * m.vo + self.turn_counts[1] * m.da + self.turn_counts[2] * m.vi
    }

    /// P(rank = 1 + i) for a score `x` against independent uniform rivals.
    fn rank_probs(&self, x: f64) -> [f64; 8] {
        let mut dist = [0.0; 8];
        dist[0] = 1.0;
        for &(lo, hi) in self.rivals.iter().take(7) {
            let beat = if hi <= lo {
                if lo > x { 1.0 } else { 0.0 }
            } else {
                ((hi - x) / (hi - lo)).clamp(0.0, 1.0)
            };
            for i in (0..8).rev() {
                let stay = dist[i] * (1.0 - beat);
                let from = if i > 0 { dist[i - 1] * beat } else { 0.0 };
                dist[i] = stay + from;
            }
        }
        dist
    }
}

/// Expected 評価値 of a 初 Legend produce as a function of the stats, for the weekly stat choice.
///
/// `J(stats)` = the best expected final 評価値 over every way to spend the remaining schedule's stat gains
/// (each future レジェンドレッスン to one stat, at its SP chance; 授業 to one of the two top-criterion stats; gains
/// past the 3000 cap are lost),
/// where 評価値 = 2.1 × Σ min(stat, 3000) after the exam rank bonuses + the midterm and final score curves +
/// the final rank bonus. Each exam score is `K · Σ_t mult(type_t)` with the game's multipliers
/// ([`crate::master::exam_score_mults`]: curve, shortfall factor below the 審査基準, ×1.5), the exam's turn
/// counts ([`exam_turns`]) and a log-normal spread; rank comes from the rivals (uniform in their master
/// range × the Challenge-item multiplier). A failed midterm ends the run (2.1 × stats + 0.22 × score).
#[derive(Debug, Clone)]
pub struct StatPlanner {
    cap: f64,
    growth: [f64; 3],
    pre: Vec<Vec<[f64; 3]>>,
    post: Vec<Vec<[f64; 3]>>,
    mid: Option<PlanExam>,
    fin: PlanExam,
}

/// Inputs to [`StatPlanner::new`] beyond the master.
#[derive(Debug, Clone, Copy)]
pub struct StatPlanInputs {
    pub week: u32,
    pub cap: f64,
    /// Per-stat parameter bonus % (idol growth + support cards) applied to every lesson / class gain.
    pub growth_pct: StatMap,
    /// Per-stat chance that a future lesson of that stat is SP.
    pub sp_rate: StatMap,
    /// `+N` on every Legend lesson's PERFECT (Challenge P-items).
    pub lesson_limit_up: f64,
    pub rival_mult_midterm: f64,
    pub rival_mult_final: f64,
    pub midterm_k: f64,
    pub final_k: f64,
    /// Scale on the score residuals (1 = the emulator's spread).
    pub score_spread: f64,
}

impl StatPlanner {
    /// Build the planner for the weeks after `inputs.week`, or `None` without the exam master data.
    pub fn new(master: &ProduceMaster, idol: Option<&str>, inputs: StatPlanInputs) -> Option<Self> {
        let fin_spec = master.exam_spec("final", idol, None, None)?;
        let fin = PlanExam::new(
            &fin_spec,
            inputs.final_k,
            inputs.rival_mult_final,
            &STAT_PLAN_FINAL_RESIDUALS,
            inputs.score_spread,
        )?;
        let mid_week = master.midterm_week();
        let final_week = master.final_week();
        let mid = if inputs.week < mid_week {
            let spec = master.exam_spec("midterm", idol, None, None)?;
            Some(PlanExam::new(
                &spec,
                inputs.midterm_k,
                inputs.rival_mult_midterm,
                &STAT_PLAN_MIDTERM_RESIDUALS,
                inputs.score_spread,
            )?)
        } else {
            None
        };
        let w = fin_spec.weights.as_array();
        let mut order = [0usize, 1, 2];
        order.sort_by(|&a, &b| w[b].total_cmp(&w[a]).then_with(|| a.cmp(&b)));
        let growth = [
            1.0 + inputs.growth_pct.vo / 100.0,
            1.0 + inputs.growth_pct.da / 100.0,
            1.0 + inputs.growth_pct.vi / 100.0,
        ];
        let sp = inputs.sp_rate.as_array();
        let mut pre = Vec::new();
        let mut post = Vec::new();
        for wk in (inputs.week + 1)..final_week {
            let Some(sched) = master.week_schedule(wk) else { continue };
            let mut alts: Vec<[f64; 3]> = Vec::new();
            if sched.lesson_tier.is_some() {
                let normal = master.lesson_spec(Some(wk), false, None, None);
                let spl = master.lesson_spec(Some(wk), true, None, None);
                for s in 0..3 {
                    let p = sp[s].clamp(0.0, 1.0);
                    let mut v = [0.0; 3];
                    for (spec, pw) in [(normal.as_ref(), 1.0 - p), (spl.as_ref(), p)] {
                        if let Some(ls) = spec {
                            let g = lesson_gain_vector(ls, s, ls.perfect_score as f64 + inputs.lesson_limit_up);
                            for t in 0..3 {
                                v[t] += pw * g[t];
                            }
                        }
                    }
                    alts.push(v);
                }
            } else if sched.steps.iter().any(|s| s == "school") {
                let phase = sched.event_phase.as_deref().unwrap_or("early");
                let gain = STAT_PLAN_CLASS_GAIN
                    .iter()
                    .find(|(p, _)| *p == phase)
                    .map(|&(_, g)| g)
                    .unwrap_or(100.0);
                for &s in &order[..2] {
                    let mut v = [0.0; 3];
                    v[s] = gain;
                    alts.push(v);
                }
            }
            if alts.is_empty() {
                continue;
            }
            for v in alts.iter_mut() {
                for t in 0..3 {
                    v[t] *= growth[t];
                }
            }
            if wk < mid_week {
                pre.push(alts);
            } else {
                post.push(alts);
            }
        }
        Some(Self {
            cap: inputs.cap.max(1.0),
            growth,
            pre,
            post,
            mid,
            fin,
        })
    }

    /// Per-stat multiplier (1 + bonus %) the planner applies to raw lesson gains.
    pub fn growth(&self) -> [f64; 3] {
        self.growth
    }

    /// Gains clipped at the cap. The emulator lets a gain past 3000 overflow to the other stats; whether the
    /// game does is unconfirmed, so the planner never counts on it (the old rule's "avoid a capped stat").
    fn add_capped(&self, stats: [f64; 3], gain: [f64; 3]) -> [f64; 3] {
        let mut out = stats;
        for t in 0..3 {
            out[t] = (out[t] + gain[t]).min(self.cap.max(stats[t]));
        }
        out
    }

    fn stat_eval(&self, stats: [f64; 3]) -> f64 {
        2.1 * stats.iter().map(|&s| s.clamp(0.0, self.cap)).sum::<f64>()
    }

    /// Distinct sums of one alternative per event (the order of gains within a phase does not matter).
    fn sums(events: &[Vec<[f64; 3]>]) -> Vec<[f64; 3]> {
        let mut acc: Vec<[f64; 3]> = vec![[0.0; 3]];
        for alts in events {
            let mut next: Vec<[f64; 3]> = Vec::with_capacity(acc.len() * alts.len());
            for a in &acc {
                for v in alts {
                    let s = [a[0] + v[0], a[1] + v[1], a[2] + v[2]];
                    if !next
                        .iter()
                        .any(|n| (n[0] - s[0]).abs() < 0.5 && (n[1] - s[1]).abs() < 0.5 && (n[2] - s[2]).abs() < 0.5)
                    {
                        next.push(s);
                    }
                }
            }
            acc = next;
        }
        acc
    }

    /// Expected 評価値 of the final week onward at `stats` (pre-final stats; midterm part excluded).
    fn final_value(&self, stats: [f64; 3]) -> f64 {
        let base = self.fin.k * self.fin.mult_sum(stats);
        let w = 1.0 / self.fin.factors.len() as f64;
        let mut ev = 0.0;
        for &f in &self.fin.factors {
            let x = base * f;
            let ranks = self.fin.rank_probs(x);
            let mut v = crate::rating::final_eval_legend(x as i64) as f64;
            for (i, &p) in ranks.iter().enumerate() {
                if p <= 0.0 {
                    continue;
                }
                let rank = (i + 1) as u8;
                let b = crate::rating::final_rank_stat_bonus(rank) as f64;
                let after = self.add_capped(stats, [b, b, b]);
                v += p * (crate::rating::final_rank_bonus(rank) as f64 + self.stat_eval(after));
            }
            ev += w * v;
        }
        ev
    }

    /// `J(stats + gain)`, with each stat clipped at the cap.
    pub fn value_after(&self, stats: [f64; 3], gain: [f64; 3]) -> f64 {
        self.value(self.add_capped(stats, gain))
    }

    /// `J(stats)`: the best expected final 評価値 from `stats` over the remaining schedule.
    pub fn value(&self, stats: [f64; 3]) -> f64 {
        let post_sums = Self::sums(&self.post);
        let best_final = |s: [f64; 3]| -> f64 {
            post_sums
                .iter()
                .map(|g| self.final_value(self.add_capped(s, *g)))
                .fold(f64::NEG_INFINITY, f64::max)
        };
        let Some(mid) = self.mid.as_ref() else {
            return best_final(stats);
        };
        let mut best = f64::NEG_INFINITY;
        for g in Self::sums(&self.pre) {
            let s_mid = self.add_capped(stats, g);
            let base = mid.k * mid.mult_sum(s_mid);
            let (mut p_pass, mut mid_eval, mut fail_eval, mut bonus) = (0.0, 0.0, 0.0, 0.0);
            let w = 1.0 / mid.factors.len() as f64;
            for &f in &mid.factors {
                let x = base * f;
                let ranks = mid.rank_probs(x);
                for (i, &p) in ranks.iter().enumerate() {
                    let rank = (i + 1) as u8;
                    let pw = w * p;
                    if rank <= mid.rank_threshold {
                        p_pass += pw;
                        mid_eval += pw * crate::rating::midterm_eval_legend(x as i64, rank) as f64;
                        bonus += pw * crate::rating::midterm_rank_stat_bonus(rank) as f64;
                    } else {
                        fail_eval += pw * (self.stat_eval(s_mid) + 0.22 * x);
                    }
                }
            }
            let cont = if p_pass > 1e-9 {
                let b = bonus / p_pass;
                p_pass * best_final(self.add_capped(s_mid, [b, b, b]))
            } else {
                0.0
            };
            best = best.max(mid_eval + cont + fail_eval);
        }
        best
    }
}

/// Raw stat gain of one Legend lesson of stat `stat` scoring `score` (≤ PERFECT): the chosen stat gets the
/// clear score, the rest past clear is split in thirds over Vo/Da/Vi (`equal_all_three`).
fn lesson_gain_vector(ls: &crate::master::LessonSpec, stat: usize, score: f64) -> [f64; 3] {
    let clear = ls.clear_score as f64;
    let mut v = [0.0; 3];
    if ls.overflow_split == "equal_all_three" && score > clear {
        let third = ((score - clear) / 3.0).floor();
        v = [third; 3];
        v[stat] += clear;
    } else {
        v[stat] = score;
    }
    v
}

/// Inputs for dynamically calibrating `StatPlanner` exam power `K` from a real deck & loadout.
#[derive(Debug, Clone)]
pub(crate) struct ExamCalibrationInput<'a> {
    pub idol: &'a str,
    pub exam_kind: &'a str,
    pub week: u32,
    pub stats: [f64; 3],
    pub deck: &'a [String],
    pub drinks: &'a [String],
    pub items: Vec<Vec<Effect>>,
    pub custom_rules: BTreeMap<String, CardRule>,
    pub custom_instances: BTreeMap<usize, instances::InstanceRule>,
    pub stamina: i32,
    pub max_stamina: i32,
    pub deals: usize,
    pub seed0: u64,
    /// Per-decision battle search rollouts (`0` = fast 0-rollout `rollout_decks_coupled`,
    /// `>0` = real `play_searched_battle` with drinks and `BattleUtility`).
    pub search_rollouts: usize,
    /// Worker threads for `search_rollouts > 0` (clamped to `1..=deals`).
    pub workers: usize,
}

/// Result of probing a deck on an exam (`midterm` or `final`) to calibrate [`StatPlanner`].
#[derive(Debug, Clone)]
pub(crate) struct CalibratedExamK {
    /// Multiplier-normalized mean exam score (`mean_score / Σ_t mult_t`).
    pub k: f64,
    /// Empirical deal-to-deal log-spread relative to `STAT_PLAN_*_RESIDUALS` (clamped to `[0.25, 1.0]`).
    pub deal_spread: f64,
    /// Sorted simulated exam scores from the calibration probe (used for direct empirical W18 grading).
    pub scores: Vec<f64>,
}

/// Calibrate multiplier-normalized deck exam power `K = median_score / Σ_t mult_t` directly from
/// a fast coupled-deal `gk-exam` rollout on the idol's actual deck, drinks, items, and custom cards.
///
/// Works identically across all idols and plans (`センス`, `ロジック`, `アノマリー`) with no
/// idol-specific constants. When probing an early thin deck (`week < exam.week`), blends with
/// `build_projected_mature_stage` using `mature_blend_weight` so early starter decks reflect
/// future plan engine growth while still preserving loadout/memory strength differences.
pub(crate) fn calibrate_exam_k(
    master: &ProduceMaster,
    input: ExamCalibrationInput<'_>,
    cards: &BTreeMap<String, Card>,
    drink_db: &BTreeMap<String, Drink>,
    model: Option<&DistillModel>,
) -> Option<CalibratedExamK> {
    calibrate_exam_k_with_extra_draw(master, input, 0, cards, drink_db, model)
}

pub(crate) fn calibrate_exam_k_with_extra_draw(
    master: &ProduceMaster,
    input: ExamCalibrationInput<'_>,
    extra_draw: i32,
    cards: &BTreeMap<String, Card>,
    drink_db: &BTreeMap<String, Drink>,
    model: Option<&DistillModel>,
) -> Option<CalibratedExamK> {
    let info = master.idol_plan(input.idol)?;
    let exam = master.exam_spec(input.exam_kind, Some(input.idol), None, None)?;
    if exam.curve.is_empty() || exam.turns == 0 {
        return None;
    }

    // Filter out any unrecognized card names (e.g. OCR noise) while remapping custom_instances.
    let mut deck = Vec::with_capacity(input.deck.len());
    let mut custom_instances = BTreeMap::new();
    for (orig_idx, name) in input.deck.iter().enumerate() {
        if cards.contains_key(name) || input.custom_rules.contains_key(name) {
            let new_idx = deck.len();
            deck.push(name.clone());
            if let Some(inst) = input.custom_instances.get(&orig_idx) {
                if inst.name == *name {
                    custom_instances.insert(new_idx, inst.clone());
                }
            }
        }
    }
    if deck.len() < 6 {
        return None;
    }

    let drinks: Vec<String> = input
        .drinks
        .iter()
        .filter(|d| drink_db.contains_key(d.as_str()))
        .take(DEFAULT_MAX_DRINK_SLOTS)
        .cloned()
        .collect();

    let cap = master.stat_cap() as f64;
    let probe_stats = if input.week >= exam.week {
        StatMap::new(
            input.stats[0].clamp(1.0, cap),
            input.stats[1].clamp(1.0, cap),
            input.stats[2].clamp(1.0, cap),
        )
    } else {
        // Avoid early-week shortfall distortion below exam criteria when isolating deck power K.
        StatMap::new(
            input.stats[0].max(exam.criteria.vo as f64).clamp(1.0, cap),
            input.stats[1].max(exam.criteria.da as f64).clamp(1.0, cap),
            input.stats[2].max(exam.criteria.vi as f64).clamp(1.0, cap),
        )
    };

    let max_hp = input.max_stamina.max(input.stamina).max(15);
    let exam_hp = (input.stamina.max(0) + (max_hp * 7) / 10)
        .min(max_hp)
        .max(15);

    let spec = ProduceStageSpec {
        deck,
        stamina: exam_hp,
        max_stamina: Some(max_hp),
        extra_draw: extra_draw.max(0),
        mults: None,
        stats: Some(probe_stats),
        turns: Vec::new(),
        turn_mults: Vec::new(),
        type_counts: None,
        turn_count: Some(exam.turns as usize),
        events: crate::sim::compile_gimmicks(&exam.gimmicks),
        items: input.items,
        challenge: None,
        challenge_triggers: ChallengeTriggers::default(),
        custom: input.custom_rules,
        custom_instances,
        drinks,
        is_lesson: false,
        clear_score: None,
        perfect_score: None,
        idol: Some(info.id.clone()),
        plan: Some(info.plan.clone()),
        week: Some(exam.week),
        midterm_week: Some(master.midterm_week()),
        exam_kind: Some(input.exam_kind.to_string()),
        forecast: None,
        plan_weights: None,
        battle_policy: None,
    };

    let norm = normalize_stage_spec(&spec, Some(master)).ok()?;
    let mult_sum = norm.setup.mults.iter().sum::<f64>();
    if !mult_sum.is_finite() || mult_sum <= 1e-6 {
        return None;
    }

    let deals = input.deals.max(4);
    let search_rollouts = input.search_rollouts;
    let workers = gk_exam::clamp_workers(input.workers).min(deals);
    let total_weeks = master.total_weeks() as i32;
    let exam_week_i = exam.week as i32;
    let fail_score = exam
        .rivals
        .get(exam.rank_threshold.saturating_sub(1) as usize)
        .map(|r| r.max as i64)
        .unwrap_or(0);
    let rival_bands = exam_rival_bands(&exam, 1.0);
    let exam_utility = battle_utility_for_exam(
        exam_week_i,
        total_weeks,
        &rival_bands,
        fail_score,
        None,
    );
    let opts = RolloutOptions {
        deals,
        seed0: input.seed0,
        workers: 1,
    };
    let eval_one = |stage: &NormalizedStage, seed_offset: u64| -> Option<Vec<f64>> {
        let base_seed = opts.seed0.wrapping_add(seed_offset);
        let mut scores: Vec<f64> = if search_rollouts > 0 {
            let deck_cards = stage.resolve_deck(&stage.deck, cards).ok()?;
            let merged_lib;
            let effective_lib = if stage.custom_cards.is_empty() {
                cards
            } else {
                merged_lib = {
                    let mut m = cards.clone();
                    for (k, v) in &stage.custom_cards {
                        m.insert(k.clone(), v.clone());
                    }
                    m
                };
                &merged_lib
            };
            let drink_slots = resolve_drink_slots(&stage.drinks, drink_db).ok()?;
            let cache = crate::sim::memo::active();
            let (compiled, deck_ids) = crate::sim::memo::prepare(
                cache.as_deref(),
                std::slice::from_ref(&deck_cards),
                effective_lib,
                &stage.custom_cards,
                model,
            );
            let pool = compiled.pool.clone();
            let setup = &stage.setup;
            let eval_deal = |k: usize| -> f64 {
                let deal_seed = base_seed.wrapping_add(k as u64);
                let (mut s, brng) =
                    build_keyed_state(Arc::clone(&pool), &deck_ids, setup, deal_seed, true);
                if !drink_slots.is_empty() {
                    s.set_drink_slots(drink_slots.clone());
                }
                s.set_utility(Some(exam_utility.clone()));
                let done = crate::sim::play_searched_battle(
                    s,
                    brng,
                    deal_seed ^ 0x4B43_414C_5352_4348,
                    Objective::Mean,
                    search_rollouts,
                    model,
                    stage.plan_weights,
                );
                done.score.max(0) as f64
            };
            if workers <= 1 {
                (0..deals).map(eval_deal).collect()
            } else {
                let chunk = deals.div_ceil(workers);
                std::thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(workers);
                    for start in (0..deals).step_by(chunk) {
                        let end = (start + chunk).min(deals);
                        let eval_ref = &eval_deal;
                        handles.push(scope.spawn(move || {
                            (start..end).map(eval_ref).collect::<Vec<f64>>()
                        }));
                    }
                    handles
                        .into_iter()
                        .flat_map(|h| h.join().unwrap_or_default())
                        .collect()
                })
            }
        } else {
            let mut o = opts;
            o.seed0 = base_seed;
            let row = rollout_decks_coupled(stage, &[stage.deck.clone()], cards, drink_db, o, model)
                .ok()?
                .into_iter()
                .next()?;
            row.scores
        };
        scores.retain(|v| v.is_finite() && *v >= 0.0);
        if scores.is_empty() {
            return None;
        }
        scores.sort_unstable_by(f64::total_cmp);
        Some(scores)
    };

    let arith_mean = |xs: &[f64]| -> f64 {
        let mut sum = 0.0;
        let mut cnt = 0usize;
        for &v in xs {
            if v >= 0.0 && v.is_finite() {
                sum += v;
                cnt += 1;
            }
        }
        if cnt == 0 {
            0.0
        } else {
            sum / cnt as f64
        }
    };

    let (center_score, ref_scores) = if input.week < exam.week {
        let plan = infer_plan(&norm, &[], cards);
        let w = mature_blend_weight(&norm, plan, cards);
        let raw_scores = eval_one(&norm, 0)?;
        let raw_c = arith_mean(&raw_scores);
        if w > 0.0 {
            if let Some(mature) = plan.and_then(|p| build_projected_mature_stage(&norm, p, &[], cards)) {
                if let Some(mat_scores) = eval_one(&mature, 0x1000) {
                    let mat_c = arith_mean(&mat_scores);
                    let blended_scores = if raw_scores.len() == mat_scores.len() {
                        raw_scores
                            .iter()
                            .zip(&mat_scores)
                            .map(|(&r, &m)| (1.0 - w) * r + w * m)
                            .collect()
                    } else {
                        mat_scores
                    };
                    ((1.0 - w) * raw_c + w * mat_c, blended_scores)
                } else {
                    (raw_c, raw_scores)
                }
            } else {
                (raw_c, raw_scores)
            }
        } else {
            (raw_c, raw_scores)
        }
    } else {
        let raw_scores = eval_one(&norm, 0)?;
        (arith_mean(&raw_scores), raw_scores)
    };

    if !center_score.is_finite() || center_score <= 0.0 {
        return None;
    }
    let k = (center_score / mult_sum).clamp(80.0, 10_000.0);
    let p10 = quantile_sorted(&ref_scores, 0.1).max(1.0);
    let p90 = quantile_sorted(&ref_scores, 0.9).max(p10);
    let emp_span = (p90 / p10).ln().max(0.0);
    let ref_span = if input.exam_kind == "midterm" { 1.257 } else { 1.064 };
    let deal_spread = (emp_span / ref_span).clamp(0.25, 1.0);

    Some(CalibratedExamK {
        k,
        deal_spread,
        scores: ref_scores,
    })
}

// POLICY[WEEK-03] See docs/decision-policy.md.
fn stat_marginal_value(
    stat: &str,
    stats: StatMap,
    caps: StatMap,
    weights: StatMap,
    expected_gain: f64,
    use_balance: bool,
) -> (f64, f64, f64) {
    let cur = stats.get(stat).max(0.0);
    let cap = caps.get(stat).max(1.0);
    let headroom = (cap - cur).max(0.0);
    if headroom <= 0.0 {
        return (0.0, 0.0, 0.0);
    }
    let eff_gain = expected_gain.min(headroom);
    let fill_ratio = cur / cap;
    let cap_factor = if fill_ratio < 0.80 {
        1.0
    } else {
        (1.0 - (fill_ratio - 0.80) * 3.2).max(0.20)
    };
    let raw_w = weights.get(stat).max(0.1);
    let avg_stat = (stats.vo + stats.da + stats.vi) / 3.0;
    if !use_balance {
        let deficit = ((avg_stat - cur) / (avg_stat + 100.0).max(300.0)).clamp(-0.20, 0.25);
        let balance_factor = 1.0 + 0.45 * deficit;
        return (eff_gain * raw_w * cap_factor * balance_factor, eff_gain, headroom);
    }
    // Direct stat 評価値 (2.1/pt) is uniform across Vo/Da/Vi while exam multiplier weights
    // tilt toward the idol's primary bias. Blending 0.55 + 0.45*w preserves idol bias on
    // balanced stats while keeping off-stat exam multipliers strong.
    let w = 0.55 + 0.45 * raw_w;
    let max_stat = stats.vo.max(stats.da).max(stats.vi);
    let deficit = ((avg_stat - cur) / (avg_stat + 100.0).max(300.0)).clamp(-0.35, 0.75);
    let lag_boost = if max_stat >= cur + 350.0 && cur < 1100.0 {
        ((max_stat - cur - 350.0) / 800.0).clamp(0.0, 0.45)
    } else {
        0.0
    };
    let balance_factor = (1.0 + 0.75 * deficit + lag_boost).max(0.35);
    (eff_gain * w * cap_factor * balance_factor, eff_gain, headroom)
}

fn stat_idx_of(key: &str) -> usize {
    match key {
        "vo" => 0,
        "da" => 1,
        _ => 2,
    }
}

fn best_weighted_stat(weights: StatMap) -> &'static str {
    let mut best = TYPES[0];
    let mut best_w = weights.get(best);
    for &k in &TYPES[1..] {
        let w = weights.get(k);
        if w > best_w {
            best = k;
            best_w = w;
        }
    }
    best
}

/// Minimum P-point cost of a non-trouble `"activity"` (`おでかけ`) choice for `week`'s
/// `event_phase`, returned only when a cheaper trouble-granting choice exists.
fn min_clean_outing_cost(
    master: &ProduceMaster,
    week: u32,
    idol_plan: Option<&str>,
) -> Option<i32> {
    let phase = master.week_schedule(week)?.event_phase.as_deref()?;
    let is_trouble = |s: &EventSuggestionRecord| -> bool {
        match s.granted_card_id.as_deref() {
            Some("") => false,
            Some(_) => true,
            None => s.action.as_deref().is_some_and(|a| a.starts_with("change_")),
        }
    };
    let check = |filter_plan: Option<&str>| -> Option<i32> {
        let mut min_clean: Option<i32> = None;
        let mut min_trouble: Option<i32> = None;
        for s in &master.events.suggestions {
            if s.kind.as_deref() != Some("activity") || s.phase.as_deref() != Some(phase) {
                continue;
            }
            if let Some(p) = filter_plan {
                if s.plan.as_deref() != Some(p) {
                    continue;
                }
            }
            if is_trouble(s) {
                min_trouble = Some(min_trouble.map_or(s.p_point_cost, |m| m.min(s.p_point_cost)));
            } else {
                min_clean = Some(min_clean.map_or(s.p_point_cost, |m| m.min(s.p_point_cost)));
            }
        }
        match (min_clean, min_trouble) {
            (Some(c), Some(t)) if t < c => Some(c),
            _ => None,
        }
    };
    idol_plan.and_then(|p| check(Some(p))).or_else(|| check(None))
}

/// Principled weekly schedule heuristic for 定期公演『初』.
pub fn recommend_week_action(
    status: &WeekStatus,
    options: &[WeekOptionInput],
    master: Option<&ProduceMaster>,
    params: WeekHeuristicParams,
) -> Result<WeekRecommendation, ProduceError> {
    if options.is_empty() {
        return Err(ProduceError::EmptyOptions);
    }

    let week = if status.week > 0 { status.week } else { 1 };
    let diff = status
        .difficulty
        .as_deref()
        .map(|s| s.trim().to_lowercase())
        .unwrap_or_default();
    let is_legend = diff == "legend"
        || status.total_weeks.is_some_and(|tw| tw >= LEGEND_TOTAL_WEEKS)
        || (status.total_weeks.is_none() && status.stat_caps.is_none() && master.is_some());

    let (total_weeks, midterm_week, default_cap) = if is_legend {
        let tw = status
            .total_weeks
            .unwrap_or_else(|| master.map(|m| m.total_weeks()).unwrap_or(LEGEND_TOTAL_WEEKS));
        let mw = status
            .midterm_week
            .unwrap_or_else(|| master.map(|m| m.midterm_week()).unwrap_or(LEGEND_MIDTERM_WEEK));
        let cap = master
            .map(|m| m.stat_cap() as f64)
            .unwrap_or(LEGEND_STAT_CAP as f64);
        (tw, mw, cap)
    } else {
        (
            status.total_weeks.unwrap_or(DEFAULT_TOTAL_WEEKS),
            status.midterm_week.unwrap_or(DEFAULT_MIDTERM_WEEK),
            DEFAULT_STAT_CAP,
        )
    };

    let stamina = status.stamina.unwrap_or(30);
    let max_stamina = status.max_stamina.unwrap_or(stamina.max(40)).max(1);
    let stamina_ratio = stamina as f64 / max_stamina as f64;

    let stats = status.stats;
    let caps = status.stat_caps.unwrap_or(StatMap::uniform(default_cap));

    let weights = if let Some(w) = status.stat_weights {
        w
    } else if let (Some(idol), Some(m)) = (status.idol.as_deref().filter(|s| !s.is_empty()), master)
    {
        idol_stat_weights(idol, m).unwrap_or(StatMap::uniform(1.0))
    } else {
        StatMap::uniform(1.0)
    };
    let idol_plan = status
        .idol
        .as_deref()
        .filter(|s| !s.is_empty())
        .and_then(|idol| master.and_then(|m| m.idol_plan(idol)))
        .map(|info| info.plan.as_str())
        .filter(|p| !p.is_empty());

    let p_points = status.p_points;
    let drinks_count = status.drinks_count;
    let max_drinks = status.max_drinks.unwrap_or(DEFAULT_MAX_DRINK_SLOTS).max(1);
    let deck_size = status.deck_size.filter(|&n| n > 0).unwrap_or(14);

    let weeks_to_exam = match status.weeks_to_exam {
        Some(w) => w,
        None => {
            if week < midterm_week {
                midterm_week - week
            } else {
                total_weeks.saturating_sub(week)
            }
        }
    };

    let next_sched = if is_legend {
        master.and_then(|m| m.week_schedule(week + 1))
    } else {
        None
    };
    let next_is_oikomi = if is_legend {
        // 初 レジェンド schedules 特別指導 (0 stamina cost) at W9 and W17 rather than 追い込みレッスン;
        // only treat next week as 追い込み when masterdata explicitly schedules an oikomi week.
        next_sched.is_some_and(|s| {
            s.steps
                .iter()
                .any(|st| st.contains("oikomi") || st.contains("spurt"))
                || s.labels
                    .iter()
                    .any(|lb| lb.contains("追い込み") || lb.contains("おいこみ"))
        })
    } else {
        status.next_is_oikomi
    };
    let next_is_exam = status.next_is_exam
        || next_sched.is_some_and(|s| s.exam_kind.is_some())
        || (weeks_to_exam == 1 && !next_is_oikomi);

    let stamina_floor = status.stamina_floor.unwrap_or(0).max(
        ((max_stamina as f64 * params.stamina_floor_ratio).round_ties_even() as i32).max(10),
    );
    let oikomi_floor = (stamina_floor + 6)
        .max((max_stamina as f64 * params.oikomi_floor_ratio).round_ties_even() as i32);
    let need_oikomi_prep = next_is_oikomi && stamina < oikomi_floor;
    let low_stamina = stamina < stamina_floor;
    let rests_left = status.rests_left.unwrap_or(2) as i32;
    let hp_opt = params.use_hp_opt;

    // Stat value: expected final 評価値 of the stats after this week's gain (StatPlanner), in 評価値 / 2.1
    // ("stat points") so it sits on the same scale as the old balance rule and the fixed option bases.
    let planner = if params.use_stat_plan && is_legend {
        master.and_then(|m| {
            let idol = status.idol.as_deref().filter(|s| !s.is_empty());
            let growth_pct = status.growth_pct.unwrap_or_else(|| {
                idol.and_then(|i| m.idol_plan(i))
                    .map(|info| {
                        let g = info.growth_rate_permil;
                        StatMap::new(g.vo as f64 / 10.0, g.da as f64 / 10.0, g.vi as f64 / 10.0)
                    })
                    .unwrap_or(StatMap::uniform(0.0))
            });
            let limit_up = status.lesson_limit_up.unwrap_or_else(|| {
                options
                    .iter()
                    .filter_map(|o| {
                        let (kind, _, sp, _, gain) = parse_week_option(o);
                        let ls = m.lesson_spec(Some(week), sp, None, None)?;
                        (kind == "lesson").then_some(())?;
                        Some((gain? - ls.perfect_score as f64).max(0.0))
                    })
                    .next()
                    .unwrap_or(0.0)
            });
            StatPlanner::new(
                m,
                idol,
                StatPlanInputs {
                    week,
                    cap: caps.vo.min(caps.da).min(caps.vi),
                    growth_pct,
                    sp_rate: status.sp_rate.unwrap_or(StatMap::uniform(STAT_PLAN_DEFAULT_SP_RATE)),
                    lesson_limit_up: limit_up,
                    rival_mult_midterm: status.rival_mult_midterm.unwrap_or(STAT_PLAN_RIVAL_MULT_MIDTERM),
                    rival_mult_final: status.rival_mult_final.unwrap_or(STAT_PLAN_RIVAL_MULT_FINAL),
                    midterm_k: params.stat_plan_midterm_k,
                    final_k: params.stat_plan_final_k,
                    score_spread: params.stat_plan_score_spread,
                },
            )
        })
    } else {
        None
    };
    let plan_base = planner.as_ref().map(|p| p.value(stats.as_array()));
    // Δ評価値 / 2.1 of a raw gain vector (before the growth bonus).
    let plan_value = |raw: [f64; 3]| -> Option<f64> {
        let p = planner.as_ref()?;
        let g = p.growth();
        let after = p.value_after(stats.as_array(), [raw[0] * g[0], raw[1] * g[1], raw[2] * g[2]]);
        Some((after - plan_base?) / 2.1)
    };
    let single = |s_key: &str, gain: f64| -> [f64; 3] {
        let mut v = [0.0; 3];
        v[stat_idx_of(s_key)] = gain;
        v
    };

    let mut scored = Vec::with_capacity(options.len());
    for (idx, opt) in options.iter().enumerate() {
        let (kind, stat, sp, cost, gain) = parse_week_option(opt);
        let mut eff_cost = cost.unwrap_or(0);
        let mut reasons: Vec<String> = Vec::new();
        let score: f64;

        match kind.as_str() {
            // POLICY[WEEK-04] See docs/decision-policy.md.
            "oikomi" => {
                let s_key = stat.as_deref().unwrap_or_else(|| best_weighted_stat(weights));
                let exp_gain = gain.unwrap_or(180.0);
                let (mut val, eff_g, head) =
                    stat_marginal_value(s_key, stats, caps, weights, exp_gain, hp_opt);
                if let Some(v) = plan_value(single(s_key, exp_gain)) {
                    val = v;
                }
                score = 220.0 + val;
                reasons.push(format!(
                    "追い込み {} (+{:.0}, cap left {:.0})",
                    s_key.to_uppercase(),
                    eff_g,
                    head
                ));
            }
            // POLICY[WEEK-05] See docs/decision-policy.md.
            "rest" => {
                if low_stamina && !next_is_exam {
                    let deficit = (stamina_floor - stamina) as f64;
                    let base = 260.0 + 5.0 * deficit;
                    if hp_opt {
                        let heal = ((max_stamina as f64) * 0.70).floor() as i32;
                        let hp_eval = hp_recovery_eval(
                            week as i32,
                            total_weeks as i32,
                            midterm_week as i32,
                            stamina,
                            max_stamina,
                            (rests_left - 1).max(0),
                            heal,
                        );
                        score = base.max(0.45 * hp_eval);
                    } else {
                        score = base;
                    }
                    reasons.push(format!(
                        "stamina {stamina}/{max_stamina} below floor {stamina_floor}"
                    ));
                } else if need_oikomi_prep {
                    let deficit = (oikomi_floor - stamina) as f64;
                    score = 235.0 + 3.5 * deficit;
                    reasons.push(format!(
                        "prep stamina {stamina}/{max_stamina} for next-week 追い込み (target {oikomi_floor})"
                    ));
                } else if next_is_exam {
                    score = 15.0;
                    reasons.push("exam next week; rest wastes stats/prep".to_string());
                } else if hp_opt {
                    let heal = ((max_stamina as f64) * 0.70).floor() as i32;
                    let hp_eval = hp_recovery_eval(
                        week as i32,
                        total_weeks as i32,
                        midterm_week as i32,
                        stamina,
                        max_stamina,
                        (rests_left - 1).max(0),
                        heal,
                    );
                    let v_hp = marginal_hp_eval(
                        week as i32,
                        total_weeks as i32,
                        midterm_week as i32,
                        stamina,
                        max_stamina,
                        rests_left,
                    );
                    score = if stamina >= max_stamina {
                        5.0
                    } else {
                        (0.45 * hp_eval).clamp(5.0, 420.0)
                    };
                    reasons.push(format!(
                        "HP recovery ({stamina}/{max_stamina}, v_hp={v_hp:.1}, eval={hp_eval:.0})"
                    ));
                } else if stamina_ratio >= 0.75 {
                    score = 10.0;
                    reasons.push(format!("stamina already high ({stamina}/{max_stamina})"));
                } else {
                    score = 65.0 + (0.75 - stamina_ratio) * 90.0;
                    reasons.push(format!("moderate recovery ({stamina}/{max_stamina})"));
                }
            }
            // POLICY[WEEK-04] See docs/decision-policy.md.
            "lesson" => {
                let s_key = stat.as_deref().unwrap_or_else(|| best_weighted_stat(weights));
                let lspec = if is_legend {
                    master.and_then(|m| m.lesson_spec(Some(week), sp, None, None))
                } else {
                    None
                };
                if let Some(ref ls) = lspec {
                    if cost.is_none() && ls.stamina_cost > 0 {
                        eff_cost = ls.stamina_cost;
                    }
                }
                let exp_gain = gain.unwrap_or_else(|| {
                    lspec
                        .as_ref()
                        .map(|ls| ls.stat_gain_perfect as f64 + status.lesson_limit_up.unwrap_or(0.0))
                        .unwrap_or(if sp { 110.0 } else { 60.0 })
                });
                let (old_val, eff_g, head) =
                    stat_marginal_value(s_key, stats, caps, weights, exp_gain, hp_opt);
                let gain_vec = match lspec.as_ref() {
                    Some(ls) => lesson_gain_vector(ls, stat_idx_of(s_key), exp_gain),
                    None => single(s_key, exp_gain),
                };
                let planned = plan_value(gain_vec);
                let mut sc = match planned {
                    // The SP gain is in the value already; no flat SP bonus.
                    Some(v) => 75.0 + v,
                    None => (if sp { 135.0 } else { 75.0 }) + old_val,
                };
                if sp {
                    reasons.push(format!("SP {} (+{:.0})", s_key.to_uppercase(), eff_g));
                } else {
                    reasons.push(format!("lesson {} (+{:.0})", s_key.to_uppercase(), eff_g));
                }
                if let Some(v) = planned {
                    reasons.push(format!("Δ評価値 {:+.0}", v * 2.1));
                }

                if planned.is_some() {
                    // Caps are inside the planner's value.
                } else if head <= 0.0 {
                    sc -= 120.0;
                    reasons.push(format!("at stat cap ({})", caps.get(s_key) as i32));
                } else if eff_g < exp_gain * 0.5 {
                    sc -= 75.0;
                    reasons.push(format!("near cap ({head:.0} left)"));
                }

                let after_hp = stamina - eff_cost;
                if eff_cost > stamina {
                    sc -= 220.0;
                    reasons.push(format!("insufficient stamina ({stamina} < {eff_cost})"));
                } else if low_stamina && !next_is_exam {
                    sc -= 140.0;
                    reasons.push(format!("below stamina floor ({stamina} < {stamina_floor})"));
                } else if next_is_oikomi && after_hp < oikomi_floor {
                    sc -= 125.0;
                    reasons.push(format!(
                        "would drop stamina to {after_hp} before 追い込み"
                    ));
                } else if !next_is_exam && after_hp < (stamina_floor - 4).max(4) {
                    sc -= 45.0;
                    reasons.push(format!("low post-lesson stamina ({after_hp})"));
                }
                if hp_opt && !next_is_exam && eff_cost > 0 && stamina >= eff_cost {
                    let hp_cost = hp_recovery_eval(
                        week as i32,
                        total_weeks as i32,
                        midterm_week as i32,
                        stamina - eff_cost,
                        max_stamina,
                        rests_left,
                        eff_cost,
                    );
                    sc -= 0.25 * hp_cost;
                }
                score = sc;
            }
            // Preserve the earlier single-venue weeks. The generic status
            // lacks card identities and cannot compare competing venues.
            // POLICY[WEEK-06] See docs/decision-policy.md.
            "consult" | "special_guidance" => {
                if kind == "special_guidance" && options.iter().any(|o| parse_week_option(o).0 == "consult") {
                    return Err(ProduceError::InvalidConfig("competing venues require a final visit forecast".into()));
                }
                let mut sc = if p_points >= params.consult_threshold {
                    let mut bonus = ((p_points - params.consult_threshold) as f64 * 0.45).min(80.0);
                    reasons.push(format!(
                        "Pポイント {p_points} >= {}",
                        params.consult_threshold
                    ));
                    if weeks_to_exam <= 2 {
                        bonus += 35.0;
                        reasons.push("pre-exam shop value".to_string());
                    }
                    if drinks_count < max_drinks {
                        bonus += 20.0;
                        reasons.push(format!("drink slot open ({drinks_count}/{max_drinks})"));
                    }
                    if deck_size >= 18 {
                        bonus += 15.0;
                        reasons.push("deck deletion/upgrade value".to_string());
                    }
                    155.0 + bonus
                } else if (p_points as f64) >= (params.consult_threshold as f64) * 0.65 {
                    reasons.push(format!("modest Pポイント ({p_points})"));
                    75.0
                } else {
                    reasons.push(format!(
                        "low Pポイント ({p_points} < {})",
                        params.consult_threshold
                    ));
                    20.0
                };
                if low_stamina && !next_is_exam {
                    sc += 10.0;
                }
                score = sc;
            }
            // POLICY[WEEK-07] See docs/decision-policy.md.
            "allowance" => {
                let mut sc = if hp_opt { 115.0 } else { 85.0 };
                if p_points < params.consult_threshold {
                    sc += if hp_opt { 45.0 } else { 35.0 };
                    reasons.push(format!("stock Pポイント ({p_points})"));
                } else if hp_opt && p_points < params.consult_threshold * 2 {
                    sc += 15.0;
                    reasons.push(format!("build Pポイント ({p_points})"));
                }
                if drinks_count < max_drinks {
                    sc += 20.0;
                    reasons.push("free P-drink chance".to_string());
                }
                if need_oikomi_prep || low_stamina {
                    sc += 25.0;
                    reasons.push("0 stamina cost".to_string());
                }
                if reasons.is_empty() {
                    reasons.push("steady Pポイント/item gain".to_string());
                }
                score = sc;
            }
            // POLICY[WEEK-08] See docs/decision-policy.md.
            "class" => {
                let exp_gain = gain.unwrap_or_else(|| {
                    if is_legend {
                        let phase = master
                            .and_then(|m| m.week_schedule(week))
                            .and_then(|s| s.event_phase.as_deref())
                            .unwrap_or_else(|| {
                                if week > midterm_week {
                                    "final"
                                } else if week >= 6 {
                                    "middle"
                                } else {
                                    "early"
                                }
                            });
                        STAT_PLAN_CLASS_GAIN
                            .iter()
                            .find(|(p, _)| *p == phase)
                            .map(|&(_, g)| g)
                            .unwrap_or(100.0)
                    } else {
                        55.0
                    }
                });
                let eval_class_stat = |k: &str| {
                    let (mut v, eff_g, _) =
                        stat_marginal_value(k, stats, caps, weights, exp_gain, hp_opt);
                    if let Some(pv) = plan_value(single(k, exp_gain)) {
                        v = pv;
                    }
                    (v, eff_g)
                };
                let (s_key, val, eff_g) = if let Some(explicit) = stat.as_deref() {
                    let (v, eg) = eval_class_stat(explicit);
                    (explicit, v, eg)
                } else if is_legend {
                    // Legend 授業 presents all three stats (Vo/Da/Vi); price the best subject.
                    let mut best_k = TYPES[0];
                    let (mut best_v, mut best_eg) = eval_class_stat(best_k);
                    for &k in &TYPES[1..] {
                        let (v, eg) = eval_class_stat(k);
                        if v > best_v {
                            best_k = k;
                            best_v = v;
                            best_eg = eg;
                        }
                    }
                    (best_k, best_v, best_eg)
                } else {
                    let k = best_weighted_stat(weights);
                    let (v, eg) = eval_class_stat(k);
                    (k, v, eg)
                };
                let mut sc = 80.0 + val;
                reasons.push(format!("授業 {} (+{:.0})", s_key.to_uppercase(), eff_g));
                if eff_cost > stamina {
                    sc -= 180.0;
                    reasons.push("insufficient stamina".to_string());
                } else if low_stamina && !next_is_exam {
                    sc -= 90.0;
                    reasons.push("below stamina floor".to_string());
                } else if next_is_oikomi && (stamina - eff_cost) < oikomi_floor {
                    sc -= 80.0;
                    reasons.push("hurts 追い込み stamina".to_string());
                }
                if hp_opt && !next_is_exam && eff_cost > 0 && stamina >= eff_cost {
                    let hp_cost = hp_recovery_eval(
                        week as i32,
                        total_weeks as i32,
                        midterm_week as i32,
                        stamina - eff_cost,
                        max_stamina,
                        rests_left,
                        eff_cost,
                    );
                    sc -= 0.25 * hp_cost;
                }
                score = sc;
            }
            // POLICY[WEEK-09] See docs/decision-policy.md.
            "outing" => {
                let mut sc = 70.0;
                if hp_opt {
                    if drinks_count < max_drinks {
                        sc += 12.0;
                        reasons.push("SR+ P-drink slot open".to_string());
                    }
                    if deck_size >= 18 {
                        sc += 15.0;
                        reasons.push("possible card removal/upgrade".to_string());
                    }
                    if !next_is_exam {
                        let rec_pct = if is_legend && week > midterm_week {
                            0.60
                        } else {
                            0.40
                        };
                        let heal = ((max_stamina as f64) * rec_pct).floor() as i32;
                        let hp_eval = hp_recovery_eval(
                            week as i32,
                            total_weeks as i32,
                            midterm_week as i32,
                            stamina,
                            max_stamina,
                            rests_left,
                            heal,
                        );
                        sc += 0.45 * hp_eval;
                        reasons.push(format!("+{:.0}% HP (eval={hp_eval:.0})", rec_pct * 100.0));
                    }
                } else {
                    if low_stamina || need_oikomi_prep {
                        sc += 45.0;
                        reasons.push("low-risk recovery / event".to_string());
                    }
                    if deck_size >= 18 {
                        sc += 15.0;
                        reasons.push("possible card removal/upgrade".to_string());
                    }
                }
                if reasons.is_empty() {
                    reasons.push("event utility".to_string());
                }
                score = sc;
            }
            _ => {
                score = 40.0;
                reasons.push(format!("fallback option ({kind})"));
            }
        }

        scored.push(WeekActionScore {
            option_index: idx,
            kind,
            stat,
            sp,
            score: round2(score),
            reason: reasons.join("; "),
        });
    }

    // POLICY[WEEK-09] Penalize `"outing"` when P-points cannot afford any non-trouble
    // (`!granted_card_id`) activity choice for this week's `event_phase`, provided stamina is
    // not below floor and a non-`"rest"` alternative (e.g. `"allowance"` / `"consult"`) beats
    // `"rest"` (so we flip to P-point/card/drink gain rather than wasting a week on `"rest"`).
    if !low_stamina {
        if let Some(min_clean) = master.and_then(|m| min_clean_outing_cost(m, week, idol_plan)) {
            if p_points < min_clean {
                let best_rest = scored
                    .iter()
                    .filter(|s| s.kind == "rest")
                    .map(|s| s.score)
                    .fold(f64::NEG_INFINITY, f64::max);
                let best_other = scored
                    .iter()
                    .filter(|s| s.kind != "outing" && s.kind != "rest")
                    .map(|s| s.score)
                    .fold(f64::NEG_INFINITY, f64::max);
                if best_other > best_rest {
                    for s in &mut scored {
                        if s.kind == "outing" {
                            s.score = round2(s.score - 120.0);
                            s.reason.push_str(&format!(
                                "; Pポイント {p_points} < {min_clean} forces trouble card (眠気)"
                            ));
                        }
                    }
                }
            }
        }
    }

    scored.sort_by(|a, b| b.score.total_cmp(&a.score));
    let best = &scored[0];
    Ok(WeekRecommendation {
        best_index: best.option_index,
        kind: best.kind.clone(),
        stat: best.stat.clone(),
        score: best.score,
        reason: best.reason.clone(),
        ranked: scored,
    })
}

// ───────────────────────────── event choice scoring ─────────────────────────────

const TROUBLE_ADD_MARKERS: &[&str] = &[
    "トラブル追加",
    "トラプル追加",
    "トラブルカードを獲得",
    "トラブルカードを追加",
    "トラブル獲得",
];

/// Current produce state context used to score event choices (`お出かけ` / `授業`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EventEvalState {
    pub stamina: i32,
    pub max_stamina: i32,
    pub p_points: i32,
    pub drinks_count: usize,
    pub max_drinks: usize,
    pub stats: StatMap,
    pub stat_weights: StatMap,
    pub stat_cap: f64,
    pub week: u32,
    pub plan: Option<String>,
    pub family: Option<String>,
    pub event_phase: Option<String>,
}

impl Default for EventEvalState {
    fn default() -> Self {
        Self {
            stamina: 30,
            max_stamina: 40,
            p_points: 0,
            drinks_count: 0,
            max_drinks: DEFAULT_MAX_DRINK_SLOTS,
            stats: StatMap::default(),
            stat_weights: StatMap::uniform(1.0),
            stat_cap: LEGEND_STAT_CAP as f64,
            week: 1,
            plan: None,
            family: None,
            event_phase: None,
        }
    }
}

/// One event choice option text plus optional preview tooltip.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct EventChoiceInput {
    pub text: String,
    #[serde(default)]
    pub tooltip: Option<String>,
}

/// Scored outcome for one event choice option.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EventChoiceScore {
    pub choice_index: usize,
    pub score: Option<f64>,
    pub matched_effect_id: Option<String>,
    pub trouble_penalty: bool,
    pub effect_source: String,
    pub effect_summary: Option<String>,
}

fn event_text(text: &str) -> String {
    crate::master::norm_text(text)
        .replace('＋', "+")
        .replace('％', "%")
        .replace('（', "(")
        .replace('）', ")")
        .replace("体カ", "体力")
        .replace("トラプル", "トラブル")
        .replace("チエンジ", "チェンジ")
}

// Search is deliberately stricter than the public fuzzy lookup. A single
// changed stat, family or digit can identify an entirely different reward.
fn match_event_effect<'a>(
    text: &str,
    state: &EventEvalState,
    master: &'a ProduceMaster,
) -> Option<&'a EventSuggestionRecord> {
    if master.scenario.id != "produce-006" {
        return None;
    }
    let week = master.week_schedule(state.week)?;
    let phase = week.event_phase.as_deref()?;
    if state.event_phase.as_deref().is_some_and(|p| p != phase) {
        return None;
    }
    let plan = state.plan.as_deref().filter(|p| !p.is_empty());
    let query = event_text(text);
    let mut hits = master.events.suggestions.iter().filter(|s| {
        s.phase.as_deref() == Some(phase)
            && plan.is_none_or(|p| s.plan.as_deref() == Some(p))
            && s.kind.as_ref().is_some_and(|k| week.steps.contains(k))
            && !s.effects.is_empty()
            && !query.is_empty()
            && event_text(&s.text) == query
    });
    let hit = hits.next()?;
    hits.next().is_none().then_some(hit)
}

/// True when a Logic (`ロジック`) idol with a known sub-archetype specialty (`review` = 好印象
/// or `card_play_aggressive` = やる気) is offered a card from the orthogonal Logic sub-archetype.
/// Sense (`parameter_buff` / `lesson_buff`) and Anomaly families are unaffected.
fn is_logic_orthogonal_mismatch(state_family: Option<&str>, offer_family: &str) -> bool {
    matches!(
        (state_family, offer_family),
        (Some("review"), "card_play_aggressive") | (Some("card_play_aggressive"), "review")
    )
}

// POLICY[PICK-06] See docs/decision-policy.md.
fn score_structured_event_effect(eff: &EventSuggestionRecord, state: &EventEvalState) -> f64 {
    let max_hp = state.max_stamina.max(1);
    let hp_ratio = state.stamina as f64 / max_hp as f64;
    let low_hp = state.stamina < ((max_hp as f64 * 0.40) as i32).max(10);
    let drink_slots_open = state.drinks_count < state.max_drinks.max(1);
    let stat_cap = if state.stat_cap > 0.0 {
        state.stat_cap
    } else {
        LEGEND_STAT_CAP as f64
    };

    let mut gains = 0.0;
    for item in &eff.effects {
        let etype = item.get("type").and_then(|v| v.as_str()).unwrap_or("");
        match etype {
            "stamina_recover_pct" => {
                let pct = item.get("pct").and_then(|v| v.as_f64()).unwrap_or(0.0);
                if low_hp {
                    gains += pct * 2.2;
                } else if hp_ratio < 0.75 {
                    gains += pct * 0.55;
                } else {
                    gains += pct * 0.15;
                }
            }
            "stat_gain" => {
                let st_key = item
                    .get("stat")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_lowercase();
                let amt = item
                    .get("max")
                    .and_then(|v| v.as_f64())
                    .filter(|&v| v > 0.0)
                    .or_else(|| item.get("min").and_then(|v| v.as_f64()))
                    .unwrap_or(0.0);
                let cur = state.stats.get(&st_key);
                let headroom = (stat_cap - cur).max(0.0);
                let eff_amt = amt.min(headroom);
                let w = match st_key.as_str() {
                    "vo" | "da" | "vi" => state.stat_weights.get(&st_key),
                    _ => 1.0,
                };
                gains += eff_amt * 0.35 * w;
            }
            "drink_select" => {
                let min_r = item
                    .get("min_rarity")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_uppercase();
                if drink_slots_open {
                    gains += 28.0 + if min_r == "SR" || min_r == "SSR" { 6.0 } else { 0.0 };
                } else {
                    gains += 8.0;
                }
            }
            "card_select" => {
                let fam = item.get("family").and_then(|v| v.as_str()).unwrap_or("");
                let bonus = if state.family.as_deref().is_some_and(|f| !f.is_empty() && f == fam) {
                    8.0
                } else if is_logic_orthogonal_mismatch(state.family.as_deref(), fam) {
                    -25.0
                } else {
                    0.0
                };
                gains += 20.0 + bonus;
            }
            "card_change" => {
                let fam = item.get("family").and_then(|v| v.as_str()).unwrap_or("");
                let bonus = if state.family.as_deref().is_some_and(|f| !f.is_empty() && f == fam) {
                    6.0
                } else if is_logic_orthogonal_mismatch(state.family.as_deref(), fam) {
                    -18.75
                } else {
                    0.0
                };
                gains += 14.0 + bonus;
            }
            _ => {}
        }
    }

    if !eff.always_successful {
        gains *= eff.success_rate.clamp(0.0, 1.0);
    }

    let mut penalties = 0.0;
    if eff.stamina_cost > 0 {
        if eff.stamina_cost >= state.stamina {
            penalties += 120.0;
        } else if low_hp {
            penalties += eff.stamina_cost as f64 * 8.0;
        } else {
            penalties += eff.stamina_cost as f64 * 1.5;
        }
    }
    if eff.p_point_cost > 0 {
        if state.p_points < eff.p_point_cost {
            penalties += 200.0;
        } else {
            penalties += eff.p_point_cost as f64 * 0.15;
        }
    }

    gains - penalties
}

/// Score a single produce event choice using `ProduceMaster::event_choice_effects` + inline tooltip heuristics.
// POLICY[PICK-06] See docs/decision-policy.md.
pub fn score_event_choice(
    text: &str,
    tooltip: Option<&str>,
    state: &EventEvalState,
    master: Option<&ProduceMaster>,
) -> EventChoiceScore {
    let raw_text = text.trim();
    let tip_text = tooltip.map(str::trim).unwrap_or("");
    let combined = if tip_text.is_empty() {
        raw_text.to_string()
    } else {
        format!("{raw_text} / {tip_text}")
    };

    let combined = event_text(&combined);
    let has_trouble = TROUBLE_ADD_MARKERS.iter().any(|m| combined.contains(m));
    let eff = master.and_then(|m| {
        // A preview overrides the dialogue. Simulator inputs can instead
        // carry the complete effect on the row and only its cost in the tip.
        let text = if tip_text.is_empty() || tip_text.starts_with("体力-") || tip_text.starts_with("Pポイント-") {
            raw_text
        } else {
            tip_text
        };
        let query = event_text(text);
        let query = query
            .strip_suffix("tトラブル追加")
            .or_else(|| query.strip_suffix("トラブル追加"))
            .unwrap_or(&query);
        match_event_effect(query, state, m)
    });

    let max_hp = state.max_stamina.max(1);
    let low_hp = state.stamina < ((max_hp as f64 * 0.40) as i32).max(10);
    let drink_slots_open = state.drinks_count < state.max_drinks.max(1);
    let stat_cap = if state.stat_cap > 0.0 {
        state.stat_cap
    } else {
        LEGEND_STAT_CAP as f64
    };

    let mut result = EventChoiceScore {
        choice_index: 0,
        score: None,
        matched_effect_id: None,
        trouble_penalty: has_trouble,
        effect_source: "unknown".into(),
        effect_summary: None,
    };
    let score = if let Some(e) = eff {
        // Earlier produce-006 extracts omitted the separate produceCardId.
        // Every school/outing change in the pin adds 眠気. A new extract
        // carries the grant explicitly, including an empty ID for no grant.
        let trouble = match e.granted_card_id.as_deref() {
            Some("p_card-00-acc-0_002") => true,
            Some("") => false,
            Some(_) => return result,
            None => e.action.as_deref().is_some_and(|a| a.starts_with("change_")),
        };
        if has_trouble && !trouble {
            return result;
        }
        result.trouble_penalty = trouble;
        let mut summary = e.text.clone();
        if e.stamina_cost > 0 {
            summary.push_str(&format!(" / 体力-{}", e.stamina_cost));
        }
        if e.p_point_cost > 0 {
            summary.push_str(&format!(" / Pポイント-{}", e.p_point_cost));
        }
        if trouble {
            summary.push_str(" / 眠気追加");
        }
        result.effect_source = "master".into();
        result.effect_summary = Some(summary);
        result.matched_effect_id = Some(e.id.clone());
        score_structured_event_effect(e, state)
    } else {
        // A truncated structured effect or out-of-scope master row must
        // never become a generic card reward or a free stat increase.
        if combined.contains("関係の") || combined.contains("チェンジ") || combined.contains("上昇") {
            return result;
        }
        let mut s = 0.0;
        let mut known = has_trouble;
        if combined.contains("体力+") || combined.contains("体力回復") || combined.contains("分回復") {
            known = true;
            s += if low_hp { 55.0 } else { 12.0 };
        }
        if combined.contains("体力-") || combined.contains("体力－") || combined.contains("体力消費") {
            known = true;
            s -= if low_hp { 50.0 } else { 6.0 };
        }
        if combined.contains("pポイント+") {
            known = true;
            s += 18.0;
        }
        if combined.contains("獲得") {
            if combined.contains("pドリンク") {
                known = true;
                s += if drink_slots_open { 28.0 } else { 8.0 };
            }
            if combined.contains("スキルカード") {
                known = true;
                s += 18.0;
            }
        }
        for (st_key, markers) in [
            ("vo", ["vo+", "ボーカル+"]),
            ("da", ["da+", "ダンス+"]),
            ("vi", ["vi+", "ビジュアル+"]),
        ] {
            if markers.iter().any(|m| combined.contains(m)) {
                known = true;
                if state.stats.get(st_key) < stat_cap {
                    s += 24.0 * state.stat_weights.get(st_key);
                }
            }
        }
        if !known {
            return result;
        }
        result.effect_source = "screen".into();
        result.effect_summary = Some(if tip_text.is_empty() { raw_text } else { tip_text }.into());
        s
    };
    result.score = Some(round2(score - if result.trouble_penalty { 50.0 } else { 0.0 }));
    result
}

/// Rank a list of event choices descending by score (preserving original order on ties).
pub fn rank_event_choices(
    choices: &[EventChoiceInput],
    state: &EventEvalState,
    master: Option<&ProduceMaster>,
) -> Vec<EventChoiceScore> {
    let mut ranked: Vec<EventChoiceScore> = choices
        .iter()
        .enumerate()
        .map(|(idx, ch)| {
            let mut sc = score_event_choice(&ch.text, ch.tooltip.as_deref(), state, master);
            sc.choice_index = idx;
            sc
        })
        .collect();
    ranked.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(std::cmp::Ordering::Equal));
    ranked
}
