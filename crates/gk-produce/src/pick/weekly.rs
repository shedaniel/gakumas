//! Week-entry estimate of the final Legend evaluation. Unlike a card-specific
//! forecast, this must work before any reliable deck or exam result exists.
use super::{
    ExamCalibrationInput, STAT_PLAN_DEFAULT_SP_RATE, STAT_PLAN_FINAL_K, STAT_PLAN_MIDTERM_K,
    STAT_PLAN_RIVAL_MULT_FINAL, STAT_PLAN_RIVAL_MULT_MIDTERM, StatPlanInputs, StatPlanner,
    calibrate_exam_k_with_extra_draw,
};
use crate::{
    master::{LEGEND_FINAL_WEEK, LEGEND_MIDTERM_WEEK, LEGEND_STAT_CAP, ProduceMaster, StatMap},
    rating::{apply_exam_rank_stat_bonus, eval_legend, midterm_rank_stat_bonus},
    sim::{ChallengeLoadout, ChallengeTriggers, rank_against_rivals},
};
use gk_exam::{DistillModel, Rng, quantile_sorted};
use gk_rules::{Card, CardRule, Drink, Effect, ItemRule};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};

/// Optional rules & distilled policy context for deck-calibrated weekly forecasts.
pub struct DeckContext<'a> {
    pub cards: &'a BTreeMap<String, Card>,
    pub drinks: &'a BTreeMap<String, Drink>,
    pub items: &'a BTreeMap<String, ItemRule>,
    pub model: Option<&'a DistillModel>,
}

