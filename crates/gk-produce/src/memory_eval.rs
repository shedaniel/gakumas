//! Plan- and idol-aware simulated `E[Eval]` evaluation for end-of-produce memory candidates.
//!
//! Replaces hardcoded linear EV heuristics with:
//! 1. Coupled Common Random Numbers (CRN) exam rollouts in `gk-exam` (`eval_deck`) on a
//!    plan- and idol-appropriate mature deck, converting each deal's simulated exam Pt into
//!    true `評価値` (`final_eval_legend` + rival placement bonuses, plus `midterm_eval_legend`
//!    when candidate drop phases differ).
//! 2. `StatPlanner` optimal 18-week stat-trajectory `E[Eval]` delta for parameter bonuses,
//!    SP lesson rate bonuses, and initial stat bonuses (respecting idol stat bias, stat cap,
//!    and exam score curves when `ProduceMaster` is available, with an analytical Legend
//!    `評価値` fallback otherwise).
//! 3. `marginal_hp_eval` + P-point / lesson-trigger valuation in common `評価値` units.
//! 4. Exact paired CRN standard error (`paired_se`) and noise band (`z * paired_se`) so
//!    statistically indistinguishable candidates defer cleanly to the `ステージ` tiebreaker.

use std::collections::{BTreeMap, HashSet};

use gk_exam::DistillModel;
use gk_rules::{Card, Drink, Effect};
use serde::{Deserialize, Serialize};

use crate::loadout::{parse_enchant_effects, plan_allows};
use crate::master::{
    ExamSpec, LEGEND_MIDTERM_WEEK, LEGEND_STAT_CAP, LEGEND_TOTAL_WEEKS, ProduceMaster, StatMap,
    specialty_to_family,
};
use crate::pick::{
    LogicSpecialty, ProduceError, ProduceStageSpec, RolloutOptions, STAT_PLAN_DEFAULT_SP_RATE,
    STAT_PLAN_FINAL_K, STAT_PLAN_MIDTERM_K, STAT_PLAN_RIVAL_MULT_FINAL,
    STAT_PLAN_RIVAL_MULT_MIDTERM, StatPlanInputs, StatPlanner, add_card_to_deck, eval_deck,
    infer_logic_specialty_from_deck, marginal_hp_eval, paired_stats,
    select_logic_mature_proxies_for_deck,
};
use crate::rating::{
    final_eval_legend, final_rank_bonus, final_rank_stat_bonus, midterm_eval_legend,
    midterm_rank_stat_bonus,
};

/// Two-sided 90% confidence z-multiplier for the paired CRN noise band (`|delta| <= z * SE`).
pub const MEMORY_EVAL_TIE_Z: f64 = 1.645;
/// Minimal numerical tie floor in `評価値` when paired CRN variance is identically zero.
pub const MEMORY_EVAL_TIE_FLOOR: f64 = 1.0;

const SENSE_STARTER_GOOD: &[&str] = &[
    "アピールの基本",
    "アピールの基本",
    "表現の基本",
    "表現の基本",
    "ポーズの基本",
    "ポーズの基本",
    "目線の基本",
    "眠気",
];

const SENSE_STARTER_FOCUS: &[&str] = &[
    "アピールの基本",
    "アピールの基本",
    "表現の基本",
    "表現の基本",
    "ポーズの基本",
    "ポーズの基本",
    "集中力の基本",
    "眠気",
];

const LOGIC_STARTER_REVIEW: &[&str] = &[
    "アピールの基本",
    "アピールの基本",
    "表現の基本",
    "表現の基本",
    "ポーズの基本",
    "ポーズの基本",
    "イメージの基本",
    "眠気",
];

const LOGIC_STARTER_AGGRESSIVE: &[&str] = &[
    "アピールの基本",
    "アピールの基本",
    "表現の基本",
    "表現の基本",
    "ポーズの基本",
    "ポーズの基本",
    "やる気の基本",
    "眠気",
];

const ANOMALY_STARTER_STRENGTH: &[&str] = &[
    "アピールの基本",
    "アピールの基本",
    "表現の基本",
    "表現の基本",
    "ウォームアップの基本",
    "自己管理の基本",
    "レスポンスの基本",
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

const SENSE_MATURE_PROXIES: &[&str] = &[
    "始まりの合図+",
    "バランス感覚+",
    "深呼吸+",
    "アドリブ+",
    "情熱ターン+",
    "ハイタッチ+",
];

const ANOMALY_MATURE_PROXIES: &[&str] = &[
    "カウントダウン+",
    "アッチェレランド+",
    "オープニングアクト+",
    "積み重ね+",
    "せーのっ！+",
];

/// Structured candidate memory input for simulated `E[Eval]` evaluation.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MemoryEvalCandidate {
    /// Canonical produce skill card name (e.g. `"魅惑のパフォーマンス+"`).
    #[serde(default)]
    pub produce_card: String,
    /// Card drop phase: `"start"` (ProduceStart), `"midterm"` (EndAuditionMid), or `""`.
    #[serde(default)]
    pub phase: String,
    /// Initial P-points from abilities (e.g. `初期Pポイント+40` -> `40`).
    #[serde(default)]
    pub init_p_points: i32,
    /// Parameter bonus % per stat: `[vo_pct, da_pct, vi_pct]`.
    #[serde(default)]
    pub param_bonus_pct: [f64; 3],
    /// SP lesson rate bonus % per stat: `[vo_pct, da_pct, vi_pct]`.
    #[serde(default)]
    pub sp_rate_bonus_pct: [f64; 3],
    /// Initial stat bonus per stat: `[vo, da, vi]`.
    #[serde(default)]
    pub init_stats: [i32; 3],
    /// Max stamina bonus (e.g. `最大体力上昇+4` -> `4`).
    #[serde(default)]
    pub max_stamina_bonus: i32,
    /// Stamina recovery bonus (e.g. `体力回復+2` -> `2`).
    #[serde(default)]
    pub hp_recovery_bonus: i32,
    /// Raw ability lines (used for battle enchants and plan-gated lesson triggers).
    #[serde(default)]
    pub abilities: Vec<String>,
}

