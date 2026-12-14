use std::collections::BTreeMap;
use std::sync::Arc;

use gk_rules::{Card, CardType, Drink, Effect, Resource, StanceKind, TriggerData, TriggerEvent, TurnType};
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;

use crate::pool::{CardId, CardPool};

pub const REST: i32 = -1;
pub const DRINK_BASE: i32 = -2;
pub const HAND_MAX: usize = 5;
pub const DRAW_PER_TURN: usize = 3;
pub const REST_HEAL: i32 = 2;

pub const GOOD_MULT: f64 = 1.5;
pub const PERFECT_PER_TURN: f64 = 0.1;
pub const HALF_COST_MULT: f64 = 0.5;
pub const DOUBLE_COST_MULT: f64 = 2.0;
pub const FULLPOWER_AT: i32 = 10;
pub const BAD_MULT: f64 = 0.667;
pub const ANXIETY_MULT: f64 = 0.667;

pub const WHIM_COSTS: [i32; 18] = [1, 2, 3, 4, 5, 6, 7, 7, 8, 8, 9, 9, 10, 11, 12, 13, 14, 15];

/// Per-card instance modifiers `(param, times, cost, genki)`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Hash)]
pub struct CardMods {
    pub param: i32,
    pub times: i32,
    pub cost: i32,
    pub genki: i32,
}

/// Active action in a battle turn: play a hand card instance, use a P-drink slot, or rest (skip).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Action {
    Play(usize),
    Rest,
    Drink(usize),
}

impl Action {
    pub fn to_i32(self) -> i32 {
        match self {
            Action::Play(inst) => inst as i32,
            Action::Rest => REST,
            Action::Drink(slot) => DRINK_BASE - slot as i32,
        }
    }

    pub fn from_i32(v: i32) -> Self {
        if v == REST {
            Action::Rest
        } else if v <= DRINK_BASE {
            Action::Drink((DRINK_BASE - v) as usize)
        } else {
            Action::Play(v as usize)
        }
    }
}

/// メタモルフォーゼ phase (氷渡香名江).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum MetaPhase {
    #[default]
    None = 0,
    Prep = 1,
    Show = 2,
}

impl MetaPhase {
    pub fn score_mult(self) -> f64 {
        match self {
            MetaPhase::None => 1.0,
            MetaPhase::Prep => 0.75,
            MetaPhase::Show => 1.25,
        }
    }

    pub fn gain_delta(self) -> f64 {
        match self {
            MetaPhase::None => 0.0,
            MetaPhase::Prep => 1.0,
            MetaPhase::Show => -1.0,
        }
    }
}

/// Fixed-slot turn-duration statuses (`_TURN_BUFFS` in `sim.py`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(usize)]
pub enum TurnBuff {
    HalfCost = 0,
    DoubleCost = 1,
    NoGenki = 2,
    NoHeal = 3,
    StanceLock = 4,
    Pride = 5,
    EnthusiasmExtend = 6,
    NoActive = 7,
    NoMental = 8,
    NoCard = 9,
    Bad = 10,
    Anxiety = 11,
    Whim = 12,
    Slump = 13,
    ResCostUp = 14,
}

pub const TURN_BUFF_COUNT: usize = 15;

impl TurnBuff {
    pub fn from_name(s: &str) -> Option<Self> {
        Some(match s {
            "half_cost" => TurnBuff::HalfCost,
            "double_cost" => TurnBuff::DoubleCost,
            "no_genki" => TurnBuff::NoGenki,
            "no_heal" => TurnBuff::NoHeal,
            "stance_lock" => TurnBuff::StanceLock,
            "pride" => TurnBuff::Pride,
            "enthusiasm_extend" => TurnBuff::EnthusiasmExtend,
            "no_active" => TurnBuff::NoActive,
            "no_mental" => TurnBuff::NoMental,
            "no_card" => TurnBuff::NoCard,
            "bad" => TurnBuff::Bad,
            "anxiety" => TurnBuff::Anxiety,
            "whim" => TurnBuff::Whim,
            "slump" => TurnBuff::Slump,
            "res_cost_up" => TurnBuff::ResCostUp,
            _ => return None,
        })
    }

    pub fn as_str(self) -> &'static str {
        match self {
            TurnBuff::HalfCost => "half_cost",
            TurnBuff::DoubleCost => "double_cost",
            TurnBuff::NoGenki => "no_genki",
            TurnBuff::NoHeal => "no_heal",
            TurnBuff::StanceLock => "stance_lock",
            TurnBuff::Pride => "pride",
            TurnBuff::EnthusiasmExtend => "enthusiasm_extend",
            TurnBuff::NoActive => "no_active",
            TurnBuff::NoMental => "no_mental",
            TurnBuff::NoCard => "no_card",
            TurnBuff::Bad => "bad",
            TurnBuff::Anxiety => "anxiety",
            TurnBuff::Whim => "whim",
            TurnBuff::Slump => "slump",
            TurnBuff::ResCostUp => "res_cost_up",
        }
    }
}

/// Returns true if a buff kind string is treated as a debuff for `debuff_immune`.
pub fn is_debuff_kind(kind: &str) -> bool {
    matches!(
        kind,
        "score_down"
            | "bad"
            | "anxiety"
            | "double_cost"
            | "res_cost_up"
            | "no_genki"
            | "no_heal"
            | "whim"
            | "slump"
            | "timid"
            | "nervous"
            | "hand_down"
            | "no_active"
            | "no_mental"
            | "no_card"
            | "cost_add"
    ) || kind.starts_with("no_tag:")
}

/// Typed key for stackable percentage / additive buffs (`State.pct` in `sim.py`).
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub enum PctKind {
    ScoreBoost,
    ScoreDown,
    ImpressionExtra,
    Timid,
    Nervous,
    HandDown,
    BoostFocus,
    BoostGood,
    BoostImpression,
    BoostFullpower,
    BoostEnthusiasm,
    Gain(Resource),
    Add(Resource),
    Other(String),
}

