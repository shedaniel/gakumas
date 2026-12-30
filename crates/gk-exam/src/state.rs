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
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RepeatEntry {
    pub n: i32,
    pub active_only: bool,
    pub uses: i32,
    pub turns: Option<i32>,
    /// True when gained during the active turn (not turn-start phase), so skipped at this turn's tick.
    pub fresh: bool,
    /// Optional card filter ('', 'active', 'mental', or 'name:<card>'), matching `NextCost`.
    pub filter: String,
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
pub fn eval_segments_i64(segments: &[(i64, f64, f64)], score: i64) -> f64 {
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

/// Right-derivative slope of a piecewise-linear segment table at integer `score` (`0.0` for `score < 0`).
#[inline]
pub fn eval_segments_slope_i64(segments: &[(i64, f64, f64)], score: i64) -> f64 {
    if score < 0 || segments.is_empty() {
        return 0.0;
    }
    for &(upper, slope, _) in segments {
        if score < upper {
            return slope;
        }
    }
    segments.last().map(|&(_, slope, _)| slope).unwrap_or(0.0)
}

/// Exact 定期公演『初』 レジェンド Midterm base score-to-評価値 curve (`0..=200k`).
pub const LEGEND_MIDTERM_BASE_SEGMENTS: [(i64, f64, f64); 8] = [
    (10_000, 0.11, 0.0),
    (20_000, 0.08, 300.0),
    (30_000, 0.05, 900.0),
    (40_000, 0.008, 2160.0),
    (50_000, 0.003, 2360.0),
    (60_000, 0.002, 2410.0),
    (200_000, 0.001, 2470.0),
    (i64::MAX, 0.0, 2670.0),
];

/// Failing Midterm exam score-to-評価値 slope (`rank == 0 || rank >= 4`).
pub const LEGEND_MIDTERM_FAIL_SLOPE: f64 = 0.22;

/// Exact 定期公演『初』 レジェンド Final base score-to-評価値 curve (`0..=2M`).
pub const LEGEND_FINAL_BASE_SEGMENTS: [(i64, f64, f64); 5] = [
    (300_000, 0.015, 0.0),
    (500_000, 0.01, 1500.0),
    (600_000, 0.008, 2500.0),
    (2_000_000, 0.001, 6700.0),
    (i64::MAX, 0.0, 8700.0),
];

/// Stat bonus added to each of Vo, Da, and Vi after 中間試験 for ranks 1..=3.
pub const LEGEND_MIDTERM_RANK_STAT_BONUSES: [i32; 3] = [80, 40, 20];

/// Stat bonus added to each of Vo, Da, and Vi after 最終試験 for ranks 1..=3.
pub const LEGEND_FINAL_RANK_STAT_BONUSES: [i32; 3] = [160, 80, 40];

/// Direct Final Exam placement bonus added to `評価値` for ranks 1..=3.
pub const LEGEND_FINAL_RANK_BONUSES: [i32; 3] = [1700, 900, 500];

/// Real 定期公演『初』 レジェンド Final Exam placement cliffs in `評価値`:
/// - 3rd place: `+500` rank bonus + `+40×3` stats (`2.1 × 120 = +252`) = `+752`
/// - 2nd place: `+900` rank bonus + `+80×3` stats (`2.1 × 240 = +504`) = `+1,404` (`+652` over 3rd)
/// - 1st place: `+1,700` rank bonus + `+160×3` stats (`2.1 × 480 = +1,008`) = `+2,708` (`+1,304` over 2nd)
pub const LEGEND_FINAL_RANK3_EVAL: f64 =
    (LEGEND_FINAL_RANK_BONUSES[2] + (3 * LEGEND_FINAL_RANK_STAT_BONUSES[2] * 21) / 10) as f64;
pub const LEGEND_FINAL_RANK2_EVAL: f64 =
    (LEGEND_FINAL_RANK_BONUSES[1] + (3 * LEGEND_FINAL_RANK_STAT_BONUSES[1] * 21) / 10) as f64;
pub const LEGEND_FINAL_RANK1_EVAL: f64 =
    (LEGEND_FINAL_RANK_BONUSES[0] + (3 * LEGEND_FINAL_RANK_STAT_BONUSES[0] * 21) / 10) as f64;

/// Real 定期公演『初』 レジェンド Midterm placement stat bonuses (`2.1 × 3 × {20, 40, 80}`)
/// plus W11–W18 pass continuation value (strictly dominating `0.22 × score` fail).
pub const LEGEND_MIDTERM_PASS_CONTINUATION: f64 = 4000.0;
pub const LEGEND_MIDTERM_RANK3_STAT_EVAL: f64 =
    ((3 * LEGEND_MIDTERM_RANK_STAT_BONUSES[2] * 21) / 10) as f64;
pub const LEGEND_MIDTERM_RANK2_STAT_EVAL: f64 =
    ((3 * LEGEND_MIDTERM_RANK_STAT_BONUSES[1] * 21) / 10) as f64;
pub const LEGEND_MIDTERM_RANK1_STAT_EVAL: f64 =
    ((3 * LEGEND_MIDTERM_RANK_STAT_BONUSES[0] * 21) / 10) as f64;

/// Default Challenge-boosted (`~2.01×`) Legend Final rival bands `(lo, hi)` for 3rd, 2nd, 1st.
const DEFAULT_FINAL_RIVAL_BANDS: [(i64, i64); 3] = [
    (78_000, 176_000),
    (208_000, 248_000),
    (322_000, 378_000),
];

/// Superimpose piecewise-linear / step placement tiers `(lo, hi, delta_eval)` onto `base`.
///
/// Each tier adds `0` below `lo`, ramps linearly across `[lo, hi]` when `hi > lo` (exact expected
/// bonus against a uniform rival on `[lo, hi]`), or jumps sharply at `score >= lo` when `hi <= lo`.
fn superimpose_rank_tiers(
    base: &[(i64, f64, f64)],
    tiers: &[(i64, i64, f64)],
) -> Vec<(i64, f64, f64)> {
    if tiers.is_empty() {
        return base.to_vec();
    }
    let mut splits: Vec<i64> = Vec::with_capacity(base.len() + tiers.len() * 2);
    for &(upper, _, _) in base {
        if upper < i64::MAX {
            splits.push(upper);
        }
    }
    for &(lo, hi, delta) in tiers {
        if delta == 0.0 {
            continue;
        }
        let lo = lo.max(0);
        let hi = hi.max(lo);
        if hi > lo {
            splits.push(lo);
            splits.push(hi);
        } else if lo > 0 {
            splits.push(lo - 1);
        }
    }
    splits.sort_unstable();
    splits.dedup();
    splits.push(i64::MAX);

    let mut out: Vec<(i64, f64, f64)> = Vec::with_capacity(splits.len());
    let mut prev_upper: Option<i64> = None;
    for upper in splits {
        // Sample point strictly inside `(prev_upper, upper]` (for integer scores, `prev_upper + 1`
        // when bounded below, else `upper` when first interval).
        let sample = match prev_upper {
            Some(p) => p.saturating_add(1),
            None => upper.min(0),
        };
        // Find base segment covering `sample` (specifically `<= upper`).
        let (mut slope, mut intercept) = base
            .iter()
            .find(|&&(bu, _, _)| sample <= bu)
            .map(|&(_, s, b)| (s, b))
            .unwrap_or_else(|| {
                let &(_, s, b) = base.last().unwrap();
                (s, b)
            });
        for &(lo, hi, delta) in tiers {
            if delta == 0.0 {
                continue;
            }
            let lo = lo.max(0);
            let hi = hi.max(lo);
            if hi > lo {
                if sample > lo && sample <= hi {
                    let s = delta / (hi - lo) as f64;
                    slope += s;
                    intercept -= s * lo as f64;
                } else if sample > hi {
                    intercept += delta;
                }
            } else if sample >= lo {
                intercept += delta;
            }
        }
        if let Some(last) = out.last_mut() {
            if (last.1 - slope).abs() < 1e-12 && (last.2 - intercept).abs() < 1e-9 {
                last.0 = upper;
                prev_upper = Some(upper);
                continue;
            }
        }
        out.push((upper, slope, intercept));
        prev_upper = Some(upper);
    }
    out
}

/// Extract `(rank3_band, rank2_band, rank1_band)` from rival `(min, max)` entries (ordered 1st..5th).
fn extract_top3_bands(rivals: &[(i64, i64)]) -> Option<[(i64, i64); 3]> {
    if rivals.len() < 3 {
        return None;
    }
    let mut sorted: Vec<(i64, i64)> = rivals
        .iter()
        .map(|&(lo, hi)| (lo.max(0), hi.max(lo).max(0)))
        .collect();
    sorted.sort_by(|a, b| (b.0 + b.1).cmp(&(a.0 + a.1)));
    let r1 = sorted[0];
    let r2 = sorted[1];
    // 3rd-highest of 5 rivals lies in `[max_min_of_remaining, max_max_of_remaining]`.
    let r3_lo = sorted[2..].iter().map(|r| r.0).max().unwrap_or(0);
    let r3_hi = sorted[2..].iter().map(|r| r.1).max().unwrap_or(r3_lo);
    Some([(r3_lo, r3_hi.max(r3_lo)), r2, r1])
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
    /// Exact 定期公演『初』 レジェンド Midterm base score curve without placement cliffs.
    pub fn legend_midterm_base() -> Self {
        Self::Piecewise {
            segments: LEGEND_MIDTERM_BASE_SEGMENTS.to_vec(),
            fail_score: 0,
            fail_slope: LEGEND_MIDTERM_FAIL_SLOPE,
        }
    }

    /// Exact 定期公演『初』 レジェンド Midterm curve with real pass continuation & 1st/2nd/3rd
    /// stat bonuses (`+126 / +252 / +504` Eval) when `fail_score > 0`.
    /// When `fail_score <= 0`, returns the base score-only curve (`0..=2670`).
    pub fn legend_midterm(fail_score: i64) -> Self {
        if fail_score <= 0 {
            return Self::legend_midterm_base();
        }
        // Proportional 2nd/1st cutoffs from 3rd-place `fail_score` (matches `produce_hajime_legend.json`
        // rival ratios: r2 ≈ 1.45× r3_max, r1 ≈ 2.22× r3_max).
        let r3 = fail_score;
        let r2 = ((r3 as f64) * 1.45).round() as i64;
        let r1 = ((r3 as f64) * 2.22).round() as i64;
        Self::legend_midterm_with_tiers(
            r3,
            &[
                (r3, r3, LEGEND_MIDTERM_PASS_CONTINUATION + LEGEND_MIDTERM_RANK3_STAT_EVAL),
                (
                    r2,
                    r2,
                    LEGEND_MIDTERM_RANK2_STAT_EVAL - LEGEND_MIDTERM_RANK3_STAT_EVAL,
                ),
                (
                    r1,
                    r1,
                    LEGEND_MIDTERM_RANK1_STAT_EVAL - LEGEND_MIDTERM_RANK2_STAT_EVAL,
                ),
            ],
        )
    }

    /// Midterm curve with explicit `fail_score` and placement tiers `(lo, hi, delta_eval)`.
    pub fn legend_midterm_with_tiers(fail_score: i64, tiers: &[(i64, i64, f64)]) -> Self {
        Self::Piecewise {
            segments: superimpose_rank_tiers(&LEGEND_MIDTERM_BASE_SEGMENTS, tiers),
            fail_score: fail_score.max(0),
            fail_slope: LEGEND_MIDTERM_FAIL_SLOPE,
        }
    }

    /// Midterm curve parameterized directly by rival `(min, max)` bands (already scaled by `rival_mult`).
    pub fn legend_midterm_for_rivals(rivals: &[(i64, i64)], pass_continuation: f64) -> Self {
        let Some([r3, r2, r1]) = extract_top3_bands(rivals) else {
            return Self::legend_midterm_base();
        };
        let pass_base = pass_continuation.max(0.0);
        // Below `r3.0`, guaranteed fail (`0.22 * score`). Across `[r3.0, r3.1]`, linear ramp from
        // `0.22 * r3.0` to `midterm_base(r3.1) + pass_base + 126` (exact expected pass probability),
        // then `+126` across 2nd-place band and `+252` across 1st-place band.
        let mut tiers = vec![
            (r2.0, r2.1, LEGEND_MIDTERM_RANK2_STAT_EVAL - LEGEND_MIDTERM_RANK3_STAT_EVAL),
            (r1.0, r1.1, LEGEND_MIDTERM_RANK1_STAT_EVAL - LEGEND_MIDTERM_RANK2_STAT_EVAL),
        ];
        if r3.1 > r3.0 {
            let fail_at_lo = LEGEND_MIDTERM_FAIL_SLOPE * r3.0 as f64;
            let base_at_hi = eval_segments_i64(&LEGEND_MIDTERM_BASE_SEGMENTS, r3.1);
            // Clamp so passing at `r3.1` is always >= failing at `r3.0` (`chord_slope >= 0.0`).
            let pass_eff = (pass_base + LEGEND_MIDTERM_RANK3_STAT_EVAL)
                .max((fail_at_lo - base_at_hi).max(0.0));
            let pass_at_hi = base_at_hi + pass_eff;
            // Start with `pass_eff` above r3.1, and build the exact chord over [r3.0, r3.1].
            let mut segs = superimpose_rank_tiers(
                &LEGEND_MIDTERM_BASE_SEGMENTS,
                &[(r3.1, r3.1, pass_eff), tiers[0], tiers[1]],
            );
            // Replace segments in `(r3.0, r3.1]` with the smooth continuous chord joining
            // `(r3.0, fail_at_lo)` to `(r3.1, pass_at_hi)` (plus any overlapping r2/r1 ramps).
            let chord_slope = ((pass_at_hi - fail_at_lo) / (r3.1 - r3.0) as f64).max(0.0);
            let chord_intercept = fail_at_lo - chord_slope * r3.0 as f64;
            let mut merged: Vec<(i64, f64, f64)> = Vec::with_capacity(segs.len() + 2);
            merged.push((r3.0, LEGEND_MIDTERM_FAIL_SLOPE, 0.0));
            merged.push((r3.1, chord_slope, chord_intercept));
            for (u, s, b) in segs.drain(..) {
                if u > r3.1 {
                    merged.push((u, s, b));
                }
            }
            return Self::Piecewise {
                segments: merged,
                fail_score: r3.0,
                fail_slope: LEGEND_MIDTERM_FAIL_SLOPE,
            };
        }
        tiers.insert(0, (r3.0, r3.0, pass_base + LEGEND_MIDTERM_RANK3_STAT_EVAL));
        Self::legend_midterm_with_tiers(r3.0, &tiers)
    }

    /// Exact 定期公演『初』 レジェンド Final base score curve (`0..=2M`, no rank bonuses).
    pub fn legend_final_base() -> Self {
        Self::Piecewise {
            segments: LEGEND_FINAL_BASE_SEGMENTS.to_vec(),
            fail_score: 0,
            fail_slope: 0.0,
        }
    }

    /// Exact 定期公演『初』 レジェンド Final curve with explicit placement tiers `(lo, hi, delta_eval)`.
    pub fn legend_final_with_tiers(tiers: &[(i64, i64, f64)]) -> Self {
        Self::Piecewise {
            segments: superimpose_rank_tiers(&LEGEND_FINAL_BASE_SEGMENTS, tiers),
            fail_score: 0,
            fail_slope: 0.0,
        }
    }

    /// Final Exam curve with sharp placement cliffs at `(r3, r2, r1)` (`+752 / +1404 / +2708`).
    pub fn legend_final_with_thresholds(r3: i64, r2: i64, r1: i64) -> Self {
        Self::legend_final_with_tiers(&[
            (r3.max(0), r3.max(0), LEGEND_FINAL_RANK3_EVAL),
            (
                r2.max(r3).max(0),
                r2.max(r3).max(0),
                LEGEND_FINAL_RANK2_EVAL - LEGEND_FINAL_RANK3_EVAL,
            ),
            (
                r1.max(r2).max(r3).max(0),
                r1.max(r2).max(r3).max(0),
                LEGEND_FINAL_RANK1_EVAL - LEGEND_FINAL_RANK2_EVAL,
            ),
        ])
    }

    /// Final Exam curve parameterized by rival `(min, max)` bands (already scaled by `rival_mult`),
    /// embedding exact `E[rank_bonus + stat_bonus_eval]` (`0 / +752 / +1,404 / +2,708`).
    pub fn legend_final_for_rivals(rivals: &[(i64, i64)]) -> Self {
        let Some([r3, r2, r1]) = extract_top3_bands(rivals) else {
            return Self::legend_final();
        };
        Self::legend_final_with_tiers(&[
            (r3.0, r3.1, LEGEND_FINAL_RANK3_EVAL),
            (r2.0, r2.1, LEGEND_FINAL_RANK2_EVAL - LEGEND_FINAL_RANK3_EVAL),
            (r1.0, r1.1, LEGEND_FINAL_RANK1_EVAL - LEGEND_FINAL_RANK2_EVAL),
        ])
    }

    /// Exact 定期公演『初』 レジェンド Final score curve with real default rival placement cliffs
    /// (`+752` at 3rd, `+1,404` at 2nd, `+2,708` at 1st; 4th+ gets base score Eval only).
    pub fn legend_final() -> Self {
        Self::legend_final_with_tiers(&[
            (
                DEFAULT_FINAL_RIVAL_BANDS[0].0,
                DEFAULT_FINAL_RIVAL_BANDS[0].1,
                LEGEND_FINAL_RANK3_EVAL,
            ),
            (
                DEFAULT_FINAL_RIVAL_BANDS[1].0,
                DEFAULT_FINAL_RIVAL_BANDS[1].1,
                LEGEND_FINAL_RANK2_EVAL - LEGEND_FINAL_RANK3_EVAL,
            ),
            (
                DEFAULT_FINAL_RIVAL_BANDS[2].0,
                DEFAULT_FINAL_RIVAL_BANDS[2].1,
                LEGEND_FINAL_RANK1_EVAL - LEGEND_FINAL_RANK2_EVAL,
            ),
        ])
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

/// Unified `評価値` (`E[Eval]`) terminal & interior valuation for produce lessons.
///
/// Replaces fake `2*tier` lesson cliffs, hardcoded `hp_weight`, and flat `200` drink fallbacks
/// with exact `E[Eval]` units:
/// - `eval_delta_clear` / `eval_delta_perfect`: exact `2.1 * capped_stat_gain` (at `LEGEND_STAT_CAP`)
///   with **0 marginal value for overkill past `perfect_score`**.
/// - Piecewise HP continuation value (`hp_free_cap`, `hp_eval_below_cap`, `hp_eval_above_cap`)
///   accounting for pre-exam `+70%` heal caps and remaining-week survival.
/// - Submodular drink-bag continuation value: when `drink_exam_values` is populated, any subset
///   of remaining drinks is valued as the sum of the top `drink_capacity` bottles from
///   `{drink_exam_values[i] : slot i remaining} ∪ refill_values`, so spending 1 replaceable drink
///   pays only the replacement margin while burning bottle #2/#3 pays full upcoming-exam `E[Eval]`.
/// - `default_drink_eval`: fallback `E[Eval]` per surviving drink when no forecast is attached.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LessonUtility {
    pub eval_delta_clear: f64,
    pub eval_delta_perfect: f64,
    #[serde(default)]
    pub eval_fail_slope: f64,
    #[serde(default)]
    pub hp_free_cap: i32,
    #[serde(default)]
    pub hp_eval_below_cap: f64,
    #[serde(default)]
    pub hp_eval_above_cap: f64,
    #[serde(default)]
    pub default_drink_eval: f64,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub drink_exam_values: Vec<f64>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub refill_values: Vec<f64>,
    #[serde(default)]
    pub drink_capacity: usize,
}

impl LessonUtility {
    /// Exact terminal lesson stat `E[Eval]` at integer `score`, with zero marginal value past
    /// `perfect_score` and a tiny `1e-4` tie-breaker for higher score strictly below `perfect_score`.
    #[inline]
    pub fn eval_score(
        &self,
        score: i64,
        clear_score: Option<i64>,
        perfect_score: Option<i64>,
    ) -> f64 {
        let s = score.max(0);
        match (clear_score, perfect_score) {
            (Some(c), Some(p)) if p > 0 => {
                let c = c.clamp(0, p);
                if s >= p {
                    // Zero marginal value for overkill past `perfect_score`.
                    self.eval_delta_perfect + 1e-4
                } else if c > 0 && s < c {
                    let fail_eval = (s as f64 * self.eval_fail_slope).min(self.eval_delta_clear);
                    fail_eval + 1e-4 * (s as f64 / p as f64)
                } else if p > c {
                    let frac = (s - c) as f64 / (p - c) as f64;
                    let interp = self.eval_delta_clear
                        + (self.eval_delta_perfect - self.eval_delta_clear) * frac;
                    interp + 1e-4 * (s as f64 / p as f64)
                } else {
                    self.eval_delta_perfect + 1e-4
                }
            }
            (None, Some(p)) if p > 0 => {
                if s >= p {
                    self.eval_delta_perfect + 1e-4
                } else {
                    let frac = s as f64 / p as f64;
                    self.eval_delta_perfect * frac + 1e-4 * frac
                }
            }
            (Some(c), None) if c > 0 => {
                if s >= c {
                    self.eval_delta_clear + 1e-4
                } else {
                    let fail_eval = (s as f64 * self.eval_fail_slope).min(self.eval_delta_clear);
                    fail_eval + 1e-4 * (s as f64 / c as f64)
                }
            }
            _ => s as f64 * self.eval_fail_slope.max(2.1),
        }
    }

    /// Smooth continuous interior lesson score `E[Eval]` (0 at 0, `eval_delta_clear` at `clear`,
    /// `eval_delta_perfect` at `perfect`, flat past `perfect`).
    #[inline]
    pub fn eval_score_interior(
        &self,
        est_score: f64,
        clear_score: Option<i64>,
        perfect_score: Option<i64>,
    ) -> f64 {
        let s = est_score.max(0.0);
        match (clear_score, perfect_score) {
            (Some(c), Some(p)) if p > 0 => {
                let p_f = p as f64;
                let c_f = c.clamp(0, p) as f64;
                if s >= p_f {
                    self.eval_delta_perfect + 1e-4
                } else if c_f > 0.0 && s < c_f {
                    self.eval_delta_clear * (s / c_f) + 1e-4 * (s / p_f)
                } else if p_f > c_f {
                    let frac = (s - c_f) / (p_f - c_f);
                    self.eval_delta_clear
                        + (self.eval_delta_perfect - self.eval_delta_clear) * frac
                        + 1e-4 * (s / p_f)
                } else {
                    self.eval_delta_perfect + 1e-4
                }
            }
            (None, Some(p)) if p > 0 => {
                let frac = (s / p as f64).min(1.0);
                self.eval_delta_perfect * frac + 1e-4 * frac
            }
            (Some(c), None) if c > 0 => {
                let frac = (s / c as f64).min(1.0);
                self.eval_delta_clear * frac + 1e-4 * frac
            }
            _ => s * self.eval_fail_slope.max(2.1),
        }
    }

    /// Piecewise continuation `E[Eval]` of surviving lesson HP (`end_hp`).
    #[inline]
    pub fn eval_hp(&self, end_hp: i32) -> f64 {
        let hp = end_hp.max(0);
        let cap = self.hp_free_cap.max(0);
        let below = hp.min(cap) as f64;
        let above = (hp - cap).max(0) as f64;
        below * self.hp_eval_below_cap + above * self.hp_eval_above_cap
    }

    /// Exact submodular `E[Eval]` continuation value of the surviving drink bag.
    ///
    /// When `drink_exam_values` is populated, combines the surviving slots' full exam values
    /// with expected future `refill_values` and sums the top `drink_capacity` bottles (so losing
    /// 1 bottle into a future refill is cheap, while burning bottle #2/#3 pays full exam `E[Eval]`).
    #[inline]
    pub fn eval_drinks(
        &self,
        drinks: &[Option<Arc<gk_rules::Drink>>],
        drink_values: Option<&[f64]>,
    ) -> f64 {
        if !self.drink_exam_values.is_empty() {
            let cap = self.drink_capacity.max(1);
            let mut bag: SmallVec<[f64; 12]> = SmallVec::new();
            for (i, d) in drinks.iter().enumerate() {
                if d.is_some() {
                    let v = self
                        .drink_exam_values
                        .get(i)
                        .copied()
                        .unwrap_or(self.default_drink_eval);
                    bag.push(v.max(0.0));
                }
            }
            for &r in &self.refill_values {
                if r > 0.0 {
                    bag.push(r);
                }
            }
            bag.sort_unstable_by(|a, b| b.total_cmp(a));
            return bag.iter().take(cap).sum();
        }
        drinks
            .iter()
            .enumerate()
            .filter(|(_, d)| d.is_some())
            .map(|(i, _)| {
                drink_values
                    .and_then(|v| v.get(i).copied())
                    .unwrap_or(self.default_drink_eval)
            })
            .sum()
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
    /// Marginal next-exam value in true `E[Eval]` (`評価値`) when `lesson_eval` is `Some`,
    /// or legacy raw lesson stat points when `lesson_eval` is `None`. Exams never consult this.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drink_values: Option<Vec<f64>>,
    pub score_curve: ScoreCurve,
    pub clear_bonus: f64,
    /// Unified `E[Eval]` lesson valuation (exact capped stat gain + piecewise HP continuation +
    /// true `E[Eval]` drink values). When `Some`, replaces legacy fake `2*tier` lesson scoring.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lesson_eval: Option<LessonUtility>,
}

impl Default for BattleUtility {
    fn default() -> Self {
        Self {
            hp_weight: 0.0,
            drink_weight: 0.0,
            drink_values: None,
            score_curve: ScoreCurve::Linear,
            clear_bonus: 0.0,
            lesson_eval: None,
        }
    }
}

impl BattleUtility {
    #[inline]
    pub fn is_unified_lesson(&self) -> bool {
        self.lesson_eval.is_some()
    }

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
                fail_slope: _,
            } => {
                let s = est_score.max(0.0);
                if *fail_score > 0 && s < *fail_score as f64 {
                    let pass_at_thr =
                        eval_segments_f64(segments, *fail_score as f64) + self.clear_bonus;
                    // POLICY[BATTLE-15] Smooth below-threshold value for interior exam positions.
                    let eff_slope = pass_at_thr / (*fail_score as f64);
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
        dst.repeat.clone_from(&src.repeat);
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