/// Detailed `E[Eval]` breakdown for a single candidate memory.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryCandidateBreakdown {
    /// Total expected final `評価値` (`base_eval + stat_eval + exam_eval + resource_eval + target_bonus`).
    pub total_eval: f64,
    /// Configured marginal value of an unowned, exact Produce card.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target_bonus: Option<u32>,
    /// Mean simulated exam `評価値` delta vs baseline deck across paired CRN deals.
    pub exam_eval: f64,
    /// Mean raw Final exam Pt across paired CRN deals.
    pub exam_pt_mean: f64,
    /// Optimal 18-week stat-trajectory `評価値` delta (`StatPlanner` or analytical fallback).
    pub stat_eval: f64,
    /// Resource `評価値` delta (initial P-points, max HP / HP recovery, lesson triggers).
    pub resource_eval: f64,
    /// Baseline `評価値` before adding candidate memory deltas.
    pub base_eval: f64,
    /// Resolved produce card name (empty if none/unresolved).
    pub resolved_card: String,
    /// Whether the produce card is compatible with the resolved run plan.
    pub card_in_plan: bool,
    /// Whether the produce card was found in the rules card library.
    pub card_resolved: bool,
    /// Per-deal total `評価値` vector (length = `deals`) for paired CRN statistics.
    pub deal_evals: Vec<f64>,
}

/// Paired comparison result for two candidate memories (`A` = before, `B` = after).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryPairEval {
    pub plan: String,
    pub idol: String,
    pub deals: usize,
    pub cand_a: MemoryCandidateBreakdown,
    pub cand_b: MemoryCandidateBreakdown,
    /// Paired mean difference `E[Eval(B) - Eval(A)]`.
    pub delta_eval: f64,
    /// Paired standard error of `Eval(B) - Eval(A)` across matched CRN deals.
    pub paired_se: f64,
    /// Noise-band tie threshold (`max(MEMORY_EVAL_TIE_Z * paired_se, MEMORY_EVAL_TIE_FLOOR)`).
    pub tie_band: f64,
    /// Fraction of paired CRN deals where B strictly beat A (`0.5` for exact ties).
    pub win_rate_b: f64,
    /// True when `|delta_eval| <= tie_band` (statistically indistinguishable -> use `ステージ` tiebreaker).
    pub within_noise_band: bool,
}

use gk_rules::normalize_battle_plan as normalize_plan;

fn ability_plan_restriction(line: &str) -> Option<&'static str> {
    if line.contains("センス専用") {
        Some("センス")
    } else if line.contains("ロジック専用") {
        Some("ロジック")
    } else if line.contains("アノマリー専用") {
        Some("アノマリー")
    } else {
        None
    }
}

fn parse_percent_prob(line: &str) -> Option<f64> {
    let bytes = line.as_bytes();
    for (idx, ch) in line.char_indices() {
        if ch == '%' || ch == '％' {
            let mut start = idx;
            while start > 0 && bytes[start - 1].is_ascii_digit() {
                start -= 1;
            }
            if start < idx {
                if let Ok(v) = line[start..idx].parse::<f64>() {
                    return Some((v / 100.0).clamp(0.0, 1.0));
                }
            }
        }
    }
    None
}

fn resolve_card_name<'a>(
    raw: &str,
    cards: &'a BTreeMap<String, Card>,
    targets: Option<&BTreeMap<String, u32>>,
) -> (Option<&'a str>, Option<u32>) {
    let trimmed = raw.trim().replace('＋', "+");
    if trimmed.is_empty() {
        return (None, None);
    }
    if let Some((name, _)) = cards.get_key_value(&trimmed) {
        let bonus = targets.and_then(|m| m.get(name)).copied().filter(|&v| v > 0);
        return (Some(name), bonus);
    }
    // An unknown upgrade can still be simulated as its base, but cannot earn a bonus.
    let base = cards.get_key_value(trimmed.trim_end_matches('+'));
    (base.map(|(name, _)| name.as_str()), None)
}