impl PctKind {
    pub fn from_name(kind: &str) -> Option<Self> {
        match kind {
            "score_boost" => Some(PctKind::ScoreBoost),
            "score_down" => Some(PctKind::ScoreDown),
            "impression_extra" => Some(PctKind::ImpressionExtra),
            "timid" => Some(PctKind::Timid),
            "nervous" => Some(PctKind::Nervous),
            "hand_down" => Some(PctKind::HandDown),
            "boost_focus" => Some(PctKind::BoostFocus),
            "boost_good" => Some(PctKind::BoostGood),
            "boost_impression" => Some(PctKind::BoostImpression),
            "boost_fullpower" => Some(PctKind::BoostFullpower),
            "boost_enthusiasm" => Some(PctKind::BoostEnthusiasm),
            _ => {
                if let Some(rest) = kind.strip_prefix("gain_") {
                    if let Some(r) = parse_resource(rest) {
                        return Some(PctKind::Gain(r));
                    }
                    return Some(PctKind::Other(kind.to_string()));
                }
                if let Some(rest) = kind.strip_prefix("add_") {
                    if let Some(r) = parse_resource(rest) {
                        return Some(PctKind::Add(r));
                    }
                    return Some(PctKind::Other(kind.to_string()));
                }
                if kind.starts_with("boost_") {
                    return Some(PctKind::Other(kind.to_string()));
                }
                None
            }
        }
    }

    pub fn to_name(&self) -> String {
        match self {
            PctKind::ScoreBoost => "score_boost".to_string(),
            PctKind::ScoreDown => "score_down".to_string(),
            PctKind::ImpressionExtra => "impression_extra".to_string(),
            PctKind::Timid => "timid".to_string(),
            PctKind::Nervous => "nervous".to_string(),
            PctKind::HandDown => "hand_down".to_string(),
            PctKind::BoostFocus => "boost_focus".to_string(),
            PctKind::BoostGood => "boost_good".to_string(),
            PctKind::BoostImpression => "boost_impression".to_string(),
            PctKind::BoostFullpower => "boost_fullpower".to_string(),
            PctKind::BoostEnthusiasm => "boost_enthusiasm".to_string(),
            PctKind::Gain(r) => format!("gain_{}", r.as_str()),
            PctKind::Add(r) => format!("add_{}", r.as_str()),
            PctKind::Other(s) => s.clone(),
        }
    }
}

pub fn parse_resource(s: &str) -> Option<Resource> {
    Some(match s {
        "genki" => Resource::Genki,
        "impression" => Resource::Impression,
        "focus" => Resource::Focus,
        "motivation" => Resource::Motivation,
        "good" => Resource::Good,
        "perfect" => Resource::Perfect,
        "fullpower" => Resource::Fullpower,
        "stamina" => Resource::Stamina,
        "enthusiasm" => Resource::Enthusiasm,
        _ => return None,
    })
}

/// One stack of a percentage / additive buff (`s.pct[key]` element in `sim.py`).
#[derive(Debug, Clone, PartialEq)]
pub struct PctEntry {
    pub kind: PctKind,
    pub value: f64,
    pub turns: Option<i32>,
    /// True when gained during the active turn (not turn-start phase), so skipped at this turn's tick.
    pub fresh: bool,
}

/// Pending `RepeatNext` entry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RepeatEntry {
    pub n: i32,
    pub active_only: bool,
    pub uses: i32,
    pub turns: Option<i32>,
}

/// Scheduled delayed effect batch.
#[derive(Debug, Clone, PartialEq)]
pub struct DelayedEntry {
    pub at_turn: usize,
    pub at_end: bool,
    pub effects: Arc<[Effect]>,
}

/// Active trigger installed on state.
#[derive(Debug, Clone, PartialEq)]
pub struct TriggerEntry {
    pub id: u64,
    pub trigger: Arc<TriggerData>,
    pub left: Option<i32>,
    pub expiry: Option<usize>,
    pub count: i32,
    pub owner: Option<usize>,
    pub per_turn: Option<i32>,
    pub fired_this_turn: i32,
    pub replay_self: bool,
}

/// Ordered registrations with a conservative event mask. Expiration is processed
/// on *any* event, even when no registration listens for that hook.
#[derive(Debug, Clone)]
pub struct TriggerList {
    entries: Vec<TriggerEntry>,
    hooks: u32,
    earliest_expiry: usize,
}

impl Default for TriggerList {
    fn default() -> Self {
        Self {
            entries: Vec::new(),
            hooks: 0,
            earliest_expiry: usize::MAX,
        }
    }
}

impl TriggerList {
    #[inline]
    fn recompute_meta(&mut self) {
        let mut hooks = 0u32;
        let mut earliest = usize::MAX;
        for entry in &self.entries {
            hooks |= 1 << (entry.trigger.event as u32);
            if let Some(exp) = entry.expiry {
                if exp < earliest {
                    earliest = exp;
                }
            }
        }
        self.hooks = hooks;
        self.earliest_expiry = earliest;
    }

    pub fn push(&mut self, entry: TriggerEntry) {
        if self.entries.is_empty() {
            self.earliest_expiry = usize::MAX;
            self.hooks = 0;
        }
        self.hooks |= 1 << (entry.trigger.event as u32);
        self.earliest_expiry = self.earliest_expiry.min(entry.expiry.unwrap_or(usize::MAX));
        self.entries.push(entry);
    }

    pub fn clear(&mut self) {
        self.entries.clear();
        self.hooks = 0;
        self.earliest_expiry = usize::MAX;
    }

    pub fn remove(&mut self, pos: usize) -> TriggerEntry {
        let entry = self.entries.remove(pos);
        // Keep hooks and earliest_expiry exact so removing an expired or one-shot
        // trigger does not permanently disable the event mask for the rest of the battle.
        self.recompute_meta();
        entry
    }

