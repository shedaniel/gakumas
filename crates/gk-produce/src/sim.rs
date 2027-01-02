//! Fast deterministic 18-week **定期公演『初』 レジェンド** Produce Emulator (`sim.rs`).
//!
//! Runs complete W1–W18 produce trajectories offline against `ProduceMaster`,
//! `gk_rules`, `gk_exam`, and `pick.rs` (`recommend_week_action`, `rank_cards`,
//! `rank_upgrades`, `rank_deletes`, `rank_drinks`, `rank_customs`,
//! `rank_event_choices`) so produce policies can be benchmarked and tuned across
//! 100+ simulated runs in seconds.

#[path = "activity.rs"]
pub mod activity;
pub mod terminal;
#[path = "early_shop.rs"]
pub mod early_shop;
#[path = "shop_replay.rs"]
pub mod shop_replay;
#[path = "final_visit.rs"]
pub mod final_visit;
#[path = "training.rs"]
pub mod training;
#[path = "event_menu.rs"]
mod event_menu;
#[path = "campaign.rs"]
mod campaign;
mod battle_pool;
pub(crate) mod memo;
pub mod battle_terminal;
pub mod value_cv;
use campaign::env_reward_required;

/// Independent hidden-shelf Monte-Carlo samples used to forecast W17 `相談` EV
/// without revealing or mutating the real W17 shop RNG stream.
pub(crate) const FINAL_VISIT_SHELF_SAMPLES: usize = 4;

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::Path;
use std::sync::{Arc, Mutex};
use web_time::Instant;

use gk_exam::{
    Action as ExamAction, AdaptiveRaceConfig, BattlePolicyMode, BattleUtility, CardPool,
    DistillModel, DistillScratch, ExamRng, ForcedChoice, Objective, OptionKey, PlanWeights, Rng,
    SearchConfig, SearchWorkspace, StageSetup, SupportUpgrade, apply as exam_apply,
    build_keyed_state_with, legal_actions, lesson_effective_end_hp, lesson_outcome,
    quantile_sorted, resolve_use_heuristic, shuffle_pile, step, value as exam_value,
    weights_for as exam_weights_for, weights_for_with_base,
};
use gk_rules::{
    Card, CardFlag, CardModData, CardRule, CardType, CmpOp, Cond, Drink, Effect, ItemRule,
    Resource, StanceKind, TurnType, ValueSource,
};
use serde::{Deserialize, Serialize};

use crate::master::{
    ExamSpec, IdolPlanInfo, ProduceMaster, StatInts, StatMap,
    recommend_challenge_p_items, specialty_to_family,
};
use crate::pick::{
    DEFAULT_MAX_DRINK_SLOTS, EventChoiceInput, EventEvalState, ExamCalibrationInput, ProduceError,
    ProduceStageSpec, RolloutOptions, STAT_PLAN_FINAL_K, STAT_PLAN_MIDTERM_K, WeekHeuristicParams,
    WeekOptionInput, WeekStatus, add_card_to_deck, calibrate_exam_k,
    default_turns, exam_turns, idol_stat_weights_from_info, rank_cards, rank_customs,
    rank_deletes, rank_drinks, rank_event_choices, rank_upgrades, recommend_week_action,
};
use crate::loadout::{
    BattleEnchant, BattleUpgradeSpec, EnchantAt, EventEffect, LoadoutCatalogs, MapEvent, MapTrigger,
    MasterCardIndex, SupportEventSpec, parse_map_item_text, support_event_window,
    SUPPORT_EVENT_FIRE_P,
};
use crate::rating::{
    EvalBreakdown, eval_legend, final_rank_stat_bonus, grade_for_eval, midterm_rank_stat_bonus,
};

// ───────────────────────────── starter decks & challenge items ─────────────────────────────

const SENSE_STARTER_GOOD: &[&str] = &[
    "ステップの基本",
    "ステップの基本",
    "視線の基本",
    "思考の基本",
    "タイミングの基本",
    "ステージングの基本",
    "眠気",
];

const SENSE_STARTER_FOCUS: &[&str] = &[
    "パフォーマンスの基本",
    "パフォーマンスの基本",
    "落ち着きの基本",
    "思考の基本",
    "タイミングの基本",
    "リアクションの基本",
    "眠気",
];

const LOGIC_STARTER_REVIEW: &[&str] = &[
    "笑顔の基本",
    "笑顔の基本",
    "盛り上げの基本",
    "セリフの基本",
    "ファンサの基本",
    "目線の基本",
    "眠気",
];

const LOGIC_STARTER_AGGRESSIVE: &[&str] = &[
    "距離感の基本",
    "距離感の基本",
    "意識の基本",
    "セルフケアの基本",
    "アイコンタクトの基本",
    "仕草の基本",
    "眠気",
];

const ANOMALY_STARTER_STRENGTH: &[&str] = &[
    "挨拶の基本",
    "挨拶の基本",
    "魅せ方の基本",
    "スピーチの基本",
    "ブランディングの基本",
    "メントレの基本",
    "眠気",
];

const ANOMALY_STARTER_FULLPOWER: &[&str] = &[
    "イメージの基本",
    "立ち回りの基本",
    "ウォームアップの基本",
    "自己管理の基本",
    "レスポンスの基本",
    "アドリブの基本",
    "眠気",
];

fn legend_starter_deck(plan: &str, family: &str) -> &'static [&'static str] {
    match (plan, specialty_to_family(family)) {
        ("センス", "lesson_buff") => SENSE_STARTER_FOCUS,
        ("センス", _) => SENSE_STARTER_GOOD,
        ("ロジック", "card_play_aggressive") => LOGIC_STARTER_AGGRESSIVE,
        ("ロジック", _) => LOGIC_STARTER_REVIEW,
        ("アノマリー", "full_power") => ANOMALY_STARTER_FULLPOWER,
        ("アノマリー", _) => ANOMALY_STARTER_STRENGTH,
        _ => SENSE_STARTER_GOOD,
    }
}

// ───────────────────────────── customs.json catalog ─────────────────────────────

#[derive(Debug, Clone, Deserialize)]
pub struct CustomOptionRecord {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub points: Vec<i32>,
    #[serde(default)]
    pub grow: Vec<Vec<(String, i32)>>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CustomVariantRecord {
    #[serde(default)]
    pub picks: Vec<usize>,
    #[serde(default)]
    pub lines: Vec<String>,
    #[serde(default)]
    pub flags: Vec<String>,
    #[serde(default)]
    pub stamina: Option<i32>,
    #[serde(default)]
    pub force_stamina: Option<i32>,
    #[serde(default)]
    pub cost: Option<(String, i32)>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CustomCardEntry {
    #[serde(default)]
    pub flags: Vec<String>,
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub upgrade: i32,
    #[serde(default)]
    pub max: usize,
    #[serde(default)]
    pub lines: Vec<String>,
    #[serde(default)]
    pub options: Vec<CustomOptionRecord>,
    #[serde(default)]
    pub variants: Vec<CustomVariantRecord>,
}

/// Loaded `$GK_DATA/master/customs.json` catalog for `特別指導` customization simulation.
#[derive(Debug, Clone, Default)]
pub struct CustomCatalog {
    pub entries: BTreeMap<String, CustomCardEntry>,
}

impl CustomCatalog {
    pub fn from_json(json_str: &str) -> Result<Self, serde_json::Error> {
        let entries: BTreeMap<String, CustomCardEntry> = serde_json::from_str(json_str)?;
        Ok(Self { entries })
    }

    pub fn from_file(path: impl AsRef<Path>) -> Result<Self, ProduceError> {
        let raw = fs::read_to_string(path.as_ref())
            .map_err(|e| ProduceError::InvalidConfig(format!("failed to read customs.json: {e}")))?;
        Self::from_json(&raw)
            .map_err(|e| ProduceError::InvalidConfig(format!("failed to parse customs.json: {e}")))
    }

    pub fn get(&self, card_name: &str) -> Option<&CustomCardEntry> {
        self.entries.get(card_name)
    }

    /// The rule of `card_name` customised to `picks` (option levels, as `customs.json`
    /// variants), applied one step at a time from `base_rule`. `None` when unreachable.
    pub fn rule_for_picks(
        &self,
        card_name: &str,
        base_rule: &CardRule,
        picks: &[usize],
    ) -> Option<CardRule> {
        let entry = self.entries.get(card_name)?;
        if picks.len() != entry.options.len() {
            return None;
        }
        if let Some(variant) = entry.variants.iter().find(|v| v.picks == picks) {
            if let Some(rule) = training::compile(base_rule, entry, variant) {
                return Some(rule);
            }
        }
        let mut cur = vec![0usize; picks.len()];
        let mut rule = base_rule.clone();
        while cur != picks {
            let i = (0..picks.len()).find(|&i| cur[i] < picks[i])?;
            let mut want = cur.clone();
            want[i] += 1;
            let (_, next, _, r) = self
                .next_steps(card_name, &rule, &cur, i32::MAX)
                .into_iter()
                .find(|s| s.1 == want)?;
            cur = next;
            rule = r;
        }
        Some(rule)
    }

    /// Generate the next single-step customization variants `(step_label, next_picks, cost, CardRule)`
    /// for `card_name` given `cur_picks` and `budget`.
    pub fn next_steps(
        &self,
        card_name: &str,
        base_rule: &CardRule,
        cur_picks: &[usize],
        budget: i32,
    ) -> Vec<(String, Vec<usize>, i32, CardRule)> {
        let Some(entry) = self.entries.get(card_name) else {
            return Vec::new();
        };
        if entry.options.is_empty() {
            return Vec::new();
        }
        let n_opts = entry.options.len();
        let picks_now: Vec<usize> = if cur_picks.len() == n_opts {
            cur_picks.to_vec()
        } else {
            vec![0; n_opts]
        };
        let total_used: usize = picks_now.iter().sum();
        let max_total = if entry.max > 0 { entry.max } else { 2 };
        if total_used >= max_total {
            return Vec::new();
        }

        let mut out = Vec::new();
        for (opt_idx, opt) in entry.options.iter().enumerate() {
            let cur_lv = picks_now[opt_idx];
            if cur_lv >= opt.points.len() {
                continue;
            }
            let cost = opt.points[cur_lv];
            if cost > budget {
                continue;
            }
            let mut next_picks = picks_now.clone();
            next_picks[opt_idx] = cur_lv + 1;

            let variant = entry
                .variants
                .iter()
                .find(|v| v.picks == next_picks);
            let step_label = if opt.points.len() <= 1 {
                opt.label.clone()
            } else {
                format!("{} Lv{}", opt.label, cur_lv + 1)
            };
            let compiled = compile_custom_rule(base_rule, entry, opt, cur_lv, variant);
            out.push((step_label, next_picks, cost, compiled));
        }
        out
    }
}

fn master_cost_resource(key: &str) -> Option<Resource> {
    match key {
        "ExamCardPlayAggressive" => Some(Resource::Motivation),
        "ExamFullPowerPoint" => Some(Resource::Fullpower),
        "ExamParameterBuff" => Some(Resource::Good),
        "ExamLessonBuff" => Some(Resource::Focus),
        "ExamReview" => Some(Resource::Impression),
        "ExamParameterBuffMultiplePerTurn" => Some(Resource::Perfect),
        _ => None,
    }
}

fn parse_first_int(s: &str) -> Option<i32> {
    let mut digits = String::new();
    for ch in s.chars() {
        if ch.is_ascii_digit() {
            digits.push(ch);
        } else if !digits.is_empty() {
            break;
        }
    }
    digits.parse::<i32>().ok()
}

fn parse_added_custom_line(line: &str) -> Option<Effect> {
    let t = line.trim();
    if let Some(rest) = t.strip_prefix("パラメータ+") {
        if let Some(v) = parse_first_int(rest) {
            let good_mult = if t.contains("好調効果を") {
                if t.contains("2.5倍") {
                    2.5
                } else if t.contains("2倍") {
                    2.0
                } else if t.contains("1.5倍") {
                    1.5
                } else {
                    1.0
                }
            } else {
                1.0
            };
            let focus_mult = if t.contains("集中効果を") {
                if t.contains("3倍") {
                    3.0
                } else if t.contains("2倍") {
                    2.0
                } else {
                    1.0
                }
            } else {
                1.0
            };
            return Some(Effect::Score {
                value: v,
                times: 1,
                focus_mult,
                good_mult,
                enth_mult: 1.0,
                fp_pct: 0,
                per_used: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("スキルカード使用数追加+") {
        if let Some(n) = parse_first_int(rest) {
            return Some(Effect::ExtraPlay { n });
        }
    }
    if t.starts_with("スキルカードを引く") {
        return Some(Effect::Draw { n: 1 });
    }
    if t.starts_with("スキルカードを") && t.contains("枚引く") {
        if let Some(n) = parse_first_int(t) {
            return Some(Effect::Draw { n });
        }
    }
    if let Some(rest) = t.strip_prefix("元気+") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Genki,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("集中+") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Focus,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("好調") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Good,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("絶好調") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Perfect,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("好印象+") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Impression,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("やる気+") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Motivation,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("全力値+") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Gain {
                res: Resource::Fullpower,
                amount: v as f64,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("体力回復") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Heal {
                amount: v,
                pct_max: 0.0,
            });
        }
    }
    if let Some(rest) = t.strip_prefix("消費体力減少") {
        if let Some(v) = parse_first_int(rest) {
            return Some(Effect::Buff {
                kind: "half_cost".to_string(),
                value: 1.0,
                turns: Some(v),
                per: String::new(),
            });
        }
    }
    None
}

fn adjust_score_or_push(rules: &mut Vec<Effect>, delta: i32) {
    for e in rules.iter_mut() {
        if let Effect::Score { value, .. } = e {
            *value += delta;
            return;
        }
    }
    rules.push(Effect::Score {
        value: delta,
        times: 1,
        focus_mult: 1.0,
        good_mult: 1.0,
        enth_mult: 1.0,
        fp_pct: 0,
        per_used: None,
    });
}

fn adjust_gain_or_push(rules: &mut Vec<Effect>, target: Resource, delta: f64) {
    for e in rules.iter_mut() {
        if let Effect::Gain { res, amount, .. } = e {
            if *res == target {
                *amount += delta;
                return;
            }
        }
    }
    rules.push(Effect::Gain {
        res: target,
        amount: delta,
        mot_mult: 1.0,
        fixed: false,
        per_used: None,
        turns: None,
    });
}

fn adjust_score_pct_or_push(rules: &mut Vec<Effect>, src: ValueSource, delta_pct: f64) {
    for e in rules.iter_mut() {
        if let Effect::ScorePct { res, pct, .. } = e {
            if *res == src {
                *pct += delta_pct;
                return;
            }
        }
    }
    rules.push(Effect::ScorePct {
        res: src,
        pct: delta_pct,
        per: String::new(),
    });
}

fn compile_custom_rule(
    base: &CardRule,
    entry: &CustomCardEntry,
    opt: &CustomOptionRecord,
    level_idx: usize,
    variant: Option<&CustomVariantRecord>,
) -> CardRule {
    let mut out = base.clone();

    if let Some(v) = variant {
        out.flags.clear();
        for f in &v.flags {
            match f.as_str() {
                "once" => out.flags.push(CardFlag::Once),
                "unique" => out.flags.push(CardFlag::Unique),
                "start_in_hand" => out.flags.push(CardFlag::StartInHand),
                _ => {}
            }
        }
        if let Some(fs) = v.force_stamina.filter(|&x| x > 0) {
            out.cost.stamina = fs;
            out.cost.direct = true;
        } else if let Some(st) = v.stamina {
            out.cost.stamina = st;
            out.cost.direct = false;
        }
        if let Some((ref rk, rv)) = v.cost {
            if let Some(r) = master_cost_resource(rk) {
                if rv > 0 {
                    out.cost.resources.insert(r, rv);
                } else {
                    out.cost.resources.remove(&r);
                }
            }
        }
        out.source_text = v.lines.clone();
    }

    // Apply structured grow commands from this option up to `level_idx`.
    let grow_cmds = opt
        .grow
        .get(level_idx)
        .or_else(|| opt.grow.last())
        .map(Vec::as_slice)
        .unwrap_or(&[]);

    let mut had_complex = false;
    for (cmd, val) in grow_cmds {
        match cmd.as_str() {
            "LessonAdd" => adjust_score_or_push(&mut out.rules, *val),
            "BlockAdd" => adjust_gain_or_push(&mut out.rules, Resource::Genki, *val as f64),
            "LessonBuffAdd" => adjust_gain_or_push(&mut out.rules, Resource::Focus, *val as f64),
            "ParameterBuffTurnAdd" => adjust_gain_or_push(&mut out.rules, Resource::Good, *val as f64),
            "ParameterBuffMultiplePerTurnAdd" => {
                adjust_gain_or_push(&mut out.rules, Resource::Perfect, *val as f64)
            }
            "ReviewAdd" => adjust_gain_or_push(&mut out.rules, Resource::Impression, *val as f64),
            "AggressiveAdd" => {
                adjust_gain_or_push(&mut out.rules, Resource::Motivation, *val as f64)
            }
            "FullPowerPointAdd" => {
                adjust_gain_or_push(&mut out.rules, Resource::Fullpower, *val as f64)
            }
            "StaminaConsumptionDownTurnAdd" => {
                let mut updated = false;
                for e in &mut out.rules {
                    if let Effect::Buff { kind, turns, .. } = e {
                        if kind == "half_cost" {
                            *turns = Some(turns.unwrap_or(0) + *val);
                            updated = true;
                            break;
                        }
                    }
                }
                if !updated {
                    out.rules.push(Effect::Buff {
                        kind: "half_cost".to_string(),
                        value: 1.0,
                        turns: Some(*val),
                        per: String::new(),
                    });
                }
            }
            "LessonCountAdd" => {
                for e in &mut out.rules {
                    if let Effect::Score { times, .. } = e {
                        *times += *val;
                        break;
                    }
                }
            }
            "LessonDependBlockAdd" => {
                adjust_score_pct_or_push(&mut out.rules, ValueSource::Genki, *val as f64 / 10.0);
            }
            "LessonDependExamCardPlayAggressiveAdd" => {
                adjust_score_pct_or_push(
                    &mut out.rules,
                    ValueSource::Motivation,
                    *val as f64 / 10.0,
                );
            }
            "LessonDependExamReviewAdd" => {
                adjust_score_pct_or_push(
                    &mut out.rules,
                    ValueSource::Impression,
                    *val as f64 / 10.0,
                );
            }
            "InitialAdd" => {
                if !out.flags.contains(&CardFlag::StartInHand) {
                    out.flags.push(CardFlag::StartInHand);
                }
            }
            "PlayMovePositionTypeChange" => {
                out.flags.retain(|&f| f != CardFlag::Once);
            }
            "CostReduce" | "CostPenetrateReduce" => {
                out.cost.stamina = (out.cost.stamina - *val).max(0);
            }
            "CostAggressiveReduce" => {
                if let Some(c) = out.cost.resources.get_mut(&Resource::Motivation) {
                    *c = (*c - *val).max(0);
                }
            }
            "CostReviewReduce" => {
                if let Some(c) = out.cost.resources.get_mut(&Resource::Impression) {
                    *c = (*c - *val).max(0);
                }
            }
            "CostLessonBuffReduce" => {
                if let Some(c) = out.cost.resources.get_mut(&Resource::Focus) {
                    *c = (*c - *val).max(0);
                }
            }
            "CostParameterBuffReduce" => {
                if let Some(c) = out.cost.resources.get_mut(&Resource::Good) {
                    *c = (*c - *val).max(0);
                }
            }
            "CostParameterBuffMultiplePerTurnReduce" => {
                if let Some(c) = out.cost.resources.get_mut(&Resource::Perfect) {
                    *c = (*c - *val).max(0);
                }
            }
            "CostFullPowerPointReduce" => {
                if let Some(c) = out.cost.resources.get_mut(&Resource::Fullpower) {
                    *c = (*c - *val).max(0);
                }
            }
            _ => {
                had_complex = true;
            }
        }
    }

    if had_complex {
        if let Some(v) = variant {
            for line in &v.lines {
                if !entry.lines.contains(line) {
                    if let Some(eff) = parse_added_custom_line(line) {
                        out.rules.push(eff);
                    }
                }
            }
            if !v.lines.iter().any(|l| l.contains("使用可")) {
                out.use_if.clear();
            }
        } else {
            match opt.label.as_str() {
                "パラメータ追加" => adjust_score_or_push(&mut out.rules, 6),
                "元気追加" => adjust_gain_or_push(&mut out.rules, Resource::Genki, 4.0),
                "スキルカード使用数+" => out.rules.push(Effect::ExtraPlay { n: 1 }),
                "レッスン中1回の制限削除" => out.flags.retain(|&f| f != CardFlag::Once),
                "開始時手札に入る" => {
                    if !out.flags.contains(&CardFlag::StartInHand) {
                        out.flags.push(CardFlag::StartInHand);
                    }
                }
                _ => {}
            }
        }
    }

    out
}

// ───────────────────────────── gimmick compiler ─────────────────────────────

fn parse_gimmick_cond(cond: Option<&serde_json::Value>) -> Option<Cond> {
    let arr = cond?.as_array()?;
    let tag = arr.first()?.as_str()?;
    let val = arr.get(1).and_then(|v| v.as_i64()).unwrap_or(0) as f64;
    match tag {
        "ParameterBuff" => Some(Cond::Res {
            res: ValueSource::Good,
            op: CmpOp::Ge,
            value: 1.0,
        }),
        "ParameterBuffUp" => Some(Cond::Res {
            res: ValueSource::Good,
            op: CmpOp::Ge,
            value: val,
        }),
        "LessonBuffUp" => Some(Cond::Res {
            res: ValueSource::Focus,
            op: CmpOp::Ge,
            value: val,
        }),
        "ReviewUp" => Some(Cond::Res {
            res: ValueSource::Impression,
            op: CmpOp::Ge,
            value: val,
        }),
        "CardPlayAggressiveUp" => Some(Cond::Res {
            res: ValueSource::Motivation,
            op: CmpOp::Ge,
            value: val,
        }),
        "BlockUp" => Some(Cond::Res {
            res: ValueSource::Genki,
            op: CmpOp::Ge,
            value: val,
        }),
        "FullPowerPointGetSumUp" => Some(Cond::FullpowerTotalGe {
            op: CmpOp::Ge,
            value: val as i32,
            negate: false,
        }),
        "ConcentrationChangeCountUp" => Some(Cond::StanceCount {
            name: StanceKind::Strength,
            op: CmpOp::Ge,
            value: val as i32,
            negate: false,
        }),
        "PreservationChangeCountUp" => Some(Cond::StanceCount {
            name: StanceKind::Preserve,
            op: CmpOp::Ge,
            value: val as i32,
            negate: false,
        }),
        "FullPowerChangeCountUp" => Some(Cond::StanceCount {
            name: StanceKind::Fullpower,
            op: CmpOp::Ge,
            value: val as i32,
            negate: false,
        }),
        _ => None,
    }
}

fn parse_gimmick_action(text: &str) -> Option<Effect> {
    let body = text.split("場合、").last().unwrap_or(text).trim();
    if let Some(rest) = body.strip_prefix("パラメータ上昇量増加") {
        let pct = parse_first_int(rest)? as f64;
        return Some(Effect::Buff {
            kind: "score_boost".to_string(),
            value: pct,
            turns: None,
            per: String::new(),
        });
    }
    if let Some(rest) = body.strip_prefix("すべてのスキルカードのパラメータ値増加+") {
        let delta = parse_first_int(rest)?;
        return Some(Effect::CardMod(CardModData {
            scope: "all".to_string(),
            field: "param".to_string(),
            delta,
            limit: None,
        }));
    }
    if let Some(rest) = body.strip_prefix("熱意追加+") {
        let amt = parse_first_int(rest)? as f64;
        return Some(Effect::Gain {
            res: Resource::Enthusiasm,
            amount: amt,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        });
    }
    if body.starts_with("好印象1.3倍") {
        return Some(Effect::MulRes {
            res: Resource::Impression,
            factor: 1.3,
        });
    }
    if let Some(rest) = body.strip_prefix("好印象強化+") {
        let pct = parse_first_int(rest)? as f64;
        return Some(Effect::Buff {
            kind: "boost_impression".to_string(),
            value: pct,
            turns: None,
            per: String::new(),
        });
    }
    parse_added_custom_line(body)
}

/// Compile `produce_hajime_legend.json` lesson or exam gimmick objects into `StageSetup.events`.
pub fn compile_gimmicks(gimmicks: &[serde_json::Value]) -> BTreeMap<usize, Vec<Effect>> {
    let mut events: BTreeMap<usize, Vec<Effect>> = BTreeMap::new();
    for g in gimmicks {
        let turn = g.get("turn").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
        let text = g.get("text").and_then(|v| v.as_str()).unwrap_or("");
        if turn == 0 || text.is_empty() {
            continue;
        }
        let Some(eff) = parse_gimmick_action(text) else {
            continue;
        };
        let wrapped = match parse_gimmick_cond(g.get("cond")) {
            Some(cond) => Effect::If {
                cond,
                then: vec![eff],
            },
            None => eff,
        };
        events.entry(turn).or_default().push(wrapped);
    }
    events
}

// ───────────────────────────── config & loadout types ─────────────────────────────

/// Pre-W1 produce start choice in **定期公演『初』 レジェンド**.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum StartChoice {
    /// Choose `ブーストエキス` (+0 P).
    BoostExtract,
    /// The observed pre-W1 drink choice in the second Agitato campaign.
    Whey,
    /// Choose `+80 Pポイント` (no starting drink).
    ProducePoints80,
    /// Evaluate via `rank_drinks` on W1 deck and take `ブーストエキス` if positive.
    Auto,
}

impl Default for StartChoice {
    fn default() -> Self {
        Self::BoostExtract
    }
}

/// Support cards & memory loadout contributing starting stats, SP rate, and support items.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SupportLoadout {
    /// Extra Vo/Da/Vi stats added on top of `IdolPlanInfo.base_stats` at W1 start.
    pub initial_stats: StatInts,
    /// Extra starting P-points added at W1 start.
    pub initial_p_points: i32,
    /// Bonus max stamina added on top of `IdolPlanInfo.stamina`.
    pub bonus_max_stamina: i32,
    /// Additional SP lesson rate percentage points (0..100) added to `base_sp_rate`.
    pub sp_rate_bonus_pct: f64,
    /// Support Vo/Da/Vi parameter bonus % added on top of idol `growth_rate_permil / 10`.
    pub para_bonus_pct: StatMap,
    /// Memory cards seeded into the W1 starter deck.
    pub memory_cards: Vec<String>,
    /// Support P-items (resolved from `items.json`) active in all lessons and exams.
    pub support_items: Vec<String>,
    /// Whether the idol's signature P-item starts already upgraded (`+`).
    pub signature_item_upgraded: bool,
    /// Per-stat SP lesson rate bonus in percentage points (real support cards). When set it
    /// replaces `sp_rate_bonus_pct`.
    #[serde(default)]
    pub sp_rate_by_stat: Option<StatMap>,
    /// In-battle card upgrades (スキルカードサポート), one per equipped support card.
    #[serde(default)]
    pub battle_upgrades: Vec<BattleUpgradeSpec>,
    /// Produce-map skills (support card skills, memory abilities).
    #[serde(default)]
    pub triggers: Vec<MapTrigger>,
    /// Support events (fire in order, at random weeks; `loadout::support_event_window`).
    #[serde(default)]
    pub events: Vec<SupportEventSpec>,
    /// Memory abilities that put a status on the player at lesson / exam start.
    #[serde(default)]
    pub battle_enchants: Vec<BattleEnchant>,
    /// Customisation picks of memory cards (`customs.json` option levels), by deck name.
    #[serde(default)]
    pub memory_customs: BTreeMap<String, Vec<usize>>,
    /// Memory cards that drop after the midterm (`EndAuditionMid`).
    #[serde(default)]
    pub memory_cards_after_midterm: Vec<String>,
    /// 相談 P-drink discount in %.
    #[serde(default)]
    pub drink_discount_pct: f64,
    /// Effects of the loadout the simulator does not model.
    #[serde(default)]
    pub notes: Vec<String>,
}

impl Default for SupportLoadout {
    fn default() -> Self {
        Self {
            initial_stats: StatInts::new(100, 100, 140),
            initial_p_points: 60,
            bonus_max_stamina: 8,
            sp_rate_bonus_pct: 40.0,
            para_bonus_pct: StatMap::new(15.0, 15.0, 20.0),
            memory_cards: Vec::new(),
            support_items: Vec::new(),
            signature_item_upgraded: false,
            sp_rate_by_stat: None,
            battle_upgrades: Vec::new(),
            triggers: Vec::new(),
            events: Vec::new(),
            battle_enchants: Vec::new(),
            memory_customs: BTreeMap::new(),
            memory_cards_after_midterm: Vec::new(),
            drink_discount_pct: 0.0,
            notes: Vec::new(),
        }
    }
}

impl SupportLoadout {
    /// Build a realistic SSR support + memory loadout biased toward `info.stat_bias`.
    pub fn for_idol(info: &IdolPlanInfo) -> Self {
        let mut init = StatInts::new(90, 90, 90);
        let mut bonus = StatMap::uniform(12.0);
        if let Some(primary) = info.stat_bias.first() {
            match primary.as_str() {
                "vo" => {
                    init.vo = 150;
                    bonus.vo = 22.0;
                }
                "da" => {
                    init.da = 150;
                    bonus.da = 22.0;
                }
                _ => {
                    init.vi = 150;
                    bonus.vi = 22.0;
                }
            }
        }
        if let Some(secondary) = info.stat_bias.get(1) {
            match secondary.as_str() {
                "vo" => {
                    init.vo = 110;
                    bonus.vo = 16.0;
                }
                "da" => {
                    init.da = 110;
                    bonus.da = 16.0;
                }
                _ => {
                    init.vi = 110;
                    bonus.vi = 16.0;
                }
            }
        }
        Self {
            initial_stats: init,
            para_bonus_pct: bonus,
            ..Self::default()
        }
    }

    /// Realistic SSR support + Sense memory loadout for `葛城リーリヤ【Agitato】`
    /// (`+250` init stats, `+8` bonus max stamina = `36`, `+45%` SP rate, `+15%` para bonus,
    /// and 3 Sense memory cards: `国民的アイドル+`, `コール＆レスポンス+`, `シュプレヒコール+`).
    pub fn agitato_live_preset() -> Self {
        Self {
            initial_stats: StatInts::new(70, 80, 100),
            initial_p_points: 60,
            bonus_max_stamina: 8,
            sp_rate_bonus_pct: 45.0,
            para_bonus_pct: StatMap::uniform(15.0),
            memory_cards: vec![
                "国民的アイドル+".to_string(),
                "コール＆レスポンス+".to_string(),
                "シュプレヒコール+".to_string(),
            ],
            support_items: Vec::new(),
            signature_item_upgraded: false,
            ..Self::default()
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ChallengeExamBuff {
    Focus(i32),
    Impression(i32),
    Motivation(i32),
    StrengthParam(i32),
    FullpowerParam(i32),
}

/// How many times each Challenge P-item trigger has fired in a run (the game's `（プロデュース中N回）` caps).
///
/// Shared by the emulator and the live agent (via `gk-py`), so both raise the rival score the same way:
/// each trigger adds the item's `ライバルのスコアがN%増加` (see [`ChallengeLoadout::rival_mult_after`]).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ChallengeTriggers {
    /// Cards acquired this run (starter deck excluded); every 3rd fires the 3-card item.
    #[serde(default)]
    pub cards_acquired: u32,
    /// 17-card item triggers (a card acquired with the deck at 17+ cards), at most [`Self::MAX_ON_17`].
    #[serde(default)]
    pub slot1: u32,
    /// 授業 triggers, at most [`Self::MAX_SCHOOL_END`].
    #[serde(default)]
    pub school_end: u32,
    /// 3-card item triggers, at most [`Self::MAX_EVERY_3`].
    #[serde(default)]
    pub every3: u32,
}

impl ChallengeTriggers {
    pub const MAX_ON_17: u32 = 5;
    pub const MAX_SCHOOL_END: u32 = 3;
    pub const MAX_EVERY_3: u32 = 5;

    /// A card was acquired and the deck now holds `deck_len` cards. Returns `(fired 17-card, fired 3-card)`.
    pub fn on_card_acquired(&mut self, loadout: &ChallengeLoadout, deck_len: usize) -> (bool, bool) {
        self.cards_acquired += 1;
        let mut fire_17 = false;
        let mut fire_3 = false;
        if loadout.enabled
            && loadout.stat_on_17_stat.is_some()
            && deck_len >= 17
            && self.slot1 < Self::MAX_ON_17
        {
            self.slot1 += 1;
            fire_17 = true;
        }
        if loadout.enabled
            && loadout.every_3_cards_exam_buff.is_some()
            && self.cards_acquired % 3 == 0
            && self.every3 < Self::MAX_EVERY_3
        {
            self.every3 += 1;
            fire_3 = true;
        }
        (fire_17, fire_3)
    }

    /// A 授業 week ended. Returns whether the 授業 item fired.
    pub fn on_school_end(&mut self, loadout: &ChallengeLoadout) -> bool {
        if loadout.enabled
            && loadout.school_end_family.is_some()
            && self.school_end < Self::MAX_SCHOOL_END
        {
            self.school_end += 1;
            return true;
        }
        false
    }

    /// Rebuild exam effects from observed counters, using only equipped items.
    /// Both the simulator and the desktop picker consume this same calculation.
    pub fn exam_effects(&self, loadout: &ChallengeLoadout) -> Vec<Effect> {
        if !loadout.enabled {
            return Vec::new();
        }
        let school = self.school_end.min(Self::MAX_SCHOOL_END) as i32;
        let every3 = self.every3.min(Self::MAX_EVERY_3) as i32;
        let mut gains = [0; 5];
        for (buff, hits) in [
            (loadout.school_end_exam_buff, school),
            (loadout.every_3_cards_exam_buff, every3),
        ] {
            match buff {
                Some(ChallengeExamBuff::Focus(n)) => gains[0] += n * hits,
                Some(ChallengeExamBuff::Impression(n)) => gains[1] += n * hits,
                Some(ChallengeExamBuff::Motivation(n)) => gains[2] += n * hits,
                Some(ChallengeExamBuff::StrengthParam(n)) => gains[3] += n * hits,
                Some(ChallengeExamBuff::FullpowerParam(n)) => gains[4] += n * hits,
                None => {}
            }
        }
        let mut effects = Vec::new();
        for (res, amount) in [Resource::Focus, Resource::Impression, Resource::Motivation]
            .into_iter().zip(gains)
        {
            if amount > 0 {
                effects.push(Effect::Gain {
                    res, amount: amount as f64, mot_mult: 1.0, fixed: false, per_used: None, turns: None,
                });
            }
        }
        let value = loadout.every_3_cards_param_up_pct * every3 as f64;
        if value > 0.0 {
            effects.push(Effect::Buff {
                kind: "score_boost".to_string(), value, turns: None, per: String::new(),
            });
        }
        for (tag, delta) in [("strength", gains[3]), ("fullpower", gains[4])] {
            if delta > 0 {
                effects.push(Effect::CardMod(CardModData {
                    scope: format!("tag:{tag}"), field: "param".to_string(), delta, limit: None,
                }));
            }
        }
        effects
    }

    /// Rival score scaling for the exam now, from the triggers so far.
    pub fn rival_mult(&self, loadout: &ChallengeLoadout) -> f64 {
        loadout.rival_mult_after(self.slot1, self.school_end, self.every3)
    }
}

/// **チャレンジPアイテム** loadout (`メイクアップミラー`, `はつぼし手鏡（紫）`, `初星名刺ケース（橙）`, etc.).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChallengeLoadout {
    /// Set `false` to disable all Challenge P-items (ablation mode: +0 lesson cap, 1.0x rivals).
    pub enabled: bool,
    /// Explicit item names; when empty and `enabled == true`, defaults to `recommend_challenge_p_items`.
    pub items: Vec<String>,
    /// Total `+lesson_limit_up` added to `perfect_score` on `レジェンドレッスン` (`+90` for 3 SSRs).
    pub lesson_limit_up: i32,
    /// Rival score scaling once every trigger has fired (`2.25` for the 3 SSRs: `1 + 5·0.08 + 3·0.15 + 5·0.08`).
    /// The game adds each item's `ライバルのスコアがN%増加` per trigger (`（プロデュース中5回）`), so an exam sees
    /// only the triggers so far: [`ChallengeLoadout::rival_mult_after`].
    pub rival_score_mult: f64,
    /// Rival % added per trigger of the 17-card item (`メイクアップミラー`: `0.08`).
    #[serde(default)]
    pub rival_pct_on_17: f64,
    /// Rival % added per `school_end` trigger (`はつぼし手鏡（紫）`: `0.15`).
    #[serde(default)]
    pub rival_pct_school_end: f64,
    /// Rival % added per 3-card trigger (`初星名刺ケース（橙）`: `0.08`).
    #[serde(default)]
    pub rival_pct_every_3: f64,
    /// Rival % of items whose trigger is not modelled, applied from the start.
    #[serde(default)]
    pub rival_pct_flat: f64,
    /// Primary stat key (`"vo"` / `"da"` / `"vi"`) boosted `+15` up to 5× when acquiring card with `deck.len() >= 17`.
    pub stat_on_17_stat: Option<String>,
    /// Lesson family for Slot 2 `school_end` extra card pick (up to 3×).
    pub school_end_family: Option<String>,
    /// Exam-start resource/card-mod buff granted on each `school_end` trigger (up to 3×).
    pub school_end_exam_buff: Option<ChallengeExamBuff>,
    /// Exam-start buff granted every 3 cards acquired (up to 5×, plus `score_boost +3%` per trigger).
    pub every_3_cards_exam_buff: Option<ChallengeExamBuff>,
    /// Extra `score_boost %` per 3-card trigger (`3.0` for `初星名刺ケース`).
    pub every_3_cards_param_up_pct: f64,
}

impl Default for ChallengeLoadout {
    fn default() -> Self {
        Self {
            enabled: true,
            items: Vec::new(),
            lesson_limit_up: 90,
            rival_score_mult: 2.25,
            rival_pct_on_17: 0.08,
            rival_pct_school_end: 0.15,
            rival_pct_every_3: 0.08,
            rival_pct_flat: 0.0,
            stat_on_17_stat: Some("vi".to_string()),
            school_end_family: Some("parameter_buff".to_string()),
            school_end_exam_buff: Some(ChallengeExamBuff::Focus(1)),
            every_3_cards_exam_buff: Some(ChallengeExamBuff::Focus(1)),
            every_3_cards_param_up_pct: 3.0,
        }
    }
}

impl ChallengeLoadout {
    /// Disabled challenge loadout (`+0` lesson cap, `1.0x` rivals, no out-of-battle triggers).
    pub fn disabled() -> Self {
        Self {
            enabled: false,
            items: Vec::new(),
            lesson_limit_up: 0,
            rival_score_mult: 1.0,
            rival_pct_on_17: 0.0,
            rival_pct_school_end: 0.0,
            rival_pct_every_3: 0.0,
            rival_pct_flat: 0.0,
            stat_on_17_stat: None,
            school_end_family: None,
            school_end_exam_buff: None,
            every_3_cards_exam_buff: None,
            every_3_cards_param_up_pct: 0.0,
        }
    }

    /// Rival score scaling after `on_17` / `school_end` / `every_3` triggers (each item's % once per trigger).
    pub fn rival_mult_after(&self, on_17: u32, school_end: u32, every_3: u32) -> f64 {
        if !self.enabled {
            return 1.0;
        }
        1.0 + self.rival_pct_flat
            + self.rival_pct_on_17 * on_17 as f64
            + self.rival_pct_school_end * school_end as f64
            + self.rival_pct_every_3 * every_3 as f64
    }

    /// Derive the exact optimal 3 SSR Challenge P-items and their triggers for `info`.
    pub fn recommended_for(info: &IdolPlanInfo) -> Self {
        let items = recommend_challenge_p_items(info);
        Self::from_items(items, info)
    }

    /// Apply the start-of-produce parameter bonus once, returning only
    /// the battle rules to install at the start of each lesson. Percentages
    /// come from the installed item rules, independent of the idol's plan.
    fn apply_textbooks(
        &self,
        rules: &BTreeMap<String, ItemRule>,
        support: &mut SupportLoadout,
    ) -> Result<Vec<Effect>, ProduceError> {
        let mut effects = Vec::new();
        if !self.enabled {
            return Ok(effects);
        }
        for name in &self.items {
            let Some(subject) = name.strip_suffix("の教科書") else { continue };
            let Some(stat) = ["vo", "da", "vi"].into_iter().find(|k| stat_jp(k) == subject) else {
                continue;
            };
            let percent = |prefix: &str| {
                rules.get(name)
                    .and_then(|item| item.source_text.iter().find_map(|line| {
                        line.strip_prefix(prefix)?.strip_suffix('%')?.parse::<f64>().ok()
                    }))
                    .filter(|v| v.is_finite() && *v >= 0.0)
                    .ok_or_else(|| ProduceError::InvalidConfig(format!(
                        "missing {prefix} percentage for {name} in items.json"
                    )))
            };
            let growth = percent(&format!("{subject}パラメータボーナス+"))?;
            let value = percent("以降のレッスン開始時のみ、パラメータ上昇量増加")?;
            support.para_bonus_pct.set(stat, support.para_bonus_pct.get(stat) + growth);
            effects.push(Effect::Buff {
                kind: "score_boost".into(),
                value,
                turns: None,
                per: String::new(),
            });
        }
        Ok(effects)
    }

    /// Construct a `ChallengeLoadout` from an explicit list of Challenge P-item names.
    pub fn from_items(items: Vec<String>, _info: &IdolPlanInfo) -> Self {
        if items.is_empty() {
            return Self::disabled();
        }
        let mut out = Self {
            enabled: true,
            items: items.clone(),
            lesson_limit_up: 0,
            rival_score_mult: 1.0,
            rival_pct_on_17: 0.0,
            rival_pct_school_end: 0.0,
            rival_pct_every_3: 0.0,
            rival_pct_flat: 0.0,
            stat_on_17_stat: None,
            school_end_family: None,
            school_end_exam_buff: None,
            every_3_cards_exam_buff: None,
            every_3_cards_param_up_pct: 0.0,
        };
        let mut rival_pct = 0.0;
        for name in &items {
            match name.as_str() {
                "メイクアップミラー" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_on_17 = 0.08;
                    rival_pct += 0.08 * 5.0;
                    out.stat_on_17_stat = Some("vi".to_string());
                }
                "ポータブルスピーカー" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_on_17 = 0.08;
                    rival_pct += 0.08 * 5.0;
                    out.stat_on_17_stat = Some("da".to_string());
                }
                "ボイスレコーダー" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_on_17 = 0.08;
                    rival_pct += 0.08 * 5.0;
                    out.stat_on_17_stat = Some("vo".to_string());
                }
                "はつぼし手鏡（紫）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_school_end = 0.15;
                    rival_pct += 0.15 * 3.0;
                    out.school_end_family = Some("parameter_buff".to_string());
                    out.school_end_exam_buff = Some(ChallengeExamBuff::Focus(1));
                }
                "プロデュース本（紫）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_school_end = 0.15;
                    rival_pct += 0.15 * 3.0;
                    out.school_end_family = Some("lesson_buff".to_string());
                    out.school_end_exam_buff = Some(ChallengeExamBuff::Focus(1));
                }
                "初星チャーム（黄）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_school_end = 0.15;
                    rival_pct += 0.15 * 3.0;
                    out.school_end_family = Some("review".to_string());
                    out.school_end_exam_buff = Some(ChallengeExamBuff::Impression(1));
                }
                "アイドルレポ（赤）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_school_end = 0.15;
                    rival_pct += 0.15 * 3.0;
                    out.school_end_family = Some("card_play_aggressive".to_string());
                    out.school_end_exam_buff = Some(ChallengeExamBuff::Motivation(1));
                }
                "イヤリング（水色）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_school_end = 0.15;
                    rival_pct += 0.15 * 3.0;
                    out.school_end_family = Some("concentration".to_string());
                    out.school_end_exam_buff = Some(ChallengeExamBuff::StrengthParam(2));
                }
                "業界レポ（水色）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_school_end = 0.15;
                    rival_pct += 0.15 * 3.0;
                    out.school_end_family = Some("full_power".to_string());
                    out.school_end_exam_buff = Some(ChallengeExamBuff::FullpowerParam(2));
                }
                "初星名刺ケース（橙）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_every_3 = 0.08;
                    rival_pct += 0.08 * 5.0;
                    out.every_3_cards_exam_buff = Some(ChallengeExamBuff::Focus(1));
                    out.every_3_cards_param_up_pct = 3.0;
                }
                "初星名刺ケース（白）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_every_3 = 0.08;
                    rival_pct += 0.08 * 5.0;
                    out.every_3_cards_exam_buff = Some(ChallengeExamBuff::Motivation(1));
                    out.every_3_cards_param_up_pct = 3.0;
                }
                "初星名刺ケース（黒）" => {
                    out.lesson_limit_up += 30;
                    out.rival_pct_every_3 = 0.08;
                    rival_pct += 0.08 * 5.0;
                    out.every_3_cards_exam_buff = Some(ChallengeExamBuff::FullpowerParam(2));
                    out.every_3_cards_param_up_pct = 3.0;
                }
                "ビジュアルの教科書" | "ダンスの教科書" | "ボーカルの教科書" => {
                    // ProduceItemChallengeGroup, produce_006 group_001,
                    // pitem_00-1-048..050. The cap is absent from item text.
                    out.lesson_limit_up += 20;
                    rival_pct += 0.15;
                    out.rival_pct_flat += 0.15;
                }
                _ => {
                    out.lesson_limit_up += 30;
                    rival_pct += 0.08;
                    out.rival_pct_flat += 0.08;
                }
            }
        }
        out.rival_score_mult = 1.0 + rival_pct;
        out
    }
}

