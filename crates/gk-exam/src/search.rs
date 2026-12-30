//! Pure-Rust Monte-Carlo CRN racing search, plan-fitted heuristic rollouts,
//! distilled-policy rollouts, choice-point expansion, spread/projection summaries,
//! and coupled-deal deck evaluation (mirrors `server/gk/exam/search.py` & `deckeval.py`).

use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::Duration;
use web_time::Instant;

use gk_rules::{Card, CardType, CmpOp, Cond, Effect, Resource, TriggerEvent, TurnType, ValueSource};
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;

use crate::distill::{DistillModel, DistillScratch, PoolVocabMap};
use crate::engine::{
    add_stage, apply, apply_with_pool, apply_with_pool_tracked, begin_with_pool, choice_points,
    close_turn, end_turn, end_turn_with_pool, end_turn_with_pool_tracked, legal_actions,
    new_state_with_pool, new_state_with_pool_unshuffled, playable, shuffle_pile,
};
use crate::pool::{CardId, CardPool};
use crate::rng::{ExamRng, Rng};
use crate::state::{
    Action, BattleUtility, CardMods, DIRTY_ALL, DIRTY_COLD, FiredRecord, ForcedChoice, OptionKey,
    PctKind, REST_HEAL, State, TurnBuff,
};

// POLICY[BATTLE-08] Default paired elimination margin.
pub const RACE_Z: f64 = 2.5;
// POLICY[BATTLE-02] Cap branching answer sets after the first split.
pub const MAX_VARIANTS: usize = 24;

/// Calibration curve for `race` (`search.CALIBRATION["race"]`): `(fraction_turns_left, factor)`.
pub const CALIBRATION_RACE: [(f64, f64); 5] = [
    (0.0, 1.0),
    (0.125, 1.007),
    (0.375, 1.041),
    (0.625, 1.132),
    (0.875, 1.248),
];

/// Per-loadout battle policy routing mode.
///
/// - `Auto` (default): use `should_use_heuristic_for_state` / `should_use_heuristic_for_deck`.
/// - `Heuristic`: force plan/loadout heuristic rollouts (bypass distilled model).
/// - `Distilled`: force distilled policy model rollouts (fail closed if no model is loaded).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum BattlePolicyMode {
    #[default]
    Auto,
    Heuristic,
    Distilled,
}

/// Resolve whether heuristic rollouts should be used given an explicit [`BattlePolicyMode`]
/// and the plan/deck-derived default (`default_heuristic`).
#[inline]
pub const fn resolve_use_heuristic(mode: BattlePolicyMode, default_heuristic: bool) -> bool {
    match mode {
        BattlePolicyMode::Auto => default_heuristic,
        BattlePolicyMode::Heuristic => true,
        BattlePolicyMode::Distilled => false,
    }
}

/// Plan-fitted state evaluation weights (`search.WEIGHTS`).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct PlanWeights {
    pub imp: f64,
    pub focus: f64,
    pub focus_h: i32,
    pub good: f64,
    pub perfect: f64,
    pub motivation: f64,
    pub mot_h: i32,
    pub genki: f64,
    pub stamina: f64,
    pub fullpower: f64,
    pub good_focus: f64,
    pub boost: f64,
    pub low: f64,
    pub perfect_good: f64,
    pub timed: bool,
    /// Value per 好調 stack beyond remaining turns (scales 絶好調 & threshold events).
    pub good_excess: f64,
    /// Reachable deck genki/motivation `ScorePct` finisher potential (やる気).
    pub finisher: f64,
    /// Reachable deck impression `ScorePct` finisher potential (好印象).
    pub imp_finisher: f64,
    /// Expected genki gains per turn per やる気 (projects future genki for finishers).
    pub mot_genki: f64,
    /// Value of remaining usable `plays_left` this turn.
    pub play: f64,
    /// Baseline value per remaining turn × max future multiplier (rewards `extra_turn`).
    pub turn_val: f64,
    /// Value of `gain_*` pct buffs, `cost_cut`, `half_cost`, `repeat`, and `debuff_immune`.
    pub buff: f64,
    /// Penalty per active debuff stack in `debuff_order`.
    pub debuff: f64,
    /// Value of installed triggers (permanent & multi-turn engines).
    pub trig: f64,
    /// Value of pending unconditional delayed score/draw effects.
    pub delayed: f64,
    /// Penalty per trouble card (`眠気` etc.) in active piles.
    pub trouble: f64,
    /// Penalty scale for `no_genki` turns blocking motivation-scaled genki gains.
    pub no_genki: f64,
    /// Expected `好印象` gained per future turn from deck cards & stage gimmicks
    /// (projects future `好印象` for `%好印象` finishers & triggers).
    pub imp_rate: f64,
    /// Value per expected `Effect::ExtraPlay` firing in active triggers (`eval_effect_value`).
    pub trig_extra_play: f64,
    /// Value per expected `Effect::Draw` card in active triggers (`eval_effect_value`).
    pub trig_draw: f64,
    /// Value per pending delayed `Effect::ExtraPlay` (`eval_effect_value`).
    pub delayed_extra_play: f64,
    /// Value multiplier (in units of `w.good`) per pending delayed `Effect::Gain(Resource::Good)`.
    pub delayed_gain_good: f64,
    /// Value multiplier (in units of `w.good`) for `PctKind::Add(Resource::Good)` buffs.
    pub pct_add_good: f64,
    /// Value multiplier (in units of `w.good`) for `PctKind::Gain(Resource::Good)` pct buffs.
    pub pct_gain_good: f64,
    /// Value multiplier for `PctKind::BoostFocus` / `PctKind::BoostGood` buffs.
    pub pct_boost_sense: f64,
}

impl Default for PlanWeights {
    fn default() -> Self {
        Self::default_plan()
    }
}

// POLICY[BATTLE-03] Fixed resource prices for heuristic continuations.
impl PlanWeights {
    /// Default untuned weights (`WEIGHTS[""]`, also used for アノマリー).
    pub const fn default_plan() -> Self {
        Self {
            imp: 1.0,
            focus: 1.0,
            focus_h: 6,
            good: 4.0,
            perfect: 3.0,
            motivation: 0.6,
            mot_h: 6,
            genki: 0.35,
            stamina: 0.15,
            fullpower: 1.0,
            good_focus: 0.0,
            boost: 0.0,
            low: 0.0,
            perfect_good: 0.0,
            timed: false,
            good_excess: 0.0,
            finisher: 0.0,
            imp_finisher: 0.0,
            mot_genki: 0.0,
            play: 0.0,
            turn_val: 0.0,
            buff: 0.0,
            debuff: 0.0,
            trig: 0.0,
            delayed: 0.0,
            trouble: 0.0,
            no_genki: 0.0,
            imp_rate: 0.5,
            trig_extra_play: 0.0,
            trig_draw: 0.0,
            delayed_extra_play: 0.0,
            delayed_gain_good: 0.0,
            pct_add_good: 0.0,
            pct_gain_good: 0.0,
            pct_boost_sense: 0.0,
        }
    }

    /// Tuned schedule-aware センス weights (`WEIGHTS["センス"]`, SPSA-tuned in Wave 51B).
    pub const fn sense() -> Self {
        Self {
            imp: 1.0,
            focus: 7.0721,
            focus_h: 18,
            good: 105.2298,
            perfect: 37.4752,
            motivation: 0.6,
            mot_h: 6,
            genki: 0.35,
            stamina: 3.1158,
            fullpower: 1.0,
            good_focus: 0.7048,
            boost: 0.348,
            low: -6.686,
            perfect_good: 2.1114,
            timed: true,
            good_excess: 28.5735,
            finisher: 0.0,
            imp_finisher: 0.0,
            mot_genki: 0.0,
            play: 1.7392,
            turn_val: 72.8523,
            buff: 0.8747,
            debuff: 12.0,
            trig: 2.3302,
            delayed: 0.6729,
            trouble: 12.8,
            no_genki: 0.0,
            imp_rate: 0.5,
            trig_extra_play: 158.7471,
            trig_draw: 13.7301,
            delayed_extra_play: 56.0923,
            delayed_gain_good: 0.6224,
            pct_add_good: 1.9263,
            pct_gain_good: 0.9775,
            pct_boost_sense: 0.3903,
        }
    }

    /// Legacy timed センス weights (`WEIGHTS["センス-timed"]`).
    pub const fn sense_timed() -> Self {
        Self {
            imp: 1.0,
            focus: 8.1874,
            focus_h: 18,
            good: 118.8818,
            perfect: 20.4579,
            motivation: 0.6,
            mot_h: 6,
            genki: 0.3281,
            stamina: 0.15,
            fullpower: 1.0,
            good_focus: 0.6694,
            boost: 0.5,
            low: 0.0,
            perfect_good: 0.0,
            timed: true,
            good_excess: 0.0,
            finisher: 0.0,
            imp_finisher: 0.0,
            mot_genki: 0.0,
            play: 0.0,
            turn_val: 0.0,
            buff: 0.0,
            debuff: 0.0,
            trig: 0.0,
            delayed: 0.0,
            trouble: 0.0,
            no_genki: 0.0,
            imp_rate: 0.5,
            trig_extra_play: 0.0,
            trig_draw: 0.0,
            delayed_extra_play: 0.0,
            delayed_gain_good: 0.0,
            pct_add_good: 0.0,
            pct_gain_good: 0.0,
            pct_boost_sense: 0.0,
        }
    }

    /// Tuned schedule- and finisher-aware ロジック weights (`WEIGHTS["ロジック"]`, covers やる気 and 好印象;
    /// jointly SPSA-tuned in Wave 57A with `α=0.50` log-space shrinkage).
    pub const fn logic() -> Self {
        Self {
            imp: 1.5973,
            focus: 1.0,
            focus_h: 6,
            good: 4.0,
            perfect: 3.0,
            motivation: 9.2626,
            mot_h: 18,
            genki: 0.7082,
            stamina: 1.3942,
            fullpower: 1.0,
            good_focus: 0.0,
            boost: 0.0,
            low: 0.0,
            perfect_good: 0.0,
            timed: true,
            good_excess: 0.0,
            finisher: 0.6728,
            imp_finisher: 0.8448,
            mot_genki: 0.9937,
            play: 0.7961,
            turn_val: 50.778,
            buff: 0.8269,
            debuff: 19.4759,
            trig: 0.7921,
            delayed: 0.7538,
            trouble: 11.6384,
            no_genki: 1.252,
            imp_rate: 0.4514,
            trig_extra_play: 0.0,
            trig_draw: 0.0,
            delayed_extra_play: 0.0,
            delayed_gain_good: 0.0,
            pct_add_good: 0.0,
            pct_gain_good: 0.0,
            pct_boost_sense: 0.0,
        }
    }

    /// アノマリー weights (preserves strong baseline).
    pub const fn anomaly() -> Self {
        Self::default_plan()
    }

    /// Look up named weights preset (`""`, `"センス"`, `"センス-timed"`, `"ロジック"`, `"アノマリー"`).
    pub fn for_plan(plan: &str) -> Self {
        match plan {
            "センス" | "sense" => {
                if SENSE_WEIGHTS_OVERRIDE_SET.load(Ordering::Acquire) {
                    if let Some(w) = *SENSE_WEIGHTS_OVERRIDE
                        .read()
                        .unwrap_or_else(|e| e.into_inner())
                    {
                        return w;
                    }
                }
                Self::sense()
            }
            "センス-timed" | "sense-timed" => Self::sense_timed(),
            "ロジック" | "logic" => {
                if LOGIC_WEIGHTS_OVERRIDE_SET.load(Ordering::Acquire) {
                    if let Some(w) = *LOGIC_WEIGHTS_OVERRIDE
                        .read()
                        .unwrap_or_else(|e| e.into_inner())
                    {
                        return w;
                    }
                }
                Self::logic()
            }
            "アノマリー" | "anomaly" => Self::anomaly(),
            _ => Self::default_plan(),
        }
    }
}

static SENSE_WEIGHTS_OVERRIDE_SET: AtomicBool = AtomicBool::new(false);
static SENSE_WEIGHTS_OVERRIDE: std::sync::RwLock<Option<PlanWeights>> =
    std::sync::RwLock::new(None);

/// Temporarily override `PlanWeights::for_plan("センス")` process-wide for offline tuning.
///
/// When `None`, `PlanWeights::for_plan("センス")` returns `PlanWeights::sense()` via a single
/// atomic load with zero lock contention. Never affects Logic or Anomaly plans.
pub fn set_sense_weights_override(weights: Option<PlanWeights>) {
    let mut guard = SENSE_WEIGHTS_OVERRIDE
        .write()
        .unwrap_or_else(|e| e.into_inner());
    *guard = weights;
    SENSE_WEIGHTS_OVERRIDE_SET.store(weights.is_some(), Ordering::Release);
}

static LOGIC_WEIGHTS_OVERRIDE_SET: AtomicBool = AtomicBool::new(false);
static LOGIC_WEIGHTS_OVERRIDE: std::sync::RwLock<Option<PlanWeights>> =
    std::sync::RwLock::new(None);

/// Temporarily override `PlanWeights::for_plan("ロジック")` process-wide for offline tuning.
///
/// When `None`, `PlanWeights::for_plan("ロジック")` returns `PlanWeights::logic()` via a single
/// atomic load with zero lock contention. Never affects Sense or Anomaly plans.
pub fn set_logic_weights_override(weights: Option<PlanWeights>) {
    let mut guard = LOGIC_WEIGHTS_OVERRIDE
        .write()
        .unwrap_or_else(|e| e.into_inner());
    *guard = weights;
    LOGIC_WEIGHTS_OVERRIDE_SET.store(weights.is_some(), Ordering::Release);
}

// POLICY[BATTLE-03] Choose a weight table by majority non-free plan.
/// Majority non-free plan among cards in `s` (`search.plan_of`).
pub fn plan_of(s: &State) -> &str {
    let mut counts: SmallVec<[(&str, usize); 4]> = SmallVec::new();
    for &cid in &s.cards {
        let p = s.pool.get(cid).plan.as_str();
        if p.is_empty() || p == "フリー" {
            continue;
        }
        if let Some(entry) = counts.iter_mut().find(|(k, _)| *k == p) {
            entry.1 += 1;
        } else {
            counts.push((p, 1));
        }
    }
    counts
        .into_iter()
        .max_by(|(pa, ca), (pb, cb)| ca.cmp(cb).then_with(|| pb.cmp(pa)))
        .map(|(p, _)| p)
        .unwrap_or("")
}

/// Logic sub-specialty inferred purely from deck card effects (zero idol-name hardcoding).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum LogicSpecialty {
    Impression,
    Motivation,
    Mixed,
}

impl LogicSpecialty {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Impression => "impression",
            Self::Motivation => "motivation",
            Self::Mixed => "mixed",
        }
    }
}

fn accumulate_logic_specialty_effects(
    effs: &[Effect],
    w: f64,
    imp_signal: &mut f64,
    mot_signal: &mut f64,
    per_used_genki: &mut f64,
) {
    gk_rules::walk_effects(effs, &mut |eff| match eff {
        Effect::Gain {
            res: Resource::Impression,
            amount,
            ..
        } if *amount > 0.0 => {
            *imp_signal += w * amount;
        }
        Effect::ScorePct {
            res: ValueSource::Impression,
            pct,
            ..
        } if *pct > 0.0 => {
            *imp_signal += w * (pct / 25.0);
        }
        Effect::Buff { kind, .. }
            if matches!(
                kind.as_str(),
                "boost_impression" | "gain_impression" | "impression_extra"
            ) =>
        {
            *imp_signal += w * 4.0;
        }
        Effect::MulRes {
            res: Resource::Impression,
            factor,
        } if *factor > 1.0 => {
            *imp_signal += w * 6.0;
        }
        Effect::Gain {
            res: Resource::Motivation,
            amount,
            ..
        } if *amount > 0.0 => {
            *mot_signal += w * amount;
        }
        Effect::Gain {
            res: Resource::Genki,
            per_used: Some((_, step)),
            ..
        } if *step > 0 => {
            *per_used_genki += f64::from(*step);
        }
        Effect::ScorePct {
            res: ValueSource::Genki | ValueSource::Motivation,
            pct,
            ..
        } if *pct > 0.0 => {
            *mot_signal += w * (pct / 25.0);
        }
        Effect::Buff { kind, .. }
            if matches!(kind.as_str(), "gain_motivation" | "gain_genki") =>
        {
            *mot_signal += w * 4.0;
        }
        Effect::MulRes {
            res: Resource::Motivation | Resource::Genki,
            factor,
        } if *factor > 1.0 => {
            *mot_signal += w * 6.0;
        }
        _ => {}
    });
}

fn classify_logic_specialty_signals(imp_signal: f64, mot_signal: f64) -> LogicSpecialty {
    if imp_signal > 0.0 && imp_signal > mot_signal * 1.25 {
        LogicSpecialty::Impression
    } else if mot_signal > 0.0 && mot_signal > imp_signal * 1.25 {
        LogicSpecialty::Motivation
    } else {
        LogicSpecialty::Mixed
    }
}

/// Infer Logic specialty (`Impression` / `Motivation` / `Mixed`) from non-basic, non-trouble
/// card effects and optional P-item effects (weighting idol-unique cards 3× so early decks
/// resolve cleanly).
pub fn infer_logic_specialty_from_cards_and_items<'a>(
    cards: impl IntoIterator<Item = &'a Card>,
    items: &[Vec<Effect>],
) -> LogicSpecialty {
    let mut imp_signal = 0.0_f64;
    let mut mot_signal = 0.0_f64;

    for card in cards {
        if card.name.contains("の基本") || card.card_type == CardType::Trouble {
            continue;
        }
        let w = if card.unique { 3.0 } else { 1.0 };
        let mut card_imp = 0.0_f64;
        let mut card_mot = 0.0_f64;
        let mut per_used_genki = 0.0_f64;
        accumulate_logic_specialty_effects(
            &card.effects,
            w,
            &mut card_imp,
            &mut card_mot,
            &mut per_used_genki,
        );
        // Only treat per-used Genki scaling (e.g. やる気/元気 signature cards) as a Motivation
        // signal when the card has no Impression effect, so hybrid Impression cards stay Impression.
        if card_imp == 0.0 && per_used_genki > 0.0 {
            card_mot += w * per_used_genki;
        }
        imp_signal += card_imp;
        mot_signal += card_mot;
    }

    for item_effs in items {
        let mut per_used_genki = 0.0_f64;
        accumulate_logic_specialty_effects(
            item_effs,
            2.0,
            &mut imp_signal,
            &mut mot_signal,
            &mut per_used_genki,
        );
    }

    classify_logic_specialty_signals(imp_signal, mot_signal)
}

/// Infer Logic specialty (`Impression` / `Motivation` / `Mixed`) from non-basic, non-trouble
/// card effects (weighting idol-unique cards 3× so early decks resolve cleanly).
pub fn infer_logic_specialty_from_cards<'a>(
    cards: impl IntoIterator<Item = &'a Card>,
) -> LogicSpecialty {
    infer_logic_specialty_from_cards_and_items(cards, &[])
}

/// Infer Logic specialty directly from a live battle `State`'s cards (falling back to active
/// triggers from P-items when the card signal alone is `Mixed`).
pub fn infer_logic_specialty_for_state(s: &State) -> LogicSpecialty {
    let spec = infer_logic_specialty_from_cards(s.cards.iter().map(|&cid| s.pool.get(cid)));
    if spec != LogicSpecialty::Mixed || s.triggers.is_empty() {
        return spec;
    }
    let mut imp_signal = 0.0_f64;
    let mut mot_signal = 0.0_f64;
    let mut per_used_genki = 0.0_f64;
    for tr in s.triggers.iter() {
        accumulate_logic_specialty_effects(
            &tr.trigger.then,
            2.0,
            &mut imp_signal,
            &mut mot_signal,
            &mut per_used_genki,
        );
    }
    classify_logic_specialty_signals(imp_signal, mot_signal)
}

/// Return `true` when `s` is a Logic (`ロジック`) or Sense (`センス`) battle, where
/// `weights_for(s)` (schedule- and finisher-aware heuristic playout for Logic; Wave 51B
/// SPSA-tuned `PlanWeights::sense()` for Sense) matches or outperforms `q_v2.npz`
/// (Wave 18D/37A on Logic `好印象`, Wave 41A 50-run CRN on Logic `やる気`, and Wave 51B
/// 50-run CRN on Sense) while avoiding neural inference overhead.
// POLICY[BATTLE-12] Bypass distilled policy for Logic and Sense decks in live battle search.
pub fn should_use_heuristic_for_state(s: &State) -> bool {
    matches!(plan_of(s), "ロジック" | "センス")
}

/// Deck- and schedule-derived mechanic profile computed once per battle/search in `weights_for`.
#[derive(Debug, Default)]
struct DeckProfile {
    non_trouble: usize,
    imp_gain_total: f64,
    imp_once_pct: f64,
    imp_rep_pct: f64,
    imp_trig_pct: f64,
    imp_amp: f64,
    mot_genki_rate: f64,
    genki_once_pct: f64,
    genki_rep_pct: f64,
    mot_once_pct: f64,
    has_perfect: bool,
    has_good_gimmick: bool,
    has_mot_gimmick: bool,
}

fn scan_deck_effects(
    effs: &[Effect],
    once: bool,
    play_weight: f64,
    play_rate: f64,
    p_once: f64,
    turns_f: f64,
    cond_scale: f64,
    prof: &mut DeckProfile,
) {
    for e in effs {
        match e {
            Effect::Gain {
                res,
                amount,
                mot_mult,
                fixed,
                ..
            } => match res {
                Resource::Impression if *amount > 0.0 => {
                    prof.imp_gain_total += amount * play_weight * cond_scale;
                }
                Resource::Genki if !*fixed && *mot_mult > 0.0 => {
                    prof.mot_genki_rate += mot_mult * play_rate * cond_scale;
                }
                Resource::Perfect if *amount > 0.0 => {
                    prof.has_perfect = true;
                }
                _ => {}
            },
            Effect::ScorePct { res, pct, .. } if *pct > 0.0 => {
                let frac = (pct / 100.0) * cond_scale;
                match res {
                    ValueSource::Impression => {
                        if once {
                            prof.imp_once_pct += frac;
                        } else {
                            prof.imp_rep_pct += frac;
                        }
                    }
                    ValueSource::Genki => {
                        if once {
                            prof.genki_once_pct += frac;
                        } else {
                            prof.genki_rep_pct += frac;
                        }
                    }
                    ValueSource::Motivation => {
                        prof.mot_once_pct += frac;
                    }
                    _ => {}
                }
            }
            Effect::Buff { kind, value, .. } => match kind.as_str() {
                "boost_impression" | "gain_impression" => {
                    prof.imp_amp += (value / 100.0) * p_once * cond_scale;
                }
                "impression_extra" => {
                    prof.imp_amp += value * p_once * cond_scale;
                }
                _ => {}
            },
            Effect::MulRes {
                res: Resource::Impression,
                factor,
            } if *factor > 1.0 => {
                prof.imp_amp += (factor - 1.0) * p_once * cond_scale;
            }
            Effect::Trigger(tr) => {
                let tc = if tr.cond.is_some() { 0.7 } else { 1.0 } * cond_scale;
                for sub in &tr.then {
                    match sub {
                        Effect::Gain {
                            res: Resource::Impression,
                            amount,
                            ..
                        } if *amount > 0.0 => {
                            prof.imp_gain_total += amount * 0.5 * turns_f * p_once * tc;
                        }
                        Effect::Gain {
                            res: Resource::Genki,
                            mot_mult,
                            fixed,
                            ..
                        } if !*fixed && *mot_mult > 0.0 => {
                            prof.mot_genki_rate += mot_mult * 0.5 * p_once * tc;
                        }
                        Effect::ScorePct {
                            res: ValueSource::Impression,
                            pct,
                            ..
                        } if *pct > 0.0 => {
                            prof.imp_trig_pct += (pct / 100.0) * p_once * tc;
                        }
                        Effect::ScorePct {
                            res: ValueSource::Genki,
                            pct,
                            ..
                        } if *pct > 0.0 => {
                            prof.genki_rep_pct += (pct / 100.0) * p_once * tc;
                        }
                        _ => {}
                    }
                }
            }
            Effect::Delayed { then, .. } => {
                scan_deck_effects(
                    then,
                    once,
                    play_weight,
                    play_rate,
                    p_once,
                    turns_f,
                    cond_scale * 0.85,
                    prof,
                );
            }
            Effect::If { then, .. } => {
                scan_deck_effects(
                    then,
                    once,
                    play_weight,
                    play_rate,
                    p_once,
                    turns_f,
                    cond_scale * 0.75,
                    prof,
                );
            }
            _ => {}
        }
    }
}

fn compute_deck_profile(s: &State) -> DeckProfile {
    let mut prof = DeckProfile::default();
    let turns_f = s.max_turns.max(1) as f64;
    let non_trouble = s
        .cards
        .iter()
        .filter(|&&cid| !s.pool.eval_info(cid).is_trouble)
        .count()
        .max(1);
    prof.non_trouble = non_trouble;
    let d_f = non_trouble as f64;
    let p_once = (3.0 * turns_f / d_f).clamp(0.5, 1.0);
    let p_rep_total = (1.5 * turns_f / d_f).min(turns_f);

    for &cid in &s.cards {
        if s.pool.eval_info(cid).is_trouble {
            continue;
        }
        let card = s.pool.get(cid);
        let play_weight = if card.once { p_once } else { p_rep_total };
        let play_rate = play_weight / turns_f;
        scan_deck_effects(
            &card.effects,
            card.once,
            play_weight,
            play_rate,
            p_once,
            turns_f,
            1.0,
            &mut prof,
        );
    }

    // Account for scheduled stage gimmicks already installed in `s.delayed`.
    for entry in &s.delayed {
        if entry.at_turn > s.max_turns {
            continue;
        }
        for e in entry.effects.iter() {
            match e {
                Effect::Gain {
                    res: Resource::Impression,
                    amount,
                    ..
                } if *amount > 0.0 => {
                    prof.imp_gain_total += *amount;
                }
                Effect::If { cond, then } => {
                    match cond {
                        Cond::Res {
                            res: ValueSource::Good,
                            ..
                        }
                        | Cond::Active {
                            res: Resource::Good,
                        } => {
                            prof.has_good_gimmick = true;
                        }
                        Cond::Res {
                            res: ValueSource::Motivation,
                            ..
                        } => {
                            prof.has_mot_gimmick = true;
                        }
                        _ => {}
                    }
                    for te in then {
                        match te {
                            Effect::Gain {
                                res: Resource::Impression,
                                amount,
                                ..
                            } if *amount > 0.0 => {
                                prof.imp_gain_total += amount * 0.8;
                            }
                            Effect::Buff { kind, value, .. }
                                if kind == "boost_impression" || kind == "gain_impression" =>
                            {
                                prof.imp_amp += (value / 100.0) * 0.8;
                            }
                            Effect::MulRes {
                                res: Resource::Impression,
                                factor,
                            } if *factor > 1.0 => {
                                prof.imp_amp += (factor - 1.0) * 0.8;
                            }
                            _ => {}
                        }
                    }
                }
                _ => {}
            }
        }
    }
    prof
}

/// Plan- and deck-calculated weights for `s` (`search.weights_for`).
///
/// Computes marginal resource values (`imp_rate`, `imp`, `motivation`, `genki`, `mot_genki`,
/// `no_genki`, `good_excess`) directly from the actual cards in `s.cards`, scheduled stage
/// gimmicks in `s.delayed`, and remaining battle horizon `s.max_turns` once per search.
pub fn weights_for(s: &State) -> PlanWeights {
    weights_for_with_base(s, PlanWeights::for_plan(plan_of(s)))
}

/// Apply deck- and schedule-derived mechanic scaling to an explicit base [`PlanWeights`].
///
/// Preserves Logic (`imp_rate`/`motivation`/`genki`) scaling and Sense (`good_excess`)
/// gating when custom per-loadout `base` weights are supplied.
pub fn weights_for_with_base(s: &State, mut w: PlanWeights) -> PlanWeights {
    let plan = plan_of(s);
    if !w.timed {
        return w;
    }
    let prof = compute_deck_profile(s);
    let turns_f = s.max_turns.max(1) as f64;
    let d_f = prof.non_trouble.max(1) as f64;
    let rep_cycles = (1.5 * turns_f / d_f).min(turns_f);

    match plan {
        "ロジック" => {
            // Scale deck-calculated resource weights relative to canonical pre-tuning Logic
            // baselines (imp=1.3, imp_rate=0.5, motivation=10.0, mot_genki=1.0, genki=1.0,
            // no_genki=1.0, trig=0.8) so baseline PlanWeights::logic() is bit-exact while
            // SPSA overrides and tuned constants scale both 好印象 and やる気 decks cleanly.
            let imp_scale = w.imp / 1.3;
            let imp_rate_scale = w.imp_rate / 0.5;
            let mot_scale = w.motivation / 10.0;
            let mot_genki_scale = w.mot_genki;
            let genki_scale = w.genki;
            let no_genki_scale = w.no_genki;

            w.imp_rate = (prof.imp_gain_total / turns_f).clamp(0.5, 16.0) * imp_rate_scale;
            w.imp = (1.0 + 0.35 * prof.imp_amp + 0.30 * prof.imp_trig_pct).clamp(1.0, 1.8)
                * imp_scale;
            let base_mot_genki = prof.mot_genki_rate.clamp(0.0, 1.5);
            w.mot_genki = base_mot_genki * mot_genki_scale;
            let genki_payoff =
                prof.genki_once_pct + prof.genki_rep_pct * rep_cycles + prof.mot_once_pct;
            w.motivation = (0.4
                + 0.85 * base_mot_genki * genki_payoff
                + if prof.has_mot_gimmick { 1.5 } else { 0.0 })
            .clamp(0.4, 10.0)
                * mot_scale;
            w.genki = (0.35 + 0.12 * genki_payoff).clamp(0.35, 1.0) * genki_scale;
            w.no_genki = (0.2 + 0.15 * genki_payoff).clamp(0.2, 1.0) * no_genki_scale;
            if prof.imp_trig_pct > 0.0 {
                w.trig *= 1.25;
            }
        }
        "センス" => {
            if !prof.has_perfect && !prof.has_good_gimmick {
                w.good_excess = 0.0;
            }
        }
        _ => {}
    }
    w
}

// POLICY[BATTLE-04] Fallback prices for lesson resources.
pub const LESSON_HP_WEIGHT: f64 = 10.0;
pub const LESSON_DRINK_WEIGHT: f64 = 200.0;
pub const LESSON_VALUE_DRINK_HOLD: f64 = 15.0;
// POLICY[BATTLE-16] Give unpriced inventory a small heuristic bonus.
pub const W_DRINK_HOLD: f64 = 0.5;

/// Effective post-lesson HP accounting for `+REST_HEAL` (+2) per remaining turn
/// after early `PERFECT` completion, capped at `s.max_stamina`.
#[inline]
pub fn lesson_effective_end_hp(s: &State) -> i32 {
    if s.perfect_score.is_some_and(|p| s.score >= p) {
        let rem_turns = s.max_turns.saturating_sub(s.turn) as i32;
        (s.stamina + REST_HEAL * rem_turns).min(s.max_stamina.max(s.stamina))
    } else {
        s.stamina
    }
}

/// A consumed slot becomes None. Keep values aligned even if a middle drink was used.
#[inline]
fn lesson_drink_reserve(s: &State) -> Option<f64> {
    let u = s.utility()?;
    let values = u.drink_values.as_ref()?;
    Some(
        s.drinks
            .iter()
            .enumerate()
            .filter(|(_, d)| d.is_some())
            .map(|(i, _)| values.get(i).copied().unwrap_or(u.drink_weight))
            .sum(),
    )
}

/// Exact `E[Eval]` continuation value of all surviving P-drinks in a unified `LessonUtility`.
#[inline]
fn lesson_drink_eval(s: &State, le: &crate::state::LessonUtility) -> f64 {
    let values = s.utility().and_then(|u| u.drink_values.as_deref());
    le.eval_drinks(&s.drinks, values)
}

// POLICY[BATTLE-04] Smooth progress toward the cap and reward held resources.
/// Lesson interior heuristic value: in unified `E[Eval]` mode (`u.lesson_eval`), maps projected
/// lesson score (capped smoothly at `perfect_score` with zero marginal value for overkill),
/// piecewise surviving HP continuation value, and per-slot drink continuation value into a single
/// common `評価値` unit so interior rollouts spend drinks only when CLEAR/PERFECT gain exceeds
/// the drink's carry-over value.
#[inline]
fn lesson_heuristic_value(s: &State, v: f64, rem_drinks: usize) -> f64 {
    if let Some(le) = s.utility().and_then(|u| u.lesson_eval.as_ref()) {
        let cap = s.perfect_score.or(s.clear_score);
        let est = match cap {
            Some(p) => {
                let p_f = p as f64;
                if s.score >= p {
                    p_f
                } else {
                    let gap = (p_f - s.score as f64).max(0.0);
                    let fut = if v <= 0.0 {
                        v
                    } else if v <= 0.85 * gap {
                        v
                    } else {
                        let over = v - 0.85 * gap;
                        0.85 * gap + 0.15 * gap * (over / (over + 0.30 * gap.max(1.0)))
                    };
                    (s.score as f64 + fut).clamp(0.0, p_f)
                }
            }
            None => (s.score as f64 + v).max(0.0),
        };
        let end_hp = lesson_effective_end_hp(s);
        let hp_tie = 1e-3 * (end_hp as f64 / (s.max_stamina.max(end_hp) as f64 + 1.0));
        return le.eval_score_interior(est, s.clear_score, s.perfect_score)
            + le.eval_hp(end_hp)
            + lesson_drink_eval(s, le)
            + hp_tie
            + 1e-4 * rem_drinks as f64;
    }
    let reserve = lesson_drink_reserve(s);
    let cap = s.perfect_score.or_else(|| reserve.and(s.clear_score));
    let est = match cap {
        Some(p) => {
            let gap = (p as f64 - s.score as f64).max(0.0);
            let fut = if v > 0.0 {
                gap * (v / (v + gap.max(1.0)))
            } else {
                v
            };
            s.score.min(p) as f64 + fut
        }
        None => s.score as f64 + v,
    };
    let (hp_scale, drink_scale) = match s.utility() {
        Some(u) => (
            u.hp_weight / LESSON_HP_WEIGHT,
            u.drink_weight / LESSON_DRINK_WEIGHT,
        ),
        None => (1.0, 1.0),
    };
    est + (0.3 * hp_scale) * s.stamina as f64
        + reserve.unwrap_or((LESSON_VALUE_DRINK_HOLD * drink_scale) * rem_drinks as f64)
}

/// Safety cushion above `perfect_score` required before equal-`E[Eval]` `PERFECT` tie-breakers
/// (`hp_tie`, `drink_tie`, `perfect_tie`) can beat a higher-scoring play.
///
/// Guards against small live EOT/state-drift overestimates (e.g., `+10` pts on a `550`-pt lesson)
/// turning a guaranteed `PERFECT` into a `CLEAR` when `SKIP` wins a `1e-3` HP tie-break.
#[inline]
pub fn lesson_perfect_safety_margin(perfect_score: i64) -> f64 {
    (0.03 * perfect_score.max(0) as f64).max(15.0)
}

// POLICY[BATTLE-04] Tier and carry preferences value the result beyond raw points.
/// Terminal utility for produce lessons (`search.lesson_outcome` in Python).
///
/// When `u.lesson_eval` is attached (unified `E[Eval]` mode), evaluates exact `評価値`:
/// `eval_score(score)` (capped at `perfect_score` with 0 marginal value for overkill) +
/// piecewise surviving HP continuation `eval_hp(effective_end_hp)` + per-slot `E[Eval]`
/// drink continuation values, plus a `1e-2` `PERFECT` safety-cushion bonus over
/// `[perfect_score, perfect_score + margin]` and tiny (`<= 1e-3`) tie-breakers favoring more
/// bottles, higher HP, and earlier PERFECT with fewer card plays.
pub fn lesson_outcome(s: &State) -> f64 {
    let rem_drinks = s.remaining_drinks() as f64;
    if let Some(le) = s.utility().and_then(|u| u.lesson_eval.as_ref()) {
        let end_hp = lesson_effective_end_hp(s);
        let score_eval = le.eval_score(s.score, s.clear_score, s.perfect_score);
        let hp_eval = le.eval_hp(end_hp);
        let drink_eval = lesson_drink_eval(s, le);
        // POLICY[BATTLE-05] Break equal E[Eval] outcomes by final-turn PERFECT safety cushion,
        // then retained HP, bottles, timing and play count. Non-final-turn PERFECTs (`turn < max_turns`)
        // already have remaining turns as a safety net and receive full cushion (`1.0`); final-turn
        // PERFECTs (`turn >= max_turns`) ramp `1e-2 * cushion` over `[perfect_score, perfect_score + margin]`
        // so a borderline final-turn SKIP cannot win a `1e-3` HP tie-break over a clean PERFECT, while
        // once both plays clear `perfect_score + margin` the bonus saturates and `hp_tie` / `perfect_tie` decide.
        let perfect_cushion_tie = match s.perfect_score {
            Some(p) if p > 0 && s.score >= p => {
                let cushion = if s.turn < s.max_turns {
                    1.0
                } else {
                    let margin = lesson_perfect_safety_margin(p);
                    ((s.score - p) as f64 / margin).clamp(0.0, 1.0)
                };
                1e-2 * cushion
            }
            _ => 0.0,
        };
        let hp_tie = 1e-3 * (end_hp as f64 / (s.max_stamina.max(end_hp) as f64 + 1.0));
        let drink_tie = 1e-4 * rem_drinks;
        let perfect_tie = if s.perfect_score.is_some_and(|p| s.score >= p) {
            let rem_turns = s.max_turns.saturating_sub(s.turn) as f64;
            let fewer_plays = 1.0 / (2.0 + s.cards_used.max(0) as f64);
            1e-4 * (rem_turns + fewer_plays) / (s.max_turns as f64 + 1.0)
        } else {
            0.0
        };
        return score_eval
            + hp_eval
            + drink_eval
            + perfect_cushion_tie
            + hp_tie
            + drink_tie
            + perfect_tie;
    }
    let (hp_weight, drink_weight) = match s.utility() {
        Some(u) => (u.hp_weight, u.drink_weight),
        None => (LESSON_HP_WEIGHT, LESSON_DRINK_WEIGHT),
    };
    let goal = s.perfect_score.or(s.clear_score);
    let reserve = lesson_drink_reserve(s);
    // When a paired exam forecast exists, both sides are in raw lesson stat points.
    // A tier bonus would dwarf the actual benefit of a one-point PERFECT upgrade.
    // Resolve exactly equivalent outcomes in favor of keeping more options.
    // POLICY[BATTLE-05] Favor more bottles at equal forecast value.
    let saved = reserve.map(|v| v + 1e-6 * rem_drinks);
    let Some(g) = goal else {
        return s.score as f64
            + hp_weight * s.stamina as f64
            + saved.unwrap_or(drink_weight * rem_drinks);
    };
    let tier = 1000.0_f64.max(2.0 * g as f64);
    if let Some(p) = s.perfect_score {
        if s.score >= p {
            let rem_turns = s.max_turns.saturating_sub(s.turn) as f64;
            let end_hp = lesson_effective_end_hp(s);
            // Produce sets hp_weight to zero so saving HP never competes with score
            // progress. Once PERFECT is reached, break ties by actual HP after the
            // unused-turn refund, then by earlier finish and fewer card plays. This
            // lets Rest win on passive finishes without rewarding a speculative skip.
            // POLICY[BATTLE-05] Break close PERFECT finishes by HP, timing and play count.
            let finish = if hp_weight == 0.0 {
                let fewer_plays = 1.0 / (2.0 + s.cards_used.max(0) as f64);
                let early = (rem_turns + fewer_plays) / (s.max_turns as f64 + 1.0);
                0.1 * (end_hp as f64 + early) / (s.max_stamina.max(end_hp) as f64 + 1.0)
            } else {
                hp_weight * end_hp as f64 + 1e-3 * rem_turns
            };
            return p as f64 + saved.unwrap_or(2.0 * tier + drink_weight * rem_drinks) + finish;
        }
    }
    if let Some(held) = saved {
        // Same pre-growth gain as produce_sim. Without a known PERFECT do not
        // extrapolate extra stat gain past the last verified target.
        let gain = if s.clear_score.is_some_and(|c| s.score < c) {
            (s.score / 2).max(10)
        } else {
            s.score.min(g)
        };
        return gain as f64 + held + 0.05 * hp_weight * s.stamina as f64;
    }
    if let Some(c) = s.clear_score {
        if s.score >= c {
            return tier
                + s.score as f64
                + (0.05 * hp_weight) * s.stamina as f64
                + 0.75 * drink_weight * rem_drinks;
        }
    }
    s.score as f64 + 0.25 * drink_weight * rem_drinks
}

/// Terminal utility for any battle state (lessons use `lesson_outcome`; exams use `s.utility()` if set, else raw `s.score`).
#[inline]
pub fn terminal_utility(s: &State) -> f64 {
    if s.is_lesson {
        return lesson_outcome(s);
    }
    match s.utility() {
        Some(u) => u.eval(s.score, s.stamina, s.remaining_drinks()),
        None => s.score as f64,
    }
}

/// Interior exam heuristic utility: maps projected raw score + current turn-rest-adjusted HP +
/// remaining drinks through `s.utility()` when set, or returns raw `s.score + fut_score` when `None`.
#[inline]
fn exam_interior_utility(s: &State, fut_score: f64, rem_drinks: usize) -> f64 {
    let Some(u) = s.utility() else {
        return s.score as f64 + fut_score;
    };
    let est_score = (s.score as f64 + fut_score).max(0.0);
    // POLICY[BATTLE-15] Credit potential turn-end recovery before finishing the line.
    let eff_hp = if !s.turn_over {
        (s.stamina + REST_HEAL).min(s.max_stamina.max(s.stamina))
    } else {
        s.stamina
    };
    u.eval_interior(est_score, eff_hp, rem_drinks)
}

// POLICY[BATTLE-03] Estimate remaining points from resources and average multipliers.
/// Heuristic state value with weights `w` (`search.value`).
#[inline]
pub fn value(s: &State, w: &PlanWeights) -> f64 {
    if s.is_lesson && (s.done || s.is_lesson_perfect()) {
        return lesson_outcome(s);
    }
    if w.timed {
        return value_timed(s, w);
    }
    let left = s.max_turns as i32 - s.turn as i32 + if s.turn_over { 0 } else { 1 };
    if left <= 0 || s.done {
        return terminal_utility(s);
    }
    let start = s.turn.saturating_sub(1).min(s.mults.len());
    let mults = &s.mults[start..];
    let m = if mults.is_empty() {
        1.0
    } else {
        mults.iter().sum::<f64>() / mults.len() as f64
    };
    let imp = s.impression;
    let k = imp.min(left) as f64;
    let mut v = w.imp * (k * imp as f64 - k * (k - 1.0) * 0.5);
    v += w.focus * s.focus as f64 * left.min(w.focus_h) as f64;
    v += w.good * s.good.min(left) as f64 + w.perfect * s.perfect.min(left) as f64;
    v += w.motivation * s.motivation as f64 * left.min(w.mot_h) as f64;
    v += w.genki * s.genki as f64 + w.stamina * s.stamina as f64 + w.fullpower * s.fullpower as f64;
    if w.good_focus != 0.0 {
        v += w.good_focus * s.good.min(left) as f64 * s.focus as f64;
    }
    if w.boost != 0.0 {
        let mut bsum = 0.0;
        for entry in &s.pct {
            if entry.kind == PctKind::ScoreBoost {
                let t = match entry.turns {
                    Some(t) if t > 0 => t.min(left),
                    _ => left,
                };
                bsum += entry.value * t as f64;
            }
        }
        if bsum != 0.0 {
            v += w.boost * bsum / 100.0 * (10.0 + s.focus as f64);
        }
    }
    if w.low != 0.0 {
        let deficit = (8 - s.stamina - s.genki).max(0) as f64;
        v += w.low * deficit * left.min(4) as f64;
    }
    if w.perfect_good != 0.0 {
        let pg = s.perfect.min(s.good).min(left) as f64;
        v += w.perfect_good * pg * s.good.min(left) as f64;
    }
    let rem_drinks = s.remaining_drinks();
    if rem_drinks > 0
        && !s.utility().is_some_and(|u| {
            u.drink_weight > 0.0
                || (s.is_lesson && (u.drink_values.is_some() || u.is_unified_lesson()))
        })
    {
        v += W_DRINK_HOLD * rem_drinks as f64;
    }
    if s.is_lesson {
        return lesson_heuristic_value(s, m * v, rem_drinks);
    }
    exam_interior_utility(s, m * v, rem_drinks)
}

#[derive(Clone, Copy)]
enum EffectEvalMode {
    /// Active installed trigger (`eval_triggers_val`).
    Trigger {
        fires: f64,
        rem_f: f64,
        w_foc: f64,
        w_mot_scale: f64,
    },
    /// Top-level pending delayed effect (`eval_delayed_val`).
    Delayed {
        at_turn: usize,
        at_end: bool,
        is_future: bool,
    },
    /// Branch body of a conditional delayed gimmick (`Delayed -> If { then }`).
    DelayedIf { dist: usize, rem_after: usize },
    /// Nested trigger body installed by a conditional delayed gimmick (`Delayed -> If -> Trigger`).
    DelayedIfTrigger { dist: usize, rem_after: usize },
}

#[derive(Clone, Copy)]
struct EffectEvalCtx<'a> {
    mode: EffectEvalMode,
    good_m: f64,
    tm_raw: f64,
    tm_eff: f64,
    max_m: f64,
    w: &'a PlanWeights,
    imp_rate: f64,
}

fn eval_delayed_if_cond(
    s: &State,
    cond: &Cond,
    at_turn: usize,
    at_end: bool,
    dist: usize,
    rew: f64,
) -> f64 {
    let dist_f = dist as f64;
    match cond {
        Cond::StaminaPct {
            op: CmpOp::Ge,
            value: thr,
        } => {
            let pct = 100.0 * s.stamina as f64 / s.max_stamina.max(1) as f64;
            let sat = if pct >= *thr {
                1.0
            } else {
                (1.0 - (thr - pct) / 30.0).max(0.0)
            };
            sat * rew / (1.0 + 0.15 * dist_f)
        }
        Cond::Res {
            res,
            op: CmpOp::Ge,
            value: thr,
        } if *thr > 0.0 => {
            let have = value_source_num(s, *res);
            let sat = if have >= *thr {
                1.0
            } else {
                (have / thr).clamp(0.0, 1.0) * 0.85
            };
            sat * rew / (1.0 + 0.10 * dist_f)
        }
        Cond::Res {
            res,
            op: CmpOp::Le,
            value: thr,
        } => {
            let have = value_source_num(s, *res);
            if have <= *thr {
                rew / (1.0 + 0.15 * dist_f)
            } else {
                0.0
            }
        }
        Cond::Active { res } => {
            if resource_num(s, *res) > 0.0 {
                rew / (1.0 + 0.15 * dist_f)
            } else {
                0.0
            }
        }
        Cond::LastType { name, negate }
            if (at_turn == s.turn + 1 && !at_end) || (at_turn == s.turn && at_end) =>
        {
            if (s.last_type == Some(*name)) ^ *negate {
                rew
            } else {
                0.0
            }
        }
        _ => 0.0,
    }
}

/// Exhaustive heuristic value for a single `Effect` across trigger, delayed, and conditional
/// delayed contexts. Every `Effect` variant is matched explicitly (no `_ =>` wildcard) so adding
/// a new AST effect triggers a compile error until explicitly priced or documented as `0.0`.
fn eval_effect_value(s: &State, effect: &Effect, ctx: &EffectEvalCtx<'_>) -> f64 {
    match effect {
        Effect::Score {
            value,
            times,
            focus_mult,
            good_mult,
            enth_mult,
            fp_pct: _,
            per_used: _,
        } => match ctx.mode {
            EffectEvalMode::Trigger { fires, .. } => {
                let hit = (*value as f64
                    + s.focus as f64 * focus_mult
                    + s.enthusiasm as f64 * enth_mult)
                    * (*times as f64)
                    * ctx.good_m;
                fires * hit * ctx.tm_eff
            }
            EffectEvalMode::Delayed { .. } => {
                let gm = if s.good > 0 {
                    ctx.good_m.powf(*good_mult)
                } else {
                    1.0
                };
                let hit = (*value as f64 + s.focus as f64 * focus_mult) * (*times as f64) * gm;
                hit * ctx.tm_eff * 0.85
            }
            // Conditional delayed `If` / nested `Trigger` branches do not currently price flat Score.
            EffectEvalMode::DelayedIf { .. } | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::ScorePct { res, pct, per: _ } => match ctx.mode {
            EffectEvalMode::Trigger { fires, rem_f, .. } => match res {
                ValueSource::Genki => {
                    fires
                        * (pct / 100.0)
                        * (s.genki as f64 + s.motivation as f64 * rem_f * 0.4)
                        * ctx.tm_eff
                }
                ValueSource::Impression => {
                    fires
                        * (pct / 100.0)
                        * (s.impression as f64 + 0.5 * ctx.imp_rate * rem_f)
                        * ctx.tm_eff
                }
                ValueSource::Motivation => {
                    fires * (pct / 100.0) * s.motivation as f64 * ctx.tm_eff
                }
                ValueSource::ConsumedStamina => {
                    fires * (pct / 100.0) * s.consumed_stamina as f64 * ctx.tm_eff
                }
                ValueSource::ConsumedGenki => {
                    fires * (pct / 100.0) * s.consumed_genki as f64 * ctx.tm_eff
                }
                ValueSource::ConsumedImpression => {
                    fires * (pct / 100.0) * s.consumed_impression as f64 * ctx.tm_eff
                }
                ValueSource::FullpowerTotal => {
                    fires * (pct / 100.0) * s.fullpower_total as f64 * ctx.tm_eff
                }
                // Unpriced ScorePct sources in trigger heuristic
                ValueSource::Focus
                | ValueSource::Good
                | ValueSource::Perfect
                | ValueSource::Fullpower
                | ValueSource::Stamina
                | ValueSource::Enthusiasm
                | ValueSource::Score => 0.0,
            },
            EffectEvalMode::Delayed { .. } => match res {
                ValueSource::Genki
                | ValueSource::Impression
                | ValueSource::Motivation
                | ValueSource::ConsumedStamina
                | ValueSource::ConsumedGenki
                | ValueSource::ConsumedImpression
                | ValueSource::FullpowerTotal => {
                    let src = value_source_num(s, *res);
                    if src != 0.0 {
                        (pct / 100.0) * src * ctx.tm_eff * 0.85
                    } else {
                        0.0
                    }
                }
                // Unpriced ScorePct sources in delayed heuristic
                ValueSource::Focus
                | ValueSource::Good
                | ValueSource::Perfect
                | ValueSource::Fullpower
                | ValueSource::Stamina
                | ValueSource::Enthusiasm
                | ValueSource::Score => 0.0,
            },
            EffectEvalMode::DelayedIf { dist, .. } => {
                let dist_f = dist as f64;
                match res {
                    ValueSource::Genki => {
                        (pct / 100.0)
                            * (s.genki as f64 + s.motivation as f64 * dist_f * 0.5)
                            * ctx.tm_eff
                            * 0.7
                    }
                    ValueSource::Motivation => {
                        (pct / 100.0) * s.motivation as f64 * ctx.tm_eff * 0.7
                    }
                    ValueSource::Impression => {
                        (pct / 100.0) * s.impression as f64 * ctx.tm_eff * 0.7
                    }
                    ValueSource::ConsumedStamina => {
                        (pct / 100.0) * s.consumed_stamina as f64 * ctx.tm_eff * 0.7
                    }
                    // Unpriced ScorePct sources in delayed-if heuristic
                    ValueSource::Focus
                    | ValueSource::Good
                    | ValueSource::Perfect
                    | ValueSource::Fullpower
                    | ValueSource::Stamina
                    | ValueSource::Enthusiasm
                    | ValueSource::Score
                    | ValueSource::FullpowerTotal
                    | ValueSource::ConsumedGenki
                    | ValueSource::ConsumedImpression => 0.0,
                }
            }
            EffectEvalMode::DelayedIfTrigger { dist, rem_after } => match res {
                ValueSource::Genki => {
                    (rem_after as f64)
                        * (pct / 100.0)
                        * (s.genki as f64 + s.motivation as f64 * (dist as f64) * 0.4)
                        * ctx.tm_raw
                        * 0.5
                }
                // Unpriced ScorePct sources in nested delayed-if trigger heuristic
                ValueSource::Impression
                | ValueSource::Focus
                | ValueSource::Motivation
                | ValueSource::Good
                | ValueSource::Perfect
                | ValueSource::Fullpower
                | ValueSource::Stamina
                | ValueSource::Enthusiasm
                | ValueSource::Score
                | ValueSource::FullpowerTotal
                | ValueSource::ConsumedGenki
                | ValueSource::ConsumedImpression
                | ValueSource::ConsumedStamina => 0.0,
            },
        },
        Effect::Gain {
            res,
            amount,
            mot_mult,
            fixed,
            per_used: _,
            turns: _,
        } => match ctx.mode {
            EffectEvalMode::Trigger {
                fires,
                rem_f,
                w_foc,
                w_mot_scale,
            } => match res {
                Resource::Motivation => fires * amount * (rem_f * 0.5) * w_mot_scale * ctx.tm_raw,
                Resource::Focus => fires * amount * (rem_f * 0.5) * w_foc * ctx.tm_raw,
                Resource::Impression => fires * amount * (rem_f * 0.5) * ctx.w.imp * ctx.tm_raw,
                Resource::Good => fires * amount * 30.0 * ctx.tm_raw,
                Resource::Genki => {
                    let g = amount
                        + if *fixed {
                            0.0
                        } else {
                            s.motivation as f64 * mot_mult
                        };
                    fires * g * 1.5 * ctx.tm_raw
                }
                // Unpriced Gain resources in trigger heuristic
                Resource::Perfect
                | Resource::Fullpower
                | Resource::Stamina
                | Resource::Enthusiasm => 0.0,
            },
            // Top-level delayed Gain (plan-parameterized for Good; other resources unpriced).
            EffectEvalMode::Delayed { .. } => match res {
                Resource::Good if ctx.w.delayed_gain_good != 0.0 => {
                    amount * ctx.w.good * ctx.w.delayed_gain_good * ctx.tm_raw
                }
                Resource::Good
                | Resource::Focus
                | Resource::Perfect
                | Resource::Impression
                | Resource::Motivation
                | Resource::Genki
                | Resource::Fullpower
                | Resource::Stamina
                | Resource::Enthusiasm => 0.0,
            },
            EffectEvalMode::DelayedIf { rem_after, .. } => match res {
                Resource::Motivation => {
                    amount * (rem_after.min(12) as f64) * ctx.w.motivation.max(0.5) * ctx.tm_raw
                }
                Resource::Focus => amount * (rem_after.min(12) as f64) * 10.0 * ctx.tm_raw,
                Resource::Good => amount * 40.0 * ctx.tm_raw,
                Resource::Perfect => amount * 35.0 * ctx.tm_raw,
                Resource::Impression => {
                    amount * (rem_after.min(12) as f64) * ctx.w.imp * ctx.tm_raw
                }
                Resource::Genki => {
                    let g = amount
                        + if *fixed {
                            0.0
                        } else {
                            s.motivation as f64 * mot_mult
                        };
                    g * 1.5 * ctx.tm_raw
                }
                // Unpriced Gain resources in delayed-if heuristic
                Resource::Fullpower | Resource::Stamina | Resource::Enthusiasm => 0.0,
            },
            EffectEvalMode::DelayedIfTrigger { rem_after, .. } => match res {
                Resource::Motivation | Resource::Focus | Resource::Good | Resource::Genki => {
                    (rem_after as f64) * amount * 15.0 * ctx.tm_raw
                }
                // Unpriced Gain resources in nested delayed-if trigger heuristic
                Resource::Impression
                | Resource::Perfect
                | Resource::Fullpower
                | Resource::Stamina
                | Resource::Enthusiasm => 0.0,
            },
        },
        Effect::MulRes { res, factor } => match ctx.mode {
            EffectEvalMode::DelayedIf { dist, rem_after } if *factor > 1.0 => {
                let dist_f = dist as f64;
                let rem_f = rem_after as f64;
                match res {
                    Resource::Genki => {
                        (factor - 1.0)
                            * (s.genki as f64 + s.motivation as f64 * dist_f * 0.5)
                            * ctx.max_m
                            * 1.5
                    }
                    Resource::Impression => {
                        let proj_imp = s.impression as f64 + ctx.imp_rate * dist_f;
                        (factor - 1.0) * proj_imp * rem_f * ctx.w.imp * ctx.tm_raw
                    }
                    // Unpriced MulRes targets in delayed-if heuristic
                    Resource::Focus
                    | Resource::Motivation
                    | Resource::Good
                    | Resource::Perfect
                    | Resource::Fullpower
                    | Resource::Stamina
                    | Resource::Enthusiasm => 0.0,
                }
            }
            EffectEvalMode::Trigger { .. }
            | EffectEvalMode::Delayed { .. }
            | EffectEvalMode::DelayedIf { .. }
            | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::Buff {
            kind,
            value,
            turns,
            per: _,
        } => match ctx.mode {
            EffectEvalMode::Trigger { fires, .. } => {
                if kind == "score_boost" {
                    fires * (value / 100.0) * 15.0 * ctx.tm_raw
                } else {
                    0.0
                }
            }
            EffectEvalMode::DelayedIf { rem_after, .. } => match kind.as_str() {
                "score_boost" => {
                    let bt = turns
                        .map(|t| (t.max(0) as usize).min(rem_after))
                        .unwrap_or(rem_after) as f64;
                    let scale = (s.genki as f64 * 0.5
                        + s.motivation as f64 * 4.0
                        + s.impression as f64 * 3.0
                        + s.focus as f64 * 8.0
                        + s.good as f64 * 4.0)
                        .max(60.0);
                    (value / 100.0) * scale * bt * ctx.tm_raw * 0.35
                }
                "gain_focus" | "gain_motivation" | "gain_impression" | "gain_genki" => {
                    (value / 100.0) * 18.0 * (rem_after.min(6) as f64) * ctx.tm_raw
                }
                "debuff_immune" => value.min(5.0) * 20.0 * ctx.tm_raw,
                "debuff_cure" => value * 30.0 * (s.debuff_order.len().min(6) as f64) * ctx.tm_raw,
                "cost_add" | "whim" | "no_active" | "no_mental" | "no_card" | "slump"
                | "double_cost" | "res_cost_up" | "bad" | "anxiety" | "no_genki" => {
                    let dt = turns
                        .map(|t| (t.max(0) as usize).min(rem_after))
                        .unwrap_or(rem_after)
                        .max(1) as f64;
                    -35.0 * dt * ctx.tm_raw
                }
                _ => 0.0,
            },
            EffectEvalMode::Delayed { .. } | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::Draw { n } => match ctx.mode {
            EffectEvalMode::Trigger { fires, .. } => {
                if ctx.w.trig_draw != 0.0 {
                    fires * (*n as f64) * ctx.w.trig_draw * ctx.tm_raw
                } else {
                    0.0
                }
            }
            EffectEvalMode::Delayed { .. } => *n as f64 * 12.0 * ctx.tm_raw,
            // DelayedIf / DelayedIfTrigger Draw currently unpriced.
            EffectEvalMode::DelayedIf { .. } | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::ExtraPlay { n } => match ctx.mode {
            EffectEvalMode::Trigger { fires, .. } => {
                if ctx.w.trig_extra_play != 0.0 {
                    fires * (*n as f64) * ctx.w.trig_extra_play * ctx.tm_raw
                } else {
                    0.0
                }
            }
            EffectEvalMode::Delayed { .. } => {
                if ctx.w.delayed_extra_play != 0.0 {
                    (*n as f64) * ctx.w.delayed_extra_play * ctx.tm_raw
                } else {
                    0.0
                }
            }
            EffectEvalMode::DelayedIf { .. } => *n as f64 * 80.0 * ctx.max_m,
            // DelayedIfTrigger ExtraPlay currently unpriced.
            EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::ExtraTurn { n } => match ctx.mode {
            EffectEvalMode::DelayedIf { .. } => *n as f64 * 80.0 * ctx.max_m,
            EffectEvalMode::DelayedIfTrigger { rem_after, .. } => {
                (rem_after.min(2) as f64) * (*n as f64) * 100.0 * ctx.max_m
            }
            EffectEvalMode::Trigger { .. } | EffectEvalMode::Delayed { .. } => 0.0,
        },
        Effect::Zone { op, .. } => match ctx.mode {
            EffectEvalMode::DelayedIf { .. } if op == "unremove" => {
                120.0 * (s.removed.len().min(6) as f64) * ctx.max_m
            }
            EffectEvalMode::Trigger { .. }
            | EffectEvalMode::Delayed { .. }
            | EffectEvalMode::DelayedIf { .. }
            | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::If { cond, then } => match ctx.mode {
            EffectEvalMode::Delayed {
                at_turn,
                at_end,
                is_future: true,
            } => {
                let dist = at_turn.saturating_sub(s.turn);
                let rem_after = s.max_turns.saturating_sub(at_turn) + 1;
                let if_ctx = EffectEvalCtx {
                    mode: EffectEvalMode::DelayedIf { dist, rem_after },
                    ..*ctx
                };
                let rew: f64 = then
                    .iter()
                    .map(|te| eval_effect_value(s, te, &if_ctx))
                    .sum();
                if rew == 0.0 {
                    return 0.0;
                }
                eval_delayed_if_cond(s, cond, at_turn, at_end, dist, rew)
            }
            EffectEvalMode::Trigger { .. }
            | EffectEvalMode::Delayed {
                is_future: false, ..
            }
            | EffectEvalMode::DelayedIf { .. }
            | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        Effect::Trigger(tr) => match ctx.mode {
            EffectEvalMode::DelayedIf { dist, rem_after } => {
                let trig_ctx = EffectEvalCtx {
                    mode: EffectEvalMode::DelayedIfTrigger { dist, rem_after },
                    ..*ctx
                };
                tr.then
                    .iter()
                    .map(|sub| eval_effect_value(s, sub, &trig_ctx))
                    .sum()
            }
            EffectEvalMode::Trigger { .. }
            | EffectEvalMode::Delayed { .. }
            | EffectEvalMode::DelayedIfTrigger { .. } => 0.0,
        },
        // Unparsed effect text: no heuristic value.
        Effect::Unknown { .. } => 0.0,
        // Resource consumption / overwrite / conversion: unpriced in trigger & delayed heuristics.
        Effect::Consume { .. } | Effect::SetRes { .. } | Effect::Convert { .. } => 0.0,
        // Stamina recovery / loss: unpriced in trigger & delayed heuristics.
        Effect::Heal { .. } | Effect::LoseStamina { .. } => 0.0,
        // Stance transition: unpriced in trigger & delayed heuristics.
        Effect::Stance { .. } => 0.0,
        // Card modification & next-card buffs: unpriced in trigger & delayed heuristics.
        Effect::CardMod(..) | Effect::RepeatNext { .. } | Effect::NextCost { .. } => 0.0,
        // Nested delayed scheduling: unpriced in trigger & delayed heuristics.
        Effect::Delayed { .. } => 0.0,
        // Stage-start / growth / replay hooks: resolved outside per-turn trigger/delayed value.
        Effect::StageStart { .. } | Effect::Growth { .. } | Effect::Replay { .. } => 0.0,
        // Card-level metadata items (normally lifted out of `rules` by the compiler): no runtime effect.
        Effect::UseCond { .. }
        | Effect::ResCost { .. }
        | Effect::StaminaCostLine { .. }
        | Effect::StartInHand {}
        | Effect::OnceLine {} => 0.0,
    }
}

// POLICY[BATTLE-03] Approximate future trigger rewards without playing the line.
fn eval_triggers_val(
    s: &State,
    n: usize,
    avg_m: f64,
    eff_avg_m: f64,
    max_m: f64,
    w: &PlanWeights,
    imp_rate: f64,
) -> f64 {
    let mut val = 0.0;
    let cur_t = if s.turn_over {
        s.turn
    } else {
        s.turn.saturating_sub(1)
    };
    let good_m = if s.good > 0 {
        1.5 + if s.perfect > 0 {
            0.1 * s.good as f64
        } else {
            0.0
        }
    } else {
        1.0
    };
    let w_foc = w.focus * 0.5;
    let w_mot_scale = w.mot_genki * 2.0;
    for tr in s.triggers.iter() {
        let rem_t = match tr.expiry {
            None => n,
            Some(exp) => exp.saturating_sub(cur_t).min(n),
        };
        if rem_t == 0 {
            continue;
        }
        let rem_f = rem_t as f64;
        let trig = &tr.trigger;
        let mut fires = match trig.event {
            TriggerEvent::TurnStart | TriggerEvent::TurnEnd | TriggerEvent::TurnDrawn => rem_f,
            TriggerEvent::Use => {
                if trig.filter == "active" || trig.filter == "mental" {
                    0.75 * rem_f
                } else {
                    1.3 * rem_f
                }
            }
            TriggerEvent::EveryUse => 1.3 * rem_f / trig.n.max(1) as f64,
            TriggerEvent::EveryTurns => rem_f / trig.n.max(1) as f64,
            _ => 0.5 * rem_f,
        };
        if let Some(left) = tr.left {
            fires = fires.min(left.max(0) as f64);
        }
        if fires <= 0.0 {
            continue;
        }
        if trig.cond.is_some() {
            fires *= 0.7;
        }
        let ctx = EffectEvalCtx {
            mode: EffectEvalMode::Trigger {
                fires,
                rem_f,
                w_foc,
                w_mot_scale,
            },
            good_m,
            tm_raw: avg_m,
            tm_eff: eff_avg_m,
            max_m,
            w,
            imp_rate,
        };
        for e in &trig.then {
            val += eval_effect_value(s, e, &ctx);
        }
    }
    val
}

fn value_source_num(s: &State, res: ValueSource) -> f64 {
    match res {
        ValueSource::Genki => s.genki as f64,
        ValueSource::Impression => s.impression as f64,
        ValueSource::Focus => s.focus as f64,
        ValueSource::Motivation => s.motivation as f64,
        ValueSource::Good => s.good as f64,
        ValueSource::Perfect => s.perfect as f64,
        ValueSource::Fullpower => s.fullpower as f64,
        ValueSource::Stamina => s.stamina as f64,
        ValueSource::Enthusiasm => s.enthusiasm as f64,
        ValueSource::Score => s.score as f64,
        ValueSource::FullpowerTotal => s.fullpower_total as f64,
        ValueSource::ConsumedGenki => s.consumed_genki as f64,
        ValueSource::ConsumedImpression => s.consumed_impression as f64,
        ValueSource::ConsumedStamina => s.consumed_stamina as f64,
    }
}

fn resource_num(s: &State, res: Resource) -> f64 {
    match res {
        Resource::Genki => s.genki as f64,
        Resource::Impression => s.impression as f64,
        Resource::Focus => s.focus as f64,
        Resource::Motivation => s.motivation as f64,
        Resource::Good => s.good as f64,
        Resource::Perfect => s.perfect as f64,
        Resource::Fullpower => s.fullpower as f64,
        Resource::Stamina => s.stamina as f64,
        Resource::Enthusiasm => s.enthusiasm as f64,
    }
}

// POLICY[BATTLE-03] Estimate scheduled effects using current resources.
fn eval_delayed_val(
    s: &State,
    start: usize,
    eff_fut: &[f64],
    avg_m: f64,
    eff_avg_m: f64,
    max_m: f64,
    w: &PlanWeights,
) -> f64 {
    let mut val = 0.0;
    let good_m = if s.good > 0 {
        1.5 + if s.perfect > 0 {
            0.1 * s.good as f64
        } else {
            0.0
        }
    } else {
        1.0
    };
    let imp_rate = if w.imp_rate > 0.0 { w.imp_rate } else { 0.5 };
    for entry in &s.delayed {
        if entry.at_turn > s.max_turns {
            continue;
        }
        let idx = entry.at_turn.saturating_sub(1);
        let tm_raw = if entry.at_turn > 0 && idx < s.mults.len() {
            s.mults[idx]
        } else {
            avg_m
        };
        let tm_eff = if entry.at_turn > 0 && idx >= start && idx - start < eff_fut.len() {
            eff_fut[idx - start]
        } else {
            eff_avg_m
        };
        let is_future = entry.at_turn > s.turn || (entry.at_turn == s.turn && entry.at_end);
        let ctx = EffectEvalCtx {
            mode: EffectEvalMode::Delayed {
                at_turn: entry.at_turn,
                at_end: entry.at_end,
                is_future,
            },
            good_m,
            tm_raw,
            tm_eff,
            max_m,
            w,
            imp_rate,
        };
        for e in entry.effects.iter() {
            val += eval_effect_value(s, e, &ctx);
        }
    }
    val
}

// POLICY[BATTLE-03] Time-weight resources and finishers against future multipliers.
/// Schedule-aware heuristic state value (`search.value_timed`).
pub fn value_timed(s: &State, w: &PlanWeights) -> f64 {
    if s.is_lesson && (s.done || s.is_lesson_perfect()) {
        return lesson_outcome(s);
    }
    let start = if s.turn_over {
        s.turn
    } else {
        s.turn.saturating_sub(1)
    };
    let end = s.max_turns.min(s.mults.len());
    if start >= end || s.done {
        return terminal_utility(s);
    }
    let fut = &s.mults[start..end];
    let n = fut.len();
    let n_f = n as f64;
    let mut pre = SmallVec::<[f64; 32]>::with_capacity(n + 1);
    pre.push(0.0);
    let mut max_m = 0.0f64;
    for &x in fut {
        pre.push(pre[pre.len() - 1] + x);
        if x > max_m {
            max_m = x;
        }
    }
    let sum_k = |k: i32| -> f64 { pre[k.clamp(0, n as i32) as usize] };
    let avg_m = pre[n] / n_f;
    let cur_m = fut[0];

    // Exact per-turn effective multipliers (`fut[i] * score_boost * score_down`), accounting for
    // finite buff expiry at the end of the current turn when `s.turn_over` is true.
    let mut sb_per = SmallVec::<[f64; 32]>::from_elem(0.0, n);
    let mut sd_per = SmallVec::<[f64; 32]>::from_elem(0.0, n);
    let mut imp_extra_sum = 0.0;
    let mut imp_boost_sum = 0.0;
    let mut bsum = 0.0;
    let mut gain_buff_v = 0.0;
    for entry in &s.pct {
        let tick_off = if s.turn_over && !entry.fresh { 1 } else { 0 };
        match &entry.kind {
            PctKind::ScoreBoost => {
                let rem = match entry.turns {
                    None => n,
                    Some(t) => ((t - tick_off).max(0) as usize).min(n),
                };
                bsum += entry.value * sum_k(rem as i32);
                let add = entry.value / 100.0;
                for slot in sb_per.iter_mut().take(rem) {
                    *slot += add;
                }
            }
            PctKind::ScoreDown => {
                let rem = match entry.turns {
                    None => n,
                    Some(t) => ((t - tick_off).max(0) as usize).min(n),
                };
                let add = entry.value / 100.0;
                for slot in sd_per.iter_mut().take(rem) {
                    *slot += add;
                }
            }
            PctKind::ImpressionExtra => imp_extra_sum += entry.value,
            PctKind::BoostImpression => imp_boost_sum += entry.value,
            PctKind::Gain(res) => {
                if w.buff != 0.0 {
                    let imp_rate = if w.imp_rate > 0.0 { w.imp_rate } else { 0.5 };
                    let kw = match res {
                        Resource::Motivation => (w.motivation * 2.0).max(2.0),
                        Resource::Impression => (w.imp * imp_rate * 2.5).max(4.0),
                        Resource::Genki => w.genki * 18.0,
                        Resource::Focus => w.focus * 2.35,
                        Resource::Good => w.good * w.pct_gain_good,
                        // Currently unpriced in baseline PlanWeights.
                        Resource::Perfect
                        | Resource::Fullpower
                        | Resource::Stamina
                        | Resource::Enthusiasm => 0.0,
                    };
                    if kw != 0.0 {
                        let rem = match entry.turns {
                            None => n,
                            Some(t) => ((t - tick_off).max(0) as usize).min(n),
                        };
                        if rem > 0 {
                            gain_buff_v += kw * (entry.value / 100.0) * rem as f64 * avg_m;
                        }
                    }
                }
            }
            PctKind::Add(res) => {
                if w.buff != 0.0 {
                    let kw = match res {
                        Resource::Good if w.pct_add_good != 0.0 => w.good * w.pct_add_good,
                        Resource::Good
                        | Resource::Focus
                        | Resource::Perfect
                        | Resource::Impression
                        | Resource::Motivation
                        | Resource::Genki
                        | Resource::Fullpower
                        | Resource::Stamina
                        | Resource::Enthusiasm => 0.0,
                    };
                    if kw != 0.0 {
                        let rem = match entry.turns {
                            None => n,
                            Some(t) => ((t - tick_off).max(0) as usize).min(n),
                        };
                        if rem > 0 {
                            gain_buff_v += kw * entry.value * rem as f64 * avg_m;
                        }
                    }
                }
            }
            PctKind::BoostFocus => {
                if w.buff != 0.0 && w.pct_boost_sense != 0.0 {
                    let rem = match entry.turns {
                        None => n,
                        Some(t) => ((t - tick_off).max(0) as usize).min(n),
                    };
                    if rem > 0 {
                        gain_buff_v += w.pct_boost_sense
                            * (entry.value / 100.0)
                            * (10.0 + s.focus as f64)
                            * sum_k(rem as i32);
                    }
                }
            }
            PctKind::BoostGood => {
                if w.buff != 0.0 && w.pct_boost_sense != 0.0 && s.good > 0 {
                    let rem = match entry.turns {
                        None => n,
                        Some(t) => ((t - tick_off).max(0) as usize).min(n),
                    };
                    let eff_rem = rem.min(s.good.max(0) as usize);
                    if eff_rem > 0 {
                        gain_buff_v += w.pct_boost_sense
                            * (entry.value / 100.0)
                            * (10.0 + s.focus as f64)
                            * sum_k(eff_rem as i32);
                    }
                }
            }
            // Currently unpriced in baseline value_timed (explicitly enumerated for exhaustiveness).
            PctKind::Timid
            | PctKind::Nervous
            | PctKind::HandDown
            | PctKind::BoostFullpower
            | PctKind::BoostEnthusiasm
            | PctKind::Other(_) => {}
        }
    }
    let mut eff_fut = SmallVec::<[f64; 32]>::with_capacity(n);
    let mut eff_sum = 0.0;
    let mut max_eff_m = 0.0f64;
    for i in 0..n {
        let f = ((1.0 + sb_per[i]) * (1.0 - sd_per[i]).max(0.25)).max(0.25);
        let em = fut[i] * f;
        eff_fut.push(em);
        eff_sum += em;
        if em > max_eff_m {
            max_eff_m = em;
        }
    }
    let eff_avg_m = eff_sum / n_f;

    let future_turns = if s.turn_over { n } else { n.saturating_sub(1) };

    let mut v = 0.0;
    let imp = s.impression;
    if imp > 0 {
        let end_start = if !s.turn_over {
            s.turn.saturating_sub(1)
        } else {
            start
        };
        let end_fut = if end_start < end {
            &s.mults[end_start..end]
        } else {
            &[]
        };
        let lim = (imp as usize).min(end_fut.len());
        let mut imp_v = 0.0;
        for (i, &mf) in end_fut.iter().enumerate().take(lim) {
            imp_v += (imp - i as i32) as f64 * mf;
        }
        let imp_hits = (1 + imp_extra_sum as i32).max(0) as f64;
        let imp_boost = 1.0 + imp_boost_sum / 100.0;
        v += w.imp * imp_v * imp_hits * imp_boost;
    }
    let g = sum_k(s.good);
    v += w.focus * s.focus as f64 * sum_k(w.focus_h);
    v += w.good * g + w.perfect * sum_k(s.perfect);
    v += w.motivation * s.motivation as f64 * sum_k(w.mot_h);
    v += (w.genki * s.genki as f64 + w.stamina * s.stamina as f64 + w.fullpower * s.fullpower as f64)
        * avg_m;
    if w.good_focus != 0.0 {
        v += w.good_focus * g * s.focus as f64;
    }
    if w.boost != 0.0 && bsum != 0.0 {
        v += w.boost * bsum / 100.0 * (10.0 + s.focus as f64);
    }
    if w.low != 0.0 && future_turns > 0 {
        let whim_on = s.tbuff(TurnBuff::Whim) > 0;
        let thresh = if whim_on { 14 } else { 8 };
        let deficit = (thresh - s.stamina - s.genki).max(0) as f64;
        if deficit > 0.0 {
            let scale = 1.0
                + 0.04 * (s.focus + s.good) as f64
                + if whim_on { 1.5 } else { 0.0 };
            v += w.low * deficit * scale * sum_k(4);
        }
    }
    if w.perfect_good != 0.0 {
        v += w.perfect_good * sum_k(s.perfect.min(s.good)) * s.good as f64;
    }
    if w.good_excess != 0.0 && s.good > n as i32 {
        v += w.good_excess * (s.good - n as i32) as f64 * avg_m;
    }

    // Reachable deck finishers (やる気 / 好印象) & trouble count
    let need_piles = w.finisher != 0.0 || w.imp_finisher != 0.0 || w.trouble != 0.0;
    if need_piles {
        let draws_per_turn = (3 + s.extra_draw).max(1) as usize;
        let future_draws = future_turns * draws_per_turn;
        let deck_len = s.deck.len();
        let hand_len = s.hand.len();
        let cycle = (deck_len + s.discard.len() + if s.turn_over { hand_len } else { 0 }).max(1);
        let rem_after_deck = future_draws.saturating_sub(deck_len);
        let r_deck = if future_draws > 0 {
            (future_draws as f64 / deck_len.max(1) as f64).min(1.0)
        } else {
            0.0
        };
        let r_disc = if rem_after_deck > 0 {
            (rem_after_deck as f64 / cycle as f64).min(1.0)
        } else {
            0.0
        };
        let r_hand = if s.turn_over { r_disc } else { 1.0 };

        let mut once_gpct = 0.0;
        let mut rep_gpct = 0.0;
        let mut once_mpct = 0.0;
        let mut once_ipct = 0.0;
        let mut rep_ipct = 0.0;
        let mut troubles = 0usize;

        let mut scan_pile = |pile: &[usize], reach: f64, count_troubles: bool| {
            for &inst in pile {
                let info = s.pool.eval_info(s.cards[inst]);
                if count_troubles && info.is_trouble {
                    troubles += 1;
                }
                if reach > 0.0 {
                    if info.genki_pct > 0.0 {
                        if info.once {
                            once_gpct += info.genki_pct * reach;
                        } else {
                            rep_gpct += info.genki_pct;
                        }
                    }
                    if info.mot_pct > 0.0 && info.once {
                        once_mpct += info.mot_pct * reach;
                    }
                    if info.imp_pct > 0.0 {
                        if info.once {
                            once_ipct += info.imp_pct * reach;
                        } else {
                            rep_ipct += info.imp_pct;
                        }
                    }
                }
            }
        };
        scan_pile(&s.deck, r_deck, true);
        scan_pile(&s.hand, r_hand, true);
        scan_pile(&s.discard, r_disc, true);
        scan_pile(&s.held, 1.0, false);

        let build_t = (future_turns as i32).min(w.mot_h) as f64;
        let k_mot = w.mot_genki;
        let proj_genki = s.genki as f64 + k_mot * s.motivation as f64 * build_t;
        if w.finisher != 0.0 {
            if once_gpct > 0.0 {
                v += w.finisher * once_gpct * proj_genki * max_eff_m;
            }
            if once_mpct > 0.0 {
                v += w.finisher * 0.85 * once_mpct * s.motivation as f64 * max_eff_m;
            }
            if rep_gpct > 0.0 {
                let mid_genki = s.genki as f64 + 0.5 * k_mot * s.motivation as f64 * build_t;
                v += w.finisher * 0.65 * rep_gpct * mid_genki * (n_f / 4.0) * eff_avg_m;
            }
        }
        if w.imp_finisher != 0.0 {
            let imp_rate = if w.imp_rate > 0.0 { w.imp_rate } else { 0.5 };
            let proj_imp = s.impression as f64 + imp_rate * future_turns as f64;
            if once_ipct > 0.0 {
                v += w.imp_finisher * once_ipct * proj_imp * max_eff_m;
            }
            if rep_ipct > 0.0 {
                let mid_imp = s.impression as f64 + 0.5 * imp_rate * future_turns as f64;
                let rep_draws = (future_draws as f64 / cycle as f64).min(future_turns as f64);
                v += w.imp_finisher * 0.70 * rep_ipct * mid_imp * rep_draws * eff_avg_m;
            }
        }
        if w.trouble != 0.0 && troubles > 0 {
            v -= w.trouble * troubles as f64 * (n as i32).min(8) as f64 * avg_m;
        }
    }

    // Extra plays remaining this turn
    if w.play != 0.0 && !s.turn_over && s.plays_left > 0 && !s.hand.is_empty() {
        let non_trouble = s
            .hand
            .iter()
            .filter(|&&inst| !s.pool.eval_info(s.cards[inst]).is_trouble)
            .count();
        let usable = (s.plays_left as usize).min(non_trouble);
        if usable > 0 {
            let scale = (0.35
                * (s.motivation as f64
                    + s.impression as f64
                    + s.focus as f64 * 2.0
                    + s.good as f64 * 2.0
                    + 0.1 * s.genki as f64))
                .max(18.0);
            v += w.play * usable as f64 * scale * cur_m;
        }
    }

    // Baseline extra-turn value (rewards 私がスター+ etc. in exams; lessons want early PERFECT)
    if w.turn_val != 0.0 && !s.is_lesson {
        v += w.turn_val * n_f * max_m;
    }

    // Active buffs: gain_*, cost_cut, half_cost, repeat, debuff_immune
    if w.buff != 0.0 {
        v += w.buff * gain_buff_v;
        v += w.buff * 8.0 * s.cost_cut as f64 * (n as i32).min(10) as f64 * avg_m;
        let hc = s.tbuff(TurnBuff::HalfCost);
        if hc > 0 {
            v += w.buff * 12.0 * hc.min(n as i32) as f64 * avg_m;
        }
        if !s.repeat.is_empty() {
            let rep_scale = (s.genki as f64 * 0.4
                + s.motivation as f64 * 2.0
                + s.impression as f64 * 2.0
                + s.focus as f64 * 4.0
                + s.good as f64 * 3.0)
                .max(25.0);
            let win_start = if !s.turn_over && s.plays_left <= 0 {
                1
            } else {
                0
            };
            for rep in &s.repeat {
                let tick_off = if s.turn_over && !rep.fresh { 1 } else { 0 };
                let extra = if !s.turn_over && rep.fresh { 1 } else { 0 };
                let rem = match rep.turns {
                    None => n,
                    Some(t) => ((t + extra - tick_off).max(0) as usize).min(n),
                };
                if rem <= win_start {
                    continue;
                }
                let best_m = fut[win_start..rem]
                    .iter()
                    .copied()
                    .fold(0.0_f64, f64::max);
                let reps = (rep.n.max(1) * rep.uses.max(1)) as f64;
                v += w.buff * reps * rep_scale * best_m;
            }
        }
        if s.debuff_immune > 0 {
            v += w.buff * s.debuff_immune.min(6) as f64 * 25.0 * avg_m;
        }
    }

    // Debuffs, turn-lockout debuffs, & no_genki penalty
    if w.debuff != 0.0 {
        if !s.debuff_order.is_empty() {
            v -= w.debuff * s.debuff_order.len() as f64 * (n as i32).min(12) as f64 * avg_m;
        }
        let n_i = n as i32;
        let lockout = s.tbuff(TurnBuff::NoMental).min(n_i)
            + s.tbuff(TurnBuff::NoActive).min(n_i)
            + s.tbuff(TurnBuff::NoCard).min(n_i)
            + s.tbuff(TurnBuff::Slump).min(n_i);
        if lockout > 0 {
            let lscale = 2.5 + 0.05 * (s.motivation + s.focus + s.impression) as f64;
            v -= w.debuff * lockout as f64 * lscale * avg_m;
        }
    }
    if w.no_genki != 0.0 {
        let ng = s.tbuff(TurnBuff::NoGenki);
        if ng > 0 {
            v -= w.no_genki * ng.min(n as i32) as f64 * (15.0 + s.motivation as f64 * 1.5) * max_m;
        }
    }

    // Installed triggers & pending delayed effects
    if w.trig != 0.0 {
        let imp_rate = if w.imp_rate > 0.0 { w.imp_rate } else { 0.5 };
        v += w.trig * eval_triggers_val(s, n, avg_m, eff_avg_m, max_m, w, imp_rate);
    }
    if w.delayed != 0.0 {
        v += w.delayed * eval_delayed_val(s, start, &eff_fut, avg_m, eff_avg_m, max_m, w);
    }

    let rem_drinks = s.remaining_drinks();
    if rem_drinks > 0
        && !s.utility().is_some_and(|u| {
            u.drink_weight > 0.0
                || (s.is_lesson && (u.drink_values.is_some() || u.is_unified_lesson()))
        })
    {
        v += W_DRINK_HOLD * rem_drinks as f64 * avg_m;
    }
    if s.is_lesson {
        return lesson_heuristic_value(s, v, rem_drinks);
    }
    exam_interior_utility(s, v, rem_drinks)
}

#[inline]
fn rng_unit_f64<R: ExamRng>(rng: &mut R) -> f64 {
    // 53-bit uniform float in [0.0, 1.0)
    ((rng.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
}

// POLICY[BATTLE-06] Legacy non-unified lessons suppress interior drinks; unified E[Eval]
// lessons allow interior drinks during the late-lesson rescue window (`turns_left <= 3` while
// still below `perfect_score`), where `lesson_heuristic_value` accurately reflects remaining
// score and prices every bottle in exact E[Eval] without Turn-1/2 panic burning.
/// Legal actions available inside interior rollout steps (`playout` / `playout_with_policy`).
#[inline]
fn rollout_actions(s: &State) -> SmallVec<[Action; 10]> {
    let include_drinks = !s.is_lesson
        || (s.utility().is_some_and(BattleUtility::is_unified_lesson)
            && !s.is_lesson_perfect()
            && s.turns_left() <= 3);
    crate::engine::action_list(s, include_drinks)
}

// POLICY[BATTLE-06] Suppress interior drinks in qmode distilled rollouts (which output raw
// exam logits without drink-continuation pricing) and positive-weight exams.
// Rest is always present on a live turn, so drink filtering can happen before collection.
#[inline]
fn rollout_actions_distilled(s: &State) -> SmallVec<[Action; 10]> {
    let conserve = s.is_lesson || s.utility().is_some_and(|u| u.drink_weight > 0.0);
    crate::engine::action_list(s, !conserve)
}

fn lookahead_depth2(c: &State, pool: &CardPool, w: &PlanWeights, seed: u64) -> f64 {
    if !c.turn_over || c.done {
        return value(c, w);
    }
    let mut nxt = c.clone();
    let mut r = Rng::seed_from_u64(seed);
    end_turn_with_pool(&mut nxt, pool, &mut r);
    if nxt.done {
        return terminal_utility(&nxt);
    }
    let mut best = f64::NEG_INFINITY;
    let mut d = nxt.clone();
    let mut first = true;
    for b in rollout_actions(&nxt) {
        if first {
            first = false;
        } else {
            d.clone_from_state(&nxt);
        }
        apply_with_pool(&mut d, pool, b, &mut r);
        let v = value(&d, w);
        if v > best {
            best = v;
        }
    }
    best
}

/// Finish the exam from `s` (mutated in place) with one-step greedy on `value(s, w)` (`search.playout`).
/// Appends `s.score` after each turn end to `trace` if provided.
pub fn playout<R: ExamRng>(
    s: &mut State,
    rng: &mut R,
    w: &PlanWeights,
    eps: f64,
    depth: usize,
    trace: Option<&mut Vec<i64>>,
) -> i64 {
    let pool = Arc::clone(&s.pool);
    playout_with_pool(s, &pool, rng, w, eps, depth, trace)
}

fn playout_with_pool<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    w: &PlanWeights,
    eps: f64,
    depth: usize,
    mut trace: Option<&mut Vec<i64>>,
) -> i64 {
    let mut cand_buf: Option<Box<State>> = None;
    let mut best_buf: Option<Box<State>> = None;
    while !s.done {
        if s.turn_over {
            end_turn_with_pool(s, pool, rng);
            if let Some(tr) = trace.as_deref_mut() {
                tr.push(s.score);
            }
            continue;
        }
        let acts = rollout_actions(s);
        if acts.len() == 1 || (eps > 0.0 && rng_unit_f64(rng) < eps) {
            let a = if acts.len() == 1 {
                acts[0]
            } else {
                acts[rng.gen_range(acts.len())]
            };
            apply_with_pool(s, pool, a, rng);
            if !s.chosen.is_empty() {
                s.chosen.clear();
            }
            continue;
        }
        let seed = if depth > 1 { rng.next_u64() } else { 0 };
        let cand = cand_buf.get_or_insert_with(|| Box::new(s.clone()));
        let best = best_buf.get_or_insert_with(|| Box::new(s.clone()));
        let mut has_best = false;
        let mut best_v = f64::NEG_INFINITY;
        for a in acts {
            cand.clone_from_state(s);
            apply_with_pool(cand, pool, a, rng);
            if !cand.chosen.is_empty() {
                cand.chosen.clear();
            }
            let v = if depth > 1 {
                lookahead_depth2(cand, pool, w, seed)
            } else {
                value(cand, w)
            };
            if v > best_v {
                best_v = v;
                std::mem::swap(best, cand);
                has_best = true;
            }
        }
        if has_best {
            std::mem::swap(s, best);
        }
    }
    s.score
}

/// Rollout policy executed inside `race` or standalone playouts.
#[derive(Clone, Copy)]
pub enum RolloutPolicy<'a> {
    Heuristic {
        weights: PlanWeights,
        eps: f64,
        depth: usize,
    },
    Distilled {
        model: &'a DistillModel,
        map: &'a PoolVocabMap,
        eps: f64,
        horizon: usize,
    },
    Leaf {
        weights: PlanWeights,
        model: &'a DistillModel,
        map: &'a PoolVocabMap,
        horizon: usize,
    },
}

/// Finish the exam from `s` using `policy` and reusable `DistillScratch` (zero heap churn for MLP).
pub fn playout_with_policy<R: ExamRng>(
    s: &mut State,
    rng: &mut R,
    policy: RolloutPolicy<'_>,
    scratch: Option<&mut DistillScratch>,
    trace: Option<&mut Vec<i64>>,
) -> f64 {
    let pool = Arc::clone(&s.pool);
    playout_with_policy_with_pool(s, &pool, rng, policy, scratch, trace)
}

fn playout_with_policy_with_pool<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    policy: RolloutPolicy<'_>,
    scratch: Option<&mut DistillScratch>,
    mut trace: Option<&mut Vec<i64>>,
) -> f64 {
    match policy {
        RolloutPolicy::Heuristic { weights, eps, depth } => {
            let raw = playout_with_pool(s, pool, rng, &weights, eps, depth, trace);
            if s.is_lesson {
                raw as f64
            } else {
                terminal_utility(s)
            }
        }
        RolloutPolicy::Distilled {
            model,
            map,
            eps,
            horizon,
        } => {
            let mut local_scratch;
            let sc = match scratch {
                Some(sc) => sc,
                None => {
                    local_scratch = DistillScratch::new(model);
                    &mut local_scratch
                }
            };
            let mut cand_buf = sc.cand_state.take();
            let mut best_buf = sc.best_state.take();
            let mut cand_dirty = DIRTY_ALL;
            let mut best_dirty = DIRTY_ALL;
            let mut ends = 0usize;
            while !s.done {
                if s.turn_over {
                    let d = end_turn_with_pool_tracked(s, pool, rng);
                    cand_dirty |= d;
                    best_dirty |= d;
                    ends += 1;
                    if let Some(tr) = trace.as_deref_mut() {
                        tr.push(s.score);
                    }
                    if horizon > 0 && ends >= horizon && !s.done {
                        let out = model.value_single(s, map, sc);
                        sc.cand_state = cand_buf;
                        sc.best_state = best_buf;
                        return if !s.is_lesson && !model.is_qmode() {
                            match s.utility() {
                                Some(u) => u.eval_interior(out, s.stamina, s.remaining_drinks()),
                                None => out,
                            }
                        } else {
                            out
                        };
                    }
                    continue;
                }
                let acts = rollout_actions_distilled(s);
                if acts.len() == 1 || (eps > 0.0 && rng_unit_f64(rng) < eps) {
                    let a = if acts.len() == 1 {
                        acts[0]
                    } else {
                        acts[rng.gen_range(acts.len())]
                    };
                    let mut d = apply_with_pool_tracked(s, pool, a, rng);
                    if !s.chosen.is_empty() {
                        s.chosen.clear();
                        d |= DIRTY_COLD;
                    }
                    cand_dirty |= d;
                    best_dirty |= d;
                    continue;
                }
                model.prepare_base(s, map, sc);
                let cand = cand_buf.get_or_insert_with(|| Box::new(s.clone()));
                let best = best_buf.get_or_insert_with(|| Box::new(s.clone()));
                let mut best_is_perfect = false;
                let mut best_v = f64::NEG_INFINITY;
                let mut has_best = false;
                let last_idx = acts.len() - 1;
                for (idx, a) in acts.into_iter().enumerate() {
                    if idx == last_idx
                        && a == Action::Rest
                        && !s.triggers.listens(TriggerEvent::Skip, s.turn)
                    {
                        // Zero-copy Action::Rest evaluation: only scalar `stamina` and `turn_over`
                        // change, neither of which `value_from_base` reads from `parent`.
                        s.stamina = (s.stamina + REST_HEAL).min(s.max_stamina);
                        s.turn_over = true;
                        let (is_perfect, v) = if s.is_lesson && (s.done || s.is_lesson_perfect()) {
                            (true, lesson_outcome(s))
                        } else {
                            (false, model.value_from_base(s, s, map, sc))
                        };
                        if !has_best
                            || (is_perfect && !best_is_perfect)
                            || (is_perfect == best_is_perfect && v > best_v)
                        {
                            // `s` already holds the winning post-Rest state.
                            has_best = false;
                        }
                        break;
                    }
                    cand.clone_from_state_masked(s, cand_dirty);
                    #[cfg(debug_assertions)]
                    cand.debug_assert_eq_state(s);
                    cand_dirty = apply_with_pool_tracked(cand, pool, a, rng);
                    if !cand.chosen.is_empty() {
                        cand.chosen.clear();
                        cand_dirty |= DIRTY_COLD;
                    }
                    // POLICY[BATTLE-07] Prefer done or PERFECT children before comparing model values.
                    let (is_perfect, v) = if s.is_lesson && (cand.done || cand.is_lesson_perfect()) {
                        (true, lesson_outcome(cand))
                    } else {
                        (false, model.value_from_base(s, cand, map, sc))
                    };
                    if !has_best
                        || (is_perfect && !best_is_perfect)
                        || (is_perfect == best_is_perfect && v > best_v)
                    {
                        best_is_perfect = is_perfect;
                        best_v = v;
                        std::mem::swap(best, cand);
                        std::mem::swap(&mut best_dirty, &mut cand_dirty);
                        has_best = true;
                    }
                }
                if has_best {
                    std::mem::swap(s, best);
                    cand_dirty |= best_dirty;
                }
            }
            sc.cand_state = cand_buf;
            sc.best_state = best_buf;
            if s.is_lesson {
                s.score as f64
            } else {
                terminal_utility(s)
            }
        }
        RolloutPolicy::Leaf {
            weights,
            model,
            map,
            horizon,
        } => {
            let mut local_scratch;
            let sc = match scratch {
                Some(sc) => sc,
                None => {
                    local_scratch = DistillScratch::new(model);
                    &mut local_scratch
                }
            };
            let mut cand_buf = sc.cand_state.take();
            let mut best_buf = sc.best_state.take();
            let mut ends = 0usize;
            while !s.done {
                if s.turn_over {
                    end_turn_with_pool(s, pool, rng);
                    ends += 1;
                    if let Some(tr) = trace.as_deref_mut() {
                        tr.push(s.score);
                    }
                    if ends >= horizon && !s.done {
                        let out = model.value_single(s, map, sc);
                        sc.cand_state = cand_buf;
                        sc.best_state = best_buf;
                        return if !s.is_lesson && !model.is_qmode() {
                            match s.utility() {
                                Some(u) => u.eval_interior(out, s.stamina, s.remaining_drinks()),
                                None => out,
                            }
                        } else {
                            out
                        };
                    }
                    continue;
                }
                let acts = rollout_actions(s);
                if acts.len() == 1 {
                    apply_with_pool(s, pool, acts[0], rng);
                    continue;
                }
                let cand = cand_buf.get_or_insert_with(|| Box::new(s.clone()));
                let best = best_buf.get_or_insert_with(|| Box::new(s.clone()));
                let mut has_best = false;
                let mut best_v = f64::NEG_INFINITY;
                for a in acts {
                    cand.clone_from_state(s);
                    apply_with_pool(cand, pool, a, rng);
                    let v = value(cand, &weights);
                    if v > best_v {
                        best_v = v;
                        std::mem::swap(best, cand);
                        has_best = true;
                    }
                }
                if has_best {
                    std::mem::swap(s, best);
                }
            }
            sc.cand_state = cand_buf;
            sc.best_state = best_buf;
            if s.is_lesson {
                s.score as f64
            } else {
                terminal_utility(s)
            }
        }
    }
}

// ───────────────────────────── choice-point variants ─────────────────────────────

fn option_key_to_forced(k: &OptionKey) -> ForcedChoice {
    match k {
        OptionKey::None => ForcedChoice::None,
        OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
    }
}

/// All forced option-key tuples answering choice points of playing `action` from `s` (`search.variants`).
/// Returns `[vec![]]` when playing `action` meets no choice points.
pub fn variants(s: &State, action: Action) -> Vec<Vec<OptionKey>> {
    let mut frontier: Vec<Vec<OptionKey>> = vec![Vec::new()];
    // POLICY[BATTLE-02] Stop expanding nested answers after four levels.
    for _ in 0..4 {
        let mut nxt: Vec<Vec<Vec<OptionKey>>> = Vec::with_capacity(frontier.len());
        let mut grew = false;
        let mut total = 0usize;
        for p in &frontier {
            let forced: Vec<ForcedChoice> = p.iter().map(option_key_to_forced).collect();
            let pts = choice_points(s, action, &forced);
            if pts.len() > p.len() {
                let mut branch = Vec::with_capacity(pts[p.len()].options.len());
                for k in &pts[p.len()].options {
                    let mut q = p.clone();
                    q.push(k.clone());
                    branch.push(q);
                }
                total += branch.len();
                nxt.push(branch);
                grew = true;
            } else {
                total += 1;
                nxt.push(vec![p.clone()]);
            }
        }
        if !grew || (total > MAX_VARIANTS && frontier.len() > 1) {
            break;
        }
        frontier = nxt.into_iter().flatten().collect();
    }
    frontier
}

// ───────────────────────────── objectives & config ─────────────────────────────

/// Search ranking objective (`search.OBJECTIVES`).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub enum Objective {
    Mean,
    Target(f64),
    Upside,
    Safe,
    Lesson,
}

impl Objective {
    pub fn as_str(self) -> &'static str {
        match self {
            Objective::Mean => "mean",
            Objective::Target(_) => "target",
            Objective::Upside => "upside",
            Objective::Safe => "safe",
            Objective::Lesson => "lesson",
        }
    }

    pub fn quantile(self) -> Option<f64> {
        match self {
            Objective::Upside => Some(0.9),
            Objective::Safe => Some(0.1),
            Objective::Mean | Objective::Target(_) | Objective::Lesson => None,
        }
    }

    pub fn from_name(name: Option<&str>, target: Option<f64>) -> Result<Self, String> {
        let obj = match name {
            Some(s) => s,
            None => {
                if target.is_some() {
                    "target"
                } else {
                    "mean"
                }
            }
        };
        match obj {
            "mean" => Ok(Objective::Mean),
            "target" => target
                .map(Objective::Target)
                .ok_or_else(|| "objective target needs a target score".to_string()),
            "upside" => Ok(Objective::Upside),
            "safe" => Ok(Objective::Safe),
            "lesson" => Ok(Objective::Lesson),
            other => Err(format!(
                "unknown objective `{other}` (expected mean, target, upside, safe, or lesson)"
            )),
        }
    }
}

/// Configuration for CRN racing search (`evaluate`).
#[derive(Debug, Clone)]
pub struct SearchConfig {
    pub budget_s: f64,
    pub max_rollouts: Option<usize>,
    pub objective: Objective,
    /// Optional target threshold to report `p_reach` even when `objective != Target`.
    pub target: Option<f64>,
    pub z: f64,
    pub zf: f64,
    pub min_rounds: usize,
    pub elim0: usize,
    pub eps: f64,
    pub depth: usize,
    pub expand: bool,
    pub only: Option<Action>,
    pub workers: usize,
    pub seed: u64,
    pub weights: Option<PlanWeights>,
    pub collect_traces: bool,
    pub horizon: usize,
    /// Expand deterministic same-turn follow-up action sequences up to any chance boundary
    /// (draw, redraw/reshuffle, random card generation, or RNG branch) at root, and evaluate
    /// remaining same-turn plays after stochastic draws via concrete-hand lookahead/beam.
    /// Defaults to `false` to preserve bit-exact baseline search behavior.
    pub intra_turn_expand: bool,
}

// POLICY[BATTLE-08] Set race sampling, pruning and lookahead defaults.
impl Default for SearchConfig {
    fn default() -> Self {
        Self {
            budget_s: 1.0,
            max_rollouts: None,
            objective: Objective::Mean,
            target: None,
            z: RACE_Z,
            zf: 0.0,
            min_rounds: 2,
            elim0: 8,
            eps: 0.0,
            depth: 1,
            expand: true,
            only: None,
            workers: 1,
            seed: 0,
            weights: None,
            collect_traces: true,
            horizon: 0,
            intra_turn_expand: false,
        }
    }
}

/// Opt-in tuning for non-lossless (`Balanced`/`Fast`) CRN racing.
///
/// Both flags default to `false` so default / `Lossless` search stays 100% bit-exact.
/// Kept separate from [`SearchConfig`] so existing struct-literal callers remain
/// source-compatible without modification.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct AdaptiveRaceConfig {
    /// When `true` and the effective `max_rollouts` is `Some(cap)` with `cap <= 48`, clamp
    /// the elimination warmup from `cfg.elim0` down to `cfg.elim0.min(4)` (fixing the dead
    /// default `elim0 = 8` where `5 * 7 = 35 >= 32` prevented early elimination at `cap = 32`).
    pub auto_elim0: bool,
    /// When `true` and `cfg.max_rollouts` is `Some(base)`, adapt the per-decision rollout cap
    /// to `(base * acts.len() / 5).clamp(12.min(base), base)`, halved (`>= 1`) when
    /// `s.turns_left() <= 2`.
    pub adaptive_rollouts: bool,
}

impl AdaptiveRaceConfig {
    /// Preset enabling both small-budget `elim0 = 4` and adaptive per-decision rollout scaling.
    pub const fn enabled() -> Self {
        Self {
            auto_elim0: true,
            adaptive_rollouts: true,
        }
    }

    /// Compute effective `(max_rollouts, elim0)` for a decision with `n_acts` legal actions
    /// and `turns_left` remaining turns.
    #[inline]
    pub fn resolve(
        self,
        base_max_rollouts: Option<usize>,
        base_elim0: usize,
        n_acts: usize,
        turns_left: usize,
    ) -> (Option<usize>, usize) {
        let max_rollouts = match (self.adaptive_rollouts, base_max_rollouts) {
            (true, Some(base)) => {
                let lo = 12usize.min(base);
                let mut scaled = (base.saturating_mul(n_acts) / 5).clamp(lo, base);
                if turns_left <= 2 {
                    scaled = (scaled / 2).max(1);
                }
                Some(scaled)
            }
            _ => base_max_rollouts,
        };
        let elim0 = if self.auto_elim0 && max_rollouts.is_some_and(|cap| cap <= 48) {
            base_elim0.min(4)
        } else {
            base_elim0
        };
        (max_rollouts, elim0)
    }
}

/// Reusable per-battle search workspace that hoists `PoolVocabMap` and reuses
/// `DistillScratch` + working `State` buffers across sequential `evaluate` calls
/// (e.g. the ~22 decisions per battle) without per-decision vocab hashing or scratch churn.
#[derive(Debug, Clone, Default)]
pub struct SearchWorkspace {
    pool_map: Option<PoolVocabMap>,
    scratch: Option<DistillScratch>,
    work_state: Option<State>,
    adaptive: AdaptiveRaceConfig,
}

impl SearchWorkspace {
    /// Create a workspace with an optional pre-allocated `DistillScratch` (no `PoolVocabMap` yet;
    /// lazily built on first `evaluate` call).
    pub fn new(model: Option<&DistillModel>) -> Self {
        Self {
            pool_map: None,
            scratch: model.map(DistillScratch::new),
            work_state: None,
            adaptive: AdaptiveRaceConfig::default(),
        }
    }

    /// Create a workspace pre-populated with an L2-hot deck-compact `PoolVocabMap` for `s`
    /// and a reusable `DistillScratch` for `model`.
    pub fn for_state(s: &State, model: Option<&DistillModel>) -> Self {
        Self {
            pool_map: model.map(|m| m.map_pool_for_state(s)),
            scratch: model.map(DistillScratch::new),
            work_state: None,
            adaptive: AdaptiveRaceConfig::default(),
        }
    }

    /// Create a workspace reusing an externally supplied `PoolVocabMap`.
    pub fn with_pool_map(pool_map: Option<PoolVocabMap>, model: Option<&DistillModel>) -> Self {
        Self {
            pool_map,
            scratch: model.map(DistillScratch::new),
            work_state: None,
            adaptive: AdaptiveRaceConfig::default(),
        }
    }

    /// Create a workspace deriving a deck-compact `PoolVocabMap` from an existing `base_map`
    /// (sharing `card_to_vocab` in O(1) without rehashing the full pool).
    pub fn from_base_map_for_state(
        base_map: &PoolVocabMap,
        s: &State,
        model: &DistillModel,
    ) -> Self {
        Self {
            pool_map: Some(base_map.with_compact_for_state(s, model)),
            scratch: Some(DistillScratch::new(model)),
            work_state: None,
            adaptive: AdaptiveRaceConfig::default(),
        }
    }

    /// Configure opt-in [`AdaptiveRaceConfig`] on this workspace (builder style).
    pub fn with_adaptive(mut self, adaptive: AdaptiveRaceConfig) -> Self {
        self.adaptive = adaptive;
        self
    }

    /// Update opt-in [`AdaptiveRaceConfig`] on this workspace.
    pub fn set_adaptive(&mut self, adaptive: AdaptiveRaceConfig) {
        self.adaptive = adaptive;
    }

    #[inline]
    pub fn adaptive(&self) -> AdaptiveRaceConfig {
        self.adaptive
    }

    /// Refresh the deck-compact `PoolVocabMap` for a new battle state while keeping the
    /// allocated `DistillScratch` and `work_state` buffers warm.
    pub fn prepare_for_state(&mut self, s: &State, model: Option<&DistillModel>) {
        if let Some(m) = model {
            self.pool_map = Some(match self.pool_map.as_ref() {
                Some(prev) if prev.matches_model_and_pool(m, &s.pool) => {
                    prev.with_compact_for_state(s, m)
                }
                _ => m.map_pool_for_state(s),
            });
            let (h1, h2) = m.hidden_dims();
            if self
                .scratch
                .as_ref()
                .is_none_or(|sc| sc.a1.len() != h1 || sc.a2.len() != h2)
            {
                self.scratch = Some(DistillScratch::new(m));
            }
        } else {
            self.pool_map = None;
        }
    }

    #[inline]
    pub fn pool_map(&self) -> Option<&PoolVocabMap> {
        self.pool_map.as_ref()
    }

    pub fn set_pool_map(&mut self, pool_map: Option<PoolVocabMap>) {
        self.pool_map = pool_map;
    }

    #[inline]
    pub fn scratch_mut(&mut self) -> Option<&mut DistillScratch> {
        self.scratch.as_mut()
    }

    /// Evaluate all legal actions from `s`, reusing this workspace's hoisted `PoolVocabMap`,
    /// `DistillScratch`, working `State`, and configured [`AdaptiveRaceConfig`].
    pub fn evaluate(
        &mut self,
        s: &State,
        cfg: &SearchConfig,
        model: Option<&DistillModel>,
    ) -> SearchResult {
        let adaptive = self.adaptive;
        self.evaluate_with_adaptive(s, cfg, model, adaptive)
    }

    /// Like [`SearchWorkspace::evaluate`], with an explicit per-call [`AdaptiveRaceConfig`].
    pub fn evaluate_with_adaptive(
        &mut self,
        s: &State,
        cfg: &SearchConfig,
        model: Option<&DistillModel>,
        adaptive: AdaptiveRaceConfig,
    ) -> SearchResult {
        if let Some(m) = model {
            let need_map = self
                .pool_map
                .as_ref()
                .is_none_or(|pm| !pm.matches_model_and_pool(m, &s.pool));
            if need_map {
                self.pool_map = Some(m.map_pool_for_state(s));
            }
            let (h1, h2) = m.hidden_dims();
            let need_scratch = self
                .scratch
                .as_ref()
                .is_none_or(|sc| sc.a1.len() != h1 || sc.a2.len() != h2);
            if need_scratch {
                self.scratch = Some(DistillScratch::new(m));
            }
        }
        evaluate_inner(
            s,
            cfg,
            model,
            self.pool_map.as_ref(),
            self.scratch.as_mut(),
            &mut self.work_state,
            adaptive,
        )
    }
}

// ───────────────────────────── search results & stats ─────────────────────────────

#[derive(Debug, Clone)]
pub struct ActionStats {
    pub action: Action,
    pub mean: f64,
    pub rollouts: usize,
    pub p_reach: Option<f64>,
    pub objective_value: f64,
    pub best_choices: Vec<OptionKey>,
    pub samples: Vec<f64>,
    pub traces: Vec<Vec<i64>>,
}

#[derive(Debug, Clone)]
pub struct VariantStats {
    pub action: Action,
    pub forced: Vec<OptionKey>,
    pub mean: f64,
    pub rollouts: usize,
    pub objective_value: f64,
    pub samples: Vec<f64>,
}

#[derive(Debug, Clone)]
pub struct SearchResult {
    pub objective: Objective,
    pub best_action: Action,
    pub total_rollouts: usize,
    pub actions: Vec<ActionStats>,
    pub variants: Vec<VariantStats>,
}

impl SearchResult {
    pub fn action(&self, action: Action) -> Option<&ActionStats> {
        self.actions.iter().find(|a| a.action == action)
    }

    pub fn best_choices(&self, action: Action) -> &[OptionKey] {
        self.action(action)
            .map(|a| a.best_choices.as_slice())
            .unwrap_or(&[])
    }
}

/// Outcome spread summary for one action (`search.spread` / `evaluate_spread`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpreadRow {
    pub action: i32,
    pub mean: f64,
    pub calibrated: f64,
    pub rollouts: usize,
    pub p10: Option<f64>,
    pub p50: Option<f64>,
    pub p90: Option<f64>,
    pub sd: Option<f64>,
    pub se: Option<f64>,
}

#[derive(Debug, Clone)]
pub struct SpreadResult {
    pub rows: Vec<SpreadRow>,
    pub traces: HashMap<Action, Vec<Vec<i64>>>,
    pub best_action: Action,
    pub total_rollouts: usize,
}

/// One future turn's score quantiles (`search.projection`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TurnProjection {
    pub turn: usize,
    pub p10: f64,
    pub p25: f64,
    pub p50: f64,
    pub p75: f64,
    pub p90: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Projection {
    pub rollouts: usize,
    pub turns: Vec<TurnProjection>,
}

/// One ranked choice-point answer (`search.evaluate_choices`).
#[derive(Debug, Clone)]
pub struct ChoiceRow {
    pub forced: Vec<OptionKey>,
    pub mean: f64,
    pub rollouts: usize,
    pub objective_value: f64,
}

/// Linear-interpolated quantile of sorted `xs` (`search._quantile`).
#[inline]
pub fn quantile_sorted(xs: &[f64], q: f64) -> f64 {
    debug_assert!(!xs.is_empty());
    let k = (xs.len() - 1) as f64 * q;
    let i = k.floor() as usize;
    let next = (i + 1).min(xs.len() - 1);
    xs[i] + (xs[next] - xs[i]) * (k - i as f64)
}

/// Predicted final corrected for the rollout policy's turn-left bias (`search.calibrated`).
pub fn calibrated(s: &State, mean: f64) -> f64 {
    if s.max_turns == 0 {
        return mean;
    }
    let f = ((s.max_turns as f64 - s.turn as f64 + 1.0) / s.max_turns as f64).max(0.0);
    let (mut x0, mut y0) = CALIBRATION_RACE[0];
    for &(x1, y1) in &CALIBRATION_RACE[1..] {
        if f <= x1 {
            return mean * (y0 + (y1 - y0) * (f - x0) / (x1 - x0));
        }
        x0 = x1;
        y0 = y1;
    }
    mean * y0
}

/// Score trajectory quantiles from per-rollout turn-end traces (`search.projection`).
pub fn projection(traces: &[Vec<i64>], start_turn: usize) -> Option<Projection> {
    if traces.is_empty() {
        return None;
    }
    let n_turns = traces.iter().map(Vec::len).max().unwrap_or(0);
    if n_turns == 0 {
        return None;
    }
    let mut turns = Vec::with_capacity(n_turns);
    let mut col = Vec::with_capacity(traces.len());
    for i in 0..n_turns {
        col.clear();
        for row in traces {
            let v = if i < row.len() {
                row[i]
            } else {
                *row.last().unwrap_or(&0)
            };
            col.push(v as f64);
        }
        col.sort_by(|a, b| a.total_cmp(b));
        let r1 = |x: f64| (x * 10.0).round() / 10.0;
        turns.push(TurnProjection {
            turn: start_turn + i,
            p10: r1(quantile_sorted(&col, 0.10)),
            p25: r1(quantile_sorted(&col, 0.25)),
            p50: r1(quantile_sorted(&col, 0.50)),
            p75: r1(quantile_sorted(&col, 0.75)),
            p90: r1(quantile_sorted(&col, 0.90)),
        });
    }
    Some(Projection {
        rollouts: traces.len(),
        turns,
    })
}

/// Compute outcome spread from raw final-score samples around anchored `mean` (`search.spread`).
pub fn compute_spread_row(s: &State, action: Action, mean: f64, rollouts: usize, samples: &[f64]) -> SpreadRow {
    let cal = calibrated(s, mean);
    if samples.is_empty() {
        return SpreadRow {
            action: action.to_i32(),
            mean,
            calibrated: cal,
            rollouts,
            p10: None,
            p50: None,
            p90: None,
            sd: None,
            se: None,
        };
    }
    let mut xs = samples.to_vec();
    xs.sort_by(|a, b| a.total_cmp(b));
    let n = xs.len();
    let mu = xs.iter().sum::<f64>() / n as f64;
    let shift = mean - mu;
    let sd = if n > 1 {
        (xs.iter().map(|&x| (x - mu) * (x - mu)).sum::<f64>() / (n - 1) as f64).sqrt()
    } else {
        0.0
    };
    SpreadRow {
        action: action.to_i32(),
        mean,
        calibrated: cal,
        rollouts,
        p10: Some(quantile_sorted(&xs, 0.1) + shift),
        p50: Some(quantile_sorted(&xs, 0.5) + shift),
        p90: Some(quantile_sorted(&xs, 0.9) + shift),
        sd: Some(sd),
        se: Some(sd / (n as f64).sqrt()),
    }
}

// ───────────────────────────── CRN racing core ─────────────────────────────

// POLICY[BATTLE-18] Bounded draw-safe intra-turn root expansion & post-chance lookahead.
const INTRA_TURN_MAX_DEPTH: usize = 4;
const INTRA_TURN_MAX_FOLLOWUP_VARIANTS: usize = 4;
const INTRA_TURN_MAX_PER_ROOT: usize = 16;
const INTRA_TURN_MAX_CANDS: usize = 64;
const POST_CHANCE_BEAM_WIDTH: usize = 6;
const POST_CHANCE_MAX_PLIES: usize = 4;
const POST_CHANCE_LOOKAHEAD_TOP: usize = 8;

#[derive(Clone)]
struct FollowUpStep {
    action: Action,
    forced_choices: Vec<ForcedChoice>,
    /// For `Action::Play(inst)`, fallback `(CardId, CardMods)` in case an earlier
    /// `hand_pick` / `move_named` pulled an identical duplicate instance from a shuffled deck.
    play_sig: Option<(CardId, CardMods)>,
}

#[derive(Clone)]
struct Candidate {
    action: Action,
    forced_keys: Vec<OptionKey>,
    forced_choices: Vec<ForcedChoice>,
    follow_ups: Vec<FollowUpStep>,
    ended_at_chance: bool,
}

#[derive(Clone, Copy)]
struct ProbeRng {
    inner: Rng,
    raw_calls: usize,
    gen_range_calls: usize,
    shuffle_calls: usize,
    support_calls: usize,
}

impl ProbeRng {
    fn new(seed: u64) -> Self {
        Self {
            inner: Rng::seed_from_u64(seed),
            raw_calls: 0,
            gen_range_calls: 0,
            shuffle_calls: 0,
            support_calls: 0,
        }
    }
}

impl ExamRng for ProbeRng {
    #[inline]
    fn next_u64(&mut self) -> u64 {
        self.raw_calls += 1;
        self.inner.next_u64()
    }

    fn gen_range(&mut self, upper: usize) -> usize {
        self.gen_range_calls += 1;
        self.inner.gen_range(upper)
    }

    fn shuffle_instances(&mut self, pile: &mut [usize]) {
        self.shuffle_calls += 1;
        self.inner.shuffle_instances(pile);
    }

    fn support_roll(&mut self, turn: usize, inst: usize, key: u64) -> u32 {
        self.support_calls += 1;
        self.inner.support_roll(turn, inst, key)
    }
}

/// True when `effects` directly (or via `If` / `StageStart`) contain a chance-boundary
/// operation that draws cards, redraws/reshuffles hand, generates random cards, or moves
/// a random card. Delayed / Trigger / Growth / Replay bodies are excluded here because
/// any trigger that actually fires during `apply` is inspected separately via `fired_log`.
fn effects_have_chance(effects: &[Effect]) -> bool {
    for e in effects {
        match e {
            Effect::Draw { n } if *n > 0 => return true,
            Effect::Zone { op, .. }
                if matches!(
                    op.as_str(),
                    "replace_hand"
                        | "gen_upgraded_to_hand"
                        | "play_gen_upgraded"
                        | "move_random"
                        | "pad_deck_basic"
                ) =>
            {
                return true;
            }
            Effect::If { then, .. } | Effect::StageStart { then } => {
                if effects_have_chance(then) {
                    return true;
                }
            }
            _ => {}
        }
    }
    false
}

/// True when `effects` contain a fixed-identity deck insertion whose only RNG usage is the
/// insertion index inside `s.deck` (which cannot affect the current turn's hand or legal plays).
fn effects_have_deck_insert_rng(effects: &[Effect]) -> bool {
    for e in effects {
        match e {
            Effect::Zone { op, where_, .. }
                if ((op == "gen_sleepy" || op == "gen_named")
                    && where_ != "top"
                    && where_ != "discard")
                    || (op == "unremove" && where_ == "random") =>
            {
                return true;
            }
            Effect::If { then, .. } | Effect::StageStart { then } => {
                if effects_have_deck_insert_rng(then) {
                    return true;
                }
            }
            _ => {}
        }
    }
    false
}

/// True when `effects` contain a `move_named` from the deck/pile to hand/held while the
/// unknown deck prefix contains at least two distinct matching `(CardId, CardMods)` entries,
/// making the moved card identity depend on the hidden deck permutation.
fn move_named_is_ambiguous(s: &State, effects: &[Effect]) -> bool {
    if s.known >= s.deck.len() {
        return false;
    }
    let unknown = &s.deck[..s.deck.len() - s.known];
    if unknown.len() < 2 {
        return false;
    }
    for e in effects {
        match e {
            Effect::Zone {
                op,
                src,
                where_,
                name,
                ..
            } if op == "move_named"
                && src != "removed"
                && (where_ == "hand" || where_ == "held") =>
            {
                let is_idol_unique = name == "アイドル固有スキルカード";
                let mut first_sig: Option<(CardId, CardMods)> = None;
                for &inst in unknown {
                    let matched = if is_idol_unique {
                        s.card(inst).tags.contains("idol-unique")
                    } else {
                        s.card(inst).name.starts_with(name.as_str())
                    };
                    if matched {
                        let sig = (s.cards[inst], s.mods[inst]);
                        if let Some(prev) = first_sig {
                            if prev != sig {
                                return true;
                            }
                        } else {
                            first_sig = Some(sig);
                        }
                    }
                }
            }
            Effect::If { then, .. } | Effect::StageStart { then } => {
                if move_named_is_ambiguous(s, then) {
                    return true;
                }
            }
            _ => {}
        }
    }
    false
}

/// Probe executing one intra-turn step `(action, forced_choices)` from `s` and detect whether
/// it crossed a stochastic chance boundary (draw, redraw/reshuffle, random card generation,
/// deck-order dependence, or unresolved RNG choice).
fn probe_intra_turn_step(
    s: &State,
    action: Action,
    forced_choices: &[ForcedChoice],
) -> (State, bool) {
    let mut is_chance = false;
    let mut has_deck_insert_rng = false;
    match action {
        Action::Play(inst) => {
            let effs = &s.card(inst).effects;
            if effects_have_chance(effs) || move_named_is_ambiguous(s, effs) {
                is_chance = true;
            }
            if effects_have_deck_insert_rng(effs) {
                has_deck_insert_rng = true;
            }
        }
        Action::Drink(slot) => {
            if let Some(Some(drink)) = s.drinks.get(slot) {
                if effects_have_chance(&drink.effects)
                    || move_named_is_ambiguous(s, &drink.effects)
                {
                    is_chance = true;
                }
                if effects_have_deck_insert_rng(&drink.effects) {
                    has_deck_insert_rng = true;
                }
            }
        }
        Action::Rest => {}
    }

    let mut next = s.clone();
    next.forced.clear();
    if !forced_choices.is_empty() {
        next.forced.extend_from_slice(forced_choices);
    }
    next.chosen.clear();
    next.fired_log = Some(Vec::new());

    let mut prng = ProbeRng::new(0);
    apply(&mut next, action, &mut prng);

    let fired = next.fired_log.take().unwrap_or_default();
    if !is_chance {
        for rec in &fired {
            if let FiredRecord::Trigger { owner, trigger } = rec {
                if effects_have_chance(&trigger.then) || move_named_is_ambiguous(s, &trigger.then) {
                    is_chance = true;
                    break;
                }
                if effects_have_deck_insert_rng(&trigger.then) {
                    has_deck_insert_rng = true;
                }
                if let Some(own) = *owner {
                    let is_replay_owner = s
                        .triggers
                        .iter()
                        .any(|t| t.replay_self && t.owner == Some(own));
                    if is_replay_owner {
                        let own_effs = &s.card(own).effects;
                        if effects_have_chance(own_effs) || move_named_is_ambiguous(s, own_effs) {
                            is_chance = true;
                            break;
                        }
                        if effects_have_deck_insert_rng(own_effs) {
                            has_deck_insert_rng = true;
                        }
                    }
                }
            }
        }
    }

    if !is_chance {
        let unresolved_choice = next
            .chosen
            .iter()
            .skip(forced_choices.len())
            .any(|rec| rec.options.len() > 1);
        let unexpected_rng =
            (prng.gen_range_calls > 0 || prng.raw_calls > 0) && !has_deck_insert_rng;
        if next.reshuffle_pos != s.reshuffle_pos
            || prng.shuffle_calls > 0
            || prng.support_calls > 0
            || unresolved_choice
            || unexpected_rng
        {
            is_chance = true;
        }
    }

    next.forced.clear();
    next.chosen.clear();
    (next, is_chance)
}

#[inline]
fn card_sig_hash(s: &State, inst: usize) -> u64 {
    let cid = s.cards[inst].0 as u64;
    let m = s.mods[inst];
    let packed = (cid << 48)
        ^ ((m.param as u16 as u64) << 32)
        ^ ((m.times as u16 as u64) << 16)
        ^ (m.cost as u16 as u64)
        ^ splitmix64(m.genki as u64);
    splitmix64(packed)
}

fn hash_pile_multiset(h1: &mut u64, h2: &mut u64, s: &State, pile: &[usize]) {
    hash_mix2(h1, h2, pile.len() as u64);
    let mut sum = 0u64;
    let mut xor = 0u64;
    for &inst in pile {
        let x = card_sig_hash(s, inst);
        sum = sum.wrapping_add(x);
        xor ^= x;
    }
    hash_mix2(h1, h2, sum);
    hash_mix2(h1, h2, xor);
}

/// 128-bit transposition key for deduplicating identical intra-turn states.
/// Uses order-independent multisets for unknown deck cards (so harmless random deck insertion
/// positions like `gen_sleepy` deduplicate cleanly), while preserving exact discard/hand order
/// whenever `reshuffle_u` is active.
fn intra_turn_state_key(s: &State) -> (u64, u64) {
    let preserve_discard = has_active_reshuffle_u(s);
    let mut h1 = 0xcbf29ce484222325u64;
    let mut h2 = 0x9e3779b97f4a7c15u64;

    hash_mix2(&mut h1, &mut h2, ((s.turn as u64) << 32) | (s.max_turns as u64));
    hash_mix2(
        &mut h1,
        &mut h2,
        (s.turn_over as u64)
            | ((s.done as u64) << 1)
            | ((s.plays_left as u32 as u64) << 8)
            | ((s.extra_draw as u32 as u64) << 40),
    );
    hash_mix2(&mut h1, &mut h2, s.score as u64);
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.stamina as u32 as u64) << 32) | (s.genki as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.impression as u32 as u64) << 32) | (s.focus as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.motivation as u32 as u64) << 32) | (s.good as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.perfect as u32 as u64) << 32) | (s.fullpower as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.fullpower_total as u32 as u64) << 32) | (s.enthusiasm as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.consumed_genki as u32 as u64) << 32) | (s.consumed_impression as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.consumed_stamina as u32 as u64) << 32) | (s.trouble as u32 as u64),
    );
    let st_code = s.stance.map(|x| x as u64 + 1).unwrap_or(0);
    let lt_code = s.last_type.map(|x| x as u64 + 1).unwrap_or(0);
    hash_mix2(
        &mut h1,
        &mut h2,
        st_code
            | ((s.stance_level as u64) << 4)
            | ((s.meta as u64) << 8)
            | ((s.meta_half as u64) << 12)
            | (lt_code << 20)
            | ((s.fresh_res as u64) << 24)
            | ((s.fresh_tbuff as u64) << 32)
            | ((s.cost_cut as u16 as u64) << 48),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.stance_changes as u32 as u64) << 32) | (s.debuff_immune as u32 as u64),
    );
    for &c in &s.stance_counts {
        hash_mix(&mut h1, c as u64);
    }
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.cards_used as u32 as u64) << 32) | (s.turn_uses as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.turn_active_uses as u32 as u64) << 32) | (s.turn_mental_uses as u32 as u64),
    );
    hash_mix2(&mut h1, &mut h2, s.reshuffle_pos as u64);

    for &t in &s.tbuff {
        hash_mix(&mut h1, t as u64);
    }
    hash_mix2(&mut h1, &mut h2, s.no_tag_buffs.len() as u64);
    for (tag, rem) in &s.no_tag_buffs {
        for &b in tag.as_bytes() {
            hash_mix(&mut h1, b as u64);
        }
        hash_mix(&mut h2, *rem as u64);
    }
    hash_mix2(&mut h1, &mut h2, s.debuff_order.len() as u64);
    for d in &s.debuff_order {
        for &b in d.as_bytes() {
            hash_mix(&mut h1, b as u64);
        }
    }

    hash_mix2(&mut h1, &mut h2, s.pct.len() as u64);
    for p in &s.pct {
        for &b in p.kind.to_name().as_bytes() {
            hash_mix(&mut h1, b as u64);
        }
        hash_mix2(
            &mut h1,
            &mut h2,
            p.value.to_bits() ^ ((p.turns.unwrap_or(-1) as u32 as u64) << 1) ^ (p.fresh as u64),
        );
    }

    hash_mix2(&mut h1, &mut h2, s.repeat.len() as u64);
    for rep in &s.repeat {
        hash_mix2(
            &mut h1,
            &mut h2,
            ((rep.n as u32 as u64) << 32)
                ^ ((rep.uses as u32 as u64) << 16)
                ^ ((rep.turns.unwrap_or(-1) as u32 as u64) << 2)
                ^ ((rep.fresh as u64) << 1)
                ^ (rep.active_only as u64),
        );
        for &byte in rep.filter.as_bytes() {
            hash_mix(&mut h1, byte as u64);
        }
    }

    if let Some((a, b)) = s.next_cost {
        hash_mix2(&mut h1, &mut h2, ((a as u32 as u64) << 32) | (b as u32 as u64));
        for &byte in s.next_cost_filter.as_bytes() {
            hash_mix(&mut h1, byte as u64);
        }
    } else {
        hash_mix(&mut h1, 0xdeadbeef);
    }

    hash_mix2(&mut h1, &mut h2, s.triggers.len() as u64);
    let mut tsum = 0u64;
    let mut txor = 0u64;
    for tr in s.triggers.iter() {
        let mut th = splitmix64(tr.trigger.event as u64);
        for &b in tr.trigger.filter.as_bytes() {
            hash_mix(&mut th, b as u64);
        }
        hash_mix(&mut th, tr.trigger.n as u64);
        hash_mix(&mut th, tr.trigger.then.len() as u64);
        hash_mix(&mut th, tr.left.unwrap_or(-1) as u64);
        hash_mix(&mut th, tr.expiry.unwrap_or(usize::MAX) as u64);
        hash_mix(&mut th, tr.count as u64);
        hash_mix(&mut th, tr.fired_this_turn as u64);
        hash_mix(&mut th, tr.replay_self as u64);
        if let Some(own) = tr.owner {
            hash_mix(&mut th, s.cards[own].0 as u64 + 1);
        }
        tsum = tsum.wrapping_add(th);
        txor ^= th;
    }
    hash_mix2(&mut h1, &mut h2, tsum);
    hash_mix2(&mut h1, &mut h2, txor);

    hash_mix2(&mut h1, &mut h2, s.delayed.len() as u64);
    let mut dsum = 0u64;
    let mut dxor = 0u64;
    for d in &s.delayed {
        let dh = splitmix64(
            ((d.at_turn as u64) << 16) | ((d.effects.len() as u64) << 1) | (d.at_end as u64),
        );
        dsum = dsum.wrapping_add(dh);
        dxor ^= dh;
    }
    hash_mix2(&mut h1, &mut h2, dsum);
    hash_mix2(&mut h1, &mut h2, dxor);

    // Drinks (slot occupancy & names)
    let mut dmask = 0u64;
    for (i, d) in s.drinks.iter().enumerate() {
        if let Some(drink) = d {
            dmask |= 1u64 << i;
            for &b in drink.name.as_bytes() {
                hash_mix(&mut h1, b as u64);
            }
        }
    }
    hash_mix2(&mut h1, &mut h2, dmask);

    // Hand
    if preserve_discard {
        hash_mix2(&mut h1, &mut h2, s.hand.len() as u64);
        for &inst in &s.hand {
            hash_mix2(&mut h1, &mut h2, card_sig_hash(s, inst));
        }
    } else {
        hash_pile_multiset(&mut h1, &mut h2, s, &s.hand);
    }

    // Deck: unknown prefix order-independent, known top order-preserving
    let known = s.known.min(s.deck.len());
    let n_unk = s.deck.len() - known;
    hash_pile_multiset(&mut h1, &mut h2, s, &s.deck[..n_unk]);
    hash_mix2(&mut h1, &mut h2, known as u64);
    for &inst in &s.deck[n_unk..] {
        hash_mix2(&mut h1, &mut h2, card_sig_hash(s, inst));
    }

    // Discard
    if preserve_discard {
        hash_mix2(&mut h1, &mut h2, s.discard.len() as u64);
        for &inst in &s.discard {
            hash_mix2(&mut h1, &mut h2, card_sig_hash(s, inst));
        }
    } else {
        hash_pile_multiset(&mut h1, &mut h2, s, &s.discard);
    }

    // Removed & held
    hash_pile_multiset(&mut h1, &mut h2, s, &s.removed);
    hash_mix2(&mut h1, &mut h2, s.held.len() as u64);
    for &inst in &s.held {
        hash_mix2(&mut h1, &mut h2, card_sig_hash(s, inst));
    }

    (h1, h2)
}

#[inline]
fn eval_model_interior(s: &State, model: &DistillModel, raw: f64) -> f64 {
    if !s.is_lesson && !model.is_qmode() {
        match s.utility() {
            Some(u) => u.eval_interior(raw, s.stamina, s.remaining_drinks()),
            None => raw,
        }
    } else {
        raw
    }
}

#[inline]
fn rollout_actions_for_policy(s: &State, policy: RolloutPolicy<'_>) -> SmallVec<[Action; 10]> {
    match policy {
        RolloutPolicy::Heuristic { .. } | RolloutPolicy::Leaf { .. } => rollout_actions(s),
        RolloutPolicy::Distilled { .. } => rollout_actions_distilled(s),
    }
}

#[inline]
fn quick_eval_state(
    s: &State,
    policy: RolloutPolicy<'_>,
    scratch: Option<&mut DistillScratch>,
) -> f64 {
    if s.is_lesson && (s.done || s.is_lesson_perfect()) {
        return lesson_outcome(s);
    }
    match policy {
        RolloutPolicy::Heuristic { weights, .. } => value(s, &weights),
        RolloutPolicy::Leaf { weights, .. } => value(s, &weights),
        RolloutPolicy::Distilled { model, map, .. } => {
            let mut local;
            let sc = match scratch {
                Some(sc) => sc,
                None => {
                    local = DistillScratch::new(model);
                    &mut local
                }
            };
            let raw = model.value_single(s, map, sc);
            eval_model_interior(s, model, raw)
        }
    }
}

/// Evaluate a concrete end-of-turn state via 1-ply next-turn lookahead on an independent
/// reshuffled unknown deck (zero clairvoyance about the rollout world's actual future draw).
fn lookahead_eval_end_of_turn(
    end_state: &State,
    eval_seed: u64,
    policy: RolloutPolicy<'_>,
    scratch: Option<&mut DistillScratch>,
) -> (bool, f64) {
    if end_state.is_lesson && (end_state.done || end_state.is_lesson_perfect()) {
        return (true, lesson_outcome(end_state));
    }
    if !end_state.turn_over || end_state.done {
        return (false, quick_eval_state(end_state, policy, scratch));
    }

    let mut nxt = end_state.clone();
    let mut lr = Rng::seed_from_u64(eval_seed);
    shuffle_pile(&mut nxt, &mut lr);
    end_turn(&mut nxt, &mut lr);

    if nxt.done {
        return if nxt.is_lesson {
            (nxt.is_lesson_perfect(), lesson_outcome(&nxt))
        } else {
            (false, terminal_utility(&nxt))
        };
    }

    let next_acts = rollout_actions_for_policy(&nxt, policy);
    if next_acts.is_empty() {
        return (false, quick_eval_state(&nxt, policy, scratch));
    }

    let mut best_perfect = false;
    let mut best_v = f64::NEG_INFINITY;
    let mut has_best = false;
    let mut cand = nxt.clone();

    match policy {
        RolloutPolicy::Distilled { model, map, .. } => {
            let mut local;
            let sc = match scratch {
                Some(sc) => sc,
                None => {
                    local = DistillScratch::new(model);
                    &mut local
                }
            };
            model.prepare_base(&nxt, map, sc);
            for b in next_acts {
                cand.clone_from_state(&nxt);
                let mut br = lr;
                apply(&mut cand, b, &mut br);
                cand.chosen.clear();
                let (ip, v) = if nxt.is_lesson && (cand.done || cand.is_lesson_perfect()) {
                    (true, lesson_outcome(&cand))
                } else if cand.turn_over && !cand.done && cand.turn >= cand.max_turns {
                    close_turn(&mut cand, &mut br);
                    if cand.is_lesson {
                        (cand.is_lesson_perfect(), lesson_outcome(&cand))
                    } else {
                        (false, terminal_utility(&cand))
                    }
                } else {
                    let raw = model.value_from_base(&nxt, &cand, map, sc);
                    (false, eval_model_interior(&cand, model, raw))
                };
                if !has_best || (ip && !best_perfect) || (ip == best_perfect && v > best_v) {
                    best_perfect = ip;
                    best_v = v;
                    has_best = true;
                }
            }
        }
        RolloutPolicy::Heuristic { weights, .. } | RolloutPolicy::Leaf { weights, .. } => {
            for b in next_acts {
                cand.clone_from_state(&nxt);
                let mut br = lr;
                apply(&mut cand, b, &mut br);
                cand.chosen.clear();
                let (ip, v) = if nxt.is_lesson && (cand.done || cand.is_lesson_perfect()) {
                    (true, lesson_outcome(&cand))
                } else if cand.turn_over && !cand.done && cand.turn >= cand.max_turns {
                    close_turn(&mut cand, &mut br);
                    if cand.is_lesson {
                        (cand.is_lesson_perfect(), lesson_outcome(&cand))
                    } else {
                        (false, terminal_utility(&cand))
                    }
                } else {
                    (false, value(&cand, &weights))
                };
                if !has_best || (ip && !best_perfect) || (ip == best_perfect && v > best_v) {
                    best_perfect = ip;
                    best_v = v;
                    has_best = true;
                }
            }
        }
    }

    if has_best {
        (best_perfect, best_v)
    } else {
        (false, quick_eval_state(&nxt, policy, None))
    }
}

/// After a stochastic chance boundary resolves into a concrete drawn hand inside one sampled
/// rollout deal, finish the remaining plays of the current turn via bounded same-turn beam
/// search + 1-ply next-turn lookahead, leaving `s` at `turn_over` (or `done`) before `end_turn`.
fn finish_current_turn_lookahead<R: ExamRng>(
    s: &mut State,
    rng: &mut R,
    policy: RolloutPolicy<'_>,
    mut scratch: Option<&mut DistillScratch>,
) {
    if s.turn_over || s.done {
        return;
    }

    let mut frontier: Vec<State> = vec![s.clone()];
    let mut completed: Vec<State> = Vec::new();
    let mut seen_mid: HashSet<(u64, u64)> = HashSet::new();
    let mut seen_done: HashSet<(u64, u64)> = HashSet::new();
    seen_mid.insert(intra_turn_state_key(s));

    for _ in 0..POST_CHANCE_MAX_PLIES {
        if frontier.is_empty() {
            break;
        }
        let ply_seed = rng.next_u64();
        let mut next_frontier: Vec<(f64, usize, State)> = Vec::new();
        for st in frontier {
            let acts = rollout_actions_for_policy(&st, policy);
            if acts.is_empty() {
                if seen_done.insert(intra_turn_state_key(&st)) {
                    completed.push(st);
                }
                continue;
            }
            for a in acts {
                let mut child = st.clone();
                let mut cr = Rng::seed_from_u64(ply_seed);
                apply(&mut child, a, &mut cr);
                child.chosen.clear();
                let key = intra_turn_state_key(&child);
                if child.turn_over || child.done {
                    if seen_done.insert(key) {
                        completed.push(child);
                    }
                } else if seen_mid.insert(key) {
                    let sc = quick_eval_state(&child, policy, scratch.as_deref_mut());
                    let ord = next_frontier.len();
                    next_frontier.push((sc, ord, child));
                }
            }
        }
        next_frontier.sort_by(|a, b| b.0.total_cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
        next_frontier.truncate(POST_CHANCE_BEAM_WIDTH);
        frontier = next_frontier.into_iter().map(|(_, _, st)| st).collect();
    }

    for st in frontier {
        if seen_done.insert(intra_turn_state_key(&st)) {
            completed.push(st);
        }
    }

    if completed.is_empty() {
        return;
    }
    if completed.len() == 1 {
        *s = completed.into_iter().next().unwrap();
        return;
    }

    if completed.len() > POST_CHANCE_LOOKAHEAD_TOP {
        let mut scored: Vec<(f64, usize, State)> = completed
            .into_iter()
            .enumerate()
            .map(|(idx, st)| {
                let sc = quick_eval_state(&st, policy, scratch.as_deref_mut());
                (sc, idx, st)
            })
            .collect();
        scored.sort_by(|a, b| b.0.total_cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
        scored.truncate(POST_CHANCE_LOOKAHEAD_TOP);
        completed = scored.into_iter().map(|(_, _, st)| st).collect();
    }

    let eval_seed = rng.next_u64();
    let mut best_idx = 0usize;
    let mut best_perfect = false;
    let mut best_v = f64::NEG_INFINITY;
    for (idx, st) in completed.iter().enumerate() {
        let (ip, v) =
            lookahead_eval_end_of_turn(st, eval_seed, policy, scratch.as_deref_mut());
        if idx == 0 || (ip && !best_perfect) || (ip == best_perfect && v > best_v) {
            best_idx = idx;
            best_perfect = ip;
            best_v = v;
        }
    }
    *s = completed.swap_remove(best_idx);
}

/// Replay a deterministic follow-up step on `c`, falling back to `(CardId, CardMods)` match
/// if an earlier `hand_pick` / `move_named` pulled an identical duplicate instance id.
fn replay_followup_step<R: ExamRng>(c: &mut State, step: &FollowUpStep, rng: &mut R) {
    let act = match step.action {
        Action::Play(inst) => {
            if c.hand.contains(&inst) && playable(c, inst) {
                Action::Play(inst)
            } else if let Some((cid, mods)) = step.play_sig {
                if let Some(&alt) = c
                    .hand
                    .iter()
                    .find(|&&i| c.cards[i] == cid && c.mods[i] == mods && playable(c, i))
                {
                    Action::Play(alt)
                } else {
                    debug_assert!(
                        false,
                        "deterministic intra-turn follow-up Play({inst}) became illegal"
                    );
                    return;
                }
            } else {
                return;
            }
        }
        Action::Drink(slot) => {
            if c.drinks.get(slot).is_some_and(Option::is_some) {
                Action::Drink(slot)
            } else {
                debug_assert!(
                    false,
                    "deterministic intra-turn follow-up Drink({slot}) became illegal"
                );
                return;
            }
        }
        Action::Rest => Action::Rest,
    };
    if !step.forced_choices.is_empty() {
        c.forced.clone_from(&step.forced_choices);
    }
    apply(c, act, rng);
    c.forced.clear();
    c.chosen.clear();
}

/// Prune a single root's expanded intra-turn leaves down to `cap`, balancing both
/// heuristic and distilled rankings plus second-step action diversity.
fn prune_root_leaves(
    leaves: Vec<(State, Candidate)>,
    cap: usize,
    w: &PlanWeights,
    model: Option<&DistillModel>,
    pool_map: Option<&PoolVocabMap>,
    mut scratch: Option<&mut DistillScratch>,
) -> Vec<(State, Candidate)> {
    if leaves.len() <= cap {
        return leaves;
    }
    let n = leaves.len();
    let mut heur_scores = Vec::with_capacity(n);
    let mut model_scores = Vec::with_capacity(n);
    for (st, _) in &leaves {
        let hs = if st.is_lesson && (st.done || st.is_lesson_perfect()) {
            lesson_outcome(st)
        } else {
            value(st, w)
        };
        heur_scores.push(hs);
        let ms = match (model, pool_map, scratch.as_deref_mut()) {
            (Some(m), Some(map), Some(sc)) => {
                if st.is_lesson && (st.done || st.is_lesson_perfect()) {
                    lesson_outcome(st)
                } else {
                    eval_model_interior(st, m, m.value_single(st, map, sc))
                }
            }
            _ => hs,
        };
        model_scores.push(ms);
    }

    let mut chosen = vec![false; n];
    let mut picked: Vec<usize> = Vec::with_capacity(cap);

    // 1. Keep the top leaf per distinct immediate second-step action (by heuristic score).
    let mut second_best: Vec<(Option<Action>, usize)> = Vec::new();
    for (i, (_, cand)) in leaves.iter().enumerate() {
        let sec = cand.follow_ups.first().map(|f| f.action);
        if let Some((_, best_i)) = second_best.iter_mut().find(|(a, _)| *a == sec) {
            if heur_scores[i] > heur_scores[*best_i] {
                *best_i = i;
            }
        } else {
            second_best.push((sec, i));
        }
    }
    second_best.sort_by(|a, b| {
        heur_scores[b.1]
            .total_cmp(&heur_scores[a.1])
            .then_with(|| a.1.cmp(&b.1))
    });
    for (_, idx) in second_best {
        if picked.len() >= cap {
            break;
        }
        if !chosen[idx] {
            chosen[idx] = true;
            picked.push(idx);
        }
    }

    // 2. Interleave remaining slots by distilled score and heuristic score.
    let mut by_model: Vec<usize> = (0..n).collect();
    by_model.sort_by(|&a, &b| model_scores[b].total_cmp(&model_scores[a]).then_with(|| a.cmp(&b)));
    let mut by_heur: Vec<usize> = (0..n).collect();
    by_heur.sort_by(|&a, &b| heur_scores[b].total_cmp(&heur_scores[a]).then_with(|| a.cmp(&b)));

    let mut mi = 0usize;
    let mut hi = 0usize;
    while picked.len() < cap && (mi < n || hi < n) {
        while mi < n && chosen[by_model[mi]] {
            mi += 1;
        }
        if mi < n && picked.len() < cap {
            let idx = by_model[mi];
            chosen[idx] = true;
            picked.push(idx);
            mi += 1;
        }
        while hi < n && chosen[by_heur[hi]] {
            hi += 1;
        }
        if hi < n && picked.len() < cap {
            let idx = by_heur[hi];
            chosen[idx] = true;
            picked.push(idx);
            hi += 1;
        }
    }

    picked.sort_unstable();
    let mut out = Vec::with_capacity(picked.len());
    let mut slots: Vec<Option<(State, Candidate)>> = leaves.into_iter().map(Some).collect();
    for idx in picked {
        if let Some(item) = slots[idx].take() {
            out.push(item);
        }
    }
    out
}

/// Expand deterministic same-turn follow-up action sequences from root up to any chance
/// boundary (draw, hand redraw/reshuffle, random generation, or RNG branch), deduplicating
/// transposed identical same-turn states and bounding depth/branching.
fn expand_intra_turn_candidates(
    s: &State,
    acts: &[Action],
    cfg: &SearchConfig,
    w: &PlanWeights,
    model: Option<&DistillModel>,
    pool_map: Option<&PoolVocabMap>,
    ext_scratch: Option<&mut DistillScratch>,
) -> Vec<Candidate> {
    let mut owned_scratch = if ext_scratch.is_some() {
        None
    } else {
        model.map(DistillScratch::new)
    };
    let mut scratch_ref = match ext_scratch {
        Some(sc) => Some(sc),
        None => owned_scratch.as_mut(),
    };
    let mut buckets: Vec<Vec<(State, Candidate)>> = Vec::new();

    for &a in acts {
        if let Some(only) = cfg.only {
            if a != only {
                continue;
            }
        }
        let vs = if cfg.expand {
            variants(s, a)
        } else {
            vec![Vec::new()]
        };
        for fk in vs {
            let fc: Vec<ForcedChoice> = fk.iter().map(option_key_to_forced).collect();
            let (s1, is_chance1) = probe_intra_turn_step(s, a, &fc);
            if s1.turn_over || s1.done || is_chance1 || INTRA_TURN_MAX_DEPTH <= 1 {
                let ended_at_chance = is_chance1 && !s1.turn_over && !s1.done;
                buckets.push(vec![(
                    s1,
                    Candidate {
                        action: a,
                        forced_keys: fk,
                        forced_choices: fc,
                        follow_ups: Vec::new(),
                        ended_at_chance,
                    },
                )]);
                continue;
            }

            // BFS over deterministic same-turn follow-ups for this root `(a, fk)`.
            let mut leaves: Vec<(State, Candidate)> = Vec::new();
            let mut seen_mid: HashSet<(u64, u64)> = HashSet::new();
            let mut seen_leaf: HashSet<(u64, u64)> = HashSet::new();
            let mut queue: VecDeque<(State, Vec<FollowUpStep>, usize)> = VecDeque::new();
            seen_mid.insert(intra_turn_state_key(&s1));
            queue.push_back((s1, Vec::new(), 1));

            while let Some((cur, path, depth)) = queue.pop_front() {
                let next_acts = legal_actions(&cur);
                if next_acts.is_empty() {
                    let key = intra_turn_state_key(&cur);
                    if seen_leaf.insert(key) {
                        leaves.push((
                            cur,
                            Candidate {
                                action: a,
                                forced_keys: fk.clone(),
                                forced_choices: fc.clone(),
                                follow_ups: path,
                                ended_at_chance: false,
                            },
                        ));
                    }
                    continue;
                }
                for na in next_acts {
                    let mut nvs = if cfg.expand {
                        variants(&cur, na)
                    } else {
                        vec![Vec::new()]
                    };
                    if nvs.len() > INTRA_TURN_MAX_FOLLOWUP_VARIANTS {
                        nvs.truncate(INTRA_TURN_MAX_FOLLOWUP_VARIANTS);
                    }
                    let play_sig = match na {
                        Action::Play(inst) => Some((cur.cards[inst], cur.mods[inst])),
                        _ => None,
                    };
                    for nfk in nvs {
                        let nfc: Vec<ForcedChoice> =
                            nfk.iter().map(option_key_to_forced).collect();
                        let (next_s, is_chance) = probe_intra_turn_step(&cur, na, &nfc);
                        let mut next_path = Vec::with_capacity(path.len() + 1);
                        next_path.extend(path.iter().cloned());
                        next_path.push(FollowUpStep {
                            action: na,
                            forced_choices: nfc,
                            play_sig,
                        });
                        let key = intra_turn_state_key(&next_s);
                        let next_depth = depth + 1;
                        if next_s.turn_over
                            || next_s.done
                            || is_chance
                            || next_depth >= INTRA_TURN_MAX_DEPTH
                        {
                            if seen_leaf.insert(key) {
                                let ended_at_chance = is_chance && !next_s.turn_over && !next_s.done;
                                leaves.push((
                                    next_s,
                                    Candidate {
                                        action: a,
                                        forced_keys: fk.clone(),
                                        forced_choices: fc.clone(),
                                        follow_ups: next_path,
                                        ended_at_chance,
                                    },
                                ));
                            }
                        } else if seen_mid.insert(key) {
                            queue.push_back((next_s, next_path, next_depth));
                        }
                    }
                }
            }

            let pruned = prune_root_leaves(
                leaves,
                INTRA_TURN_MAX_PER_ROOT,
                w,
                model,
                pool_map,
                scratch_ref.as_deref_mut(),
            );
            if !pruned.is_empty() {
                buckets.push(pruned);
            }
        }
    }

    // Enforce global candidate budget while guaranteeing every root bucket retains >= 1 entry.
    let total: usize = buckets.iter().map(Vec::len).sum();
    if total > INTRA_TURN_MAX_CANDS && !buckets.is_empty() {
        let nb = buckets.len();
        let per_bucket = (INTRA_TURN_MAX_CANDS / nb).max(1);
        for bucket in &mut buckets {
            if bucket.len() > per_bucket {
                let taken = std::mem::take(bucket);
                *bucket = prune_root_leaves(
                    taken,
                    per_bucket,
                    w,
                    model,
                    pool_map,
                    scratch_ref.as_deref_mut(),
                );
            }
        }
    }

    buckets
        .into_iter()
        .flatten()
        .map(|(_, cand)| cand)
        .collect()
}

struct WorkerPart {
    /// Per candidate index: `(anchored_mean, rollouts, hits, util_mean, samples, traces)`.
    per_cand: Vec<(f64, usize, usize, f64, Vec<f64>, Vec<Vec<i64>>)>,
    /// Per action index in `acts`: `(anchored_mean, rollouts, hits, util_mean, top_cand_idx)`.
    per_action: Vec<(f64, usize, usize, f64, Option<usize>)>,
    total_rollouts: usize,
}

/// Conservative check: true if `effects` contain any `Draw` or `Zone` operation that could
/// read the hidden shuffled deck prefix in an order-sensitive way.
fn effects_may_read_deck(effects: &[Effect]) -> bool {
    for e in effects {
        match e {
            Effect::Draw { n } if *n > 0 => return true,
            Effect::Zone { .. } => return true,
            Effect::If { then, .. }
            | Effect::StageStart { then }
            | Effect::Delayed { then, .. } => {
                if effects_may_read_deck(then) {
                    return true;
                }
            }
            Effect::Trigger(td) => {
                if effects_may_read_deck(&td.then) {
                    return true;
                }
            }
            Effect::Replay { event, .. } => {
                if effects_may_read_deck(&event.data().then) {
                    return true;
                }
            }
            _ => {}
        }
    }
    false
}

/// Conservative check: true if executing `cand` from `s` (including any active triggers or
/// same-turn delayed effects) could read the hidden shuffled deck prefix order-sensitively.
fn action_may_read_hidden_deck(s: &State, cand: &Candidate) -> bool {
    let action_reads = match cand.action {
        Action::Play(inst) => effects_may_read_deck(&s.card(inst).effects),
        Action::Drink(slot) => s
            .drinks
            .get(slot)
            .and_then(|d| d.as_ref())
            .is_some_and(|d| effects_may_read_deck(&d.effects)),
        Action::Rest => false,
    };
    if action_reads || !cand.follow_ups.is_empty() {
        return true;
    }
    for t in s.triggers.iter() {
        if effects_may_read_deck(&t.trigger.then) {
            return true;
        }
        if t.replay_self {
            if let Some(own) = t.owner {
                if effects_may_read_deck(&s.card(own).effects) {
                    return true;
                }
            }
        }
    }
    for d in &s.delayed {
        if d.at_turn == s.turn && effects_may_read_deck(&d.effects) {
            return true;
        }
    }
    false
}

#[allow(clippy::too_many_arguments)]
fn race_worker(
    s: &State,
    acts: &[Action],
    cands: &[Candidate],
    policy: RolloutPolicy<'_>,
    intra_turn_expand: bool,
    deadline: Instant,
    max_rollouts: Option<usize>,
    solver_target: Option<f64>,
    lesson_mode: bool,
    z_eff: f64,
    zf: f64,
    min_rounds: usize,
    elim0: usize,
    collect_traces: bool,
    seed: u64,
    ext_scratch: Option<&mut DistillScratch>,
    ext_work_state: Option<&mut State>,
) -> WorkerPart {
    let nc = cands.len();
    let mut vals: Vec<Vec<f64>> = vec![Vec::new(); nc];
    let mut traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    let mut util: Vec<Vec<f64>> = vec![Vec::new(); nc];
    let mut alive: Vec<usize> = (0..nc).collect();
    let mut rng = Rng::seed_from_u64(seed);
    let mut owned_scratch = if ext_scratch.is_some() {
        None
    } else {
        match policy {
            RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. } => {
                Some(DistillScratch::new(model))
            }
            RolloutPolicy::Heuristic { .. } => None,
        }
    };
    let mut scratch: Option<&mut DistillScratch> = match ext_scratch {
        Some(sc) => Some(sc),
        None => owned_scratch.as_mut(),
    };

    let pool = Arc::clone(&s.pool);
    let mut owned_work_state: Option<State> = None;
    let c: &mut State = match ext_work_state {
        Some(ws) => ws,
        None => owned_work_state.get_or_insert_with(|| s.clone()),
    };

    // Lossless-safe deterministic terminal-action cache: if a candidate immediately finishes
    // the battle on round 0 with zero RNG consumption and zero hidden-deck dependence, replay
    // its exact `(v, u, trace)` in O(1) on subsequent rounds while preserving bit-exact RNG
    // consumption, sample counts, and scores.
    let mut det_terminal: Vec<Option<(f64, f64, SmallVec<[i64; 2]>)>> = vec![None; nc];
    let hidden_n = s.deck.len().saturating_sub(s.known);
    let mut deck_after_shuffle: SmallVec<[usize; 32]> = SmallVec::new();
    let min_elim = elim0.max(2);
    let first_elim_round = if min_elim % 2 == 0 {
        min_elim
    } else {
        min_elim + 1
    };

    let mut done_n = 0usize;
    let mut rounds = 0usize;
    while alive.len() > 1 {
        if rounds >= min_rounds {
            if let Some(cap) = max_rollouts {
                if done_n >= cap {
                    break;
                }
            } else if Instant::now() >= deadline {
                break;
            } else if rounds >= first_elim_round
                && alive.iter().all(|&ci| det_terminal[ci].is_some())
            {
                // All surviving candidates are deterministic terminal ties after elimination
                // has already run; stop instead of spinning until `deadline`.
                break;
            }
        }
        let world_seed = rng.next_u64();
        for &ci in &alive {
            if let Some((v, u, ref cached_tr)) = det_terminal[ci] {
                vals[ci].push(v);
                if collect_traces && !cached_tr.is_empty() {
                    traces[ci].push(cached_tr.to_vec());
                }
                util[ci].push(u);
                continue;
            }
            let cand = &cands[ci];
            let mut r = Rng::seed_from_u64(world_seed);
            c.clone_from_state(s);
            shuffle_pile(c, &mut r);
            let rng_after_shuffle = r;
            if rounds == 0 && hidden_n > 1 {
                deck_after_shuffle.clear();
                deck_after_shuffle.extend_from_slice(&c.deck);
            }
            if !cand.forced_choices.is_empty() {
                c.forced.clone_from(&cand.forced_choices);
            }
            apply_with_pool(c, &pool, cand.action, &mut r);
            if !c.forced.is_empty() {
                c.forced.clear();
            }
            if intra_turn_expand {
                if !c.chosen.is_empty() {
                    c.chosen.clear();
                }
                for step in &cand.follow_ups {
                    if c.turn_over || c.done {
                        break;
                    }
                    replay_followup_step(c, step, &mut r);
                }
                if !c.turn_over && !c.done {
                    let _ = cand.ended_at_chance;
                    finish_current_turn_lookahead(c, &mut r, policy, scratch.as_deref_mut());
                }
            }
            let ended_here = c.done || (c.turn_over && c.turn >= c.max_turns);
            let mut tr = if collect_traces {
                Vec::with_capacity(s.turns_left())
            } else {
                Vec::new()
            };
            let v = playout_with_policy_with_pool(
                c,
                &pool,
                &mut r,
                policy,
                scratch.as_deref_mut(),
                if collect_traces { Some(&mut tr) } else { None },
            );
            let u = match solver_target {
                Some(t) => {
                    let hit = if v >= t { 1.0 } else { 0.0 };
                    // POLICY[BATTLE-10] Nudge target utility toward higher scores.
                    hit + 1e-4 * v / t.max(1.0)
                }
                None if lesson_mode => lesson_outcome(c),
                None => v,
            };
            if rounds == 0
                && ended_here
                && c.done
                && c.max_turns == s.max_turns
                && r == rng_after_shuffle
                && (hidden_n <= 1
                    || (c.deck.as_slice() == deck_after_shuffle.as_slice()
                        && !action_may_read_hidden_deck(s, cand)))
            {
                let mut cached_tr = SmallVec::<[i64; 2]>::new();
                if collect_traces && !tr.is_empty() {
                    cached_tr.extend_from_slice(&tr);
                }
                det_terminal[ci] = Some((v, u, cached_tr));
            }
            vals[ci].push(v);
            if collect_traces && !tr.is_empty() {
                traces[ci].push(tr);
            }
            util[ci].push(u);
        }
        done_n += alive.len();
        rounds += 1;

        if rounds >= elim0 && rounds % 2 == 0 {
            let lead = *alive
                .iter()
                .max_by(|&&a, &&b| {
                    let sa: f64 = util[a].iter().sum();
                    let sb: f64 = util[b].iter().sum();
                    sa.total_cmp(&sb)
                })
                .unwrap();
            let ul = &util[lead];
            // A short lucky streak can make "rest, then draw a finisher" look
            // certain. Keep testing near-tied PERFECT lines against hidden draws
            // for up to 32 paired worlds, still respecting the search budget.
            // POLICY[BATTLE-08] Extend close Rest comparisons to 32 rounds when draws are hidden.
            let is_unified = s.utility().is_some_and(BattleUtility::is_unified_lesson);
            let verify_rest = lesson_mode
                && s.is_lesson
                && s.perfect_score.is_some()
                && (is_unified || s.utility().is_some_and(|u| u.hp_weight == 0.0))
                && cands[lead].action == Action::Rest
                && s.turn < s.max_turns
                && s.known < s.deck.len()
                && rounds < 32;
            let rest_margin = if is_unified { 5.0 } else { 0.1 };
            let alive_len = alive.len();
            let mut keep = Vec::with_capacity(alive_len);
            for &ci in &alive {
                if ci != lead {
                    let up = &util[ci];
                    let n = up.len().min(ul.len());
                    if n > 1 {
                        let mut sum_d = 0.0;
                        for k in 0..n {
                            sum_d += ul[k] - up[k];
                        }
                        let m = sum_d / n as f64;
                        if m > 0.0 && !(verify_rest && m < rest_margin) {
                            let mut sum_sq = 0.0;
                            for k in 0..n {
                                let diff = (ul[k] - up[k]) - m;
                                sum_sq += diff * diff;
                            }
                            let var = sum_sq / (n - 1) as f64;
                            // POLICY[BATTLE-08] Prune trailing candidates at the configured paired margin.
                            let zz = if zf > 0.0 && alive_len == 2 { zf } else { z_eff };
                            if m * m * (n as f64) > zz * zz * var {
                                continue;
                            }
                        }
                    }
                }
                keep.push(ci);
            }
            alive = keep;
        }
    }

    let lead = *alive
        .iter()
        .max_by(|&&a, &&b| {
            let na = util[a].len();
            let nb = util[b].len();
            let ma = if na > 0 {
                util[a].iter().sum::<f64>() / na as f64
            } else {
                f64::NEG_INFINITY
            };
            let mb = if nb > 0 {
                util[b].iter().sum::<f64>() / nb as f64
            } else {
                f64::NEG_INFINITY
            };
            // POLICY[BATTLE-09] Favor additional samples when mean utilities tie.
            ma.total_cmp(&mb).then_with(|| na.cmp(&nb))
        })
        .unwrap_or(&0);

    let base_mean = if s.is_lesson {
        s.score as f64
    } else {
        terminal_utility(s)
    };
    let lv = &vals[lead];
    let lm = if !lv.is_empty() {
        lv.iter().sum::<f64>() / lv.len() as f64
    } else {
        base_mean
    };
    let lu = &util[lead];
    let lum = if !lu.is_empty() {
        lu.iter().sum::<f64>() / lu.len() as f64
    } else if lesson_mode {
        lesson_outcome(s)
    } else {
        base_mean
    };

    let mut cand_stats = Vec::with_capacity(nc);
    let mut min_mean = f64::INFINITY;
    let mut min_util = f64::INFINITY;
    for ci in 0..nc {
        let n = vals[ci].len();
        let (m, um) = if ci == lead || n == 0 {
            let m = if n > 0 {
                vals[ci].iter().sum::<f64>() / n as f64
            } else {
                base_mean
            };
            let um = if n > 0 {
                util[ci].iter().sum::<f64>() / n as f64
            } else if lesson_mode {
                lesson_outcome(s)
            } else {
                base_mean
            };
            (m, um)
        } else {
            let paired = n.min(lv.len());
            let mut sum_d = 0.0;
            let mut sum_du = 0.0;
            for k in 0..paired {
                sum_d += lv[k] - vals[ci][k];
                sum_du += lu[k] - util[ci][k];
            }
            let m = if lesson_mode {
                lm - sum_d / paired as f64
            } else {
                // POLICY[BATTLE-09] Keep the race leader ahead after paired correction.
                (lm - sum_d / paired as f64).min(lm - 1e-6)
            };
            let um = (lum - sum_du / paired as f64).min(lum - 1e-6);
            (m, um)
        };
        if m < min_mean {
            min_mean = m;
        }
        if um < min_util {
            min_util = um;
        }
        let hits = match solver_target {
            Some(t) => vals[ci].iter().filter(|&&v| v >= t).count(),
            None => 0,
        };
        cand_stats.push((m, n, hits, um));
    }

    if intra_turn_expand && solver_target.is_some() {
        let (_, ln, lhits, _) = cand_stats[lead];
        let lp = if ln > 0 {
            lhits as f64 / ln as f64
        } else {
            0.0
        };
        for (ci, entry) in cand_stats.iter_mut().enumerate() {
            if ci != lead && entry.1 > 0 {
                let p = entry.2 as f64 / entry.1 as f64;
                if p > lp {
                    entry.2 = (lp * entry.1 as f64).floor() as usize;
                }
            }
        }
    }

    let per_cand: Vec<(f64, usize, usize, f64, Vec<f64>, Vec<Vec<i64>>)> = cand_stats
        .into_iter()
        .zip(vals.into_iter().zip(traces))
        .map(|((m, n, hits, um), (v, tr))| (m, n, hits, um, v, tr))
        .collect();

    let lead_action = cands[lead].action;
    let mut per_action = Vec::with_capacity(acts.len());
    for &a in acts {
        let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
        if mine.is_empty() {
            per_action.push((min_mean - 1e-6, 0, 0, min_util - 1e-6, None));
            continue;
        }
        let top = if mine.contains(&lead) {
            lead
        } else if lesson_mode {
            *mine
                .iter()
                .max_by(|&&i, &&j| per_cand[i].3.total_cmp(&per_cand[j].3))
                .unwrap()
        } else {
            *mine
                .iter()
                .max_by(|&&i, &&j| per_cand[i].0.total_cmp(&per_cand[j].0))
                .unwrap()
        };
        let (m, n, hits, um, _, _) = &per_cand[top];
        per_action.push((*m, *n, *hits, *um, Some(top)));
    }

    if solver_target.is_some() {
        if let Some(lead_ai) = acts.iter().position(|&a| a == lead_action) {
            let (_, ln, lhits, _, _) = per_action[lead_ai];
            let lp = if ln > 0 {
                lhits as f64 / ln as f64
            } else {
                0.0
            };
            for (ai, entry) in per_action.iter_mut().enumerate() {
                if ai != lead_ai && entry.1 > 0 {
                    let p = entry.2 as f64 / entry.1 as f64;
                    if p > lp {
                        entry.2 = (lp * entry.1 as f64).floor() as usize;
                    }
                }
            }
        }
    }

    WorkerPart {
        per_cand,
        per_action,
        total_rollouts: done_n,
    }
}

/// Evaluate all legal actions from `s` with CRN racing (`search.evaluate`).
/// Pass `model = Some(&distill_model)` to use the distilled policy inside the rollout loop.
pub fn evaluate(s: &State, cfg: &SearchConfig, model: Option<&DistillModel>) -> SearchResult {
    let mut work_state = None;
    evaluate_inner(
        s,
        cfg,
        model,
        None,
        None,
        &mut work_state,
        AdaptiveRaceConfig::default(),
    )
}

/// Evaluate all legal actions from `s` with CRN racing, reusing a hoisted `PoolVocabMap` and
/// optional `DistillScratch` across sequential decisions (bit-exact with [`evaluate`]).
pub fn evaluate_with_pool_map(
    s: &State,
    cfg: &SearchConfig,
    model: Option<&DistillModel>,
    pool_map: Option<&PoolVocabMap>,
    scratch: Option<&mut DistillScratch>,
) -> SearchResult {
    let mut work_state = None;
    evaluate_inner(
        s,
        cfg,
        model,
        pool_map,
        scratch,
        &mut work_state,
        AdaptiveRaceConfig::default(),
    )
}

/// Evaluate all legal actions from `s` with CRN racing, optional hoisted `PoolVocabMap` /
/// `DistillScratch`, and opt-in [`AdaptiveRaceConfig`] (`Balanced`/`Fast` tuning; OFF by default).
pub fn evaluate_with_options(
    s: &State,
    cfg: &SearchConfig,
    model: Option<&DistillModel>,
    pool_map: Option<&PoolVocabMap>,
    scratch: Option<&mut DistillScratch>,
    adaptive: AdaptiveRaceConfig,
) -> SearchResult {
    let mut work_state = None;
    evaluate_inner(s, cfg, model, pool_map, scratch, &mut work_state, adaptive)
}

fn evaluate_inner(
    s: &State,
    cfg: &SearchConfig,
    model: Option<&DistillModel>,
    ext_pool_map: Option<&PoolVocabMap>,
    mut ext_scratch: Option<&mut DistillScratch>,
    work_state: &mut Option<State>,
    adaptive: AdaptiveRaceConfig,
) -> SearchResult {
    let acts = legal_actions(s);
    let report_target = cfg.target.or(match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    });

    if acts.is_empty() {
        return SearchResult {
            objective: cfg.objective,
            best_action: Action::Rest,
            total_rollouts: 0,
            actions: Vec::new(),
            variants: Vec::new(),
        };
    }

    if acts.len() == 1 && cfg.only.is_none() {
        let a = acts[0];
        let mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        let p_reach = report_target.map(|_| 0.0);
        let obj_val = match cfg.objective {
            Objective::Mean => mean,
            Objective::Lesson => lesson_outcome(s),
            Objective::Target(_) => 0.0,
            Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
        };
        return SearchResult {
            objective: cfg.objective,
            best_action: a,
            total_rollouts: 0,
            actions: vec![ActionStats {
                action: a,
                mean,
                rollouts: 0,
                p_reach,
                objective_value: obj_val,
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            }],
            variants: Vec::new(),
        };
    }

    let w = cfg
        .weights
        .map(|b| weights_for_with_base(s, b))
        .unwrap_or_else(|| weights_for(s));
    let owned_pool_map = match (model, ext_pool_map) {
        (Some(m), None) => Some(m.map_pool_for_state(s)),
        _ => None,
    };
    let pool_map = ext_pool_map.or(owned_pool_map.as_ref());

    let cands = if cfg.intra_turn_expand {
        expand_intra_turn_candidates(
            s,
            &acts,
            cfg,
            &w,
            model,
            pool_map,
            ext_scratch.as_deref_mut(),
        )
    } else {
        let mut cands = Vec::new();
        for &a in &acts {
            if let Some(only) = cfg.only {
                if a != only {
                    continue;
                }
            }
            let vs = if cfg.expand {
                variants(s, a)
            } else {
                vec![Vec::new()]
            };
            for fk in vs {
                let fc: Vec<ForcedChoice> = fk.iter().map(option_key_to_forced).collect();
                cands.push(Candidate {
                    action: a,
                    forced_keys: fk,
                    forced_choices: fc,
                    follow_ups: Vec::new(),
                    ended_at_chance: false,
                });
            }
        }
        cands
    };

    if cands.len() <= 1 {
        // POLICY[BATTLE-14] Use the first action when the restricted race is empty.
        let a = cands.first().map(|c| c.action).unwrap_or(acts[0]);
        let mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        return SearchResult {
            objective: cfg.objective,
            best_action: a,
            total_rollouts: 0,
            actions: acts
                .into_iter()
                .map(|act| ActionStats {
                    action: act,
                    mean,
                    rollouts: 0,
                    p_reach: report_target.map(|_| 0.0),
                    objective_value: if cfg.objective.quantile().is_some() {
                        f64::NEG_INFINITY
                    } else if matches!(cfg.objective, Objective::Target(_)) {
                        0.0
                    } else if matches!(cfg.objective, Objective::Lesson) {
                        lesson_outcome(s)
                    } else {
                        mean
                    },
                    best_choices: Vec::new(),
                    samples: Vec::new(),
                    traces: Vec::new(),
                })
                .collect(),
            variants: Vec::new(),
        };
    }

    let policy = match (model, pool_map) {
        (Some(m), Some(map)) => RolloutPolicy::Distilled {
            model: m,
            map,
            eps: cfg.eps,
            horizon: cfg.horizon,
        },
        _ => RolloutPolicy::Heuristic {
            weights: w,
            eps: cfg.eps,
            depth: cfg.depth.max(1),
        },
    };

    let z_eff = if cfg.objective.quantile().is_some() {
        1e9
    } else {
        cfg.z
    };
    let solver_target = match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    };
    let lesson_mode = cfg.objective == Objective::Lesson || (s.is_lesson && solver_target.is_none());

    let (eff_max_rollouts, eff_elim0) =
        adaptive.resolve(cfg.max_rollouts, cfg.elim0, acts.len(), s.turns_left());

    let workers = crate::clamp_workers(cfg.workers);
    let deadline = Instant::now() + Duration::from_secs_f64(cfg.budget_s.max(0.0));

    let parts: Vec<WorkerPart> = if workers == 1 {
        let ws_ref = work_state.get_or_insert_with(|| s.clone());
        vec![race_worker(
            s,
            &acts,
            &cands,
            policy,
            cfg.intra_turn_expand,
            deadline,
            eff_max_rollouts,
            solver_target,
            lesson_mode,
            z_eff,
            cfg.zf,
            cfg.min_rounds,
            eff_elim0,
            cfg.collect_traces,
            cfg.seed,
            ext_scratch,
            Some(ws_ref),
        )]
    } else {
        let mut master = Rng::seed_from_u64(cfg.seed);
        let worker_seeds: Vec<u64> = (0..workers).map(|_| master.next_u64()).collect();
        let per_worker_cap = eff_max_rollouts.map(|cap| cap.div_ceil(workers));
        std::thread::scope(|scope| {
            let mut handles = Vec::with_capacity(workers);
            for wseed in worker_seeds {
                let acts_ref = &acts;
                let cands_ref = &cands;
                handles.push(scope.spawn(move || {
                    race_worker(
                        s,
                        acts_ref,
                        cands_ref,
                        policy,
                        cfg.intra_turn_expand,
                        deadline,
                        per_worker_cap,
                        solver_target,
                        lesson_mode,
                        z_eff,
                        cfg.zf,
                        cfg.min_rounds,
                        eff_elim0,
                        cfg.collect_traces,
                        wseed,
                        None,
                        None,
                    )
                }));
            }
            handles.into_iter().map(|h| h.join().unwrap()).collect()
        })
    };

    // Merge worker parts (matching `search._merge` + `_score` + `_pick_variants`)
    let total_rollouts: usize = parts.iter().map(|p| p.total_rollouts).sum();
    let nc = cands.len();
    let has_variants = cands.iter().any(|c| !c.forced_keys.is_empty());

    // Pool per-candidate stats
    let mut variant_rows = Vec::with_capacity(nc);
    let mut cand_util_means = Vec::with_capacity(nc);
    let mut cand_hits = Vec::with_capacity(nc);
    let mut cand_traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    for ci in 0..nc {
        let mut sum_mn = 0.0;
        let mut sum_un = 0.0;
        let mut sum_n = 0usize;
        let mut sum_h = 0usize;
        let mut all_samples = Vec::new();
        let mut all_traces = Vec::new();
        let first_m = parts[0].per_cand[ci].0;
        let first_um = parts[0].per_cand[ci].3;
        for part in &parts {
            let (m, n, hits, um, ref sm, ref tr) = part.per_cand[ci];
            sum_mn += m * n as f64;
            sum_un += um * n as f64;
            sum_n += n;
            sum_h += hits;
            all_samples.extend_from_slice(sm);
            all_traces.extend(tr.iter().cloned());
        }
        let mean = if sum_n > 0 {
            sum_mn / sum_n as f64
        } else {
            first_m
        };
        let util_mean = if sum_n > 0 {
            sum_un / sum_n as f64
        } else {
            first_um
        };
        let obj_val = if lesson_mode {
            if sum_n > 0 { util_mean } else { f64::NEG_INFINITY }
        } else if cfg.intra_turn_expand && solver_target.is_some() {
            if sum_n > 0 {
                sum_h as f64 / sum_n as f64
            } else {
                0.0
            }
        } else {
            variant_objective_value(mean, sum_n, &all_samples, cfg.objective)
        };
        cand_util_means.push(util_mean);
        cand_hits.push(sum_h);
        cand_traces[ci] = all_traces;
        variant_rows.push(VariantStats {
            action: cands[ci].action,
            forced: cands[ci].forced_keys.clone(),
            mean,
            rollouts: sum_n,
            objective_value: obj_val,
            samples: all_samples,
        });
    }

    // Pool per-action stats
    let mut action_stats = Vec::with_capacity(acts.len());
    if cfg.intra_turn_expand {
        let min_mean = variant_rows
            .iter()
            .map(|v| v.mean)
            .fold(f64::INFINITY, f64::min);
        let min_util = cand_util_means.iter().copied().fold(f64::INFINITY, f64::min);
        for &a in &acts {
            let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
            if mine.is_empty() {
                action_stats.push(ActionStats {
                    action: a,
                    mean: min_mean - 1e-6,
                    rollouts: 0,
                    p_reach: report_target.map(|_| 0.0),
                    objective_value: match cfg.objective {
                        Objective::Mean => {
                            if lesson_mode {
                                min_util - 1e-6
                            } else {
                                min_mean - 1e-6
                            }
                        }
                        Objective::Lesson => min_util - 1e-6,
                        Objective::Target(_) => 0.0,
                        Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                    },
                    best_choices: Vec::new(),
                    samples: Vec::new(),
                    traces: Vec::new(),
                });
                continue;
            }
            let top_ci = *mine
                .iter()
                .max_by(|&&i, &&j| {
                    variant_rows[i]
                        .objective_value
                        .total_cmp(&variant_rows[j].objective_value)
                        .then_with(|| cand_util_means[i].total_cmp(&cand_util_means[j]))
                        .then_with(|| variant_rows[i].mean.total_cmp(&variant_rows[j].mean))
                        .then_with(|| variant_rows[i].rollouts.cmp(&variant_rows[j].rollouts))
                })
                .unwrap();
            let vrow = &variant_rows[top_ci];
            let p_reach = report_target.map(|t| {
                if solver_target.is_some() && vrow.rollouts > 0 {
                    cand_hits[top_ci] as f64 / vrow.rollouts as f64
                } else if !vrow.samples.is_empty() {
                    vrow.samples.iter().filter(|&&x| x >= t).count() as f64
                        / vrow.samples.len() as f64
                } else {
                    0.0
                }
            });
            action_stats.push(ActionStats {
                action: a,
                mean: vrow.mean,
                rollouts: vrow.rollouts,
                p_reach,
                objective_value: vrow.objective_value,
                best_choices: vrow.forced.clone(),
                samples: vrow.samples.clone(),
                traces: cand_traces[top_ci].clone(),
            });
        }
    } else {
        for (ai, &a) in acts.iter().enumerate() {
            let mut sum_mn = 0.0;
            let mut sum_un = 0.0;
            let mut sum_n = 0usize;
            let mut sum_hits = 0usize;
            let mut all_samples = Vec::new();
            let mut all_traces = Vec::new();
            let first_m = parts[0].per_action[ai].0;
            let first_um = parts[0].per_action[ai].3;
            for part in &parts {
                let (m, n, hits, um, top_opt) = part.per_action[ai];
                sum_mn += m * n as f64;
                sum_un += um * n as f64;
                sum_n += n;
                sum_hits += hits;
                if let Some(ci) = top_opt {
                    all_samples.extend_from_slice(&part.per_cand[ci].4);
                    all_traces.extend(part.per_cand[ci].5.iter().cloned());
                }
            }
            let mut mean = if sum_n > 0 {
                sum_mn / sum_n as f64
            } else {
                first_m
            };
            let mut util_mean = if sum_n > 0 {
                sum_un / sum_n as f64
            } else {
                first_um
            };
            let mut rollouts = sum_n;
            let mut p_reach = report_target.map(|t| {
                if solver_target.is_some() && rollouts > 0 {
                    sum_hits as f64 / rollouts as f64
                } else if !all_samples.is_empty() {
                    all_samples.iter().filter(|&&x| x >= t).count() as f64 / all_samples.len() as f64
                } else {
                    0.0
                }
            });
            let mut best_choices = Vec::new();

            // _pick_variants: if this action has forced choice variants, select best variant by objective
            if has_variants {
                let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
                if mine.iter().any(|&ci| !cands[ci].forced_keys.is_empty()) {
                    let top_ci = *mine
                        .iter()
                        .max_by(|&&i, &&j| {
                            variant_rows[i]
                                .objective_value
                                .total_cmp(&variant_rows[j].objective_value)
                                .then_with(|| variant_rows[i].rollouts.cmp(&variant_rows[j].rollouts))
                        })
                        .unwrap();
                    let vrow = &variant_rows[top_ci];
                    best_choices = vrow.forced.clone();
                    mean = vrow.mean;
                    if lesson_mode {
                        util_mean = vrow.objective_value;
                    }
                    rollouts = vrow.rollouts;
                    all_samples = vrow.samples.clone();
                    all_traces = cand_traces[top_ci].clone();
                    p_reach = report_target.map(|t| {
                        if !all_samples.is_empty() {
                            all_samples.iter().filter(|&&x| x >= t).count() as f64
                                / all_samples.len() as f64
                        } else {
                            0.0
                        }
                    });
                }
            }

            let objective_value = match cfg.objective {
                Objective::Mean => if lesson_mode { util_mean } else { mean },
                Objective::Lesson => util_mean,
                Objective::Target(_) => p_reach.unwrap_or(0.0),
                Objective::Upside => {
                    if all_samples.is_empty() {
                        f64::NEG_INFINITY
                    } else {
                        let mut xs = all_samples.clone();
                        xs.sort_by(|x, y| x.total_cmp(y));
                        quantile_sorted(&xs, 0.9)
                    }
                }
                Objective::Safe => {
                    if all_samples.is_empty() {
                        f64::NEG_INFINITY
                    } else {
                        let mut xs = all_samples.clone();
                        xs.sort_by(|x, y| x.total_cmp(y));
                        quantile_sorted(&xs, 0.1)
                    }
                }
            };

            action_stats.push(ActionStats {
                action: a,
                mean,
                rollouts,
                p_reach,
                objective_value,
                best_choices,
                samples: all_samples,
                traces: all_traces,
            });
        }
    }

    let best_action = action_stats
        .iter()
        .max_by(|a, b| {
            a.objective_value
                .total_cmp(&b.objective_value)
                .then_with(|| a.mean.total_cmp(&b.mean))
                .then_with(|| a.rollouts.cmp(&b.rollouts))
        })
        .map(|a| a.action)
        .unwrap_or(acts[0]);

    let final_variants = if !has_variants {
        Vec::new()
    } else if cfg.intra_turn_expand {
        // Deduplicate by root `(action, forced)` keeping the strongest intra-turn continuation.
        let mut best_by_key: Vec<VariantStats> = Vec::new();
        for vr in variant_rows {
            if let Some(existing) = best_by_key
                .iter_mut()
                .find(|e| e.action == vr.action && e.forced == vr.forced)
            {
                let better = vr
                    .objective_value
                    .total_cmp(&existing.objective_value)
                    .then_with(|| vr.mean.total_cmp(&existing.mean))
                    .then_with(|| vr.rollouts.cmp(&existing.rollouts))
                    .is_gt();
                if better {
                    *existing = vr;
                }
            } else {
                best_by_key.push(vr);
            }
        }
        best_by_key
    } else {
        variant_rows
    };

    SearchResult {
        objective: cfg.objective,
        best_action,
        total_rollouts,
        actions: action_stats,
        variants: final_variants,
    }
}

fn variant_objective_value(mean: f64, rollouts: usize, samples: &[f64], obj: Objective) -> f64 {
    if let Some(q) = obj.quantile() {
        if samples.is_empty() {
            return f64::NEG_INFINITY;
        }
        let mut xs = samples.to_vec();
        xs.sort_by(|a, b| a.total_cmp(b));
        return quantile_sorted(&xs, q);
    }
    if let Objective::Target(t) = obj {
        if samples.is_empty() {
            return f64::NEG_INFINITY;
        }
        return samples.iter().filter(|&&x| x >= t).count() as f64 / samples.len() as f64;
    }
    if rollouts > 0 {
        mean
    } else {
        f64::NEG_INFINITY
    }
}

/// Evaluate with outcome spread (`search.evaluate_spread`), including forced single-action states.
pub fn evaluate_spread(
    s: &State,
    cfg: &SearchConfig,
    model: Option<&DistillModel>,
) -> SpreadResult {
    let acts = legal_actions(s);
    if acts.len() == 1 {
        let a = acts[0];
        let w = cfg
            .weights
            .map(|b| weights_for_with_base(s, b))
            .unwrap_or_else(|| weights_for(s));
        let pool_map = model.map(|m| m.map_pool_for_state(s));
        let policy = match (model, pool_map.as_ref()) {
            (Some(m), Some(map)) => RolloutPolicy::Distilled {
                model: m,
                map,
                eps: cfg.eps,
                horizon: cfg.horizon,
            },
            _ => RolloutPolicy::Heuristic {
                weights: w,
                eps: cfg.eps,
                depth: cfg.depth.max(1),
            },
        };
        let mut scratch = model.map(DistillScratch::new);
        let cap = cfg.max_rollouts.unwrap_or(200);
        let deadline = Instant::now() + Duration::from_secs_f64(cfg.budget_s.min(0.3).max(0.0));
        let mut rng = Rng::seed_from_u64(cfg.seed);
        let mut vals = Vec::with_capacity(cap.min(256));
        let mut trs = Vec::new();
        while vals.len() < cap
            && (cfg.max_rollouts.is_some() || vals.is_empty() || Instant::now() < deadline)
        {
            let mut r = Rng::seed_from_u64(rng.next_u64());
            let mut c = s.clone();
            shuffle_pile(&mut c, &mut r);
            apply(&mut c, a, &mut r);
            let mut tr = Vec::new();
            let v = playout_with_policy(
                &mut c,
                &mut r,
                policy,
                scratch.as_mut(),
                if cfg.collect_traces { Some(&mut tr) } else { None },
            );
            vals.push(v);
            if cfg.collect_traces && !tr.is_empty() {
                trs.push(tr);
            }
        }
        let mean = vals.iter().sum::<f64>() / vals.len().max(1) as f64;
        let row = compute_spread_row(s, a, mean, vals.len(), &vals);
        let mut traces = HashMap::new();
        traces.insert(a, trs);
        return SpreadResult {
            rows: vec![row],
            traces,
            best_action: a,
            total_rollouts: vals.len(),
        };
    }

    let res = evaluate(s, cfg, model);
    let mut rows = Vec::with_capacity(res.actions.len());
    let mut traces = HashMap::with_capacity(res.actions.len());
    for st in &res.actions {
        rows.push(compute_spread_row(s, st.action, st.mean, st.rollouts, &st.samples));
        traces.insert(st.action, st.traces.clone());
    }
    SpreadResult {
        rows,
        traces,
        best_action: res.best_action,
        total_rollouts: res.total_rollouts,
    }
}

/// Race every choice-point answer for `action` against each other (`search.evaluate_choices`).
pub fn evaluate_choices(
    s: &State,
    action: Action,
    cfg: &SearchConfig,
    model: Option<&DistillModel>,
) -> Vec<ChoiceRow> {
    let vs = variants(s, action);
    if vs.len() < 2 {
        return Vec::new();
    }
    let mut sub = cfg.clone();
    sub.budget_s = cfg.budget_s * vs.len() as f64;
    sub.max_rollouts = cfg.max_rollouts.map(|n| n * vs.len());
    sub.only = Some(action);
    sub.expand = true;
    let res = evaluate(s, &sub, model);
    let mut rows: Vec<ChoiceRow> = res
        .variants
        .into_iter()
        .filter(|v| v.action == action)
        .map(|v| ChoiceRow {
            forced: v.forced,
            mean: v.mean,
            rollouts: v.rollouts,
            objective_value: v.objective_value,
        })
        .collect();
    rows.sort_by(|a, b| {
        b.objective_value
            .total_cmp(&a.objective_value)
            .then_with(|| b.rollouts.cmp(&a.rollouts))
    });
    rows
}

/// Pick the best action (`search.choose`).
pub fn choose_action(s: &State, cfg: &SearchConfig, model: Option<&DistillModel>) -> Action {
    evaluate(s, cfg, model).best_action
}

// ───────────────────────────── multi-turn beam search ─────────────────────────────

const BEAM_STREAM_LEN: usize = 64;
// POLICY[BATTLE-11] Only consider the first few interior answers.
const BEAM_MAX_INTERIOR_VARIANTS: usize = 8;

/// Multi-world coordination mode for [`beam_evaluate`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
pub enum BeamMode {
    /// Automatic selection:
    /// - Fully deterministic states (all draws known & pinned): single-world beam (`W = 1`).
    /// - Known opening without `reshuffle_u` (`s.known >= 3` and `s.reshuffle_u.is_none()`):
    ///   shared-tree coupled beam over the deterministic prefix (avoids clairvoyance overfitting).
    /// - States with `reshuffle_u` or unknown draws: per-world determinized beam (PIMC) over
    ///   LHS-sampled coupled worlds (expands across reshuffles and optimizes discard-entry order).
    #[default]
    Auto,
    /// Per-world determinized beam search across `W` LHS-coupled worlds.
    Pimc,
    /// Shared deterministic tree beam search evaluating every node across `W` coupled worlds.
    Shared,
}

impl BeamMode {
    pub fn as_str(self) -> &'static str {
        match self {
            BeamMode::Auto => "auto",
            BeamMode::Pimc => "pimc",
            BeamMode::Shared => "shared",
        }
    }

    pub fn from_name(name: &str) -> Result<Self, String> {
        match name {
            "" | "auto" => Ok(BeamMode::Auto),
            "pimc" | "world" | "worlds" => Ok(BeamMode::Pimc),
            "shared" | "coupled" => Ok(BeamMode::Shared),
            other => Err(format!(
                "unknown beam mode `{other}` (expected auto, pimc, or shared)"
            )),
        }
    }
}

/// Configuration for known-deal / multi-turn beam search (`beam_evaluate`).
#[derive(Debug, Clone)]
pub struct BeamConfig {
    pub budget_s: f64,
    pub max_rollouts: Option<usize>,
    pub objective: Objective,
    /// Optional target threshold to report `p_reach` even when `objective != Target`.
    pub target: Option<f64>,
    /// Total beam width `B` retained at each decision ply (default: 32).
    pub width: usize,
    /// Maximum expansion depth in decision plies (`0` = unlimited up to battle end / budget; default: 6).
    pub depth: usize,
    /// Number of coupled worlds `W` to sample (`0` = auto waves filling budget; default: 8).
    /// Automatically collapses to `1` when the state is provably deterministic.
    pub worlds: usize,
    /// Choice-point expansion at root and interior beam nodes (default: true).
    pub expand: bool,
    /// Restrict search to one root action (for `evaluate_choices`).
    pub only: Option<Action>,
    /// Worker thread count (default: 1).
    pub workers: usize,
    /// RNG seed for reproducibility.
    pub seed: u64,
    /// Optional plan weights override.
    pub weights: Option<PlanWeights>,
    /// Collect per-turn score traces for `projection()`.
    pub collect_traces: bool,
    /// Rollout lookahead depth (1 = tuned greedy, 2 = 2-ply lookahead; default: 1).
    pub rollout_depth: usize,
    /// Multi-world coordination mode (`Auto`, `Pimc`, `Shared`).
    pub mode: BeamMode,
}

// POLICY[BATTLE-11] Default depth, width and world budget.
impl Default for BeamConfig {
    fn default() -> Self {
        Self {
            budget_s: 1.0,
            max_rollouts: None,
            objective: Objective::Mean,
            target: None,
            width: 48,
            depth: 10,
            worlds: 8,
            expand: true,
            only: None,
            workers: 1,
            seed: 0,
            weights: None,
            collect_traces: true,
            rollout_depth: 1,
            mode: BeamMode::Auto,
        }
    }
}

#[derive(Clone)]
struct WorldSpec {
    deck_seed: u64,
    u_stream: Arc<[(f64, f64)]>,
    rollout_seed: u64,
}

#[derive(Clone, Copy)]
struct CountingRng {
    inner: Rng,
    calls: usize,
}

impl CountingRng {
    fn new(seed: u64) -> Self {
        Self {
            inner: Rng::seed_from_u64(seed),
            calls: 0,
        }
    }
}

impl ExamRng for CountingRng {
    #[inline]
    fn next_u64(&mut self) -> u64 {
        self.calls += 1;
        self.inner.next_u64()
    }
}

#[inline]
fn is_reshuffle_step_pinned(lo: f64, hi: f64, m: usize) -> bool {
    if !(0.0 <= lo && lo < hi && hi <= 1.0) || m < 2 {
        return false;
    }
    let eps = 1e-12_f64.min((hi - lo) * 1e-6);
    let j_lo = (((lo + eps) * m as f64) as usize).min(m - 1);
    let j_hi = (((hi - eps) * m as f64) as usize).min(m - 1);
    j_lo == j_hi
}

fn is_reshuffle_block_pinned(stream: Option<&[(f64, f64)]>, pos: usize, n: usize) -> bool {
    if n < 2 {
        return true;
    }
    let Some(u) = stream else {
        return false;
    };
    let steps = n - 1;
    if pos + steps > u.len() {
        return false;
    }
    for step in 0..steps {
        let (lo, hi) = u[pos + step];
        if !is_reshuffle_step_pinned(lo, hi, n - step) {
            return false;
        }
    }
    true
}

/// True when `s.reshuffle_u` still has unused backward-FY intervals ahead of `s.reshuffle_pos`.
#[inline]
fn has_active_reshuffle_u(s: &State) -> bool {
    s.reshuffle_u
        .as_deref()
        .is_some_and(|u| s.reshuffle_pos < u.len())
}
/// True when `s` has no unknown draw-pile cards and either cannot reshuffle before `done`
/// or every remaining `reshuffle_u` interval is point-pinned (`hi - lo <= 1e-9`).
fn is_state_fully_deterministic(s: &State) -> bool {
    if s.known < s.deck.len() {
        return false;
    }
    let rem_turns = s.max_turns.saturating_sub(s.turn) + if s.turn_over { 0 } else { 1 };
    let max_draws = rem_turns * (3 + s.extra_draw.max(0) as usize) + 6;
    if s.deck.len() >= max_draws || (s.discard.is_empty() && s.hand.is_empty()) {
        return true;
    }
    if let Some(ref stream) = s.reshuffle_u {
        if s.reshuffle_pos < stream.len() {
            let rem_after = max_draws.saturating_sub(s.deck.len());
            if stream.len() - s.reshuffle_pos >= rem_after {
                return stream[s.reshuffle_pos..]
                    .iter()
                    .all(|&(lo, hi)| 0.0 <= lo && lo < hi && hi <= 1.0 && (hi - lo) <= 1e-9);
            }
        }
    }
    false
}

#[inline]
fn point_interval(u: f64, lo: f64, hi: f64) -> (f64, f64) {
    let span = (hi - lo).max(0.0);
    let delta = 1e-12_f64.min(span * 0.25);
    let center = u.clamp(lo + delta, hi - delta);
    let a = (center - delta).max(lo);
    let b = (center + delta).min(hi);
    if a < b { (a, b) } else { (lo, hi) }
}

/// Sample `n_worlds` coupled world realizations using Latin Hypercube Sampling (LHS)
/// over `s.reshuffle_u` intervals (and uniform `[0, 1)` beyond `reshuffle_u.len()`).
fn sample_world_specs(s: &State, n_worlds: usize, rng: &mut Rng) -> Vec<WorldSpec> {
    let nw = n_worlds.max(1);
    let orig = s.reshuffle_u.as_deref().unwrap_or(&[]);
    let stream_len = orig.len().max(s.reshuffle_pos + BEAM_STREAM_LEN);

    let mut streams: Vec<Vec<(f64, f64)>> = (0..nw)
        .map(|_| Vec::with_capacity(stream_len))
        .collect();

    if nw == 1 {
        for k in 0..stream_len {
            let iv = if k < orig.len() {
                let (lo, hi) = orig[k];
                if 0.0 <= lo && lo < hi && hi <= 1.0 {
                    point_interval(0.5 * (lo + hi), lo, hi)
                } else {
                    point_interval(rng.next_f64(), 0.0, 1.0)
                }
            } else {
                point_interval(rng.next_f64(), 0.0, 1.0)
            };
            streams[0].push(iv);
        }
    } else {
        let mut strata: Vec<usize> = (0..nw).collect();
        let inv_w = 1.0 / nw as f64;
        for k in 0..stream_len {
            rng.shuffle(&mut strata);
            let (lo, hi) = if k < orig.len() {
                let (a, b) = orig[k];
                if 0.0 <= a && a < b && b <= 1.0 {
                    (a, b)
                } else {
                    (0.0, 1.0)
                }
            } else {
                (0.0, 1.0)
            };
            let span = hi - lo;
            for (w, &st) in strata.iter().enumerate() {
                let t = (st as f64 + rng.next_f64()) * inv_w;
                let u = lo + span * t;
                streams[w].push(point_interval(u, lo, hi));
            }
        }
    }

    streams
        .into_iter()
        .map(|st| WorldSpec {
            deck_seed: rng.next_u64(),
            u_stream: Arc::from(st.into_boxed_slice()),
            rollout_seed: rng.next_u64(),
        })
        .collect()
}

#[inline]
fn hash_mix(h: &mut u64, v: u64) {
    *h ^= v;
    *h = h.wrapping_mul(0x100000001b3);
}

#[inline]
fn hash_mix2(h1: &mut u64, h2: &mut u64, v: u64) {
    hash_mix(h1, v);
    *h2 = splitmix64(*h2 ^ v.wrapping_mul(0x9e3779b97f4a7c15));
}

/// Fast 128-bit transposition key scoped to `(root_cand, state)`.
/// Preserves exact `discard` and `hand` order when `preserve_discard_order` is true
/// (because discard-entry order directly controls backward Fisher-Yates post-reshuffle draws).
fn beam_state_key(s: &State, root_cand: usize, preserve_discard_order: bool) -> (u64, u64) {
    let mut h1 = 0xcbf29ce484222325u64;
    let mut h2 = 0x9e3779b97f4a7c15u64;
    hash_mix2(&mut h1, &mut h2, root_cand as u64);
    hash_mix2(&mut h1, &mut h2, s.turn as u64);
    hash_mix2(&mut h1, &mut h2, (s.turn_over as u64) | ((s.done as u64) << 1));
    hash_mix2(&mut h1, &mut h2, s.plays_left as u64);
    hash_mix2(&mut h1, &mut h2, s.score as u64);
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.stamina as u32 as u64) << 32) | (s.genki as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.impression as u32 as u64) << 32) | (s.focus as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.motivation as u32 as u64) << 32) | (s.good as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.perfect as u32 as u64) << 32) | (s.fullpower as u32 as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.fullpower_total as u32 as u64) << 32) | (s.enthusiasm as u32 as u64),
    );
    let st_code = s.stance.map(|x| x as u64 + 1).unwrap_or(0);
    hash_mix2(
        &mut h1,
        &mut h2,
        st_code
            | ((s.stance_level as u64) << 4)
            | ((s.meta as u64) << 8)
            | ((s.meta_half as u64) << 12)
            | ((s.cost_cut as u32 as u64) << 16),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.debuff_immune as u32 as u64) << 32) | (s.reshuffle_pos as u64),
    );
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.cards_used as u32 as u64) << 32) | (s.turn_uses as u32 as u64),
    );
    for &t in &s.tbuff {
        hash_mix(&mut h1, t as u64);
    }
    hash_mix2(&mut h1, &mut h2, s.pct.len() as u64);
    for p in &s.pct {
        hash_mix(&mut h1, p.value.to_bits());
        hash_mix(&mut h2, p.turns.unwrap_or(-1) as u64);
    }
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.triggers.len() as u64) << 32)
            | ((s.delayed.len() as u64) << 16)
            | (s.repeat.len() as u64),
    );
    if let Some((a, b)) = s.next_cost {
        hash_mix2(&mut h1, &mut h2, ((a as u32 as u64) << 32) | (b as u32 as u64));
        for &byte in s.next_cost_filter.as_bytes() {
            hash_mix(&mut h1, byte as u64);
        }
    }

    // Hand
    hash_mix2(&mut h1, &mut h2, s.hand.len() as u64);
    if preserve_discard_order {
        for &inst in &s.hand {
            hash_mix2(&mut h1, &mut h2, inst as u64);
        }
    } else {
        let mut hsum = 0u64;
        let mut hxor = 0u64;
        for &inst in &s.hand {
            let x = splitmix64(inst as u64);
            hsum = hsum.wrapping_add(x);
            hxor ^= x;
        }
        hash_mix2(&mut h1, &mut h2, hsum);
        hash_mix2(&mut h1, &mut h2, hxor);
    }

    // Deck (exact order matters because known/determinized draws pop from the end)
    hash_mix2(&mut h1, &mut h2, s.deck.len() as u64);
    for &inst in &s.deck {
        hash_mix(&mut h1, inst as u64);
    }

    // Discard
    hash_mix2(&mut h1, &mut h2, s.discard.len() as u64);
    if preserve_discard_order {
        for &inst in &s.discard {
            hash_mix2(&mut h1, &mut h2, inst as u64);
        }
    } else {
        let mut dsum = 0u64;
        let mut dxor = 0u64;
        for &inst in &s.discard {
            let x = splitmix64(inst as u64);
            dsum = dsum.wrapping_add(x);
            dxor ^= x;
        }
        hash_mix2(&mut h1, &mut h2, dsum);
        hash_mix2(&mut h1, &mut h2, dxor);
    }

    // Removed & held
    hash_mix2(
        &mut h1,
        &mut h2,
        ((s.removed.len() as u64) << 16) | (s.held.len() as u64),
    );
    let mut rxor = 0u64;
    for &inst in &s.removed {
        rxor ^= splitmix64(inst as u64);
    }
    hash_mix(&mut h1, rxor);
    for &inst in &s.held {
        hash_mix2(&mut h1, &mut h2, inst as u64);
    }

    // Card mods (only non-default entries)
    for (idx, m) in s.mods.iter().enumerate() {
        if m.param != 0 || m.times != 0 || m.cost != 0 || m.genki != 0 {
            let packed = ((idx as u64) << 48)
                ^ ((m.param as u16 as u64) << 32)
                ^ ((m.times as u16 as u64) << 16)
                ^ (m.cost as u16 as u64)
                ^ splitmix64(m.genki as u64);
            hash_mix2(&mut h1, &mut h2, packed);
        }
    }
    let mut dmask = 0u64;
    for (i, d) in s.drinks.iter().enumerate() {
        if d.is_some() {
            dmask |= 1u64 << i;
        }
    }
    hash_mix2(&mut h1, &mut h2, dmask);
    (h1, h2)
}

/// Advance `s` past any `turn_over` (`end_turn`, recording turn-end score to `trace_prefix`)
/// and any forced single-action steps that have no multi-option choice points.
fn advance_to_decision<R: ExamRng + Copy>(
    s: &mut State,
    rng: &mut R,
    trace_prefix: &mut Vec<i64>,
    collect_traces: bool,
    expand_choices: bool,
) {
    let mut guard = 0usize;
    while !s.done && guard < 64 {
        guard += 1;
        if s.turn_over {
            end_turn(s, rng);
            if collect_traces {
                trace_prefix.push(s.score);
            }
            continue;
        }
        let acts = legal_actions(s);
        if acts.len() == 1 {
            let mut probe = s.clone();
            probe.chosen.clear();
            let mut probe_rng = *rng;
            apply(&mut probe, acts[0], &mut probe_rng);
            if expand_choices && probe.chosen.iter().any(|ch| ch.options.len() > 1) {
                break;
            }
            probe.chosen.clear();
            *s = probe;
            *rng = probe_rng;
            continue;
        }
        break;
    }
}

/// Stratified beam pruning: guarantees every active root candidate a fair floor of beam slots
/// (preventing root starvation), while allocating remaining slots to the globally highest-ranked nodes.
fn stratified_prune<T>(
    nodes: Vec<T>,
    nc: usize,
    width: usize,
    root_of: impl Fn(&T) -> usize,
    rank_of: impl Fn(&T) -> f64,
) -> Vec<T> {
    if nodes.len() <= width {
        return nodes;
    }
    if width == 0 || nc == 0 {
        return Vec::new();
    }
    let mut by_root: Vec<Vec<T>> = (0..nc).map(|_| Vec::new()).collect();
    for node in nodes {
        let rc = root_of(&node);
        if rc < nc {
            by_root[rc].push(node);
        }
    }
    for group in &mut by_root {
        group.sort_by(|a, b| rank_of(b).total_cmp(&rank_of(a)));
    }
    let active_roots = by_root.iter().filter(|g| !g.is_empty()).count().max(1);
    // POLICY[BATTLE-11] Reserve bounded beam capacity per root before global pruning.
    let floor_k = if width >= active_roots {
        (width / (2 * active_roots))
            .clamp(1, 6)
            .min(width / active_roots)
    } else {
        0
    };

    let mut kept = Vec::with_capacity(width);
    let mut overflow = Vec::new();

    if floor_k > 0 {
        for group in by_root {
            for (idx, node) in group.into_iter().enumerate() {
                if idx < floor_k {
                    kept.push(node);
                } else {
                    overflow.push(node);
                }
            }
        }
        overflow.sort_by(|a, b| rank_of(b).total_cmp(&rank_of(a)));
        let rem = width.saturating_sub(kept.len());
        kept.extend(overflow.into_iter().take(rem));
    } else {
        // Fewer beam slots than active root candidates: keep the top-ranked node per root, then cut to width.
        let mut tops: Vec<T> = by_root
            .into_iter()
            .filter_map(|mut g| (!g.is_empty()).then(|| g.remove(0)))
            .collect();
        tops.sort_by(|a, b| rank_of(b).total_cmp(&rank_of(a)));
        tops.truncate(width);
        kept = tops;
    }
    kept
}

#[derive(Clone)]
struct PimcNode {
    root_cand: usize,
    state: State,
    rng: Rng,
    trace_prefix: Vec<i64>,
    score: f64,
    full_trace: Vec<i64>,
}

struct WorldBeamOut {
    best_scores: Vec<f64>,
    best_traces: Vec<Vec<i64>>,
    rollouts: usize,
}

fn score_pimc_child(
    node: &mut PimcNode,
    policy: RolloutPolicy<'_>,
    lesson_mode: bool,
    collect_traces: bool,
    scratch: Option<&mut DistillScratch>,
) -> usize {
    if node.state.done {
        node.score = if lesson_mode {
            lesson_outcome(&node.state)
        } else {
            terminal_utility(&node.state)
        };
        if collect_traces {
            node.full_trace = node.trace_prefix.clone();
        }
        return 0;
    }
    let mut sim_s = node.state.clone();
    let mut sim_rng = node.rng;
    let mut tr = if collect_traces {
        Vec::with_capacity(sim_s.turns_left())
    } else {
        Vec::new()
    };
    let v = playout_with_policy(
        &mut sim_s,
        &mut sim_rng,
        policy,
        scratch,
        if collect_traces { Some(&mut tr) } else { None },
    );
    node.score = if lesson_mode {
        lesson_outcome(&sim_s)
    } else {
        v
    };
    if collect_traces {
        let mut full = Vec::with_capacity(node.trace_prefix.len() + tr.len());
        full.extend_from_slice(&node.trace_prefix);
        full.extend_from_slice(&tr);
        node.full_trace = full;
    }
    1
}

fn beam_single_world(
    base_state: &State,
    world: &WorldSpec,
    cands: &[Candidate],
    policy: RolloutPolicy<'_>,
    cfg: &BeamConfig,
    preserve_discard_order: bool,
    deadline: Option<Instant>,
    rollout_cap: Option<usize>,
    inner_workers: usize,
) -> WorldBeamOut {
    let inner_workers = crate::clamp_workers(inner_workers);
    let nc = cands.len();
    let lesson_mode = cfg.objective == Objective::Lesson
        || (base_state.is_lesson && !matches!(cfg.objective, Objective::Target(_)));
    let mut world_root = base_state.clone();
    {
        let mut drng = Rng::seed_from_u64(world.deck_seed);
        shuffle_pile(&mut world_root, &mut drng);
    }
    world_root.reshuffle_u = Some(Arc::clone(&world.u_stream));

    let mut best_scores = vec![f64::NEG_INFINITY; nc];
    let mut best_traces: Vec<Vec<i64>> = vec![Vec::new(); nc];
    let mut total_rollouts = 0usize;
    let mut scratch = match policy {
        RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. } => {
            Some(DistillScratch::new(model))
        }
        RolloutPolicy::Heuristic { .. } => None,
    };

    // Depth 0: evaluate every root candidate once (always completes so every candidate has >= 1 sample).
    let mut root_nodes: Vec<PimcNode> = Vec::with_capacity(nc);
    for (ci, cand) in cands.iter().enumerate() {
        let mut c = world_root.clone();
        let mut r = Rng::seed_from_u64(world.rollout_seed);
        if !cand.forced_choices.is_empty() {
            c.forced = cand.forced_choices.clone();
        }
        c.chosen.clear();
        apply(&mut c, cand.action, &mut r);
        c.forced.clear();
        c.chosen.clear();
        let mut tp = Vec::with_capacity(c.turns_left());
        advance_to_decision(&mut c, &mut r, &mut tp, cfg.collect_traces, cfg.expand);
        root_nodes.push(PimcNode {
            root_cand: ci,
            state: c,
            rng: r,
            trace_prefix: tp,
            score: f64::NEG_INFINITY,
            full_trace: Vec::new(),
        });
    }

    if inner_workers > 1 && root_nodes.len() >= 4 {
        let used = AtomicUsize::new(0);
        let chunk = root_nodes.len().div_ceil(inner_workers);
        std::thread::scope(|scope| {
            let mut handles = Vec::with_capacity(inner_workers);
            for slice in root_nodes.chunks_mut(chunk) {
                let used_ref = &used;
                handles.push(scope.spawn(move || {
                    let mut sc = match policy {
                        RolloutPolicy::Distilled { model, .. }
                        | RolloutPolicy::Leaf { model, .. } => Some(DistillScratch::new(model)),
                        RolloutPolicy::Heuristic { .. } => None,
                    };
                    let mut local = 0usize;
                    for n in slice {
                        local += score_pimc_child(
                            n,
                            policy,
                            lesson_mode,
                            cfg.collect_traces,
                            sc.as_mut(),
                        );
                    }
                    used_ref.fetch_add(local, Ordering::Relaxed);
                }));
            }
            for h in handles {
                h.join().unwrap();
            }
        });
        total_rollouts += used.load(Ordering::Relaxed);
    } else {
        for n in &mut root_nodes {
            total_rollouts += score_pimc_child(
                n,
                policy,
                lesson_mode,
                cfg.collect_traces,
                scratch.as_mut(),
            );
        }
    }

    let mut beam: Vec<PimcNode> = Vec::with_capacity(nc);
    for n in root_nodes {
        let ci = n.root_cand;
        if n.score > best_scores[ci] {
            best_scores[ci] = n.score;
            if cfg.collect_traces {
                best_traces[ci] = n.full_trace.clone();
            }
        }
        if !n.state.done {
            beam.push(n);
        }
    }
    beam = stratified_prune(beam, nc, cfg.width.max(1), |n| n.root_cand, |n| n.score);

    let max_depth = if cfg.depth == 0 { 64 } else { cfg.depth };
    let mut seen: HashSet<(u64, u64)> = HashSet::new();

    for _ply in 1..=max_depth {
        if beam.is_empty() {
            break;
        }
        if let Some(cap) = rollout_cap {
            if total_rollouts >= cap {
                break;
            }
        } else if let Some(dl) = deadline {
            if Instant::now() >= dl {
                break;
            }
        }

        seen.clear();
        let mut children: Vec<PimcNode> = Vec::with_capacity(beam.len() * 4);
        let mut aborted = false;

        'expand: for parent in &beam {
            if let Some(dl) = deadline {
                if Instant::now() >= dl {
                    aborted = true;
                    break 'expand;
                }
            }
            let acts = legal_actions(&parent.state);
            for a in acts {
                let mut c = parent.state.clone();
                let mut r = parent.rng;
                c.chosen.clear();
                apply(&mut c, a, &mut r);

                if cfg.expand && c.chosen.iter().any(|ch| ch.options.len() > 1) {
                    let vs = variants(&parent.state, a);
                    for fk in vs.into_iter().take(BEAM_MAX_INTERIOR_VARIANTS) {
                        let mut c2 = parent.state.clone();
                        let mut r2 = parent.rng;
                        c2.forced = fk.iter().map(option_key_to_forced).collect();
                        c2.chosen.clear();
                        apply(&mut c2, a, &mut r2);
                        c2.forced.clear();
                        c2.chosen.clear();
                        let mut tp2 = parent.trace_prefix.clone();
                        advance_to_decision(
                            &mut c2,
                            &mut r2,
                            &mut tp2,
                            cfg.collect_traces,
                            cfg.expand,
                        );
                        let key = beam_state_key(&c2, parent.root_cand, preserve_discard_order);
                        if seen.insert(key) {
                            children.push(PimcNode {
                                root_cand: parent.root_cand,
                                state: c2,
                                rng: r2,
                                trace_prefix: tp2,
                                score: f64::NEG_INFINITY,
                                full_trace: Vec::new(),
                            });
                        }
                    }
                } else {
                    c.chosen.clear();
                    let mut tp = parent.trace_prefix.clone();
                    advance_to_decision(&mut c, &mut r, &mut tp, cfg.collect_traces, cfg.expand);
                    let key = beam_state_key(&c, parent.root_cand, preserve_discard_order);
                    if seen.insert(key) {
                        children.push(PimcNode {
                            root_cand: parent.root_cand,
                            state: c,
                            rng: r,
                            trace_prefix: tp,
                            score: f64::NEG_INFINITY,
                            full_trace: Vec::new(),
                        });
                    }
                }
            }
        }

        if aborted || children.is_empty() {
            break;
        }

        // Check rollout cap before scoring a full ply (only commit completed plies so all root
        // candidates are evaluated to the exact same depth).
        if let Some(cap) = rollout_cap {
            let need = children.iter().filter(|c| !c.state.done).count();
            if total_rollouts + need > cap {
                break;
            }
        }

        if inner_workers > 1 && children.len() >= 8 {
            let stop = AtomicBool::new(false);
            let used = AtomicUsize::new(0);
            let chunk = children.len().div_ceil(inner_workers);
            std::thread::scope(|scope| {
                let mut handles = Vec::with_capacity(inner_workers);
                for slice in children.chunks_mut(chunk) {
                    let stop_ref = &stop;
                    let used_ref = &used;
                    handles.push(scope.spawn(move || {
                        let mut sc = match policy {
                            RolloutPolicy::Distilled { model, .. }
                            | RolloutPolicy::Leaf { model, .. } => Some(DistillScratch::new(model)),
                            RolloutPolicy::Heuristic { .. } => None,
                        };
                        let mut local = 0usize;
                        for child in slice {
                            if stop_ref.load(Ordering::Relaxed) {
                                break;
                            }
                            if let Some(dl) = deadline {
                                if Instant::now() >= dl {
                                    stop_ref.store(true, Ordering::Relaxed);
                                    break;
                                }
                            }
                            local += score_pimc_child(
                                child,
                                policy,
                                lesson_mode,
                                cfg.collect_traces,
                                sc.as_mut(),
                            );
                        }
                        used_ref.fetch_add(local, Ordering::Relaxed);
                    }));
                }
                for h in handles {
                    h.join().unwrap();
                }
            });
            total_rollouts += used.load(Ordering::Relaxed);
            if stop.load(Ordering::Relaxed) {
                break;
            }
        } else {
            for child in &mut children {
                if let Some(dl) = deadline {
                    if Instant::now() >= dl {
                        aborted = true;
                        break;
                    }
                }
                total_rollouts += score_pimc_child(
                    child,
                    policy,
                    lesson_mode,
                    cfg.collect_traces,
                    scratch.as_mut(),
                );
            }
            if aborted {
                break;
            }
        }

        // Ply completed cleanly: commit incumbents and build next beam.
        let mut expandable = Vec::with_capacity(children.len());
        for child in children {
            let ci = child.root_cand;
            if child.score > best_scores[ci] {
                best_scores[ci] = child.score;
                if cfg.collect_traces {
                    best_traces[ci] = child.full_trace.clone();
                }
            }
            if !child.state.done {
                expandable.push(child);
            }
        }
        beam = stratified_prune(expandable, nc, cfg.width.max(1), |n| n.root_cand, |n| n.score);
    }

    WorldBeamOut {
        best_scores,
        best_traces,
        rollouts: total_rollouts,
    }
}

// POLICY[BATTLE-10] Blend a small mean preference into beam target and quantile ranks.
fn objective_rank(scores: &[f64], obj: Objective) -> f64 {
    if scores.is_empty() {
        return f64::NEG_INFINITY;
    }
    let mean = scores.iter().sum::<f64>() / scores.len() as f64;
    match obj {
        Objective::Mean | Objective::Lesson => mean,
        Objective::Target(t) => {
            let p = scores.iter().filter(|&&v| v >= t).count() as f64 / scores.len() as f64;
            p + 1e-4 * mean / t.max(1.0)
        }
        Objective::Upside => {
            let mut xs = scores.to_vec();
            xs.sort_by(|a, b| a.total_cmp(b));
            quantile_sorted(&xs, 0.9) + 1e-6 * mean
        }
        Objective::Safe => {
            let mut xs = scores.to_vec();
            xs.sort_by(|a, b| a.total_cmp(b));
            quantile_sorted(&xs, 0.1) + 1e-6 * mean
        }
    }
}

#[derive(Clone)]
struct SharedNode {
    root_cand: usize,
    /// Present when the node stayed deterministic across all worlds; `None` if it crossed an
    /// uncertain draw/reshuffle on this step (frontier node, already scored across all worlds).
    state: Option<State>,
    known_left: usize,
    trace_prefix: Vec<i64>,
    /// Deferred step for frontier scoring when this step itself crossed uncertainty.
    frontier_parent: Option<(State, Action, Vec<ForcedChoice>, Vec<i64>, usize)>,
    scores: Vec<f64>,
    traces: Vec<Vec<i64>>,
    rank: f64,
}

/// Attempt one deterministic transition `(state, action, forced) + advance_to_decision`.
/// Returns `Some((next_state, next_known_left, next_trace_prefix))` if and only if zero
/// unknown draw-pile cards, zero unpinned reshuffles, and zero random card effects occurred.
fn try_deterministic_step(
    parent: &State,
    known_left: usize,
    action: Action,
    forced: &[ForcedChoice],
    trace_prefix: &[i64],
    orig_u: Option<&[(f64, f64)]>,
    collect_traces: bool,
    expand_choices: bool,
) -> Option<(State, usize, Vec<i64>)> {
    let mut c = parent.clone();
    let mut cur_known = known_left.min(c.deck.len());
    let mut tp = trace_prefix.to_vec();

    // Helper verifying one atomic mutation (`apply` or `end_turn`) stayed deterministic.
    let run_atomic = |st: &mut State,
                      kn: &mut usize,
                      op: &mut dyn FnMut(&mut State, &mut CountingRng)|
     -> bool {
        let deck_before = st.deck.len();
        let unknown_before = deck_before.saturating_sub(*kn);
        let unknown_slice: SmallVec<[usize; 32]> = st.deck[..unknown_before].iter().copied().collect();
        let pos_before = st.reshuffle_pos;
        let max_pile_before = st.discard.len() + st.hand.len();
        let mut crng = CountingRng::new(0x51a7_ed00_u64);
        op(st, &mut crng);
        let pos_after = st.reshuffle_pos;

        if pos_after == pos_before {
            if crng.calls > 0 {
                return false;
            }
            let drawn = deck_before.saturating_sub(st.deck.len());
            if drawn > *kn {
                return false;
            }
            if st.deck.len() < unknown_before
                || st.deck[..unknown_before].as_ref() != unknown_slice.as_slice()
            {
                return false;
            }
            *kn = st.deck.len().saturating_sub(unknown_before);
            true
        } else {
            // A reshuffle occurred: only deterministic if zero unknown cards were in the deck
            // before reshuffling, at most one reshuffle occurred, every step was pinned, and
            // no extra random effects consumed RNG calls.
            if unknown_before > 0 {
                return false;
            }
            let steps = pos_after - pos_before;
            if steps > max_pile_before || crng.calls > steps {
                return false;
            }
            if !is_reshuffle_block_pinned(orig_u, pos_before, steps + 1) {
                return false;
            }
            *kn = st.deck.len();
            true
        }
    };

    if !forced.is_empty() {
        c.forced = forced.to_vec();
    }
    c.chosen.clear();
    let ok = run_atomic(&mut c, &mut cur_known, &mut |st, r| {
        apply(st, action, r);
    });
    c.forced.clear();
    c.chosen.clear();
    if !ok {
        return None;
    }

    let mut guard = 0usize;
    while !c.done && guard < 64 {
        guard += 1;
        if c.turn_over {
            let ok_end = run_atomic(&mut c, &mut cur_known, &mut |st, r| {
                end_turn(st, r);
            });
            if !ok_end {
                return None;
            }
            if collect_traces {
                tp.push(c.score);
            }
            continue;
        }
        let acts = legal_actions(&c);
        if acts.len() == 1 {
            let mut probe = c.clone();
            let mut probe_kn = cur_known;
            probe.chosen.clear();
            let ok_p = run_atomic(&mut probe, &mut probe_kn, &mut |st, r| {
                apply(st, acts[0], r);
            });
            if !ok_p {
                return None;
            }
            if expand_choices && probe.chosen.iter().any(|ch| ch.options.len() > 1) {
                break;
            }
            probe.chosen.clear();
            c = probe;
            cur_known = probe_kn;
            continue;
        }
        break;
    }

    Some((c, cur_known, tp))
}

fn score_shared_node(
    node: &mut SharedNode,
    eval_worlds: &[WorldSpec],
    policy: RolloutPolicy<'_>,
    obj: Objective,
    collect_traces: bool,
    scratch: Option<&mut DistillScratch>,
) -> usize {
    let nw = eval_worlds.len();
    node.scores.clear();
    node.scores.reserve(nw);
    if collect_traces {
        node.traces.clear();
        node.traces.reserve(nw);
    }

    let mut local_scratch;
    let mut sc_opt = match (scratch, policy) {
        (Some(sc), _) => Some(sc),
        (None, RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. }) => {
            local_scratch = DistillScratch::new(model);
            Some(&mut local_scratch)
        }
        (None, RolloutPolicy::Heuristic { .. }) => None,
    };

    let mut rollouts = 0usize;

    if let Some(ref st) = node.state {
        let lesson_mode =
            obj == Objective::Lesson || (st.is_lesson && !matches!(obj, Objective::Target(_)));
        if st.done {
            let v = if lesson_mode {
                lesson_outcome(st)
            } else {
                terminal_utility(st)
            };
            for _ in 0..nw {
                node.scores.push(v);
                if collect_traces {
                    node.traces.push(node.trace_prefix.clone());
                }
            }
            node.rank = objective_rank(&node.scores, obj);
            return 0;
        }
        for ew in eval_worlds {
            let mut c = st.clone();
            c.known = node.known_left.min(c.deck.len());
            {
                let mut drng = Rng::seed_from_u64(ew.deck_seed);
                shuffle_pile(&mut c, &mut drng);
            }
            c.reshuffle_u = Some(Arc::clone(&ew.u_stream));
            let mut r = Rng::seed_from_u64(ew.rollout_seed);
            let mut tr = if collect_traces {
                Vec::with_capacity(c.turns_left())
            } else {
                Vec::new()
            };
            let v = playout_with_policy(
                &mut c,
                &mut r,
                policy,
                sc_opt.as_deref_mut(),
                if collect_traces { Some(&mut tr) } else { None },
            );
            rollouts += 1;
            node.scores.push(if lesson_mode { lesson_outcome(&c) } else { v });
            if collect_traces {
                let mut full = Vec::with_capacity(node.trace_prefix.len() + tr.len());
                full.extend_from_slice(&node.trace_prefix);
                full.extend_from_slice(&tr);
                node.traces.push(full);
            }
        }
    } else if let Some((ref pstate, act, ref forced, ref tp, pknown)) = node.frontier_parent {
        let lesson_mode = obj == Objective::Lesson
            || (pstate.is_lesson && !matches!(obj, Objective::Target(_)));
        for ew in eval_worlds {
            let mut c = pstate.clone();
            c.known = pknown.min(c.deck.len());
            {
                let mut drng = Rng::seed_from_u64(ew.deck_seed);
                shuffle_pile(&mut c, &mut drng);
            }
            c.reshuffle_u = Some(Arc::clone(&ew.u_stream));
            let mut r = Rng::seed_from_u64(ew.rollout_seed);
            if !forced.is_empty() {
                c.forced = forced.clone();
            }
            c.chosen.clear();
            apply(&mut c, act, &mut r);
            c.forced.clear();
            c.chosen.clear();
            let mut tr = if collect_traces {
                Vec::with_capacity(c.turns_left())
            } else {
                Vec::new()
            };
            let v = playout_with_policy(
                &mut c,
                &mut r,
                policy,
                sc_opt.as_deref_mut(),
                if collect_traces { Some(&mut tr) } else { None },
            );
            rollouts += 1;
            node.scores.push(if lesson_mode { lesson_outcome(&c) } else { v });
            if collect_traces {
                let mut full = Vec::with_capacity(tp.len() + tr.len());
                full.extend_from_slice(tp);
                full.extend_from_slice(&tr);
                node.traces.push(full);
            }
        }
    }

    node.rank = objective_rank(&node.scores, obj);
    rollouts
}

fn beam_shared_tree(
    s: &State,
    cands: &[Candidate],
    eval_worlds: &[WorldSpec],
    policy: RolloutPolicy<'_>,
    cfg: &BeamConfig,
    preserve_discard_order: bool,
    deadline: Option<Instant>,
    rollout_cap: Option<usize>,
    master_rng: &mut Rng,
) -> (Vec<Vec<f64>>, Vec<Vec<Vec<i64>>>, usize) {
    let nc = cands.len();
    let orig_u = s.reshuffle_u.as_deref();
    let root_known = s.known.min(s.deck.len());
    let workers = crate::clamp_workers(cfg.workers);

    // Phase 1 gets up to 45% of time budget (or 50% of rollout_cap) for tree expansion so
    // Phase 2 can re-evaluate the top frontier states over many additional coupled CRN worlds.
    // POLICY[BATTLE-11] Split expansion and refinement budgets in shared search.
    let phase1_deadline = deadline.map(|dl| {
        let now = Instant::now();
        if now >= dl {
            now
        } else {
            let rem = dl.saturating_duration_since(now);
            now + Duration::from_secs_f64((rem.as_secs_f64() * 0.45).max(0.02))
        }
    });
    let phase1_cap = rollout_cap.map(|cap| (cap / 2).max(nc * eval_worlds.len()));

    // Track top K=2 distinct frontier/best nodes per root candidate for Phase 2 CRN refinement.
    // POLICY[BATTLE-11] Refine only two frontier candidates per root.
    const TOP_K_PER_ROOT: usize = 2;
    let mut top_nodes: Vec<Vec<SharedNode>> = vec![Vec::new(); nc];
    let mut total_rollouts = 0usize;

    let record_candidate = |top_nodes: &mut [Vec<SharedNode>], node: &SharedNode| {
        let slot = &mut top_nodes[node.root_cand];
        // Avoid pushing duplicate identical scores/states if already recorded
        if slot.len() < TOP_K_PER_ROOT {
            slot.push(node.clone());
            slot.sort_by(|a, b| b.rank.total_cmp(&a.rank));
        } else if node.rank > slot[TOP_K_PER_ROOT - 1].rank {
            slot[TOP_K_PER_ROOT - 1] = node.clone();
            slot.sort_by(|a, b| b.rank.total_cmp(&a.rank));
        }
    };

    // Depth 0: every root candidate evaluated across all `eval_worlds`.
    let mut root_nodes: Vec<SharedNode> = Vec::with_capacity(nc);
    for (ci, cand) in cands.iter().enumerate() {
        if let Some((nxt, kn, tp)) = try_deterministic_step(
            s,
            root_known,
            cand.action,
            &cand.forced_choices,
            &[],
            orig_u,
            cfg.collect_traces,
            cfg.expand,
        ) {
            root_nodes.push(SharedNode {
                root_cand: ci,
                state: Some(nxt),
                known_left: kn,
                trace_prefix: tp,
                frontier_parent: None,
                scores: Vec::new(),
                traces: Vec::new(),
                rank: f64::NEG_INFINITY,
            });
        } else {
            root_nodes.push(SharedNode {
                root_cand: ci,
                state: None,
                known_left: 0,
                trace_prefix: Vec::new(),
                frontier_parent: Some((
                    s.clone(),
                    cand.action,
                    cand.forced_choices.clone(),
                    Vec::new(),
                    root_known,
                )),
                scores: Vec::new(),
                traces: Vec::new(),
                rank: f64::NEG_INFINITY,
            });
        }
    }

    if workers > 1 && root_nodes.len() >= 2 {
        let used = AtomicUsize::new(0);
        let chunk = root_nodes.len().div_ceil(workers);
        std::thread::scope(|scope| {
            let mut handles = Vec::with_capacity(workers);
            for slice in root_nodes.chunks_mut(chunk) {
                let used_ref = &used;
                handles.push(scope.spawn(move || {
                    let mut sc = match policy {
                        RolloutPolicy::Distilled { model, .. }
                        | RolloutPolicy::Leaf { model, .. } => Some(DistillScratch::new(model)),
                        RolloutPolicy::Heuristic { .. } => None,
                    };
                    let mut local = 0usize;
                    for n in slice {
                        local += score_shared_node(
                            n,
                            eval_worlds,
                            policy,
                            cfg.objective,
                            cfg.collect_traces,
                            sc.as_mut(),
                        );
                    }
                    used_ref.fetch_add(local, Ordering::Relaxed);
                }));
            }
            for h in handles {
                h.join().unwrap();
            }
        });
        total_rollouts += used.load(Ordering::Relaxed);
    } else {
        let mut sc = match policy {
            RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. } => {
                Some(DistillScratch::new(model))
            }
            RolloutPolicy::Heuristic { .. } => None,
        };
        for n in &mut root_nodes {
            total_rollouts += score_shared_node(
                n,
                eval_worlds,
                policy,
                cfg.objective,
                cfg.collect_traces,
                sc.as_mut(),
            );
        }
    }

    let mut beam = Vec::with_capacity(nc);
    for n in root_nodes {
        record_candidate(&mut top_nodes, &n);
        if n.state.as_ref().is_some_and(|st| !st.done) {
            beam.push(n);
        }
    }
    // POLICY[BATTLE-11] Cap automatic shared searches at width 24.
    let shared_width = if cfg.mode == BeamMode::Auto {
        cfg.width.clamp(1, 24)
    } else {
        cfg.width.max(1)
    };
    beam = stratified_prune(beam, nc, shared_width, |n| n.root_cand, |n| n.rank);

    let max_depth = if cfg.depth == 0 { 64 } else { cfg.depth };
    let mut seen: HashSet<(u64, u64)> = HashSet::new();

    for _ply in 1..=max_depth {
        if beam.is_empty() {
            break;
        }
        if let Some(cap) = phase1_cap {
            if total_rollouts >= cap {
                break;
            }
        } else if let Some(dl) = phase1_deadline {
            if Instant::now() >= dl {
                break;
            }
        }

        seen.clear();
        let mut children: Vec<SharedNode> = Vec::with_capacity(beam.len() * 4);
        let mut aborted = false;

        'expand: for parent in &beam {
            if let Some(dl) = phase1_deadline {
                if Instant::now() >= dl {
                    aborted = true;
                    break 'expand;
                }
            }
            let Some(ref pstate) = parent.state else {
                continue;
            };
            let acts = legal_actions(pstate);
            for a in acts {
                let mut probe = pstate.clone();
                let mut prng = Rng::seed_from_u64(0);
                probe.chosen.clear();
                apply(&mut probe, a, &mut prng);
                let forced_lists: Vec<Vec<ForcedChoice>> =
                    if cfg.expand && probe.chosen.iter().any(|ch| ch.options.len() > 1) {
                        variants(pstate, a)
                            .into_iter()
                            .take(BEAM_MAX_INTERIOR_VARIANTS)
                            .map(|fk| fk.iter().map(option_key_to_forced).collect())
                            .collect()
                    } else {
                        vec![Vec::new()]
                    };

                for fc in forced_lists {
                    if let Some((nxt, kn, tp)) = try_deterministic_step(
                        pstate,
                        parent.known_left,
                        a,
                        &fc,
                        &parent.trace_prefix,
                        orig_u,
                        cfg.collect_traces,
                        cfg.expand,
                    ) {
                        let key = beam_state_key(&nxt, parent.root_cand, preserve_discard_order);
                        if seen.insert(key) {
                            children.push(SharedNode {
                                root_cand: parent.root_cand,
                                state: Some(nxt),
                                known_left: kn,
                                trace_prefix: tp,
                                frontier_parent: None,
                                scores: Vec::new(),
                                traces: Vec::new(),
                                rank: f64::NEG_INFINITY,
                            });
                        }
                    } else {
                        children.push(SharedNode {
                            root_cand: parent.root_cand,
                            state: None,
                            known_left: 0,
                            trace_prefix: Vec::new(),
                            frontier_parent: Some((
                                pstate.clone(),
                                a,
                                fc,
                                parent.trace_prefix.clone(),
                                parent.known_left,
                            )),
                            scores: Vec::new(),
                            traces: Vec::new(),
                            rank: f64::NEG_INFINITY,
                        });
                    }
                }
            }
        }

        if aborted || children.is_empty() {
            break;
        }

        if let Some(cap) = phase1_cap {
            let need: usize = children
                .iter()
                .filter(|c| !c.state.as_ref().is_some_and(|st| st.done))
                .count()
                * eval_worlds.len();
            if total_rollouts + need > cap {
                break;
            }
        }

        if workers > 1 && children.len() >= 4 {
            let stop = AtomicBool::new(false);
            let used = AtomicUsize::new(0);
            let chunk = children.len().div_ceil(workers);
            std::thread::scope(|scope| {
                let mut handles = Vec::with_capacity(workers);
                for slice in children.chunks_mut(chunk) {
                    let stop_ref = &stop;
                    let used_ref = &used;
                    handles.push(scope.spawn(move || {
                        let mut sc = match policy {
                            RolloutPolicy::Distilled { model, .. }
                            | RolloutPolicy::Leaf { model, .. } => Some(DistillScratch::new(model)),
                            RolloutPolicy::Heuristic { .. } => None,
                        };
                        let mut local = 0usize;
                        for child in slice {
                            if stop_ref.load(Ordering::Relaxed) {
                                break;
                            }
                            if let Some(dl) = phase1_deadline {
                                if Instant::now() >= dl {
                                    stop_ref.store(true, Ordering::Relaxed);
                                    break;
                                }
                            }
                            local += score_shared_node(
                                child,
                                eval_worlds,
                                policy,
                                cfg.objective,
                                cfg.collect_traces,
                                sc.as_mut(),
                            );
                        }
                        used_ref.fetch_add(local, Ordering::Relaxed);
                    }));
                }
                for h in handles {
                    h.join().unwrap();
                }
            });
            total_rollouts += used.load(Ordering::Relaxed);
            if stop.load(Ordering::Relaxed) {
                break;
            }
        } else {
            let mut sc = match policy {
                RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. } => {
                    Some(DistillScratch::new(model))
                }
                RolloutPolicy::Heuristic { .. } => None,
            };
            for child in &mut children {
                if let Some(dl) = phase1_deadline {
                    if Instant::now() >= dl {
                        aborted = true;
                        break;
                    }
                }
                total_rollouts += score_shared_node(
                    child,
                    eval_worlds,
                    policy,
                    cfg.objective,
                    cfg.collect_traces,
                    sc.as_mut(),
                );
            }
            if aborted {
                break;
            }
        }

        let mut expandable = Vec::with_capacity(children.len());
        for child in children {
            record_candidate(&mut top_nodes, &child);
            if child.state.as_ref().is_some_and(|st| !st.done) {
                expandable.push(child);
            }
        }
        beam = stratified_prune(expandable, nc, shared_width, |n| n.root_cand, |n| n.rank);
    }

    // Phase 2: Refine the top frontier nodes per root candidate across additional coupled CRN worlds
    // using the remaining time budget (or rollout_cap), eliminating small-W post-reshuffle variance!
    let mut finalists: Vec<SharedNode> = top_nodes.into_iter().flatten().collect();
    let any_non_done = finalists
        .iter()
        .any(|n| !n.state.as_ref().is_some_and(|st| st.done));

    if any_non_done && !finalists.is_empty() {
        let batch_w = eval_worlds.len().max(4);
        loop {
            if let Some(cap) = rollout_cap {
                let need = finalists
                    .iter()
                    .filter(|n| !n.state.as_ref().is_some_and(|st| st.done))
                    .count()
                    * batch_w;
                if total_rollouts + need > cap {
                    break;
                }
            } else if let Some(dl) = deadline {
                if Instant::now() >= dl {
                    break;
                }
            } else {
                break;
            }

            let extra_worlds = sample_world_specs(s, batch_w, master_rng);
            let mut batch_scores: Vec<Vec<f64>> = vec![Vec::new(); finalists.len()];
            let mut batch_traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); finalists.len()];
            let stop = AtomicBool::new(false);
            let used = AtomicUsize::new(0);

            if workers > 1 && finalists.len() >= 2 {
                let chunk = finalists.len().div_ceil(workers);
                std::thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(workers);
                    for (fi_slice, (sc_slice, tr_slice)) in finalists
                        .chunks(chunk)
                        .zip(batch_scores.chunks_mut(chunk).zip(batch_traces.chunks_mut(chunk)))
                    {
                        let ew_ref = &extra_worlds;
                        let stop_ref = &stop;
                        let used_ref = &used;
                        handles.push(scope.spawn(move || {
                            let mut sc = match policy {
                                RolloutPolicy::Distilled { model, .. }
                                | RolloutPolicy::Leaf { model, .. } => {
                                    Some(DistillScratch::new(model))
                                }
                                RolloutPolicy::Heuristic { .. } => None,
                            };
                            let mut local = 0usize;
                            for (node, (b_sc, b_tr)) in
                                fi_slice.iter().zip(sc_slice.iter_mut().zip(tr_slice.iter_mut()))
                            {
                                if stop_ref.load(Ordering::Relaxed) {
                                    break;
                                }
                                if let Some(dl) = deadline {
                                    if Instant::now() >= dl {
                                        stop_ref.store(true, Ordering::Relaxed);
                                        break;
                                    }
                                }
                                let mut tmp = SharedNode {
                                    root_cand: node.root_cand,
                                    state: node.state.clone(),
                                    known_left: node.known_left,
                                    trace_prefix: node.trace_prefix.clone(),
                                    frontier_parent: node.frontier_parent.clone(),
                                    scores: Vec::new(),
                                    traces: Vec::new(),
                                    rank: f64::NEG_INFINITY,
                                };
                                local += score_shared_node(
                                    &mut tmp,
                                    ew_ref,
                                    policy,
                                    cfg.objective,
                                    cfg.collect_traces,
                                    sc.as_mut(),
                                );
                                *b_sc = tmp.scores;
                                *b_tr = tmp.traces;
                            }
                            used_ref.fetch_add(local, Ordering::Relaxed);
                        }));
                    }
                    for h in handles {
                        h.join().unwrap();
                    }
                });
            } else {
                let mut sc = match policy {
                    RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. } => {
                        Some(DistillScratch::new(model))
                    }
                    RolloutPolicy::Heuristic { .. } => None,
                };
                for (node, (b_sc, b_tr)) in finalists
                    .iter()
                    .zip(batch_scores.iter_mut().zip(batch_traces.iter_mut()))
                {
                    if let Some(dl) = deadline {
                        if Instant::now() >= dl {
                            stop.store(true, Ordering::Relaxed);
                            break;
                        }
                    }
                    let mut tmp = SharedNode {
                        root_cand: node.root_cand,
                        state: node.state.clone(),
                        known_left: node.known_left,
                        trace_prefix: node.trace_prefix.clone(),
                        frontier_parent: node.frontier_parent.clone(),
                        scores: Vec::new(),
                        traces: Vec::new(),
                        rank: f64::NEG_INFINITY,
                    };
                    let u = score_shared_node(
                        &mut tmp,
                        &extra_worlds,
                        policy,
                        cfg.objective,
                        cfg.collect_traces,
                        sc.as_mut(),
                    );
                    used.fetch_add(u, Ordering::Relaxed);
                    *b_sc = tmp.scores;
                    *b_tr = tmp.traces;
                }
            }

            total_rollouts += used.load(Ordering::Relaxed);
            if stop.load(Ordering::Relaxed) {
                break;
            }
            // Full batch completed: append coupled samples & traces to every finalist cleanly.
            for (node, (b_sc, b_tr)) in finalists
                .iter_mut()
                .zip(batch_scores.into_iter().zip(batch_traces.into_iter()))
            {
                node.scores.extend(b_sc);
                if cfg.collect_traces {
                    node.traces.extend(b_tr);
                }
                node.rank = objective_rank(&node.scores, cfg.objective);
            }
        }
    }

    let mut best_rank = vec![f64::NEG_INFINITY; nc];
    let mut best_scores: Vec<Vec<f64>> = vec![Vec::new(); nc];
    let mut best_traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    for node in finalists {
        let ci = node.root_cand;
        if node.rank > best_rank[ci] {
            best_rank[ci] = node.rank;
            best_scores[ci] = node.scores;
            if cfg.collect_traces {
                best_traces[ci] = node.traces;
            }
        }
    }

    (best_scores, best_traces, total_rollouts)
}

fn finalize_beam_result(
    s: &State,
    acts: &[Action],
    cands: &[Candidate],
    cand_samples: Vec<Vec<f64>>,
    cand_traces: Vec<Vec<Vec<i64>>>,
    total_rollouts: usize,
    cfg: &BeamConfig,
    report_target: Option<f64>,
) -> SearchResult {
    let nc = cands.len();
    let has_variants = cands.iter().any(|c| !c.forced_keys.is_empty());

    let fallback_mean = if s.is_lesson {
        s.score as f64
    } else {
        terminal_utility(s)
    };
    let mut variant_rows = Vec::with_capacity(nc);
    let mut min_mean = f64::INFINITY;
    for ci in 0..nc {
        let samples = &cand_samples[ci];
        let n = samples.len();
        let mean = if n > 0 {
            samples.iter().sum::<f64>() / n as f64
        } else {
            fallback_mean
        };
        if mean < min_mean {
            min_mean = mean;
        }
        let obj_val = variant_objective_value(mean, n, samples, cfg.objective);
        variant_rows.push(VariantStats {
            action: cands[ci].action,
            forced: cands[ci].forced_keys.clone(),
            mean,
            rollouts: n,
            objective_value: obj_val,
            samples: samples.clone(),
        });
    }
    if !min_mean.is_finite() {
        min_mean = fallback_mean;
    }

    let mut action_stats = Vec::with_capacity(acts.len());
    for &a in acts {
        let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
        if mine.is_empty() {
            let m = min_mean - 1e-6;
            action_stats.push(ActionStats {
                action: a,
                mean: m,
                rollouts: 0,
                p_reach: report_target.map(|_| 0.0),
                objective_value: match cfg.objective {
                    Objective::Mean | Objective::Lesson => m,
                    Objective::Target(_) => 0.0,
                    Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                },
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            });
            continue;
        }
        let top_ci = *mine
            .iter()
            .max_by(|&&i, &&j| {
                variant_rows[i]
                    .objective_value
                    .total_cmp(&variant_rows[j].objective_value)
                    .then_with(|| variant_rows[i].mean.total_cmp(&variant_rows[j].mean))
                    .then_with(|| variant_rows[i].rollouts.cmp(&variant_rows[j].rollouts))
            })
            .unwrap();
        let vrow = &variant_rows[top_ci];
        let samples = vrow.samples.clone();
        let traces = cand_traces[top_ci].clone();
        let mean = vrow.mean;
        let rollouts = vrow.rollouts;
        let p_reach = report_target.map(|t| {
            if !samples.is_empty() {
                samples.iter().filter(|&&x| x >= t).count() as f64 / samples.len() as f64
            } else {
                0.0
            }
        });
        let objective_value = match cfg.objective {
            Objective::Mean | Objective::Lesson => mean,
            Objective::Target(_) => p_reach.unwrap_or(0.0),
            Objective::Upside => {
                if samples.is_empty() {
                    f64::NEG_INFINITY
                } else {
                    let mut xs = samples.clone();
                    xs.sort_by(|x, y| x.total_cmp(y));
                    quantile_sorted(&xs, 0.9)
                }
            }
            Objective::Safe => {
                if samples.is_empty() {
                    f64::NEG_INFINITY
                } else {
                    let mut xs = samples.clone();
                    xs.sort_by(|x, y| x.total_cmp(y));
                    quantile_sorted(&xs, 0.1)
                }
            }
        };
        let best_choices = if has_variants && !vrow.forced.is_empty() {
            vrow.forced.clone()
        } else {
            Vec::new()
        };
        action_stats.push(ActionStats {
            action: a,
            mean,
            rollouts,
            p_reach,
            objective_value,
            best_choices,
            samples,
            traces,
        });
    }

    let best_action = action_stats
        .iter()
        .max_by(|a, b| {
            a.objective_value
                .total_cmp(&b.objective_value)
                .then_with(|| a.mean.total_cmp(&b.mean))
                .then_with(|| a.rollouts.cmp(&b.rollouts))
        })
        .map(|a| a.action)
        .unwrap_or(acts[0]);

    SearchResult {
        objective: cfg.objective,
        best_action,
        total_rollouts,
        actions: action_stats,
        variants: if has_variants { variant_rows } else { Vec::new() },
    }
}

/// Multi-turn beam search exploiting known draw order (`s.known`) and backward Fisher-Yates
/// reshuffle intervals (`s.reshuffle_u`), including discard-entry order manipulation and
/// choice-point expansion. Returns the exact [`SearchResult`] shape as [`evaluate`].
pub fn beam_evaluate(s: &State, cfg: &BeamConfig, model: Option<&DistillModel>) -> SearchResult {
    let acts = legal_actions(s);
    let report_target = cfg.target.or(match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    });

    if acts.is_empty() {
        return SearchResult {
            objective: cfg.objective,
            best_action: Action::Rest,
            total_rollouts: 0,
            actions: Vec::new(),
            variants: Vec::new(),
        };
    }

    if acts.len() == 1 && cfg.only.is_none() {
        let a = acts[0];
        let mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        let p_reach = report_target.map(|_| 0.0);
        let obj_val = match cfg.objective {
            Objective::Mean => mean,
            Objective::Lesson => lesson_outcome(s),
            Objective::Target(_) => 0.0,
            Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
        };
        return SearchResult {
            objective: cfg.objective,
            best_action: a,
            total_rollouts: 0,
            actions: vec![ActionStats {
                action: a,
                mean,
                rollouts: 0,
                p_reach,
                objective_value: obj_val,
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            }],
            variants: Vec::new(),
        };
    }

    let mut cands = Vec::new();
    for &a in &acts {
        if let Some(only) = cfg.only {
            if a != only {
                continue;
            }
        }
        let vs = if cfg.expand {
            variants(s, a)
        } else {
            vec![Vec::new()]
        };
        for fk in vs {
            let fc: Vec<ForcedChoice> = fk.iter().map(option_key_to_forced).collect();
            cands.push(Candidate {
                action: a,
                forced_keys: fk,
                forced_choices: fc,
                follow_ups: Vec::new(),
                ended_at_chance: false,
            });
        }
    }

    if cands.len() <= 1 {
        // POLICY[BATTLE-14] Use the first action when the restricted beam is empty.
        let a = cands.first().map(|c| c.action).unwrap_or(acts[0]);
        let mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        return SearchResult {
            objective: cfg.objective,
            best_action: a,
            total_rollouts: 0,
            actions: acts
                .into_iter()
                .map(|act| ActionStats {
                    action: act,
                    mean,
                    rollouts: 0,
                    p_reach: report_target.map(|_| 0.0),
                    objective_value: if cfg.objective.quantile().is_some() {
                        f64::NEG_INFINITY
                    } else if matches!(cfg.objective, Objective::Target(_)) {
                        0.0
                    } else if matches!(cfg.objective, Objective::Lesson) {
                        lesson_outcome(s)
                    } else {
                        mean
                    },
                    best_choices: Vec::new(),
                    samples: Vec::new(),
                    traces: Vec::new(),
                })
                .collect(),
            variants: Vec::new(),
        };
    }

    let w = cfg
        .weights
        .map(|b| weights_for_with_base(s, b))
        .unwrap_or_else(|| weights_for(s));
    let pool_map = model.map(|m| m.map_pool_for_state(s));
    let policy = match (model, pool_map.as_ref()) {
        (Some(m), Some(map)) => RolloutPolicy::Distilled {
            model: m,
            map,
            eps: 0.0,
            horizon: 0,
        },
        _ => RolloutPolicy::Heuristic {
            weights: w,
            eps: 0.0,
            depth: cfg.rollout_depth.max(1),
        },
    };

    let deterministic = is_state_fully_deterministic(s);
    let active_ru = has_active_reshuffle_u(s);
    let preserve_discard_order = active_ru;
    let deadline = if cfg.max_rollouts.is_some() {
        None
    } else {
        Some(Instant::now() + Duration::from_secs_f64(cfg.budget_s.max(0.0)))
    };

    let mut master_rng = Rng::seed_from_u64(cfg.seed);
    let workers = crate::clamp_workers(cfg.workers);

    // In `Auto` mode, when neither opening draws (`s.known >= 3`) nor active `reshuffle_u`
    // intervals remain, delegate directly to unbiased CRN racing (`evaluate`) so unknown states
    // never suffer from small-world PIMC clairvoyance overfitting.
    // POLICY[BATTLE-17] Switch to racing when fewer than three opening draws are known.
    if cfg.mode == BeamMode::Auto && !deterministic && !active_ru && s.known < 3 {
        let rcfg = SearchConfig {
            budget_s: cfg.budget_s,
            max_rollouts: cfg.max_rollouts,
            objective: cfg.objective,
            target: cfg.target,
            depth: cfg.rollout_depth.max(1),
            expand: cfg.expand,
            only: cfg.only,
            workers,
            seed: cfg.seed,
            weights: cfg.weights,
            collect_traces: cfg.collect_traces,
            ..Default::default()
        };
        return evaluate(s, &rcfg, model);
    }

    // POLICY[BATTLE-17] Use separate worlds for active reshuffle evidence, otherwise share decisions.
    let effective_mode = match cfg.mode {
        BeamMode::Auto => {
            if deterministic {
                BeamMode::Pimc
            } else if active_ru {
                BeamMode::Pimc
            } else {
                BeamMode::Shared
            }
        }
        other => other,
    };

    if deterministic {
        // 100% deterministic state: 1 world is exact; parallelize child rollout scoring across `workers`.
        let specs = sample_world_specs(s, 1, &mut master_rng);
        let out = beam_single_world(
            s,
            &specs[0],
            &cands,
            policy,
            cfg,
            preserve_discard_order,
            deadline,
            cfg.max_rollouts,
            workers,
        );
        let cand_samples = out.best_scores.into_iter().map(|v| vec![v]).collect();
        let cand_traces = out
            .best_traces
            .into_iter()
            .map(|tr| if tr.is_empty() { Vec::new() } else { vec![tr] })
            .collect();
        return finalize_beam_result(
            s,
            &acts,
            &cands,
            cand_samples,
            cand_traces,
            out.rollouts,
            cfg,
            report_target,
        );
    }

    if effective_mode == BeamMode::Shared {
        let nw = if cfg.worlds == 0 { 8 } else { cfg.worlds };
        let specs = sample_world_specs(s, nw, &mut master_rng);
        let (cand_samples, cand_traces, total_rollouts) = beam_shared_tree(
            s,
            &cands,
            &specs,
            policy,
            cfg,
            preserve_discard_order,
            deadline,
            cfg.max_rollouts,
            &mut master_rng,
        );
        return finalize_beam_result(
            s,
            &acts,
            &cands,
            cand_samples,
            cand_traces,
            total_rollouts,
            cfg,
            report_target,
        );
    }

    // PIMC mode: LHS-coupled worlds, parallelized across `workers` with per-wave soft deadlines
    // so every world gets evaluated cleanly within budget.
    let nc = cands.len();
    let mut cand_samples: Vec<Vec<f64>> = vec![Vec::new(); nc];
    let mut cand_traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    let mut total_rollouts = 0usize;

    let fixed_worlds = cfg.worlds > 0;
    let wave_size = if fixed_worlds {
        cfg.worlds
    } else {
        workers.max(4)
    };
    let mut wave_idx = 0usize;

    loop {
        if wave_idx > 0 {
            if fixed_worlds {
                break;
            }
            if let Some(cap) = cfg.max_rollouts {
                if total_rollouts >= cap {
                    break;
                }
            } else if let Some(dl) = deadline {
                if Instant::now() >= dl {
                    break;
                }
            }
        }

        let specs = sample_world_specs(s, wave_size, &mut master_rng);
        let n_batches = specs.len().div_ceil(workers);

        for (bi, batch) in specs.chunks(workers).enumerate() {
            if bi > 0 {
                if let Some(cap) = cfg.max_rollouts {
                    if total_rollouts >= cap {
                        break;
                    }
                } else if let Some(dl) = deadline {
                    if Instant::now() >= dl {
                        break;
                    }
                }
            }

            let rem_batches = (n_batches - bi).max(1);
            let batch_deadline = deadline.map(|dl| {
                let now = Instant::now();
                if now >= dl {
                    now
                } else if fixed_worlds && rem_batches > 1 {
                    let rem = dl.saturating_duration_since(now);
                    now + rem / (rem_batches as u32)
                } else if !fixed_worlds {
                    // For auto-wave mode, give each batch a bounded slice so multiple worlds finish.
                    let rem = dl.saturating_duration_since(now);
                    let target_slice = Duration::from_secs_f64((cfg.budget_s * 0.25).max(0.04));
                    now + rem.min(target_slice)
                } else {
                    dl
                }
            });

            let per_world_cap = cfg.max_rollouts.map(|cap| {
                let rem = cap.saturating_sub(total_rollouts);
                let rem_worlds = specs.len().saturating_sub(bi * workers).max(1);
                rem.div_ceil(rem_worlds).max(cands.len())
            });

            let batch_outs: Vec<WorldBeamOut> = if batch.len() == 1 {
                vec![beam_single_world(
                    s,
                    &batch[0],
                    &cands,
                    policy,
                    cfg,
                    preserve_discard_order,
                    batch_deadline,
                    per_world_cap,
                    workers,
                )]
            } else {
                std::thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(batch.len());
                    for spec in batch {
                        let cands_ref = &cands;
                        handles.push(scope.spawn(move || {
                            beam_single_world(
                                s,
                                spec,
                                cands_ref,
                                policy,
                                cfg,
                                preserve_discard_order,
                                batch_deadline,
                                per_world_cap,
                                1,
                            )
                        }));
                    }
                    handles.into_iter().map(|h| h.join().unwrap()).collect()
                })
            };

            for out in batch_outs {
                total_rollouts += out.rollouts;
                for ci in 0..nc {
                    cand_samples[ci].push(out.best_scores[ci]);
                    if cfg.collect_traces && !out.best_traces[ci].is_empty() {
                        cand_traces[ci].push(out.best_traces[ci].clone());
                    }
                }
            }
        }

        wave_idx += 1;
        if fixed_worlds {
            break;
        }
    }

    finalize_beam_result(
        s,
        &acts,
        &cands,
        cand_samples,
        cand_traces,
        total_rollouts,
        cfg,
        report_target,
    )
}

// ───────────────────────────── coupled-deal deck evaluation ─────────────────────────────

#[inline]
fn splitmix64(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e3779b97f4a7c15);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d049bb133111eb);
    x ^ (x >> 31)
}

#[inline(always)]
fn hash_card_key_with_h0(mut h: u64, base_bytes: &[u8], copy_num: u32) -> u64 {
    // FNV-1a 64-bit mixed through SplitMix64 (fast, deterministic, zero allocation)
    for &b in base_bytes {
        h ^= b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    h ^= copy_num as u64;
    splitmix64(h)
}

/// Deck-coupled RNG matching `tools/exam/deckeval.py:KeyedRng`.
/// Every reshuffle orders cards by `hash(seed, cycle, base_card_name, copy_num)` so
/// two decks sharing a subset of cards preserve identical relative order across every cycle.
pub struct KeyedRng {
    inner: Rng,
    salt: u64,
    seed_mix: u64,
    cycle: u64,
    coupled: bool,
    /// Flat UTF-8 buffer of all base card names (single allocation instead of one `String` per card).
    name_buf: Vec<u8>,
    /// Per card instance id in starting deck: `(byte_offset, byte_len, copy_num)`.
    ident: SmallVec<[(u32, u16, u32); 32]>,
}

impl KeyedRng {
    fn build_ident<'a>(
        seed: u64,
        coupled: bool,
        count: usize,
        names: impl Iterator<Item = &'a str>,
    ) -> Self {
        let mut name_buf = Vec::with_capacity(count * 20);
        let mut ident = SmallVec::with_capacity(count);
        if count <= 40 {
            let mut counts: SmallVec<[(&str, u32); 32]> = SmallVec::new();
            for base in names {
                let copy_num = if let Some(entry) = counts.iter_mut().find(|(k, _)| *k == base) {
                    entry.1 += 1;
                    entry.1
                } else {
                    counts.push((base, 1));
                    1
                };
                let off = name_buf.len() as u32;
                name_buf.extend_from_slice(base.as_bytes());
                ident.push((off, base.len() as u16, copy_num));
            }
        } else {
            let mut counts: HashMap<&str, u32> = HashMap::with_capacity(count);
            for base in names {
                let cnt = counts.entry(base).or_insert(0);
                *cnt += 1;
                let off = name_buf.len() as u32;
                name_buf.extend_from_slice(base.as_bytes());
                ident.push((off, base.len() as u16, *cnt));
            }
        }
        Self {
            inner: Rng::seed_from_u64(splitmix64(seed ^ 0x706c61795f6b6579)),
            salt: seed,
            seed_mix: splitmix64(seed),
            cycle: 0,
            coupled,
            name_buf,
            ident,
        }
    }

    pub fn from_pool_ids(
        seed: u64,
        pool: &CardPool,
        deck_ids: &[crate::pool::CardId],
        coupled: bool,
    ) -> Self {
        Self::build_ident(
            seed,
            coupled,
            deck_ids.len(),
            deck_ids
                .iter()
                .map(|&cid| pool.get(cid).name.trim_end_matches('+')),
        )
    }

    pub fn new(seed: u64, cards: &[Card]) -> Self {
        Self::build_ident(
            seed,
            true,
            cards.len(),
            cards.iter().map(|c| c.name.trim_end_matches('+')),
        )
    }

    #[inline]
    pub fn sort_key(&self, cycle: u64, inst: usize) -> u64 {
        if let Some(&(off, len, copy_num)) = self.ident.get(inst) {
            let h0 = 0xcbf29ce484222325u64
                ^ self.seed_mix
                ^ splitmix64(cycle.wrapping_mul(0x517cc1b727220a95));
            let bytes = &self.name_buf[off as usize..off as usize + len as usize];
            hash_card_key_with_h0(h0, bytes, copy_num)
        } else {
            splitmix64(self.salt ^ (cycle << 32) ^ (inst as u64))
        }
    }

    /// Stable sort of `pile` by `self.sort_key(cycle, inst)`, hashing each element once on the stack.
    fn sort_pile_by_cycle(&self, cycle: u64, pile: &mut [usize]) {
        if pile.len() <= 1 {
            return;
        }
        let h0 = 0xcbf29ce484222325u64
            ^ self.seed_mix
            ^ splitmix64(cycle.wrapping_mul(0x517cc1b727220a95));
        let mut keyed: SmallVec<[(u64, usize); 32]> = SmallVec::with_capacity(pile.len());
        for &inst in pile.iter() {
            let k = if let Some(&(off, len, copy_num)) = self.ident.get(inst) {
                let bytes = &self.name_buf[off as usize..off as usize + len as usize];
                hash_card_key_with_h0(h0, bytes, copy_num)
            } else {
                splitmix64(self.salt ^ (cycle << 32) ^ (inst as u64))
            };
            keyed.push((k, inst));
        }
        keyed.sort_by_key(|&(k, _)| k);
        for (dst, &(_, inst)) in pile.iter_mut().zip(keyed.iter()) {
            *dst = inst;
        }
    }
}

impl ExamRng for KeyedRng {
    #[inline]
    fn next_u64(&mut self) -> u64 {
        self.inner.next_u64()
    }

    fn shuffle_instances(&mut self, pile: &mut [usize]) {
        if !self.coupled {
            self.shuffle(pile);
            return;
        }
        self.cycle += 1;
        let cyc = self.cycle;
        self.sort_pile_by_cycle(cyc, pile);
    }

    fn support_roll(&mut self, turn: usize, inst: usize, key: u64) -> u32 {
        if !self.coupled {
            return self.gen_range(1000) as u32;
        }
        let salt = splitmix64(self.salt ^ 0x7570_6772_6164_6573 ^ splitmix64(key));
        let at = ((turn as u64) << 32) | (self.cycle & 0xffff_ffff);
        let h = match self.ident.get(inst) {
            Some(&(off, len, copy_num)) => {
                let bytes = &self.name_buf[off as usize..off as usize + len as usize];
                let h0 = 0xcbf29ce484222325u64
                    ^ splitmix64(salt)
                    ^ splitmix64(at.wrapping_mul(0x517cc1b727220a95));
                hash_card_key_with_h0(h0, bytes, copy_num)
            }
            None => splitmix64(salt ^ splitmix64(at) ^ (inst as u64)),
        };
        (h % 1000) as u32
    }
}

/// Stage context shared across candidate decks during `rollout_deck`.
#[derive(Debug, Clone)]
pub struct StageSetup {
    pub mults: Vec<f64>,
    pub turn_types: Vec<TurnType>,
    pub stamina: i32,
    pub max_stamina: Option<i32>,
    pub extra_draw: i32,
    pub events: BTreeMap<usize, Vec<Effect>>,
    pub items: Vec<Vec<Effect>>,
    /// Optional `[hi, mid, lo]` turn-type counts (`memsets.seeded`) and `[vo, da, vi]` multipliers.
    /// When set, each seed draws a paired turn-type order using only the seed and stat order.
    pub type_counts: Option<[usize; 3]>,
    pub mult_by_type: [f64; 3],
}

fn draw_seeded_turns(
    tc: [usize; 3],
    mult_by_type: [f64; 3],
    seed: u64,
) -> (SmallVec<[f64; 32]>, SmallVec<[TurnType; 32]>) {
    const KINDS: [TurnType; 3] = [TurnType::Vo, TurnType::Da, TurnType::Vi];
    let mut order = [0usize, 1, 2];
    order.sort_by(|&a, &b| {
        mult_by_type[b]
            .total_cmp(&mult_by_type[a])
            .then_with(|| a.cmp(&b))
    });
    let total = tc[0] + tc[1] + tc[2];
    let mut pool: SmallVec<[usize; 32]> = SmallVec::with_capacity(total);
    for r in 0..3 {
        for _ in 0..tc[r].saturating_sub(1) {
            pool.push(order[r]);
        }
    }
    let mut trng = Rng::seed_from_u64(splitmix64(seed ^ 0x74797065735f7364));
    trng.shuffle(&mut pool);
    pool.push(order[2]);
    pool.push(order[1]);
    pool.push(order[0]);
    let mut turn_types = SmallVec::with_capacity(pool.len());
    let mut mults = SmallVec::with_capacity(pool.len());
    for &idx in &pool {
        turn_types.push(KINDS[idx]);
        mults.push(mult_by_type[idx]);
    }
    (mults, turn_types)
}

/// Build a turn-1 state for `deck` with an initial deal and reshuffle RNG coupled across deck variants
/// (`deckeval.build_keyed(..., full=True)` when `coupled == true`).
pub fn build_keyed_state(
    pool: Arc<CardPool>,
    deck_ids: &[crate::pool::CardId],
    stage: &StageSetup,
    seed: u64,
    coupled: bool,
) -> (State, KeyedRng) {
    build_keyed_state_with(pool, deck_ids, stage, seed, coupled, |_| {})
}

/// [`build_keyed_state`] with `prep` run on the state before turn 1 is dealt, for settings the
/// opening draw must see (e.g. `State::set_support_upgrades`, so the opening hand rolls too).
pub fn build_keyed_state_with(
    pool: Arc<CardPool>,
    deck_ids: &[crate::pool::CardId],
    stage: &StageSetup,
    seed: u64,
    coupled: bool,
    prep: impl FnOnce(&mut State),
) -> (State, KeyedRng) {
    let drawn = stage
        .type_counts
        .map(|tc| draw_seeded_turns(tc, stage.mult_by_type, seed));
    let (mults_slice, turn_types_slice): (&[f64], &[TurnType]) = match drawn.as_ref() {
        Some((m, tt)) => (m.as_slice(), tt.as_slice()),
        None => (stage.mults.as_slice(), stage.turn_types.as_slice()),
    };
    let mut init_rng = Rng::seed_from_u64(if coupled { 0 } else { seed });
    let mut keyed_rng = KeyedRng::from_pool_ids(seed, &pool, deck_ids, coupled);
    let mut s = if coupled {
        let mut st = new_state_with_pool_unshuffled(
            Arc::clone(&pool),
            deck_ids,
            mults_slice,
            stage.stamina,
            stage.max_stamina,
        );
        let mut innate: SmallVec<[usize; 8]> = SmallVec::new();
        let mut rest: SmallVec<[usize; 32]> = SmallVec::new();
        for (i, &cid) in deck_ids.iter().enumerate() {
            if pool.get(cid).start_in_hand {
                innate.push(i);
            } else {
                rest.push(i);
            }
        }
        keyed_rng.sort_pile_by_cycle(0, &mut rest);
        keyed_rng.sort_pile_by_cycle(0, &mut innate);
        st.deck.extend(rest);
        st.deck.extend(innate);
        st
    } else {
        new_state_with_pool(
            Arc::clone(&pool),
            deck_ids,
            mults_slice,
            stage.stamina,
            &mut init_rng,
            stage.max_stamina,
            false,
        )
    };
    add_stage(
        &mut s,
        &stage.events,
        &stage.items,
        if turn_types_slice.is_empty() {
            None
        } else {
            Some(turn_types_slice)
        },
        stage.extra_draw,
        0,
    );
    prep(&mut s);
    if coupled {
        begin_with_pool(&mut s, &pool, &mut keyed_rng);
    } else {
        begin_with_pool(&mut s, &pool, &mut init_rng);
        keyed_rng.inner = init_rng;
    }
    (s, keyed_rng)
}

/// Summary for one candidate deck evaluated by `rollout_decks`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeckEvalRow {
    pub mean: f64,
    pub p10: f64,
    pub p50: f64,
    pub p90: f64,
    pub sd: f64,
    pub scores: Vec<f64>,
}

/// Evaluate a batch of candidate decks over `n_deals` (coupled or uncoupled) playouts
/// using either the tuned heuristic or the distilled rollout policy.
pub fn rollout_decks(
    lib: &BTreeMap<String, Card>,
    decks: &[Vec<Card>],
    stage: &StageSetup,
    n_deals: usize,
    seed0: u64,
    coupled: bool,
    workers: usize,
    model: Option<&DistillModel>,
) -> Vec<DeckEvalRow> {
    rollout_decks_with_weights(
        lib, decks, stage, n_deals, seed0, coupled, workers, model, None, None,
    )
}

/// Evaluate a batch of candidate decks over `n_deals` playouts with an optional [`BattleUtility`].
#[allow(clippy::too_many_arguments)]
pub fn rollout_decks_with_utility(
    lib: &BTreeMap<String, Card>,
    decks: &[Vec<Card>],
    stage: &StageSetup,
    n_deals: usize,
    seed0: u64,
    coupled: bool,
    workers: usize,
    model: Option<&DistillModel>,
    utility: Option<&BattleUtility>,
) -> Vec<DeckEvalRow> {
    rollout_decks_with_weights(
        lib, decks, stage, n_deals, seed0, coupled, workers, model, utility, None,
    )
}

/// Evaluate a batch of candidate decks over `n_deals` playouts with optional [`BattleUtility`]
/// and optional custom base [`PlanWeights`].
#[allow(clippy::too_many_arguments)]
pub fn rollout_decks_with_weights(
    lib: &BTreeMap<String, Card>,
    decks: &[Vec<Card>],
    stage: &StageSetup,
    n_deals: usize,
    seed0: u64,
    coupled: bool,
    workers: usize,
    model: Option<&DistillModel>,
    utility: Option<&BattleUtility>,
    weights: Option<PlanWeights>,
) -> Vec<DeckEvalRow> {
    if decks.is_empty() {
        return Vec::new();
    }
    // Build one shared CardPool covering all cards across all candidate decks
    let mut all_deck_cards: Vec<Card> = Vec::new();
    for d in decks {
        all_deck_cards.extend(d.iter().cloned());
    }
    let (pool, all_ids) = CardPool::build(&all_deck_cards, lib);
    let pool = Arc::new(pool);
    let pool_map = model.map(|m| m.map_pool_compact(&pool, &all_ids));
    let shared_util = utility.cloned().map(Arc::new);

    let mut deck_id_slices: Vec<&[crate::pool::CardId]> = Vec::with_capacity(decks.len());
    let mut off = 0;
    for d in decks {
        deck_id_slices.push(&all_ids[off..off + d.len()]);
        off += d.len();
    }

    let eval_one = |deck_ids: &[crate::pool::CardId]| -> DeckEvalRow {
        let mut scratch = model.map(DistillScratch::new);
        let mut scores = Vec::with_capacity(n_deals);
        for k in 0..n_deals {
            let (mut s, mut rng) =
                build_keyed_state(Arc::clone(&pool), deck_ids, stage, seed0 + k as u64, coupled);
            if let Some(ref u) = shared_util {
                s.utility = Some(Arc::clone(u));
            }
            let policy = match (model, pool_map.as_ref()) {
                (Some(m), Some(map)) => RolloutPolicy::Distilled {
                    model: m,
                    map,
                    eps: 0.0,
                    horizon: 0,
                },
                _ => RolloutPolicy::Heuristic {
                    weights: weights
                        .map(|b| weights_for_with_base(&s, b))
                        .unwrap_or_else(|| weights_for(&s)),
                    eps: 0.0,
                    depth: 1,
                },
            };
            let v = playout_with_policy(&mut s, &mut rng, policy, scratch.as_mut(), None);
            scores.push(v);
        }
        let n = scores.len();
        let mean = if n > 0 {
            scores.iter().sum::<f64>() / n as f64
        } else {
            0.0
        };
        let mut sorted = scores.clone();
        sorted.sort_by(|a, b| a.total_cmp(b));
        let sd = if n > 1 {
            (scores.iter().map(|&x| (x - mean) * (x - mean)).sum::<f64>() / (n - 1) as f64).sqrt()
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
    };

    let workers = crate::clamp_workers(workers).min(decks.len());
    if workers <= 1 {
        return deck_id_slices.into_iter().map(eval_one).collect();
    }

    let chunk = decks.len().div_ceil(workers);
    std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(workers);
        for slice_chunk in deck_id_slices.chunks(chunk) {
            let eval_ref = &eval_one;
            handles.push(scope.spawn(move || {
                slice_chunk.iter().map(|ids| eval_ref(ids)).collect::<Vec<_>>()
            }));
        }
        handles
            .into_iter()
            .flat_map(|h| h.join().unwrap())
            .collect()
    })
}

/// Configuration for true non-clairvoyant nested root 2-ply expectimax (`nested2_evaluate`).
// POLICY[BATTLE-19] Default nested 2-ply expectimax world and leaf rollout budgets for live Logic exams.
#[derive(Debug, Clone)]
pub struct Nested2Config {
    /// Number of CRN-coupled root chance worlds (`W1`, default 16).
    pub worlds: usize,
    /// Number of freshly re-shuffled leaf rollouts per ply-2 action (`R2`, default 4).
    pub leaf_rollouts: usize,
    /// Optional Stage-1 CRN `race` pre-screening rollout budget (`0` = disabled, pure 1-stage `nested2`).
    /// When `> 0`, runs deterministic parallel CRN racing first; if a decisive leader eliminates all
    /// rivals (`z >= stage1_z`), returns Stage 1 immediately without entering Stage 2.
    pub stage1_rollouts: usize,
    /// Maximum number of top Stage-1 survivors evaluated in Stage 2 (`0` = all Stage-1 survivors).
    pub top_k: usize,
    /// Paired-z threshold for Stage-1 elimination and early exit (default `RACE_Z = 2.5`).
    pub stage1_z: f64,
    pub objective: Objective,
    /// Optional target threshold to report `p_reach` even when `objective != Target`.
    pub target: Option<f64>,
    pub expand: bool,
    pub only: Option<Action>,
    pub workers: usize,
    pub seed: u64,
    pub weights: Option<PlanWeights>,
    pub collect_traces: bool,
    pub rollout_depth: usize,
}

impl Default for Nested2Config {
    fn default() -> Self {
        Self {
            worlds: 16,
            leaf_rollouts: 4,
            stage1_rollouts: 0,
            top_k: 0,
            stage1_z: RACE_Z,
            objective: Objective::Mean,
            target: None,
            expand: true,
            only: None,
            workers: 1,
            seed: 0,
            weights: None,
            collect_traces: true,
            rollout_depth: 1,
        }
    }
}

/// True non-clairvoyant nested root 2-ply expectimax search (`solver="nested2"`).
///
/// Supports optional 2-stage CRN pre-screening (`cfg.stage1_rollouts > 0`) and optional
/// distilled-policy leaf rollouts (`model: Option<&DistillModel>`):
/// - **Stage 1 (when `cfg.stage1_rollouts > 0`)**: Runs deterministic batched parallel CRN racing
///   with `policy` (`Distilled` when `model.is_some()`, else `Heuristic`) up to `stage1_rollouts`
///   rollouts. If paired-z elimination (`cfg.stage1_z`, default `2.5`) leaves only 1 survivor,
///   returns Stage 1 immediately. Otherwise selects the top `cfg.top_k` survivors (all survivors
///   when `top_k == 0`) for Stage 2.
/// - **Stage 2**: For each surviving root candidate `c1` and each of `cfg.worlds` CRN-coupled
///   world seeds, steps `c1` (advancing across `turn_over` with `end_turn_with_pool` when a turn
///   ends), then at ply 2 evaluates every legal follow-up action `a2` with `cfg.leaf_rollouts`
///   freshly re-shuffled rollouts (`shuffle_pile` + `playout_with_policy_with_pool`), taking
///   `max_{a2}` (or terminal utility if the battle already ended) and averaging across the `W1`
///   CRN worlds.
///
/// Preserves bit-identical determinism across worker counts, full `BattleUtility` support, and
/// exact [`SearchResult`] shape.
pub fn nested2_evaluate(
    s: &State,
    cfg: &Nested2Config,
    model: Option<&DistillModel>,
) -> SearchResult {
    let acts = legal_actions(s);
    let report_target = cfg.target.or(match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    });

    if acts.is_empty() {
        return SearchResult {
            objective: cfg.objective,
            best_action: Action::Rest,
            total_rollouts: 0,
            actions: Vec::new(),
            variants: Vec::new(),
        };
    }

    if acts.len() == 1 && cfg.only.is_none() {
        let a = acts[0];
        let mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        let p_reach = report_target.map(|_| 0.0);
        let obj_val = match cfg.objective {
            Objective::Mean => mean,
            Objective::Lesson => lesson_outcome(s),
            Objective::Target(_) => 0.0,
            Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
        };
        return SearchResult {
            objective: cfg.objective,
            best_action: a,
            total_rollouts: 0,
            actions: vec![ActionStats {
                action: a,
                mean,
                rollouts: 0,
                p_reach,
                objective_value: obj_val,
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            }],
            variants: Vec::new(),
        };
    }

    let mut cands = Vec::new();
    for &a in &acts {
        if let Some(only) = cfg.only {
            if a != only {
                continue;
            }
        }
        let vs = if cfg.expand {
            variants(s, a)
        } else {
            vec![Vec::new()]
        };
        for fk in vs {
            let fc: Vec<ForcedChoice> = fk.iter().map(option_key_to_forced).collect();
            cands.push(Candidate {
                action: a,
                forced_keys: fk,
                forced_choices: fc,
                follow_ups: Vec::new(),
                ended_at_chance: false,
            });
        }
    }

    if cands.len() <= 1 {
        // POLICY[BATTLE-14] Use the first action when the restricted nested2 search is empty.
        let a = cands.first().map(|c| c.action).unwrap_or(acts[0]);
        let mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        return SearchResult {
            objective: cfg.objective,
            best_action: a,
            total_rollouts: 0,
            actions: acts
                .into_iter()
                .map(|act| ActionStats {
                    action: act,
                    mean,
                    rollouts: 0,
                    p_reach: report_target.map(|_| 0.0),
                    objective_value: if cfg.objective.quantile().is_some() {
                        f64::NEG_INFINITY
                    } else if matches!(cfg.objective, Objective::Target(_)) {
                        0.0
                    } else if matches!(cfg.objective, Objective::Lesson) {
                        lesson_outcome(s)
                    } else {
                        mean
                    },
                    best_choices: Vec::new(),
                    samples: Vec::new(),
                    traces: Vec::new(),
                })
                .collect(),
            variants: Vec::new(),
        };
    }

    let worlds = cfg.worlds.max(1);
    let leaf_rollouts = cfg.leaf_rollouts.max(1);
    let w = cfg
        .weights
        .map(|b| weights_for_with_base(s, b))
        .unwrap_or_else(|| weights_for(s));
    let owned_pool_map = model.map(|m| m.map_pool_for_state(s));
    let policy = match (model, owned_pool_map.as_ref()) {
        (Some(m), Some(map)) => RolloutPolicy::Distilled {
            model: m,
            map,
            eps: 0.0,
            horizon: 0,
        },
        _ => RolloutPolicy::Heuristic {
            weights: w,
            eps: 0.0,
            depth: cfg.rollout_depth.max(1),
        },
    };
    let solver_target = match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    };
    let lesson_mode = cfg.objective == Objective::Lesson || (s.is_lesson && solver_target.is_none());
    let collect_traces = cfg.collect_traces;
    let nc = cands.len();
    let pool = Arc::clone(&s.pool);
    let has_variants = cands.iter().any(|c| !c.forced_keys.is_empty());

    // ───────────────────────────── Stage 1: optional CRN race pre-screening ─────────────────────────────
    let mut stage1_rollouts_done = 0usize;
    let mut s1_vals: Vec<Vec<f64>> = Vec::new();
    let mut s1_util: Vec<Vec<f64>> = Vec::new();
    let mut s1_traces: Vec<Vec<Vec<i64>>> = Vec::new();
    let mut stage2_indices: Vec<usize> = (0..nc).collect();

    if cfg.stage1_rollouts > 0 {
        s1_vals = vec![Vec::new(); nc];
        s1_util = vec![Vec::new(); nc];
        s1_traces = vec![Vec::new(); nc];
        let mut alive: Vec<usize> = (0..nc).collect();
        let mut s1_rng = Rng::seed_from_u64(cfg.seed ^ 0x51a9_e100_0000_0001);
        let z_eff = if cfg.objective.quantile().is_some() {
            f64::INFINITY
        } else {
            cfg.stage1_z.max(0.0)
        };
        let elim_min = (cfg.stage1_rollouts / nc.max(1)).clamp(2, 8);
        let mut rounds = 0usize;

        while alive.len() > 1 && (rounds < 2 || stage1_rollouts_done < cfg.stage1_rollouts) {
            let rem_rollouts = cfg.stage1_rollouts.saturating_sub(stage1_rollouts_done);
            let batch_worlds = if rounds == 0 {
                elim_min.max(2)
            } else {
                rem_rollouts.div_ceil(alive.len()).clamp(2, 8)
            };
            let batch_seeds: Vec<u64> = (0..batch_worlds).map(|_| s1_rng.next_u64()).collect();
            let alive_ref = &alive;
            let cands_ref = &cands;
            let pool_ref = &pool;

            let eval_s1_world =
                |wseed: u64, c: &mut State, sc: &mut Option<DistillScratch>| -> Vec<(f64, f64, Vec<i64>)> {
                    let mut out = Vec::with_capacity(alive_ref.len());
                    for &ci in alive_ref {
                        let cand = &cands_ref[ci];
                        let mut r = Rng::seed_from_u64(wseed);
                        c.clone_from_state(s);
                        shuffle_pile(c, &mut r);
                        if !cand.forced_choices.is_empty() {
                            c.forced.clone_from(&cand.forced_choices);
                        }
                        apply_with_pool(c, pool_ref, cand.action, &mut r);
                        if !c.forced.is_empty() {
                            c.forced.clear();
                        }
                        let mut tr = if collect_traces {
                            Vec::with_capacity(s.turns_left())
                        } else {
                            Vec::new()
                        };
                        let v = playout_with_policy_with_pool(
                            c,
                            pool_ref,
                            &mut r,
                            policy,
                            sc.as_mut(),
                            if collect_traces { Some(&mut tr) } else { None },
                        );
                        let u = match solver_target {
                            Some(t) => {
                                let hit = if v >= t { 1.0 } else { 0.0 };
                                hit + 1e-4 * v / t.max(1.0)
                            }
                            None if lesson_mode => lesson_outcome(c),
                            None => v,
                        };
                        out.push((v, u, tr));
                    }
                    out
                };

            let s1_workers = crate::clamp_workers(cfg.workers).min(batch_worlds);
            let batch_res: Vec<Vec<(f64, f64, Vec<i64>)>> = if s1_workers <= 1 {
                let mut c = s.clone();
                let mut sc = model.map(DistillScratch::new);
                batch_seeds
                    .iter()
                    .map(|&ws| eval_s1_world(ws, &mut c, &mut sc))
                    .collect()
            } else {
                let chunk = batch_worlds.div_ceil(s1_workers);
                std::thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(s1_workers);
                    for seed_chunk in batch_seeds.chunks(chunk) {
                        let eval_ref = &eval_s1_world;
                        handles.push(scope.spawn(move || {
                            let mut c = s.clone();
                            let mut sc = model.map(DistillScratch::new);
                            seed_chunk
                                .iter()
                                .map(|&ws| eval_ref(ws, &mut c, &mut sc))
                                .collect::<Vec<_>>()
                        }));
                    }
                    handles
                        .into_iter()
                        .flat_map(|h| h.join().unwrap())
                        .collect()
                })
            };

            for world_row in batch_res {
                for (&ci, (v, u, tr)) in alive.iter().zip(world_row) {
                    s1_vals[ci].push(v);
                    s1_util[ci].push(u);
                    if collect_traces && !tr.is_empty() {
                        s1_traces[ci].push(tr);
                    }
                }
            }
            stage1_rollouts_done += batch_worlds * alive.len();
            rounds += batch_worlds;

            if rounds >= elim_min && z_eff.is_finite() {
                let lead = *alive
                    .iter()
                    .max_by(|&&a, &&b| {
                        let sa: f64 = s1_util[a].iter().sum();
                        let sb: f64 = s1_util[b].iter().sum();
                        sa.total_cmp(&sb).then_with(|| b.cmp(&a))
                    })
                    .unwrap();
                let ul = &s1_util[lead];
                let is_unified = s.utility().is_some_and(BattleUtility::is_unified_lesson);
                let verify_rest = lesson_mode
                    && s.is_lesson
                    && s.perfect_score.is_some()
                    && (is_unified || s.utility().is_some_and(|u| u.hp_weight == 0.0))
                    && cands[lead].action == Action::Rest
                    && s.turn < s.max_turns
                    && s.known < s.deck.len()
                    && rounds < 32;
                let rest_margin = if is_unified { 5.0 } else { 0.1 };

                let mut keep = Vec::with_capacity(alive.len());
                for &ci in &alive {
                    if ci != lead {
                        let up = &s1_util[ci];
                        let n = up.len().min(ul.len());
                        if n > 1 {
                            let mut sum_d = 0.0;
                            for k in 0..n {
                                sum_d += ul[k] - up[k];
                            }
                            let m = sum_d / n as f64;
                            if m > 0.0 && !(verify_rest && m < rest_margin) {
                                let mut sum_sq = 0.0;
                                for k in 0..n {
                                    let diff = (ul[k] - up[k]) - m;
                                    sum_sq += diff * diff;
                                }
                                let var = sum_sq / (n - 1) as f64;
                                if m * m * (n as f64) > z_eff * z_eff * var {
                                    continue;
                                }
                            }
                        }
                    }
                    keep.push(ci);
                }
                alive = keep;
            }
        }

        // Decisive Stage-1 leader (only 1 survivor at z >= stage1_z): return Stage 1 immediately!
        if alive.len() == 1 {
            let lead = alive[0];
            let lead_n = s1_vals[lead].len();
            let lead_mean = if lead_n > 0 {
                s1_vals[lead].iter().sum::<f64>() / lead_n as f64
            } else if s.is_lesson {
                s.score as f64
            } else {
                terminal_utility(s)
            };
            let lead_util_mean = if lead_n > 0 {
                s1_util[lead].iter().sum::<f64>() / lead_n as f64
            } else {
                lead_mean
            };

            let mut variant_rows = Vec::with_capacity(nc);
            let mut cand_hit_rates = Vec::with_capacity(nc);
            for ci in 0..nc {
                let n = s1_vals[ci].len();
                let raw_mean = if n > 0 {
                    s1_vals[ci].iter().sum::<f64>() / n as f64
                } else {
                    lead_mean - 1e-6
                };
                let raw_u = if n > 0 {
                    s1_util[ci].iter().sum::<f64>() / n as f64
                } else {
                    lead_util_mean - 1e-6
                };
                // Anchor eliminated candidates on the leader's paired worlds.
                let (mean, util_mean) = if ci == lead || n == 0 || n >= lead_n {
                    (raw_mean, raw_u)
                } else {
                    let lead_prefix_v = s1_vals[lead][..n].iter().sum::<f64>() / n as f64;
                    let lead_prefix_u = s1_util[lead][..n].iter().sum::<f64>() / n as f64;
                    (
                        lead_mean + (raw_mean - lead_prefix_v),
                        lead_util_mean + (raw_u - lead_prefix_u),
                    )
                };
                let hit_rate = match report_target {
                    Some(t) if n > 0 => {
                        s1_vals[ci].iter().filter(|&&x| x >= t).count() as f64 / n as f64
                    }
                    _ => 0.0,
                };
                let obj_val = if lesson_mode {
                    util_mean
                } else if solver_target.is_some() {
                    hit_rate
                } else {
                    variant_objective_value(mean, n, &s1_vals[ci], cfg.objective)
                };
                cand_hit_rates.push(hit_rate);
                variant_rows.push(VariantStats {
                    action: cands[ci].action,
                    forced: cands[ci].forced_keys.clone(),
                    mean,
                    rollouts: n,
                    objective_value: obj_val,
                    samples: s1_vals[ci].clone(),
                });
            }

            let mut action_stats = Vec::with_capacity(acts.len());
            for &a in &acts {
                let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
                if mine.is_empty() {
                    let m = lead_mean - 1e-6;
                    action_stats.push(ActionStats {
                        action: a,
                        mean: m,
                        rollouts: 0,
                        p_reach: report_target.map(|_| 0.0),
                        objective_value: match cfg.objective {
                            Objective::Mean | Objective::Lesson => m,
                            Objective::Target(_) => 0.0,
                            Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                        },
                        best_choices: Vec::new(),
                        samples: Vec::new(),
                        traces: Vec::new(),
                    });
                    continue;
                }
                let top_ci = *mine
                    .iter()
                    .max_by(|&&i, &&j| {
                        variant_rows[i]
                            .objective_value
                            .total_cmp(&variant_rows[j].objective_value)
                            .then_with(|| variant_rows[i].mean.total_cmp(&variant_rows[j].mean))
                            .then_with(|| variant_rows[i].rollouts.cmp(&variant_rows[j].rollouts))
                    })
                    .unwrap();
                let vrow = &variant_rows[top_ci];
                let best_choices = if has_variants && !vrow.forced.is_empty() {
                    vrow.forced.clone()
                } else {
                    Vec::new()
                };
                action_stats.push(ActionStats {
                    action: a,
                    mean: vrow.mean,
                    rollouts: vrow.rollouts,
                    p_reach: report_target.map(|_| cand_hit_rates[top_ci]),
                    objective_value: vrow.objective_value,
                    best_choices,
                    samples: vrow.samples.clone(),
                    traces: s1_traces[top_ci].clone(),
                });
            }

            let best_action = action_stats
                .iter()
                .max_by(|a, b| {
                    a.objective_value
                        .total_cmp(&b.objective_value)
                        .then_with(|| a.mean.total_cmp(&b.mean))
                        .then_with(|| a.rollouts.cmp(&b.rollouts))
                })
                .map(|a| a.action)
                .unwrap_or(acts[0]);

            return SearchResult {
                objective: cfg.objective,
                best_action,
                total_rollouts: stage1_rollouts_done,
                actions: action_stats,
                variants: if has_variants {
                    variant_rows
                } else {
                    Vec::new()
                },
            };
        }

        // Close turn: rank Stage-1 survivors by mean utility and keep top_k (if > 0) for Stage 2.
        alive.sort_by(|&a, &b| {
            let ma = if s1_util[a].is_empty() {
                f64::NEG_INFINITY
            } else {
                s1_util[a].iter().sum::<f64>() / s1_util[a].len() as f64
            };
            let mb = if s1_util[b].is_empty() {
                f64::NEG_INFINITY
            } else {
                s1_util[b].iter().sum::<f64>() / s1_util[b].len() as f64
            };
            let va = if s1_vals[a].is_empty() {
                f64::NEG_INFINITY
            } else {
                s1_vals[a].iter().sum::<f64>() / s1_vals[a].len() as f64
            };
            let vb = if s1_vals[b].is_empty() {
                f64::NEG_INFINITY
            } else {
                s1_vals[b].iter().sum::<f64>() / s1_vals[b].len() as f64
            };
            mb.total_cmp(&ma)
                .then_with(|| vb.total_cmp(&va))
                .then_with(|| a.cmp(&b))
        });
        if cfg.top_k > 0 && alive.len() > cfg.top_k {
            alive.truncate(cfg.top_k);
        }
        stage2_indices = alive;
    }

    // ───────────────────────────── Stage 2: non-clairvoyant nested 2-ply ─────────────────────────────
    let ns2 = stage2_indices.len();
    let mut master = Rng::seed_from_u64(cfg.seed);
    let world_seeds: Vec<u64> = (0..worlds).map(|_| master.next_u64()).collect();
    let leaf_seeds: Vec<Vec<u64>> = (0..worlds)
        .map(|_| (0..leaf_rollouts).map(|_| master.next_u64()).collect())
        .collect();

    let eval_world = |w_idx: usize,
                      s1: &mut State,
                      s2: &mut State,
                      sc: &mut Option<DistillScratch>|
     -> (Vec<(f64, f64, f64, Vec<i64>)>, usize) {
        let wseed = world_seeds[w_idx];
        let r2_seeds = &leaf_seeds[w_idx];
        let mut per_cand = Vec::with_capacity(ns2);
        let mut world_rollouts = 0usize;

        for &ci in &stage2_indices {
            let cand = &cands[ci];
            let mut r1 = Rng::seed_from_u64(wseed);
            s1.clone_from_state(s);
            shuffle_pile(s1, &mut r1);
            if !cand.forced_choices.is_empty() {
                s1.forced.clone_from(&cand.forced_choices);
            }
            apply_with_pool(s1, &pool, cand.action, &mut r1);
            if !s1.forced.is_empty() {
                s1.forced.clear();
            }

            let mut prefix_trace = if collect_traces {
                Vec::with_capacity(s.turns_left())
            } else {
                Vec::new()
            };
            while s1.turn_over && !s1.done {
                end_turn_with_pool(s1, &pool, &mut r1);
                if collect_traces {
                    prefix_trace.push(s1.score);
                }
            }

            if s1.done {
                let v = if s1.is_lesson {
                    s1.score as f64
                } else {
                    terminal_utility(s1)
                };
                let u = match solver_target {
                    Some(t) => {
                        let hit = if v >= t { 1.0 } else { 0.0 };
                        hit + 1e-4 * v / t.max(1.0)
                    }
                    None if lesson_mode => lesson_outcome(s1),
                    None => v,
                };
                let hit_rate = match report_target {
                    Some(t) if v >= t => 1.0,
                    _ => 0.0,
                };
                if collect_traces && prefix_trace.is_empty() {
                    prefix_trace.push(s1.score);
                }
                world_rollouts += 1;
                per_cand.push((v, u, hit_rate, prefix_trace));
                continue;
            }

            let acts2 = legal_actions(s1);
            if acts2.is_empty() {
                let v = if s1.is_lesson {
                    s1.score as f64
                } else {
                    terminal_utility(s1)
                };
                let u = match solver_target {
                    Some(t) => {
                        let hit = if v >= t { 1.0 } else { 0.0 };
                        hit + 1e-4 * v / t.max(1.0)
                    }
                    None if lesson_mode => lesson_outcome(s1),
                    None => v,
                };
                let hit_rate = match report_target {
                    Some(t) if v >= t => 1.0,
                    _ => 0.0,
                };
                world_rollouts += 1;
                per_cand.push((v, u, hit_rate, prefix_trace));
                continue;
            }

            let mut best_u = f64::NEG_INFINITY;
            let mut best_v = f64::NEG_INFINITY;
            let mut best_hit_rate = 0.0_f64;
            let mut best_tail_trace: Vec<i64> = Vec::new();
            for a2 in acts2 {
                let mut sum_v2 = 0.0_f64;
                let mut sum_u2 = 0.0_f64;
                let mut sum_hits = 0usize;
                let mut rep_trace: Vec<i64> = Vec::new();
                for (ri, &lseed) in r2_seeds.iter().enumerate() {
                    let mut r2 = Rng::seed_from_u64(lseed);
                    s2.clone_from_state(s1);
                    // Non-clairvoyant re-shuffle of remaining hidden draw pile at ply 2.
                    shuffle_pile(s2, &mut r2);
                    apply_with_pool(s2, &pool, a2, &mut r2);
                    let mut tr = if collect_traces && ri == 0 {
                        Vec::with_capacity(s1.turns_left())
                    } else {
                        Vec::new()
                    };
                    let v2 = playout_with_policy_with_pool(
                        s2,
                        &pool,
                        &mut r2,
                        policy,
                        sc.as_mut(),
                        if collect_traces && ri == 0 {
                            Some(&mut tr)
                        } else {
                            None
                        },
                    );
                    let u2 = match solver_target {
                        Some(t) => {
                            let hit = if v2 >= t { 1.0 } else { 0.0 };
                            hit + 1e-4 * v2 / t.max(1.0)
                        }
                        None if lesson_mode => lesson_outcome(s2),
                        None => v2,
                    };
                    if let Some(t) = report_target {
                        if v2 >= t {
                            sum_hits += 1;
                        }
                    }
                    sum_v2 += v2;
                    sum_u2 += u2;
                    if collect_traces && ri == 0 {
                        rep_trace = tr;
                    }
                    world_rollouts += 1;
                }
                let mean_v2 = sum_v2 / leaf_rollouts as f64;
                let mean_u2 = sum_u2 / leaf_rollouts as f64;
                let hr2 = sum_hits as f64 / leaf_rollouts as f64;
                if mean_u2 > best_u || (mean_u2 == best_u && mean_v2 > best_v) {
                    best_u = mean_u2;
                    best_v = mean_v2;
                    best_hit_rate = hr2;
                    best_tail_trace = rep_trace;
                }
            }
            if collect_traces {
                prefix_trace.extend_from_slice(&best_tail_trace);
            }
            per_cand.push((best_v, best_u, best_hit_rate, prefix_trace));
        }

        (per_cand, world_rollouts)
    };

    let workers = crate::clamp_workers(cfg.workers).min(worlds);
    let world_results: Vec<(Vec<(f64, f64, f64, Vec<i64>)>, usize)> = if workers <= 1 {
        let mut s1 = s.clone();
        let mut s2 = s.clone();
        let mut sc = model.map(DistillScratch::new);
        (0..worlds)
            .map(|w_idx| eval_world(w_idx, &mut s1, &mut s2, &mut sc))
            .collect()
    } else {
        let indices: Vec<usize> = (0..worlds).collect();
        let chunk = worlds.div_ceil(workers);
        std::thread::scope(|scope| {
            let mut handles = Vec::with_capacity(workers);
            for w_chunk in indices.chunks(chunk) {
                let eval_ref = &eval_world;
                handles.push(scope.spawn(move || {
                    let mut s1 = s.clone();
                    let mut s2 = s.clone();
                    let mut sc = model.map(DistillScratch::new);
                    w_chunk
                        .iter()
                        .map(|&w_idx| eval_ref(w_idx, &mut s1, &mut s2, &mut sc))
                        .collect::<Vec<_>>()
                }));
            }
            handles
                .into_iter()
                .flat_map(|h| h.join().unwrap())
                .collect()
        })
    };

    let total_rollouts: usize =
        stage1_rollouts_done + world_results.iter().map(|(_, n)| *n).sum::<usize>();

    // Map each candidate index `ci` -> its Stage-2 slot `Option<usize>`.
    let mut s2_slot: Vec<Option<usize>> = vec![None; nc];
    for (slot, &ci) in stage2_indices.iter().enumerate() {
        s2_slot[ci] = Some(slot);
    }

    let mut s2_variant_rows: Vec<Option<VariantStats>> = vec![None; nc];
    let mut cand_hit_rates = vec![0.0_f64; nc];
    let mut cand_traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    let mut min_s2_mean = f64::INFINITY;
    let mut min_s2_obj = f64::INFINITY;
    for (slot, &ci) in stage2_indices.iter().enumerate() {
        let mut samples = Vec::with_capacity(worlds);
        let mut sum_v = 0.0_f64;
        let mut sum_u = 0.0_f64;
        let mut sum_hr = 0.0_f64;
        let mut traces = if collect_traces {
            Vec::with_capacity(worlds)
        } else {
            Vec::new()
        };
        for (per_cand, _) in &world_results {
            let (v, u, hr, ref tr) = per_cand[slot];
            samples.push(v);
            sum_v += v;
            sum_u += u;
            sum_hr += hr;
            if collect_traces && !tr.is_empty() {
                traces.push(tr.clone());
            }
        }
        let mean = sum_v / worlds as f64;
        let util_mean = sum_u / worlds as f64;
        let hit_rate = sum_hr / worlds as f64;
        if mean < min_s2_mean {
            min_s2_mean = mean;
        }
        let obj_val = if lesson_mode {
            util_mean
        } else if solver_target.is_some() {
            hit_rate
        } else {
            variant_objective_value(mean, worlds, &samples, cfg.objective)
        };
        if obj_val.is_finite() && obj_val < min_s2_obj {
            min_s2_obj = obj_val;
        }
        cand_hit_rates[ci] = hit_rate;
        cand_traces[ci] = traces;
        s2_variant_rows[ci] = Some(VariantStats {
            action: cands[ci].action,
            forced: cands[ci].forced_keys.clone(),
            mean,
            rollouts: worlds,
            objective_value: obj_val,
            samples,
        });
    }
    if !min_s2_mean.is_finite() {
        min_s2_mean = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
    }
    if !min_s2_obj.is_finite() {
        min_s2_obj = min_s2_mean;
    }

    // Fill Stage-1 pruned candidates so they preserve relative Stage-1 ordering while
    // remaining strictly below every Stage-2 survivor (`obj_val < min_s2_obj`).
    let mut max_pruned_s1_mean = f64::NEG_INFINITY;
    let mut max_pruned_s1_obj = f64::NEG_INFINITY;
    if cfg.stage1_rollouts > 0 {
        for ci in 0..nc {
            if s2_slot[ci].is_some() {
                continue;
            }
            let n = s1_vals[ci].len();
            if n > 0 {
                let m = s1_vals[ci].iter().sum::<f64>() / n as f64;
                let u = s1_util[ci].iter().sum::<f64>() / n as f64;
                let ov = if lesson_mode { u } else { m };
                if m > max_pruned_s1_mean {
                    max_pruned_s1_mean = m;
                }
                if ov > max_pruned_s1_obj {
                    max_pruned_s1_obj = ov;
                }
            }
        }
    }
    let pruned_mean_shift = if max_pruned_s1_mean.is_finite() {
        (min_s2_mean - 1.0 - max_pruned_s1_mean).min(0.0)
    } else {
        0.0
    };
    let pruned_obj_shift = if max_pruned_s1_obj.is_finite() {
        (min_s2_obj - 1.0 - max_pruned_s1_obj).min(0.0)
    } else {
        0.0
    };

    let mut variant_rows = Vec::with_capacity(nc);
    for ci in 0..nc {
        if let Some(vr) = s2_variant_rows[ci].take() {
            variant_rows.push(vr);
        } else {
            let n = if cfg.stage1_rollouts > 0 {
                s1_vals[ci].len()
            } else {
                0
            };
            let (mean, obj_val, hit_rate, samples, traces) = if n > 0 {
                let raw_m = s1_vals[ci].iter().sum::<f64>() / n as f64;
                let raw_u = s1_util[ci].iter().sum::<f64>() / n as f64;
                let m = (raw_m + pruned_mean_shift).min(min_s2_mean - 1e-6);
                let hr = match report_target {
                    Some(t) => s1_vals[ci].iter().filter(|&&x| x >= t).count() as f64 / n as f64,
                    None => 0.0,
                };
                let ov = match cfg.objective {
                    Objective::Mean => m,
                    Objective::Lesson => (raw_u + pruned_obj_shift).min(min_s2_obj - 1e-6),
                    Objective::Target(_) => hr.min(min_s2_obj - 1e-6),
                    Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                };
                (m, ov, hr, s1_vals[ci].clone(), s1_traces[ci].clone())
            } else {
                let m = min_s2_mean - 1e-6;
                let ov = match cfg.objective {
                    Objective::Mean | Objective::Lesson => min_s2_obj - 1e-6,
                    Objective::Target(_) => 0.0,
                    Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                };
                (m, ov, 0.0, Vec::new(), Vec::new())
            };
            cand_hit_rates[ci] = hit_rate;
            cand_traces[ci] = traces;
            variant_rows.push(VariantStats {
                action: cands[ci].action,
                forced: cands[ci].forced_keys.clone(),
                mean,
                rollouts: n,
                objective_value: obj_val,
                samples,
            });
        }
    }
    let min_mean = min_s2_mean;

    let mut action_stats = Vec::with_capacity(acts.len());
    for &a in &acts {
        let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
        if mine.is_empty() {
            let m = min_mean - 1e-6;
            action_stats.push(ActionStats {
                action: a,
                mean: m,
                rollouts: 0,
                p_reach: report_target.map(|_| 0.0),
                objective_value: match cfg.objective {
                    Objective::Mean | Objective::Lesson => m,
                    Objective::Target(_) => 0.0,
                    Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                },
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            });
            continue;
        }
        let top_ci = *mine
            .iter()
            .max_by(|&&i, &&j| {
                variant_rows[i]
                    .objective_value
                    .total_cmp(&variant_rows[j].objective_value)
                    .then_with(|| variant_rows[i].mean.total_cmp(&variant_rows[j].mean))
                    .then_with(|| variant_rows[i].rollouts.cmp(&variant_rows[j].rollouts))
            })
            .unwrap();
        let vrow = &variant_rows[top_ci];
        let p_reach = report_target.map(|_| cand_hit_rates[top_ci]);
        let best_choices = if has_variants && !vrow.forced.is_empty() {
            vrow.forced.clone()
        } else {
            Vec::new()
        };
        action_stats.push(ActionStats {
            action: a,
            mean: vrow.mean,
            rollouts: vrow.rollouts,
            p_reach,
            objective_value: vrow.objective_value,
            best_choices,
            samples: vrow.samples.clone(),
            traces: cand_traces[top_ci].clone(),
        });
    }

    let best_action = action_stats
        .iter()
        .max_by(|a, b| {
            a.objective_value
                .total_cmp(&b.objective_value)
                .then_with(|| a.mean.total_cmp(&b.mean))
                .then_with(|| a.rollouts.cmp(&b.rollouts))
        })
        .map(|a| a.action)
        .unwrap_or(acts[0]);

    SearchResult {
        objective: cfg.objective,
        best_action,
        total_rollouts,
        actions: action_stats,
        variants: if has_variants {
            variant_rows
        } else {
            Vec::new()
        },
    }
}

#[cfg(test)]
mod intra_turn_unit_tests {
    use super::*;
    use crate::engine::new_state;
    use gk_rules::{CardFlag, CardRule, CardType, Cost, TriggerData, load_cards, load_drinks};
    use std::path::PathBuf;

    fn rules_dir() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules")
    }

    #[test]
    fn probe_classifies_deterministic_vs_chance_boundaries_accurately() {
        let dir = rules_dir();
        let cards = load_cards(&dir).expect("load cards");
        let drinks = load_drinks(&dir).expect("load drinks");

        let deck = vec![
            cards["国民的アイドル+"].clone(),
            cards["大胆不敵+"].clone(),
            cards["スリリング+"].clone(),
            cards["シュプレヒコール+"].clone(),
            cards["至高のエンタメ+"].clone(),
            cards["ハイタッチ+"].clone(),
            cards["静かな意志+"].clone(),
            cards["アピールの基本"].clone(),
        ];
        let mut rng = Rng::seed_from_u64(1);
        let mut s = new_state(&deck, &[2.0, 2.0, 3.0, 4.0], 40, &mut rng, None, Some(&cards), false);
        s.hand.clear();
        s.deck.clear();
        s.discard.clear();
        s.hand.extend_from_slice(&[0, 1, 2, 3, 4]);
        s.deck.extend_from_slice(&[5, 6, 7]);
        s.good = 3;
        s.focus = 3;
        s.plays_left = 1;
        s.set_drinks(&[
            drinks["アイスコーヒー"].clone(),
            drinks["初星スペシャル青汁"].clone(),
            drinks["ミックススムージー"].clone(),
            drinks["センブリソーダ"].clone(),
            drinks["厳選初星マキアート"].clone(),
        ]);

        // Deterministic actions: is_chance == false
        let (s_coffee, ch_coffee) = probe_intra_turn_step(&s, Action::Drink(0), &[]);
        assert!(!ch_coffee && !s_coffee.turn_over && s_coffee.focus == 6);

        let (s_macchiato, ch_macchiato) = probe_intra_turn_step(&s, Action::Drink(4), &[]);
        assert!(!ch_macchiato && !s_macchiato.turn_over);

        let (s_idol, ch_idol) = probe_intra_turn_step(&s, Action::Play(0), &[]);
        assert!(!ch_idol && !s_idol.turn_over && s_idol.plays_left == 1);

        // 大胆不敵+ has gen_sleepy to random deck index (does NOT change hand or current-turn playability)
        let (s_bold, ch_bold) = probe_intra_turn_step(&s, Action::Play(1), &[]);
        assert!(!ch_bold && !s_bold.turn_over && s_bold.plays_left == 1);

        // Base シュプレヒコール+ has extra_play, no draw -> deterministic
        let (s_call, ch_call) = probe_intra_turn_step(&s, Action::Play(3), &[]);
        assert!(!ch_call && !s_call.turn_over && s_call.plays_left == 1);

        // 至高のエンタメ+ has delayed next-turn draw -> NOT a current-turn chance boundary
        let (s_ent, ch_ent) = probe_intra_turn_step(&s, Action::Play(4), &[]);
        assert!(!ch_ent && s_ent.turn_over);

        // Stochastic / chance-boundary actions: is_chance == true
        let (_, ch_aojiru) = probe_intra_turn_step(&s, Action::Drink(1), &[]);
        assert!(ch_aojiru, "初星スペシャル青汁 must be a chance boundary");

        let (_, ch_swap) = probe_intra_turn_step(&s, Action::Drink(2), &[]);
        assert!(ch_swap, "ミックススムージー (replace_hand) must be a chance boundary");

        let (_, ch_soda) = probe_intra_turn_step(&s, Action::Drink(3), &[]);
        assert!(ch_soda, "センブリソーダ (draw 2) must be a chance boundary");

        let (_, ch_thrill) = probe_intra_turn_step(&s, Action::Play(2), &[]);
        assert!(ch_thrill, "スリリング+ (draw 1) must be a chance boundary");

        // Trigger-induced draw on active card use must also be caught via fired_log
        let mut s_trig = s.clone();
        s_trig.triggers.push(crate::state::TriggerEntry {
            id: 999,
            trigger: Arc::new(TriggerData {
                event: TriggerEvent::Use,
                then: vec![Effect::Draw { n: 1 }],
                filter: "active".to_string(),
                n: 0,
                limit: None,
                turns: None,
                cond: None,
                until: None,
                direct: false,
            }),
            left: None,
            expiry: None,
            count: 0,
            owner: None,
            per_turn: None,
            fired_this_turn: 0,
            replay_self: false,
        });
        let (_, ch_call_draw) = probe_intra_turn_step(&s_trig, Action::Play(3), &[]);
        assert!(
            ch_call_draw,
            "シュプレヒコール+ triggering an active-use Draw must stop at chance boundary"
        );
    }

    #[test]
    fn expand_stops_at_chance_boundaries_and_deduplicates_transpositions() {
        let dir = rules_dir();
        let cards = load_cards(&dir).expect("load cards");
        let drinks = load_drinks(&dir).expect("load drinks");

        let deck = vec![
            cards["至高のエンタメ+"].clone(),
            cards["ハイタッチ+"].clone(),
            cards["スリリング+"].clone(),
            cards["アピールの基本"].clone(),
            cards["アピールの基本"].clone(),
        ];
        let mut rng = Rng::seed_from_u64(7);
        let mut s = new_state(&deck, &[2.0, 2.0, 3.0, 4.0], 40, &mut rng, None, Some(&cards), false);
        s.hand.clear();
        s.deck.clear();
        s.discard.clear();
        s.hand.extend_from_slice(&[0, 1, 2]);
        s.deck.extend_from_slice(&[3, 4]);
        s.focus = 0; // 至高のエンタメ+ (costs focus 2) unplayable until アイスコーヒー is drunk!
        s.plays_left = 1;
        s.set_drinks(&[
            drinks["アイスコーヒー"].clone(),
            drinks["ビタミンドリンク"].clone(),
            drinks["初星スペシャル青汁"].clone(),
            drinks["ミックススムージー"].clone(),
        ]);

        let acts = legal_actions(&s);
        let cfg = SearchConfig {
            intra_turn_expand: true,
            ..Default::default()
        };
        let w = weights_for(&s);
        let cands = expand_intra_turn_candidates(&s, &acts, &cfg, &w, None, None, None);

        // Chance-boundary root actions must produce exactly 1 unexpanded candidate with ended_at_chance=true
        for chance_act in [Action::Drink(2), Action::Drink(3), Action::Play(2)] {
            let mine: Vec<&Candidate> = cands.iter().filter(|c| c.action == chance_act).collect();
            assert_eq!(
                mine.len(),
                1,
                "chance root action {chance_act:?} must not expand statically"
            );
            assert!(mine[0].follow_ups.is_empty());
            assert!(mine[0].ended_at_chance);
        }

        // アイスコーヒー (Drink(0)) must expand to include paired sequence Drink(0) -> Play(0) (至高のエンタメ+)
        let coffee_cands: Vec<&Candidate> =
            cands.iter().filter(|c| c.action == Action::Drink(0)).collect();
        assert!(
            coffee_cands
                .iter()
                .any(|c| c.follow_ups.len() == 1 && c.follow_ups[0].action == Action::Play(0)),
            "expected (drink:アイスコーヒー -> 至高のエンタメ+) in expanded candidates"
        );
        // And Drink(0) -> スリリング+ must stop at depth 2 with ended_at_chance = true
        let coffee_thrill: Vec<&Candidate> = coffee_cands
            .iter()
            .copied()
            .filter(|c| c.follow_ups.len() == 1 && c.follow_ups[0].action == Action::Play(2))
            .collect();
        assert_eq!(coffee_thrill.len(), 1);
        assert!(coffee_thrill[0].ended_at_chance);

        // Bounded depth & total candidate cap on an extreme 3-drink + 4 extra-play hand
        let extra_card = |name: &str, focus: f64| -> Card {
            CardRule {
                plan: "センス".to_string(),
                card_type: CardType::Mental,
                rarity: "SR".to_string(),
                upgraded: true,
                cost: Cost {
                    stamina: 0,
                    direct: false,
                    resources: BTreeMap::new(),
                },
                flags: vec![CardFlag::Once],
                use_if: Vec::new(),
                rules: vec![
                    Effect::Gain {
                        res: Resource::Focus,
                        amount: focus,
                        mot_mult: 1.0,
                        fixed: false,
                        per_used: None,
                        turns: None,
                    },
                    Effect::ExtraPlay { n: 1 },
                ],
                ..Default::default()
            }
            .to_card(name)
        };
        let big_deck = vec![
            extra_card("ep1+", 1.0),
            extra_card("ep2+", 2.0),
            extra_card("ep3+", 3.0),
            extra_card("ep4+", 4.0),
            cards["ハイタッチ+"].clone(),
        ];
        let mut s_big = new_state(&big_deck, &[2.0, 3.0], 40, &mut rng, None, Some(&cards), false);
        s_big.hand.clear();
        s_big.deck.clear();
        s_big.hand.extend_from_slice(&[0, 1, 2, 3, 4]);
        s_big.plays_left = 1;
        s_big.set_drinks(&[
            drinks["アイスコーヒー"].clone(),
            drinks["ビタミンドリンク"].clone(),
            drinks["烏龍茶"].clone(),
        ]);
        let big_acts = legal_actions(&s_big);
        let big_cands = expand_intra_turn_candidates(&s_big, &big_acts, &cfg, &w, None, None, None);
        assert!(
            big_cands.len() <= INTRA_TURN_MAX_CANDS,
            "expanded candidates {} exceeded cap {}",
            big_cands.len(),
            INTRA_TURN_MAX_CANDS
        );
        for c in &big_cands {
            assert!(
                1 + c.follow_ups.len() <= INTRA_TURN_MAX_DEPTH,
                "sequence length exceeded max depth"
            );
        }
        // Every legal root action remains represented
        for &a in &big_acts {
            assert!(big_cands.iter().any(|c| c.action == a));
        }
    }

    #[test]
    fn should_use_heuristic_for_state_targets_logic_and_sense_decks() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let mut rng = Rng::seed_from_u64(42);

        let mk = |names: &[&str], rng: &mut Rng| {
            let deck: Vec<Card> = names.iter().map(|&n| cards[n].clone()).collect();
            new_state(&deck, &[3.0; 6], 30, rng, None, Some(&cards), true)
        };

        // Logic Impression (好印象) deck -> true
        let imp_state = mk(
            &[
                "笑顔の基本",
                "セリフの基本",
                "ファンサの基本",
                "目線の基本",
                "もう怖くないから",
                "ラブリーウインク+",
            ],
            &mut rng,
        );
        assert_eq!(plan_of(&imp_state), "ロジック");
        assert_eq!(
            infer_logic_specialty_for_state(&imp_state),
            LogicSpecialty::Impression
        );
        assert!(should_use_heuristic_for_state(&imp_state));

        // Logic Motivation (やる気) deck -> true (Wave 42A)
        let mot_state = mk(
            &[
                "笑顔の基本",
                "セリフの基本",
                "イメトレ+",
                "元気な挨拶+",
                "ハートの合図+",
            ],
            &mut rng,
        );
        assert_eq!(plan_of(&mot_state), "ロジック");
        assert_eq!(
            infer_logic_specialty_for_state(&mot_state),
            LogicSpecialty::Motivation
        );
        assert!(should_use_heuristic_for_state(&mot_state));

        // Logic basic-only (Mixed) deck -> true (Wave 42A)
        let mixed_state = mk(&["笑顔の基本", "セリフの基本", "ファンサの基本"], &mut rng);
        assert_eq!(plan_of(&mixed_state), "ロジック");
        assert_eq!(
            infer_logic_specialty_for_state(&mixed_state),
            LogicSpecialty::Mixed
        );
        assert!(should_use_heuristic_for_state(&mixed_state));

        // Logic Motivation per_used Genki signature (おっきなおにぎり) -> Motivation, true
        let riceball_state = mk(
            &[
                "笑顔の基本",
                "セリフの基本",
                "ファンサの基本",
                "目線の基本",
                "おっきなおにぎり",
            ],
            &mut rng,
        );
        assert_eq!(
            infer_logic_specialty_for_state(&riceball_state),
            LogicSpecialty::Motivation
        );
        assert!(should_use_heuristic_for_state(&riceball_state));

        // Logic Impression card with per_used Genki + Impression (つかみ取った未来) -> Impression, true
        let starmine_state = mk(
            &["笑顔の基本", "セリフの基本", "つかみ取った未来"],
            &mut rng,
        );
        assert_eq!(
            infer_logic_specialty_for_state(&starmine_state),
            LogicSpecialty::Impression
        );
        assert!(should_use_heuristic_for_state(&starmine_state));

        // Sense deck -> true (Wave 54A)
        let sense_state = mk(
            &[
                "表情の基本",
                "リアクションの基本",
                "ステージングの基本",
                "魅惑の視線",
                "国民的アイドル",
            ],
            &mut rng,
        );
        assert_eq!(plan_of(&sense_state), "センス");
        assert!(should_use_heuristic_for_state(&sense_state));

        // Anomaly deck -> false
        let anomaly_cards: Vec<Card> = cards
            .values()
            .filter(|c| c.plan == "アノマリー" && !c.unique)
            .take(5)
            .cloned()
            .collect();
        let anomaly_state = new_state(&anomaly_cards, &[3.0; 6], 30, &mut rng, None, Some(&cards), true);
        assert_eq!(plan_of(&anomaly_state), "アノマリー");
        assert!(!should_use_heuristic_for_state(&anomaly_state));
    }

    #[test]
    fn nested2_evaluate_determinism_and_worker_invariance() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let mut rng = Rng::seed_from_u64(101);
        let deck_names = [
            "笑顔の基本",
            "セリフの基本",
            "ファンサの基本",
            "目線の基本",
            "ラブリーウインク+",
            "イメトレ+",
            "元気な挨拶+",
            "ハートの合図+",
        ];
        let deck: Vec<Card> = deck_names.iter().map(|&n| cards[n].clone()).collect();
        let s = new_state(&deck, &[2.0, 2.5, 3.0, 4.0], 30, &mut rng, None, Some(&cards), true);
        assert!(legal_actions(&s).len() > 1);

        let cfg1 = Nested2Config {
            worlds: 8,
            leaf_rollouts: 3,
            workers: 1,
            seed: 4242,
            ..Default::default()
        };
        let cfg1_repeat = cfg1.clone();
        let cfg4 = Nested2Config {
            workers: 4,
            ..cfg1.clone()
        };

        let r1 = nested2_evaluate(&s, &cfg1, None);
        let r1_rep = nested2_evaluate(&s, &cfg1_repeat, None);
        let r4 = nested2_evaluate(&s, &cfg4, None);

        assert_eq!(r1.best_action, r1_rep.best_action);
        assert_eq!(r1.best_action, r4.best_action);
        assert_eq!(r1.total_rollouts, r1_rep.total_rollouts);
        assert_eq!(r1.total_rollouts, r4.total_rollouts);
        assert!(r1.total_rollouts > 0);
        for ((a, b), c) in r1
            .actions
            .iter()
            .zip(r1_rep.actions.iter())
            .zip(r4.actions.iter())
        {
            assert_eq!(a.action, b.action);
            assert_eq!(a.action, c.action);
            assert_eq!(a.rollouts, 8);
            assert_eq!(a.samples.len(), 8);
            assert_eq!(a.mean.to_bits(), b.mean.to_bits());
            assert_eq!(a.mean.to_bits(), c.mean.to_bits());
            assert_eq!(a.objective_value.to_bits(), c.objective_value.to_bits());
        }
    }

    #[test]
    fn nested2_evaluate_respects_battle_utility() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let drinks = load_drinks(&rules_dir()).expect("load drinks");
        let mut rng = Rng::seed_from_u64(77);
        let deck_names = [
            "笑顔の基本",
            "セリフの基本",
            "ファンサの基本",
            "ラブリーウインク+",
            "元気な挨拶+",
        ];
        let deck: Vec<Card> = deck_names.iter().map(|&n| cards[n].clone()).collect();
        let mut s = new_state(&deck, &[3.0, 4.0], 30, &mut rng, None, Some(&cards), true);
        s.set_drinks(&[drinks["ビタミンドリンク"].clone()]);
        let util = BattleUtility {
            score_curve: crate::state::ScoreCurve::legend_final(),
            hp_weight: 2.5,
            drink_weight: 500.0,
            drink_values: None,
            clear_bonus: 0.0,
            lesson_eval: None,
        };
        s.set_utility(Some(util.clone()));

        let cfg = Nested2Config {
            worlds: 6,
            leaf_rollouts: 2,
            workers: 2,
            seed: 99,
            ..Default::default()
        };
        let res_u = nested2_evaluate(&s, &cfg, None);

        let mut s_raw = s.clone();
        s_raw.set_utility(None);
        let res_raw = nested2_evaluate(&s_raw, &cfg, None);

        // Under legend_final + hp_weight + drink_weight, utility means differ strictly from raw score means.
        let rest_u = res_u.action(Action::Rest).expect("rest action");
        let rest_raw = res_raw.action(Action::Rest).expect("rest action");
        assert!(
            (rest_u.mean - rest_raw.mean).abs() > 10.0,
            "expected BattleUtility to transform nested2 means: util={} raw={}",
            rest_u.mean,
            rest_raw.mean
        );
        assert_eq!(rest_u.objective_value, rest_u.mean);
    }

    #[test]
    fn nested2_evaluate_single_action_and_terminal_turn() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let mut rng = Rng::seed_from_u64(5);
        let deck = vec![cards["笑顔の基本"].clone(), cards["セリフの基本"].clone()];

        // Single-action fast path: empty hand -> only Action::Rest is legal.
        let mut s_single = new_state(&deck, &[2.0, 2.0], 30, &mut rng, None, Some(&cards), false);
        s_single.hand.clear();
        assert_eq!(legal_actions(&s_single), vec![Action::Rest]);
        let r_single = nested2_evaluate(&s_single, &Nested2Config::default(), None);
        assert_eq!(r_single.best_action, Action::Rest);
        assert_eq!(r_single.total_rollouts, 0);
        assert_eq!(r_single.actions.len(), 1);
        assert_eq!(r_single.actions[0].rollouts, 0);

        // Terminal-turn edge case: final turn where every play ends the battle at ply 1.
        let mut s_term = new_state(&deck, &[5.0], 30, &mut rng, None, Some(&cards), false);
        s_term.hand.clear();
        s_term.hand.extend_from_slice(&[0, 1]);
        s_term.deck.clear();
        s_term.plays_left = 1;
        let cfg = Nested2Config {
            worlds: 4,
            leaf_rollouts: 3,
            workers: 2,
            seed: 123,
            ..Default::default()
        };
        let r_term = nested2_evaluate(&s_term, &cfg, None);
        assert!(r_term.total_rollouts > 0);
        // Playing a scoring card must beat Rest on the final turn.
        assert_ne!(r_term.best_action, Action::Rest);
        // Every action's mean equals its exact terminal score.
        let rest_row = r_term.action(Action::Rest).expect("rest");
        assert!((rest_row.mean - s_term.score as f64).abs() < 1e-9);
    }

    #[test]
    fn nested2_evaluate_non_clairvoyant_ply2_reshuffles_hidden_deck() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let mut rng = Rng::seed_from_u64(2026);
        // Build a 3-turn state with a diverse hidden deck (`known == 0`) where ply 2 draws
        // into turn 3 from the hidden draw pile. If ply 2 were clairvoyant (reusing world 1's
        // fixed deck order without fresh reshuffles), R2=1 and R2=8 would produce identical
        // leaf averages under deterministic Heuristic rollouts.
        let deck_names = [
            "笑顔の基本",
            "セリフの基本",
            "ファンサの基本",
            "目線の基本",
            "ラブリーウインク+",
            "イメトレ+",
            "元気な挨拶+",
            "ハートの合図+",
            "届いて！+",
            "みんな大好き+",
        ];
        let deck: Vec<Card> = deck_names.iter().map(|&n| cards[n].clone()).collect();
        let mut s = new_state(&deck, &[1.5, 2.0, 3.0, 5.0], 35, &mut rng, None, Some(&cards), true);
        s.known = 0;

        let r_one = nested2_evaluate(
            &s,
            &Nested2Config {
                worlds: 4,
                leaf_rollouts: 1,
                workers: 1,
                seed: 777,
                ..Default::default()
            },
            None,
        );
        let r_eight = nested2_evaluate(
            &s,
            &Nested2Config {
                worlds: 4,
                leaf_rollouts: 8,
                workers: 1,
                seed: 777,
                ..Default::default()
            },
            None,
        );

        assert!(r_eight.total_rollouts > r_one.total_rollouts);
        let any_diff = r_one
            .actions
            .iter()
            .zip(r_eight.actions.iter())
            .any(|(a, b)| (a.mean - b.mean).abs() > 1e-6);
        assert!(
            any_diff,
            "expected freshly re-shuffled ply-2 leaf rollouts (R2=8 vs R2=1) to differ on hidden deck"
        );
    }

    #[test]
    fn nested2_two_stage_determinism_worker_invariance_and_early_exit() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let mut rng = Rng::seed_from_u64(303);
        let deck_names = [
            "笑顔の基本",
            "セリフの基本",
            "ファンサの基本",
            "目線の基本",
            "ラブリーウインク+",
            "イメトレ+",
            "元気な挨拶+",
            "ハートの合図+",
        ];
        let deck: Vec<Card> = deck_names.iter().map(|&n| cards[n].clone()).collect();
        let s = new_state(&deck, &[2.0, 2.5, 3.0, 4.0], 30, &mut rng, None, Some(&cards), true);
        assert!(legal_actions(&s).len() > 2);

        let cfg1 = Nested2Config {
            worlds: 8,
            leaf_rollouts: 2,
            stage1_rollouts: 48,
            top_k: 2,
            stage1_z: RACE_Z,
            workers: 1,
            seed: 9001,
            ..Default::default()
        };
        let cfg4 = Nested2Config {
            workers: 4,
            ..cfg1.clone()
        };

        let r1 = nested2_evaluate(&s, &cfg1, None);
        let r4 = nested2_evaluate(&s, &cfg4, None);
        assert_eq!(r1.best_action, r4.best_action);
        assert_eq!(r1.total_rollouts, r4.total_rollouts);
        for (a, b) in r1.actions.iter().zip(r4.actions.iter()) {
            assert_eq!(a.action, b.action);
            assert_eq!(a.rollouts, b.rollouts);
            assert_eq!(a.mean.to_bits(), b.mean.to_bits());
            assert_eq!(a.objective_value.to_bits(), b.objective_value.to_bits());
        }

        // Terminal-turn clear winner: Stage 1 eliminates Rest immediately without entering Stage 2.
        let mut s_clear = new_state(
            &[cards["元気な挨拶+"].clone(), cards["笑顔の基本"].clone()],
            &[5.0],
            30,
            &mut rng,
            None,
            Some(&cards),
            false,
        );
        s_clear.hand.clear();
        s_clear.hand.push(0);
        s_clear.deck.clear();
        s_clear.genki = 20;
        s_clear.plays_left = 1;
        let r_clear = nested2_evaluate(
            &s_clear,
            &Nested2Config {
                worlds: 32,
                leaf_rollouts: 4,
                stage1_rollouts: 64,
                top_k: 3,
                stage1_z: RACE_Z,
                workers: 2,
                seed: 17,
                ..Default::default()
            },
            None,
        );
        assert_ne!(r_clear.best_action, Action::Rest);
        // Stage 1 early-exited at 1 batch (8 worlds * 2 actions = 16 rollouts), skipping Stage 2.
        assert!(
            r_clear.total_rollouts <= 32,
            "expected Stage-1 early exit without Stage 2, got {} rollouts",
            r_clear.total_rollouts
        );
    }

    #[test]
    fn plan_weights_partial_serde_defaults_and_rejects_unknown_fields() {
        let empty: PlanWeights = serde_json::from_str("{}").expect("empty object uses defaults");
        assert_eq!(empty, PlanWeights::default());
        assert_eq!(empty.imp, 1.0);
        assert_eq!(empty.focus_h, 6);
        assert_eq!(empty.imp_rate, 0.5);

        let partial: PlanWeights =
            serde_json::from_str(r#"{"focus": 9.5, "timed": true}"#).expect("partial object");
        assert_eq!(partial.focus, 9.5);
        assert!(partial.timed);
        assert_eq!(partial.imp, PlanWeights::default().imp);
        assert_eq!(partial.good, PlanWeights::default().good);

        let sense_json = serde_json::to_string(&PlanWeights::sense()).unwrap();
        let sense_rt: PlanWeights = serde_json::from_str(&sense_json).unwrap();
        assert_eq!(sense_rt, PlanWeights::sense());

        let logic_json = serde_json::to_string(&PlanWeights::logic()).unwrap();
        let logic_rt: PlanWeights = serde_json::from_str(&logic_json).unwrap();
        assert_eq!(logic_rt, PlanWeights::logic());

        let unknown: Result<PlanWeights, _> = serde_json::from_str(r#"{"bogus_weight": 1.0}"#);
        assert!(unknown.is_err(), "unknown PlanWeights field must fail closed");
    }

    #[test]
    fn battle_policy_mode_serde_and_resolve_use_heuristic() {
        assert_eq!(BattlePolicyMode::default(), BattlePolicyMode::Auto);
        for (raw, expected) in [
            ("\"auto\"", BattlePolicyMode::Auto),
            ("\"heuristic\"", BattlePolicyMode::Heuristic),
            ("\"distilled\"", BattlePolicyMode::Distilled),
        ] {
            let parsed: BattlePolicyMode = serde_json::from_str(raw).unwrap();
            assert_eq!(parsed, expected);
            assert_eq!(serde_json::to_string(&parsed).unwrap(), raw);
        }
        assert!(serde_json::from_str::<BattlePolicyMode>("\"unknown\"").is_err());

        assert!(!resolve_use_heuristic(BattlePolicyMode::Auto, false));
        assert!(resolve_use_heuristic(BattlePolicyMode::Auto, true));
        assert!(resolve_use_heuristic(BattlePolicyMode::Heuristic, false));
        assert!(resolve_use_heuristic(BattlePolicyMode::Heuristic, true));
        assert!(!resolve_use_heuristic(BattlePolicyMode::Distilled, false));
        assert!(!resolve_use_heuristic(BattlePolicyMode::Distilled, true));
    }

    #[test]
    fn weights_for_with_base_preserves_deck_profile_scaling() {
        let cards = load_cards(&rules_dir()).expect("load cards");
        let mut rng = Rng::seed_from_u64(404);
        let deck_names = [
            "笑顔の基本",
            "セリフの基本",
            "ラブリーウインク+",
            "イメトレ+",
            "ハートの合図+",
        ];
        let deck: Vec<Card> = deck_names.iter().map(|&n| cards[n].clone()).collect();
        let s = new_state(&deck, &[2.0, 2.5, 3.0, 4.0], 30, &mut rng, None, Some(&cards), true);
        let base_logic = PlanWeights::for_plan("ロジック");
        let w_default = weights_for(&s);
        let w_same = weights_for_with_base(&s, base_logic);
        assert_eq!(w_default, w_same);

        let mut doubled = base_logic;
        doubled.imp *= 2.0;
        let w_doubled = weights_for_with_base(&s, doubled);
        assert!(
            (w_doubled.imp - 2.0 * w_default.imp).abs() < 1e-9,
            "expected proportional imp scaling: {} vs {}",
            w_doubled.imp,
            w_default.imp
        );
    }
}
