//! Typed loader and query helpers for 定期公演『初』 レジェンド static masterdata.
//!
//! Loads `$GK_DATA/master/produce_hajime_legend.json` (compiled by `tools/exam/masterdata.py`
//! from pinned `gakumasu-diff` YAML tables) with pure, portable Rust queries shared across
//! desktop (`gk-py`) and mobile (JNI / UniFFI).

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

use serde::{Deserialize, Deserializer, Serialize};
use thiserror::Error;

/// Default Vo/Da/Vi stat cap for 定期公演『初』 レジェンド.
pub const LEGEND_STAT_CAP: i32 = 3000;
/// Default total weeks for 定期公演『初』 レジェンド.
pub const LEGEND_TOTAL_WEEKS: u32 = 18;
/// Default midterm exam week for 定期公演『初』 レジェンド.
pub const LEGEND_MIDTERM_WEEK: u32 = 10;
/// Default final exam week for 定期公演『初』 レジェンド.
pub const LEGEND_FINAL_WEEK: u32 = 18;

/// Errors when loading or deserializing `produce_hajime_legend.json`.
#[derive(Debug, Error)]
pub enum MasterError {
    #[error("failed to read produce master file `{path}`: {source}")]
    Io {
        path: String,
        #[source]
        source: std::io::Error,
    },
    #[error("failed to parse produce master JSON: {0}")]
    Json(#[from] serde_json::Error),
}

pub(crate) fn deserialize_null_default<'de, D, T>(deserializer: D) -> Result<T, D::Error>
where
    T: Default + Deserialize<'de>,
    D: Deserializer<'de>,
{
    let opt = Option::deserialize(deserializer)?;
    Ok(opt.unwrap_or_default())
}

fn default_true() -> bool {
    true
}

fn default_one_f64() -> f64 {
    1.0
}

fn default_turns_lesson() -> u32 {
    8
}

fn default_rank_threshold() -> i32 {
    3
}

/// Vo/Da/Vi floating-point triplet (multipliers, weights, or stat values).
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct StatMap {
    #[serde(default)]
    pub vo: f64,
    #[serde(default)]
    pub da: f64,
    #[serde(default)]
    pub vi: f64,
}

impl StatMap {
    pub const fn new(vo: f64, da: f64, vi: f64) -> Self {
        Self { vo, da, vi }
    }

    pub const fn uniform(v: f64) -> Self {
        Self { vo: v, da: v, vi: v }
    }

    pub fn get(&self, key: &str) -> f64 {
        match key {
            "vo" | "VO" | "Vo" => self.vo,
            "da" | "DA" | "Da" => self.da,
            "vi" | "VI" | "Vi" => self.vi,
            _ => 0.0,
        }
    }

    pub fn set(&mut self, key: &str, val: f64) {
        match key {
            "vo" | "VO" | "Vo" => self.vo = val,
            "da" | "DA" | "Da" => self.da = val,
            "vi" | "VI" | "Vi" => self.vi = val,
            _ => {}
        }
    }

    pub fn as_array(&self) -> [f64; 3] {
        [self.vo, self.da, self.vi]
    }
}

/// Vo/Da/Vi integer triplet (base stats, growth rates in ‰, exam criteria).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct StatInts {
    #[serde(default)]
    pub vo: i32,
    #[serde(default)]
    pub da: i32,
    #[serde(default)]
    pub vi: i32,
}

impl StatInts {
    pub const fn new(vo: i32, da: i32, vi: i32) -> Self {
        Self { vo, da, vi }
    }

    pub fn get(&self, key: &str) -> i32 {
        match key {
            "vo" | "VO" | "Vo" => self.vo,
            "da" | "DA" | "Da" => self.da,
            "vi" | "VI" | "Vi" => self.vi,
            _ => 0,
        }
    }
}