/// Observed reward controls are distinct from the limited removal/redraw
/// controls. Outing pages remain unverified.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RewardPolicy {
    #[default]
    Observed,
    /// Reproduce the old free skip on the allowance in a controlled replay.
    Legacy,
    /// Sensitivity bound for pages where availability is still unknown.
    Mandatory,
}

impl RewardPolicy {
    fn can_skip(self, confirmed_mandatory: bool) -> bool {
        match self {
            Self::Legacy => true,
            Self::Observed => !confirmed_mandatory,
            Self::Mandatory => false,
        }
    }
}

/// Complete configuration for simulating an 18-week **定期公演『初』 レジェンド** produce run.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct ProduceSimConfig {
    /// Retain the pre-reconciliation simulator for paired historical controls.
    #[serde(default)]
    pub legacy_mechanics: bool,
    /// Opt in to conditional evaluation after a completed midterm.
    #[serde(default)]
    pub rank_by_evaluation: bool,
    /// Offline only. Compare post-midterm activity venues through the final grade.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub plan_activities: bool,
    /// Offline second pass over actual reward finalists, with searched future exams.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub plan_deck: bool,
    /// Explicit pre-memory roster, including the idol skill, for a recorded start.
    #[serde(default)]
    pub opening_deck: Option<Vec<String>>,
    /// Idol full name, card name, or ID (default `"葛城リーリヤ【Agitato】"`).
    pub idol: String,
    /// Optional explicit support loadout (`None` derives from `SupportLoadout::for_idol`).
    pub support: Option<SupportLoadout>,
    /// Optional explicit challenge loadout (`None` derives from `ChallengeLoadout::recommended_for`).
    pub challenge: Option<ChallengeLoadout>,
    /// Fix the item chosen after a passed midterm for a replay. Without a
    /// recording, rotate compatible rewards across seeds for sensitivity.
    #[serde(default)]
    pub midterm_item: Option<String>,
    /// Scenario budget of ordinary card-offer redraws. Opt in explicitly
    /// until a committed live redraw and the resulting distribution are known.
    #[serde(default)]
    pub offer_rerolls: u32,
    /// Availability of a free skip on ordinary rewards.
    #[serde(default)]
    pub reward_policy: RewardPolicy,
    /// Pre-W1 start choice (`BoostExtract` vs `ProducePoints80` vs `Auto`).
    pub start_choice: StartChoice,
    /// Base SP lesson occurrence probability before `support.sp_rate_bonus_pct`
    /// (`DEFAULT_BASE_SP_RATE = 0.10`; `LEGACY_BASE_SP_RATE = 0.25` when `legacy_mechanics` is true).
    pub base_sp_rate: f64,
    /// Coupled deals per `rank_cards` / `rank_drinks` / `rank_upgrades` / `rank_deletes` / `rank_customs` call.
    pub deals: usize,
    /// Inner workers passed to `RolloutOptions` (keep `1` when running batch runs in parallel).
    pub inner_workers: usize,
    /// Weekly schedule heuristic parameters (`pick::WeekHeuristicParams`).
    pub week_params: WeekHeuristicParams,
    /// Enable `BattleUtility` (`ScoreCurve` + dynamic `v_hp` + drink conservation) in battles
    /// and `marginal_hp_eval`-aware schedule decisions (default `true`).
    pub use_battle_utility: bool,
    /// Record per-week trace in `ProduceRunResult.trace`.
    pub record_trace: bool,
    /// Rollouts per decision in the midterm and final (`None`: as lessons). Default 128: at 16 the emulator
    /// failed 5 of 6 midterms that 128 passed on the same exam state (2026-12-12), and the live agent searches
    /// for a second per play, far more than either.
    #[serde(default)]
    pub exam_rollouts: Option<usize>,
    /// Rollouts per decision in lessons (`None`: `deals · 2` clamped to 16–48).
    #[serde(default)]
    pub lesson_rollouts: Option<usize>,
    /// Producer level (プロデューサーLv): cards whose `unlockProducerLevel` is above it are never
    /// offered (e.g. 天賦の才 70, 精神統一 74). Default `DEFAULT_PRODUCER_LEVEL`.
    #[serde(default = "default_producer_level")]
    pub producer_level: u32,
    /// Optional per-loadout base heuristic weights (`None` uses plan/deck defaults).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_weights: Option<PlanWeights>,
    /// Optional per-loadout battle rollout policy mode (`None` / `Auto` uses plan/deck routing).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub battle_policy: Option<BattlePolicyMode>,
}

/// Default base SP lesson occurrence probability before support SP bonuses.
/// Calibrated from live 白線 runs (30 lesson weeks: Vo 13.3% / Da 30.0% / Vi 43.3%
/// with support bonuses +0% / +21% / +42%).
pub const DEFAULT_BASE_SP_RATE: f64 = 0.10;

/// Legacy pre-Wave-21C base SP lesson occurrence probability retained for `legacy_mechanics`.
pub const LEGACY_BASE_SP_RATE: f64 = 0.25;

/// The user's producer level (2026-12-27).
pub const DEFAULT_PRODUCER_LEVEL: u32 = 61;

/// Minimum coupled rollout deals for inner `shop_stock` / `finish_training` decisions
/// under `InnerPolicy::Full` and on W17 (`is_final_visit`), preventing low-deal winner's curse.
pub(super) const SHOP_TRAINING_MIN_DEALS: usize = 6;
/// Minimum coupled rollout deals for pre-solved W17 `特別指導` (`pre_solve_w17_training`)
/// in `sim/terminal.rs`, cutting MC sampling SE on the sole pre-Final training visit.
pub(super) const W17_TRAINING_MIN_DEALS: usize = 32;
/// Minimum coupled rollout deals for mid-campaign (`!is_final_visit`) inner `shop_stock` /
/// `finish_training` decisions under `InnerPolicy::FastInner` (still `>= 4` for LCB gating).
pub(super) const SHOP_TRAINING_FAST_INNER_MIN_DEALS: usize = 4;
/// LCB z-multiplier (`delta - z * se > 0`) for inner `shop_stock` / `finish_training`
/// decisions whenever `opts.deals >= 4`.
pub(super) const SHOP_TRAINING_LCB_Z: f64 = 0.5;

fn default_producer_level() -> u32 {
    DEFAULT_PRODUCER_LEVEL
}

impl ProduceSimConfig {
    /// Effective base SP lesson probability: returns [`LEGACY_BASE_SP_RATE`] (`0.25`) when
    /// `legacy_mechanics` is enabled and `base_sp_rate` is at [`DEFAULT_BASE_SP_RATE`] (`0.10`),
    /// otherwise returns `self.base_sp_rate`.
    pub fn effective_base_sp_rate(&self) -> f64 {
        if self.legacy_mechanics && (self.base_sp_rate - DEFAULT_BASE_SP_RATE).abs() < 1e-12 {
            LEGACY_BASE_SP_RATE
        } else {
            self.base_sp_rate
        }
    }
}

impl Default for ProduceSimConfig {
    fn default() -> Self {
        Self {
            legacy_mechanics: false,
            rank_by_evaluation: false,
            plan_activities: false,
            plan_deck: false,
            opening_deck: None,
            idol: "葛城リーリヤ【Agitato】".to_string(),
            support: None,
            challenge: None,
            midterm_item: None,
            offer_rerolls: 0,
            reward_policy: RewardPolicy::default(),
            start_choice: StartChoice::default(),
            base_sp_rate: DEFAULT_BASE_SP_RATE,
            deals: 8,
            inner_workers: 1,
            week_params: WeekHeuristicParams::legend(),
            use_battle_utility: true,
            record_trace: false,
            exam_rollouts: Some(128),
            lesson_rollouts: None,
            producer_level: DEFAULT_PRODUCER_LEVEL,
            plan_weights: None,
            battle_policy: None,
        }
    }
}

/// One week's snapshot in `ProduceRunResult.trace`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WeekTrace {
    /// Only present for the experimental weekly planner.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub activity: Option<activity::Decision>,
    pub week: u32,
    pub action: String,
    pub detail: String,
    pub stats: [i32; 3],
    pub stamina: i32,
    pub max_stamina: i32,
    pub p_points: i32,
    pub deck_size: usize,
    pub drinks: Vec<String>,
}

/// One exam as the emulator played it (`ProduceRunResult.exams`), for failure analysis.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ExamTrace {
    pub kind: String,
    /// Stats and 体力 at the exam's start (after the pre-exam 70 % recovery).
    pub stats: [i32; 3],
    pub stamina: i32,
    pub max_stamina: i32,
    pub deck: Vec<String>,
    pub drinks: Vec<String>,
    pub drinks_left: Vec<String>,
    /// Vo/Da/Vi multipliers and each turn's type.
    pub mults: [f64; 3],
    pub turn_types: Vec<String>,
    pub rival_mult: f64,
    /// The rivals' drawn (scaled) scores and the score to beat for `rank_threshold`.
    pub rivals: Vec<i64>,
    pub pass_line: i64,
    pub score: i64,
    pub rank: u8,
    pub end_stamina: i32,
}

/// One simulated ordinary skill-card redraw decision. Scores use the next
/// exam's units. The replacement is sampled only after the spend decision.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OfferRerollTrace {
    pub week: u32,
    pub offers: Vec<String>,
    pub budget_before: u32,
    pub future_pages: usize,
    pub current_best: f64,
    pub expected_best: f64,
    pub reserve_cost: f64,
    pub uncertainty_margin: f64,
    pub replacement: Option<Vec<String>>,
}

fn zero_count(count: &u32) -> bool {
    *count == 0
}

/// Result of one full (or early-failed at W10) 18-week **定期公演『初』 レジェンド** simulation.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ProduceRunResult {
    pub seed: u64,
    pub idol: String,
    pub eval_score: i32,
    pub grade: String,
    pub eval_breakdown: EvalBreakdown,
    pub stats: [i32; 3],
    pub midterm_score: i64,
    pub midterm_rank: u8,
    pub final_score: i64,
    pub final_rank: u8,
    pub rests_used: u32,
    pub min_hp_reached: i32,
    pub failed_week: Option<u32>,
    pub deck_size: usize,
    pub custom_count: usize,
    pub upgrade_count: i32,
    pub delete_count: i32,
    pub final_p_points: i32,
    pub final_deck: Vec<String>,
    pub final_drinks: Vec<String>,
    pub trace: Vec<WeekTrace>,
    #[serde(default)]
    pub exams: Vec<ExamTrace>,
    /// Every skill card that entered the deck (week 0 = the starting deck).
    #[serde(default)]
    pub acquisitions: Vec<CardAcquisition>,
    /// Every skill card offered (lesson / 授業 / おでかけ / 活動支給 rewards, 相談 shelves,
    /// challenge picks), base name, by week.
    #[serde(default)]
    pub offers: Vec<CardOffer>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub offer_rerolls: Vec<OfferRerollTrace>,
    /// Actual retained pages submitted to the optional paired second pass.
    #[serde(default, skip_serializing_if = "zero_count")]
    pub deck_decisions: u32,
    /// Completed comparisons that changed the first-pass winner.
    #[serde(default, skip_serializing_if = "zero_count")]
    pub deck_overrides: u32,
    /// Failed comparisons that retained the first-pass winner.
    #[serde(default, skip_serializing_if = "zero_count")]
    pub deck_failures: u32,
    /// Support events as they fired, with the cards they deleted.
    #[serde(default)]
    pub support_events: Vec<SupportEventFired>,
    /// How often each loadout map trigger fired (`source`, `text`, count; fired ones only).
    #[serde(default)]
    pub trigger_fires: Vec<(String, String, u32)>,
}

/// A support event that fired (`ProduceRunResult.support_events`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SupportEventFired {
    pub week: u32,
    pub source: String,
    pub number: u32,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub deleted: Vec<String>,
}

/// A skill card entering the deck.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CardAcquisition {
    /// Base name (no `+`).
    pub card: String,
    pub week: u32,
    pub upgraded: bool,
    /// `start`, `memory`, `pick`, `shop`, `change`, `event`, `upgrade`.
    pub source: String,
}

/// A skill card offered to the player.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CardOffer {
    pub card: String,
    pub week: u32,
    /// Offered already upgraded (`+`).
    #[serde(default)]
    pub upgraded: bool,
}

/// Aggregated statistics over a batch of simulated produce runs.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BatchSummary {
    pub count: usize,
    pub midterm_pass_count: usize,
    pub final_pass_count: usize,
    pub midterm_pass_rate: f64,
    pub final_pass_rate: f64,
    pub grade_counts: BTreeMap<String, usize>,
    pub rate_s_or_above: f64,
    pub rate_ss_or_above: f64,
    pub rate_ss_plus_or_above: f64,
    pub rate_sss_or_above: f64,
    pub rate_sss_plus_or_above: f64,
    pub rate_ssss: f64,
    pub mean_eval: f64,
    pub p10_eval: f64,
    pub p50_eval: f64,
    pub p90_eval: f64,
    pub mean_stats: [f64; 3],
    pub mean_midterm_score: f64,
    pub mean_final_score: f64,
    pub mean_rests_used: f64,
    pub mean_deck_size: f64,
    pub mean_custom_count: f64,
    pub elapsed_secs: f64,
}

// ───────────────────────────── skill-card offer model ─────────────────────────────
//
// What master data fixes (gakumasu-diff, docs/architecture.md "Skill-card offers"):
// - the pool: `act` / `men` cards of the idol's plan and フリー, R / SR / SSR (`is_offer_pool_id`);
// - 授業 / おでかけ offer from a family pool the player picks (`ProduceStepEventSuggestion`
//   `…-get_parameter_buff` / `…-get_lesson_buff` → `p_rd-produce-006-event_{school,activity}-…-exam_<family>`),
//   lesson rewards, 活動支給 and 相談 name no family;
// - legend cards come only from the after-midterm event (`ProduceStepEventDetail`
//   `…after-audition-mid-normal-0N` → `p_rd-card_set-legend-produce_006-all`, the plan's
//   `ProduceLegendProduceCard` set, pick one; `ProduceSetting.maxLegendProduceCardCount` = 1).
// The `p_rd-*` reward tables themselves (rarity rates, upgrade chance, family pool contents) are
// server-side. The constants below are fitted to the live offers (tools/produce/offer_fit.py).

/// Rarity mix of one offered card, [R, SR, SSR]. Fitted to the 41 non-legend cards the live runs of
/// 2026-12-11 were offered (R 15 / SR 22 / SSR 4); assumption, not master data.
pub const OFFER_RARITY_WEIGHTS: [f64; 3] = [0.35, 0.55, 0.10];

/// Base chance an offered card comes already upgraded (`+`), by offer source.
///
/// Fitted across 6 live `初` Legend campaigns (`葛城リーリヤ【白線】`):
/// - Lesson (`W4, 7, 12, 14, 16`) & Consult: 10% (live 9/119 = 7.6%)
/// - School (`授業` + Challenge `school_end`): 50% (live 80/150 = 53.3%)
/// - Activity / Allowance (`おでかけ` / `活動支給`): 55% (live 35/61 = 57.4%)
/// - Midterm Legend (`W10` reward): 0% (never `+`, handled by `legend_offer`)
pub const OFFER_UPGRADED_P: f64 = 0.10;
pub const OFFER_UPGRADED_P_SCHOOL: f64 = 0.50;
pub const OFFER_UPGRADED_P_ACTIVITY: f64 = 0.55;
pub const OFFER_UPGRADED_P_MIDTERM_LEGEND: f64 = 0.0;

/// Week at which the idol's signature P-item upgrades to `+` during a produce run.
///
/// In 6/6 live `初` Legend runs, the idol's signature P-item (`夢へのライフログ` →
/// `夢へのライフログ+`) upgrades between W7 and W10 before Midterm. Upgrading at W8
/// (with a W10 Midterm fallback for mid-run snapshots resumed at W9) keeps W4/W7
/// lessons on the base item while Midterm and Final exams use the `+` signature item.
pub const SIGNATURE_ITEM_UPGRADE_WEEK: u32 = 8;

/// Origin of a skill-card offer, which controls its `+` upgrade probability.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OfferOrigin {
    /// Lesson rewards, 相談 shelf, support-event 「基本」 change (`OFFER_UPGRADED_P` = 0.10).
    LessonOrConsult,
    /// 授業 menu card reward and Challenge `school_end` pick (`OFFER_UPGRADED_P_SCHOOL` = 0.50).
    School,
    /// おでかけ menu card reward and 活動支給 card reward (`OFFER_UPGRADED_P_ACTIVITY` = 0.55).
    Activity,
}

impl OfferOrigin {
    pub const fn upgraded_p(self, legacy_mechanics: bool) -> f64 {
        if legacy_mechanics {
            return OFFER_UPGRADED_P;
        }
        match self {
            Self::LessonOrConsult => OFFER_UPGRADED_P,
            Self::School => OFFER_UPGRADED_P_SCHOOL,
            Self::Activity => OFFER_UPGRADED_P_ACTIVITY,
        }
    }
}

/// Where an offer comes from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OfferSource<'a> {
    /// Whole plan pool: lesson reward, 活動支給, 相談 shelf, support-event 「基本」 change.
    Plan,
    /// One family's pool (授業 / おでかけ get or change, Challenge `school_end`).
    Family(&'a str),
}

/// Card families a card belongs to for the family pools: its compiled effects
/// (`classify_card_families`) plus any mention of the family's status in its master text
/// (「好調状態の場合、使用可」, 「好調消費1ターン」 count for 好調). The server's pools are not in
/// the master; this is the assumption (checked against the three live 授業 offers, all 好調).
pub fn offer_families(card: &Card, lines: &[String]) -> Vec<&'static str> {
    let mut fams = classify_card_families(card);
    let words: &[(&str, &[&str])] = &[
        ("parameter_buff", &["好調"]),
        ("lesson_buff", &["集中"]),
        ("review", &["好印象"]),
        ("card_play_aggressive", &["やる気"]),
        ("concentration", &["強気", "のんびり"]),
        ("full_power", &["全力", "温存"]),
    ];
    for (fam, ws) in words {
        if !fams.contains(fam) && lines.iter().any(|l| ws.iter().any(|w| l.contains(w))) {
            fams.push(fam);
        }
    }
    fams
}

#[derive(Debug, Clone)]
struct CardPools {
    by_rarity: [Vec<String>; 3], // [R, SR, SSR]
    by_family: BTreeMap<String, [Vec<String>; 3]>,
    /// The plan's legend cards (after-midterm pick).
    legend: Vec<String>,
}

fn classify_card_families(card: &Card) -> Vec<&'static str> {
    let mut fams = Vec::new();
    let has = |res: Resource| -> bool {
        let mut found = false;
        gk_rules::walk_effects(&card.effects, &mut |e| match e {
            Effect::Gain { res: r, .. } if *r == res => found = true,
            _ => {}
        });
        found
    };
    let has_score_pct = |src: ValueSource| -> bool {
        let mut found = false;
        gk_rules::walk_effects(&card.effects, &mut |e| match e {
            Effect::ScorePct { res: r, .. } if *r == src => found = true,
            _ => {}
        });
        found
    };
    let has_stance = |kind: StanceKind| -> bool {
        let mut found = false;
        gk_rules::walk_effects(&card.effects, &mut |e| match e {
            Effect::Stance { kind: k, .. } if *k == kind => found = true,
            _ => {}
        });
        found
    };

    match card.plan.as_str() {
        "センス" | "フリー" => {
            if has(Resource::Good) || has(Resource::Perfect) {
                fams.push("parameter_buff");
            }
            if has(Resource::Focus) {
                fams.push("lesson_buff");
            }
        }
        _ => {}
    }
    match card.plan.as_str() {
        "ロジック" | "フリー" => {
            if has(Resource::Impression) || has_score_pct(ValueSource::Impression) {
                fams.push("review");
            }
            if has(Resource::Motivation)
                || has_score_pct(ValueSource::Motivation)
                || has_score_pct(ValueSource::Genki)
            {
                fams.push("card_play_aggressive");
            }
        }
        _ => {}
    }
    match card.plan.as_str() {
        "アノマリー" | "フリー" => {
            if has_stance(StanceKind::Strength) || has_stance(StanceKind::Leisure) {
                fams.push("concentration");
            }
            if has(Resource::Fullpower) || has_stance(StanceKind::Preserve) {
                fams.push("full_power");
            }
        }
        _ => {}
    }
    fams
}

fn rarity_slot(rarity: &str) -> Option<usize> {
    if rarity.eq_ignore_ascii_case("R") {
        Some(0)
    } else if rarity.eq_ignore_ascii_case("SR") {
        Some(1)
    } else if rarity.eq_ignore_ascii_case("SSR") {
        Some(2)
    } else {
        None
    }
}

impl CardPools {
    fn build(
        plan: &str,
        family: &str,
        cards: &BTreeMap<String, Card>,
        master: &ProduceMaster,
        index: Option<&MasterCardIndex>,
        producer_level: u32,
    ) -> Self {
        let unlocked = |name: &str| index.is_none_or(|ix| ix.unlock_plv_of(name) <= producer_level);
        let mut sig_cards: HashSet<String> = HashSet::new();
        for idol in master.idols.values() {
            if !idol.signature_card_name.is_empty() {
                sig_cards.insert(idol.signature_card_name.clone());
                sig_cards.insert(format!("{}+", idol.signature_card_name));
            }
        }
        let pool_names = index.map(|ix| ix.offer_pool_names());
        let no_lines: Vec<String> = Vec::new();

        let mut by_rarity: [Vec<String>; 3] = Default::default();
        let mut by_family: BTreeMap<String, [Vec<String>; 3]> = BTreeMap::new();

        for (name, card) in cards {
            if card.upgraded
                || card.card_type == CardType::Trouble
                || name.contains("の基本")
                || sig_cards.contains(name)
            {
                continue;
            }
            if card.plan != plan && card.plan != "フリー" {
                continue;
            }
            // Support-event and idol-own cards never appear in random offers.
            if pool_names.as_ref().is_some_and(|p| !p.contains(name.as_str())) {
                continue;
            }
            // Not unlocked at this producer level.
            if !unlocked(name) {
                continue;
            }
            let Some(ri) = rarity_slot(&card.rarity) else {
                continue;
            };
            by_rarity[ri].push(name.clone());
            let lines = index.and_then(|ix| ix.lines_of(name)).unwrap_or(&no_lines);
            for fam in offer_families(card, lines) {
                by_family
                    .entry(fam.to_string())
                    .or_default()[ri]
                    .push(name.clone());
            }
        }

        let legend: Vec<String> = master
            .scenario
            .legend_cards
            .get(specialty_to_family(family))
            .or_else(|| master.scenario.legend_cards.values().next())
            .map(|list| {
                list.iter()
                    .map(|c| c.name.clone())
                    .filter(|n| cards.get(n).is_some_and(|c| c.plan == plan || c.plan == "フリー"))
                    .filter(|n| unlocked(n))
                    .collect()
            })
            .unwrap_or_default();

        Self {
            by_rarity,
            by_family,
            legend,
        }
    }