    #[inline]
    pub(crate) fn listens(&self, event: TriggerEvent, turn: usize) -> bool {
        !self.entries.is_empty()
            && (self.hooks & (1 << (event as u32)) != 0 || turn > self.earliest_expiry)
    }

    /// Only counters may change through this view.
    #[inline]
    pub(crate) fn counters(&mut self) -> &mut [TriggerEntry] {
        &mut self.entries
    }

    #[inline]
    fn copy_from(&mut self, src: &Self) {
        self.hooks = src.hooks;
        self.earliest_expiry = src.earliest_expiry;
        self.entries.truncate(src.len());
        for (dst, entry) in self.entries.iter_mut().zip(src.iter()) {
            // The same registration usually survives many sibling actions.
            if !Arc::ptr_eq(&dst.trigger, &entry.trigger) {
                dst.trigger = Arc::clone(&entry.trigger);
            }
            let TriggerEntry { id, trigger: _, left, expiry, count, owner, per_turn,
                fired_this_turn, replay_self } = *entry;
            dst.id = id;
            dst.left = left;
            dst.expiry = expiry;
            dst.count = count;
            dst.owner = owner;
            dst.per_turn = per_turn;
            dst.fired_this_turn = fired_this_turn;
            dst.replay_self = replay_self;
        }
        if self.entries.len() < src.len() {
            self.entries.extend_from_slice(&src[self.len()..]);
        }
    }
}

impl std::ops::Deref for TriggerList {
    type Target = [TriggerEntry];

    fn deref(&self) -> &Self::Target {
        &self.entries
    }
}

/// Key identifying a choice-point option (`None` or `(card_name, mods)`).
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub enum OptionKey {
    None,
    Card { name: String, mods: CardMods },
}

/// One forced decision passed into `State.forced`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ForcedChoice {
    None,
    Exact(OptionKey),
    Name(String),
}

/// Logged decision from a choice point (`State.chosen`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChoiceRecord {
    pub kind: String,
    pub options: Vec<OptionKey>,
    pub chosen: OptionKey,
}

/// Optional attribution record of non-card effects that fired (used by offline fidelity/divergence tools).
#[derive(Debug, Clone, PartialEq)]
pub enum FiredRecord {
    Trigger {
        owner: Option<usize>,
        trigger: Arc<TriggerData>,
    },
    Delayed {
        at_turn: usize,
        at_end: bool,
        effects: Arc<[Effect]>,
    },
    ImpressionHit,
}

/// Bitmask flags for turn-based resources that were newly applied this turn (`s.fresh`).
pub const FRESH_GOOD: u8 = 1 << 0;
pub const FRESH_PERFECT: u8 = 1 << 1;
pub const FRESH_IMPRESSION: u8 = 1 << 2;

#[inline]
pub fn stance_index(kind: StanceKind) -> usize {
    match kind {
        StanceKind::Strength => 0,
        StanceKind::Preserve => 1,
        StanceKind::Fullpower => 2,
        StanceKind::Leisure => 3,
    }
}

#[inline]
pub fn stance_score_mult(stance: Option<StanceKind>, level: u8) -> f64 {
    match (stance, level) {
        (Some(StanceKind::Strength), 1) => 2.0,
        (Some(StanceKind::Strength), 2) => 2.5,
        (Some(StanceKind::Preserve), 1) => 0.5,
        (Some(StanceKind::Preserve), 2) => 0.25,
        (Some(StanceKind::Fullpower), 1) => 3.0,
        (Some(StanceKind::Leisure), 1) => 0.0,
        _ => 1.0,
    }
}

#[inline]
pub fn stance_cost_mult(stance: Option<StanceKind>, level: u8) -> f64 {
    match (stance, level) {
        (Some(StanceKind::Strength), 1 | 2) => 2.0,
        (Some(StanceKind::Preserve), 1) => 0.5,
        (Some(StanceKind::Preserve), 2) => 0.25,
        (Some(StanceKind::Leisure), 1) => 0.0,
        _ => 1.0,
    }
}

#[inline]
fn eval_segments_f64(segments: &[(i64, f64, f64)], score: f64) -> f64 {
    if segments.is_empty() {
        return score;
    }
    for &(upper, slope, intercept) in segments {
        if score <= upper as f64 {
            return slope * score + intercept;
        }
    }
    let &(_, slope, intercept) = segments.last().unwrap();
    slope * score + intercept
}

#[inline]
fn eval_segments_i64(segments: &[(i64, f64, f64)], score: i64) -> f64 {
    if segments.is_empty() {
        return score as f64;
    }
    for &(upper, slope, intercept) in segments {
        if score <= upper {
            return slope * score as f64 + intercept;
        }
    }
    let &(_, slope, intercept) = segments.last().unwrap();
    slope * score as f64 + intercept
}

/// Piecewise or linear score-to-評価値 curve used by [`BattleUtility`].
#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub enum ScoreCurve {
    #[default]
    Linear,
    Piecewise {
        segments: Vec<(i64, f64, f64)>,
        fail_score: i64,
        fail_slope: f64,
    },
}

impl ScoreCurve {
    /// Exact 定期公演『初』 レジェンド Midterm score curve (`0..=200k` diminishing returns).
    pub fn legend_midterm(fail_score: i64) -> Self {
        Self::Piecewise {
            segments: vec![
                (10_000, 0.11, 0.0),
                (20_000, 0.08, 300.0),
                (30_000, 0.05, 900.0),
                (40_000, 0.008, 2160.0),
                (50_000, 0.003, 2360.0),
                (60_000, 0.002, 2410.0),
                (200_000, 0.001, 2470.0),
                (i64::MAX, 0.0, 2670.0),
            ],
            fail_score,
            fail_slope: 0.22,
        }
    }