fn starter_deck_for(plan: &str, family: &str) -> &'static [&'static str] {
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

fn rival_rank_probs(score: f64, spec: &ExamSpec, rival_mult: f64) -> [f64; 4] {
    let mut pass_rival = [1.0_f64; 3];
    for r in &spec.rivals {
        if r.place >= 1 && r.place <= 3 {
            let lo = r.min as f64 * rival_mult;
            let hi = r.max as f64 * rival_mult;
            let p = if score <= lo {
                0.0
            } else if score >= hi || (hi - lo).abs() < 1e-6 {
                1.0
            } else {
                ((score - lo) / (hi - lo)).clamp(0.0, 1.0)
            };
            pass_rival[(r.place - 1) as usize] = p;
        }
    }
    // Enforce monotone cumulative probabilities: P(rank <= 1) <= P(rank <= 2) <= P(rank <= 3).
    let p1 = pass_rival[0];
    let p2 = pass_rival[1].max(p1);
    let p3 = pass_rival[2].max(p2);
    [p1, (p2 - p1).max(0.0), (p3 - p2).max(0.0), (1.0 - p3).max(0.0)]
}

fn final_pt_to_eval(pt: f64, spec: Option<&ExamSpec>) -> f64 {
    let score_eval = final_eval_legend(pt.round() as i64) as f64;
    let Some(ex) = spec else {
        return score_eval;
    };
    if ex.rivals.is_empty() {
        return score_eval;
    }
    let probs = rival_rank_probs(pt, ex, STAT_PLAN_RIVAL_MULT_FINAL);
    let mut rank_ev = 0.0;
    for (i, &p) in probs.iter().take(3).enumerate() {
        let rank = (i + 1) as u8;
        let bonus = final_rank_bonus(rank) as f64
            + 2.1 * 3.0 * final_rank_stat_bonus(rank) as f64;
        rank_ev += p * bonus;
    }
    score_eval + rank_ev
}

fn midterm_pt_to_eval(pt: f64, spec: Option<&ExamSpec>) -> f64 {
    let Some(ex) = spec else {
        return midterm_eval_legend(pt.round() as i64, 1) as f64;
    };
    if ex.rivals.is_empty() {
        return midterm_eval_legend(pt.round() as i64, 1) as f64;
    }
    let probs = rival_rank_probs(pt, ex, STAT_PLAN_RIVAL_MULT_MIDTERM);
    let mut ev = 0.0;
    for (i, &p) in probs.iter().enumerate() {
        if p <= 0.0 {
            continue;
        }
        let rank = (i + 1) as u8;
        let s_eval = midterm_eval_legend(pt.round() as i64, rank) as f64;
        let stat_b = if rank <= ex.rank_threshold as u8 {
            2.1 * 3.0 * midterm_rank_stat_bonus(rank) as f64
        } else {
            0.0
        };
        ev += p * (s_eval + stat_b);
    }
    ev
}

fn extract_exam_enchants(cand: &MemoryEvalCandidate, plan: &str) -> Vec<(f64, Vec<Effect>)> {
    let mut out = Vec::new();
    for line in &cand.abilities {
        if let Some(req) = ability_plan_restriction(line) {
            if !plan_allows(plan, req) {
                continue;
            }
        }
        let is_exam = line.contains("試験開始") || line.contains("オーディション開始");
        if !is_exam {
            continue;
        }
        let effs = parse_enchant_effects(line);
        if effs.is_empty() {
            continue;
        }
        let prob = parse_percent_prob(line).unwrap_or(1.0);
        if prob > 0.0 {
            out.push((prob, effs));
        }
    }
    out
}

fn compute_resource_eval(
    cand: &MemoryEvalCandidate,
    plan: &str,
    base_hp: i32,
    master: Option<&ProduceMaster>,
) -> f64 {
    // 1. HP / max stamina priced via `marginal_hp_eval` at week 1.
    let hp_unit = marginal_hp_eval(
        1,
        LEGEND_TOTAL_WEEKS as i32,
        LEGEND_MIDTERM_WEEK as i32,
        base_hp,
        base_hp,
        2,
    );
    // Max stamina lifts HP ceiling across both pre-midterm and post-midterm halves.
    let hp_eval = cand.max_stamina_bonus.max(0) as f64 * hp_unit * 1.15
        + cand.hp_recovery_bonus.max(0) as f64 * hp_unit * 0.6;

    // 2. Initial P-points: in Legend, one early consult upgrade / training step costs ~100P
    //    and yields ~200 Eval (scaled by master consult cost when available).
    let upgrade_cost = master
        .and_then(|m| m.consult_cost("upgrade", 0, None))
        .unwrap_or(100)
        .max(25) as f64;
    let eval_per_p = 200.0 / upgrade_cost;
    let p_eval = cand.init_p_points.max(0) as f64 * eval_per_p;

    // 3. Plan-compatible lesson-start triggers (reduce lesson fail/stamina risk across lessons).
    let mut lesson_trigger_eval = 0.0;
    for line in &cand.abilities {
        if let Some(req) = ability_plan_restriction(line) {
            if !plan_allows(plan, req) {
                continue;
            }
        }
        let is_lesson = line.contains("レッスン開始") || line.contains("SPレッスン開始");
        if !is_lesson {
            continue;
        }
        let prob = parse_percent_prob(line).unwrap_or(1.0);
        let eff_weight = if line.contains("好調")
            || line.contains("集中")
            || line.contains("好印象")
            || line.contains("やる気")
            || line.contains("全力")
            || line.contains("消費体力減少")
        {
            35.0
        } else {
            20.0
        };
        lesson_trigger_eval += prob * eff_weight;
    }

    hp_eval + p_eval + lesson_trigger_eval
}

fn compute_stat_eval_delta(
    cand: &MemoryEvalCandidate,
    master: Option<&ProduceMaster>,
    idol_opt: Option<&str>,
    base_stats: [f64; 3],
    base_growth: StatMap,
    base_planner_val: Option<f64>,
) -> f64 {
    if let (Some(m), Some(base_val)) = (master, base_planner_val) {
        let growth_pct = StatMap::new(
            base_growth.vo + cand.param_bonus_pct[0],
            base_growth.da + cand.param_bonus_pct[1],
            base_growth.vi + cand.param_bonus_pct[2],
        );
        let sp_rate = StatMap::new(
            (STAT_PLAN_DEFAULT_SP_RATE + cand.sp_rate_bonus_pct[0] / 100.0).clamp(0.0, 1.0),
            (STAT_PLAN_DEFAULT_SP_RATE + cand.sp_rate_bonus_pct[1] / 100.0).clamp(0.0, 1.0),
            (STAT_PLAN_DEFAULT_SP_RATE + cand.sp_rate_bonus_pct[2] / 100.0).clamp(0.0, 1.0),
        );
        let inputs = StatPlanInputs {
            week: 0,
            cap: m.stat_cap() as f64,
            growth_pct,
            sp_rate,
            lesson_limit_up: 0.0,
            rival_mult_midterm: STAT_PLAN_RIVAL_MULT_MIDTERM,
            rival_mult_final: STAT_PLAN_RIVAL_MULT_FINAL,
            midterm_k: STAT_PLAN_MIDTERM_K,
            final_k: STAT_PLAN_FINAL_K,
            score_spread: 1.0,
        };
        if let Some(planner) = StatPlanner::new(m, idol_opt, inputs) {
            let start = [
                base_stats[0] + cand.init_stats[0] as f64,
                base_stats[1] + cand.init_stats[1] as f64,
                base_stats[2] + cand.init_stats[2] as f64,
            ];
            return planner.value(start) - base_val;
        }
    }

    // Analytical Legend 評価値 fallback when ProduceMaster is unavailable:
    // Each stat point is worth 2.1 評価値 (capped at LEGEND_STAT_CAP).
    // Across an 18-week Legend run, typical trainable stat gain is ~1800 per primary/secondary mix
    // (~600 avg per stat) and an SP lesson upgrade yields ~400 additional stat points over normal.
    let init_gain: f64 = cand.init_stats.iter().map(|&v| v.max(0) as f64).sum();
    let param_gain: f64 = cand
        .param_bonus_pct
        .iter()
        .map(|&pct| pct.max(0.0) / 100.0 * 1200.0)
        .sum();
    let sp_gain: f64 = cand
        .sp_rate_bonus_pct
        .iter()
        .map(|&pct| pct.max(0.0) / 100.0 * 500.0)
        .sum();
    2.1 * (init_gain + param_gain + sp_gain)
}

fn build_base_deck(
    plan: &str,
    family: &str,
    sig_card: Option<&str>,
    cand_a_card: Option<&str>,
    cand_b_card: Option<&str>,
    cards: &BTreeMap<String, Card>,
) -> Vec<String> {
    let mut deck: Vec<String> = starter_deck_for(plan, family)
        .iter()
        .filter(|&&name| cards.contains_key(name))
        .map(|&s| s.to_string())
        .collect();

    if let Some(sig) = sig_card {
        let up = format!("{}+", sig.trim_end_matches('+'));
        if cards.contains_key(&up) {
            deck.push(up);
        } else if cards.contains_key(sig) {
            deck.push(sig.to_string());
        }
    }

    let mut cand_bases: HashSet<&str> = HashSet::new();
    if let Some(c) = cand_a_card {
        cand_bases.insert(c.trim_end_matches('+'));
    }
    if let Some(c) = cand_b_card {
        cand_bases.insert(c.trim_end_matches('+'));
    }

    match plan {
        "センス" => {
            for &proxy in SENSE_MATURE_PROXIES {
                if !cand_bases.contains(proxy.trim_end_matches('+')) && cards.contains_key(proxy) {
                    deck.push(proxy.to_string());
                }
            }
        }
        "ロジック" => {
            let empty_custom = BTreeMap::new();
            let spec = match specialty_to_family(family) {
                "card_play_aggressive" => LogicSpecialty::Motivation,
                "review" => LogicSpecialty::Impression,
                _ => {
                    let mut probe = deck.clone();
                    if let Some(c) = cand_a_card {
                        probe.push(c.to_string());
                    }
                    if let Some(c) = cand_b_card {
                        probe.push(c.to_string());
                    }
                    infer_logic_specialty_from_deck(&probe, cards, &empty_custom)
                }
            };
            for proxy in
                select_logic_mature_proxies_for_deck(spec, &deck, &cand_bases, cards, &empty_custom)
            {
                deck.push(proxy);
            }
        }
        "アノマリー" => {
            for &proxy in ANOMALY_MATURE_PROXIES {
                if !cand_bases.contains(proxy.trim_end_matches('+')) && cards.contains_key(proxy) {
                    deck.push(proxy.to_string());
                }
            }
        }
        _ => {}
    }

    deck
}

fn eval_stage_with_enchants(
    base_spec: &ProduceStageSpec,
    enchants: &[(f64, Vec<Effect>)],
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Vec<f64>, ProduceError> {
    let base_row = eval_deck(base_spec, cards, drinks, master, opts, model)?;
    if enchants.is_empty() {
        return Ok(base_row.scores);
    }
    // Combine all exam-start enchant effects with probability-weighted Rao-Blackwell blend
    // so fractional probabilities (e.g. 60%) add zero extra Monte Carlo variance.
    let mut all_effs = Vec::new();
    let mut eff_prob_sum = 0.0;
    for (p, effs) in enchants {
        eff_prob_sum += *p;
        all_effs.extend(effs.iter().cloned());
    }
    let avg_p = (eff_prob_sum / enchants.len() as f64).clamp(0.0, 1.0);
    let mut with_spec = base_spec.clone();
    with_spec.events.entry(1).or_default().extend(all_effs);
    let with_row = eval_deck(&with_spec, cards, drinks, master, opts, model)?;
    let n = base_row.scores.len().min(with_row.scores.len());
    let mut blended = Vec::with_capacity(n);
    for i in 0..n {
        blended.push((1.0 - avg_p) * base_row.scores[i] + avg_p * with_row.scores[i]);
    }
    Ok(blended)
}

/// Evaluate two candidate memories (`cand_a` = before, `cand_b` = after) in true `評価値` (`E[Eval]`)
/// using paired CRN exam rollouts + `StatPlanner` stat-trajectory delta + resource valuation.
#[allow(clippy::too_many_arguments)]
pub fn eval_memory_pair(
    cand_a: &MemoryEvalCandidate,
    cand_b: &MemoryEvalCandidate,
    plan_arg: &str,
    idol_arg: &str,
    cards: &BTreeMap<String, Card>,
    drinks: &BTreeMap<String, Drink>,
    master: Option<&ProduceMaster>,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
    target_bonuses: Option<&BTreeMap<String, u32>>,
) -> Result<MemoryPairEval, ProduceError> {
    let idol_trimmed = idol_arg.trim();
    let idol_opt = (!idol_trimmed.is_empty()).then_some(idol_trimmed);
    let idol_info = idol_opt.and_then(|name| master.and_then(|m| m.idol_plan(name)));

    let (card_a_name, bonus_a) = resolve_card_name(&cand_a.produce_card, cards, target_bonuses);
    let (card_b_name, bonus_b) = resolve_card_name(&cand_b.produce_card, cards, target_bonuses);

    // Resolve run plan: explicit arg -> idol master plan -> candidate cards' plan -> default Sense.
    let plan: &'static str = normalize_plan(plan_arg)
        .or_else(|| idol_info.as_ref().and_then(|i| normalize_plan(&i.plan)))
        .or_else(|| {
            [card_a_name, card_b_name]
                .into_iter()
                .flatten()
                .find_map(|name| cards.get(name).and_then(|c| normalize_plan(&c.plan)))
        })
        .unwrap_or("センス");

    let family = idol_info
        .as_ref()
        .map(|i| i.family.as_str())
        .unwrap_or("");
    let sig_card = idol_info
        .as_ref()
        .map(|i| i.signature_card_name.as_str())
        .filter(|s| !s.is_empty());

    let base_hp = idol_info.as_ref().map(|i| i.stamina).unwrap_or(32).max(20);
    let base_stats = idol_info
        .as_ref()
        .map(|i| {
            [
                i.base_stats.vo as f64,
                i.base_stats.da as f64,
                i.base_stats.vi as f64,
            ]
        })
        .unwrap_or([120.0, 120.0, 120.0]);
    let base_growth = idol_info
        .as_ref()
        .map(|i| {
            StatMap::new(
                i.growth_rate_permil.vo as f64 / 10.0 + 15.0,
                i.growth_rate_permil.da as f64 / 10.0 + 15.0,
                i.growth_rate_permil.vi as f64 / 10.0 + 15.0,
            )
        })
        .unwrap_or(StatMap::uniform(25.0));

    let base_planner_val = master.and_then(|m| {
        let inputs = StatPlanInputs {
            week: 0,
            cap: m.stat_cap() as f64,
            growth_pct: base_growth,
            sp_rate: StatMap::uniform(STAT_PLAN_DEFAULT_SP_RATE),
            lesson_limit_up: 0.0,
            rival_mult_midterm: STAT_PLAN_RIVAL_MULT_MIDTERM,
            rival_mult_final: STAT_PLAN_RIVAL_MULT_FINAL,
            midterm_k: STAT_PLAN_MIDTERM_K,
            final_k: STAT_PLAN_FINAL_K,
            score_spread: 1.0,
        };
        StatPlanner::new(m, idol_opt, inputs).map(|p| p.value(base_stats))
    });
    let base_eval = base_planner_val.unwrap_or(10_000.0);

    let fin_spec = master.and_then(|m| m.exam_spec("final", idol_opt, None, None));
    let mid_spec = master.and_then(|m| m.exam_spec("midterm", idol_opt, None, None));

    // Representative mature exam stats for Final (~1800/1400/1000 aligned with idol bias).
    let rep_final_stats = if let Some(ref ex) = fin_spec {
        let w = ex.weights.as_array();
        StatMap::new(
            (1000.0 + 1200.0 * w[0]).min(LEGEND_STAT_CAP as f64),
            (1000.0 + 1200.0 * w[1]).min(LEGEND_STAT_CAP as f64),
            (1000.0 + 1200.0 * w[2]).min(LEGEND_STAT_CAP as f64),
        )
    } else {
        StatMap::new(1800.0, 1500.0, 1200.0)
    };

    let base_deck = build_base_deck(plan, family, sig_card, card_a_name, card_b_name, cards);
    let empty_custom = BTreeMap::new();

    let card_in_plan = |name_opt: Option<&str>| -> bool {
        let Some(name) = name_opt else {
            return false;
        };
        let Some(card) = cards.get(name) else {
            return false;
        };
        card.plan.is_empty() || plan_allows(plan, &card.plan)
    };

    let in_plan_a = card_in_plan(card_a_name);
    let in_plan_b = card_in_plan(card_b_name);

    // POLICY[MEMORY-01] Only exact, in-plan Produce cards earn a configured bonus.
    let bonus_a = bonus_a.filter(|_| in_plan_a);
    let bonus_b = bonus_b.filter(|_| in_plan_b);

    let deck_a = if in_plan_a {
        add_card_to_deck(&base_deck, card_a_name.unwrap(), cards, &empty_custom)
    } else {
        base_deck.clone()
    };
    let deck_b = if in_plan_b {
        add_card_to_deck(&base_deck, card_b_name.unwrap(), cards, &empty_custom)
    } else {
        base_deck.clone()
    };

    let make_stage = |deck: Vec<String>, exam_kind: &str, stats: StatMap, turns: usize| {
        ProduceStageSpec {
            deck,
            stamina: base_hp,
            max_stamina: Some(base_hp),
            extra_draw: 0,
            mults: None,
            stats: Some(stats),
            turns: Vec::new(),
            turn_mults: Vec::new(),
            type_counts: None,
            turn_count: Some(turns),
            events: BTreeMap::new(),
            items: Vec::new(),
            challenge: None,
            challenge_triggers: Default::default(),
            custom: BTreeMap::new(),
            custom_instances: BTreeMap::new(),
            drinks: Vec::new(),
            is_lesson: false,
            clear_score: None,
            perfect_score: None,
            idol: idol_opt.map(str::to_string),
            plan: Some(plan.to_string()),
            week: Some(if exam_kind == "midterm" {
                LEGEND_MIDTERM_WEEK
            } else {
                LEGEND_TOTAL_WEEKS
            }),
            midterm_week: Some(LEGEND_MIDTERM_WEEK),
            exam_kind: Some(exam_kind.to_string()),
            forecast: None,
            plan_weights: None,
            battle_policy: None,
        }
    };

    let fin_turns = fin_spec.as_ref().map(|e| e.turns as usize).unwrap_or(12);
    let base_fin_spec = make_stage(base_deck.clone(), "final", rep_final_stats, fin_turns);
    let base_fin_pts = eval_deck(&base_fin_spec, cards, drinks, master, opts, model)?.scores;

    let enchants_a = extract_exam_enchants(cand_a, plan);
    let enchants_b = extract_exam_enchants(cand_b, plan);

    let fin_spec_a = make_stage(deck_a.clone(), "final", rep_final_stats, fin_turns);
    let fin_spec_b = make_stage(deck_b.clone(), "final", rep_final_stats, fin_turns);

    let fin_pts_a = if deck_a == base_deck && enchants_a.is_empty() {
        base_fin_pts.clone()
    } else {
        eval_stage_with_enchants(&fin_spec_a, &enchants_a, cards, drinks, master, opts, model)?
    };
    let fin_pts_b = if deck_b == base_deck && enchants_b.is_empty() {
        base_fin_pts.clone()
    } else if deck_b == deck_a && enchants_b == enchants_a {
        fin_pts_a.clone()
    } else {
        eval_stage_with_enchants(&fin_spec_b, &enchants_b, cards, drinks, master, opts, model)?
    };

    // If drop phases differ (e.g. "start" vs "midterm"), also run paired CRN Midterm rollouts
    // where a "midterm"-phase card is absent (runs base_deck) and a "start"-phase card is present.
    let phase_a_mid_only = cand_a.phase == "midterm";
    let phase_b_mid_only = cand_b.phase == "midterm";
    let (mid_delta_a, mid_delta_b) = if phase_a_mid_only != phase_b_mid_only {
        let mid_turns = mid_spec.as_ref().map(|e| e.turns as usize).unwrap_or(8);
        let rep_mid_stats = StatMap::new(
            rep_final_stats.vo * 0.55,
            rep_final_stats.da * 0.55,
            rep_final_stats.vi * 0.55,
        );
        let base_mid_spec = make_stage(base_deck.clone(), "midterm", rep_mid_stats, mid_turns);
        let mid_opts = RolloutOptions {
            deals: opts.deals,
            seed0: opts.seed0.wrapping_add(100_000),
            workers: opts.workers,
        };
        let base_mid_pts =
            eval_deck(&base_mid_spec, cards, drinks, master, mid_opts, model)?.scores;
        let mid_pts_a = if phase_a_mid_only || (deck_a == base_deck && enchants_a.is_empty()) {
            base_mid_pts.clone()
        } else {
            let s = make_stage(deck_a, "midterm", rep_mid_stats, mid_turns);
            eval_stage_with_enchants(&s, &enchants_a, cards, drinks, master, mid_opts, model)?
        };
        let mid_pts_b = if phase_b_mid_only || (deck_b == base_deck && enchants_b.is_empty()) {
            base_mid_pts.clone()
        } else {
            let s = make_stage(deck_b, "midterm", rep_mid_stats, mid_turns);
            eval_stage_with_enchants(&s, &enchants_b, cards, drinks, master, mid_opts, model)?
        };
        let n = base_mid_pts.len().min(mid_pts_a.len()).min(mid_pts_b.len());
        let mut da = Vec::with_capacity(n);
        let mut db = Vec::with_capacity(n);
        for i in 0..n {
            let b_ev = midterm_pt_to_eval(base_mid_pts[i], mid_spec.as_ref());
            da.push(midterm_pt_to_eval(mid_pts_a[i], mid_spec.as_ref()) - b_ev);
            db.push(midterm_pt_to_eval(mid_pts_b[i], mid_spec.as_ref()) - b_ev);
        }
        (da, db)
    } else {
        (vec![0.0; fin_pts_a.len()], vec![0.0; fin_pts_b.len()])
    };

    let stat_eval_a = compute_stat_eval_delta(
        cand_a,
        master,
        idol_opt,
        base_stats,
        base_growth,
        base_planner_val,
    );
    let stat_eval_b = compute_stat_eval_delta(
        cand_b,
        master,
        idol_opt,
        base_stats,
        base_growth,
        base_planner_val,
    );

    let res_eval_a = compute_resource_eval(cand_a, plan, base_hp, master);
    let res_eval_b = compute_resource_eval(cand_b, plan, base_hp, master);

    let fixed_a = base_eval + stat_eval_a + res_eval_a + f64::from(bonus_a.unwrap_or_default());
    let fixed_b = base_eval + stat_eval_b + res_eval_b + f64::from(bonus_b.unwrap_or_default());
    let n = base_fin_pts.len().min(fin_pts_a.len()).min(fin_pts_b.len());
    let mut deal_evals_a = Vec::with_capacity(n);
    let mut deal_evals_b = Vec::with_capacity(n);
    let mut exam_delta_sum_a = 0.0;
    let mut exam_delta_sum_b = 0.0;
    let mut fin_pt_sum_a = 0.0;
    let mut fin_pt_sum_b = 0.0;

    for i in 0..n {
        let base_fin_ev = final_pt_to_eval(base_fin_pts[i], fin_spec.as_ref());
        let ev_a = final_pt_to_eval(fin_pts_a[i], fin_spec.as_ref()) - base_fin_ev + mid_delta_a[i];
        let ev_b = final_pt_to_eval(fin_pts_b[i], fin_spec.as_ref()) - base_fin_ev + mid_delta_b[i];
        exam_delta_sum_a += ev_a;
        exam_delta_sum_b += ev_b;
        fin_pt_sum_a += fin_pts_a[i];
        fin_pt_sum_b += fin_pts_b[i];
        deal_evals_a.push(fixed_a + ev_a);
        deal_evals_b.push(fixed_b + ev_b);
    }

    let nf = n.max(1) as f64;
    let (mean_b, delta_eval, win_rate_b, paired_se) = paired_stats(&deal_evals_b, &deal_evals_a);
    let mean_a = if n > 0 {
        deal_evals_a.iter().sum::<f64>() / nf
    } else {
        fixed_a
    };
    let tie_band = (MEMORY_EVAL_TIE_Z * paired_se).max(MEMORY_EVAL_TIE_FLOOR);
    let within_noise_band = delta_eval.abs() <= tie_band;

    let round2 = |x: f64| (x * 100.0).round() / 100.0;

    Ok(MemoryPairEval {
        plan: plan.to_string(),
        idol: idol_trimmed.to_string(),
        deals: n,
        cand_a: MemoryCandidateBreakdown {
            total_eval: round2(mean_a),
            target_bonus: bonus_a,
            exam_eval: round2(exam_delta_sum_a / nf),
            exam_pt_mean: round2(fin_pt_sum_a / nf),
            stat_eval: round2(stat_eval_a),
            resource_eval: round2(res_eval_a),
            base_eval: round2(base_eval),
            resolved_card: card_a_name.unwrap_or("").to_string(),
            card_in_plan: in_plan_a,
            card_resolved: card_a_name.is_some(),
            deal_evals: deal_evals_a,
        },
        cand_b: MemoryCandidateBreakdown {
            total_eval: round2(mean_b),
            target_bonus: bonus_b,
            exam_eval: round2(exam_delta_sum_b / nf),
            exam_pt_mean: round2(fin_pt_sum_b / nf),
            stat_eval: round2(stat_eval_b),
            resource_eval: round2(res_eval_b),
            base_eval: round2(base_eval),
            resolved_card: card_b_name.unwrap_or("").to_string(),
            card_in_plan: in_plan_b,
            card_resolved: card_b_name.is_some(),
            deal_evals: deal_evals_b,
        },
        delta_eval: round2(delta_eval),
        paired_se: round2(paired_se),
        tie_band: round2(tie_band),
        win_rate_b: round2(win_rate_b),
        within_noise_band,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn load_rules() -> (BTreeMap<String, Card>, BTreeMap<String, Drink>) {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../server/gk/exam/rules");
        let cards = gk_rules::load_cards(&root).unwrap();
        let drinks = gk_rules::load_drinks(&root).unwrap();
        (cards, drinks)
    }

    #[test]
    fn identical_candidates_are_within_noise_band_with_zero_delta() {
        let (cards, drinks) = load_rules();
        let cand = MemoryEvalCandidate {
            produce_card: "魅惑のパフォーマンス+".into(),
            phase: "start".into(),
            init_p_points: 20,
            param_bonus_pct: [0.0, 0.0, 2.1],
            ..Default::default()
        };
        let opts = RolloutOptions {
            deals: 12,
            seed0: 5000,
            workers: 1,
        };
        let res = eval_memory_pair(&cand, &cand, "センス", "", &cards, &drinks, None, opts, None, None)
            .unwrap();
        assert_eq!(res.delta_eval, 0.0);
        assert_eq!(res.paired_se, 0.0);
        assert!(res.within_noise_band);
        assert_eq!(res.win_rate_b, 0.5);
    }

    #[test]
    fn plan_aware_scoring_favors_in_plan_card_for_sense_logic_and_anomaly() {
        let (cards, drinks) = load_rules();
        let sense_card = MemoryEvalCandidate {
            produce_card: "魅惑のパフォーマンス+".into(),
            phase: "start".into(),
            ..Default::default()
        };
        let logic_card = MemoryEvalCandidate {
            produce_card: "あふれる思い出+".into(),
            phase: "start".into(),
            ..Default::default()
        };
        let anomaly_card = MemoryEvalCandidate {
            produce_card: "総合芸術+".into(),
            phase: "start".into(),
            ..Default::default()
        };
        let opts = RolloutOptions {
            deals: 16,
            seed0: 5000,
            workers: 1,
        };

        // Under Sense, Sense card is in-plan while Logic card is off-plan.
        let r_sense = eval_memory_pair(
            &logic_card,
            &sense_card,
            "センス",
            "",
            &cards,
            &drinks,
            None,
            opts,
            None,
            None,
        )
        .unwrap();
        assert!(r_sense.cand_b.card_in_plan);
        assert!(!r_sense.cand_a.card_in_plan);
        assert!(
            r_sense.delta_eval > 0.0,
            "expected Sense card to beat off-plan Logic card under Sense, got {r_sense:?}"
        );

        // Under Logic, Logic card is in-plan while Sense card is off-plan.
        let r_logic = eval_memory_pair(
            &sense_card,
            &logic_card,
            "ロジック",
            "",
            &cards,
            &drinks,
            None,
            opts,
            None,
            None,
        )
        .unwrap();
        assert!(r_logic.cand_b.card_in_plan);
        assert!(!r_logic.cand_a.card_in_plan);
        assert!(
            r_logic.delta_eval > 0.0,
            "expected Logic card to beat off-plan Sense card under Logic, got {r_logic:?}"
        );

        // Under Anomaly, Anomaly card is in-plan while Sense card is off-plan.
        let r_anom = eval_memory_pair(
            &sense_card,
            &anomaly_card,
            "アノマリー",
            "",
            &cards,
            &drinks,
            None,
            opts,
            None,
            None,
        )
        .unwrap();
        assert!(r_anom.cand_b.card_in_plan);
        assert!(!r_anom.cand_a.card_in_plan);
        assert!(
            r_anom.delta_eval > 0.0,
            "expected Anomaly card to beat off-plan Sense card under Anomaly, got {r_anom:?}"
        );
    }

    #[test]
    fn strong_memory_beats_basic_memory_clearly_outside_noise_band() {
        let (cards, drinks) = load_rules();
        let weak = MemoryEvalCandidate {
            produce_card: "アピールの基本".into(),
            param_bonus_pct: [1.4, 0.0, 0.0],
            ..Default::default()
        };
        let strong = MemoryEvalCandidate {
            produce_card: "魅惑のパフォーマンス+".into(),
            phase: "start".into(),
            init_p_points: 40,
            param_bonus_pct: [0.0, 0.0, 2.8],
            ..Default::default()
        };
        let opts = RolloutOptions {
            deals: 16,
            seed0: 5000,
            workers: 1,
        };
        let res =
            eval_memory_pair(&weak, &strong, "センス", "", &cards, &drinks, None, opts, None, None)
                .unwrap();
        assert!(
            res.delta_eval > res.tie_band,
            "expected strong memory to beat weak outside noise band: {res:?}"
        );
        assert!(!res.within_noise_band);
    }

    #[test]
    fn target_bonus_shifts_matched_deals_only_for_the_exact_upgrade() {
        let (cards, drinks) = load_rules();
        let base = MemoryEvalCandidate {
            produce_card: "情熱ターン".into(),
            ..Default::default()
        };
        let up = MemoryEvalCandidate {
            produce_card: "情熱ターン+".into(),
            ..Default::default()
        };
        let opts = RolloutOptions {
            deals: 8,
            seed0: 5000,
            workers: 1,
        };
        let evaluate = |targets| {
            eval_memory_pair(&base, &up, "センス", "", &cards, &drinks, None, opts, None, targets)
                .unwrap()
        };
        let plain = evaluate(None);
        let empty = BTreeMap::new();
        assert_eq!(
            serde_json::to_value(&plain).unwrap(),
            serde_json::to_value(evaluate(Some(&empty))).unwrap()
        );
        let targets = BTreeMap::from([(up.produce_card.clone(), 993)]);
        let scored = evaluate(Some(&targets));
        assert_eq!(scored.cand_a.deal_evals, plain.cand_a.deal_evals);
        assert_eq!(scored.cand_a.target_bonus, None);
        assert_eq!(scored.cand_b.target_bonus, Some(993));
        for (new, old) in scored.cand_b.deal_evals.iter().zip(plain.cand_b.deal_evals) {
            assert!((new - old - 993.0).abs() < 1e-8);
        }
        assert!((scored.delta_eval - plain.delta_eval - 993.0).abs() < 1e-8);
        assert_eq!(scored.paired_se, plain.paired_se);
        assert!(scored.delta_eval > scored.tie_band);
    }

    #[test]
    fn parse_percent_prob_handles_utf8_and_fullwidth_percent() {
        assert_eq!(
            parse_percent_prob("【ロジック専用】ボーカルSPレッスン開始時、70%の確率で好印象+3"),
            Some(0.7)
        );
        assert_eq!(
            parse_percent_prob("ダンスSPレッスン開始時、50％の確率で消費体力減少2ターン"),
            Some(0.5)
        );
        assert_eq!(parse_percent_prob("初期Pポイント+40"), None);
    }
}