    /// Three distinct cards from `source`'s pool: rarity by `OFFER_RARITY_WEIGHTS` (a rarity the pool
    /// lacks is redrawn), then uniform within it; a `unique` card already held is skipped; each comes
    /// upgraded with `OFFER_UPGRADED_P`.
    fn sample_3(
        &self,
        rng: &mut Rng,
        source: OfferSource,
        deck: &[String],
        cards: &BTreeMap<String, Card>,
    ) -> Vec<String> {
        self.sample_3_with_upgrade_p(rng, source, deck, cards, OFFER_UPGRADED_P)
    }

    /// Like `sample_3`, with an explicit source-specific `+` upgrade probability.
    fn sample_3_with_upgrade_p(
        &self,
        rng: &mut Rng,
        source: OfferSource,
        deck: &[String],
        cards: &BTreeMap<String, Card>,
        upgraded_p: f64,
    ) -> Vec<String> {
        let pools = match source {
            OfferSource::Family(f) => self
                .by_family
                .get(specialty_to_family(f))
                .filter(|p| p.iter().any(|v| !v.is_empty()))
                .unwrap_or(&self.by_rarity),
            OfferSource::Plan => &self.by_rarity,
        };
        let mut picked: Vec<String> = Vec::with_capacity(3);
        let mut seen: HashSet<String> = HashSet::new();
        let mut attempts = 0;
        while picked.len() < 3 && attempts < 64 {
            attempts += 1;
            let u = rng.next_f64();
            let ri = if u < OFFER_RARITY_WEIGHTS[0] {
                0
            } else if u < OFFER_RARITY_WEIGHTS[0] + OFFER_RARITY_WEIGHTS[1] {
                1
            } else {
                2
            };
            let pool = &pools[ri];
            if pool.is_empty() {
                continue;
            }
            let cand = pool[rng.gen_range(pool.len())].clone();
            if cards.get(&cand).is_some_and(|c| c.unique)
                && deck.iter().any(|d| d.trim_end_matches('+') == cand)
            {
                continue;
            }
            if !seen.insert(cand.clone()) {
                continue;
            }
            let up = format!("{cand}+");
            if rng.next_f64() < upgraded_p && cards.contains_key(&up) {
                picked.push(up);
            } else {
                picked.push(cand);
            }
        }
        picked
    }

    /// The after-midterm legend pick: every plan legend card not yet held, while under `max_legend`.
    fn legend_offer(&self, deck: &[String], cards: &BTreeMap<String, Card>, max_legend: usize) -> Vec<String> {
        let held = deck
            .iter()
            .filter(|n| cards.get(n.as_str()).is_some_and(|c| c.rarity.eq_ignore_ascii_case("legend")))
            .count();
        if held >= max_legend {
            return Vec::new();
        }
        self.legend
            .iter()
            .filter(|l| !deck.iter().any(|d| d.trim_end_matches('+') == l.as_str()))
            .cloned()
            .collect()
    }
}

#[derive(Debug, Clone)]
pub(crate) struct DrinkPools {
    by_rarity: [Vec<String>; 3], // [R, SR, SSR]
}

impl DrinkPools {
    pub(crate) fn build(plan: &str, drinks: &BTreeMap<String, Drink>) -> Self {
        let mut by_rarity: [Vec<String>; 3] = Default::default();
        for (name, drink) in drinks {
            if drink.plan != plan && drink.plan != "フリー" {
                continue;
            }
            // Skip duplicate OCR-lookalike keys (`アイスコーヒ一` vs `アイスコーヒー`)
            if name.ends_with('一') && drinks.contains_key(&format!("{}ー", name.trim_end_matches('一'))) {
                continue;
            }
            if let Some(ri) = rarity_slot(&drink.rarity) {
                by_rarity[ri].push(name.clone());
            }
        }
        Self { by_rarity }
    }

    pub(crate) fn sample_3(&self, rng: &mut Rng, sr_plus_only: bool, sp_boost: bool) -> Vec<String> {
        let mut picked = Vec::with_capacity(3);
        let mut seen = HashSet::new();
        let mut attempts = 0;
        while picked.len() < 3 && attempts < 40 {
            attempts += 1;
            let u = rng.next_f64();
            let ri = if sr_plus_only {
                if u < 0.72 { 1 } else { 2 }
            } else if sp_boost {
                if u < 0.35 {
                    0
                } else if u < 0.78 {
                    1
                } else {
                    2
                }
            } else if u < 0.52 {
                0
            } else if u < 0.87 {
                1
            } else {
                2
            };
            let pool = if self.by_rarity[ri].is_empty() {
                &self.by_rarity[1]
            } else {
                &self.by_rarity[ri]
            };
            if pool.is_empty() {
                continue;
            }
            let cand = pool[rng.gen_range(pool.len())].clone();
            if seen.insert(cand.clone()) {
                picked.push(cand);
            }
        }
        picked
    }
}

// ───────────────────────────── shared simulation environment ─────────────────────────────

/// Preloaded static assets shared across all simulated produce runs in a batch.
pub struct ProduceSimEnv {
    pub master: ProduceMaster,
    pub cards: BTreeMap<String, Card>,
    pub card_rules: BTreeMap<String, CardRule>,
    pub drinks: BTreeMap<String, Drink>,
    pub items: BTreeMap<String, ItemRule>,
    pub customs: Option<CustomCatalog>,
    /// `master/cards.json` id index (offer pools exclude support-event / idol-own cards).
    pub card_index: Option<MasterCardIndex>,
    /// Support card / memory catalogs (`supports.json`, `memories.json`), when extracted.
    pub catalogs: Option<LoadoutCatalogs>,
    /// Base names the random rewards can offer (from `card_index`).
    pub offer_pool: Option<HashSet<String>>,
    /// Thread-safe cache of dynamically calibrated `(midterm_k, final_k)` keyed by deterministic
    /// `(idol, phase, deck, custom, items, drinks, model)` fingerprint.
    k_cache: Mutex<HashMap<u64, (f64, f64)>>,
}

/// In-memory JSON slices matching `$GK_DATA/master` + `$GK_DATA/rules` for [`ProduceSimEnv`].
#[derive(Debug, Clone, Copy)]
pub struct SimEnvJsonBundle<'a> {
    pub legend: &'a str,
    pub rules_cards: &'a str,
    pub rules_overrides: Option<&'a str>,
    pub rules_drinks: Option<&'a str>,
    pub rules_items: Option<&'a str>,
    pub customs: Option<&'a str>,
    pub master_cards: Option<&'a str>,
    pub master_supports: Option<&'a str>,
    pub master_memories: Option<&'a str>,
}

impl ProduceSimEnv {
    /// Build from in-memory JSON slices (portable across native and `wasm32`).
    pub fn from_json_bundle(bundle: &SimEnvJsonBundle<'_>) -> Result<Self, ProduceError> {
        let master = ProduceMaster::from_json(bundle.legend)
            .map_err(|e| ProduceError::InvalidConfig(e.to_string()))?;
        let card_rules =
            gk_rules::load_card_db_from_json(bundle.rules_cards, bundle.rules_overrides)
                .map_err(|e| ProduceError::InvalidConfig(e.to_string()))?;
        let cards: BTreeMap<String, Card> = card_rules
            .iter()
            .map(|(n, r)| (n.clone(), r.to_card(n.clone())))
            .collect();
        let drinks = match bundle.rules_drinks {
            Some(s) => gk_rules::load_drinks_from_json(s)
                .map_err(|e| ProduceError::InvalidConfig(e.to_string()))?,
            None => BTreeMap::new(),
        };
        let items = match bundle.rules_items {
            Some(s) => gk_rules::parse_items_json(s)
                .map_err(|e| ProduceError::InvalidConfig(e.to_string()))?,
            None => BTreeMap::new(),
        };
        let customs = match bundle.customs {
            Some(s) => Some(
                CustomCatalog::from_json(s)
                    .map_err(|e| ProduceError::InvalidConfig(format!("failed to parse customs.json: {e}")))?,
            ),
            None => None,
        };
        let card_index = bundle
            .master_cards
            .and_then(|raw| MasterCardIndex::from_json(raw).ok());
        let catalogs = match (bundle.master_supports, bundle.master_memories, bundle.master_cards) {
            (Some(s), Some(m), Some(c)) => Some(LoadoutCatalogs::from_json(s, m, c)?),
            _ => None,
        };
        let offer_pool = card_index.as_ref().map(|ix| ix.offer_pool_names());
        Ok(Self {
            master,
            cards,
            card_rules,
            drinks,
            items,
            customs,
            card_index,
            catalogs,
            offer_pool,
            k_cache: Mutex::new(HashMap::new()),
        })
    }

    /// Master-directory filenames consulted by [`ProduceSimEnv::load`].
    pub const WATCHED_MASTER_FILES: &'static [&'static str] = &[
        "produce_hajime_legend.json",
        "customs.json",
        "cards.json",
        "supports.json",
        "memories.json",
    ];

    /// Rules-directory filenames consulted by [`ProduceSimEnv::load`].
    pub const WATCHED_RULES_FILES: &'static [&'static str] = &[
        "cards.json",
        "overrides.json",
        "drinks.json",
        "items.json",
    ];

    /// Exact ordered list of on-disk paths consulted by [`ProduceSimEnv::load`].
    pub fn watched_files(
        master_dir: impl AsRef<Path>,
        rules_dir: impl AsRef<Path>,
    ) -> Vec<std::path::PathBuf> {
        let mdir = master_dir.as_ref();
        let rdir = rules_dir.as_ref();
        let mut out =
            Vec::with_capacity(Self::WATCHED_MASTER_FILES.len() + Self::WATCHED_RULES_FILES.len());
        for f in Self::WATCHED_MASTER_FILES {
            out.push(mdir.join(f));
        }
        for f in Self::WATCHED_RULES_FILES {
            out.push(rdir.join(f));
        }
        out
    }

    /// Load static data from `master_dir` (`produce_hajime_legend.json` + optional `customs.json`)
    /// and `rules_dir` (`cards.json`, `overrides.json`, `drinks.json`, `items.json`).
    pub fn load(
        master_dir: impl AsRef<Path>,
        rules_dir: impl AsRef<Path>,
    ) -> Result<Self, ProduceError> {
        let mdir = master_dir.as_ref();
        let rdir = rules_dir.as_ref();
        let read_req = |p: std::path::PathBuf| -> Result<String, ProduceError> {
            fs::read_to_string(&p)
                .map_err(|e| ProduceError::InvalidConfig(format!("failed to read {}: {e}", p.display())))
        };
        let read_opt = |p: std::path::PathBuf| -> Result<Option<String>, ProduceError> {
            if !p.is_file() {
                return Ok(None);
            }
            read_req(p).map(Some)
        };
        let legend = read_req(mdir.join("produce_hajime_legend.json"))?;
        let rules_cards = read_req(rdir.join("cards.json"))?;
        let rules_overrides = read_opt(rdir.join("overrides.json"))?;
        let rules_drinks = read_opt(rdir.join("drinks.json"))?;
        let rules_items = read_opt(rdir.join("items.json"))?;
        let customs = read_opt(mdir.join("customs.json"))?;
        let master_cards = fs::read_to_string(mdir.join("cards.json")).ok();
        let (master_supports, master_memories) =
            if mdir.join("supports.json").is_file() && mdir.join("memories.json").is_file() {
                (
                    Some(read_req(mdir.join("supports.json"))?),
                    Some(read_req(mdir.join("memories.json"))?),
                )
            } else {
                (None, None)
            };
        Self::from_json_bundle(&SimEnvJsonBundle {
            legend: &legend,
            rules_cards: &rules_cards,
            rules_overrides: rules_overrides.as_deref(),
            rules_drinks: rules_drinks.as_deref(),
            rules_items: rules_items.as_deref(),
            customs: customs.as_deref(),
            master_cards: master_cards.as_deref(),
            master_supports: master_supports.as_deref(),
            master_memories: master_memories.as_deref(),
        })
    }
}

// ───────────────────────────── internal run state ─────────────────────────────

/// Copy-on-write `Arc<T>` wrapper for large, mostly-immutable `SimState` fields.
/// Clones in O(1) via `Arc::clone` and clones the inner `T` only on rare setup-time
/// or probe-time mutation (`Arc::make_mut`).
#[derive(Debug)]
pub(super) struct Shared<T>(Arc<T>);

impl<T> Shared<T> {
    #[inline]
    pub(super) fn new(value: T) -> Self {
        Self(Arc::new(value))
    }

    #[inline]
    pub(super) fn make_mut(&mut self) -> &mut T
    where
        T: Clone,
    {
        Arc::make_mut(&mut self.0)
    }
}

impl<T> Clone for Shared<T> {
    #[inline]
    fn clone(&self) -> Self {
        Self(Arc::clone(&self.0))
    }
}

impl<T: PartialEq> PartialEq for Shared<T> {
    #[inline]
    fn eq(&self, other: &Self) -> bool {
        Arc::ptr_eq(&self.0, &other.0) || *self.0 == *other.0
    }
}

impl<T: Eq> Eq for Shared<T> {}

impl<T> std::ops::Deref for Shared<T> {
    type Target = T;

    #[inline]
    fn deref(&self) -> &T {
        &self.0
    }
}

impl<T: Clone> std::ops::DerefMut for Shared<T> {
    #[inline]
    fn deref_mut(&mut self) -> &mut T {
        Arc::make_mut(&mut self.0)
    }
}

/// Controls inner-simulation approximation budget during produce trajectories.
/// `Full` (default) is 100% bit-exact with `Effort::Lossless`.
// POLICY[TERM-01] Configurable inner-simulation speed tiers for screening and evaluation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
#[repr(u8)]
pub enum InnerPolicy {
    #[default]
    Full = 0,
    Screen = 1,
    FastInner = 2,
}

impl InnerPolicy {
    #[inline]
    pub(crate) fn as_u8(self) -> u8 {
        self as u8
    }
}

#[derive(Clone)]
struct SimState<'a> {
    battle_probe: Option<Arc<battle_terminal::Probe>>,
    battle_pool: Option<Arc<battle_pool::Prepared>>,
    #[cfg(test)]
    rebuild_pool: bool,
    legacy_mechanics: bool,
    rank_by_evaluation: bool,
    trained: BTreeMap<usize, (Vec<usize>, CardRule)>,
    env: &'a ProduceSimEnv,
    info: &'a IdolPlanInfo,
    support: Shared<SupportLoadout>,
    challenge: Arc<ChallengeLoadout>,
    textbook_lesson_effects: Arc<Vec<Effect>>,
    card_pools: Arc<CardPools>,
    drink_pools: Shared<DrinkPools>,
    model: Option<&'a DistillModel>,
    stat_weights: StatMap,
    stat_cap: i32,
    rng: Rng,
    deals: usize,
    inner_workers: usize,
    week_params: WeekHeuristicParams,
    use_battle_utility: bool,
    // Only independent, short continuations use the inexpensive policy.
    projecting: bool,
    base_sp_rate: f64,
    activity_sp: Option<f64>,
    deck_sp: Option<f64>,
    activity_validation: bool,
    activity_decision: Option<activity::Decision>,
    exam_rollouts: Option<usize>,
    lesson_rollouts: Option<usize>,
    plan_weights: Option<PlanWeights>,
    battle_policy: Option<BattlePolicyMode>,
    pub(super) inner_policy: InnerPolicy,

    stats: [i32; 3],
    stamina: i32,
    max_stamina: i32,
    min_hp_reached: i32,
    p_points: i32,
    deck: Vec<String>,
    drinks: Vec<String>,
    custom_rules: BTreeMap<String, CardRule>,
    custom_picks: BTreeMap<String, Vec<usize>>,
    signature_item_upgraded: bool,

    rests_used: u32,
    upgrade_count: i32,
    delete_count: i32,
    custom_count: usize,
    triggers: ChallengeTriggers,
    exam_log: Vec<ExamTrace>,
    rerolls_left: u32,
    reward_policy: RewardPolicy,
    reroll_log: Vec<OfferRerollTrace>,
    deck_decisions: u32,
    deck_overrides: u32,
    deck_failures: u32,

    // ── real loadout state ──
    seed: u64,
    /// World randomness (offers, SP rolls, upgrade rolls, trigger / enchant procs), reseeded
    /// per week so loadouts compared on the same seed see the same world (CRN).
    world_rng: Rng,
    /// Loadout-specific randomness (trigger / enchant procs), its own stream so a loadout's
    /// extra draws never shift the world stream.
    proc_rng: Rng,
    week: u32,
    trig_counts: Vec<u32>,
    item_triggers: Vec<MapTrigger>,
    item_counts: Vec<u32>,
    /// P-items gained during the produce (support events).
    held_items: Vec<String>,
    /// Week → indices into `support.events`.
    event_weeks: Shared<BTreeMap<u32, Vec<usize>>>,
    /// P-point gain of the lesson being closed (base for `p_point_pct` triggers).
    lesson_pp_base: i32,
    decision_counter: u64,
    /// Stat of the lesson being played (in-battle support upgrades).
    lesson_stat: Option<usize>,
    acquisitions: Vec<CardAcquisition>,
    offers: Vec<CardOffer>,
    support_events: Vec<SupportEventFired>,
}

/// SplitMix64 finalizer over `(seed, a, b)`: independent per-week / per-source streams.
fn mix_seed(seed: u64, a: u64, b: u64) -> u64 {
    let mut z = seed
        ^ a.wrapping_mul(0x9E37_79B9_7F4A_7C15)
        ^ b.wrapping_mul(0xC2B2_AE3D_27D4_EB4F);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

fn fnv1a(s: &str) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for b in s.bytes() {
        h ^= b as u64;
        h = h.wrapping_mul(0x0100_0000_01b3);
    }
    h
}

pub(crate) fn base_name(n: &str) -> &str {
    n.trim_end_matches('+')
}