    /// Exact 定期公演『初』 レジェンド Final score curve (`0..=2M` diminishing returns).
    pub fn legend_final() -> Self {
        Self::Piecewise {
            segments: vec![
                (300_000, 0.015, 0.0),
                (500_000, 0.01, 1500.0),
                (600_000, 0.008, 2500.0),
                (2_000_000, 0.001, 6700.0),
                (i64::MAX, 0.0, 8700.0),
            ],
            fail_score: 0,
            fail_slope: 0.0,
        }
    }

    /// Evaluate `(curve_value, cleared)` at integer `score`.
    #[inline]
    pub fn eval_with_clear(&self, score: i64) -> (f64, bool) {
        match self {
            ScoreCurve::Linear => (score as f64, true),
            ScoreCurve::Piecewise {
                segments,
                fail_score,
                fail_slope,
            } => {
                if *fail_score > 0 && score < *fail_score {
                    return (fail_slope * score.max(0) as f64, false);
                }
                (eval_segments_i64(segments, score.max(0)), true)
            }
        }
    }

    /// Evaluate the score curve alone (without `clear_bonus`) at `score`.
    #[inline]
    pub fn eval(&self, score: i64) -> f64 {
        self.eval_with_clear(score).0
    }
}

/// One equipped support card's in-battle card upgrade (スキルカードサポート): each card entering
/// the hand rolls `rng(0..1000) < permil` for every support not yet spent this turn, in support
/// order; a success upgrades the card for this battle and spends the support for the turn.
/// `turn_type` limits it to turns of that type (`None` = any; the master's
/// `produceCardUpgradeLessonParameterType`). `key` identifies the support (e.g. a hash of its
/// id): a coupled [`crate::KeyedRng`] draws each roll from its own stream keyed by
/// `(seed, turn, reshuffle cycle, card identity, key)`, so adding or removing a support never
/// shifts the shuffles, draws or other supports' rolls (`ExamRng::support_roll`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct SupportUpgrade {
    pub permil: u32,
    pub turn_type: Option<TurnType>,
    #[serde(default)]
    pub key: u64,
}

/// Parameterized battle terminal utility accounting for score diminishing returns,
/// surviving HP value, unused P-drink carry-over value, and clear/rank bonus.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BattleUtility {
    pub hp_weight: f64,
    pub drink_weight: f64,
    /// Marginal next-exam value in raw lesson stat points by stable inventory slot.
    /// None keeps legacy score-tier objectives. Exams never consult this vector.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drink_values: Option<Vec<f64>>,
    pub score_curve: ScoreCurve,
    pub clear_bonus: f64,
}

impl Default for BattleUtility {
    fn default() -> Self {
        Self {
            hp_weight: 0.0,
            drink_weight: 0.0,
            drink_values: None,
            score_curve: ScoreCurve::Linear,
            clear_bonus: 0.0,
        }
    }
}

impl BattleUtility {
    #[inline]
    pub fn eval(&self, score: i64, end_hp: i32, rem_drinks: usize) -> f64 {
        let (curve_val, cleared) = self.score_curve.eval_with_clear(score);
        let bonus = if cleared { self.clear_bonus } else { 0.0 };
        curve_val
            + bonus
            + self.hp_weight * end_hp.max(0) as f64
            + self.drink_weight * rem_drinks as f64
    }

    /// Smooth monotone non-decreasing evaluation for interior search states.
    #[inline]
    pub fn eval_interior(&self, est_score: f64, eff_hp: i32, rem_drinks: usize) -> f64 {
        let score_val = match &self.score_curve {
            ScoreCurve::Linear => est_score + self.clear_bonus,
            ScoreCurve::Piecewise {
                segments,
                fail_score,
                fail_slope,
            } => {
                let s = est_score.max(0.0);
                if *fail_score > 0 && s < *fail_score as f64 {
                    let pass_at_thr =
                        eval_segments_f64(segments, *fail_score as f64) + self.clear_bonus;
                    // POLICY[BATTLE-15] Smooth below-threshold value for interior exam positions.
                    let eff_slope = (*fail_slope).min(pass_at_thr / (*fail_score as f64));
                    eff_slope * s
                } else {
                    eval_segments_f64(segments, s) + self.clear_bonus
                }
            }
        };
        score_val
            + self.hp_weight * eff_hp.max(0) as f64
            + self.drink_weight * rem_drinks as f64
    }
}

/// Bitmask flags tracking which non-scalar `State` fields were mutated by an engine step,
/// allowing sibling rollout states in `playout_with_policy` to restore only changed fields.
pub(crate) const DIRTY_CARDS: u16 = 1 << 0;
pub(crate) const DIRTY_MODS: u16 = 1 << 1;
pub(crate) const DIRTY_DECK: u16 = 1 << 2;
pub(crate) const DIRTY_HAND: u16 = 1 << 3;
pub(crate) const DIRTY_DISCARD: u16 = 1 << 4;
pub(crate) const DIRTY_REMOVED: u16 = 1 << 5;
pub(crate) const DIRTY_HELD: u16 = 1 << 6;
pub(crate) const DIRTY_MULTS: u16 = 1 << 7;
pub(crate) const DIRTY_PCT: u16 = 1 << 8;
pub(crate) const DIRTY_DELAYED: u16 = 1 << 9;
pub(crate) const DIRTY_TRIGGERS: u16 = 1 << 10;
pub(crate) const DIRTY_DRINKS: u16 = 1 << 11;
pub(crate) const DIRTY_COLD: u16 = 1 << 12;
pub(crate) const DIRTY_ALL: u16 = (1 << 13) - 1;

#[inline]
fn copy_smallvec_fast<A: smallvec::Array>(dst: &mut SmallVec<A>, src: &[A::Item])
where
    A::Item: Copy,
{
    let n = src.len();
    let dlen = dst.len();
    if n == dlen {
        if n > 0 {
            dst.copy_from_slice(src);
        }
    } else if n < dlen {
        dst.truncate(n);
        if n > 0 {
            dst.copy_from_slice(src);
        }
    } else {
        if dlen > 0 {
            dst[..dlen].copy_from_slice(&src[..dlen]);
        }
        let extra = &src[dlen..];
        if extra.len() <= 4 {
            for &x in extra {
                dst.push(x);
            }
        } else {
            dst.extend_from_slice(extra);
        }
    }
}