#[derive(Clone, Copy, Debug, Deserialize)]
pub struct Midterm {
    pub midterm_score: i64,
    pub midterm_rank: u8,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Observation {
    pub idol: String,
    pub week: u32,
    pub stats: StatMap,
    pub before_midterm: Option<StatMap>,
    pub midterm: Option<Midterm>,
    pub growth_pct: Option<StatMap>,
    #[serde(default)]
    pub challenge_items: Vec<String>,
    #[serde(default)]
    pub challenge_triggers: Option<ChallengeTriggers>,
    /// Optional point-in-time deck for dynamic `K` calibration (backward-compatible).
    #[serde(default)]
    pub deck: Vec<String>,
    #[serde(default)]
    pub drinks: Vec<String>,
    #[serde(default)]
    pub items: Vec<String>,
    #[serde(default)]
    pub stamina: Option<i32>,
    #[serde(default)]
    pub max_stamina: Option<i32>,
    #[serde(default)]
    pub extra_draw: i32,
    #[serde(default)]
    pub custom_rules: BTreeMap<String, CardRule>,
    #[serde(default)]
    pub custom_instances: BTreeMap<usize, crate::pick::instances::InstanceRule>,
    #[serde(default)]
    pub item_effects: Vec<Vec<Effect>>,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Distribution {
    pub mean: f64,
    pub p10: f64,
    pub p90: f64,
    pub n: usize,
    pub midterm_failures: usize,
    pub effective_stats: [i32; 3],
    pub assumptions: Vec<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub calibrated_final_k: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub calibrated_midterm_k: Option<f64>,
}

fn valid(stats: StatMap) -> bool {
    stats
        .as_array()
        .iter()
        .all(|x| (1.0..=LEGEND_STAT_CAP as f64).contains(x))
}

/// Select the allocation using expected value before any of the sampled
/// exam outcomes. Only a revealed midterm placement can change later plans.
fn allocation(planner: &StatPlanner, start: [f64; 3]) -> [f64; 3] {
    let mut remaining = planner.clone();
    remaining.pre.clear();
    StatPlanner::sums(&planner.pre)
        .into_iter()
        .map(|gain| planner.add_capped(start, gain))
        .map(|s| (s, remaining.value(s)))
        .max_by(|a, b| a.1.total_cmp(&b.1))
        .map_or(start, |p| p.0)
}

fn resolve_item_effects(
    obs: &Observation,
    idol: &crate::master::IdolPlanInfo,
    gear: &ChallengeLoadout,
    item_db: &BTreeMap<String, ItemRule>,
) -> Vec<Vec<Effect>> {
    let mut out = if !obs.item_effects.is_empty() {
        obs.item_effects.clone()
    } else {
        let mut seen: HashSet<&str> = HashSet::new();
        let mut effs_list = Vec::new();
        let has_sig = obs.items.iter().any(|n| {
            n == &idol.signature_item_name || n == &idol.signature_item_upgraded_name
        });
        let sig_iter = (!has_sig && !idol.signature_item_name.is_empty())
            .then_some(idol.signature_item_name.as_str());
        for name in sig_iter
            .into_iter()
            .chain(obs.items.iter().map(String::as_str))
            .chain(obs.challenge_items.iter().map(String::as_str))
        {
            if name.is_empty() || !seen.insert(name) {
                continue;
            }
            if let Some(rule) = item_db.get(name) {
                let effs: Vec<Effect> = rule
                    .rules
                    .iter()
                    .filter(|e| !matches!(e, Effect::Unknown { .. }))
                    .cloned()
                    .collect();
                if !effs.is_empty() {
                    effs_list.push(effs);
                }
            }
        }
        effs_list
    };
    let exam_buffs = obs
        .challenge_triggers
        .as_ref()
        .map(|tr| tr.exam_effects(gear))
        .unwrap_or_default();
    if !exam_buffs.is_empty() {
        out.push(exam_buffs);
    }
    out
}

pub fn project(master: &ProduceMaster, obs: &Observation) -> Option<Distribution> {
    project_with_context(master, obs, None)
}

/// Prior mature Legend deck Final `K` used for early-week forecasts (`week < 18`)
/// in `weekly.rs` so stat-only W1–W3 and early deck-calibrated weeks stay continuous.
/// Inner `sim.rs` / `produce_terminal` and W18 stat-only calls keep `STAT_PLAN_FINAL_K` (800.0).
const WEEKLY_EARLY_PRIOR_FINAL_K: f64 = 1000.0;

pub fn project_with_context(
    master: &ProduceMaster,
    obs: &Observation,
    ctx: Option<&DeckContext<'_>>,
) -> Option<Distribution> {
    if master.midterm_week() != LEGEND_MIDTERM_WEEK
        || master.final_week() != LEGEND_FINAL_WEEK
        || !(1..=master.final_week()).contains(&obs.week)
        || !valid(obs.stats)
        || (obs.week > master.midterm_week()) != obs.midterm.is_some()
    {
        return None;
    }
    let idol = master.idol_plan(&obs.idol)?;
    if obs.idol != idol.id && obs.idol != idol.full_name {
        return None;
    }
    let mut notes = vec!["stat_planner", "expected_sp_gains", "empirical_exam_spread"];
    let mut current = obs.stats.as_array();
    if let Some(mid) = obs.midterm {
        if !(1..=3).contains(&mid.midterm_rank) || mid.midterm_score <= 0 {
            return None;
        }
        if let Some(before) = obs.before_midterm {
            if !valid(before) {
                return None;
            }
            let guaranteed = midterm_rank_stat_bonus(mid.midterm_rank) as f64;
            for (stat, prior) in current.iter_mut().zip(before.as_array()) {
                *stat = stat.max((prior + guaranteed).min(LEGEND_STAT_CAP as f64));
            }
            if current != obs.stats.as_array() {
                notes.push("midterm_award_floor");
            }
        }
    }
    let growth_pct = obs.growth_pct.unwrap_or_else(|| {
        notes.push("idol_growth");
        let g = idol.growth_rate_permil;
        StatMap::new(g.vo as f64 / 10., g.da as f64 / 10., g.vi as f64 / 10.)
    });
    if growth_pct
        .as_array()
        .iter()
        .any(|g| !(0.0..100.).contains(g))
    {
        return None;
    }
    let gear = if !obs.challenge_items.is_empty() {
        ChallengeLoadout::from_items(obs.challenge_items.clone(), idol)
    } else if !obs.items.is_empty() {
        let candidate = ChallengeLoadout::from_items(obs.items.clone(), idol);
        if candidate.lesson_limit_up > 0
            || candidate.rival_score_mult > 1.0
            || candidate.school_end_exam_buff.is_some()
            || candidate.every_3_cards_exam_buff.is_some()
        {
            candidate
        } else {
            ChallengeLoadout::disabled()
        }
    } else {
        ChallengeLoadout::disabled()
    };
    let has_challenge_gear = gear.enabled
        && (gear.lesson_limit_up > 0
            || gear.rival_score_mult > 1.0
            || gear.school_end_exam_buff.is_some()
            || gear.every_3_cards_exam_buff.is_some());
    let confirmed = obs
        .challenge_triggers
        .as_ref()
        .map_or(1.0, |tr| tr.rival_mult(&gear));
    let mid_scale = STAT_PLAN_RIVAL_MULT_MIDTERM.max(confirmed);
    let final_scale = if obs.week == master.final_week()
        && has_challenge_gear
        && obs.challenge_triggers.is_some()
    {
        confirmed
    } else {
        notes.push("planner_rival_prior");
        STAT_PLAN_RIVAL_MULT_FINAL.max(confirmed)
    };
    let mut midterm_k = STAT_PLAN_MIDTERM_K;
    let mut final_k = if obs.week < master.final_week() {
        WEEKLY_EARLY_PRIOR_FINAL_K
    } else {
        STAT_PLAN_FINAL_K
    };
    let mut score_spread = 1.0;
    let mut calibrated_final_k = None;
    let mut calibrated_midterm_k = None;
    let mut empirical_final_scores: Option<Vec<f64>> = None;

    if let Some(ctx) = ctx.filter(|_| !obs.deck.is_empty()) {
        let item_effects = resolve_item_effects(obs, idol, &gear, ctx.items);
        let max_hp = obs.max_stamina.unwrap_or(idol.stamina.max(30));
        let hp = obs.stamina.unwrap_or(max_hp);
        let extra_draw = obs.extra_draw.max(0);
        let workers = gk_exam::clamp_workers(
            std::thread::available_parallelism()
                .map_or(1, usize::from)
                .min(6),
        );
        let late_week = obs.week + 1 >= master.final_week();
        let blend_unfinished = |k_deck: f64, k_prior: f64, week: u32, exam_week: u32| -> f64 {
            if week >= exam_week {
                k_deck
            } else {
                let frac = (week.saturating_sub(1) as f64
                    / exam_week.saturating_sub(1).max(1) as f64)
                    .clamp(0.0, 1.0);
                // Convex maturity curve: early thin decks stay anchored near the mature
                // Legend prior instead of linearly dragging K downward, then ramp smoothly
                // into the actual deck's K in late weeks without a threshold cliff.
                let maturity = frac * frac;
                k_prior * (1.0 - maturity) + k_deck * maturity
            }
        };
        if let Some(fin_cal) = calibrate_exam_k_with_extra_draw(
            master,
            ExamCalibrationInput {
                idol: &obs.idol,
                exam_kind: "final",
                week: obs.week,
                stats: current,
                deck: &obs.deck,
                drinks: &obs.drinks,
                items: item_effects.clone(),
                custom_rules: obs.custom_rules.clone(),
                custom_instances: obs.custom_instances.clone(),
                stamina: hp,
                max_stamina: max_hp,
                deals: if late_week { 24 } else { 16 },
                seed0: 0x574B_4649_4E4B_0001,
                search_rollouts: if late_week { 256 } else { 64 },
                workers,
            },
            extra_draw,
            ctx.cards,
            ctx.drinks,
            ctx.model,
        ) {
            final_k = blend_unfinished(
                fin_cal.k,
                WEEKLY_EARLY_PRIOR_FINAL_K,
                obs.week,
                master.final_week(),
            );
            calibrated_final_k = Some(final_k);
            let rem_frac = master.final_week().saturating_sub(obs.week) as f64
                / master.final_week().saturating_sub(1).max(1) as f64;
            let ds = fin_cal.deal_spread;
            score_spread = (ds * ds + (1.0 - ds * ds).max(0.0) * rem_frac)
                .sqrt()
                .clamp(0.25, 1.0);
            notes.push("deck_calibrated_k");
            if obs.week == master.final_week() {
                notes.push("empirical_deal_spread");
                if !fin_cal.scores.is_empty() {
                    empirical_final_scores = Some(fin_cal.scores);
                }
            }
        }
        if obs.midterm.is_none() {
            if let Some(mid_cal) = calibrate_exam_k_with_extra_draw(
                master,
                ExamCalibrationInput {
                    idol: &obs.idol,
                    exam_kind: "midterm",
                    week: obs.week,
                    stats: current,
                    deck: &obs.deck,
                    drinks: &obs.drinks,
                    items: item_effects,
                    custom_rules: obs.custom_rules.clone(),
                    custom_instances: obs.custom_instances.clone(),
                    stamina: hp,
                    max_stamina: max_hp,
                    deals: 16,
                    seed0: 0x574B_4D49_444B_0001,
                    search_rollouts: 64,
                    workers,
                },
                extra_draw,
                ctx.cards,
                ctx.drinks,
                ctx.model,
            ) {
                midterm_k = blend_unfinished(
                    mid_cal.k,
                    STAT_PLAN_MIDTERM_K,
                    obs.week,
                    master.midterm_week(),
                );
                calibrated_midterm_k = Some(midterm_k);
            }
        }
    }

    let planner = StatPlanner::new(
        master,
        Some(&obs.idol),
        StatPlanInputs {
            // The map precedes this week's choice, so include its gain.
            week: obs.week - 1,
            cap: LEGEND_STAT_CAP as f64,
            growth_pct,
            sp_rate: StatMap::uniform(STAT_PLAN_DEFAULT_SP_RATE),
            lesson_limit_up: gear.lesson_limit_up as f64,
            rival_mult_midterm: mid_scale,
            rival_mult_final: final_scale,
            midterm_k,
            final_k,
            score_spread,
        },
    )?;
    let mid = master.exam_spec("midterm", Some(&obs.idol), None, None)?;
    let fin = master.exam_spec("final", Some(&obs.idol), None, None)?;
    if [&mid, &fin]
        .iter()
        .any(|e| e.rivals.is_empty() || e.rivals.iter().any(|r| r.min < 0 || r.max < r.min))
    {
        return None;
    }
    let before = if obs.midterm.is_none() {
        allocation(&planner, current)
    } else {
        current
    };
    let post = StatPlanner::sums(&planner.post);
    let at_final = |rank| {
        let award = if obs.midterm.is_none() {
            midterm_rank_stat_bonus(rank)
        } else {
            0
        };
        let start = planner.add_capped(before, [award as f64; 3]);
        post.iter()
            .map(|g| planner.add_capped(start, *g))
            .map(|s| (s, planner.final_value(s)))
            .max_by(|a, b| a.1.total_cmp(&b.1))
            .map_or(start, |p| p.0)
    };
    let stats = [at_final(1), at_final(2), at_final(3)];
    let multipliers = stats.map(|v| planner.fin.k * planner.fin.mult_sum(v));
    // Pair the 32 equally weighted residual bins of each exam and draw
    // independent master rivals. Fixed streams avoid noisy week-to-week drift.
    let mut mid_rng = Rng::seed_from_u64(0x5745454b4d4944);
    let mut final_rng = Rng::seed_from_u64(0x5745454b46494e);
    let mut totals = Vec::new();
    let mut failures = 0;
    if obs.week == master.final_week() {
        if let (Some(actual), Some(scores)) = (obs.midterm, empirical_final_scores.as_ref()) {
            // Direct empirical W18 deal grading with 1-retry order-statistic sampling
            // (`max(X_1, X_2)` via stratified `sqrt(q)` quantiles of the sorted deals),
            // reflecting Legend's built-in Final Exam retries (`再挑戦`) while keeping
            // 24 × 32 = 768 evaluations and zero hardcoded multipliers.
            notes.push("direct_empirical_final");
            let base_stats = current.map(|s| s.floor() as i32);
            let m = scores.len();
            totals.reserve(m * 32);
            for i in 0..m {
                let q = ((i as f64 + 0.5) / m as f64).sqrt();
                let raw_score = quantile_sorted(scores, q);
                let final_score = raw_score.round().max(0.0) as i64;
                for _ in 0..32 {
                    let (placement, _) =
                        rank_against_rivals(final_score, &fin, final_scale, &mut final_rng);
                    let after = apply_exam_rank_stat_bonus(base_stats, 0, placement);
                    totals.push(
                        eval_legend(
                            after,
                            actual.midterm_score,
                            actual.midterm_rank,
                            final_score,
                            placement,
                        )
                        .total as f64,
                    );
                }
            }
        }
    }
    if totals.is_empty() {
        for i in 0..planner.fin.factors.len() {
            for &factor in &planner.fin.factors {
                let (score, rank) = match obs.midterm {
                    Some(actual) => (actual.midterm_score, actual.midterm_rank),
                    None => {
                        let m = planner.mid.as_ref()?;
                        let score = (m.k * m.mult_sum(before) * m.factors[i]).round() as i64;
                        (
                            score,
                            rank_against_rivals(score, &mid, mid_scale, &mut mid_rng).0,
                        )
                    }
                };
                if rank as i32 > mid.rank_threshold || rank > 3 {
                    failures += 1;
                    totals.push(
                        eval_legend(before.map(|s| s.floor() as i32), score, rank, 0, 0).total
                            as f64,
                    );
                    continue;
                }
                let j = rank as usize - 1;
                let final_score = (multipliers[j] * factor).round() as i64;
                let (placement, _) =
                    rank_against_rivals(final_score, &fin, final_scale, &mut final_rng);
                let after =
                    apply_exam_rank_stat_bonus(stats[j].map(|s| s.floor() as i32), 0, placement);
                totals.push(eval_legend(after, score, rank, final_score, placement).total as f64);
            }
        }
    }
    totals.sort_unstable_by(f64::total_cmp);
    Some(Distribution {
        mean: totals.iter().sum::<f64>() / totals.len() as f64,
        p10: quantile_sorted(&totals, 0.1),
        p90: quantile_sorted(&totals, 0.9),
        n: totals.len(),
        midterm_failures: failures,
        effective_stats: current.map(|s| s.floor() as i32),
        assumptions: notes,
        calibrated_final_k,
        calibrated_midterm_k,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pick::calibrate_exam_k;
    use crate::sim::ProduceSimEnv;
    use std::path::Path;

    fn load_test_env() -> Option<ProduceSimEnv> {
        let data = std::env::var_os("GK_DATA")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| Path::new(env!("CARGO_MANIFEST_DIR")).join("../../data"));
        let master_dir = data.join("master");
        if !master_dir.join("produce_hajime_legend.json").is_file() {
            return None;
        }
        let rules_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
        ProduceSimEnv::load(master_dir, rules_dir).ok()
    }

    #[test]
    fn stat_only_observation_deserializes_and_omits_calibrated_k() {
        let Some(env) = load_test_env() else { return };
        let json = r#"{
            "idol": "葛城リーリヤ【Agitato】",
            "week": 18,
            "stats": {"vo": 874, "da": 2246, "vi": 1841},
            "midterm": {"midterm_score": 97030, "midterm_rank": 1}
        }"#;
        let obs: Observation = serde_json::from_str(json).unwrap();
        assert!(obs.deck.is_empty());
        let dist = project(&env.master, &obs).unwrap();
        assert_eq!(dist.n, 1024);
        assert!(dist.calibrated_final_k.is_none());
        assert!(dist.calibrated_midterm_k.is_none());
        assert!(!dist.assumptions.contains(&"deck_calibrated_k"));
    }

    #[test]
    fn calibrate_exam_k_is_deterministic_and_idol_agnostic() {
        let Some(env) = load_test_env() else { return };
        let cases = [
            (
                "葛城リーリヤ【Agitato】",
                vec![
                    "アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
                    "表現の基本", "表現の基本", "深呼吸", "軽い足取り",
                ],
                vec![
                    "魅惑のパフォーマンス+", "天真爛漫+", "存在感+", "シュプレヒコール+",
                    "大胆不敵+", "エキサイト+", "トークタイム+", "ひと呼吸+",
                    "成就+", "一発勝負+", "立ち位置チェック+", "国民的アイドル+",
                    "至高のエンタメ+", "スタンドプレー+", "なりきりデビル+", "覚醒+",
                ],
            ),
            (
                "有村麻央【Feel Jewel Dream】",
                vec![
                    "アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
                    "表現の基本", "表現の基本", "可愛い仕草", "イメトレ",
                ],
                vec![
                    "可愛い仕草+", "可愛い仕草+", "手拍子+", "手拍子+",
                    "今日もおはよう+", "天使の微笑み+", "ラブリーウインク+", "ラブリーウインク+",
                    "キラメキ+", "みんな大好き+", "みんな大好き+", "200%スマイル+",
                    "200%スマイル+", "輝くキミへ+", "届いて！+", "ハートの合図+",
                ],
            ),
            (
                "有村麻央【Campus mode!!】",
                vec![
                    "アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
                    "表現の基本", "表現の基本", "カウントダウン", "せーのっ！",
                ],
                vec![
                    "オープニングアクト+", "せーのっ！+", "アッチェレランド+", "カウントダウン+",
                    "トレンドリーダー+", "オーバードライブ+", "ラッシュ+", "ブースト+",
                    "輝け！+", "総合芸術+", "クライマックス+", "心・技・体+",
                    "翔び立て！+", "全身全霊+", "エンターテイナー+", "羽ばたけ！+",
                ],
            ),
        ];

        let strong_drinks: Vec<String> = ["初星ホエイプロテイン", "ミックススムージー"]
            .into_iter()
            .filter(|d| env.drinks.contains_key(*d))
            .map(String::from)
            .collect();

        for (idol, weak_raw, strong_raw) in cases {
            let weak: Vec<String> = weak_raw
                .into_iter()
                .filter(|c| env.cards.contains_key(*c))
                .map(String::from)
                .collect();
            let strong: Vec<String> = strong_raw
                .into_iter()
                .filter(|c| env.cards.contains_key(*c))
                .map(String::from)
                .collect();
            if weak.len() < 6 || strong.len() < 6 {
                continue;
            }
            let probe = |deck: &[String], drinks: &[String]| {
                calibrate_exam_k(
                    &env.master,
                    ExamCalibrationInput {
                        idol,
                        exam_kind: "final",
                        week: 18,
                        stats: [1400.0, 1400.0, 1400.0],
                        deck,
                        drinks,
                        items: Vec::new(),
                        custom_rules: BTreeMap::new(),
                        custom_instances: BTreeMap::new(),
                        stamina: 32,
                        max_stamina: 36,
                        deals: 4,
                        seed0: 0x574B_5445_5354_0001,
                        search_rollouts: 16,
                        workers: 1,
                    },
                    &env.cards,
                    &env.drinks,
                    None,
                )
                .unwrap()
            };
            let w1 = probe(&weak, &[]);
            let w2 = probe(&weak, &[]);
            let s1 = probe(&strong, &strong_drinks);
            assert_eq!(w1.k.to_bits(), w2.k.to_bits(), "{idol}: calibration must be deterministic");
            assert!(
                s1.k > w1.k,
                "{idol}: strong upgraded deck (K={:.1}) should beat bare starter (K={:.1})",
                s1.k,
                w1.k
            );
            assert_eq!(w1.scores.len(), 4);
            assert_eq!(s1.scores.len(), 4);
        }
    }

    #[test]
    fn w18_direct_empirical_grading_and_missing_triggers_preserve_items() {
        let Some(env) = load_test_env() else { return };
        let ctx = DeckContext {
            cards: &env.cards,
            drinks: &env.drinks,
            items: &env.items,
            model: None,
        };
        let deck: Vec<String> = [
            "アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
            "表現の基本", "表現の基本", "深呼吸", "軽い足取り",
        ]
        .into_iter()
        .filter(|c| env.cards.contains_key(*c))
        .map(String::from)
        .collect();
        if deck.len() < 6 {
            return;
        }
        let obs = Observation {
            idol: "葛城リーリヤ【Agitato】".to_string(),
            week: 18,
            stats: StatMap::new(1200.0, 1200.0, 1200.0),
            before_midterm: None,
            midterm: Some(Midterm {
                midterm_score: 35000,
                midterm_rank: 1,
            }),
            growth_pct: None,
            challenge_items: vec![
                "メイクアップミラー".to_string(),
                "はつぼし手鏡（紫）".to_string(),
                "初星名刺ケース（橙）".to_string(),
            ],
            challenge_triggers: None,
            deck,
            drinks: Vec::new(),
            items: Vec::new(),
            stamina: Some(32),
            max_stamina: Some(36),
            extra_draw: 1,
            custom_rules: BTreeMap::new(),
            custom_instances: BTreeMap::new(),
            item_effects: Vec::new(),
        };
        let d1 = project_with_context(&env.master, &obs, Some(&ctx)).unwrap();
        let d2 = project_with_context(&env.master, &obs, Some(&ctx)).unwrap();
        assert_eq!(d1, d2, "W18 direct empirical forecast must be deterministic");
        assert_eq!(d1.n, 24 * 32, "24 empirical deals x 32 rival draws = 768");
        assert!(d1.assumptions.contains(&"direct_empirical_final"));
        assert!(d1.assumptions.contains(&"empirical_deal_spread"));
        assert!(d1.assumptions.contains(&"deck_calibrated_k"));
        assert!(
            d1.assumptions.contains(&"planner_rival_prior"),
            "missing challenge_triggers must fall back to planner_rival_prior without wiping items"
        );
        assert!(d1.p10 <= d1.mean && d1.mean <= d1.p90);
    }
}