impl<'a> SimState<'a> {
    /// Start `week`: reseed the decision and world streams, then run its support events.
    fn begin_week(&mut self, week: u32) {
        self.week = week;
        self.activity_decision = None;
        self.decision_counter = 0;
        self.rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 0));
        self.world_rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 1));
        self.proc_rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 4));
        if !self.legacy_mechanics
            && !self.signature_item_upgraded
            && !self.info.signature_item_upgraded_name.is_empty()
            && (week == SIGNATURE_ITEM_UPGRADE_WEEK || week == self.env.master.midterm_week())
        {
            self.signature_item_upgraded = true;
        }
        if let Some(evs) = self.event_weeks.get(&week).cloned() {
            for i in evs {
                // Events draw (random upgrade / change) from their own stream.
                let ev_seed = mix_seed(
                    self.seed,
                    fnv1a(&self.support.events[i].source),
                    100 + self.support.events[i].number as u64,
                );
                let saved = std::mem::replace(&mut self.world_rng, Rng::seed_from_u64(ev_seed));
                self.apply_support_event(i);
                self.world_rng = saved;
            }
        }
    }

    /// Draw which support events fire and when: each card's events in order, each firing with
    /// `SUPPORT_EVENT_FIRE_P` after the previous one, in its `support_event_window`, never on
    /// an exam week. Seeded per card so other cards do not shift it.
    fn schedule_support_events(&mut self) {
        let mid = self.env.master.midterm_week();
        let fin = self.env.master.final_week();
        let mut by_source: BTreeMap<String, Vec<usize>> = BTreeMap::new();
        for (i, e) in self.support.events.iter().enumerate() {
            by_source.entry(e.source.clone()).or_default().push(i);
        }
        for (source, mut idxs) in by_source {
            idxs.sort_by_key(|&i| self.support.events[i].number);
            let mut rng = Rng::seed_from_u64(mix_seed(self.seed, fnv1a(&source), 7));
            let mut prev = 0u32;
            for i in idxs {
                let (lo, hi) = support_event_window(self.support.events[i].number);
                // A forecast keeps only observed events. Condition the next
                // event on its absence so far, without reading its hidden date.
                if let Some(observed) = self.support_events.iter().find(|e|
                    e.source == source && e.number == self.support.events[i].number)
                {
                    prev = observed.week;
                    continue;
                }
                let weeks: Vec<u32> = (lo.max(prev + 1)..=hi)
                    .filter(|&w| w != mid && w != fin)
                    .collect();
                let remaining = &weeks[weeks.partition_point(|w| *w <= self.week)..];
                if remaining.is_empty() {
                    break;
                }
                let future = SUPPORT_EVENT_FIRE_P * remaining.len() as f64 / weeks.len() as f64;
                let probability = if self.week == 0 { SUPPORT_EVENT_FIRE_P }
                    else { future / (1.0 - SUPPORT_EVENT_FIRE_P + future) };
                if rng.next_f64() >= probability {
                    break;
                }
                let w = remaining[rng.gen_range(remaining.len())];
                self.event_weeks.entry(w).or_default().push(i);
                prev = w;
            }
        }
    }

    fn apply_support_event(&mut self, i: usize) {
        let ev = self.support.events[i].clone();
        let mut deleted = Vec::new();
        for eff in &ev.effects {
            match eff {
                EventEffect::Stat { idx, amount } => {
                    let v = ((*amount as f64) * (1.0 + ev.param_up)).round() as i32;
                    self.add_stat(["vo", "da", "vi"][(*idx).min(2)], v);
                }
                EventEffect::PPoints { amount } => {
                    self.p_points += ((*amount as f64) * (1.0 + ev.p_point_up)).round() as i32;
                }
                EventEffect::Stamina { amount } => {
                    let v = ((*amount as f64) * (1.0 + ev.stamina_up)).round() as i32;
                    self.apply_stamina_delta(v);
                }
                EventEffect::Card { name } => {
                    if self.env.cards.contains_key(name) {
                        self.acquire_card_from(name, "event");
                    }
                }
                EventEffect::Item { name } => self.gain_item(name),
                EventEffect::Drink { name } => {
                    if self.env.drinks.contains_key(name) {
                        self.receive_drink(name);
                    }
                }
                EventEffect::Upgrade { select } => self.upgrade_one(*select),
                EventEffect::ChangeStarter => {
                    if let Some(pos) = self
                        .deck
                        .iter()
                        .position(|c| c.contains("基本") && !c.ends_with('+'))
                    {
                        let offers = self.offer_cards(OfferSource::Plan);
                        if let Some(new_card) = offers.first().cloned() {
                            self.change_card(pos, &new_card);
                        }
                    }
                }
                EventEffect::DeleteTrouble => {
                    let env = self.env;
                    if let Some(pos) = self.deck.iter().position(|c| {
                        env.cards
                            .get(c.as_str())
                            .is_some_and(|x| x.card_type == CardType::Trouble)
                    }) {
                        let old = self.remove_copy(pos);
                        self.fire(MapEvent::CardDelete(&old));
                        deleted.push(old);
                    }
                }
                EventEffect::DeleteSelect => {
                    if let Some(old) = self.delete_best() {
                        deleted.push(old);
                    }
                }
            }
        }
        self.support_events.push(SupportEventFired {
            week: self.week,
            source: ev.source.clone(),
            number: ev.number,
            deleted,
        });
    }

    /// 「スキルカードを選択して削除」: delete the card `rank_deletes` values most to lose (the
    /// event deletes one, so no skip), firing the 削除時 triggers.
    fn delete_best(&mut self) -> Option<String> {
        if self.deck.len() <= 1 {
            return None;
        }
        let env = self.env;
        let spec = self.eval_stage_spec(self.week);
        let opts = self.rollout_opts();
        let pos = rank_deletes(&spec, None, false, &env.cards, &env.drinks, Some(&env.master), opts, self.model)
            .ok()
            .and_then(|r| r.into_iter().find_map(|x| x.candidate))
            .and_then(|name| self.deck.iter().position(|c| *c == name))
            .unwrap_or(0);
        let old = self.remove_copy(pos);
        self.fire(MapEvent::CardDelete(&old));
        Some(old)
    }

    /// Gain a P-item: battle rules join the battle items, a produce-map text becomes a trigger.
    fn gain_item(&mut self, name: &str) {
        let name = self.env.items.get(name).and_then(|ir| ir.alias_of.as_deref()).unwrap_or(name);
        if self.held_items.iter().chain(&self.support.support_items).any(|n| n == name) {
            return;
        }
        self.held_items.push(name.to_string());
        self.install_map_item(name);
        self.fire(MapEvent::ItemGet);
    }

    fn install_map_item(&mut self, name: &str) {
        let Some(ir) = self.env.items.get(name) else { return };
        let source = format!("item:{}", ir.alias_of.as_deref().unwrap_or(name));
        if self.item_triggers.iter().any(|t| t.source == source) {
            return;
        }
        if let Some(t) = parse_map_item_text(&source, &ir.source_text.concat()) {
            self.item_triggers.push(t);
            self.item_counts.push(0);
        }
    }

    /// Upgrade one non-upgraded card: the best by `rank_upgrades` when `select`, else random.
    fn upgrade_one(&mut self, select: bool) {
        let env = self.env;
        let cands: Vec<usize> = self
            .deck
            .iter()
            .enumerate()
            .filter(|(_, c)| {
                !c.ends_with('+')
                    && env.cards.contains_key(&format!("{c}+"))
                    && env
                        .cards
                        .get(c.as_str())
                        .is_some_and(|x| x.card_type != CardType::Trouble)
            })
            .map(|(i, _)| i)
            .collect();
        if cands.is_empty() {
            return;
        }
        let pos = if select {
            let spec = self.eval_stage_spec(self.week);
            let opts = self.rollout_opts();
            rank_upgrades(&spec, None, &env.cards, &env.drinks, Some(&env.master), opts, self.model)
                .ok()
                .and_then(|r| r.into_iter().find_map(|x| x.candidate))
                .and_then(|name| self.deck.iter().position(|c| *c == name))
                .unwrap_or(cands[0])
        } else {
            cands[self.world_rng.gen_range(cands.len())]
        };
        self.upgrade_card(pos);
    }

    fn upgrade_card(&mut self, pos: usize) {
        let up = format!("{}+", base_name(&self.deck[pos]));
        self.trained.remove(&pos);
        self.deck[pos] = up.clone();
        self.acquisitions.push(CardAcquisition {
            card: base_name(&up).to_string(),
            week: self.week,
            upgraded: true,
            source: "upgrade".to_string(),
        });
        self.fire(MapEvent::CardUpgrade(&up));
    }

    fn change_card(&mut self, pos: usize, new_card: &str) {
        self.trained.remove(&pos);
        let old = std::mem::replace(&mut self.deck[pos], new_card.to_string());
        self.acquisitions.push(CardAcquisition {
            card: base_name(new_card).to_string(),
            week: self.week,
            upgraded: new_card.ends_with('+'),
            source: "change".to_string(),
        });
        self.fire(MapEvent::CardChange(&old));
    }

    /// Three reward cards from `source`'s pool (world stream), logged as offers.
    fn offer_cards(&mut self, source: OfferSource) -> Vec<String> {
        self.offer_cards_from(source, OfferOrigin::LessonOrConsult)
    }

    /// Three reward cards from `source`'s pool using `origin`'s `+` upgrade probability.
    fn offer_cards_from(&mut self, source: OfferSource, origin: OfferOrigin) -> Vec<String> {
        let env = self.env;
        let upgraded_p = origin.upgraded_p(self.legacy_mechanics);
        let offers = self.card_pools.sample_3_with_upgrade_p(
            &mut self.world_rng,
            source,
            &self.deck,
            &env.cards,
            upgraded_p,
        );
        self.log_offers(&offers);
        offers
    }

    fn log_offers(&mut self, offers: &[String]) {
        for o in offers {
            self.offers.push(CardOffer {
                card: base_name(o).to_string(),
                week: self.week,
                upgraded: o.ends_with('+'),
            });
        }
    }

    fn grant_midterm_memories(&mut self) {
        for mc in self.support.memory_cards_after_midterm.clone() {
            if self.env.cards.contains_key(&mc) {
                self.acquire_card_from(&mc, "memory");
            }
        }
    }

    /// After a passed midterm (`AfterAuditionMid1`): pick one of the plan's legend cards.
    fn legend_pick_after_midterm(&mut self, week: u32) {
        let env = self.env;
        let max_legend = env.master.scenario.settings.max_legend_card_count.max(1) as usize;
        let offers = self.card_pools.legend_offer(&self.deck, &env.cards, max_legend);
        self.log_offers(&offers);
        self.pick_card_from_3(week, &offers, false, None);
    }

    /// Fire every loadout / held-item trigger listening to `ev`.
    fn has_active_trigger(&self, ev: MapEvent<'_>) -> bool {
        let env = self.env;
        let card = match ev {
            MapEvent::CardGet(n)
            | MapEvent::CardUpgrade(n)
            | MapEvent::CardDelete(n)
            | MapEvent::CardChange(n) => env.cards.get(n),
            _ => None,
        };
        self.support
            .triggers
            .iter()
            .zip(&self.trig_counts)
            .any(|(t, &c)| t.fires_on(&ev, card) && (t.max_count == 0 || c < t.max_count))
            || self
                .item_triggers
                .iter()
                .zip(&self.item_counts)
                .any(|(t, &c)| t.fires_on(&ev, card) && (t.max_count == 0 || c < t.max_count))
    }

    fn fire(&mut self, ev: MapEvent) {
        let env = self.env;
        let card = match ev {
            MapEvent::CardGet(n)
            | MapEvent::CardUpgrade(n)
            | MapEvent::CardDelete(n)
            | MapEvent::CardChange(n) => env.cards.get(n),
            _ => None,
        };
        for i in 0..self.support.triggers.len() {
            let t = &self.support.triggers[i];
            if !t.fires_on(&ev, card) || (t.max_count > 0 && self.trig_counts[i] >= t.max_count) {
                continue;
            }
            let t = t.clone();
            if self.trigger_fires(&t) {
                self.trig_counts[i] += 1;
                self.apply_trigger(&t);
            }
        }
        for i in 0..self.item_triggers.len() {
            let t = &self.item_triggers[i];
            if !t.fires_on(&ev, card) || (t.max_count > 0 && self.item_counts[i] >= t.max_count) {
                continue;
            }
            let t = t.clone();
            if self.trigger_fires(&t) {
                self.item_counts[i] += 1;
                self.apply_trigger(&t);
            }
        }
    }

    fn trigger_fires(&mut self, t: &MapTrigger) -> bool {
        if let Some((idx, n)) = t.stat_min {
            if self.stats[idx.min(2)] < n {
                return false;
            }
        }
        if t.deck_min.is_some_and(|n| self.deck.len() < n) {
            return false;
        }
        if let Some((ref f, n)) = t.owned_min {
            let env = self.env;
            let have = self
                .deck
                .iter()
                .filter(|c| f.matches(c, env.cards.get(c.as_str())))
                .count();
            if have < n {
                return false;
            }
        }
        // Always draw, so a rate change does not shift the rest of the proc stream.
        let u = self.proc_rng.next_f64();
        u < t.rate
    }

    fn apply_trigger(&mut self, t: &MapTrigger) {
        if t.random_upgrade {
            // The item lists the permanent upgrade before any HP or P reward.
            self.upgrade_one(false);
        }
        for (i, k) in ["vo", "da", "vi"].iter().enumerate() {
            if t.gains[i] > 0 {
                self.add_stat(k, t.gains[i]);
            }
        }
        if t.stamina != 0 {
            self.apply_stamina_delta(t.stamina);
        }
        self.p_points += t.p_points;
        if t.p_point_pct > 0.0 {
            self.p_points += ((self.lesson_pp_base as f64) * t.p_point_pct / 100.0).round() as i32;
        }
        if t.drink_sr_plus {
            let d = self.drink_pools.sample_3(&mut self.proc_rng, true, false);
            if let Some(name) = d.first() {
                self.receive_drink(name);
            }
        }
    }

    /// Lesson / exam start statuses from memory abilities (rolled on the world stream).
    fn enchant_effects(&mut self, lesson: Option<(usize, bool)>, exam_kind: Option<&str>) -> Vec<Effect> {
        let mut out = Vec::new();
        for i in 0..self.support.battle_enchants.len() {
            let e = &self.support.battle_enchants[i];
            let applies = match (&e.at, lesson, exam_kind) {
                (EnchantAt::Lesson { stat, sp_only }, Some((st, sp)), _) => {
                    stat.is_none_or(|x| x == st) && (!*sp_only || sp)
                }
                (EnchantAt::Exam { kind }, None, Some(k)) => kind.as_deref().is_none_or(|x| x == k),
                _ => false,
            };
            if !applies {
                continue;
            }
            let (rate, effects) = (e.rate, e.effects.clone());
            if self.proc_rng.next_f64() < rate {
                out.extend(effects);
            }
        }
        out
    }

    fn stats_map(&self) -> StatMap {
        StatMap::new(self.stats[0] as f64, self.stats[1] as f64, self.stats[2] as f64)
    }

    fn rests_left(&self) -> i32 {
        (self.env.master.scenario.max_refresh_count - self.rests_used as i32).max(0)
    }

    fn add_stat(&mut self, key: &str, amount: i32) {
        if amount <= 0 {
            return;
        }
        let idx = match key {
            "vo" | "VO" | "Vo" => 0,
            "da" | "DA" | "Da" => 1,
            _ => 2,
        };
        self.stats[idx] = self.stats[idx].saturating_add(amount).min(self.stat_cap);
    }

    fn apply_stamina_delta(&mut self, delta: i32) {
        self.stamina = (self.stamina + delta).clamp(0, self.max_stamina);
        if self.stamina < self.min_hp_reached {
            self.min_hp_reached = self.stamina;
        }
    }

    fn recover_pct(&mut self, pct: f64) {
        let amt = ((self.max_stamina as f64) * (pct / 100.0)).floor() as i32;
        self.apply_stamina_delta(amt);
    }

    fn on_card_acquired(&mut self) {
        let (fire_17, _) = self.triggers.on_card_acquired(&self.challenge, self.deck.len());
        if fire_17 {
            if let Some(ref st_key) = self.challenge.stat_on_17_stat.clone() {
                self.add_stat(st_key, 15);
            }
        }
    }

    fn acquire_card(&mut self, name: &str) {
        self.acquire_card_from(name, "pick");
    }

    fn acquire_card_from(&mut self, name: &str, source: &str) {
        let next = add_card_to_deck(&self.deck, name, &self.env.cards, &BTreeMap::new());
        if next.len() > self.deck.len() || next != self.deck {
            let changed = next.iter().enumerate().find(|(i,c)|self.deck.get(*i) != Some(c)).map(|(i,_)|i);
            self.deck = next;
            if let Some(i) = changed {
                self.trained.remove(&i);
                if source == "memory" && !self.legacy_mechanics {
                    self.install_memory_edit(i);
                }
            }
            self.acquisitions.push(CardAcquisition {
                card: base_name(name).to_string(),
                week: self.week,
                upgraded: name.ends_with('+'),
                source: source.to_string(),
            });
            self.on_card_acquired();
            self.fire(MapEvent::CardGet(name));
        }
    }

    fn battle_item_effects(&self, is_exam: bool) -> Vec<Vec<Effect>> {
        let mut out: Vec<Vec<Effect>> = Vec::new();
        let sig_name = if self.signature_item_upgraded && !self.info.signature_item_upgraded_name.is_empty() {
            self.info.signature_item_upgraded_name.as_str()
        } else {
            self.info.signature_item_name.as_str()
        };
        if !sig_name.is_empty() {
            if let Some(ir) = self.env.items.get(sig_name) {
                let effs: Vec<Effect> = ir
                    .rules
                    .iter()
                    .filter(|e| !matches!(e, Effect::Unknown { .. }))
                    .cloned()
                    .collect();
                if !effs.is_empty() {
                    out.push(effs);
                }
            }
        }
        for name in self.support.support_items.iter().chain(self.held_items.iter()) {
            if let Some(ir) = self.env.items.get(name) {
                let effs: Vec<Effect> = ir
                    .rules
                    .iter()
                    .filter(|e| !matches!(e, Effect::Unknown { .. }))
                    .cloned()
                    .collect();
                if !effs.is_empty() {
                    out.push(effs);
                }
            }
        }
        if is_exam {
            let exam_buffs = self.triggers.exam_effects(&self.challenge);
            if !exam_buffs.is_empty() {
                out.push(exam_buffs);
            }
        }
        out
    }

    /// Build a `ProduceStageSpec` for `pick.rs` evaluation against the upcoming exam.
    pub(super) fn eval_stage_spec(&self, week: u32) -> ProduceStageSpec {
        let midterm_wk = self.env.master.midterm_week();
        let exam_kind = if week <= midterm_wk { "midterm" } else { "final" };
        self.eval_stage_spec_for(week, exam_kind)
    }

    /// Build a `ProduceStageSpec` for a specific `exam_kind` (`"midterm"` or `"final"`),
    /// deriving turns, turn-type weights, and gimmicks from `ProduceMaster`.
    pub(super) fn eval_stage_spec_for(&self, week: u32, exam_kind: &str) -> ProduceStageSpec {
        let midterm_wk = self.env.master.midterm_week();
        let ex = self
            .env
            .master
            .exam_spec(exam_kind, Some(&self.info.id), None, None);
        let turns = ex.as_ref().map(|e| e.turns as usize).unwrap_or(12);
        let exam_hp = if exam_kind == "final" && week < midterm_wk {
            self.max_stamina.max(15)
        } else {
            (self.stamina + (self.max_stamina * 7) / 10)
                .min(self.max_stamina)
                .max(15)
        };
        ProduceStageSpec {
            deck: self.deck.clone(),
            stamina: exam_hp,
            max_stamina: Some(self.max_stamina),
            extra_draw: 0,
            mults: None,
            stats: Some(self.stats_map()),
            turns: Vec::new(),
            turn_mults: Vec::new(),
            type_counts: None,
            turn_count: Some(turns),
            events: ex
                .as_ref()
                .map(|e| compile_gimmicks(&e.gimmicks))
                .unwrap_or_default(),
            items: self.battle_item_effects(false),
            challenge: Some((*self.challenge).clone()),
            challenge_triggers: self.triggers,
            custom: self.custom_rules.clone(),
            custom_instances: self.trained.iter().map(|(&index, (_, rule))| {
                (index, crate::pick::instances::InstanceRule {
                    name: self.deck[index].clone(),
                    rule: rule.clone(),
                })
            }).collect(),
            drinks: self.drinks.clone(),
            is_lesson: false,
            clear_score: None,
            perfect_score: None,
            idol: Some(self.info.id.clone()),
            plan: Some(self.info.plan.clone()),
            week: Some(week),
            midterm_week: Some(midterm_wk),
            exam_kind: Some(exam_kind.to_string()),
            forecast: self.exam_log.iter()
                .find(|e| self.rank_by_evaluation && self.week > midterm_wk && week > midterm_wk
                    && e.kind == "midterm" && e.score > 0)
                .map(|e| crate::pick::forecast::ForecastInput {
                    midterm_score: e.score,
                    midterm_rank: e.rank,
                    growth_pct: None,
                    rank_by_evaluation: true,
                    final_k: self
                        .week_params
                        .dynamic_stat_plan_k
                        .then(|| self.calibrated_week_params(week).stat_plan_final_k),
                }),
            plan_weights: self.plan_weights,
            battle_policy: self.battle_policy,
        }
    }

    pub(super) fn shop_training_opts(&mut self, week: u32) -> RolloutOptions {
        let mut opts = self.rollout_opts();
        let is_final_visit = week + 1 == self.env.master.final_week();
        let min_deals = match self.inner_policy {
            InnerPolicy::Screen => 0,
            InnerPolicy::FastInner if !is_final_visit => SHOP_TRAINING_FAST_INNER_MIN_DEALS,
            InnerPolicy::Full | InnerPolicy::FastInner => SHOP_TRAINING_MIN_DEALS,
        };
        opts.deals = opts.deals.max(min_deals);
        opts
    }

    pub(super) fn shop_training_lcb_score(delta: f64, se: f64, deals: usize) -> f64 {
        if deals >= 4 {
            delta - SHOP_TRAINING_LCB_Z * se
        } else {
            delta
        }
    }

    fn rollout_opts(&mut self) -> RolloutOptions {
        // Keyed by (week, decision index), not by the stream position, so two loadouts that
        // reach the same decision score it with the same rollouts.
        self.decision_counter += 1;
        let seed0 = mix_seed(
            self.seed,
            ((self.week as u64) << 20) | self.decision_counter,
            3,
        );
        RolloutOptions {
            deals: self.deals.max(1),
            seed0,
            workers: self.inner_workers.max(1),
        }
    }

    /// Count expected opportunities using the schedule, excluding shops,
    /// exchanges and the legend reward. Optional activity/allowance weeks
    /// count as one when there is no competing consult. Count capped class
    /// bonuses, including the current one if the first class offer is open.
    fn future_reward_pages(&self, week: u32, first_page: bool) -> usize {
        let master = &self.env.master;
        let mut pages = 0;
        let mut classes = usize::from(
            first_page
                && master
                    .week_schedule(week)
                    .is_some_and(|s| s.steps.iter().any(|k| k == "school")),
        );
        for w in week + 1..=master.total_weeks() {
            let Some(slot) = master.week_schedule(w) else {
                continue;
            };
            let has = |k: &str| slot.steps.iter().any(|x| x == k);
            if has("school") {
                classes += 1;
                pages += 1;
            } else if has("legend_lesson") || (has("allowance") && !has("consult")) {
                pages += 1;
            }
        }
        if self.challenge.enabled && self.challenge.school_end_family.is_some() {
            let left = ChallengeTriggers::MAX_SCHOOL_END.saturating_sub(self.triggers.school_end);
            pages += classes.min(left as usize);
        }
        pages
    }

    fn pick_card_from_3(
        &mut self,
        week: u32,
        cands: &[String],
        allow_skip: bool,
        source: Option<OfferSource<'_>>,
    ) {
        self.pick_card_from_3_with_origin(week, cands, allow_skip, source, OfferOrigin::LessonOrConsult);
    }

    fn pick_card_from_3_with_origin(
        &mut self,
        week: u32,
        cands: &[String],
        allow_skip: bool,
        source: Option<OfferSource<'_>>,
        origin: OfferOrigin,
    ) {
        if cands.is_empty() {
            return;
        }
        let spec = self.eval_stage_spec(week);
        let opts = self.rollout_opts();
        let first_page = allow_skip;
        // Keep first_page independent of whether the first class reward is mandatory.
        let confirmed = !self.legacy_mechanics && env_reward_required(&self.env.master, week);
        let allow_skip = allow_skip && self.reward_policy.can_skip(confirmed);
        if self.projecting {
            early_shop::future_deck::reward(self, week, cands, allow_skip, opts);
            return;
        }
        let env = self.env;
        let model = self.model;
        let rank = |page: &[String]| {
            rank_cards(
                &spec,
                page,
                allow_skip,
                &env.cards,
                &env.drinks,
                Some(&env.master),
                opts,
                model,
            )
            .ok()
        };
        let Some(mut ranked) = rank(cands) else { return };
        let Some(best) = ranked.first() else { return };
        if let Some(pool) = source.filter(|_| self.rerolls_left > 0 && cands.len() == 3) {
            let params = crate::reroll::RerollParams::default();
            let reroll_sample_pages = match self.inner_policy {
                InnerPolicy::Full => params.pool_sample / params.draws,
                InnerPolicy::Screen => 0,
                InnerPolicy::FastInner => (params.pool_sample / params.draws).min(2),
            };
            if reroll_sample_pages > 0 {
                // The page sampler enforces PLv, family, uniqueness, rarity and
                // upgrades. Do not condition on just the current page's rarities.
                // Each page ranks on the same deals and its own mature projection.
                let upgraded_p = origin.upgraded_p(self.legacy_mechanics);
                let draw = |rng: &mut Rng| {
                    self.card_pools
                        .sample_3_with_upgrade_p(rng, pool, &self.deck, &env.cards, upgraded_p)
                };
                let mut estimate_rng = Rng::seed_from_u64(mix_seed(opts.seed0, 0, 101));
                let sample: Vec<_> = (0..reroll_sample_pages)
                    .filter_map(|_| {
                        rank(&draw(&mut estimate_rng))?
                            .first()
                            .map(|r| r.delta_vs_base)
                    })
                    .collect();
                let future_pages = self.future_reward_pages(week, first_page);
                if let Some(quote) = crate::reroll_budget::quote(
                    best.delta_vs_base,
                    best.se,
                    &sample,
                    self.rerolls_left,
                    future_pages,
                    params.se_k,
                ) {
                    let mut trace = OfferRerollTrace {
                        week,
                        offers: cands.to_vec(),
                        budget_before: self.rerolls_left,
                        future_pages,
                        current_best: best.delta_vs_base,
                        expected_best: quote.expected,
                        reserve_cost: quote.reserve,
                        uncertainty_margin: quote.margin,
                        replacement: None,
                    };
                    if quote.spend {
                        // Independent from the estimate and the ordinary world
                        // stream. Never choose between the original and new page.
                        let mut actual_rng = Rng::seed_from_u64(mix_seed(opts.seed0, 0, 102));
                        let replacement = draw(&mut actual_rng);
                        self.rerolls_left -= 1;
                        self.log_offers(&replacement);
                        let replacement_rows = rank(&replacement);
                        trace.replacement = Some(replacement);
                        self.reroll_log.push(trace);
                        let Some(rows) = replacement_rows else { return };
                        ranked = rows;
                    } else {
                        self.reroll_log.push(trace);
                    }
                }
            }
        }
        // Only the retained real page reaches the expensive pass. A rejected
        // page, a synthetic redraw quote and a projection can never enter it.
        let winner = match self.deck_finalist(&ranked, source, opts.deals) {
            None => 0,
            Some(outcome) => {
                self.deck_decisions += 1;
                self.deck_failures += u32::from(outcome.is_err());
                let winner = outcome.unwrap_or(0);
                self.deck_overrides += u32::from(winner != 0);
                winner
            }
        };
        if let Some(chosen) = ranked.get(winner).and_then(|r| r.candidate.as_deref()) {
            self.acquire_card(chosen);
        }
    }

    // POLICY[DECK-01] Restrict lookahead to complete week boundaries. A
    // family page can still owe a class reward or an activity-end trigger.
    fn deck_finalist(
        &self,
        ranked: &[crate::pick::PickEval],
        source: Option<OfferSource<'_>>,
        deals: usize,
    ) -> Option<Result<usize, ProduceError>> {
        let base_sp_rate = self.deck_sp?;
        if self.projecting || ranked.len() < 2 || matches!(source, Some(OfferSource::Family(_))) {
            return None;
        }
        let master = &self.env.master;
        let mid = master.midterm_week();
        let before = self.week < mid;
        // Before the midterm only price the last lesson. Continue through
        // the exam so scheduled memories arrive only on a pass.
        if before {
            let lesson = |w| master.week_schedule(w)
                .is_some_and(|s| s.steps.iter().any(|k| k == "legend_lesson"));
            if !lesson(self.week) || (self.week + 1..mid).any(lesson) {
                return None;
            }
        }
        let rewards = if before { early_shop::rewards(self) } else { vec![None] };
        let deals = deals.clamp(2, 4).div_ceil(rewards.len()) * rewards.len();
        let width = if source.is_none() { ranked.len() } else { 2 };
        // Only the visible state identifies this sample panel. Never reuse
        // the campaign seed, upcoming reward or future support-event dates.
        let key = mix_seed(0x4445_434b, fnv1a(&self.info.id), self.week.into());
        let key = self.deck.iter().fold(key, |k, card| mix_seed(k, fnv1a(card), 116));
        Some(crate::pick::paired_finalist(ranked, width, deals, |deal, candidates| {
            let seed = mix_seed(key, deal as u64, 117);
            let mut world = early_shop::future(self, seed);
            world.projecting = true;
            world.activity_validation = true;
            world.rerolls_left = 0;
            let item = rewards[deal % rewards.len()];
            candidates.iter().map(|candidate| {
                let mut branch = world.clone();
                if let Some(name) = candidate {
                    branch.acquire_card(name);
                }
                finish_outcome(branch, base_sp_rate, item).map(|(score, _)| score)
            }).collect()
        }))
    }

    fn receive_drink(&mut self, name: &String) {
        if self.drinks.len() >= DEFAULT_MAX_DRINK_SLOTS {
            self.pick_drink_from_3(self.week, std::slice::from_ref(name));
        } else {
            self.drinks.push(name.clone());
            self.fire(MapEvent::DrinkGet);
        }
    }

    fn pick_drink_from_3(&mut self, week: u32, cands: &[String]) {
        if cands.is_empty() {
            return;
        }
        let spec = self.eval_stage_spec(week);
        let opts = self.rollout_opts();
        let max_slots = self
            .env
            .master
            .scenario
            .settings
            .drink_limit
            .max(DEFAULT_MAX_DRINK_SLOTS as i32) as usize;
        if let Ok(ranked) = rank_drinks(
            &spec,
            cands,
            max_slots,
            true,
            &self.env.cards,
            &self.env.drinks,
            Some(&self.env.master),
            opts,
            self.model,
        ) {
            if let Some(best) = ranked.first() {
                if best.candidate.is_some() {
                    self.drinks = best.resulting_drinks.clone();
                    self.fire(MapEvent::DrinkGet);
                }
            }
        }
    }

    fn run_battle(
        &mut self,
        turns: usize,
        mults: StatMap,
        turn_types: Vec<TurnType>,
        events: BTreeMap<usize, Vec<Effect>>,
        items: Vec<Vec<Effect>>,
        clear_score: Option<i64>,
        perfect_score: Option<i64>,
        utility: Option<BattleUtility>,
    ) -> (i64, i32, i32) {
        let turn_mults: Vec<f64> = turn_types
            .iter()
            .map(|tt| match tt {
                TurnType::Vo => mults.vo,
                TurnType::Da => mults.da,
                TurnType::Vi => mults.vi,
            })
            .collect();
        let setup = Arc::new(StageSetup {
            mults: if turn_mults.is_empty() {
                vec![1.0; turns]
            } else {
                turn_mults
            },
            turn_types,
            stamina: self.stamina.max(1),
            max_stamina: Some(self.max_stamina),
            extra_draw: 0,
            events,
            items,
            type_counts: None,
            mult_by_type: mults.as_array(),
        });
        let battle_seed = mix_seed(self.seed, ((self.week as u64) << 20) | 0xF_FFFF, 2);
        let is_lesson = clear_score.is_some() || perfect_score.is_some();
        // スキルカードサポート: in a lesson only the supports of its stat (and assists) roll; in
        // an exam each support rolls on turns of its type. Each support's rolls are keyed by its
        // id (`SupportUpgrade::key`).
        let tt_of = |i: usize| [TurnType::Vo, TurnType::Da, TurnType::Vi][i.min(2)];
        let ups: Vec<SupportUpgrade> = self
            .support
            .battle_upgrades
            .iter()
            .filter(|u| !is_lesson || u.stat.is_none() || u.stat == self.lesson_stat)
            .map(|u| SupportUpgrade {
                permil: u.permil,
                turn_type: if is_lesson { None } else { u.stat.map(tt_of) },
                key: fnv1a(&u.source),
            })
            .collect();
        let slot = memo::active()
            .filter(|_| self.battle_probe.is_none())
            .map(|memo| {
                memo.battles.slot(memo::BattleKey {
                    deck: self.deck.clone(),
                    trained: self.trained.clone(),
                    custom_rules: self.custom_rules.clone(),
                    drinks: self.drinks.clone(),
                    setup: Arc::clone(&setup),
                    battle_seed,
                    ups: ups.clone(),
                    clear_score,
                    perfect_score,
                    utility: utility.clone(),
                    projecting: self.projecting,
                    activity_validation: self.activity_validation,
                    exam_rollouts: self.exam_rollouts,
                    lesson_rollouts: self.lesson_rollouts,
                    deals: self.deals,
                    has_model: self.model.is_some(),
                    inner_policy: self.inner_policy.as_u8(),
                })
            });
        let play = || {
            let (pool, deck_ids) = self.prepare_battle_pool();
            // Coupled keyed RNG: shuffles follow card identity and upgrade rolls have their own keyed
            // streams, so two loadouts on one seed deal the same cards unless their decks differ.
            // The upgrades are set before turn 1 is dealt so the opening hand rolls too.
            let (mut s, brng) = build_keyed_state_with(pool, &deck_ids, &setup, battle_seed, true, |s| {
                s.set_support_upgrades(&ups)
            });

            let drink_slots: Vec<Option<Arc<Drink>>> = self
                .drinks
                .iter()
                .filter_map(|n| self.env.drinks.get(n).cloned().map(|d| Some(Arc::new(d))))
                .collect();
            if !drink_slots.is_empty() {
                s.set_drink_slots(drink_slots);
            }
            if is_lesson {
                s.set_lesson(clear_score, perfect_score);
            }
            if let Some(u) = utility {
                s.set_utility(Some(u));
            }

            let obj = if is_lesson {
                Objective::Lesson
            } else {
                Objective::Mean
            };
            let rollouts_per_decision = if is_lesson {
                self.lesson_rollouts
                    .unwrap_or((self.deals * 2).clamp(16, 48))
            } else {
                match self.exam_rollouts {
                    Some(n) => n,
                    None => self
                        .lesson_rollouts
                        .unwrap_or((self.deals * 2).clamp(16, 48))
                        .max(1),
                }
            };
            let default_heur = crate::pick::should_use_heuristic_for_deck(
                Some(self.info.plan.as_str()),
                &self.deck,
                &self.env.cards,
                &BTreeMap::new(),
            );
            let battle_model = if resolve_use_heuristic(
                self.battle_policy.unwrap_or_default(),
                default_heur,
            ) {
                None
            } else {
                self.model
            };
            let s = if self.projecting && !self.activity_validation {
                early_shop::future_deck::play(s, brng, battle_model, self.plan_weights)
            } else {
                let probe = self
                    .battle_probe
                    .as_deref()
                    .filter(|p| !self.projecting && p.week == self.week);
                if rollouts_per_decision == 0 {
                    play_greedy_battle(s, brng, battle_seed, battle_model, self.plan_weights, probe)
                } else {
                    let adaptive = match self.inner_policy {
                        InnerPolicy::FastInner => AdaptiveRaceConfig::enabled(),
                        InnerPolicy::Full | InnerPolicy::Screen => AdaptiveRaceConfig::default(),
                    };
                    play_with_probe(
                        s,
                        brng,
                        battle_seed,
                        obj,
                        rollouts_per_decision,
                        battle_model,
                        self.plan_weights,
                        probe,
                        adaptive,
                    )
                }
            };

            // Sync consumed P-drinks back into inventory.
            let remaining_drinks: Vec<String> = s
                .drinks
                .iter()
                .filter_map(|slot| slot.as_ref().map(|d| d.name.clone()))
                .collect();

            let eff_hp = if clear_score.is_some() || perfect_score.is_some() {
                lesson_effective_end_hp(&s)
            } else {
                s.stamina
            };
            (
                (
                    s.score,
                    eff_hp.clamp(0, self.max_stamina),
                    s.stamina.clamp(0, self.max_stamina),
                ),
                remaining_drinks,
            )
        };
        let (result, drinks) = match slot {
            Some(slot) => slot.get_or_init(play).clone(),
            None => play(),
        };
        self.drinks = drinks;
        result
    }

    fn execute_school_week(&mut self, week: u32) -> (String, String) {
        let Some(detail) = self.event_menu(week, "school") else {
            return ("授業".into(), "unresolved menu; no effects applied".into());
        };
        self.fire(MapEvent::SchoolEnd);

        // Challenge Slot 2 `school_end` trigger (up to 3×).
        let mut extra_detail = String::new();
        if let Some(ref sc_fam) = self.challenge.school_end_family.clone() {
            if self.triggers.on_school_end(&self.challenge) {
                let offers = self.offer_cards_from(OfferSource::Family(sc_fam), OfferOrigin::School);
                self.pick_card_from_3_with_origin(
                    week,
                    &offers,
                    false,
                    Some(OfferSource::Family(sc_fam)),
                    OfferOrigin::School,
                );
                extra_detail = format!(" + challenge school_end(#{})", self.triggers.school_end);
            }
        }

        ("授業".to_string(), format!("{detail}{extra_detail}"))
    }

    fn settle_lesson(&mut self, ls: &crate::master::LessonSpec, stat: usize, sp: bool, raw_stat_gain: i32) -> i32 {
        let gains = self.lesson_gains(stat, raw_stat_gain, ls.clear_score,
            ls.overflow_split == "equal_all_three");
        let final_stat_gain = gains[stat];
        for (st, gain) in ["vo", "da", "vi"].into_iter().zip(gains) {
            self.add_stat(st, gain);
        }
        let pp = ls.p_point_gain.max(80);
        self.p_points += pp;
        self.lesson_pp_base = pp;
        self.fire(MapEvent::LessonEnd {
            stat: stat,
            sp: sp,
        });
        self.lesson_pp_base = 0;

        final_stat_gain
    }

    fn sp_rate_map(&self) -> StatMap {
        match self.support.sp_rate_by_stat {
            Some(b) => StatMap::new(
                (self.base_sp_rate + b.vo / 100.0).clamp(0.0, 1.0),
                (self.base_sp_rate + b.da / 100.0).clamp(0.0, 1.0),
                (self.base_sp_rate + b.vi / 100.0).clamp(0.0, 1.0),
            ),
            None => StatMap::uniform(
                (self.base_sp_rate + self.support.sp_rate_bonus_pct / 100.0).clamp(0.0, 1.0),
            ),
        }
    }

    fn execute_lesson_week(&mut self, week: u32, base_sp_rate: f64) -> (String, String) {
        // SP rolls: one shared roll for a legacy preset, one per stat for real support cards.
        let sp_flags: [bool; 3] = match self.support.sp_rate_by_stat {
            Some(by_stat) => {
                let b = by_stat.as_array();
                let mut f = [false; 3];
                for (i, flag) in f.iter_mut().enumerate() {
                    let p = (base_sp_rate + b[i] / 100.0).clamp(0.0, 1.0);
                    *flag = self.world_rng.next_f64() < p;
                }
                f
            }
            None => {
                let p = (base_sp_rate + self.support.sp_rate_bonus_pct / 100.0).clamp(0.0, 1.0);
                [self.world_rng.next_f64() < p; 3]
            }
        };
        let spec_for = |sp: bool| {
            self.env
                .master
                .lesson_spec(Some(week), sp, Some(&self.info.family), None)
                .or_else(|| self.env.master.lesson_spec(Some(week), false, None, None))
        };
        let specs = [spec_for(sp_flags[0]), spec_for(sp_flags[1]), spec_for(sp_flags[2])];
        if specs.iter().any(Option::is_none) {
            return ("レッスン".to_string(), "missing lesson spec".to_string());
        }

        // Pick which stat (Vo/Da/Vi) to train using `recommend_week_action`.
        let opts: Vec<WeekOptionInput> = ["vo", "da", "vi"]
            .iter()
            .enumerate()
            .map(|(i, &st)| {
                let ls = specs[i].as_ref().expect("checked");
                WeekOptionInput {
                    raw_label: None,
                    kind: Some(if sp_flags[i] { "sp_lesson" } else { "lesson" }.to_string()),
                    stat: Some(st.to_string()),
                    sp: sp_flags[i],
                    stamina_cost: Some(ls.stamina_cost),
                    expected_gain: Some((ls.perfect_score + self.challenge.lesson_limit_up) as f64),
                }
            })
            .collect();
        let wstatus = self.week_status(week);
        let wparams = self.calibrated_week_params(week);
        let chosen_stat = recommend_week_action(
            &wstatus,
            &opts,
            Some(&self.env.master),
            wparams,
        )
        .ok()
        .and_then(|r| r.stat)
        .unwrap_or_else(|| self.info.stat_bias.first().cloned().unwrap_or_else(|| "vi".to_string()));
        let chosen_idx = stat_idx(&chosen_stat);
        let is_sp = sp_flags[chosen_idx];
        let ls = specs[chosen_idx].clone().expect("checked");
        self.execute_lesson(week, &chosen_stat, chosen_idx, is_sp, ls)
    }

    fn execute_observed_lesson(
        &mut self,
        week: u32,
        stat: &str,
        sp: bool,
    ) -> Result<(String, String), ProduceError> {
        if !matches!(stat, "vo" | "da" | "vi") {
            return Err(ProduceError::InvalidConfig(format!(
                "terminal: invalid lesson stat `{stat}`"
            )));
        }
        let ls = self
            .env
            .master
            .lesson_spec(Some(week), sp, Some(&self.info.family), None)
            .or_else(|| self.env.master.lesson_spec(Some(week), sp, None, None))
            .ok_or_else(|| {
                ProduceError::InvalidConfig(format!(
                    "terminal: missing lesson spec for week {week} sp={sp}"
                ))
            })?;
        Ok(self.execute_lesson(week, stat, stat_idx(stat), sp, ls))
    }

    fn execute_lesson(
        &mut self,
        week: u32,
        chosen_stat: &str,
        chosen_idx: usize,
        is_sp: bool,
        ls: crate::master::LessonSpec,
    ) -> (String, String) {
        let eff_perfect = (ls.perfect_score + self.challenge.lesson_limit_up) as i64;
        let eff_clear = ls.clear_score as i64;
        let events = compile_gimmicks(&ls.gimmicks);
        let mut items = self.battle_item_effects(false);
        if !self.textbook_lesson_effects.is_empty() {
            items.push((*self.textbook_lesson_effects).clone());
        }
        let enchants = self.enchant_effects(Some((chosen_idx, is_sp)), None);
        if !enchants.is_empty() {
            items.push(enchants);
        }
        let mults = StatMap::uniform(1.0);
        let turn_types = default_turns(mults, ls.turns as usize);
        let util = if self.use_battle_utility {
            let growth_mult = [
                1.0 + self.info.growth_rate_permil.vo as f64 / 1000.0
                    + self.support.para_bonus_pct.vo / 100.0,
                1.0 + self.info.growth_rate_permil.da as f64 / 1000.0
                    + self.support.para_bonus_pct.da / 100.0,
                1.0 + self.info.growth_rate_permil.vi as f64 / 1000.0
                    + self.support.para_bonus_pct.vi / 100.0,
            ];
            let planner = {
                let wp = if self.projecting {
                    self.week_params
                } else {
                    self.calibrated_week_params(week)
                };
                let sp_rate = self.sp_rate_map();
                let rival_mult_mid = if self.challenge.enabled {
                    crate::pick::STAT_PLAN_RIVAL_MULT_MIDTERM
                } else {
                    1.0
                };
                let rival_mult_fin = if self.challenge.enabled {
                    crate::pick::STAT_PLAN_RIVAL_MULT_FINAL
                } else {
                    1.0
                };
                crate::pick::StatPlanner::new(
                    &self.env.master,
                    Some(self.info.id.as_str()),
                    crate::pick::StatPlanInputs {
                        week,
                        cap: self.stat_cap as f64,
                        growth_pct: StatMap::new(
                            (growth_mult[0] - 1.0) * 100.0,
                            (growth_mult[1] - 1.0) * 100.0,
                            (growth_mult[2] - 1.0) * 100.0,
                        ),
                        sp_rate,
                        lesson_limit_up: self.challenge.lesson_limit_up as f64,
                        rival_mult_midterm: rival_mult_mid,
                        rival_mult_final: rival_mult_fin,
                        midterm_k: wp.stat_plan_midterm_k,
                        final_k: wp.stat_plan_final_k,
                        score_spread: wp.stat_plan_score_spread,
                    },
                )
            };
            let mut utility = crate::pick::battle_utility_for_lesson_with_planner(
                week as i32,
                self.env.master.total_weeks() as i32,
                self.env.master.midterm_week() as i32,
                self.max_stamina,
                self.rests_left(),
                Some(eff_clear),
                Some(eff_perfect),
                Some([
                    self.stats[0] as f64,
                    self.stats[1] as f64,
                    self.stats[2] as f64,
                ]),
                Some(growth_mult),
                Some(self.stat_cap),
                Some(chosen_idx),
                ls.overflow_split == "equal_all_three",
                planner.as_ref(),
            );
            if !self.projecting && !self.drinks.is_empty() && self.lesson_rollouts != Some(0) {
                // Separate seed stream so forecasting never changes the actual
                // rewards or the coupled draws for subsequent picker decisions.
                let reserve_deals = match self.inner_policy {
                    InnerPolicy::Full => self.deals.max(1),
                    InnerPolicy::Screen | InnerPolicy::FastInner => self.deals.min(2).max(1),
                };
                let opts = RolloutOptions {
                    seed0: mix_seed(self.seed, week as u64, 9),
                    deals: reserve_deals,
                    workers: self.inner_workers.max(1),
                };
                if let Ok(reserve) = crate::pick::drink_reserve(
                    &self.eval_stage_spec(week),
                    &self.env.cards,
                    &self.env.drinks,
                    Some(&self.env.master),
                    opts,
                    self.model,
                ) {
                    if let Some(ref mut le) = utility.lesson_eval {
                        le.drink_exam_values = reserve.exam_values;
                        le.refill_values = reserve.refill_values;
                        le.drink_capacity = reserve.capacity;
                    }
                    utility.drink_values = Some(reserve.drink_values);
                }
            }
            Some(utility)
        } else {
            None
        };

        self.lesson_stat = Some(chosen_idx);
        let (score, end_hp, _) = self.run_battle(
            ls.turns as usize,
            mults,
            turn_types,
            events,
            items,
            Some(eff_clear),
            Some(eff_perfect),
            util,
        );
        self.lesson_stat = None;
        self.stamina = end_hp;
        if self.stamina < self.min_hp_reached {
            self.min_hp_reached = self.stamina;
        }

        let raw_stat_gain = if score >= eff_perfect {
            eff_perfect as i32
        } else if score >= eff_clear {
            (score as i32).max(ls.stat_gain_clear).min(eff_perfect as i32)
        } else {
            ((score as i32) / 2).max(10)
        };
        let final_stat_gain = self.settle_lesson(&ls, chosen_idx, is_sp, raw_stat_gain);

        let drink_cands = self.drink_pools.sample_3(&mut self.world_rng, false, is_sp);
        self.pick_drink_from_3(week, &drink_cands);

        // Lesson rewards name no family: the whole plan pool (master: no family in the reward).
        let card_cands = self.offer_cards(OfferSource::Plan);
        self.pick_card_from_3(week, &card_cands, true, Some(OfferSource::Plan));

        (
            if is_sp { "SPレッスン" } else { "レッスン" }.to_string(),
            format!(
                "{} score={score}/{eff_perfect} (+{final_stat_gain} {}), end_hp={}",
                chosen_stat.to_uppercase(),
                chosen_stat.to_uppercase(),
                self.stamina
            ),
        )
    }

    fn execute_outing(&mut self, week: u32) -> (String, String) {
        let Some(detail) = self.event_menu(week, "activity") else {
            return ("おでかけ".into(), "unresolved menu; no effects applied".into());
        };
        self.fire(MapEvent::ActivityEnd);
        ("おでかけ".to_string(), detail)
    }

    fn execute_allowance(&mut self, week: u32) -> (String, String) {
        self.fire(MapEvent::Present);
        self.p_points += 180;
        let drink_cands = self.drink_pools.sample_3(&mut self.world_rng, false, false);
        self.pick_drink_from_3(week, &drink_cands);
        let card_cands = self.offer_cards_from(OfferSource::Plan, OfferOrigin::Activity);
        // 活動支給 shows a separate, limited カード除去, never a free decline.
        self.pick_card_from_3_with_origin(
            week,
            &card_cands,
            self.reward_policy.can_skip(true),
            Some(OfferSource::Plan),
            OfferOrigin::Activity,
        );
        ("活動支給".to_string(), format!("+180P (P={}), drink+card", self.p_points))
    }

    fn drink_price(&self, rarity: &str) -> i32 {
        let base = self.env.master.consult_cost("drink", 0, Some(rarity)).unwrap_or(50);
        ((base as f64) * (1.0 - self.support.drink_discount_pct / 100.0)).round() as i32
    }

    fn execute_consult(&mut self, week: u32) -> (String, String) {
        self.consult_visit(week, true)
    }

    fn consult_visit(&mut self, week: u32, reveal_shelf: bool) -> (String, String) {
        self.shop_visit(week, reveal_shelf, None).expect("only recorded shelves need validation")
    }

    fn shop_visit(
        &mut self,
        week: u32,
        reveal_shelf: bool,
        replay: Option<&shop_replay::Shelf>,
    ) -> Result<(String, String), ProduceError> {
        // A recorded checkpoint already includes any shop-entry effects.
        if replay.is_none() {
            self.fire(MapEvent::ShopStart);
        }
        let shelf = replay.filter(|_| reveal_shelf);
        // Prices for deletion and strengthening are public. The shelf is
        // unknown until we actually enter the shop.
        let (shop_cards, shop_drinks) = if let Some(stock) = shelf {
            (stock.cards.keys().cloned().collect(), stock.drinks.keys().cloned().collect())
        } else if reveal_shelf {
            let cards = self.offer_cards(OfferSource::Plan);
            let drinks = self.drink_pools.sample_3(&mut self.world_rng, false, false);
            (cards, drinks)
        } else {
            (Vec::new(), Vec::new())
        };
        self.shop_stock(week, shelf, shop_cards, shop_drinks)
    }

    /// Estimate the best upcoming `特別指導` (`special_guidance`) edits on the current deck
    /// in the same units as `shop_stock` (`shop_training_lcb_score`), so `shop_stock` can price
    /// the exact opportunity cost `T(p_points) - T(p_points - price)` of spending P-points
    /// immediately before a `special_guidance` week.
    fn upcoming_training_edits(
        &self,
        spec: &ProduceStageSpec,
        opts: RolloutOptions,
    ) -> Vec<(usize, i32, f64)> {
        if self.p_points <= 0 {
            return Vec::new();
        }
        let mut seen_copies: HashSet<(&str, Option<&[usize]>)> = HashSet::new();
        let candidates: Vec<_> = (0..self.deck.len())
            .filter(|&i| {
                let slots = self.trained.get(&i).map(|(p, _)| p.as_slice());
                seen_copies.insert((self.deck[i].as_str(), slots))
            })
            .flat_map(|i| self.priced_edits(i))
            .collect();
        if candidates.is_empty() {
            return Vec::new();
        }
        let Ok(mut norm) = crate::pick::normalize_stage_spec(spec, Some(&self.env.master)) else {
            return Vec::new();
        };
        let Ok(projection) = crate::pick::forecast::Projection::prepare(
            spec,
            Some(&self.env.master),
            &mut norm,
            opts.seed0,
        ) else {
            return Vec::new();
        };
        let Ok(base) = norm.resolve_deck(&norm.deck, &self.env.cards) else {
            return Vec::new();
        };
        let mut decks = Vec::with_capacity(candidates.len() + 1);
        decks.push(base.clone());
        for (edit, rule) in &candidates {
            let mut deck = base.clone();
            deck[edit.index] = rule.to_card(edit.name.clone());
            decks.push(deck);
        }
        let Ok(mut rows) = crate::pick::rollout_resolved_decks_coupled(
            &norm,
            &decks,
            &self.env.cards,
            &self.env.drinks,
            opts,
            self.model,
        ) else {
            return Vec::new();
        };
        if crate::pick::forecast::grade_rows(projection.as_ref(), &mut rows, |_| false).is_err() {
            return Vec::new();
        }
        let base_scores = &rows[0].scores;
        candidates
            .into_iter()
            .zip(&rows[1..])
            .filter_map(|((edit, _), row)| {
                let (_, delta, _, se) = crate::pick::paired_stats(&row.scores, base_scores);
                let val = Self::shop_training_lcb_score(delta, se, opts.deals);
                (val > 0.0).then_some((edit.index, edit.cost, val))
            })
            .collect()
    }

    fn max_training_value(edits: &[(usize, i32, f64)], budget: i32, max_cards: usize) -> f64 {
        if budget <= 0 || max_cards == 0 || edits.is_empty() {
            return 0.0;
        }
        let mut best = 0.0f64;
        for (i, &(idx_a, cost_a, val_a)) in edits.iter().enumerate() {
            if cost_a > budget {
                continue;
            }
            if val_a > best {
                best = val_a;
            }
            if max_cards >= 2 {
                let rem = budget - cost_a;
                for &(idx_b, cost_b, val_b) in &edits[i + 1..] {
                    if idx_b != idx_a && cost_b <= rem {
                        let sum = val_a + val_b;
                        if sum > best {
                            best = sum;
                        }
                    }
                }
            }
        }
        best
    }

    fn shop_stock(
        &mut self,
        week: u32,
        shelf: Option<&shop_replay::Shelf>,
        mut shop_cards: Vec<String>,
        mut shop_drinks: Vec<String>,
    ) -> Result<(String, String), ProduceError> {
        if self.projecting {
            return early_shop::future_deck::shop(self, &shop_cards);
        }
        let mut used_upgrade = false;
        let mut used_delete = false;
        let mut actions_taken: Vec<String> = Vec::new();

        let is_final_visit = week + 1 == self.env.master.final_week();
        let next_week_is_training = !self.legacy_mechanics
            && self.env.master.week_schedule(week + 1).is_some_and(|s| {
                s.steps.iter().any(|st| st == "special_guidance")
                    && !s.steps.iter().any(|st| st == "consult")
            });
        let max_train_cards = self
            .env
            .master
            .consult
            .customize
            .as_ref()
            .map(|c| c.max_per_visit.max(1) as usize)
            .unwrap_or(2);

        // One sale per recorded slot plus at most one of each service. No second shelf.
        // POLICY[WEEK-11] See docs/decision-policy.md.
        let max_actions = shelf.map_or(
            if is_final_visit { 6 } else { 4 },
            |s| s.cards.len() + s.drinks.len() + 2,
        );
        let midterm_wk = self.env.master.midterm_week();
        let pre_midterm = week < midterm_wk;
        // Derive the plan's expected Midterm `remove_basic` R+ threshold directly from
        // `self.env.items` (e.g. `DeckRarityGe { name: "R", value: 21 }`), with zero
        // hardcoded item names or thresholds.
        let expected_remove_threshold: Option<usize> = if !self.legacy_mechanics && pre_midterm {
            let reward_rules: Vec<Vec<Effect>> = removal_rewards(&self.env.items, &self.info.plan)
                .into_iter()
                .filter_map(|name| self.env.items.get(name).map(|ir| ir.rules.clone()))
                .collect();
            crate::shop_forecast::removal_threshold(&reward_rules)
        } else {
            None
        };
        for _ in 0..max_actions {
            let spec = self.eval_stage_spec(week);
            let mut best_kind: Option<(&str, String, i32, f64)> = None;
            let mut mid_base_mean: Option<f64> = None;

            // Compare unlike purchases on the same deals. Retain the exact
            // drink replacement selected by the ranker instead of paying and
            // then running a second vote that can decline the purchase.
            let opts = self.shop_training_opts(week);
            let use_lcb = opts.deals >= 4;
            let score_of = |delta: f64, se: f64| Self::shop_training_lcb_score(delta, se, opts.deals);
            let training_edits = if next_week_is_training && use_lcb {
                self.upcoming_training_edits(&spec, opts)
            } else {
                Vec::new()
            };
            let training_val_now = if training_edits.is_empty() {
                0.0
            } else {
                Self::max_training_value(&training_edits, self.p_points, max_train_cards)
            };
            let net_score = |delta: f64, se: f64, price: i32| -> f64 {
                let raw = score_of(delta, se);
                if training_edits.is_empty() {
                    raw
                } else {
                    let opp = (training_val_now
                        - Self::max_training_value(
                            &training_edits,
                            self.p_points - price,
                            max_train_cards,
                        ))
                    .max(0.0);
                    raw - opp
                }
            };
            let mut drink_result = None;

            // 1. Drinks
            let afford_drinks: Vec<String> = shop_drinks
                .iter()
                .filter(|d| {
                    let r = self.env.drinks.get(d.as_str()).map(|x| x.rarity.as_str()).unwrap_or("SR");
                    if let Some(stock) = shelf {
                        return stock.drinks[*d] <= self.p_points;
                    }
                    self.drink_price(r) <= self.p_points
                })
                .cloned()
                .collect();
            if let Some(stock) = shelf {
                if !afford_drinks.is_empty() {
                    let quotes = shop_replay::price_drinks_with_options(
                        self,
                        &afford_drinks,
                        opts,
                        stock.mode,
                        false,
                    )?;
                    if let Some(top) = quotes
                        .iter()
                        .filter(|q| net_score(q.delta, q.se, stock.drinks[&q.name]) > 0.0)
                        .max_by(|a, b| {
                            net_score(a.delta, a.se, stock.drinks[&a.name])
                                .total_cmp(&net_score(b.delta, b.se, stock.drinks[&b.name]))
                        })
                    {
                        let mut held = self.drinks.clone();
                        if let Some(i) = top.replace_slot {
                            held[i] = top.name.clone();
                        } else {
                            held.push(top.name.clone());
                        }
                        let price = stock.drinks[&top.name];
                        drink_result = Some(held);
                        best_kind = Some((
                            "drink",
                            top.name.clone(),
                            price,
                            net_score(top.delta, top.se, price),
                        ));
                    }
                }
            } else if !afford_drinks.is_empty() {
                if let Ok(dr) = rank_drinks(
                    &spec,
                    &afford_drinks,
                    DEFAULT_MAX_DRINK_SLOTS,
                    true,
                    &self.env.cards,
                    &self.env.drinks,
                    Some(&self.env.master),
                    opts,
                    self.model,
                ) {
                    if mid_base_mean.is_none() {
                        mid_base_mean = dr
                            .iter()
                            .find(|x| x.candidate.is_none())
                            .map(|x| x.mean_score);
                    }
                    let drink_price_of = |name: &str| {
                        let r = self
                            .env
                            .drinks
                            .get(name)
                            .map(|x| x.rarity.as_str())
                            .unwrap_or("SR");
                        self.drink_price(r)
                    };
                    if let Some(top) = dr
                        .into_iter()
                        .filter_map(|x| {
                            let name = x.candidate.as_deref()?;
                            let price = drink_price_of(name);
                            let sc = net_score(x.delta_vs_base, x.se, price);
                            (sc > 0.0).then_some((x, price, sc))
                        })
                        .max_by(|a, b| a.2.total_cmp(&b.2))
                    {
                        let (row, price, score) = top;
                        let name = row.candidate.unwrap();
                        drink_result = Some(row.resulting_drinks);
                        best_kind = Some(("drink", name, price, score));
                    }
                }
            }

            // 2. Cards
            let afford_cards: Vec<String> = shop_cards
                .iter()
                .filter(|c| {
                    if let Some(stock) = shelf {
                        return stock.cards[*c] <= self.p_points
                            && add_card_to_deck(&self.deck, c, &self.env.cards, &BTreeMap::new()) != self.deck;
                    }
                    let r = self.env.cards.get(c.as_str()).map(|x| x.rarity.as_str()).unwrap_or("SR");
                    let price = self.env.master.consult_cost("card", 0, Some(r)).unwrap_or(85);
                    price <= self.p_points
                })
                .cloned()
                .collect();
            if !afford_cards.is_empty() {
                if let Ok(cr) = rank_cards(
                    &spec,
                    &afford_cards,
                    true,
                    &self.env.cards,
                    &self.env.drinks,
                    Some(&self.env.master),
                    opts,
                    self.model,
                ) {
                    if mid_base_mean.is_none() {
                        mid_base_mean = cr
                            .iter()
                            .find(|x| x.candidate.is_none())
                            .map(|x| x.mean_score);
                    }
                    let card_price_of = |name: &str| {
                        if let Some(s) = shelf {
                            return s.cards[name];
                        }
                        let r = self
                            .env
                            .cards
                            .get(name)
                            .map(|x| x.rarity.as_str())
                            .unwrap_or("SR");
                        self.env.master.consult_cost("card", 0, Some(r)).unwrap_or(85)
                    };
                    if let Some((row, price, score)) = cr
                        .into_iter()
                        .filter_map(|x| {
                            let name = x.candidate.as_deref()?;
                            let price = card_price_of(name);
                            let sc = net_score(x.delta_vs_base, x.se, price);
                            (sc > 0.0).then_some((x, price, sc))
                        })
                        .max_by(|a, b| a.2.total_cmp(&b.2))
                    {
                        if best_kind.as_ref().is_none_or(|b| score > b.3) {
                            let name = row.candidate.unwrap();
                            best_kind = Some(("card", name, price, score));
                        }
                    }
                }
            }

            let prune_basics = is_final_visit
                && crate::shop_forecast::removal_threshold(&spec.items).is_some_and(|thresh| {
                    let r_plus = self
                        .deck
                        .iter()
                        .filter(|c| {
                            self.env
                                .cards
                                .get(c.as_str())
                                .is_some_and(crate::shop_forecast::rare)
                        })
                        .count();
                    r_plus >= thresh
                });

            // 3. Upgrade (max 1 per visit)
            let up_cost = self
                .env
                .master
                .consult_cost("upgrade", self.upgrade_count, None)
                .unwrap_or(100 + 25 * self.upgrade_count);
            let up_cost = shelf.map_or(up_cost, |s| s.upgrade);
            if !used_upgrade && self.p_points >= up_cost {
                let up_filtered: Option<Vec<String>> = if prune_basics {
                    Some(
                        self.deck
                            .iter()
                            .filter(|c| !c.contains("基本") && terminal::can_upgrade(self.env, c))
                            .cloned()
                            .collect(),
                    )
                } else {
                    None
                };
                if up_filtered.as_ref().is_none_or(|v| !v.is_empty()) {
                    if let Ok(ur) = rank_upgrades(
                        &spec,
                        up_filtered.as_deref(),
                        &self.env.cards,
                        &self.env.drinks,
                        Some(&self.env.master),
                        opts,
                        self.model,
                    ) {
                        if mid_base_mean.is_none() {
                            mid_base_mean = ur
                                .iter()
                                .find(|x| x.candidate.is_none())
                                .map(|x| x.mean_score);
                        }
                        if let Some(top) = ur
                            .into_iter()
                            .filter(|x| {
                                x.candidate.is_some()
                                    && net_score(x.delta_vs_base, x.se, up_cost) > 0.0
                            })
                            .max_by(|a, b| {
                                net_score(a.delta_vs_base, a.se, up_cost)
                                    .total_cmp(&net_score(b.delta_vs_base, b.se, up_cost))
                            })
                        {
                            let score = net_score(top.delta_vs_base, top.se, up_cost);
                            if best_kind.as_ref().is_none_or(|b| score > b.3) {
                                if let Some(name) = top.candidate {
                                    best_kind = Some(("upgrade", name, up_cost, score));
                                }
                            }
                        }
                    }
                }
            }

            // 4. Delete (max 1 per visit, keep deck > 6; CardType::Trouble is non-deletable in 相談)
            let del_cost = self
                .env
                .master
                .consult_cost("delete", self.delete_count, None)
                .unwrap_or(100 + 25 * self.delete_count);
            let del_cost = shelf.map_or(del_cost, |s| s.delete);
            let prune_basic_deletes = prune_basics || expected_remove_threshold.is_some();
            let protect_rare_for_removal = expected_remove_threshold.is_some_and(|thresh| {
                let r_plus = self
                    .deck
                    .iter()
                    .filter(|c| {
                        self.env
                            .cards
                            .get(c.as_str())
                            .is_some_and(crate::shop_forecast::rare)
                    })
                    .count();
                r_plus < thresh
            });
            if !used_delete && self.p_points >= del_cost && self.deck.len() > 6 {
                let removable: Vec<String> = self
                    .deck
                    .iter()
                    .filter(|c| {
                        (!prune_basic_deletes || !c.contains("基本"))
                            && self.env.cards.get(c.as_str()).is_some_and(|card| {
                                card.card_type != CardType::Trouble
                                    && (!protect_rare_for_removal
                                        || !crate::shop_forecast::rare(card))
                            })
                    })
                    .cloned()
                    .collect();
                if !removable.is_empty() {
                    let delete_spec = if pre_midterm && !self.legacy_mechanics {
                        Some(self.eval_stage_spec_for(week, "final"))
                    } else {
                        None
                    };
                    let eval_spec = delete_spec.as_ref().unwrap_or(&spec);
                    if let Ok(dlr) = rank_deletes(
                        eval_spec,
                        Some(&removable),
                        true,
                        &self.env.cards,
                        &self.env.drinks,
                        Some(&self.env.master),
                        opts,
                        self.model,
                    ) {
                        let scale = if delete_spec.is_some() {
                            let final_base = dlr
                                .iter()
                                .find(|x| x.candidate.is_none())
                                .map(|x| x.mean_score);
                            match (mid_base_mean, final_base) {
                                (Some(m), Some(f)) if m > 0.0 && f > 0.0 => (m / f).min(1.0),
                                _ => 1.0,
                            }
                        } else {
                            1.0
                        };
                        if let Some(top) = dlr
                            .into_iter()
                            .filter(|x| {
                                x.candidate.is_some()
                                    && net_score(x.delta_vs_base * scale, x.se * scale, del_cost)
                                        > 0.0
                            })
                            .max_by(|a, b| {
                                net_score(a.delta_vs_base * scale, a.se * scale, del_cost)
                                    .total_cmp(&net_score(
                                        b.delta_vs_base * scale,
                                        b.se * scale,
                                        del_cost,
                                    ))
                            })
                        {
                            let score =
                                net_score(top.delta_vs_base * scale, top.se * scale, del_cost);
                            if best_kind.as_ref().is_none_or(|b| score > b.3) {
                                let name = top.candidate.unwrap();
                                best_kind = Some(("delete", name, del_cost, score));
                            }
                        }
                    }
                }
            }

            let Some((kind, target, price, _)) = best_kind else {
                break;
            };
            self.p_points -= price;
            match kind {
                "drink" => {
                    shop_drinks.retain(|d| d != &target);
                    self.drinks = drink_result.expect("chosen drink has a ranked inventory");
                    if shelf.is_none_or(|s| s.mode.acquisition()) {
                        self.fire(MapEvent::DrinkGet);
                    }
                    self.fire(MapEvent::ShopBuyDrink);
                    actions_taken.push(format!("buy_drink:{target}(-{price}P)"));
                }
                "card" => {
                    shop_cards.retain(|c| c != &target);
                    self.acquire_card_from(&target, "shop");
                    self.fire(MapEvent::ShopBuyCard);
                    actions_taken.push(format!("buy_card:{target}(-{price}P)"));
                }
                "upgrade" => {
                    used_upgrade = true;
                    self.upgrade_count += 1;
                    if let Some(pos) = self.deck.iter().position(|c| c == &target) {
                        self.upgrade_card(pos);
                    }
                    actions_taken.push(format!("upgrade:{target}+(-{price}P)"));
                }
                "delete" => {
                    used_delete = true;
                    self.delete_count += 1;
                    if let Some(pos) = self.deck.iter().position(|c| c == &target) {
                        let old = self.remove_copy(pos);
                        self.fire(MapEvent::CardDelete(&old));
                    }
                    actions_taken.push(format!("delete:{target}(-{price}P)"));
                }
                _ => break,
            }
        }

        Ok((
            "相談".to_string(),
            if actions_taken.is_empty() {
                format!("skip (P={})", self.p_points)
            } else {
                actions_taken.join(", ")
            },
        ))
    }

    // POLICY[WEEK-12] See docs/decision-policy.md.
    fn execute_special_guidance(&mut self, week: u32) -> (String, String) {
        if self.projecting {
            return early_shop::future_deck::train(self, week);
        }
        if !self.legacy_mechanics {
            return self.train_copies(week);
        }
        self.legacy_guidance(week)
    }

    // POLICY[WEEK-12] See docs/decision-policy.md.
    fn legacy_guidance(&mut self, week: u32) -> (String, String) {
        self.fire(MapEvent::CustomizeStart);
        let Some(ref customs) = self.env.customs else {
            return ("特別指導".to_string(), "no customs.json loaded".to_string());
        };
        let max_per_visit = self
            .env
            .master
            .consult
            .customize
            .as_ref()
            .map(|c| c.max_per_visit)
            .unwrap_or(2)
            .max(1) as usize;

        let mut actions_taken = Vec::new();
        for _ in 0..max_per_visit {
            let budget = self.p_points;
            let mut seen_cards: HashSet<String> = HashSet::new();
            let spec = self.eval_stage_spec(week);
            let deck_snapshot = self.deck.clone();

            let mut best: Option<(String, String, Vec<usize>, i32, CardRule, f64)> = None;
            let opts = self.rollout_opts();
            for card_name in &deck_snapshot {
                if !seen_cards.insert(card_name.clone()) {
                    continue;
                }
                let base_rule = self
                    .custom_rules
                    .get(card_name)
                    .or_else(|| self.env.card_rules.get(card_name));
                let Some(base_rule) = base_rule else {
                    continue;
                };
                let cur_picks = self
                    .custom_picks
                    .get(card_name)
                    .map(Vec::as_slice)
                    .unwrap_or(&[]);
                let steps = customs.next_steps(card_name, base_rule, cur_picks, budget);
                if steps.is_empty() {
                    continue;
                }
                let variants: Vec<(String, CardRule)> = steps
                    .iter()
                    .map(|(lbl, _, _, rule)| (lbl.clone(), rule.clone()))
                    .collect();
                if let Ok(ranked) = rank_customs(
                    &spec,
                    card_name,
                    &variants,
                    true,
                    &self.env.cards,
                    &self.env.drinks,
                    Some(&self.env.master),
                    opts,
                    self.model,
                ) {
                    if let Some(top) = ranked.into_iter().find(|r| r.candidate.is_some()) {
                        if top.delta_vs_base > 0.0
                            && best.as_ref().is_none_or(|b| top.delta_vs_base > b.5)
                        {
                            let lbl = top.candidate.unwrap();
                            if let Some((_, next_picks, cost, rule)) =
                                steps.into_iter().find(|s| s.0 == lbl)
                            {
                                best = Some((
                                    card_name.clone(),
                                    lbl,
                                    next_picks,
                                    cost,
                                    rule,
                                    top.delta_vs_base,
                                ));
                            }
                        }
                    }
                }
            }

            let Some((card_name, lbl, next_picks, cost, rule, _)) = best else {
                break;
            };
            self.p_points -= cost;
            self.custom_rules.insert(card_name.clone(), rule);
            self.custom_picks.insert(card_name.clone(), next_picks);
            self.custom_count += 1;
            self.fire(MapEvent::Customize);
            actions_taken.push(format!("{card_name}[{lbl}](-{cost}P)"));
        }

        (
            "特別指導".to_string(),
            if actions_taken.is_empty() {
                format!("none (P={})", self.p_points)
            } else {
                actions_taken.join(", ")
            },
        )
    }

    /// Price the visit on independent, matched final deals. The midterm
    /// contribution is already fixed and its stat bonus is in self.stats.
    fn visit_value(&self, week: u32, opts: RolloutOptions) -> Result<f64, ProduceError> {
        let values = self.visit_samples(week, opts)?;
        Ok(values.iter().sum::<f64>() / values.len() as f64)
    }

    fn visit_samples(&self, week: u32, opts: RolloutOptions) -> Result<Vec<f64>, ProduceError> {
        let exam = self.env.master.exam_spec("final", Some(&self.info.id), None, None)
            .ok_or_else(|| ProduceError::InvalidConfig("missing final exam".into()))?;
        let scores = crate::pick::eval_deck(
            &self.eval_stage_spec(week), &self.env.cards, &self.env.drinks,
            Some(&self.env.master), opts, self.model,
        )?.scores;
        let mut rng = Rng::seed_from_u64(mix_seed(opts.seed0, week as u64, 113));
        let rival_mult = self.triggers.rival_mult(&self.challenge);
        Ok(scores.iter().map(|&score| {
            let score = score.round() as i64;
            let (rank, _) = rank_against_rivals(score, &exam, rival_mult, &mut rng);
            let post = crate::rating::apply_exam_rank_stat_bonus(self.stats, 0, rank);
            crate::rating::eval_legend_with_cap(post, 0, 0, score, rank, self.stat_cap).total as f64
        }).collect())
    }

    /// Both buttons consume the same weekly slot. Forecast `相談` via
    /// Monte-Carlo hidden-shelf expectation (without mutating `self.world_rng`
    /// or leaking the real shelf), then enter exactly one venue on the real state.
    // POLICY[WEEK-13] See docs/decision-policy.md.
    fn execute_final_visit(&mut self, week: u32) -> Result<(String, String), ProduceError> {
        if self.projecting {
            // Choose a venue before the simulated shelf is drawn.
            return Ok(if self.world_rng.gen_range(2) == 0 {
                self.execute_consult(week)
            } else {
                self.execute_special_guidance(week)
            });
        }
        let before = self.p_points;
        let visit_deals = match self.inner_policy {
            InnerPolicy::Full => self.deals.max(8),
            InnerPolicy::Screen | InnerPolicy::FastInner => self.deals.max(1),
        };
        let opts = RolloutOptions {
            deals: visit_deals,
            seed0: mix_seed(self.seed, week as u64, 111),
            workers: self.inner_workers,
        };
        let mut preview = self.clone();
        // Do not reveal future trigger rolls or advance the real streams.
        preview.proc_rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 112));
        preview.world_rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 114));
        let shelf_samples = match self.inner_policy {
            InnerPolicy::Full => FINAL_VISIT_SHELF_SAMPLES,
            InnerPolicy::FastInner => 2,
            InnerPolicy::Screen => 1,
        };
        let mut shop_sum = 0.0;
        for k in 0..shelf_samples {
            let mut shop = preview.clone();
            shop.proc_rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 120 + k as u64));
            shop.world_rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, 140 + k as u64));
            shop.consult_visit(week, true);
            shop_sum += shop.visit_value(week, opts)?;
        }
        let shop_value = shop_sum / shelf_samples as f64;
        let mut training = preview.clone();
        training.execute_special_guidance(week);
        let training_value = training.visit_value(week, opts)?;
        preview.fire(MapEvent::CustomizeStart);
        let exit_value = preview.visit_value(week, opts)?;
        let training_dominates_exit = !training.legacy_mechanics
            && training.custom_count > preview.custom_count
            && training.stamina >= preview.stamina
            && training
                .stats
                .iter()
                .zip(preview.stats)
                .all(|(&a, b)| a >= b)
            && training.trained.iter().all(|(&idx, (picks, rule))| {
                if let Some((prev_picks, prev_rule)) = preview.trained.get(&idx) {
                    picks == prev_picks || training::rule_strictly_dominates(prev_rule, rule)
                } else {
                    self.env
                        .card_rules
                        .get(&preview.deck[idx])
                        .is_some_and(|base| training::rule_strictly_dominates(base, rule))
                }
            });
        // A tie keeps the opportunity to see and decline the hidden shelf.
        // Never exit without purchase when a strictly-dominating training plan exists.
        let effective_training_value = if training_dominates_exit {
            training_value.max(exit_value)
        } else {
            training_value
        };
        let (action, receipt) = if shop_value >= effective_training_value.max(exit_value) {
            self.execute_consult(week)
        } else if training_value > exit_value || training_dominates_exit {
            self.execute_special_guidance(week)
        } else {
            self.fire(MapEvent::CustomizeStart);
            ("特別指導".to_string(), "exit without purchase".to_string())
        };
        Ok((action, format!(
            "{receipt} | P={before}→{} | projected eval excluding midterm: shop={shop_value:.1}, training={training_value:.1}, training_exit={exit_value:.1}",
            self.p_points
        )))
    }

    fn execute_exam(&mut self, kind: &str) -> (i64, u8, ExamSpec) {
        let pre_rec_permil = self
            .env
            .master
            .scenario
            .settings
            .before_audition_refresh_stamina_recovery_permil;
        let rec_ratio = if pre_rec_permil > 0 {
            pre_rec_permil as f64 / 1000.0
        } else {
            0.70
        };
        self.recover_pct(rec_ratio * 100.0);

        let ex = self
            .env
            .master
            .exam_spec(kind, Some(&self.info.id), None, None)
            .expect("exam_spec must exist for midterm/final");

        let mults = ex.score_mults(self.stats[0] as f64, self.stats[1] as f64, self.stats[2] as f64);
        let turn_types = exam_turns(ex.weights, ex.turns as usize);
        let rival_mult = self.challenge.rival_mult_after(
            self.triggers.slot1,
            self.triggers.school_end,
            self.triggers.every3,
        );
        let mut rec = ExamTrace {
            kind: kind.to_string(),
            stats: self.stats,
            stamina: self.stamina,
            max_stamina: self.max_stamina,
            deck: self.deck.clone(),
            drinks: self.drinks.clone(),
            mults: mults.as_array(),
            turn_types: turn_types.iter().map(|t| t.as_str().to_string()).collect(),
            rival_mult,
            ..Default::default()
        };
        let events = compile_gimmicks(&ex.gimmicks);
        let mut items = self.battle_item_effects(true);
        let enchants = self.enchant_effects(None, Some(kind));
        if !enchants.is_empty() {
            items.push(enchants);
        }
        let week = if kind == "midterm" {
            self.env.master.midterm_week()
        } else {
            self.env.master.final_week()
        };
        let fail_score = if kind == "midterm" {
            ex.target_score(ex.rank_threshold)
                .map(|t| ((t as f64) * rival_mult).round() as i64)
                .unwrap_or(0)
        } else {
            0
        };
        let rival_bands = crate::pick::exam_rival_bands(&ex, rival_mult);
        let util = if self.use_battle_utility {
            Some(crate::pick::battle_utility_for_exam(
                week as i32,
                self.env.master.total_weeks() as i32,
                &rival_bands,
                fail_score,
                None,
            ))
        } else {
            None
        };

        let (score, _, end_stamina) = self.run_battle(
            ex.turns as usize,
            mults,
            turn_types,
            events,
            items,
            None,
            None,
            util,
        );
        // Zero recovery after Midterm; exact remaining stamina carries into W11.
        self.stamina = end_stamina;
        if self.stamina < self.min_hp_reached {
            self.min_hp_reached = self.stamina;
        }

        let (rank, rivals) = rank_against_rivals(score, &ex, rival_mult, &mut self.rng);
        rec.score = score;
        rec.rank = rank;
        rec.end_stamina = self.stamina;
        rec.drinks_left = self.drinks.clone();
        let mut sorted = rivals.clone();
        sorted.sort_unstable_by(|a, b| b.cmp(a));
        rec.pass_line = sorted.get((ex.rank_threshold as usize).saturating_sub(1)).copied().unwrap_or(0);
        rec.rivals = rivals;
        self.exam_log.push(rec);
        self.fire(MapEvent::AuditionEnd);
        (score, rank, ex)
    }

    fn week_status(&self, week: u32) -> WeekStatus {
        let total = self.env.master.total_weeks();
        let mid = self.env.master.midterm_week();
        WeekStatus {
            week,
            total_weeks: Some(total),
            midterm_week: Some(mid),
            difficulty: Some("legend".to_string()),
            idol: Some(self.info.id.clone()),
            stamina: Some(self.stamina),
            max_stamina: Some(self.max_stamina),
            stamina_floor: None,
            rests_left: Some(self.rests_left() as u32),
            stats: self.stats_map(),
            stat_caps: Some(StatMap::uniform(self.stat_cap as f64)),
            stat_weights: Some(self.stat_weights),
            p_points: self.p_points,
            drinks_count: self.drinks.len(),
            max_drinks: Some(DEFAULT_MAX_DRINK_SLOTS),
            deck_size: Some(self.deck.len()),
            weeks_to_exam: Some(if week < mid {
                mid - week
            } else {
                total.saturating_sub(week)
            }),
            next_is_oikomi: false,
            next_is_exam: week + 1 == mid || week + 1 == total,
            growth_pct: Some(StatMap::new(
                self.info.growth_rate_permil.vo as f64 / 10.0 + self.support.para_bonus_pct.vo,
                self.info.growth_rate_permil.da as f64 / 10.0 + self.support.para_bonus_pct.da,
                self.info.growth_rate_permil.vi as f64 / 10.0 + self.support.para_bonus_pct.vi,
            )),
            sp_rate: Some(self.sp_rate_map()),
            lesson_limit_up: Some(self.challenge.lesson_limit_up as f64),
            rival_mult_midterm: (!self.challenge.enabled).then_some(1.0),
            rival_mult_final: (!self.challenge.enabled).then_some(1.0),
        }
    }

    /// Deterministic 64-bit fingerprint of the current idol, phase, deck, trained/custom cards,
    /// drinks, battle items, and policy model for caching dynamically calibrated `StatPlanner` `K`.
    fn k_calibration_fingerprint(&self, week: u32) -> u64 {
        let mut h: u64 = 0xcbf2_9ce4_8422_2325;
        let mut mix = |bytes: &[u8]| {
            for &b in bytes {
                h ^= b as u64;
                h = h.wrapping_mul(0x0100_0000_01b3);
            }
            h ^= 0xff;
            h = h.wrapping_mul(0x0100_0000_01b3);
        };
        mix(self.info.id.as_bytes());
        let post_mid = week > self.env.master.midterm_week();
        mix(&[
            post_mid as u8,
            self.model.is_some() as u8,
            self.signature_item_upgraded as u8,
            self.triggers.slot1 as u8,
            self.triggers.school_end as u8,
            self.triggers.every3 as u8,
        ]);
        let mut deck_sorted: Vec<&str> = self.deck.iter().map(String::as_str).collect();
        deck_sorted.sort_unstable();
        for c in deck_sorted {
            mix(c.as_bytes());
        }
        for (&idx, (picks, _)) in &self.trained {
            if let Some(name) = self.deck.get(idx) {
                mix(name.as_bytes());
            }
            for &p in picks {
                mix(&(p as u32).to_le_bytes());
            }
        }
        for (name, picks) in &self.custom_picks {
            mix(name.as_bytes());
            for &p in picks {
                mix(&(p as u32).to_le_bytes());
            }
        }
        let mut drinks_sorted: Vec<&str> = self.drinks.iter().map(String::as_str).collect();
        drinks_sorted.sort_unstable();
        for d in drinks_sorted {
            mix(d.as_bytes());
        }
        let mut items_sorted: Vec<&str> = self
            .held_items
            .iter()
            .chain(self.support.support_items.iter())
            .chain(self.challenge.items.iter())
            .map(String::as_str)
            .collect();
        items_sorted.sort_unstable();
        for it in items_sorted {
            mix(it.as_bytes());
        }
        h
    }

    /// Return `week_params` with deck-/loadout-calibrated `(stat_plan_midterm_k, stat_plan_final_k)`
    /// when `dynamic_stat_plan_k` is enabled and no explicit `K` override was supplied.
    fn calibrated_week_params(&self, week: u32) -> WeekHeuristicParams {
        let mut params = self.week_params;
        if !params.dynamic_stat_plan_k || !params.use_stat_plan {
            return params;
        }
        let mid_default = (params.stat_plan_midterm_k - STAT_PLAN_MIDTERM_K).abs() < 1e-6;
        let fin_default = (params.stat_plan_final_k - STAT_PLAN_FINAL_K).abs() < 1e-6;
        if !mid_default && !fin_default {
            return params;
        }
        let key = self.k_calibration_fingerprint(week);
        if let Ok(guard) = self.env.k_cache.lock() {
            if let Some(&(mk, fk)) = guard.get(&key) {
                if mid_default {
                    params.stat_plan_midterm_k = mk;
                }
                if fin_default {
                    params.stat_plan_final_k = fk;
                }
                return params;
            }
        }
        let items = self.battle_item_effects(true);
        let custom_instances: BTreeMap<usize, crate::pick::instances::InstanceRule> = self
            .trained
            .iter()
            .filter_map(|(&index, (_, rule))| {
                Some((
                    index,
                    crate::pick::instances::InstanceRule {
                        name: self.deck.get(index)?.clone(),
                        rule: rule.clone(),
                    },
                ))
            })
            .collect();
        let stats_arr = [self.stats[0] as f64, self.stats[1] as f64, self.stats[2] as f64];
        let post_mid = week > self.env.master.midterm_week();
        let fk = calibrate_exam_k(
            &self.env.master,
            ExamCalibrationInput {
                idol: &self.info.id,
                exam_kind: "final",
                week,
                stats: stats_arr,
                deck: &self.deck,
                drinks: &self.drinks,
                items: items.clone(),
                custom_rules: self.custom_rules.clone(),
                custom_instances: custom_instances.clone(),
                stamina: self.stamina,
                max_stamina: self.max_stamina,
                deals: 4,
                seed0: 0x5349_4D4B_4649_4E01,
                search_rollouts: 16,
                workers: 1,
            },
            &self.env.cards,
            &self.env.drinks,
            self.model,
        )
        .map(|c| c.k)
        .unwrap_or(STAT_PLAN_FINAL_K);
        let mk = if post_mid {
            STAT_PLAN_MIDTERM_K
        } else {
            calibrate_exam_k(
                &self.env.master,
                ExamCalibrationInput {
                    idol: &self.info.id,
                    exam_kind: "midterm",
                    week,
                    stats: stats_arr,
                    deck: &self.deck,
                    drinks: &self.drinks,
                    items,
                    custom_rules: self.custom_rules.clone(),
                    custom_instances,
                    stamina: self.stamina,
                    max_stamina: self.max_stamina,
                    deals: 4,
                    seed0: 0x5349_4D4B_4D49_4401,
                    search_rollouts: 16,
                    workers: 1,
                },
                &self.env.cards,
                &self.env.drinks,
                self.model,
            )
            .map(|c| c.k)
            .unwrap_or(STAT_PLAN_MIDTERM_K)
        };
        if let Ok(mut guard) = self.env.k_cache.lock() {
            if guard.len() > 8192 {
                guard.clear();
            }
            guard.insert(key, (mk, fk));
        }
        if mid_default {
            params.stat_plan_midterm_k = mk;
        }
        if fin_default {
            params.stat_plan_final_k = fk;
        }
        params
    }

    // POLICY[WEEK-10] See docs/decision-policy.md.
    fn execute_choice_week(
        &mut self,
        week: u32,
        steps: &[String],
        experiment: Option<&mut early_shop::Trial>,
    ) -> Result<(String, String), ProduceError> {
        if self.week != week || !self.env.master.week_schedule(week).is_some_and(|s| s.steps == steps) {
            return Err(ProduceError::InvalidConfig("stale or mismatched activity menu".into()));
        }
        let options = activity::menu(self, steps, self.legacy_mechanics)?;
        let wparams = self.calibrated_week_params(week);
        let (best, _) = activity::recommend(self, &options, wparams)?;
        if let Some(sp) = self.activity_sp.filter(|_| {
            !self.projecting && options.len() > 1 && week > self.env.master.midterm_week()
        }) {
            let decision = activity::plan(self, &options, best, sp)?;
            let selected = decision.chosen;
            self.activity_decision = Some(decision);
            return self.execute_activity(week, selected, experiment);
        }
        self.execute_activity(week, best, experiment)
    }

    fn execute_activity(
        &mut self,
        week: u32,
        action: activity::Venue,
        experiment: Option<&mut early_shop::Trial>,
    ) -> Result<(String, String), ProduceError> {
        use activity::Venue;
        Ok(match action {
            Venue::Outing => self.execute_outing(week),
            Venue::Consult => return early_shop::visit(self, experiment),
            Venue::Rest => {
                let rec_permil = self
                    .env
                    .master
                    .scenario
                    .settings
                    .refresh_stamina_recovery_permil;
                // POLICY[WEEK-05] See docs/decision-policy.md.
                let pct = if rec_permil > 0 {
                    rec_permil as f64 / 10.0
                } else {
                    70.0
                };
                self.recover_pct(pct);
                self.rests_used += 1;
                self.fire(MapEvent::Rest);
                ("休む".to_string(), format!("+{pct:.0}% HP -> {}/{}", self.stamina, self.max_stamina))
            }
            Venue::Allowance => self.execute_allowance(week),
        })
    }
}