#[cold]
#[inline(never)]
fn clone_cold_fields(dst: &mut State, src: &State) {
    if !(dst.no_tag_buffs.is_empty() && src.no_tag_buffs.is_empty()) {
        dst.no_tag_buffs.clone_from(&src.no_tag_buffs);
    }
    if !(dst.debuff_order.is_empty() && src.debuff_order.is_empty()) {
        dst.debuff_order.clone_from(&src.debuff_order);
    }
    if !(dst.fresh_no_tag.is_empty() && src.fresh_no_tag.is_empty()) {
        dst.fresh_no_tag.clone_from(&src.fresh_no_tag);
    }
    if !(dst.repeat.is_empty() && src.repeat.is_empty()) {
        copy_smallvec_fast(&mut dst.repeat, &src.repeat);
    }
    if !(dst.next_cost_filter.is_empty() && src.next_cost_filter.is_empty()) {
        dst.next_cost_filter.clone_from(&src.next_cost_filter);
    }
    if !(dst.whim.is_empty() && src.whim.is_empty()) {
        copy_smallvec_fast(&mut dst.whim, &src.whim);
    }
    if !(dst.forced.is_empty() && src.forced.is_empty()) {
        dst.forced.clone_from(&src.forced);
    }
    if !(dst.chosen.is_empty() && src.chosen.is_empty()) {
        dst.chosen.clone_from(&src.chosen);
    }
    if !(dst.skipped.is_empty() && src.skipped.is_empty()) {
        dst.skipped.clone_from(&src.skipped);
    }
    if !(dst.fired_log.is_none() && src.fired_log.is_none()) {
        dst.fired_log.clone_from(&src.fired_log);
    }
}

#[cold]
#[inline(never)]
fn clone_shared_arcs(dst: &mut State, src: &State) {
    if !Arc::ptr_eq(&dst.pool, &src.pool) {
        dst.pool = Arc::clone(&src.pool);
    }
    match (dst.reshuffle_u.as_ref(), src.reshuffle_u.as_ref()) {
        (None, None) => {}
        (Some(a), Some(b)) if Arc::ptr_eq(a, b) => {}
        _ => dst.reshuffle_u = src.reshuffle_u.clone(),
    }
    match (dst.utility.as_ref(), src.utility.as_ref()) {
        (None, None) => {}
        (Some(a), Some(b)) if Arc::ptr_eq(a, b) => {}
        _ => dst.utility = src.utility.clone(),
    }
    match (dst.support_upgrades.as_ref(), src.support_upgrades.as_ref()) {
        (None, None) => {}
        (Some(a), Some(b)) if Arc::ptr_eq(a, b) => {}
        _ => dst.support_upgrades = src.support_upgrades.clone(),
    }
}

/// Flat, allocation-light battle state mirroring `server/gk/exam/sim.py:State`.
#[derive(Debug, Clone)]
pub struct State {
    pub pool: Arc<CardPool>,
    pub cards: SmallVec<[CardId; 32]>,
    pub mods: SmallVec<[CardMods; 32]>,

    // Piles store card instance indices into `self.cards` (top of deck is `deck.last()`).
    pub deck: SmallVec<[usize; 32]>,
    pub hand: SmallVec<[usize; 8]>,
    pub discard: SmallVec<[usize; 32]>,
    pub removed: SmallVec<[usize; 16]>,
    pub held: SmallVec<[usize; 4]>,

    pub turn: usize,
    pub max_turns: usize,
    pub mults: SmallVec<[f64; 32]>,
    pub turn_types: SmallVec<[Option<TurnType>; 32]>,

    pub score: i64,
    pub stamina: i32,
    pub max_stamina: i32,
    pub genki: i32,
    pub impression: i32,
    pub focus: i32,
    pub motivation: i32,
    pub good: i32,
    pub perfect: i32,
    pub fullpower: i32,
    pub fullpower_total: i32,
    pub enthusiasm: i32,
    pub consumed_genki: i32,
    pub consumed_impression: i32,
    pub consumed_stamina: i32,

    pub stance: Option<StanceKind>,
    pub stance_level: u8,
    pub stance_counts: [u16; 4],
    pub stance_changes: u16,

    pub tbuff: [i32; TURN_BUFF_COUNT],
    pub no_tag_buffs: SmallVec<[(String, i32); 1]>,
    pub cost_cut: i32,
    pub debuff_immune: i32,
    pub debuff_order: SmallVec<[String; 2]>,
    pub pct: SmallVec<[PctEntry; 8]>,

    pub fresh_res: u8,
    pub fresh_tbuff: u16,
    pub fresh_no_tag: SmallVec<[String; 1]>,

    pub plays_left: i32,
    pub cards_used: i32,
    pub turn_uses: i32,
    pub turn_active_uses: i32,
    pub turn_mental_uses: i32,

    pub delayed: Vec<DelayedEntry>,
    pub triggers: TriggerList,
    pub next_trigger_id: u64,
    pub repeat: SmallVec<[RepeatEntry; 2]>,
    pub next_cost: Option<(i32, i32)>,
    pub next_cost_filter: String,

    pub turn_over: bool,
    pub done: bool,
    pub trouble: i32,
    pub last_type: Option<CardType>,
    pub extra_draw: i32,
    pub meta: MetaPhase,
    pub meta_half: usize,
    pub unfresh: bool,
    pub whim: SmallVec<[(usize, i32); 1]>,
    pub known: usize,
    /// Continuous-stream backward Fisher-Yates `[lo, hi)` intervals for reshuffle prediction.
    pub reshuffle_u: Option<Arc<[(f64, f64)]>>,
    /// Current offset into `reshuffle_u` (advances by `n - 1` on each reshuffle of size `n >= 2`).
    pub reshuffle_pos: usize,