/// Map Japanese specialty labels (`集中`, `好調`, `好印象`, `やる気`, `強気`, `全力`)
/// to masterdata lesson family keys.
pub fn specialty_to_family(specialty_or_family: &str) -> &str {
    match specialty_or_family {
        "集中" => "lesson_buff",
        "好調" => "parameter_buff",
        "好印象" => "review",
        "やる気" => "card_play_aggressive",
        "強気" => "concentration",
        "全力" => "full_power",
        other => other,
    }
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct RankThreshold {
    #[serde(default)]
    pub grade: String,
    #[serde(default)]
    pub threshold: i64,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LegendCardRef {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
}

/// One Challenge P-item a slot accepts (`ProduceItemChallengeGroup`), with its `通常・SPレッスン上限 +N`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ChallengeSlotItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub lesson_limit_up: i32,
}

/// One of the three Challenge P-item slots (`ProduceChallengeSlot`): it takes only its own group's items.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ChallengeSlot {
    #[serde(default)]
    pub number: u32,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub items: Vec<ChallengeSlotItem>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ScenarioSettings {
    #[serde(default)]
    pub initial_produce_point: i32,
    #[serde(default)]
    pub drink_limit: i32,
    #[serde(default)]
    pub drink_max_limit: i32,
    #[serde(default)]
    pub refresh_stamina_recovery_permil: i32,
    #[serde(default)]
    pub step_skip_stamina_recovery_permil: i32,
    #[serde(default)]
    pub before_audition_refresh_stamina_recovery_permil: i32,
    #[serde(default)]
    pub customize_card_count: i32,
    #[serde(default)]
    pub step_customize_alert_p_point: i32,
    #[serde(default)]
    pub exam_start_alert_stamina: i32,
    #[serde(default)]
    pub continue_count: i32,
    #[serde(default)]
    pub max_legend_card_count: i32,
    #[serde(default)]
    pub interval_upgrade_card_count: i32,
    #[serde(default)]
    pub interval_customize_card_count: i32,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ScenarioMeta {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub group_id: String,
    #[serde(default)]
    pub group_name: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub total_weeks: u32,
    #[serde(default)]
    pub midterm_week: u32,
    #[serde(default)]
    pub final_week: u32,
    #[serde(default)]
    pub stat_cap: i32,
    #[serde(default)]
    pub ap_cost: i32,
    #[serde(default)]
    pub max_refresh_count: i32,
    #[serde(default)]
    pub base_step_level: i32,
    #[serde(default)]
    pub settings: ScenarioSettings,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rank_thresholds: Vec<RankThreshold>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub legend_cards: BTreeMap<String, Vec<LegendCardRef>>,
    /// Challenge P-item slots per exam family (`parameter_buff`, …), slot 1 to 3.
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub challenge_slots: BTreeMap<String, Vec<ChallengeSlot>>,
}

/// One row of the 18-week schedule table.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct WeekScheduleEntry {
    pub week: u32,
    #[serde(default)]
    pub phase: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub steps: Vec<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub labels: Vec<String>,
    #[serde(default)]
    pub lesson_tier: Option<u32>,
    #[serde(default)]
    pub exam_kind: Option<String>,
    #[serde(default)]
    pub event_phase: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LessonKindRecord {
    #[serde(default)]
    pub clear_score: i32,
    #[serde(default)]
    pub perfect_score: i32,
    #[serde(default)]
    pub stamina_cost: i32,
    #[serde(default)]
    pub stat_gain_clear: Option<i32>,
    #[serde(default)]
    pub stat_gain_perfect: Option<i32>,
    #[serde(default)]
    pub overflow_split: Option<String>,
    #[serde(default)]
    pub p_point_gain: i32,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LessonTierRecord {
    #[serde(default)]
    pub tier: Option<u32>,
    #[serde(default)]
    pub week: Option<u32>,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default = "default_turns_lesson")]
    pub turns: u32,
    #[serde(default)]
    pub normal: Option<LessonKindRecord>,
    #[serde(default)]
    pub sp: Option<LessonKindRecord>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LessonFamilyRecord {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub gimmicks: Vec<serde_json::Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LessonsTable {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub tiers: BTreeMap<String, LessonTierRecord>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub by_family: BTreeMap<String, LessonFamilyRecord>,
}

/// Parameters for one 定期公演『初』 レジェンド lesson.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LessonSpec {
    pub week: Option<u32>,
    pub tier: u32,
    pub name: String,
    pub kind: String,
    pub turns: u32,
    pub clear_score: i32,
    pub perfect_score: i32,
    pub stamina_cost: i32,
    pub stat_gain_clear: i32,
    pub stat_gain_perfect: i32,
    pub overflow_split: String,
    pub p_point_gain: i32,
    pub gimmicks: Vec<serde_json::Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct BattleConfigRecord {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub turns: u32,
    #[serde(default)]
    pub criteria: StatInts,
    #[serde(default)]
    pub weights: StatMap,
    #[serde(default)]
    pub score_config_id: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub curve: Vec<[i32; 4]>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct RivalEntry {
    pub place: i32,
    pub min: i64,
    pub max: i64,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct AuditionExamRecord {
    #[serde(default = "default_rank_threshold")]
    pub rank_threshold: i32,
    #[serde(default)]
    pub parameter_baseline: i32,
    #[serde(default)]
    pub base_score: i64,
    #[serde(default)]
    pub battle_config_id: String,
    #[serde(default)]
    pub npc_group_id: String,
    #[serde(default)]
    pub gimmick_group_id: String,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ExamsTable {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub battle_configs: BTreeMap<String, BattleConfigRecord>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub gimmicks: BTreeMap<String, Vec<serde_json::Value>>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rivals: BTreeMap<String, Vec<RivalEntry>>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub auditions: BTreeMap<String, BTreeMap<String, AuditionExamRecord>>,
}

/// Parameters for a 定期公演『初』 レジェンド midterm or final exam.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ExamSpec {
    pub kind: String,
    pub week: u32,
    pub turns: u32,
    pub rank_threshold: i32,
    pub parameter_baseline: i32,
    pub base_score: i64,
    pub criteria: StatInts,
    pub weights: StatMap,
    pub curve: Vec<[i32; 4]>,
    pub rivals: Vec<RivalEntry>,
    pub gimmicks: Vec<serde_json::Value>,
    pub battle_config_id: String,
    pub audition_difficulty_id: Option<String>,
}

impl ExamSpec {
    /// Minimum score guaranteed to beat the rival at `place` (1-indexed), or `None`.
    pub fn target_score(&self, place: i32) -> Option<i64> {
        self.rivals
            .iter()
            .find(|r| r.place == place)
            .map(|r| r.max + 1)
    }

    /// The Vo/Da/Vi exam multipliers the game shows for these stats.
    ///
    /// Same integer formula as the アイドルへの道 stage % (`server/gk/exam/stagepct.py`, exact on 130+ reads):
    /// `base_t` = the curve's ‰ at `stat_t` (rounded up), `factor` = 1000 − Σ over stats under their criterion of
    /// `(250·c − 150·stat) / c`, `% = ceil((base·factor/1000 + 1000) / 10)`; the HUD shows
    /// `ceil(% × PRODUCE_EXAM_MULT_SCALE)` ([`PRODUCE_EXAM_MULT_SCALE`]). Without a curve every multiplier is 1.
    pub fn score_mults(&self, vo: f64, da: f64, vi: f64) -> StatMap {
        exam_score_mults(&self.curve, self.criteria, vo, da, vi)
    }
}

/// The exam multipliers for a curve and criteria; see [`ExamSpec::score_mults`].
pub fn exam_score_mults(curve: &[[i32; 4]], criteria: StatInts, vo: f64, da: f64, vi: f64) -> StatMap {
    if curve.is_empty() {
        return StatMap::uniform(1.0);
    }
    let stats = [vo, da, vi].map(|v| v.max(0.0).floor() as i64);
    let crit = [criteria.vo as i64, criteria.da as i64, criteria.vi as i64];
    let mut short = 0i64;
    for t in 0..3 {
        if crit[t] > 0 && stats[t] < crit[t] {
            short += (250 * crit[t] - 150 * stats[t]).div_euclid(crit[t]);
        }
    }
    let factor = 1000 - short;
    let pct = |t: usize| -> f64 {
        let base = curve_permil_ceil(&curve, stats[t], t + 1);
        let p = (base * factor).div_euclid(1000) + 1000;
        let pct = (p + 9).div_euclid(10);
        (pct as f64 * PRODUCE_EXAM_MULT_SCALE).ceil() / 100.0
    };
    StatMap { vo: pct(0), da: pct(1), vi: pct(2) }
}

/// Scale between the アイドルへの道 stage % formula and the % the 初 Legend exam HUD shows.
///
/// Fitted on all nine live HUD reads of 2026-12-11 (葛城リーリヤ【Agitato】, `vida-03`, two midterms and a
/// final; docs/architecture.md, Produce emulator results, "Exam multiplier formula"): every read is
/// `ceil(1.5 × stage %)` at the read stats or a few points above them (the run log's stats lag). The raw curve
/// (`curve‰ / 1000`) is 0.63–0.86 × the HUD and the stage % without the 1.5 is 0.63–0.67 ×. No master table
/// checked holds the 1.5; it is not 好調 (the HUD % is the same with and without 好調).
pub const PRODUCE_EXAM_MULT_SCALE: f64 = 1.5;

/// The curve's ‰ in column `col` at integer `x`, interpolated and rounded up (as the game does).
fn curve_permil_ceil(curve: &[[i32; 4]], x: i64, col: usize) -> i64 {
    let first = curve[0];
    let last = curve[curve.len() - 1];
    if x <= first[0] as i64 {
        return first[col] as i64;
    }
    if x >= last[0] as i64 {
        return last[col] as i64;
    }
    for pair in curve.windows(2) {
        let (a, b) = (pair[0], pair[1]);
        if (a[0] as i64) <= x && x <= (b[0] as i64) {
            if a[0] == b[0] {
                return b[col] as i64;
            }
            let num = (x - a[0] as i64) * (b[col] - a[col]) as i64;
            let den = (b[0] - a[0]) as i64;
            return a[col] as i64 + (num + den - 1).div_euclid(den);
        }
    }
    last[col] as i64
}

#[inline]
fn round4(v: f64) -> f64 {
    (v * 10_000.0).round_ties_even() / 10_000.0
}

/// Piecewise-linear curve interpolation matching `produce_master._interp_curve`.
pub fn interp_curve(curve: &[[i32; 4]], stat: f64, col: usize) -> f64 {
    if curve.is_empty() {
        return 1.0;
    }
    let x = stat.max(0.0);
    if x <= curve[0][0] as f64 {
        return round4(curve[0][col] as f64 / 1000.0);
    }
    let last = curve[curve.len() - 1];
    if x >= last[0] as f64 {
        return round4(last[col] as f64 / 1000.0);
    }
    for pair in curve.windows(2) {
        let lo = pair[0];
        let hi = pair[1];
        if (lo[0] as f64) <= x && x <= (hi[0] as f64) {
            let span = (hi[0] - lo[0]) as f64;
            let t = if span != 0.0 {
                (x - lo[0] as f64) / span
            } else {
                0.0
            };
            let permil = lo[col] as f64 + t * (hi[col] - lo[col]) as f64;
            return round4(permil / 1000.0);
        }
    }
    round4(last[col] as f64 / 1000.0)
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ConsultActionCost {
    #[serde(default)]
    pub base_cost: i32,
    #[serde(default)]
    pub step_cost: i32,
    #[serde(default)]
    pub max_per_visit: i32,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ConsultCustomizeConfig {
    #[serde(default)]
    pub max_per_visit: i32,
    #[serde(default)]
    pub alert_p_point_threshold: i32,
    #[serde(default)]
    pub interval_upgrade_count: i32,
    #[serde(default)]
    pub interval_customize_count: i32,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ConsultTable {
    #[serde(default)]
    pub upgrade: Option<ConsultActionCost>,
    #[serde(default)]
    pub delete: Option<ConsultActionCost>,
    #[serde(default)]
    pub customize: Option<ConsultCustomizeConfig>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub card_prices: BTreeMap<String, i32>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub drink_prices: BTreeMap<String, i32>,
    #[serde(default)]
    pub refresh_stamina_recovery_permil: i32,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct EventSuggestionRecord {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub phase: Option<String>,
    #[serde(default)]
    pub plan: Option<String>,
    #[serde(default)]
    pub stat: Option<String>,
    #[serde(default)]
    pub action: Option<String>,
    #[serde(default)]
    pub p_point_cost: i32,
    #[serde(default)]
    pub stamina_cost: i32,
    #[serde(default = "default_true")]
    pub always_successful: bool,
    #[serde(default = "default_one_f64")]
    pub success_rate: f64,
    #[serde(default)]
    pub text: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub lines: Vec<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub effects: Vec<serde_json::Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct EventsTable {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub suggestions: Vec<EventSuggestionRecord>,
}

/// One matched produce event choice (お出かけ / 授業) with structured effects.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EventChoiceEffect {
    pub id: String,
    pub kind: String,
    pub phase: Option<String>,
    pub plan: String,
    pub stat: Option<String>,
    pub action: Option<String>,
    pub p_point_cost: i32,
    pub stamina_cost: i32,
    pub always_successful: bool,
    pub success_rate: f64,
    pub text: String,
    pub lines: Vec<String>,
    pub effects: Vec<serde_json::Value>,
    pub score: f64,
}

/// Static metadata for an idol card (plan, specialty, stat bias, signatures, audition link).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct IdolPlanInfo {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub character_id: String,
    #[serde(default)]
    pub character_name: String,
    #[serde(default)]
    pub card_name: String,
    #[serde(default)]
    pub full_name: String,
    #[serde(default)]
    pub rarity: String,
    #[serde(default)]
    pub plan: String,
    #[serde(default)]
    pub specialty: String,
    #[serde(default)]
    pub family: String,
    #[serde(default)]
    pub base_stats: StatInts,
    #[serde(default)]
    pub growth_rate_permil: StatInts,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub stat_bias: Vec<String>,
    #[serde(default)]
    pub stamina: i32,
    #[serde(default)]
    pub signature_card_id: String,
    #[serde(default)]
    pub signature_card_name: String,
    #[serde(default)]
    pub signature_item_id: String,
    #[serde(default)]
    pub signature_item_name: String,
    #[serde(default)]
    pub signature_item_upgraded_id: String,
    #[serde(default)]
    pub signature_item_upgraded_name: String,
    #[serde(default)]
    pub audition_difficulty_id: String,
}

/// Strip whitespace, slashes, middots, and brackets matching `produce_master._norm_text`.
pub(crate) fn norm_text(s: &str) -> String {
    s.chars()
        .filter(|c| {
            !c.is_whitespace()
                && !matches!(
                    c,
                    '/' | '／' | '・' | '\u{3000}' | '[' | ']' | '［' | '］' | '【' | '】'
                )
        })
        .collect()
}

/// Exact Ratcliff–Obershelp similarity matching Python's `difflib.SequenceMatcher(None, a, b).ratio()`.
pub(crate) fn sequence_matcher_ratio(a: &str, b: &str) -> f64 {
    let ac: Vec<char> = a.chars().collect();
    let bc: Vec<char> = b.chars().collect();
    let total = ac.len() + bc.len();
    if total == 0 {
        return 1.0;
    }
    let matches = count_matching_chars(&ac, &bc, 0, ac.len(), 0, bc.len());
    (2.0 * matches as f64) / (total as f64)
}

fn find_longest_match(
    a: &[char],
    b: &[char],
    alo: usize,
    ahi: usize,
    blo: usize,
    bhi: usize,
) -> (usize, usize, usize) {
    let mut best_i = alo;
    let mut best_j = blo;
    let mut best_size = 0usize;
    let blen = bhi - blo;
    if ahi <= alo || blen == 0 {
        return (best_i, best_j, 0);
    }
    let mut prev = vec![0usize; blen + 1];
    let mut curr = vec![0usize; blen + 1];
    for (ai, &ca) in a[alo..ahi].iter().enumerate() {
        for (bj, &cb) in b[blo..bhi].iter().enumerate() {
            if ca == cb {
                let k = prev[bj] + 1;
                curr[bj + 1] = k;
                if k > best_size {
                    best_size = k;
                    best_i = alo + ai + 1 - k;
                    best_j = blo + bj + 1 - k;
                }
            } else {
                curr[bj + 1] = 0;
            }
        }
        std::mem::swap(&mut prev, &mut curr);
        curr.fill(0);
    }
    (best_i, best_j, best_size)
}

fn count_matching_chars(
    a: &[char],
    b: &[char],
    alo: usize,
    ahi: usize,
    blo: usize,
    bhi: usize,
) -> usize {
    let mut stack = vec![(alo, ahi, blo, bhi)];
    let mut total = 0usize;
    while let Some((al, ah, bl, bh)) = stack.pop() {
        let (i, j, size) = find_longest_match(a, b, al, ah, bl, bh);
        if size > 0 {
            total += size;
            if al < i && bl < j {
                stack.push((al, i, bl, j));
            }
            if i + size < ah && j + size < bh {
                stack.push((i + size, ah, j + size, bh));
            }
        }
    }
    total
}

fn normalise_exam_kind(kind: &str) -> Option<&'static str> {
    let low = kind.trim().to_lowercase();
    match low.as_str() {
        "midterm" | "mid" | "mid1" | "中間" | "中間試験" | "10" => Some("midterm"),
        "final" | "fin" | "最終" | "最終試験" | "18" => Some("final"),
        _ => None,
    }
}

fn rarity_order(rarity: &str) -> u8 {
    match rarity {
        "SSR" => 0,
        "SR" => 1,
        "R" => 2,
        _ => 9,
    }
}

/// Typed in-memory representation of `$GK_DATA/master/produce_hajime_legend.json`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ProduceMaster {
    #[serde(default)]
    pub commit: Option<String>,
    #[serde(default)]
    pub scenario: ScenarioMeta,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub schedule: Vec<WeekScheduleEntry>,
    #[serde(default)]
    pub lessons: LessonsTable,
    #[serde(default)]
    pub exams: ExamsTable,
    #[serde(default)]
    pub consult: ConsultTable,
    #[serde(default)]
    pub events: EventsTable,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub idols: BTreeMap<String, IdolPlanInfo>,
}

impl ProduceMaster {
    /// Parse a `ProduceMaster` from a JSON string.
    pub fn from_json(json_str: &str) -> Result<Self, MasterError> {
        Ok(serde_json::from_str(json_str)?)
    }

    /// Parse a `ProduceMaster` from a `serde_json::Value`.
    pub fn from_value(value: serde_json::Value) -> Result<Self, MasterError> {
        Ok(serde_json::from_value(value)?)
    }

    /// Load a `ProduceMaster` from disk (`$GK_DATA/master/produce_hajime_legend.json`).
    pub fn from_file(path: impl AsRef<Path>) -> Result<Self, MasterError> {
        let p = path.as_ref();
        let raw = fs::read_to_string(p).map_err(|source| MasterError::Io {
            path: p.display().to_string(),
            source,
        })?;
        Self::from_json(&raw)
    }

    /// Scenario-level metadata (`id`, `group_name`, `total_weeks`, `stat_cap`, `rank_thresholds`, …).
    pub fn scenario_meta(&self) -> &ScenarioMeta {
        &self.scenario
    }

    /// Parameter stat cap (3000 for 定期公演『初』 レジェンド).
    pub fn stat_cap(&self) -> i32 {
        if self.scenario.stat_cap > 0 {
            self.scenario.stat_cap
        } else {
            LEGEND_STAT_CAP
        }
    }

    /// Total scenario weeks (18 for 定期公演『初』 レジェンド).
    pub fn total_weeks(&self) -> u32 {
        if self.scenario.total_weeks > 0 {
            self.scenario.total_weeks
        } else {
            LEGEND_TOTAL_WEEKS
        }
    }

    /// Midterm exam week (10 for 定期公演『初』 レジェンド).
    pub fn midterm_week(&self) -> u32 {
        if self.scenario.midterm_week > 0 {
            self.scenario.midterm_week
        } else {
            LEGEND_MIDTERM_WEEK
        }
    }

    /// Final exam week (18 for 定期公演『初』 レジェンド).
    pub fn final_week(&self) -> u32 {
        if self.scenario.final_week > 0 {
            self.scenario.final_week
        } else {
            LEGEND_FINAL_WEEK
        }
    }

    /// Return the schedule entry for `week` (1..18), or `None` if out of range.
    pub fn week_schedule(&self, week: u32) -> Option<&WeekScheduleEntry> {
        self.schedule.iter().find(|row| row.week == week)
    }

    /// Return the `LessonSpec` for a 定期公演『初』 レジェンド lesson week (4/7/12/14/16) or tier (1..5).
    pub fn lesson_spec(
        &self,
        week: Option<u32>,
        sp: bool,
        family: Option<&str>,
        tier: Option<u32>,
    ) -> Option<LessonSpec> {
        let resolved_tier = match tier {
            Some(t) => t,
            None => {
                let w = week?;
                self.week_schedule(w)?.lesson_tier?
            }
        };
        let trec = self.lessons.tiers.get(&resolved_tier.to_string())?;
        let kind = if sp { "sp" } else { "normal" };
        let krec = if sp {
            trec.sp.as_ref()?
        } else {
            trec.normal.as_ref()?
        };
        let gimmicks = if let Some(fam) = family.filter(|f| !f.is_empty()) {
            let fam_key = specialty_to_family(fam);
            self.lessons
                .by_family
                .get(fam_key)
                .map(|frec| frec.gimmicks.clone())
                .unwrap_or_default()
        } else {
            Vec::new()
        };
        Some(LessonSpec {
            week: trec.week,
            tier: trec.tier.unwrap_or(resolved_tier),
            name: trec
                .name
                .clone()
                .filter(|n| !n.is_empty())
                .unwrap_or_else(|| "レジェンドレッスン".to_string()),
            kind: kind.to_string(),
            turns: trec.turns,
            clear_score: krec.clear_score,
            perfect_score: krec.perfect_score,
            stamina_cost: krec.stamina_cost,
            stat_gain_clear: krec.stat_gain_clear.unwrap_or(krec.clear_score),
            stat_gain_perfect: krec.stat_gain_perfect.unwrap_or(krec.perfect_score),
            overflow_split: krec
                .overflow_split
                .clone()
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| "equal_all_three".to_string()),
            p_point_gain: krec.p_point_gain,
            gimmicks,
        })
    }

    /// Return the `ExamSpec` for 中間試験 (`kind="midterm"`) or 最終試験 (`kind="final"`).
    pub fn exam_spec(
        &self,
        kind: &str,
        idol: Option<&str>,
        audition_id: Option<&str>,
        battle_config_id: Option<&str>,
    ) -> Option<ExamSpec> {
        let ekind = normalise_exam_kind(kind)?;
        let week = if ekind == "midterm" {
            self.midterm_week()
        } else {
            self.final_week()
        };

        if let Some(bcid) = battle_config_id.filter(|s| !s.is_empty()) {
            let bc = self.exams.battle_configs.get(bcid)?;
            return Some(ExamSpec {
                kind: ekind.to_string(),
                week,
                turns: bc.turns,
                rank_threshold: 3,
                parameter_baseline: if ekind == "midterm" { 300 } else { 950 },
                base_score: 0,
                criteria: bc.criteria,
                weights: bc.weights,
                curve: bc.curve.clone(),
                rivals: Vec::new(),
                gimmicks: Vec::new(),
                battle_config_id: bcid.to_string(),
                audition_difficulty_id: None,
            });
        }

        let mut aid: Option<String> = audition_id
            .filter(|s| !s.is_empty())
            .map(|s| s.to_string());
        if let Some(ref cur) = aid {
            if !self.exams.auditions.contains_key(cur) {
                let prefixed = format!("p_step_audition_difficulty-{cur}");
                if self.exams.auditions.contains_key(&prefixed) {
                    aid = Some(prefixed);
                }
            }
        }
        if aid.is_none() {
            if let Some(idol_query) = idol.filter(|s| !s.is_empty()) {
                if let Some(info) = self.idol_plan(idol_query) {
                    if !info.audition_difficulty_id.is_empty() {
                        aid = Some(info.audition_difficulty_id.clone());
                    }
                }
            }
        }
        if aid.is_none() {
            aid = self
                .exams
                .auditions
                .iter()
                .find(|(_, v)| v.contains_key(ekind))
                .map(|(k, _)| k.clone());
        }
        let aid = aid?;
        let aud = self.exams.auditions.get(&aid)?.get(ekind)?;
        let bcid = aud.battle_config_id.clone();
        let bc = self.exams.battle_configs.get(&bcid);
        let default_turns = if ekind == "midterm" { 10 } else { 12 };
        let default_weights = StatMap::new(0.3333, 0.3333, 0.3333);

        let rivals = self
            .exams
            .rivals
            .get(&aud.npc_group_id)
            .cloned()
            .unwrap_or_default();
        let gimmicks = self
            .exams
            .gimmicks
            .get(&aud.gimmick_group_id)
            .cloned()
            .unwrap_or_default();

        Some(ExamSpec {
            kind: ekind.to_string(),
            week,
            turns: bc.map(|b| b.turns).unwrap_or(default_turns),
            rank_threshold: aud.rank_threshold,
            parameter_baseline: aud.parameter_baseline,
            base_score: aud.base_score,
            criteria: bc.map(|b| b.criteria).unwrap_or_default(),
            weights: bc.map(|b| b.weights).unwrap_or(default_weights),
            curve: bc.map(|b| b.curve.clone()).unwrap_or_default(),
            rivals,
            gimmicks,
            battle_config_id: bcid,
            audition_difficulty_id: Some(aid),
        })
    }

    /// Return the P-point cost for a 相談 action (`"upgrade"`, `"delete"`, `"card"`, `"drink"`).
    pub fn consult_cost(&self, action: &str, count: i32, rarity: Option<&str>) -> Option<i32> {
        let act = action.trim().to_lowercase();
        match act.as_str() {
            "upgrade" | "強化" => {
                let cfg = self.consult.upgrade.as_ref()?;
                Some(cfg.base_cost + cfg.step_cost * count.max(0))
            }
            "delete" | "削除" => {
                let cfg = self.consult.delete.as_ref()?;
                Some(cfg.base_cost + cfg.step_cost * count.max(0))
            }
            "card" | "スキルカード" => {
                let r = rarity.unwrap_or("SR").to_uppercase();
                self.consult.card_prices.get(&r).copied()
            }
            "drink" | "pドリンク" | "ドリンク" => {
                let r = rarity.unwrap_or("SR").to_uppercase();
                self.consult.drink_prices.get(&r).copied()
            }
            _ => None,
        }
    }

    /// Match an event choice's text against `produce_006` suggestions and return ranked effects.
    pub fn event_choice_effects(
        &self,
        text: &str,
        kind: Option<&str>,
        phase: Option<&str>,
        plan: Option<&str>,
        min_score: f64,
        limit: usize,
    ) -> Vec<EventChoiceEffect> {
        if text.trim().is_empty() {
            return Vec::new();
        }
        let q = norm_text(text);
        if q.is_empty() {
            return Vec::new();
        }
        let q_chars = q.chars().count();
        let kind_f = kind.map(|k| k.trim().to_lowercase());
        let phase_f = phase.map(|p| p.trim().to_lowercase());
        let plan_f = plan.map(|p| p.trim());

        let mut scored: Vec<(f64, &EventSuggestionRecord)> = Vec::new();
        for s in &self.events.suggestions {
            if let Some(ref kf) = kind_f {
                if s.kind.as_deref() != Some(kf.as_str()) {
                    continue;
                }
            }
            if let Some(ref pf) = phase_f {
                if s.phase.as_deref() != Some(pf.as_str()) {
                    continue;
                }
            }
            if let Some(plf) = plan_f {
                if let Some(ref sp) = s.plan {
                    if !sp.is_empty() && sp != plf {
                        continue;
                    }
                }
            }
            let cand = norm_text(&s.text);
            if cand.is_empty() {
                continue;
            }
            let cand_chars = cand.chars().count();
            let sim = if q == cand {
                1.0
            } else if cand.contains(&q) {
                0.85_f64.max(q_chars as f64 / cand_chars as f64)
            } else if q.contains(&cand) {
                0.85_f64.max(cand_chars as f64 / q_chars as f64)
            } else {
                sequence_matcher_ratio(&q, &cand)
            };
            if sim >= min_score {
                scored.push((sim, s));
            }
        }

        scored.sort_by(|a, b| b.0.total_cmp(&a.0).then_with(|| a.1.id.cmp(&b.1.id)));
        let take = limit.max(1);
        scored
            .into_iter()
            .take(take)
            .map(|(sim, s)| EventChoiceEffect {
                id: s.id.clone(),
                kind: s.kind.clone().unwrap_or_else(|| "other".to_string()),
                phase: s.phase.clone(),
                plan: s.plan.clone().unwrap_or_default(),
                stat: s.stat.clone(),
                action: s.action.clone(),
                p_point_cost: s.p_point_cost,
                stamina_cost: s.stamina_cost,
                always_successful: s.always_successful,
                success_rate: s.success_rate,
                text: s.text.clone(),
                lines: s.lines.clone(),
                effects: s.effects.clone(),
                score: round4(sim),
            })
            .collect()
    }

    /// Resolve an idol card by ID, full name, card name, or character name/ID.
    pub fn idol_plan(&self, name: &str) -> Option<&IdolPlanInfo> {
        let q = name.trim();
        if q.is_empty() || self.idols.is_empty() {
            return None;
        }
        // 1. Exact ID match.
        if let Some(row) = self.idols.get(q) {
            return Some(row);
        }

        let qn = norm_text(q);
        // 2. Exact full_name or card_name match.
        for row in self.idols.values() {
            if norm_text(&row.full_name) == qn {
                return Some(row);
            }
        }
        let mut card_exact: Vec<&IdolPlanInfo> = self
            .idols
            .values()
            .filter(|row| norm_text(&row.card_name) == qn)
            .collect();
        if !card_exact.is_empty() {
            card_exact.sort_by(|a, b| {
                rarity_order(&a.rarity)
                    .cmp(&rarity_order(&b.rarity))
                    .then_with(|| a.id.cmp(&b.id))
            });
            return Some(card_exact[0]);
        }

        // 3. Exact character_id or character_name match (prefer SSR, then deterministic ID).
        let mut char_exact: Vec<&IdolPlanInfo> = self
            .idols
            .values()
            .filter(|row| row.character_id == q || norm_text(&row.character_name) == qn)
            .collect();
        if !char_exact.is_empty() {
            char_exact.sort_by(|a, b| {
                rarity_order(&a.rarity)
                    .cmp(&rarity_order(&b.rarity))
                    .then_with(|| a.id.cmp(&b.id))
            });
            return Some(char_exact[0]);
        }

        // 4. Fuzzy match against full_name, card_name, and character_name.
        let qn_chars = qn.chars().count();
        let mut best_score = 0.0f64;
        let mut best_row: Option<&IdolPlanInfo> = None;
        for row in self.idols.values() {
            let candidates = [
                norm_text(&row.full_name),
                norm_text(&row.card_name),
                norm_text(&row.character_name),
            ];
            let mut score = 0.0f64;
            for c in &candidates {
                if c.is_empty() {
                    continue;
                }
                let s = if qn == *c {
                    1.0
                } else if qn_chars >= 2 && c.contains(&qn) {
                    0.9
                } else {
                    sequence_matcher_ratio(&qn, c)
                };
                if s > score {
                    score = s;
                }
            }
            if score > best_score {
                best_score = score;
                best_row = Some(row);
            }
        }
        if best_score >= 0.65 {
            best_row
        } else {
            None
        }
    }

    /// Return the produce evaluation rank (`"F"` .. `"SSSS"`) for a final score.
    pub fn rank_for_score(&self, score: i64) -> Option<String> {
        let thresholds = &self.scenario.rank_thresholds;
        if thresholds.is_empty() {
            return None;
        }
        let mut grade = thresholds[0].grade.clone();
        for row in thresholds {
            if score >= row.threshold {
                grade = row.grade.clone();
            } else {
                break;
            }
        }
        Some(grade)
    }

    /// Recommend the optimal 3 SSR `【高難易度】` `チャレンジPアイテム` for an idol in `初 レジェンド`.
    pub fn recommend_challenge_p_items(&self, name: &str) -> Option<Vec<String>> {
        self.idol_plan(name).map(recommend_challenge_p_items)
    }

    /// The three Challenge P-item slots for `info`'s exam family, from the master
    /// (`scenario.challenge_slots`); an extract without them gets [`fallback_challenge_slots`].
    pub fn challenge_slots(&self, info: &IdolPlanInfo) -> Vec<ChallengeSlot> {
        let fam = idol_family(info);
        match self.scenario.challenge_slots.get(fam) {
            Some(slots) if !slots.is_empty() => slots.clone(),
            _ => fallback_challenge_slots(info),
        }
    }

    /// `通常・SPレッスン上限 +N` of a Challenge P-item by name (master slot groups), or None.
    pub fn challenge_lesson_limit_up(&self, name: &str) -> Option<i32> {
        self.scenario
            .challenge_slots
            .values()
            .flatten()
            .flat_map(|s| s.items.iter())
            .find(|i| i.name == name)
            .map(|i| i.lesson_limit_up)
    }

    /// The Challenge P-items to equip, per slot, for idol `name` from the `owned` items (None: all owned).
    pub fn choose_challenge_items(&self, name: &str, owned: Option<&[String]>) -> Option<Vec<Option<String>>> {
        let info = self.idol_plan(name)?;
        Some(choose_challenge_items(info, &self.challenge_slots(info), owned))
    }
}

fn idol_family(info: &IdolPlanInfo) -> &str {
    if !info.family.trim().is_empty() {
        specialty_to_family(info.family.trim())
    } else {
        specialty_to_family(info.specialty.trim())
    }
}

/// `通常・SPレッスン上限 +N` of a Challenge P-item when the master is not at hand: the R items
/// (教科書, ハット, ボールペン, リップグロス, ストラップ, ボトル, バインダー, マーカー, ステッカー) +20, the rest +30
/// (`ProduceItemChallengeGroup.lessonLimitUpScore`, gakumasu-diff 2026-12-08).
pub fn challenge_lesson_limit_up_by_name(name: &str) -> i32 {
    const R_ITEMS: [&str; 9] =
        ["教科書", "ハット", "ボールペン", "リップグロス", "ストラップ", "ボトル", "バインダー", "マーカー", "ステッカー"];
    if R_ITEMS.iter().any(|k| name.contains(k)) { 20 } else { 30 }
}

/// Slots for an extract without `challenge_slots`: slot 1 takes the six common items, slots 2 and 3 the
/// family's recommended item only.
pub fn fallback_challenge_slots(info: &IdolPlanInfo) -> Vec<ChallengeSlot> {
    let item = |n: &str| ChallengeSlotItem {
        id: String::new(),
        name: n.to_string(),
        lesson_limit_up: challenge_lesson_limit_up_by_name(n),
    };
    let rec = recommend_challenge_p_items(info);
    let common = ["ボーカルの教科書", "ダンスの教科書", "ビジュアルの教科書", "ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"];
    vec![
        ChallengeSlot { number: 1, items: common.iter().map(|n| item(n)).collect() },
        ChallengeSlot { number: 2, items: vec![item(&rec[1])] },
        ChallengeSlot { number: 3, items: vec![item(&rec[2])] },
    ]
}

/// The stat a common Challenge P-item works on (`vo` / `da` / `vi`), or None.
pub fn challenge_item_stat(name: &str) -> Option<&'static str> {
    match name {
        "ボーカルの教科書" | "ボイスレコーダー" => Some("vo"),
        "ダンスの教科書" | "ポータブルスピーカー" => Some("da"),
        "ビジュアルの教科書" | "メイクアップミラー" => Some("vi"),
        _ => None,
    }
}

/// **The Challenge P-item chooser** shared by the emulator, the loadout search and the live slot-20 writer
/// (through `gk-py`). Per slot (`slots`, 1 to 3; each takes only its own group, `ProduceChallengeSlot`), the
/// owned item (`owned` None = every item) ranked by: the master recommendation
/// ([`recommend_challenge_p_items`]) first, then the higher `通常・SPレッスン上限`, then the item's stat in the
/// idol's stat order (`stat_bias`, else growth), then master order. A slot with no owned item is None.
pub fn choose_challenge_items(
    info: &IdolPlanInfo,
    slots: &[ChallengeSlot],
    owned: Option<&[String]>,
) -> Vec<Option<String>> {
    let rec = recommend_challenge_p_items(info);
    let mut order: Vec<&str> = info
        .stat_bias
        .iter()
        .map(|s| match s.trim().to_ascii_lowercase().as_str() {
            "vo" => "vo",
            "da" => "da",
            _ => "vi",
        })
        .collect();
    for k in [primary_stat_key(info), "vi", "da", "vo"] {
        if !order.contains(&k) {
            order.push(k);
        }
    }
    let stat_rank = |n: &str| challenge_item_stat(n).and_then(|s| order.iter().position(|o| *o == s)).unwrap_or(3);
    let mut out: Vec<Option<String>> = Vec::new();
    for slot in slots.iter().take(3) {
        let best = slot
            .items
            .iter()
            .enumerate()
            .filter(|(_, i)| owned.is_none_or(|o| o.iter().any(|x| x == &i.name)))
            .min_by_key(|(k, i)| {
                (!rec.iter().any(|r| r == &i.name), -i.lesson_limit_up, stat_rank(&i.name), *k)
            })
            .map(|(_, i)| i.name.clone());
        out.push(best);
    }
    while out.len() < 3 {
        out.push(None);
    }
    out
}

fn primary_stat_key(info: &IdolPlanInfo) -> &'static str {
    if let Some(first) = info.stat_bias.first() {
        match first.trim().to_ascii_lowercase().as_str() {
            "vi" => return "vi",
            "da" => return "da",
            "vo" => return "vo",
            _ => {}
        }
    }
    let g = info.growth_rate_permil;
    if g.vi >= g.da && g.vi >= g.vo && g.vi > 0 {
        "vi"
    } else if g.da >= g.vo && g.da > 0 {
        "da"
    } else if g.vo > 0 {
        "vo"
    } else {
        let b = info.base_stats;
        if b.vi >= b.da && b.vi >= b.vo {
            "vi"
        } else if b.da >= b.vo {
            "da"
        } else {
            "vo"
        }
    }
}

/// R-rarity primary-stat fallback `チャレンジPアイテム` (`+10` cap) when an SSR stat item is unavailable.
pub fn challenge_p_item_r_fallback(info: &IdolPlanInfo) -> &'static str {
    match primary_stat_key(info) {
        "vi" => "ビジュアルの教科書",
        "da" => "ダンスの教科書",
        _ => "ボーカルの教科書",
    }
}

/// Select the optimal 3 SSR `【高難易度】` (`+30` each = `+90` `通常・SPレッスン上限`)
/// `チャレンジPアイテム` for `初 レジェンド` based on `info.family` and primary stat.
pub fn recommend_challenge_p_items(info: &IdolPlanInfo) -> Vec<String> {
    let slot1 = match primary_stat_key(info) {
        "vi" => "メイクアップミラー",
        "da" => "ポータブルスピーカー",
        _ => "ボイスレコーダー",
    };

    let fam = if !info.family.trim().is_empty() {
        specialty_to_family(info.family.trim())
    } else {
        specialty_to_family(info.specialty.trim())
    };

    let slot2 = match fam {
        "parameter_buff" => "はつぼし手鏡（紫）",
        "lesson_buff" => "プロデュース本（紫）",
        "review" => "初星チャーム（黄）",
        "card_play_aggressive" => "アイドルレポ（赤）",
        "concentration" => "イヤリング（水色）",
        "full_power" => "業界レポ（水色）",
        _ => match info.plan.trim() {
            "ロジック" => "初星チャーム（黄）",
            "アノマリー" => "業界レポ（水色）",
            _ => "はつぼし手鏡（紫）",
        },
    };

    let slot3 = match fam {
        "parameter_buff" | "lesson_buff" => "初星名刺ケース（橙）",
        "review" | "card_play_aggressive" => "初星名刺ケース（白）",
        "concentration" | "full_power" => "初星名刺ケース（黒）",
        _ => match info.plan.trim() {
            "ロジック" => "初星名刺ケース（白）",
            "アノマリー" => "初星名刺ケース（黒）",
            _ => "初星名刺ケース（橙）",
        },
    };

    vec![slot1.to_string(), slot2.to_string(), slot3.to_string()]
}