/// Race every live-style decision with an independently hidden draw pile.
/// Shared by full Produce simulations and same-deck final retry estimates.
pub(crate) fn play_searched_battle(
    s: gk_exam::State,
    brng: gk_exam::KeyedRng,
    battle_seed: u64,
    obj: Objective,
    rollouts_per_decision: usize,
    model: Option<&DistillModel>,
    plan_weights: Option<PlanWeights>,
) -> gk_exam::State {
    play_with_probe(
        s,
        brng,
        battle_seed,
        obj,
        rollouts_per_decision,
        model,
        plan_weights,
        None,
        AdaptiveRaceConfig::default(),
    )
}

/// Zero-rollout greedy battle mode (`exam_rollouts == 0` / `lesson_rollouts == 0`).
/// Hides the draw pile at each decision, evaluates each legal action via `DistillModel::prepare_base`
/// + `value_from_base` (or 1-step heuristic `value` when no model is loaded), and steps the keyed state.
// POLICY[TERM-01] Fast 0-rollout greedy battle mode for non-lossless effort screening.
fn play_greedy_battle(
    mut s: gk_exam::State,
    mut brng: gk_exam::KeyedRng,
    battle_seed: u64,
    model: Option<&DistillModel>,
    plan_weights: Option<PlanWeights>,
    probe: Option<&battle_terminal::Probe>,
) -> gk_exam::State {
    let mut hide_rng = Rng::seed_from_u64(battle_seed ^ 0x686964655f736565);
    let mut eval_rng_stream = Rng::seed_from_u64(battle_seed ^ 0x7365617263685f30);
    let map = model.map(|m| m.map_pool_for_state(&s));
    let mut scratch = model.map(DistillScratch::new);
    let weights = plan_weights
        .map(|b| weights_for_with_base(&s, b))
        .unwrap_or_else(|| exam_weights_for(&s));
    let mut view = s.clone();
    let mut cand = s.clone();

    let mut index = 0usize;
    while !s.done {
        let mut acts = legal_actions(&s);
        if acts.is_empty() {
            break;
        }
        // Conserve P-drinks in lessons and positive-drink-weight exams (matches RolloutPolicy::Distilled)
        // when at least one non-drink action is legal, because distilled Q-models score immediate exam score only.
        let conserve_drinks = s.is_lesson || s.utility().is_some_and(|u| u.drink_weight > 0.0);
        if conserve_drinks && acts.len() > 1 {
            let has_non_drink = acts.iter().any(|a| !matches!(a, ExamAction::Drink(_)));
            if has_non_drink {
                acts.retain(|a| !matches!(a, ExamAction::Drink(_)));
            }
        }
        let chosen_action = if acts.len() == 1 {
            acts[0]
        } else {
            view.clone_from_state(&s);
            shuffle_pile(&mut view, &mut hide_rng);
            let step_seed = eval_rng_stream.next_u64();
            let mut best_action = acts[0];
            let mut best_is_perfect = false;
            let mut best_v = f64::NEG_INFINITY;
            let mut has_best = false;

            if let (Some(m), Some(map), Some(sc)) = (model, map.as_ref(), scratch.as_mut()) {
                m.prepare_base(&view, map, sc);
                for &a in &acts {
                    cand.clone_from_state(&view);
                    let mut local_rng = Rng::seed_from_u64(step_seed);
                    exam_apply(&mut cand, a, &mut local_rng);
                    cand.chosen.clear();
                    let (is_perfect, v) =
                        if view.is_lesson && (cand.done || cand.is_lesson_perfect()) {
                            (true, lesson_outcome(&cand))
                        } else {
                            (false, m.value_from_base(&view, &cand, map, sc))
                        };
                    if !has_best
                        || (is_perfect && !best_is_perfect)
                        || (is_perfect == best_is_perfect && v > best_v)
                    {
                        best_is_perfect = is_perfect;
                        best_v = v;
                        best_action = a;
                        has_best = true;
                    }
                }
            } else {
                for &a in &acts {
                    cand.clone_from_state(&view);
                    let mut local_rng = Rng::seed_from_u64(step_seed);
                    exam_apply(&mut cand, a, &mut local_rng);
                    cand.chosen.clear();
                    let v = exam_value(&cand, &weights);
                    if !has_best || v > best_v {
                        best_v = v;
                        best_action = a;
                        has_best = true;
                    }
                }
            }
            let picked = probe
                .filter(|p| p.index == index)
                .map_or(best_action, |p| p.choose(&s, &acts, best_action));
            index += 1;
            picked
        };
        s.forced.clear();
        step(&mut s, chosen_action, &mut brng);
        s.forced.clear();
    }
    s
}