    pub forced: Vec<ForcedChoice>,
    pub chosen: Vec<ChoiceRecord>,
    pub skipped: BTreeMap<String, u32>,

    pub drinks: SmallVec<[Option<Arc<Drink>>; 4]>,
    pub is_lesson: bool,
    pub clear_score: Option<i64>,
    pub perfect_score: Option<i64>,
    /// When `Some`, records triggers, delayed effects, and 好印象 turn-end hits as they fire (`None` in search).
    pub fired_log: Option<Vec<FiredRecord>>,
    /// Optional battle utility override for expected-評価値 search & rollouts (`None` = raw score / lesson defaults).
    pub utility: Option<Arc<BattleUtility>>,
    /// In-battle support card upgrades (`None` = none).
    pub support_upgrades: Option<Arc<[SupportUpgrade]>>,
    /// `(turn, mask)`: supports already spent on that turn.
    pub support_spent: (usize, u32),
}

impl State {
    #[inline]
    pub fn turns_left(&self) -> usize {
        self.max_turns.saturating_sub(self.turn) + 1
    }

    #[inline]
    pub fn card(&self, inst: usize) -> &Card {
        self.pool.get(self.cards[inst])
    }

    #[inline]
    pub fn turn_mult(&self) -> f64 {
        let idx = self.turn.min(self.max_turns).saturating_sub(1);
        self.mults.get(idx).copied().unwrap_or(1.0)
    }

    #[inline]
    pub fn turn_type(&self, turn: Option<usize>) -> Option<TurnType> {
        let t = turn.unwrap_or(self.turn).checked_sub(1)?;
        self.turn_types.get(t).copied().flatten()
    }

    #[inline]
    pub fn tbuff(&self, b: TurnBuff) -> i32 {
        self.tbuff[b as usize]
    }

    #[inline]
    pub fn set_tbuff(&mut self, b: TurnBuff, turns: i32) {
        self.tbuff[b as usize] = turns;
    }

    #[inline]
    pub fn pct_sum(&self, kind: &PctKind) -> f64 {
        if self.pct.is_empty() {
            return 0.0;
        }
        let mut sum = 0.0;
        for e in &self.pct {
            if &e.kind == kind {
                sum += e.value;
            }
        }
        sum
    }

    pub fn add_pct(&mut self, kind: PctKind, value: f64, turns: Option<i32>) {
        self.pct.push(PctEntry {
            kind,
            value,
            turns,
            fresh: !self.unfresh,
        });
    }

    #[inline]
    pub fn whim_cost(&self, inst: usize) -> Option<i32> {
        if self.whim.is_empty() {
            return None;
        }
        self.whim
            .iter()
            .find(|&&(i, _)| i == inst)
            .map(|&(_, c)| c)
    }

    pub fn record_skip(&mut self, what: &str) {
        *self.skipped.entry(what.to_string()).or_insert(0) += 1;
    }

    pub fn set_drinks(&mut self, drinks: &[Drink]) {
        self.drinks = drinks.iter().cloned().map(|d| Some(Arc::new(d))).collect();
    }

    pub fn set_drink_slots(&mut self, slots: Vec<Option<Arc<Drink>>>) {
        self.drinks = slots.into_iter().collect();
    }

    pub fn set_lesson(&mut self, clear_score: Option<i64>, perfect_score: Option<i64>) {
        self.is_lesson = true;
        self.clear_score = clear_score;
        self.perfect_score = perfect_score;
    }

    pub fn set_support_upgrades(&mut self, ups: &[SupportUpgrade]) {
        self.support_upgrades = if ups.is_empty() { None } else { Some(Arc::from(ups)) };
        self.support_spent = (0, 0);
    }

    pub fn set_utility(&mut self, utility: Option<BattleUtility>) {
        self.utility = utility.map(Arc::new);
    }

    #[inline]
    pub fn utility(&self) -> Option<&BattleUtility> {
        self.utility.as_deref()
    }

    #[inline]
    pub fn remaining_drinks(&self) -> usize {
        self.drinks.iter().filter(|d| d.is_some()).count()
    }

    #[inline]
    pub fn is_lesson_perfect(&self) -> bool {
        self.is_lesson && self.perfect_score.is_some_and(|p| self.score >= p)
    }

    /// Copy `src` into `self` while reusing existing heap allocations (`Vec`, `String`, `SmallVec`)
    /// and avoiding atomic `Arc` refcount churn when `pool` / `reshuffle_u` already point to the
    /// same allocation. Uses exhaustive destructuring so adding a field to `State` is caught at
    /// compile time.
    pub fn clone_from_state(&mut self, src: &State) {
        self.clone_from_state_masked(src, DIRTY_ALL);
    }