fn play_with_probe(
    mut s: gk_exam::State,
    mut brng: gk_exam::KeyedRng,
    battle_seed: u64,
    obj: Objective,
    rollouts_per_decision: usize,
    model: Option<&DistillModel>,
    plan_weights: Option<PlanWeights>,
    probe: Option<&battle_terminal::Probe>,
    adaptive: AdaptiveRaceConfig,
) -> gk_exam::State {
    let mut hide_rng = Rng::seed_from_u64(battle_seed ^ 0x686964655f736565);
    let mut search_rng = Rng::seed_from_u64(battle_seed ^ 0x7365617263685f30);
    let mut ws = SearchWorkspace::for_state(&s, model).with_adaptive(adaptive);
    let mut view = s.clone();

    let mut index = 0;
    while !s.done {
        let acts = legal_actions(&s);
        if acts.is_empty() {
            break;
        }
        let (chosen_action, forced_choices) = if acts.len() == 1 {
            (acts[0], Vec::new())
        } else {
            view.clone_from_state(&s);
            shuffle_pile(&mut view, &mut hide_rng);
            let cfg = SearchConfig {
                budget_s: 0.0,
                max_rollouts: Some(rollouts_per_decision),
                objective: obj,
                workers: 1,
                seed: search_rng.next_u64(),
                weights: plan_weights,
                collect_traces: false,
                ..Default::default()
            };
            let res = ws.evaluate(&view, &cfg, model);
            let best = probe.filter(|p| p.index == index)
                .map_or(res.best_action, |p| p.choose(&s, &acts, res.best_action));
            index += 1;
            let forced: Vec<ForcedChoice> = res
                .best_choices(best)
                .iter()
                .map(|k| match k {
                    OptionKey::None => ForcedChoice::None,
                    OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
                })
                .collect();
            (best, forced)
        };
        s.forced = forced_choices;
        step(&mut s, chosen_action, &mut brng);
        s.forced.clear();
    }
    s
}

fn stat_idx(k: &str) -> usize {
    match k {
        "vo" => 0,
        "da" => 1,
        _ => 2,
    }
}

fn stat_jp(k: &str) -> &'static str {
    match k {
        "vo" => "ボーカル",
        "da" => "ダンス",
        _ => "ビジュアル",
    }
}

pub(crate) fn rank_against_rivals(score: i64, ex: &ExamSpec, rival_mult: f64, rng: &mut Rng) -> (u8, Vec<i64>) {
    let mut drawn = Vec::with_capacity(ex.rivals.len());
    if ex.rivals.is_empty() {
        return (1, drawn);
    }
    let mut rank: u8 = 1;
    for r in &ex.rivals {
        let span = (r.max - r.min).max(0) as usize;
        let base_rival = if span == 0 {
            r.min
        } else {
            r.min + rng.gen_range(span + 1) as i64
        };
        let scaled = ((base_rival as f64) * rival_mult).round() as i64;
        if scaled > score {
            rank += 1;
        }
        drawn.push(scaled);
    }
    (rank, drawn)
}

// ───────────────────────────── public runners ─────────────────────────────

fn removes_basics(item: &ItemRule) -> bool {
    let mut found = false;
    gk_rules::walk_effects(&item.rules, &mut |effect| {
        found |= matches!(effect, Effect::Zone { op, .. } if op == "remove_basic");
    });
    found
}

/// The Legend midterm reward set is server-side. The local rules identify
/// seven conditional basic-removal items, three usable by any given plan.
/// Stratify by seed, independently of the other world draws. This is a
/// sensitivity sweep, not an estimate of the in-game offer probabilities.
fn midterm_reward<'a>(
    items: &'a BTreeMap<String, ItemRule>,
    plan: &str,
    selected: Option<&str>,
    seed: u64,
) -> Result<Option<&'a str>, ProduceError> {
    let choices = removal_rewards(items, plan);
    if let Some(name) = selected {
        let canonical = items.get(name).and_then(|i| i.alias_of.as_deref()).unwrap_or(name);
        return choices.into_iter().find(|c| *c == canonical).map(Some).ok_or_else(|| {
            ProduceError::InvalidConfig(format!("invalid midterm item {name:?} for {plan}"))
        });
    }
    Ok((!choices.is_empty()).then(|| choices[(seed % choices.len() as u64) as usize]))
}

fn removal_rewards<'a>(items: &'a BTreeMap<String, ItemRule>, plan: &str) -> Vec<&'a str> {
    items.iter().filter_map(|(name, item)| {
        if item.alias_of.is_some() || (item.plan != plan && item.plan != "フリー") {
            return None;
        }
        removes_basics(item).then_some(name.as_str())
    }).collect()
}

fn initial_state<'a>(
    env: &'a ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&'a DistillModel>,
    seed: u64,
) -> Result<SimState<'a>, ProduceError> {
    let info = env
        .master
        .idol_plan(&config.idol)
        .ok_or_else(|| ProduceError::InvalidConfig(format!("unknown idol `{}`", config.idol)))?;

    let mut support = config
        .support
        .clone()
        .unwrap_or_else(|| SupportLoadout::for_idol(info));
    let challenge = config
        .challenge
        .clone()
        .unwrap_or_else(|| ChallengeLoadout::recommended_for(info));

    let textbook_lesson_effects = challenge.apply_textbooks(&env.items, &mut support)?;
    let stat_weights = idol_stat_weights_from_info(info, &env.master)
        .unwrap_or_else(|| StatMap::uniform(1.0));
    let stat_cap = env.master.stat_cap();
    let max_stamina = (info.stamina + support.bonus_max_stamina).max(10);
    let initial_stats = [
        info.base_stats.vo + support.initial_stats.vo,
        info.base_stats.da + support.initial_stats.da,
        info.base_stats.vi + support.initial_stats.vi,
    ];
    let initial_p = env.master.scenario.settings.initial_produce_point + support.initial_p_points;

    let mut deck: Vec<String> = Vec::new();
    for &c in legend_starter_deck(&info.plan, &info.family) {
        if env.cards.contains_key(c) {
            deck.push(c.to_string());
        }
    }
    if !info.signature_card_name.is_empty() && env.cards.contains_key(&info.signature_card_name) {
        deck = add_card_to_deck(&deck, &info.signature_card_name, &env.cards, &BTreeMap::new());
    }
    if let Some(opening) = &config.opening_deck {
        if opening.is_empty() || opening.iter().any(|name| !env.cards.contains_key(name)) {
            return Err(ProduceError::InvalidConfig("empty or unknown opening deck".into()));
        }
        deck.clone_from(opening);
    }
    let mut acquisitions: Vec<CardAcquisition> = deck
        .iter()
        .map(|c| CardAcquisition {
            card: base_name(c).to_string(),
            week: 0,
            upgraded: c.ends_with('+'),
            source: "start".to_string(),
        })
        .collect();
    // Acquire opening memory cards before the opening drink so support CardGet
    // triggers and challenge card-acquisition counters match live W1 state.
    let acquire_opening = !config.legacy_mechanics;
    for mc in support.memory_cards.iter().filter(|_| !acquire_opening) {
        if env.cards.contains_key(mc) {
            deck = add_card_to_deck(&deck, mc, &env.cards, &BTreeMap::new());
            acquisitions.push(CardAcquisition {
                card: base_name(mc).to_string(),
                week: 0,
                upgraded: mc.ends_with('+'),
                source: "memory".to_string(),
            });
        }
    }
    let mut custom_rules: BTreeMap<String, CardRule> = BTreeMap::new();
    let mut custom_picks: BTreeMap<String, Vec<usize>> = BTreeMap::new();
    if let Some(customs) = env.customs.as_ref().filter(|_| config.legacy_mechanics) {
        for (name, picks) in &support.memory_customs {
            if let Some(rule) = env
                .card_rules
                .get(name)
                .and_then(|base| customs.rule_for_picks(name, base, picks))
            {
                custom_rules.insert(name.clone(), rule);
                custom_picks.insert(name.clone(), picks.clone());
            }
        }
    }

    let card_pools = CardPools::build(
        &info.plan,
        &info.family,
        &env.cards,
        &env.master,
        env.card_index.as_ref(),
        config.producer_level,
    );
    let drink_pools = DrinkPools::build(&info.plan, &env.drinks);

    let mut week_params = config.week_params.for_replay(config.legacy_mechanics);
    week_params.use_hp_opt = config.use_battle_utility;

    let signature_item_upgraded = support.signature_item_upgraded;
    let trig_counts = vec![0; support.triggers.len()];
    let support = Shared::new(support);
    let challenge = Arc::new(challenge);
    let textbook_lesson_effects = Arc::new(textbook_lesson_effects);
    let card_pools = Arc::new(card_pools);
    let drink_pools = Shared::new(drink_pools);

    let mut sim = SimState {
        battle_probe: None,
        battle_pool: None,
        #[cfg(test)]
        rebuild_pool: false,
        legacy_mechanics: config.legacy_mechanics,
        rank_by_evaluation: config.rank_by_evaluation,
        trained: BTreeMap::new(),
        env,
        info,
        support: support.clone(),
        challenge,
        textbook_lesson_effects,
        card_pools,
        drink_pools,
        model,
        stat_weights,
        stat_cap,
        rng: Rng::seed_from_u64(seed),
        deals: config.deals.max(1),
        inner_workers: config.inner_workers.max(1),
        week_params,
        use_battle_utility: config.use_battle_utility,
        projecting: false,
        base_sp_rate: config.effective_base_sp_rate(),
        activity_sp: (config.plan_activities && !config.legacy_mechanics)
            .then_some(config.effective_base_sp_rate()),
        deck_sp: (config.plan_deck && !config.legacy_mechanics)
            .then_some(config.effective_base_sp_rate()),
        activity_validation: false,
        activity_decision: None,
        exam_rollouts: config.exam_rollouts,
        lesson_rollouts: config.lesson_rollouts,
        plan_weights: config.plan_weights,
        battle_policy: config.battle_policy,
        inner_policy: InnerPolicy::Full,
        stats: initial_stats,
        stamina: max_stamina,
        max_stamina,
        min_hp_reached: max_stamina,
        p_points: initial_p,
        deck,
        drinks: Vec::new(),
        custom_rules,
        custom_picks,
        signature_item_upgraded,
        rests_used: 0,
        upgrade_count: 0,
        delete_count: 0,
        custom_count: 0,
        triggers: ChallengeTriggers::default(),
        exam_log: Vec::new(),
        rerolls_left: config.offer_rerolls,
        reward_policy: config.reward_policy,
        reroll_log: Vec::new(),
        deck_decisions: 0,
        deck_overrides: 0,
        deck_failures: 0,
        seed,
        world_rng: Rng::seed_from_u64(mix_seed(seed, 0, 1)),
        proc_rng: Rng::seed_from_u64(mix_seed(seed, 0, 4)),
        week: 0,
        trig_counts,
        item_triggers: Vec::new(),
        item_counts: Vec::new(),
        held_items: Vec::new(),
        event_weeks: Shared::new(BTreeMap::new()),
        lesson_pp_base: 0,
        decision_counter: 0,
        lesson_stat: None,
        acquisitions,
        offers: Vec::new(),
        support_events: Vec::new(),
    };
    for name in &support.support_items {
        sim.install_map_item(name);
    }
    if !config.legacy_mechanics && !acquire_opening {
        for (i, card) in support.memory_cards.iter().enumerate() {
            if let Some(index) = sim.deck.iter().enumerate().filter(|(_, c)| *c == card)
                .nth(support.memory_cards[..i].iter().filter(|c| *c == card).count()).map(|(i, _)| i)
            {
                sim.install_memory_edit(index);
            }
        }
    }
    if acquire_opening {
        for mc in &support.memory_cards {
            if !env.cards.contains_key(mc) {
                if config.opening_deck.is_some() {
                    return Err(ProduceError::InvalidConfig(format!("unknown memory card {mc}")));
                }
                continue;
            }
            sim.acquire_card_from(mc, "memory");
        }
    }
    sim.schedule_support_events();

    // Pre-W1 start choice (`ブーストエキス` vs `+80 P`).
    match config.start_choice {
        StartChoice::Whey => {
            let name = "初星ホエイプロテイン";
            if !env.drinks.contains_key(name) {
                return Err(ProduceError::InvalidConfig(format!("unknown drink {name}")));
            }
            sim.drinks.push(name.into());
            sim.fire(MapEvent::DrinkGet);
        }
        StartChoice::BoostExtract => {
            if env.drinks.contains_key("ブーストエキス") {
                sim.drinks.push("ブーストエキス".to_string());
            }
        }
        StartChoice::ProducePoints80 => {
            sim.p_points += 80;
        }
        StartChoice::Auto => {
            if env.drinks.contains_key("ブーストエキス") {
                let spec = sim.eval_stage_spec(1);
                let opts = sim.rollout_opts();
                let take = rank_drinks(
                    &spec,
                    &["ブーストエキス".to_string()],
                    DEFAULT_MAX_DRINK_SLOTS,
                    true,
                    &env.cards,
                    &env.drinks,
                    Some(&env.master),
                    opts,
                    model,
                )
                .ok()
                .and_then(|r| r.into_iter().next())
                .is_some_and(|top| top.candidate.is_some());
                if take {
                    sim.drinks.push("ブーストエキス".to_string());
                } else {
                    sim.p_points += 80;
                }
            } else {
                sim.p_points += 80;
            }
        }
    }

    Ok(sim)
}

/// Simulate one full 18-week **定期公演『初』 レジェンド** produce run deterministically from `seed`.
pub fn simulate_produce_run(
    env: &ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&DistillModel>,
    seed: u64,
) -> Result<ProduceRunResult, ProduceError> {
    simulate_produce_run_with_inner_policy(env, config, model, seed, InnerPolicy::Full)
}

/// Simulate one full 18-week **定期公演『初』 レジェンド** produce run with an explicit [`InnerPolicy`].
pub fn simulate_produce_run_with_inner_policy(
    env: &ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&DistillModel>,
    seed: u64,
    inner_policy: InnerPolicy,
) -> Result<ProduceRunResult, ProduceError> {
    let mut sim = initial_state(env, config, model, seed)?;
    sim.inner_policy = inner_policy;
    finish_campaign(sim, config)
}

/// Run multiple [`InnerPolicy`] modes inside one shared `Memo` to verify key isolation in tests.
#[doc(hidden)]
pub fn run_in_shared_memo_with_inner_policy(
    env: &ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&DistillModel>,
    seed: u64,
    policies: &[InnerPolicy],
) -> Result<(Vec<ProduceRunResult>, Vec<(usize, usize, usize)>), ProduceError> {
    let shared_memo = Arc::new(memo::Memo::default());
    let mut results = Vec::with_capacity(policies.len());
    let mut counts = Vec::with_capacity(policies.len());
    for &policy in policies {
        let res = memo::enter(Arc::clone(&shared_memo), || {
            simulate_produce_run_with_inner_policy(env, config, model, seed, policy)
        })?;
        results.push(res);
        counts.push((
            shared_memo.weeks.len(),
            shared_memo.battles.len(),
            shared_memo.rows_len(),
        ));
    }
    Ok((results, counts))
}

/// Run a single produce trajectory inside a fresh `Memo` and return `(result, memo_rows_len)`
/// so tests can deterministically verify inner rollout work reduction across [`InnerPolicy`] modes.
#[doc(hidden)]
pub fn measure_inner_policy_run_rows(
    env: &ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&DistillModel>,
    seed: u64,
    policy: InnerPolicy,
) -> Result<(ProduceRunResult, usize), ProduceError> {
    let fresh_memo = Arc::new(memo::Memo::default());
    let res = memo::enter(Arc::clone(&fresh_memo), || {
        simulate_produce_run_with_inner_policy(env, config, model, seed, policy)
    })?;
    Ok((res, fresh_memo.rows_len()))
}

fn finish_campaign(sim: SimState<'_>, config: &ProduceSimConfig) -> Result<ProduceRunResult, ProduceError> {
    let env = sim.env;
    let seed = sim.seed;
    let reward = midterm_reward(&env.items, &sim.info.plan, config.midterm_item.as_deref(), seed)?
        .filter(|_| !sim.support.support_items.iter().any(|name| env.items.get(name).is_some_and(removes_basics)));
    finish_run(
        sim,
        config.effective_base_sp_rate(),
        config.record_trace,
        reward,
        None,
    )
}

fn finish_run(
    sim: SimState<'_>,
    base_sp_rate: f64,
    record_trace: bool,
    reward: Option<&str>,
    experiment: Option<&mut early_shop::Trial>,
) -> Result<ProduceRunResult, ProduceError> {
    finish_observed(sim, base_sp_rate, record_trace, reward, experiment, None)
}

struct WeekStepOutcome {
    action: String,
    detail: String,
    midterm: Option<(i64, u8)>,
    final_exam: Option<(i64, u8)>,
    failed: bool,
}

impl<'a> SimState<'a> {
    fn step_week(
        &mut self,
        week: u32,
        base_sp_rate: f64,
        reward: Option<&str>,
        experiment: Option<&mut early_shop::Trial>,
        recorder: Option<&mut activity::Recorder<'a>>,
    ) -> Result<WeekStepOutcome, ProduceError> {
        let steps: Vec<String> = self
            .env
            .master
            .week_schedule(week)
            .map(|s| s.steps.clone())
            .unwrap_or_default();
        let mut midterm = None;
        let mut final_exam = None;
        let mut failed = false;

        let (action, detail) = if steps.iter().any(|s| s == "midterm_exam") {
            let (sc, rk, ex) = self.execute_exam("midterm");
            midterm = Some((sc, rk));
            let passed = rk <= ex.rank_threshold as u8;
            if passed {
                let bonus = midterm_rank_stat_bonus(rk);
                for st_key in ["vo", "da", "vi"] {
                    self.add_stat(st_key, bonus);
                }
                if !self.legacy_mechanics {
                    self.grant_midterm_memories();
                }
                if let Some(name) = reward {
                    self.gain_item(name);
                }
                // The exam just finished. Price the legend pick against the final.
                // Logging and the decision RNG still use the real acquisition week.
                self.legend_pick_after_midterm(week + 1);
                if self.legacy_mechanics {
                    self.grant_midterm_memories();
                }
            } else {
                failed = true;
            }
            (
                "中間試験".to_string(),
                format!(
                    "score={sc}, rank={rk} ({}), end_hp={}, midterm_item={}",
                    if passed { "PASS" } else { "FAIL" },
                    self.stamina,
                    if passed { reward.unwrap_or("none") } else { "none" }
                ),
            )
        } else if steps.iter().any(|s| s == "final_exam") {
            let (sc, rk, ex) = self.execute_exam("final");
            final_exam = Some((sc, rk));
            let passed = rk <= ex.rank_threshold as u8;
            if !passed {
                failed = true;
            }
            let bonus = final_rank_stat_bonus(rk);
            for st_key in ["vo", "da", "vi"] {
                self.add_stat(st_key, bonus);
            }
            (
                "最終試験".to_string(),
                format!(
                    "score={sc}, rank={rk} ({}), end_hp={}",
                    if passed { "PASS" } else { "FAIL" },
                    self.stamina
                ),
            )
        } else if steps.iter().any(|s| s == "school") {
            self.execute_school_week(week)
        } else if steps.iter().any(|s| s == "legend_lesson") {
            self.execute_lesson_week(week, base_sp_rate)
        } else if steps.iter().any(|s| s == "special_guidance")
            && !steps.iter().any(|s| s == "consult")
        {
            self.execute_special_guidance(week)
        } else if steps.iter().any(|s| s == "consult")
            && steps.iter().any(|s| s == "special_guidance")
        {
            self.execute_final_visit(week)?
        } else {
            if let Some(recorder) = recorder {
                recorder.capture(self);
            }
            self.execute_choice_week(week, &steps, experiment)?
        };
        Ok(WeekStepOutcome {
            action,
            detail,
            midterm,
            final_exam,
            failed,
        })
    }
}

fn finish_outcome_cached(
    mut sim: SimState<'_>,
    base_sp_rate: f64,
    reward: Option<&str>,
    memo: &Arc<memo::Memo>,
) -> Result<(i32, bool), ProduceError> {
    let total_weeks = sim.env.master.total_weeks();
    if sim.week >= total_weeks {
        let (midterm_score, midterm_rank) = sim
            .exam_log
            .iter()
            .find(|e| e.kind == "midterm")
            .map_or((0, 6), |e| (e.score, e.rank));
        let eval_score = crate::rating::eval_legend_with_cap(
            sim.stats,
            midterm_score,
            midterm_rank,
            0,
            6,
            sim.stat_cap,
        )
        .total;
        return Ok((eval_score, true));
    }
    let week = sim.week + 1;
    sim.begin_week(week);
    let key = memo::WeekKey::from_state(&sim, base_sp_rate, reward);
    let slot = memo.weeks.slot(key);
    slot.get_or_init(|| {
        let step = sim.step_week(week, base_sp_rate, reward, None, None)?;
        if step.failed || week >= total_weeks {
            let (midterm_score, midterm_rank) = step.midterm.unwrap_or_else(|| {
                sim.exam_log
                    .iter()
                    .find(|e| e.kind == "midterm")
                    .map_or((0, 6), |e| (e.score, e.rank))
            });
            let (final_score, final_rank) = step.final_exam.unwrap_or((0, 6));
            let eval_score = crate::rating::eval_legend_with_cap(
                sim.stats,
                midterm_score,
                midterm_rank,
                final_score,
                final_rank,
                sim.stat_cap,
            )
            .total;
            Ok((eval_score, !step.failed))
        } else {
            finish_outcome_cached(sim, base_sp_rate, reward, memo)
        }
    })
    .clone()
}

/// Fast outcome-only campaign runner that reuses week-boundary tails through `memo.weeks`.
fn finish_outcome(
    sim: SimState<'_>,
    base_sp_rate: f64,
    reward: Option<&str>,
) -> Result<(i32, bool), ProduceError> {
    if let Some(memo) = memo::active().filter(|_| sim.battle_probe.is_none()) {
        return finish_outcome_cached(sim, base_sp_rate, reward, &memo);
    }
    finish_run(sim, base_sp_rate, false, reward, None)
        .map(|result| (result.eval_score, result.failed_week.is_none()))
}