    /// Copy all scalar fields plus only the non-scalar fields flagged in `mask` from `src`.
    /// Callers passing `mask != DIRTY_ALL` guarantee that all unflagged fields already match `src`.
    #[inline]
    pub(crate) fn clone_from_state_masked(&mut self, src: &State, mask: u16) {
        let State {
            pool,
            cards,
            mods,
            deck,
            hand,
            discard,
            removed,
            held,
            turn,
            max_turns,
            mults,
            turn_types,
            score,
            stamina,
            max_stamina,
            genki,
            impression,
            focus,
            motivation,
            good,
            perfect,
            fullpower,
            fullpower_total,
            enthusiasm,
            consumed_genki,
            consumed_impression,
            consumed_stamina,
            stance,
            stance_level,
            stance_counts,
            stance_changes,
            tbuff,
            no_tag_buffs,
            cost_cut,
            debuff_immune,
            debuff_order,
            pct,
            fresh_res,
            fresh_tbuff,
            fresh_no_tag,
            plays_left,
            cards_used,
            turn_uses,
            turn_active_uses,
            turn_mental_uses,
            delayed,
            triggers,
            next_trigger_id,
            repeat,
            next_cost,
            next_cost_filter,
            turn_over,
            done,
            trouble,
            last_type,
            extra_draw,
            meta,
            meta_half,
            unfresh,
            whim,
            known,
            reshuffle_u,
            reshuffle_pos,
            forced,
            chosen,
            skipped,
            drinks,
            is_lesson,
            clear_score,
            perfect_score,
            fired_log,
            utility,
            support_upgrades,
            support_spent,
        } = self;

        // Contiguous scalar copies grouped together so LLVM can coalesce loads/stores.
        *turn = src.turn;
        *max_turns = src.max_turns;
        *score = src.score;
        *stamina = src.stamina;
        *max_stamina = src.max_stamina;
        *genki = src.genki;
        *impression = src.impression;
        *focus = src.focus;
        *motivation = src.motivation;
        *good = src.good;
        *perfect = src.perfect;
        *fullpower = src.fullpower;
        *fullpower_total = src.fullpower_total;
        *enthusiasm = src.enthusiasm;
        *consumed_genki = src.consumed_genki;
        *consumed_impression = src.consumed_impression;
        *consumed_stamina = src.consumed_stamina;
        *stance = src.stance;
        *stance_level = src.stance_level;
        *stance_counts = src.stance_counts;
        *stance_changes = src.stance_changes;
        *tbuff = src.tbuff;
        *cost_cut = src.cost_cut;
        *debuff_immune = src.debuff_immune;
        *fresh_res = src.fresh_res;
        *fresh_tbuff = src.fresh_tbuff;
        *plays_left = src.plays_left;
        *cards_used = src.cards_used;
        *turn_uses = src.turn_uses;
        *turn_active_uses = src.turn_active_uses;
        *turn_mental_uses = src.turn_mental_uses;
        *next_trigger_id = src.next_trigger_id;
        *next_cost = src.next_cost;
        *turn_over = src.turn_over;
        *done = src.done;
        *trouble = src.trouble;
        *last_type = src.last_type;
        *extra_draw = src.extra_draw;
        *meta = src.meta;
        *meta_half = src.meta_half;
        *unfresh = src.unfresh;
        *known = src.known;
        *reshuffle_pos = src.reshuffle_pos;
        *is_lesson = src.is_lesson;
        *clear_score = src.clear_score;
        *perfect_score = src.perfect_score;
        *support_spent = src.support_spent;

        if mask & DIRTY_CARDS != 0 {
            copy_smallvec_fast(cards, &src.cards);
        }
        if mask & DIRTY_MODS != 0 {
            copy_smallvec_fast(mods, &src.mods);
        }
        if mask & DIRTY_DECK != 0 {
            copy_smallvec_fast(deck, &src.deck);
        }
        if mask & DIRTY_HAND != 0 {
            copy_smallvec_fast(hand, &src.hand);
        }
        if mask & DIRTY_DISCARD != 0 {
            copy_smallvec_fast(discard, &src.discard);
        }
        if mask & DIRTY_REMOVED != 0 {
            copy_smallvec_fast(removed, &src.removed);
        }
        if mask & DIRTY_HELD != 0 {
            copy_smallvec_fast(held, &src.held);
        }
        if mask & DIRTY_MULTS != 0 {
            copy_smallvec_fast(mults, &src.mults);
            copy_smallvec_fast(turn_types, &src.turn_types);
        }
        if mask & DIRTY_PCT != 0 && !(pct.is_empty() && src.pct.is_empty()) {
            pct.truncate(src.pct.len());
            for (dst, entry) in pct.iter_mut().zip(&src.pct) {
                if dst.kind != entry.kind {
                    dst.kind.clone_from(&entry.kind);
                }
                dst.value = entry.value;
                dst.turns = entry.turns;
                dst.fresh = entry.fresh;
            }
            if pct.len() < src.pct.len() {
                pct.extend(src.pct[pct.len()..].iter().cloned());
            }
        }
        if mask & DIRTY_DELAYED != 0 && !(delayed.is_empty() && src.delayed.is_empty()) {
            delayed.truncate(src.delayed.len());
            for (dst, entry) in delayed.iter_mut().zip(&src.delayed) {
                dst.at_turn = entry.at_turn;
                dst.at_end = entry.at_end;
                if !Arc::ptr_eq(&dst.effects, &entry.effects) {
                    dst.effects = Arc::clone(&entry.effects);
                }
            }
            if delayed.len() < src.delayed.len() {
                delayed.extend_from_slice(&src.delayed[delayed.len()..]);
            }
        }
        if mask & DIRTY_TRIGGERS != 0 && !(triggers.is_empty() && src.triggers.is_empty()) {
            triggers.copy_from(&src.triggers);
        }
        if mask & DIRTY_DRINKS != 0 && !(drinks.is_empty() && src.drinks.is_empty()) {
            drinks.truncate(src.drinks.len());
            for (dst, slot) in drinks.iter_mut().zip(&src.drinks) {
                match (&*dst, slot) {
                    (Some(a), Some(b)) if Arc::ptr_eq(a, b) => {}
                    _ => *dst = slot.clone(),
                }
            }
            if drinks.len() < src.drinks.len() {
                drinks.extend(src.drinks[drinks.len()..].iter().cloned());
            }
        }

        let need_cold = (mask & DIRTY_COLD != 0)
            && (!(no_tag_buffs.is_empty() && src.no_tag_buffs.is_empty())
                || !(debuff_order.is_empty() && src.debuff_order.is_empty())
                || !(fresh_no_tag.is_empty() && src.fresh_no_tag.is_empty())
                || !(repeat.is_empty() && src.repeat.is_empty())
                || !(next_cost_filter.is_empty() && src.next_cost_filter.is_empty())
                || !(whim.is_empty() && src.whim.is_empty())
                || !(forced.is_empty() && src.forced.is_empty())
                || !(chosen.is_empty() && src.chosen.is_empty())
                || !(skipped.is_empty() && src.skipped.is_empty())
                || !(fired_log.is_none() && src.fired_log.is_none()));
        let need_arcs = mask == DIRTY_ALL
            && (!Arc::ptr_eq(pool, &src.pool)
                || match (reshuffle_u.as_ref(), src.reshuffle_u.as_ref()) {
                    (None, None) => false,
                    (Some(a), Some(b)) => !Arc::ptr_eq(a, b),
                    _ => true,
                }
                || match (utility.as_ref(), src.utility.as_ref()) {
                    (None, None) => false,
                    (Some(a), Some(b)) => !Arc::ptr_eq(a, b),
                    _ => true,
                }
                || match (support_upgrades.as_ref(), src.support_upgrades.as_ref()) {
                    (None, None) => false,
                    (Some(a), Some(b)) => !Arc::ptr_eq(a, b),
                    _ => true,
                });

        if need_cold {
            clone_cold_fields(self, src);
        }
        if need_arcs {
            clone_shared_arcs(self, src);
        }
    }

    #[cfg(debug_assertions)]
    pub(crate) fn debug_assert_eq_state(&self, other: &State) {
        debug_assert!(Arc::ptr_eq(&self.pool, &other.pool), "pool mismatch");
        debug_assert_eq!(self.cards, other.cards, "cards mismatch");
        debug_assert_eq!(self.mods, other.mods, "mods mismatch");
        debug_assert_eq!(self.deck, other.deck, "deck mismatch");
        debug_assert_eq!(self.hand, other.hand, "hand mismatch");
        debug_assert_eq!(self.discard, other.discard, "discard mismatch");
        debug_assert_eq!(self.removed, other.removed, "removed mismatch");
        debug_assert_eq!(self.held, other.held, "held mismatch");
        debug_assert_eq!(self.mults, other.mults, "mults mismatch");
        debug_assert_eq!(self.turn_types, other.turn_types, "turn_types mismatch");
        debug_assert_eq!(self.no_tag_buffs, other.no_tag_buffs, "no_tag_buffs mismatch");
        debug_assert_eq!(self.debuff_order, other.debuff_order, "debuff_order mismatch");
        debug_assert_eq!(self.pct, other.pct, "pct mismatch");
        debug_assert_eq!(self.fresh_no_tag, other.fresh_no_tag, "fresh_no_tag mismatch");
        debug_assert_eq!(self.delayed, other.delayed, "delayed mismatch");
        debug_assert_eq!(&*self.triggers, &*other.triggers, "triggers mismatch");
        debug_assert_eq!(self.triggers.hooks, other.triggers.hooks, "triggers.hooks mismatch");
        debug_assert_eq!(
            self.triggers.earliest_expiry, other.triggers.earliest_expiry,
            "triggers.earliest_expiry mismatch"
        );
        debug_assert_eq!(self.repeat, other.repeat, "repeat mismatch");
        debug_assert_eq!(self.next_cost_filter, other.next_cost_filter, "next_cost_filter mismatch");
        debug_assert_eq!(self.whim, other.whim, "whim mismatch");
        debug_assert_eq!(self.forced, other.forced, "forced mismatch");
        debug_assert_eq!(self.chosen, other.chosen, "chosen mismatch");
        debug_assert_eq!(self.skipped, other.skipped, "skipped mismatch");
        debug_assert_eq!(self.drinks.len(), other.drinks.len(), "drinks.len mismatch");
        for (a, b) in self.drinks.iter().zip(&other.drinks) {
            debug_assert_eq!(
                a.as_ref().map(|x| x.name.as_str()),
                b.as_ref().map(|x| x.name.as_str()),
                "drinks slot mismatch"
            );
        }
        debug_assert_eq!(self.fired_log, other.fired_log, "fired_log mismatch");
    }

    pub fn summary(&self) -> String {
        let hand_names: Vec<&str> = self.hand.iter().map(|&i| self.card(i).name.as_str()).collect();
        let stance_str = match self.stance {
            Some(k) => format!("{}{}", k.as_str(), self.stance_level),
            None => "0".to_string(),
        };
        let drink_names: Vec<&str> = self
            .drinks
            .iter()
            .filter_map(|d| d.as_ref().map(|x| x.name.as_str()))
            .collect();
        let drinks_suffix = if drink_names.is_empty() {
            String::new()
        } else {
            format!(" drinks={drink_names:?}")
        };
        format!(
            "T{}/{} score={} hp={}/{} 元気={} 好印象={} 集中={} やる気={} 好調={} 絶好調={} 全力値={} 指針={} hand={:?}{}",
            self.turn,
            self.max_turns,
            self.score,
            self.stamina,
            self.max_stamina,
            self.genki,
            self.impression,
            self.focus,
            self.motivation,
            self.good,
            self.perfect,
            self.fullpower,
            stance_str,
            hand_names,
            drinks_suffix
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trigger_list_recomputes_hooks_and_expiry_on_remove() {
        let mut list = TriggerList::default();
        let make = |id: u64, event: TriggerEvent, expiry: Option<usize>| TriggerEntry {
            id,
            trigger: Arc::new(TriggerData {
                event,
                then: Vec::new(),
                filter: String::new(),
                n: 0,
                limit: None,
                turns: None,
                cond: None,
                until: None,
                direct: false,
            }),
            left: None,
            expiry,
            count: 0,
            owner: None,
            per_turn: None,
            fired_this_turn: 0,
            replay_self: false,
        };
        list.push(make(1, TriggerEvent::TurnStart, Some(3)));
        list.push(make(2, TriggerEvent::Use, None));

        assert!(list.listens(TriggerEvent::Gain, 4));
        assert!(list.listens(TriggerEvent::TurnStart, 2));
        list.remove(0);
        // After removing the expired TurnStart trigger, neither stale expiry nor TurnStart hook remains.
        assert!(!list.listens(TriggerEvent::Gain, 4));
        assert!(!list.listens(TriggerEvent::TurnStart, 4));
        assert!(list.listens(TriggerEvent::Use, 4));
    }
}