// Only the offline comparator records a pre-decision state. Continuations
// enter finish_run without a recorder, so they cannot spawn more forecasts.
fn finish_observed<'a>(
    mut sim: SimState<'a>,
    base_sp_rate: f64,
    record_trace: bool,
    reward: Option<&str>,
    mut experiment: Option<&mut early_shop::Trial>,
    mut recorder: Option<&mut activity::Recorder<'a>>,
) -> Result<ProduceRunResult, ProduceError> {
    let env = sim.env;
    let seed = sim.seed;
    // On resumed post-midterm branches the stat award is already reflected.
    let (mut midterm_score, mut midterm_rank) = sim.exam_log.iter()
        .find(|e| e.kind == "midterm").map_or((0, 6), |e| (e.score, e.rank));
    let mut final_score = 0i64;
    let mut final_rank = 6u8;
    let mut failed_week: Option<u32> = None;
    let mut trace: Vec<WeekTrace> = Vec::new();

    let total_weeks = env.master.total_weeks();
    for week in sim.week + 1..=total_weeks {
        sim.begin_week(week);
        let step = sim.step_week(
            week,
            base_sp_rate,
            reward,
            experiment.as_deref_mut(),
            recorder.as_deref_mut(),
        )?;
        if let Some((sc, rk)) = step.midterm {
            midterm_score = sc;
            midterm_rank = rk;
        }
        if let Some((sc, rk)) = step.final_exam {
            final_score = sc;
            final_rank = rk;
        }
        if step.failed {
            failed_week = Some(week);
        }

        if record_trace {
            trace.push(WeekTrace {
                activity: sim.activity_decision.take(),
                week,
                action: step.action,
                detail: step.detail,
                stats: sim.stats,
                stamina: sim.stamina,
                max_stamina: sim.max_stamina,
                p_points: sim.p_points,
                deck_size: sim.deck.len(),
                drinks: sim.drinks.clone(),
            });
        }

        if failed_week.is_some() {
            break;
        }
    }

    let eval_breakdown = crate::rating::eval_legend_with_cap(
        sim.stats,
        midterm_score,
        midterm_rank,
        final_score,
        final_rank,
        sim.stat_cap,
    );
    let eval_score = eval_breakdown.total;
    let grade = grade_for_eval(eval_score).to_string();
    let trigger_fires: Vec<(String, String, u32)> = sim
        .support
        .triggers
        .iter()
        .zip(&sim.trig_counts)
        .filter(|(_, n)| **n > 0)
        .map(|(t, n)| (t.source.clone(), t.text.clone(), *n))
        .collect();

    Ok(ProduceRunResult {
        seed,
        idol: sim.info.full_name.clone(),
        eval_score,
        grade,
        eval_breakdown,
        stats: sim.stats,
        midterm_score,
        midterm_rank,
        final_score,
        final_rank,
        rests_used: sim.rests_used,
        min_hp_reached: sim.min_hp_reached,
        failed_week,
        deck_size: sim.deck.len(),
        custom_count: sim.custom_count,
        upgrade_count: sim.upgrade_count,
        delete_count: sim.delete_count,
        final_p_points: sim.p_points,
        final_deck: sim.deck,
        final_drinks: sim.drinks,
        trace,
        exams: sim.exam_log,
        acquisitions: sim.acquisitions,
        offers: sim.offers,
        offer_rerolls: sim.reroll_log,
        deck_decisions: sim.deck_decisions,
        deck_overrides: sim.deck_overrides,
        deck_failures: sim.deck_failures,
        support_events: sim.support_events,
        trigger_fires,
    })
}

/// Run `runs` deterministic simulated produce trajectories (`seed0 + i`) in parallel via
/// `std::thread::scope`, returning individual [`ProduceRunResult`]s and an aggregated [`BatchSummary`].
pub fn run_batch(
    env: &ProduceSimEnv,
    config: &ProduceSimConfig,
    model: Option<&DistillModel>,
    runs: usize,
    seed0: u64,
    workers: usize,
) -> Result<(Vec<ProduceRunResult>, BatchSummary), ProduceError> {
    let t0 = Instant::now();
    let n = runs.max(1);
    let avail = std::thread::available_parallelism()
        .map(|p| p.get())
        .unwrap_or(1);
    let eff_workers = gk_exam::clamp_workers(if workers == 0 { avail } else { workers }).min(n);

    let mut run_cfg = config.clone();
    // Avoid oversubscribing threads if caller runs many outer workers.
    if eff_workers > 1 {
        run_cfg.inner_workers = 1;
    }

    let results: Vec<ProduceRunResult> = if eff_workers == 1 {
        let mut out = Vec::with_capacity(n);
        for i in 0..n {
            let mut cfg_i = run_cfg.clone();
            cfg_i.record_trace = config.record_trace;
            out.push(simulate_produce_run(env, &cfg_i, model, seed0 + i as u64)?);
        }
        out
    } else {
        let chunk = n.div_ceil(eff_workers);
        let indices: Vec<usize> = (0..n).collect();
        let mut collected: Vec<Result<Vec<ProduceRunResult>, ProduceError>> = std::thread::scope(|scope| {
            let mut handles = Vec::with_capacity(eff_workers);
            for ch in indices.chunks(chunk) {
                let cfg_ref = &run_cfg;
                handles.push(scope.spawn(move || {
                    let mut local = Vec::with_capacity(ch.len());
                    for &i in ch {
                        let mut cfg_i = cfg_ref.clone();
                        cfg_i.record_trace = config.record_trace;
                        local.push(simulate_produce_run(env, &cfg_i, model, seed0 + i as u64)?);
                    }
                    Ok(local)
                }));
            }
            handles.into_iter().map(|h| h.join().unwrap()).collect()
        });
        let mut out = Vec::with_capacity(n);
        for res in collected.drain(..) {
            out.extend(res?);
        }
        out
    };

    let summary = summarize_batch(&results, t0.elapsed().as_secs_f64());
    Ok((results, summary))
}

/// Summarize a slice of [`ProduceRunResult`]s into a [`BatchSummary`].
pub fn summarize_batch(results: &[ProduceRunResult], elapsed_secs: f64) -> BatchSummary {
    let count = results.len();
    if count == 0 {
        return BatchSummary {
            count: 0,
            midterm_pass_count: 0,
            final_pass_count: 0,
            midterm_pass_rate: 0.0,
            final_pass_rate: 0.0,
            grade_counts: BTreeMap::new(),
            rate_s_or_above: 0.0,
            rate_ss_or_above: 0.0,
            rate_ss_plus_or_above: 0.0,
            rate_sss_or_above: 0.0,
            rate_sss_plus_or_above: 0.0,
            rate_ssss: 0.0,
            mean_eval: 0.0,
            p10_eval: 0.0,
            p50_eval: 0.0,
            p90_eval: 0.0,
            mean_stats: [0.0; 3],
            mean_midterm_score: 0.0,
            mean_final_score: 0.0,
            mean_rests_used: 0.0,
            mean_deck_size: 0.0,
            mean_custom_count: 0.0,
            elapsed_secs,
        };
    }

    let nf = count as f64;
    let mut mid_pass = 0usize;
    let mut fin_pass = 0usize;
    let mut grade_counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut evals: Vec<f64> = Vec::with_capacity(count);
    let mut sum_stats = [0.0f64; 3];
    let mut sum_mid = 0.0f64;
    let mut sum_fin = 0.0f64;
    let mut sum_rests = 0.0f64;
    let mut sum_deck = 0.0f64;
    let mut sum_custom = 0.0f64;

    let mut c_s = 0usize;
    let mut c_ss = 0usize;
    let mut c_ssp = 0usize;
    let mut c_sss = 0usize;
    let mut c_sssp = 0usize;
    let mut c_ssss = 0usize;

    for r in results {
        if r.midterm_rank >= 1 && r.midterm_rank <= 3 {
            mid_pass += 1;
        }
        if r.failed_week.is_none() && r.final_rank >= 1 && r.final_rank <= 3 {
            fin_pass += 1;
        }
        *grade_counts.entry(r.grade.clone()).or_insert(0) += 1;
        evals.push(r.eval_score as f64);
        for i in 0..3 {
            sum_stats[i] += r.stats[i] as f64;
        }
        sum_mid += r.midterm_score as f64;
        sum_fin += r.final_score as f64;
        sum_rests += r.rests_used as f64;
        sum_deck += r.deck_size as f64;
        sum_custom += r.custom_count as f64;

        if r.eval_score >= 13_000 {
            c_s += 1;
        }
        if r.eval_score >= 16_000 {
            c_ss += 1;
        }
        if r.eval_score >= 18_000 {
            c_ssp += 1;
        }
        if r.eval_score >= 20_000 {
            c_sss += 1;
        }
        if r.eval_score >= 23_000 {
            c_sssp += 1;
        }
        if r.eval_score >= 26_000 {
            c_ssss += 1;
        }
    }

    evals.sort_by(|a, b| a.total_cmp(b));
    let mean_eval = evals.iter().sum::<f64>() / nf;
    BatchSummary {
        count,
        midterm_pass_count: mid_pass,
        final_pass_count: fin_pass,
        midterm_pass_rate: mid_pass as f64 / nf,
        final_pass_rate: fin_pass as f64 / nf,
        grade_counts,
        rate_s_or_above: c_s as f64 / nf,
        rate_ss_or_above: c_ss as f64 / nf,
        rate_ss_plus_or_above: c_ssp as f64 / nf,
        rate_sss_or_above: c_sss as f64 / nf,
        rate_sss_plus_or_above: c_sssp as f64 / nf,
        rate_ssss: c_ssss as f64 / nf,
        mean_eval,
        p10_eval: quantile_sorted(&evals, 0.1),
        p50_eval: quantile_sorted(&evals, 0.5),
        p90_eval: quantile_sorted(&evals, 0.9),
        mean_stats: [sum_stats[0] / nf, sum_stats[1] / nf, sum_stats[2] / nf],
        mean_midterm_score: sum_mid / nf,
        mean_final_score: sum_fin / nf,
        mean_rests_used: sum_rests / nf,
        mean_deck_size: sum_deck / nf,
        mean_custom_count: sum_custom / nf,
        elapsed_secs,
    }
}

#[cfg(test)]
mod item_tests;

#[cfg(test)]
pub(crate) mod offer_tests {
    use super::*;
    use std::path::PathBuf;

    pub(crate) fn load_env() -> Option<ProduceSimEnv> {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        let mut cands = Vec::new();
        if let Ok(d) = std::env::var("GK_DATA") {
            cands.push(PathBuf::from(d).join("master"));
        }
        cands.push(root.join("data/master"));
        let m = cands
            .into_iter()
            .find(|p| p.join("produce_hajime_legend.json").is_file() && p.join("cards.json").is_file())?;
        Some(ProduceSimEnv::load(&m, root.join("server/gk/exam/rules")).expect("load env"))
    }

    #[test]
    fn deck_planning_is_opt_in_and_never_recursive() {
        let default = ProduceSimConfig::default();
        let json = serde_json::to_value(&default).unwrap();
        assert!(json.get("plan_deck").is_none());
        assert!(!serde_json::from_value::<ProduceSimConfig>(json).unwrap().plan_deck);
        let Some(env) = load_env() else { return };
        let mut cfg = crate::formation::second(&env).unwrap();
        cfg.plan_deck = true;
        cfg.plan_activities = true;
        let s = initial_state(&env, &cfg, None, 7).unwrap();
        assert_eq!(s.deck_sp, Some(cfg.base_sp_rate));
        let future = early_shop::future(&s, 42);
        assert!(future.deck_sp.is_none() && future.activity_sp.is_none());
        cfg.legacy_mechanics = true;
        assert!(initial_state(&env, &cfg, None, 7).unwrap().deck_sp.is_none());
    }

    #[test]
    fn base_sp_rate_calibration_and_legacy_mechanics() {
        // Default config uses Wave 21C calibrated base_sp_rate = 0.10.
        let def = ProduceSimConfig::default();
        assert!((def.base_sp_rate - DEFAULT_BASE_SP_RATE).abs() < 1e-12);
        assert!((def.effective_base_sp_rate() - 0.10).abs() < 1e-12);

        // legacy_mechanics restores 0.25 when base_sp_rate is at the default,
        // while preserving explicit caller overrides.
        let leg = ProduceSimConfig {
            legacy_mechanics: true,
            ..Default::default()
        };
        assert!((leg.effective_base_sp_rate() - LEGACY_BASE_SP_RATE).abs() < 1e-12);
        let leg_custom = ProduceSimConfig {
            legacy_mechanics: true,
            base_sp_rate: 0.15,
            ..Default::default()
        };
        assert!((leg_custom.effective_base_sp_rate() - 0.15).abs() < 1e-12);

        let Some(env) = load_env() else { return };

        // Live 白線 support SP bonuses: Vo +0%, Da +21%, Vi +42%.
        let mut sup = SupportLoadout::default();
        sup.sp_rate_by_stat = Some(StatMap::new(0.0, 21.0, 42.0));

        let cfg = ProduceSimConfig {
            idol: "葛城リーリヤ【白線】".to_string(),
            support: Some(sup.clone()),
            ..Default::default()
        };
        let s = initial_state(&env, &cfg, None, 42).unwrap();
        let sp = s.sp_rate_map();
        assert!((sp.vo - 0.10).abs() < 1e-9, "vo sp_rate {}", sp.vo);
        assert!((sp.da - 0.31).abs() < 1e-9, "da sp_rate {}", sp.da);
        assert!((sp.vi - 0.52).abs() < 1e-9, "vi sp_rate {}", sp.vi);
        // week_status must propagate the exact same per-stat SP rate map (no hardcoded 0.25).
        let ws = s.week_status(1);
        let ws_sp = ws.sp_rate.expect("week_status.sp_rate");
        assert!((ws_sp.vo - 0.10).abs() < 1e-9);
        assert!((ws_sp.da - 0.31).abs() < 1e-9);
        assert!((ws_sp.vi - 0.52).abs() < 1e-9);

        // legacy_mechanics = true restores 0.25 -> Vo 25%, Da 46%, Vi 67%.
        let leg_cfg = ProduceSimConfig {
            idol: "葛城リーリヤ【白線】".to_string(),
            support: Some(sup),
            legacy_mechanics: true,
            ..Default::default()
        };
        let s_leg = initial_state(&env, &leg_cfg, None, 42).unwrap();
        let sp_leg = s_leg.sp_rate_map();
        assert!((sp_leg.vo - 0.25).abs() < 1e-9, "legacy vo {}", sp_leg.vo);
        assert!((sp_leg.da - 0.46).abs() < 1e-9, "legacy da {}", sp_leg.da);
        assert!((sp_leg.vi - 0.67).abs() < 1e-9, "legacy vi {}", sp_leg.vi);
        let ws_leg = s_leg.week_status(1).sp_rate.expect("legacy week_status.sp_rate");
        assert!((ws_leg.vo - 0.25).abs() < 1e-9);
        assert!((ws_leg.da - 0.46).abs() < 1e-9);
        assert!((ws_leg.vi - 0.67).abs() < 1e-9);
    }

    #[test]
    fn deck_finalists_are_paired_and_keep_screen_order_on_ties() {
        use crate::pick::{paired_finalist, PickEval};
        let ranked = [Some("A"), None, Some("B")].map(|name| PickEval {
            candidate: name.map(String::from),
            mean_score: 0.,
            delta_vs_base: 0.,
            win_rate_vs_base: 0.,
            se: 0.,
            produce_forecast: None,
        });
        let scores = [[12000, 14000], [15000, 14000]];
        let winner = paired_finalist(&ranked, 2, 2, |i, choices| {
            assert_eq!(choices, &[Some("A"), None]);
            Ok(scores[i].to_vec())
        });
        assert_eq!(winner.unwrap(), 1);
        let tie = paired_finalist(&ranked, 3, 2, |_, _| Ok(vec![1, 1, 1]));
        assert_eq!(tie.unwrap(), 0);
        assert!(paired_finalist(&ranked, 3, 2, |_, _| Ok(vec![1, 2])).is_err());
    }

    #[test]
    fn deck_trial_keeps_actual_offer_and_ignores_hidden_schedule() {
        let Some(env) = load_env() else { return };
        let mut cfg = crate::formation::second(&env).unwrap();
        cfg.plan_deck = true;
        cfg.deals = 2;
        cfg.offer_rerolls = 0;
        let mut s = initial_state(&env, &cfg, None, 7).unwrap();
        s.week = 16;
        let page = s.offer_cards(OfferSource::Plan);
        let ranked = rank_cards(
            &s.eval_stage_spec(s.week), &page, false, &env.cards, &env.drinks,
            Some(&env.master), s.rollout_opts(), None,
        ).unwrap();
        assert!(s.deck_finalist(&ranked, Some(OfferSource::Family("x")), 2).is_none());
        let best = s.deck_finalist(&ranked, Some(OfferSource::Plan), 2).unwrap().unwrap();
        let mut other = s.clone();
        other.seed = 777;
        other.event_weeks.clear();
        other.world_rng = Rng::seed_from_u64(999);
        assert_eq!(other.deck_finalist(&ranked, Some(OfferSource::Plan), 2).unwrap().unwrap(), best);
        let before = s.deck.len();
        s.pick_card_from_3(s.week, &page, false, Some(OfferSource::Plan));
        assert_eq!(s.deck.len(), before + 1);
        assert!(page.contains(s.deck.last().unwrap()));
        assert_eq!((s.deck_decisions, s.deck_failures), (1, 0));
        assert!(s.deck_overrides <= 1);
    }

    #[test]
    fn offer_model_plan_pool_rarity_upgrade_and_families() {
        let Some(env) = load_env() else {
            eprintln!("skipping: no masterdata extract");
            return;
        };
        let pools = CardPools::build("センス", "parameter_buff", &env.cards, &env.master, env.card_index.as_ref(), 999);
        let pool = env.offer_pool.as_ref().unwrap();
        let mut rng = Rng::seed_from_u64(1);
        let n = 6000;
        let (mut by_r, mut up, mut total) = ([0usize; 3], 0usize, 0usize);
        let mut seen: HashSet<String> = HashSet::new();
        for _ in 0..n {
            let offer = pools.sample_3(&mut rng, OfferSource::Plan, &[], &env.cards);
            assert_eq!(offer.len(), 3);
            let bases: HashSet<&str> = offer.iter().map(|o| base_name(o)).collect();
            assert_eq!(bases.len(), 3, "an offer repeats a card: {offer:?}");
            for o in &offer {
                let b = base_name(o);
                assert!(pool.contains(b), "{b} is not an offer-pool card");
                let c = &env.cards[b];
                assert!(c.plan == "センス" || c.plan == "フリー", "{b} has plan {}", c.plan);
                by_r[rarity_slot(&c.rarity).unwrap()] += 1;
                up += o.ends_with('+') as usize;
                total += 1;
                seen.insert(b.to_string());
            }
        }
        // Distinct-per-offer sampling flattens the mix slightly toward the rarer slots.
        for (i, w) in OFFER_RARITY_WEIGHTS.iter().enumerate() {
            let share = by_r[i] as f64 / total as f64;
            assert!((share - w).abs() < 0.03, "rarity {i}: {share:.3} vs {w}");
        }
        let up_share = up as f64 / total as f64;
        assert!((up_share - OFFER_UPGRADED_P).abs() < 0.02, "upgraded {up_share:.3}");
        // Lesson rewards are not restricted to the おすすめ family: 集中-only cards show up.
        assert!(seen.contains("成功への道筋") && seen.contains("意地"));
        assert!(!seen.iter().any(|n| env.cards[n].rarity.eq_ignore_ascii_case("legend")));

        // 授業 / おでかけ 好調 pool: cards that give or mention 好調.
        let pb = &pools.by_family["parameter_buff"];
        let pb_all: HashSet<&String> = pb.iter().flatten().collect();
        for name in ["トークタイム", "国民的アイドル", "立ち位置チェック", "魅惑のパフォーマンス", "スポットライト"] {
            assert!(pb_all.contains(&name.to_string()), "{name} missing from the 好調 pool");
        }
        assert!(!pb_all.contains(&"意地".to_string()));
        for _ in 0..500 {
            for o in pools.sample_3(&mut rng, OfferSource::Family("好調"), &[], &env.cards) {
                assert!(pb_all.contains(&base_name(&o).to_string()), "{o} not 好調");
            }
        }
    }

    #[test]
    fn source_specific_offer_upgrade_rates_and_midterm_legend() {
        let Some(env) = load_env() else {
            eprintln!("skipping: no masterdata extract");
            return;
        };
        let pools = CardPools::build(
            "ロジック",
            "review",
            &env.cards,
            &env.master,
            env.card_index.as_ref(),
            999,
        );
        let n = 4000;
        let sample_rate = |source: OfferSource<'_>, origin: OfferOrigin, legacy: bool, seed: u64| {
            let mut rng = Rng::seed_from_u64(seed);
            let p = origin.upgraded_p(legacy);
            let (mut up, mut total) = (0usize, 0usize);
            for _ in 0..n {
                for card in pools.sample_3_with_upgrade_p(&mut rng, source, &[], &env.cards, p) {
                    up += usize::from(card.ends_with('+'));
                    total += 1;
                }
            }
            up as f64 / total as f64
        };

        let lesson_rate = sample_rate(OfferSource::Plan, OfferOrigin::LessonOrConsult, false, 11);
        let school_rate = sample_rate(OfferSource::Family("好印象"), OfferOrigin::School, false, 22);
        let activity_rate = sample_rate(OfferSource::Plan, OfferOrigin::Activity, false, 33);
        let legacy_school_rate =
            sample_rate(OfferSource::Family("好印象"), OfferOrigin::School, true, 44);
        let legacy_activity_rate =
            sample_rate(OfferSource::Plan, OfferOrigin::Activity, true, 55);

        assert!(
            (lesson_rate - OFFER_UPGRADED_P).abs() < 0.025,
            "Lesson/Consult + rate {lesson_rate:.3} vs {OFFER_UPGRADED_P}"
        );
        assert!(
            (school_rate - OFFER_UPGRADED_P_SCHOOL).abs() < 0.025,
            "School + rate {school_rate:.3} vs {OFFER_UPGRADED_P_SCHOOL}"
        );
        assert!(
            (activity_rate - OFFER_UPGRADED_P_ACTIVITY).abs() < 0.025,
            "Activity/Allowance + rate {activity_rate:.3} vs {OFFER_UPGRADED_P_ACTIVITY}"
        );
        assert!(
            (legacy_school_rate - OFFER_UPGRADED_P).abs() < 0.025,
            "legacy School + rate {legacy_school_rate:.3} vs {OFFER_UPGRADED_P}"
        );
        assert!(
            (legacy_activity_rate - OFFER_UPGRADED_P).abs() < 0.025,
            "legacy Activity + rate {legacy_activity_rate:.3} vs {OFFER_UPGRADED_P}"
        );

        // Midterm Legend offers must never come pre-upgraded (0%).
        let legend_offers = pools.legend_offer(&[], &env.cards, 1);
        assert!(!legend_offers.is_empty(), "expected non-empty legend pool");
        assert!(
            legend_offers.iter().all(|c| !c.ends_with('+')),
            "midterm legend offers must be un-upgraded: {legend_offers:?}"
        );
    }

    #[test]
    fn signature_item_upgrades_before_midterm_and_respects_resumed_state() {
        let Some(env) = load_env() else {
            eprintln!("skipping: no masterdata extract");
            return;
        };
        let cfg = ProduceSimConfig {
            idol: "葛城リーリヤ【白線】".into(),
            deals: 2,
            ..Default::default()
        };
        let mut s = initial_state(&env, &cfg, None, 101).unwrap();
        assert_eq!(s.info.signature_item_name, "夢へのライフログ");
        assert_eq!(s.info.signature_item_upgraded_name, "夢へのライフログ+");
        assert!(!s.signature_item_upgraded, "must start un-upgraded at W0");

        let base_item_effects = env.items[&s.info.signature_item_name]
            .rules
            .iter()
            .filter(|e| !matches!(e, Effect::Unknown { .. }))
            .cloned()
            .collect::<Vec<_>>();
        let upgraded_item_effects = env.items[&s.info.signature_item_upgraded_name]
            .rules
            .iter()
            .filter(|e| !matches!(e, Effect::Unknown { .. }))
            .cloned()
            .collect::<Vec<_>>();
        assert_ne!(base_item_effects, upgraded_item_effects);

        // W1..W7 stay on base signature P-item.
        for w in 1..SIGNATURE_ITEM_UPGRADE_WEEK {
            s.begin_week(w);
            assert!(
                !s.signature_item_upgraded,
                "signature item should still be base at W{w}"
            );
            assert_eq!(s.battle_item_effects(false)[0], base_item_effects);
        }

        // At W8 (and through W10 Midterm & W18 Final), signature item is upgraded to `+`.
        s.begin_week(SIGNATURE_ITEM_UPGRADE_WEEK);
        assert!(s.signature_item_upgraded, "signature item must upgrade at W{SIGNATURE_ITEM_UPGRADE_WEEK}");
        s.begin_week(env.master.midterm_week());
        assert!(s.signature_item_upgraded);
        assert_eq!(s.battle_item_effects(true)[0], upgraded_item_effects);
        s.begin_week(env.master.final_week());
        assert!(s.signature_item_upgraded);
        assert_eq!(s.battle_item_effects(true)[0], upgraded_item_effects);

        // Legacy mode does not auto-upgrade the signature P-item.
        let legacy_cfg = ProduceSimConfig {
            legacy_mechanics: true,
            ..cfg.clone()
        };
        let mut legacy = initial_state(&env, &legacy_cfg, None, 101).unwrap();
        for w in 1..=env.master.final_week() {
            legacy.begin_week(w);
            assert!(!legacy.signature_item_upgraded);
        }

        // Mid-run snapshot resumed at W9 without `+` upgrades upon entering W10 Midterm.
        let mut resumed_w9 = initial_state(&env, &cfg, None, 101).unwrap();
        resumed_w9.week = 9;
        resumed_w9.signature_item_upgraded = false;
        resumed_w9.begin_week(env.master.midterm_week());
        assert!(resumed_w9.signature_item_upgraded);

        // Mid-run snapshot resumed post-midterm (W11+) preserves its observed state.
        let mut resumed_w11 = initial_state(&env, &cfg, None, 101).unwrap();
        resumed_w11.week = 11;
        resumed_w11.signature_item_upgraded = false;
        for w in 12..=env.master.final_week() {
            resumed_w11.begin_week(w);
            assert!(!resumed_w11.signature_item_upgraded);
        }
    }

    #[test]
    fn full_event_and_trigger_drinks_replace_once() {
        let Some(env) = load_env() else { return };
        let config = ProduceSimConfig {
            idol: "葛城リーリヤ【Agitato】".into(),
            deals: 8,
            ..Default::default()
        };
        let mut s = initial_state(&env, &config, None, 1700).unwrap();
        s.begin_week(5);
        s.stats = [533, 260, 589];
        s.deck = ["ステップの基本","思考の基本","視線の基本","エキサイト","トークタイム","無自覚チャーム"]
            .map(String::from).to_vec();
        s.drinks = vec!["初星水".into(); 3];
        s.support.triggers = vec![serde_json::from_value(serde_json::json!({
            "source":"test", "text":"", "on":"drink_get", "p_points":1
        })).unwrap()];
        s.trig_counts = vec![0];
        let mut trigger = s.clone();
        s.support.events = vec![serde_json::from_value(serde_json::json!({
            "source":"test", "text":"", "number":1,
            "effects":[{"do":"drink", "name":"ブーストエキス"}]
        })).unwrap()];
        s.apply_support_event(0);
        assert_eq!(s.drinks, ["ブーストエキス", "初星水", "初星水"]);
        assert_eq!(s.trig_counts, [1]);
        trigger.drink_pools.by_rarity = std::array::from_fn(|_| vec!["ブーストエキス".into()]);
        trigger.apply_trigger(&serde_json::from_value(serde_json::json!({
            "source":"test", "text":"", "on":"school_end", "drink_sr_plus":true
        })).unwrap());
        assert_eq!(trigger.drinks, s.drinks);
        assert_eq!(trigger.trig_counts, [1]);
    }

    #[test]
    fn capped_gains_do_not_leak_to_other_stats() {
        let Some(env) = load_env() else { return };
        let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 2401).unwrap();
        state.stat_cap = 500;
        state.stats = [499, 100, 200];
        state.add_stat("vo", 25);
        state.add_stat("vo", 25);
        assert_eq!(state.stats, [500, 100, 200]);
        let rating = crate::rating::eval_legend_with_cap([600, 100, 200], 0, 0, 0, 0, state.stat_cap);
        assert_eq!(rating.capped_stats, state.stats);
        assert_eq!(rating.stats_eval, 1680);
    }

    #[test]
    fn album_uses_only_eligible_present_events_and_never_enters_battle() {
        let Some(env) = load_env() else { return };
        let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 2401).unwrap();
        state.support.triggers.clear();
        state.stats = [399, 999, 999];
        state.stamina = state.max_stamina - 4;
        let before = state.battle_item_effects(true);
        state.gain_item("仲良しアルバム");
        state.gain_item("仲良しアルバム");
        assert_eq!(state.battle_item_effects(true), before);
        state.fire(MapEvent::Present);
        assert_eq!(state.stats[0], 399);
        state.stats[0] = 400;
        state.fire(MapEvent::ActivityEnd);
        assert_eq!(state.item_counts, [0]);
        assert_eq!(state.stamina, state.max_stamina - 4);
        state.fire(MapEvent::Present);
        assert_eq!(state.stats, [420, 999, 999]);
        assert_eq!(state.stamina, state.max_stamina - 1);
        assert_eq!(state.item_counts, [1]);
        state.fire(MapEvent::Present);
        assert_eq!(state.stamina, state.max_stamina);
        state.fire(MapEvent::Present);
        assert_eq!(state.stats, [440, 999, 999]);
        assert_eq!(state.item_counts, [2]);
    }

    #[test]
    fn final_visit_commits_only_one_entry_and_no_phantom_spending() {
        let Some(env) = load_env() else { return };
        let options = &env.master.week_schedule(17).unwrap().steps;
        assert_eq!(options, &["consult", "special_guidance"]);
        let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 2401).unwrap();
        state.begin_week(17);
        state.p_points = 0;
        state.support.triggers = vec![
            parse_map_item_text("shop", "相談選択時、ビジュアル上昇+10").unwrap(),
            parse_map_item_text("training", "特別指導開始時、ダンス上昇+10").unwrap(),
        ];
        state.trig_counts = vec![0, 0];
        let before = state.stats;
        let (action, receipt) = state.execute_final_visit(17).unwrap();
        assert_eq!(state.p_points, 0);
        assert!(receipt.contains("P=0→0"), "{receipt}");
        assert!(state.custom_picks.is_empty());
        assert_eq!(state.trig_counts.iter().sum::<u32>(), 1);
        if action == "相談" {
            assert_eq!(state.stats, [before[0], before[1], before[2] + 10]);
            assert_eq!(state.trig_counts, [1, 0]);
        } else {
            assert_eq!(action, "特別指導");
            assert_eq!(state.stats, [before[0], before[1] + 10, before[2]]);
            assert_eq!(state.trig_counts, [0, 1]);
            assert!(state.offers.is_empty());
        }
    }

    #[test]
    fn final_visit_no_customizations_on_unupgraded_cards() {
        let Some(env) = load_env() else { return };
        let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 2402).unwrap();
        state.begin_week(17);
        state.deck = vec!["楽観的".into(), "最高傑作".into(), "静かな意志".into()];
        state.p_points = 445;
        let (_, receipt) = state.execute_special_guidance(17);
        assert_eq!(state.p_points, 445);
        assert_eq!(state.custom_count, 0);
        assert_eq!(receipt, "none (P=445)");
        assert!(!env.customs.as_ref().unwrap().get("静かな意志+").unwrap().options.is_empty());
    }

    #[test]
    fn pre_midterm_eval_stage_spec_for_final_uses_master_final_turns_and_max_hp() {
        let Some(env) = load_env() else { return };
        let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 2403).unwrap();
        state.begin_week(5);
        state.stamina = 10;
        state.max_stamina = 36;
        let mid_spec = state.eval_stage_spec(5);
        let fin_spec = state.eval_stage_spec_for(5, "final");
        let expected_mid_turns = env
            .master
            .exam_spec("midterm", Some(&state.info.id), None, None)
            .unwrap()
            .turns as usize;
        let expected_fin_turns = env
            .master
            .exam_spec("final", Some(&state.info.id), None, None)
            .unwrap()
            .turns as usize;
        assert_eq!(mid_spec.exam_kind.as_deref(), Some("midterm"));
        assert_eq!(mid_spec.turn_count, Some(expected_mid_turns));
        assert_eq!(fin_spec.exam_kind.as_deref(), Some("final"));
        assert_eq!(fin_spec.turn_count, Some(expected_fin_turns));
        assert_eq!(fin_spec.stamina, state.max_stamina);
        assert!(fin_spec.forecast.is_none());
    }

    #[test]
    fn pre_midterm_consult_protects_basics_and_rares_below_expected_remove_basic_threshold() {
        let Some(env) = load_env() else { return };
        let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 2404).unwrap();
        state.begin_week(5);
        state.p_points = 300;
        let start_deck = state.deck.clone();
        // Empty shop stock & high upgrade cost via shelf so only paid delete is affordable.
        let shelf = shop_replay::Shelf {
            cards: BTreeMap::new(),
            drinks: BTreeMap::new(),
            delete: 100,
            upgrade: 9999,
            mode: shop_replay::Pricing::ExchangeAndAcquisition,
        };
        let (_, receipt) = state.shop_stock(5, Some(&shelf), vec![], vec![]).unwrap();
        assert_eq!(state.delete_count, 0, "unexpected pre-midterm delete: {receipt}");
        assert_eq!(state.deck, start_deck);
        assert_eq!(state.p_points, 300);
    }

    #[test]
    fn w17_final_visit_mc_hidden_shelf_preserves_rng_streams_and_spends_p() {
        let Some(env) = load_env() else { return };
        let config = ProduceSimConfig { deals: 4, ..Default::default() };
        let mut base = initial_state(&env, &config, None, 2701).unwrap();
        base.begin_week(17);
        base.stats = [1200, 1200, 1600];
        base.stamina = 30;
        base.max_stamina = 40;
        base.p_points = 450;
        base.drinks.clear();

        let mut shop_direct = base.clone();
        let _ = shop_direct.execute_consult(17);
        let mut train_direct = base.clone();
        let _ = train_direct.execute_special_guidance(17);
        let mut exit_direct = base.clone();
        exit_direct.fire(MapEvent::CustomizeStart);

        let mut chosen = base.clone();
        let (action, receipt) = chosen.execute_final_visit(17).unwrap();
        let expected = if action == "相談" {
            &shop_direct
        } else if receipt.contains("exit without") {
            &exit_direct
        } else {
            &train_direct
        };
        // Monte-Carlo hidden-shelf preview must never mutate real RNG streams or decision_counter.
        assert_eq!(chosen.world_rng, expected.world_rng);
        assert_eq!(chosen.proc_rng, expected.proc_rng);
        assert_eq!(chosen.decision_counter, expected.decision_counter);
        assert_eq!(chosen.p_points, expected.p_points);
        assert_eq!(chosen.deck, expected.deck);
        assert_eq!(chosen.drinks, expected.drinks);
        // Zero-salvage W17 shop should spend P on drinks/cards/services rather than stranding everything.
        assert!(shop_direct.p_points < 450, "W17 shop should spend P when bag is empty");
    }

    #[test]
    fn w17_shop_stock_allows_up_to_six_actions() {
        let Some(env) = load_env() else { return };
        let config = ProduceSimConfig { deals: 4, ..Default::default() };
        let mut state = initial_state(&env, &config, None, 2702).unwrap();
        state.begin_week(17);
        state.stats = [1100, 1100, 1500];
        state.p_points = 1000;
        state.drinks.clear();
        let (_, receipt) = state.shop_stock(
            17,
            None,
            vec!["国民的アイドル".into(), "至高のエンタメ".into(), "シュプレヒコール".into()],
            vec!["センブリソーダ".into(), "初星スペシャル青汁".into(), "特製ハツボシエキス".into()],
        ).unwrap();
        let actions: Vec<&str> = if receipt.starts_with("skip") {
            vec![]
        } else {
            receipt.split(", ").collect()
        };
        assert!(!actions.is_empty(), "expected purchases on W17 rich shelf: {receipt}");
        assert!(actions.len() <= 6, "W17 action cap is 6: {receipt}");
    }

    #[test]
    fn max_training_value_enforces_distinct_copies_and_budget() {
        let edits = vec![
            (0, 40, 120.0),
            (0, 70, 260.0),
            (1, 40, 150.0),
            (1, 100, 310.0),
            (2, 70, 200.0),
        ];
        assert_eq!(SimState::max_training_value(&edits, 0, 2), 0.0);
        assert_eq!(SimState::max_training_value(&edits, 35, 2), 0.0);
        // Single best at 40P: card 1 (+150).
        assert_eq!(SimState::max_training_value(&edits, 40, 2), 150.0);
        // At 80P: card 0 (40P, +120) + card 1 (40P, +150) = 270 > single card 0 (70P, +260).
        assert_eq!(SimState::max_training_value(&edits, 80, 2), 270.0);
        // With max_cards=1 at 80P: cannot combine, so card 0 (70P, +260) wins.
        assert_eq!(SimState::max_training_value(&edits, 80, 1), 260.0);
        // At 110P: card 0 (70P, +260) + card 1 (40P, +150) = 410 (distinct indices; cannot combine two card-0 edits).
        assert_eq!(SimState::max_training_value(&edits, 110, 2), 410.0);
        // At 170P: card 0 (70P, +260) + card 1 (100P, +310) = 570.
        assert_eq!(SimState::max_training_value(&edits, 170, 2), 570.0);
    }

    #[test]
    #[ignore = "offline replay requiring local master data"]
    fn final_visit_agitato_paired_receipts() {
        let env = load_env().expect("masterdata");
        let config = ProduceSimConfig { deals: 4, ..Default::default() };
        let mut state = initial_state(&env, &config, None, 12180000).unwrap();
        state.begin_week(17);
        state.stats = [1361, 928, 2422];
        state.stamina = 32;
        state.max_stamina = 45;
        state.p_points = 445;
        state.deck = [
            "静かな意志+", "静かな意志", "眠気", "最高傑作", "魅惑のパフォーマンス+", "バズワード",
            "覚醒+", "至高のエンタメ+", "シュプレヒコール+", "準備運動+", "勢い任せ+", "エキサイト+",
            "無自覚チャーム+", "国民的アイドル+", "鳴り止まない拍手+", "なりきりデビル+",
            "スポットライト", "ひと呼吸+", "大声援", "アイドル宣言", "一発勝負", "存在感+",
            "始まりの合図", "楽観的", "スリリング",
        ].into_iter().map(String::from).collect();
        state.drinks = ["初星スペシャル青汁", "スタミナ爆発ドリンク", "アイスコーヒー"]
            .map(String::from).to_vec();
        state.held_items = vec!["ガラスはつみ（橙）".into(), "夢にあふれた大荷物".into()];
        state.upgrade_count = 2;
        state.delete_count = 1;
        state.triggers = ChallengeTriggers { slot1: 5, school_end: 3, every3: 5, cards_acquired: 15 };
        let opts = RolloutOptions { deals: 64, seed0: 12190000, workers: 1 };
        let mut shop = state.clone();
        let (_, shop_receipt) = shop.execute_consult(17);
        let mut training = state.clone();
        let (_, training_receipt) = training.execute_special_guidance(17);
        let mut exit = state.clone();
        exit.fire(MapEvent::CustomizeStart);
        let mut double = shop.clone();
        let (_, second) = double.execute_special_guidance(17);
        let mut chosen = state.clone();
        let (action, receipt) = chosen.execute_final_visit(17).unwrap();
        let expected = if action == "相談" { &shop } else if receipt.contains("exit without") { &exit } else { &training };
        assert_eq!(chosen.p_points, expected.p_points);
        assert_eq!(chosen.deck, expected.deck);
        assert_eq!(chosen.drinks, expected.drinks);
        assert_eq!(chosen.custom_picks, expected.custom_picks);
        assert_eq!(chosen.offers, expected.offers);
        assert_eq!(chosen.trig_counts, expected.trig_counts);
        assert_eq!(chosen.stamina, expected.stamina);
        assert_eq!(chosen.stats, expected.stats);
        assert_eq!(chosen.world_rng, expected.world_rng);
        assert_eq!(chosen.proc_rng, expected.proc_rng);
        assert_eq!(chosen.decision_counter, expected.decision_counter);
        for (label, branch, detail) in [
            ("exit", &exit, "no purchases".to_string()),
            ("shop", &shop, shop_receipt.clone()),
            ("training", &training, training_receipt),
            ("invalid double control", &double, format!("{shop_receipt}, {second}")),
            ("chosen", &chosen, format!("{action} {receipt}")),
        ] {
            let value = branch.visit_value(17, opts).unwrap();
            eprintln!("{label} held-out eval excluding midterm={value:.1} HP={} P={} deck={} customs={} {detail}",
                branch.stamina, branch.p_points, branch.deck.len(), branch.custom_count);
            assert!((0..=445).contains(&branch.p_points));
        }
        assert!(shop.p_points < 445 || training.p_points < 445);
        assert_eq!(exit.p_points, 445);
    }

    #[test]
    fn textbook_only_boosts_its_stat_and_lesson_without_a_school_pick() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        let items = gk_rules::load_item_db(root.join("server/gk/exam/rules")).unwrap();
        for (name, stat) in [("ダンスの教科書", "da"), ("ボーカルの教科書", "vo"), ("ビジュアルの教科書", "vi")] {
            let book = ChallengeLoadout::from_items(vec![name.into()], &Default::default());
            assert_eq!(book.lesson_limit_up, 20);
            assert_eq!(book.rival_mult_after(5, 3, 5), 1.15);
            let mut triggers = ChallengeTriggers::default();
            assert!(!triggers.on_school_end(&book));
            assert!(triggers.exam_effects(&book).is_empty());
            let mut support = SupportLoadout::default();
            let previous = support.para_bonus_pct;
            let effects = book.apply_textbooks(&items, &mut support).unwrap();
            for key in ["vo", "da", "vi"] {
                let expected = previous.get(key) + if key == stat { 8.5 } else { 0.0 };
                assert_eq!(support.para_bonus_pct.get(key), expected);
            }
            assert!(matches!(effects.as_slice(), [Effect::Buff { kind, value: 10.0, turns: None, .. }] if kind == "score_boost"));
        }
    }

    #[test]
    fn textbook_replacing_mirror_preserves_other_slots_and_prices_the_tradeoff() {
        let load = |slot: &str| ChallengeLoadout::from_items(
            [slot, "はつぼし手鏡（紫）", "初星名刺ケース（橙）"].map(String::from).to_vec(),
            &Default::default(),
        );
        let mirror = load("メイクアップミラー");
        let book = load("ビジュアルの教科書");
        assert_eq!((mirror.lesson_limit_up, book.lesson_limit_up), (90, 80));
        assert_eq!(book.school_end_family, mirror.school_end_family);
        assert_eq!(book.every_3_cards_exam_buff, mirror.every_3_cards_exam_buff);
        assert_eq!(book.stat_on_17_stat, None);
        assert!(book.rival_mult_after(1, 3, 4) > mirror.rival_mult_after(1, 3, 4));
        assert!(book.rival_mult_after(2, 3, 4) < mirror.rival_mult_after(2, 3, 4));
        assert_eq!(book.rival_mult_after(5, 3, 5), 2.0);
        assert_eq!(mirror.rival_mult_after(5, 3, 5), 2.25);
    }

    #[test]
    fn reward_policy_separates_observed_and_unconfirmed_skips() {
        assert!(!RewardPolicy::default().can_skip(true));
        assert!(RewardPolicy::default().can_skip(false));
        assert!(RewardPolicy::Legacy.can_skip(true));
        assert!(!RewardPolicy::Mandatory.can_skip(false));
    }

    #[test]
    fn midterm_reward_uses_canonical_compatible_items_and_explicit_replay() {
        let Some(env) = load_env() else { return };
        let pick = |plan, given, seed| midterm_reward(&env.items, plan, given, seed);
        for plan in ["センス", "ロジック", "アノマリー"] {
            let names: HashSet<_> = (0..3).map(|s| pick(plan, None, s).unwrap().unwrap()).collect();
            assert_eq!(names.len(), 3);
            assert!(names.contains("はつぼし記章"));
            assert!(names.iter().all(|name| env.items[*name].alias_of.is_none()));
            assert_eq!(pick(plan, None, 3).unwrap(), pick(plan, None, 0).unwrap());
        }
        assert_eq!(pick("センス", Some("ガラスはつみ（橙）"), 1).unwrap(), Some("ガラスはつみ（橙）"));
        assert!(pick("センス", Some("ガラスはつみ（白）"), 0).is_err());
    }

    #[test]
    fn offer_model_unique_cards_and_legend_pick() {
        let Some(env) = load_env() else {
            eprintln!("skipping: no masterdata extract");
            return;
        };
        let pools = CardPools::build("センス", "parameter_buff", &env.cards, &env.master, env.card_index.as_ref(), 999);
        let held = vec!["魅惑のパフォーマンス+".to_string()];
        assert!(env.cards["魅惑のパフォーマンス"].unique);
        let mut rng = Rng::seed_from_u64(2);
        for _ in 0..3000 {
            let offer = pools.sample_3(&mut rng, OfferSource::Plan, &held, &env.cards);
            assert!(offer.iter().all(|o| base_name(o) != "魅惑のパフォーマンス"));
        }
        let legends = pools.legend_offer(&[], &env.cards, 1);
        assert_eq!(legends.len(), 5, "{legends:?}");
        assert!(legends.contains(&"舞台の支配者".to_string()));
        let with_one = vec![legends[0].clone()];
        assert!(pools.legend_offer(&with_one, &env.cards, 1).is_empty());
    }

    #[test]
    fn offer_pools_respect_producer_level() {
        let Some(env) = load_env() else {
            eprintln!("skipping: no masterdata extract");
            return;
        };
        let ix = env.card_index.as_ref().expect("card index");
        if ix.unlock_plv_of("天賦の才") == 0 {
            eprintln!("skipping: cards.json predates unlock_plv (rerun tools/exam/masterdata.py)");
            return;
        }
        assert_eq!(ix.unlock_plv_of("天賦の才"), 70);
        let all = |p: &CardPools| -> HashSet<String> {
            p.by_rarity.iter().chain(p.by_family.values().flatten()).flatten().cloned().collect()
        };
        let at = |plv| CardPools::build("センス", "parameter_buff", &env.cards, &env.master, Some(ix), plv);
        let (p60, p99) = (all(&at(60)), all(&at(99)));
        for locked in ["天賦の才", "精神統一"] {
            assert!(p99.contains(locked), "{locked} unlocked at 99");
            assert!(!p60.contains(locked), "{locked} needs a higher producer level than 60");
        }
        assert!(p60.iter().all(|n| ix.unlock_plv_of(n) <= 60));
        assert!(p60.contains("魅惑のパフォーマンス"));
        // Every offer of a default PLv run is unlocked at DEFAULT_PRODUCER_LEVEL (61).
        let cfg = ProduceSimConfig {
            deals: 1,
            exam_rollouts: Some(8),
            lesson_rollouts: Some(4),
            ..ProduceSimConfig::default()
        };
        assert_eq!(cfg.producer_level, 61);
        let r = simulate_produce_run(&env, &cfg, None, 3).unwrap();
        assert!(!r.offers.is_empty());
        assert!(r.offers.iter().all(|o| ix.unlock_plv_of(&o.card) <= 61), "{:?}", r.offers);
    }

    #[test]
    fn dynamic_stat_plan_k_is_opt_in_and_cached_deterministically() {
        let Some(env) = load_env() else { return };
        assert!(!WeekHeuristicParams::default().dynamic_stat_plan_k);
        assert!(!WeekHeuristicParams::legend().dynamic_stat_plan_k);

        let cfg = ProduceSimConfig {
            idol: "葛城リーリヤ【Agitato】".into(),
            deals: 1,
            week_params: WeekHeuristicParams {
                dynamic_stat_plan_k: true,
                ..WeekHeuristicParams::legend()
            },
            ..ProduceSimConfig::default()
        };
        let sim = initial_state(&env, &cfg, None, 42).unwrap();
        let p1 = sim.calibrated_week_params(4);
        let p2 = sim.calibrated_week_params(4);
        assert_eq!(p1.stat_plan_midterm_k.to_bits(), p2.stat_plan_midterm_k.to_bits());
        assert_eq!(p1.stat_plan_final_k.to_bits(), p2.stat_plan_final_k.to_bits());
        assert!(p1.stat_plan_final_k >= 80.0 && p1.stat_plan_final_k <= 10_000.0);
        assert!(env.k_cache.lock().unwrap().len() >= 1);

        // Explicit K override is preserved without overwriting.
        let mut custom_sim = sim.clone();
        custom_sim.week_params.stat_plan_final_k = 1234.5;
        let p3 = custom_sim.calibrated_week_params(12);
        assert_eq!(p3.stat_plan_final_k, 1234.5);
    }

    #[test]
    fn wave21a_hakusen_exact_w1_opening_state() {
        let Some(env) = load_env() else { return };
        let cats = env.catalogs.as_ref().expect("catalogs");
        let rental = crate::loadout::parse_rental_support(cats, "s_card-3-0099:60:4").unwrap();
        // Self-contained Dec 18 Hakusen loadout fixture (frozen so live loadout_hakusen.json
        // promotions do not break this W1 opening-state regression test).
        let inv_supports = [
            "s_card-3-0007",
            "s_card-3-0025",
            "s_card-3-0026",
            "s_card-3-0038",
            "s_card-3-0092",
        ];
        let mut supports: Vec<_> = inv_supports
            .iter()
            .map(|id| {
                crate::loadout::resolve_support(
                    cats,
                    &crate::loadout::InvSupport {
                        id: Some((*id).into()),
                        level: Some(40),
                        limit_break: Some(0),
                        ..Default::default()
                    },
                )
                .unwrap()
            })
            .collect();
        supports.push(rental);
        let mem = |idx, card_id: &str, card_name: &str, abs: &[&str]| crate::loadout::OwnedMemory {
            idx,
            idol_card_id: None,
            idol_name: None,
            plan: "ロジック".into(),
            rank: None,
            card: Some(crate::loadout::MemoryCard {
                id: Some(card_id.into()),
                name: card_name.into(),
                custom_picks: vec![],
                custom_labels: vec![],
                after_midterm: false,
            }),
            abilities: abs.iter().map(|s| (*s).into()).collect(),
            ability_texts: vec![],
            notes: vec![],
        };
        let spec = crate::loadout::LoadoutSpec {
            supports,
            memories: vec![
                mem(44, "p_card-02-act-1_003", "手拍子+", &[
                    "ability-p_cd-memory-plan2-001-p_memory_skill-plan2-p_trigger-start_lesson-lesson_visual_sp-exam_status_enchant-exam_turn_timer-exam_review-02-001",
                    "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_vocal_sp-exam_status_enchant-exam_turn_timer-exam_stamina_consumption_down-02-001",
                    "ability-p_cd-memory-visual-450-001-p_memory_skill-common-p_trigger-produce_start-no_description-visual_growth_rate_addition-02-001",
                    "ability-001-p_memory_skill-common-p_trigger-end_lesson-lesson_dance-stamina_recover_fix-02-001",
                    "ability-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-01-001",
                ]),
                mem(67, "p_card-02-act-1_028", "ゆるふわおしゃべり", &[
                    "ability-p_cd-memory-dance-450-001-p_memory_skill-common-p_trigger-produce_start-no_description-dance_growth_rate_addition-02-001",
                    "ability-p_cd-memory-visual-450-001-p_memory_skill-common-p_trigger-produce_start-no_description-visual_growth_rate_addition-02-001",
                    "ability-p_cd-memory-plan2-001-p_memory_skill-plan2-p_trigger-start_lesson-lesson_visual_sp-exam_status_enchant-exam_turn_timer-exam_review-01-001",
                    "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_vocal-exam_status_enchant-exam_turn_timer-exam_stamina_consumption_down-01-001",
                    "ability-001-p_memory_skill-common-p_trigger-produce_start-initial-produce_point_addition_disable_trigger-01-001",
                ]),
                mem(169, "p_card-02-act-2_049", "みんな大好き+", &[
                    "ability-p_cd-memory-vocal-450-001-p_memory_skill-common-p_trigger-produce_start-initial-vocal_addition-02-001",
                    "ability-p_cd-memory-dance-450-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-02-001",
                    "ability-p_cd-memory-visual-450-001-p_memory_skill-common-p_trigger-produce_start-initial-visual_addition-02-001",
                ]),
                mem(171, "p_card-02-men-2_060", "オトメゴコロ+", &[
                    "ability-p_cd-memory-dance-450-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-02-001",
                    "ability-p_cd-memory-vocal-450-001-p_memory_skill-common-p_trigger-produce_start-initial-vocal_addition-02-001",
                    "ability-p_cd-memory-visual-450-001-p_memory_skill-common-p_trigger-produce_start-initial-visual_addition-02-001",
                ]),
            ],
        };
        let support = crate::loadout::build_loadout_with_account(
            cats,
            &spec,
            "ロジック",
            crate::loadout::AccountBonus::live_default(),
        )
        .unwrap();

        let cfg = ProduceSimConfig {
            idol: "葛城リーリヤ【白線】".into(),
            support: Some(support),
            start_choice: StartChoice::BoostExtract,
            ..ProduceSimConfig::default()
        };
        let sim = initial_state(&env, &cfg, None, 42).unwrap();
        let growth = [
            sim.info.growth_rate_permil.vo as f64 / 10.0 + sim.support.para_bonus_pct.vo,
            sim.info.growth_rate_permil.da as f64 / 10.0 + sim.support.para_bonus_pct.da,
            sim.info.growth_rate_permil.vi as f64 / 10.0 + sim.support.para_bonus_pct.vi,
        ];
        assert_eq!(sim.stats, [110, 192, 257], "exact W1 Vo/Da/Vi including +8 Vi from opening memory CardGet");
        assert!((growth[0] - 18.0).abs() < 1e-9, "Vo growth {}", growth[0]);
        assert!((growth[1] - 22.1).abs() < 1e-9, "Da growth {}", growth[1]);
        assert!((growth[2] - 35.2).abs() < 1e-9, "Vi growth {}", growth[2]);
        assert_eq!((sim.stamina, sim.max_stamina), (45, 45));
        assert_eq!(sim.p_points, 80);
        assert_eq!(sim.triggers.cards_acquired, 4);
        assert_eq!(sim.triggers.every3, 1);
    }

    #[test]
    fn opening_memory_triggers_fire_without_double_count() {
        let Some(env) = load_env() else { return };
        let cats = env.catalogs.as_ref().expect("catalogs");
        let s_active = crate::loadout::resolve_support(
            cats,
            &crate::loadout::InvSupport {
                id: Some("s_card-3-0025".into()),
                level: Some(40),
                limit_break: Some(0),
                ..Default::default()
            },
        )
        .unwrap();
        let s_mental = crate::loadout::resolve_support(
            cats,
            &crate::loadout::InvSupport {
                id: Some("s_card-3-0007".into()),
                level: Some(40),
                limit_break: Some(0),
                ..Default::default()
            },
        )
        .unwrap();
        let mem = |idx, card: &str| crate::loadout::OwnedMemory {
            idx,
            idol_card_id: None,
            idol_name: None,
            plan: "ロジック".into(),
            rank: None,
            card: Some(crate::loadout::MemoryCard {
                id: None,
                name: card.into(),
                custom_picks: vec![],
                custom_labels: vec![],
                after_midterm: false,
            }),
            abilities: vec![],
            ability_texts: vec![],
            notes: vec![],
        };
        let support = crate::loadout::build_loadout_with_account(
            cats,
            &crate::loadout::LoadoutSpec {
                supports: vec![s_active, s_mental],
                memories: vec![
                    mem(1, "手拍子+"),
                    mem(2, "ゆるふわおしゃべり"),
                    mem(3, "みんな大好き+"),
                    mem(4, "オトメゴコロ+"),
                ],
            },
            "ロジック",
            crate::loadout::AccountBonus::none(),
        )
        .unwrap();

        // 1) Normal run (opening_deck = None): fires CardGet (+8 Vi) and on_card_acquired (4, every3=1).
        let cfg_none = ProduceSimConfig {
            idol: "葛城リーリヤ【白線】".into(),
            support: Some(support.clone()),
            opening_deck: None,
            start_choice: StartChoice::BoostExtract,
            ..ProduceSimConfig::default()
        };
        let sim_none = initial_state(&env, &cfg_none, None, 42).unwrap();
        // Base Vi 65 + 52 (0025) + 52 (0007) + 8 (3 active + 1 mental CardGet) = 177.
        assert_eq!(sim_none.stats[2], 177);
        assert_eq!(sim_none.triggers.cards_acquired, 4);
        assert_eq!(sim_none.triggers.every3, 1);

        // 2) Recorded start (opening_deck = Some): identical, must NOT double-fire.
        let info = env.master.idol_plan("葛城リーリヤ【白線】").unwrap();
        let mut opening: Vec<String> = legend_starter_deck(&info.plan, &info.family)
            .iter()
            .filter(|c| env.cards.contains_key(**c))
            .map(|c| (*c).to_string())
            .collect();
        opening = add_card_to_deck(&opening, &info.signature_card_name, &env.cards, &BTreeMap::new());
        let cfg_some = ProduceSimConfig {
            opening_deck: Some(opening),
            ..cfg_none.clone()
        };
        let sim_some = initial_state(&env, &cfg_some, None, 42).unwrap();
        assert_eq!(sim_some.stats, sim_none.stats);
        assert_eq!(sim_some.triggers.cards_acquired, 4);
        assert_eq!(sim_some.triggers.every3, 1);
        assert_eq!(sim_some.deck.len(), sim_none.deck.len());

        // 3) legacy_mechanics = true: skips opening memory triggers.
        let cfg_legacy = ProduceSimConfig {
            legacy_mechanics: true,
            ..cfg_none
        };
        let sim_legacy = initial_state(&env, &cfg_legacy, None, 42).unwrap();
        assert_eq!(sim_legacy.stats[2], 169);
        assert_eq!(sim_legacy.triggers.cards_acquired, 0);
        assert_eq!(sim_legacy.triggers.every3, 0);
    }

    #[test]
    #[ignore]
    fn bench_crn_ab_dynamic_stat_plan_k() {
        let Some(env) = load_env() else {
            eprintln!("skipping: no masterdata");
            return;
        };
        let model: Option<DistillModel> = None;

        let runs: usize = std::env::var("CRN_RUNS")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(24);
        let workers: usize = std::env::var("CRN_WORKERS")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(6);
        let seed0: u64 = 10_000;

        // Build profiles:
        // 1) Agitato (agitato-live preset: strong Sense SSR)
        // 2) Agitato (default bare Sense starter)
        // 3) Logic idol (有村麻央【Feel Jewel Dream】, bare + mid support)
        // 4) Anomaly idol (有村麻央【Campus mode!!】, bare + mid support)
        let mut logic_loaded = SupportLoadout::default();
        logic_loaded.initial_stats = StatInts { vo: 150, da: 150, vi: 150 };
        logic_loaded.bonus_max_stamina = 6;
        logic_loaded.para_bonus_pct = StatMap::new(10.0, 10.0, 10.0);
        logic_loaded.sp_rate_bonus_pct = 30.0;
        logic_loaded.memory_cards = vec![
            "可愛い仕草+".into(),
            "イメトレ+".into(),
            "きらきら紙吹雪+".into(),
        ];

        let mut anomaly_loaded = SupportLoadout::default();
        anomaly_loaded.initial_stats = StatInts { vo: 150, da: 150, vi: 150 };
        anomaly_loaded.bonus_max_stamina = 6;
        anomaly_loaded.para_bonus_pct = StatMap::new(10.0, 10.0, 10.0);
        anomaly_loaded.sp_rate_bonus_pct = 30.0;
        anomaly_loaded.memory_cards = vec![
            "カウントダウン+".into(),
            "アッチェレランド+".into(),
            "総合芸術+".into(),
        ];

        let profiles: Vec<(&str, &str, SupportLoadout)> = vec![
            ("Agitato-live (Sense SSR)", "葛城リーリヤ【Agitato】", SupportLoadout::agitato_live_preset()),
            ("Agitato-bare (Sense starter)", "葛城リーリヤ【Agitato】", SupportLoadout::default()),
            ("Mao-FJD-loaded (Logic)", "有村麻央【Feel Jewel Dream】", logic_loaded),
            ("Mao-FJD-bare (Logic starter)", "有村麻央【Feel Jewel Dream】", SupportLoadout::default()),
            ("Mao-CM-loaded (Anomaly)", "有村麻央【Campus mode!!】", anomaly_loaded),
        ];

        for (label, idol, support) in profiles {
            let base_cfg = ProduceSimConfig {
                idol: idol.into(),
                deals: 4,
                exam_rollouts: Some(64),
                lesson_rollouts: Some(16),
                support: Some(support.clone()),
                week_params: WeekHeuristicParams {
                    dynamic_stat_plan_k: false,
                    ..WeekHeuristicParams::legend()
                },
                ..ProduceSimConfig::default()
            };
            let dyn_cfg = ProduceSimConfig {
                week_params: WeekHeuristicParams {
                    dynamic_stat_plan_k: true,
                    ..WeekHeuristicParams::legend()
                },
                ..base_cfg.clone()
            };

            let t0 = Instant::now();
            let (base_res, _) = run_batch(&env, &base_cfg, model.as_ref(), runs, seed0, workers).unwrap();
            let base_ms = t0.elapsed().as_secs_f64() * 1000.0;

            let t1 = Instant::now();
            let (dyn_res, _) = run_batch(&env, &dyn_cfg, model.as_ref(), runs, seed0, workers).unwrap();
            let dyn_ms = t1.elapsed().as_secs_f64() * 1000.0;

            // Compute paired diffs, realized K, SS+, SSS, 1st place rates
            let diffs: Vec<f64> = base_res
                .iter()
                .zip(&dyn_res)
                .map(|(a, b)| (b.eval_score - a.eval_score) as f64)
                .collect();
            let n = diffs.len() as f64;
            let mean_d = diffs.iter().sum::<f64>() / n;
            let var_d = if diffs.len() > 1 {
                diffs.iter().map(|d| (d - mean_d).powi(2)).sum::<f64>() / (n - 1.0)
            } else {
                0.0
            };
            let se_d = (var_d / n).sqrt();
            let t_stat = if se_d > 1e-9 { mean_d / se_d } else { 0.0 };

            let realized_k = |res: &[ProduceRunResult], kind: &str| -> f64 {
                let mut ks: Vec<f64> = res
                    .iter()
                    .filter_map(|r| r.exams.iter().find(|e| e.kind == kind && e.score > 0))
                    .filter_map(|e| {
                        let msum: f64 = e
                            .turn_types
                            .iter()
                            .map(|t| match t.as_str() {
                                "vo" => e.mults[0],
                                "da" => e.mults[1],
                                _ => e.mults[2],
                            })
                            .sum();
                        (msum > 1e-6).then_some(e.score as f64 / msum)
                    })
                    .collect();
                if ks.is_empty() {
                    return 0.0;
                }
                ks.sort_unstable_by(f64::total_cmp);
                quantile_sorted(&ks, 0.5)
            };

            let stats_of = |res: &[ProduceRunResult]| {
                let m = res.iter().map(|r| r.eval_score as f64).sum::<f64>() / res.len() as f64;
                let ssp = res.iter().filter(|r| r.eval_score >= 18_000).count();
                let sss = res.iter().filter(|r| r.eval_score >= 20_000).count();
                let f1 = res.iter().filter(|r| r.final_rank == 1).count();
                let pass = res.iter().filter(|r| r.failed_week.is_none()).count();
                let vo = res.iter().map(|r| r.stats[0] as f64).sum::<f64>() / res.len() as f64;
                let da = res.iter().map(|r| r.stats[1] as f64).sum::<f64>() / res.len() as f64;
                let vi = res.iter().map(|r| r.stats[2] as f64).sum::<f64>() / res.len() as f64;
                let fsc: Vec<f64> = res
                    .iter()
                    .filter(|r| r.final_score > 0)
                    .map(|r| r.final_score as f64)
                    .collect();
                let mean_fsc = if fsc.is_empty() {
                    0.0
                } else {
                    fsc.iter().sum::<f64>() / fsc.len() as f64
                };
                (m, ssp, sss, f1, pass, [vo, da, vi], mean_fsc)
            };
            let (bm, bssp, bsss, bf1, bpass, bstat, bfsc) = stats_of(&base_res);
            let (dm, dssp, dsss, df1, dpass, dstat, dfsc) = stats_of(&dyn_res);
            let b_mk = realized_k(&base_res, "midterm");
            let b_fk = realized_k(&base_res, "final");

            // Also test Oracle K (= realized median K of this profile) to measure the upper bound!
            let oracle_cfg = ProduceSimConfig {
                week_params: WeekHeuristicParams {
                    dynamic_stat_plan_k: false,
                    stat_plan_midterm_k: b_mk.max(100.0),
                    stat_plan_final_k: b_fk.max(100.0),
                    ..WeekHeuristicParams::legend()
                },
                ..base_cfg.clone()
            };
            let t2 = Instant::now();
            let (ora_res, _) = run_batch(&env, &oracle_cfg, model.as_ref(), runs, seed0, workers).unwrap();
            let ora_ms = t2.elapsed().as_secs_f64() * 1000.0;
            let (om, ossp, osss, of1, opass, ostat, ofsc) = stats_of(&ora_res);
            let odiffs: Vec<f64> = base_res
                .iter()
                .zip(&ora_res)
                .map(|(a, b)| (b.eval_score - a.eval_score) as f64)
                .collect();
            let omean_d = odiffs.iter().sum::<f64>() / n;
            let ovar_d = if odiffs.len() > 1 {
                odiffs.iter().map(|d| (d - omean_d).powi(2)).sum::<f64>() / (n - 1.0)
            } else {
                0.0
            };
            let ose_d = (ovar_d / n).sqrt();
            let ot_stat = if ose_d > 1e-9 { omean_d / ose_d } else { 0.0 };

            eprintln!(
                "\n=== {label} (N={runs}, workers={workers}, realized K_mid={b_mk:.0}, K_fin={b_fk:.0}) ===\n  \
                 BASE(K=280/800): mean={bm:.1} SS+={bssp}/{runs} SSS={bsss}/{runs} 1st={bf1}/{runs} pass={bpass}/{runs} \
                 fscore={bfsc:.0} stats=[{:.0},{:.0},{:.0}] wall={base_ms:.0}ms ({:.0}ms/run)\n  \
                 DYN (cal K):     mean={dm:.1} SS+={dssp}/{runs} SSS={dsss}/{runs} 1st={df1}/{runs} pass={dpass}/{runs} \
                 fscore={dfsc:.0} stats=[{:.0},{:.0},{:.0}] wall={dyn_ms:.0}ms ({:.0}ms/run) diff={mean_d:+.1}±{se_d:.1} (t={t_stat:+.2})\n  \
                 ORA (true K):    mean={om:.1} SS+={ossp}/{runs} SSS={osss}/{runs} 1st={of1}/{runs} pass={opass}/{runs} \
                 fscore={ofsc:.0} stats=[{:.0},{:.0},{:.0}] wall={ora_ms:.0}ms ({:.0}ms/run) diff={omean_d:+.1}±{ose_d:.1} (t={ot_stat:+.2})",
                bstat[0], bstat[1], bstat[2], base_ms / n,
                dstat[0], dstat[1], dstat[2], dyn_ms / n,
                ostat[0], ostat[1], ostat[2], ora_ms / n,
            );
        }
    }
}
