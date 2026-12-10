//! Pure-Rust Monte-Carlo CRN racing search, plan-fitted heuristic rollouts,
//! distilled-policy rollouts, choice-point expansion, spread/projection summaries,
//! and coupled-deal deck evaluation (mirrors `server/gk/exam/search.py` & `deckeval.py`).

use std::collections::{BTreeMap, HashMap};
use std::sync::Arc;
use std::time::{Duration, Instant};

use gk_rules::{Card, Effect, TurnType};
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;

use crate::distill::{DistillModel, DistillScratch, PoolVocabMap};
use crate::engine::{
    add_stage, apply, begin, choice_points, end_turn, legal_actions, new_state_with_pool,
    shuffle_pile,
};
use crate::pool::CardPool;
use crate::rng::{ExamRng, Rng};
use crate::state::{Action, ForcedChoice, OptionKey, PctKind, State};

pub const RACE_Z: f64 = 2.5;
pub const MAX_VARIANTS: usize = 24;

/// Calibration curve for `race` (`search.CALIBRATION["race"]`): `(fraction_turns_left, factor)`.
pub const CALIBRATION_RACE: [(f64, f64); 5] = [
    (0.0, 1.0),
    (0.125, 1.007),
    (0.375, 1.041),
    (0.625, 1.132),
    (0.875, 1.248),
];

/// Plan-fitted state evaluation weights (`search.WEIGHTS`).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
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
}

impl Default for PlanWeights {
    fn default() -> Self {
        Self::default_plan()
    }
}

impl PlanWeights {
    /// Default untuned weights (`WEIGHTS[""]`, also used for ロジック and アノマリー).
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
        }
    }

    /// Tuned センス weights (`WEIGHTS["センス"]`).
    pub const fn sense() -> Self {
        Self {
            imp: 1.0,
            focus: 8.1874,
            focus_h: 17,
            good: 63.4036,
            perfect: 15.3434,
            motivation: 0.6,
            mot_h: 6,
            genki: 0.2187,
            stamina: 0.15,
            fullpower: 1.0,
            good_focus: 0.42,
            boost: 0.5,
            low: 0.0,
            perfect_good: 0.0,
            timed: false,
        }
    }

    /// Timed センス weights (`WEIGHTS["センス-timed"]`).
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
        }
    }

    /// ロジック weights (matches `search.py` fallback to default).
    pub const fn logic() -> Self {
        Self::default_plan()
    }

    /// アノマリー weights (matches `search.py` fallback to default).
    pub const fn anomaly() -> Self {
        Self::default_plan()
    }

    /// Look up named weights preset (`""`, `"センス"`, `"センス-timed"`, `"ロジック"`, `"アノマリー"`).
    pub fn for_plan(plan: &str) -> Self {
        match plan {
            "センス" | "sense" => Self::sense(),
            "センス-timed" | "sense-timed" => Self::sense_timed(),
            "ロジック" | "logic" => Self::logic(),
            "アノマリー" | "anomaly" => Self::anomaly(),
            _ => Self::default_plan(),
        }
    }
}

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

/// Plan-fitted weights for `s` (`search.weights_for`).
pub fn weights_for(s: &State) -> PlanWeights {
    PlanWeights::for_plan(plan_of(s))
}

/// Heuristic state value with weights `w` (`search.value`).
#[inline]
pub fn value(s: &State, w: &PlanWeights) -> f64 {
    if w.timed {
        return value_timed(s, w);
    }
    let left = s.max_turns as i32 - s.turn as i32 + if s.turn_over { 0 } else { 1 };
    if left <= 0 || s.done {
        return s.score as f64;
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
    s.score as f64 + m * v
}

/// Schedule-aware heuristic state value (`search.value_timed`).
pub fn value_timed(s: &State, w: &PlanWeights) -> f64 {
    let start = if s.turn_over {
        s.turn
    } else {
        s.turn.saturating_sub(1)
    };
    let end = s.max_turns.min(s.mults.len());
    if start >= end || s.done {
        return s.score as f64;
    }
    let fut = &s.mults[start..end];
    let n = fut.len();
    let mut pre = SmallVec::<[f64; 32]>::with_capacity(n + 1);
    pre.push(0.0);
    for &x in fut {
        pre.push(pre[pre.len() - 1] + x);
    }
    let sum_k = |k: i32| -> f64 { pre[k.clamp(0, n as i32) as usize] };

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
        v += w.imp * imp_v;
    }
    let g = sum_k(s.good);
    v += w.focus * s.focus as f64 * sum_k(w.focus_h);
    v += w.good * g + w.perfect * sum_k(s.perfect);
    v += w.motivation * s.motivation as f64 * sum_k(w.mot_h);
    v += (w.genki * s.genki as f64 + w.stamina * s.stamina as f64 + w.fullpower * s.fullpower as f64)
        * pre[n]
        / n as f64;
    if w.good_focus != 0.0 {
        v += w.good_focus * g * s.focus as f64;
    }
    if w.boost != 0.0 {
        let mut bsum = 0.0;
        for entry in &s.pct {
            if entry.kind == PctKind::ScoreBoost {
                let t = match entry.turns {
                    Some(t) if t > 0 => t,
                    _ => n as i32,
                };
                bsum += entry.value * sum_k(t);
            }
        }
        if bsum != 0.0 {
            v += w.boost * bsum / 100.0 * (10.0 + s.focus as f64);
        }
    }
    if w.low != 0.0 {
        let deficit = (8 - s.stamina - s.genki).max(0) as f64;
        v += w.low * deficit * sum_k(4);
    }
    if w.perfect_good != 0.0 {
        v += w.perfect_good * sum_k(s.perfect.min(s.good)) * s.good.min(n as i32) as f64;
    }
    s.score as f64 + v
}

#[inline]
fn rng_unit_f64<R: ExamRng>(rng: &mut R) -> f64 {
    // 53-bit uniform float in [0.0, 1.0)
    ((rng.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
}

fn lookahead_depth2(c: &State, w: &PlanWeights, seed: u64) -> f64 {
    if !c.turn_over || c.done {
        return value(c, w);
    }
    let mut nxt = c.clone();
    let mut r = Rng::seed_from_u64(seed);
    end_turn(&mut nxt, &mut r);
    if nxt.done {
        return nxt.score as f64;
    }
    let mut best = f64::NEG_INFINITY;
    for b in legal_actions(&nxt) {
        let mut d = nxt.clone();
        apply(&mut d, b, &mut r);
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
    mut trace: Option<&mut Vec<i64>>,
) -> i64 {
    while !s.done {
        if s.turn_over {
            end_turn(s, rng);
            if let Some(tr) = trace.as_deref_mut() {
                tr.push(s.score);
            }
            continue;
        }
        let acts = legal_actions(s);
        if acts.len() == 1 || (eps > 0.0 && rng_unit_f64(rng) < eps) {
            let a = if acts.len() == 1 {
                acts[0]
            } else {
                acts[rng.gen_range(acts.len())]
            };
            apply(s, a, rng);
            s.chosen.clear();
            continue;
        }
        let seed = if depth > 1 { rng.next_u64() } else { 0 };
        let mut best_state: Option<State> = None;
        let mut best_v = f64::NEG_INFINITY;
        for a in acts {
            let mut c = s.clone();
            apply(&mut c, a, rng);
            c.chosen.clear();
            let v = if depth > 1 {
                lookahead_depth2(&c, w, seed)
            } else {
                value(&c, w)
            };
            if v > best_v {
                best_v = v;
                best_state = Some(c);
            }
        }
        if let Some(nxt) = best_state {
            *s = nxt;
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
    mut trace: Option<&mut Vec<i64>>,
) -> f64 {
    match policy {
        RolloutPolicy::Heuristic { weights, eps, depth } => {
            playout(s, rng, &weights, eps, depth, trace) as f64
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
            let mut ends = 0usize;
            while !s.done {
                if s.turn_over {
                    end_turn(s, rng);
                    ends += 1;
                    if let Some(tr) = trace.as_deref_mut() {
                        tr.push(s.score);
                    }
                    if horizon > 0 && ends >= horizon && !s.done {
                        return model.value_single(s, map, sc);
                    }
                    continue;
                }
                let acts = legal_actions(s);
                if acts.len() == 1 || (eps > 0.0 && rng_unit_f64(rng) < eps) {
                    let a = if acts.len() == 1 {
                        acts[0]
                    } else {
                        acts[rng.gen_range(acts.len())]
                    };
                    apply(s, a, rng);
                    s.chosen.clear();
                    continue;
                }
                let mut best_state: Option<State> = None;
                let mut best_v = f64::NEG_INFINITY;
                for a in acts {
                    let mut c = s.clone();
                    apply(&mut c, a, rng);
                    c.chosen.clear();
                    let v = model.value_single(&c, map, sc);
                    if v > best_v {
                        best_v = v;
                        best_state = Some(c);
                    }
                }
                if let Some(nxt) = best_state {
                    *s = nxt;
                }
            }
            s.score as f64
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
            let mut ends = 0usize;
            while !s.done {
                if s.turn_over {
                    end_turn(s, rng);
                    ends += 1;
                    if let Some(tr) = trace.as_deref_mut() {
                        tr.push(s.score);
                    }
                    if ends >= horizon && !s.done {
                        return model.value_single(s, map, sc);
                    }
                    continue;
                }
                let acts = legal_actions(s);
                if acts.len() == 1 {
                    apply(s, acts[0], rng);
                    continue;
                }
                let mut best_state: Option<State> = None;
                let mut best_v = f64::NEG_INFINITY;
                for a in acts {
                    let mut c = s.clone();
                    apply(&mut c, a, rng);
                    let v = value(&c, &weights);
                    if v > best_v {
                        best_v = v;
                        best_state = Some(c);
                    }
                }
                if let Some(nxt) = best_state {
                    *s = nxt;
                }
            }
            s.score as f64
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
}

impl Objective {
    pub fn as_str(self) -> &'static str {
        match self {
            Objective::Mean => "mean",
            Objective::Target(_) => "target",
            Objective::Upside => "upside",
            Objective::Safe => "safe",
        }
    }

    pub fn quantile(self) -> Option<f64> {
        match self {
            Objective::Upside => Some(0.9),
            Objective::Safe => Some(0.1),
            Objective::Mean | Objective::Target(_) => None,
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
            other => Err(format!(
                "unknown objective `{other}` (expected mean, target, upside, or safe)"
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
}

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
        }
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

#[derive(Clone)]
struct Candidate {
    action: Action,
    forced_keys: Vec<OptionKey>,
    forced_choices: Vec<ForcedChoice>,
}

struct WorkerPart {
    /// Per candidate index: `(anchored_mean, rollouts, hits, samples, traces)`.
    per_cand: Vec<(f64, usize, usize, Vec<f64>, Vec<Vec<i64>>)>,
    /// Per action index in `acts`: `(anchored_mean, rollouts, hits, top_cand_idx)`.
    per_action: Vec<(f64, usize, usize, Option<usize>)>,
    total_rollouts: usize,
}

fn race_worker(
    s: &State,
    acts: &[Action],
    cands: &[Candidate],
    policy: RolloutPolicy<'_>,
    deadline: Instant,
    max_rollouts: Option<usize>,
    solver_target: Option<f64>,
    z_eff: f64,
    zf: f64,
    min_rounds: usize,
    elim0: usize,
    collect_traces: bool,
    seed: u64,
) -> WorkerPart {
    let nc = cands.len();
    let mut vals: Vec<Vec<f64>> = vec![Vec::new(); nc];
    let mut traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    let mut util: Vec<Vec<f64>> = vec![Vec::new(); nc];
    let mut alive: Vec<usize> = (0..nc).collect();
    let mut rng = Rng::seed_from_u64(seed);
    let mut scratch = match policy {
        RolloutPolicy::Distilled { model, .. } | RolloutPolicy::Leaf { model, .. } => {
            Some(DistillScratch::new(model))
        }
        RolloutPolicy::Heuristic { .. } => None,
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
            }
        }
        let world_seed = rng.next_u64();
        for &ci in &alive {
            let cand = &cands[ci];
            let mut r = Rng::seed_from_u64(world_seed);
            let mut c = s.clone();
            shuffle_pile(&mut c, &mut r);
            if !cand.forced_choices.is_empty() {
                c.forced = cand.forced_choices.clone();
            }
            apply(&mut c, cand.action, &mut r);
            c.forced.clear();
            let mut tr = if collect_traces {
                Vec::with_capacity(s.turns_left())
            } else {
                Vec::new()
            };
            let v = playout_with_policy(
                &mut c,
                &mut r,
                policy,
                scratch.as_mut(),
                if collect_traces { Some(&mut tr) } else { None },
            );
            vals[ci].push(v);
            if collect_traces && !tr.is_empty() {
                traces[ci].push(tr);
            }
            let u = match solver_target {
                None => v,
                Some(t) => {
                    let hit = if v >= t { 1.0 } else { 0.0 };
                    hit + 1e-4 * v / t.max(1.0)
                }
            };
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
                        if m > 0.0 {
                            let mut sum_sq = 0.0;
                            for k in 0..n {
                                let diff = (ul[k] - up[k]) - m;
                                sum_sq += diff * diff;
                            }
                            let var = sum_sq / (n - 1) as f64;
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
            ma.total_cmp(&mb).then_with(|| na.cmp(&nb))
        })
        .unwrap_or(&0);

    let lv = &vals[lead];
    let lm = if !lv.is_empty() {
        lv.iter().sum::<f64>() / lv.len() as f64
    } else {
        s.score as f64
    };

    let mut cand_stats = Vec::with_capacity(nc);
    let mut min_mean = f64::INFINITY;
    for ci in 0..nc {
        let n = vals[ci].len();
        let m = if ci == lead || n == 0 {
            if n > 0 {
                vals[ci].iter().sum::<f64>() / n as f64
            } else {
                s.score as f64
            }
        } else {
            let paired = n.min(lv.len());
            let mut sum_d = 0.0;
            for k in 0..paired {
                sum_d += lv[k] - vals[ci][k];
            }
            (lm - sum_d / paired as f64).min(lm - 1e-6)
        };
        if m < min_mean {
            min_mean = m;
        }
        let hits = match solver_target {
            Some(t) => vals[ci].iter().filter(|&&v| v >= t).count(),
            None => 0,
        };
        cand_stats.push((m, n, hits));
    }

    let per_cand: Vec<(f64, usize, usize, Vec<f64>, Vec<Vec<i64>>)> = cand_stats
        .into_iter()
        .zip(vals.into_iter().zip(traces))
        .map(|((m, n, hits), (v, tr))| (m, n, hits, v, tr))
        .collect();

    let lead_action = cands[lead].action;
    let mut per_action = Vec::with_capacity(acts.len());
    for &a in acts {
        let mine: Vec<usize> = (0..nc).filter(|&ci| cands[ci].action == a).collect();
        if mine.is_empty() {
            per_action.push((min_mean - 1e-6, 0, 0, None));
            continue;
        }
        let top = if mine.contains(&lead) {
            lead
        } else {
            *mine
                .iter()
                .max_by(|&&i, &&j| per_cand[i].0.total_cmp(&per_cand[j].0))
                .unwrap()
        };
        let (m, n, hits, _, _) = &per_cand[top];
        per_action.push((*m, *n, *hits, Some(top)));
    }

    if solver_target.is_some() {
        if let Some(lead_ai) = acts.iter().position(|&a| a == lead_action) {
            let (_, ln, lhits, _) = per_action[lead_ai];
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
        let mean = s.score as f64;
        let p_reach = report_target.map(|_| 0.0);
        let obj_val = match cfg.objective {
            Objective::Mean => mean,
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
            });
        }
    }

    if cands.len() <= 1 {
        let a = cands.first().map(|c| c.action).unwrap_or(acts[0]);
        let mean = s.score as f64;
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

    let w = cfg.weights.unwrap_or_else(|| weights_for(s));
    let pool_map = model.map(|m| m.map_pool(&s.pool));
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

    let z_eff = if cfg.objective.quantile().is_some() {
        1e9
    } else {
        cfg.z
    };
    let solver_target = match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    };

    let workers = cfg.workers.max(1);
    let deadline = Instant::now() + Duration::from_secs_f64(cfg.budget_s.max(0.0));

    let parts: Vec<WorkerPart> = if workers == 1 {
        vec![race_worker(
            s,
            &acts,
            &cands,
            policy,
            deadline,
            cfg.max_rollouts,
            solver_target,
            z_eff,
            cfg.zf,
            cfg.min_rounds,
            cfg.elim0,
            cfg.collect_traces,
            cfg.seed,
        )]
    } else {
        let mut master = Rng::seed_from_u64(cfg.seed);
        let worker_seeds: Vec<u64> = (0..workers).map(|_| master.next_u64()).collect();
        let per_worker_cap = cfg.max_rollouts.map(|cap| cap.div_ceil(workers));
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
                        deadline,
                        per_worker_cap,
                        solver_target,
                        z_eff,
                        cfg.zf,
                        cfg.min_rounds,
                        cfg.elim0,
                        cfg.collect_traces,
                        wseed,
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
    let mut cand_traces: Vec<Vec<Vec<i64>>> = vec![Vec::new(); nc];
    for ci in 0..nc {
        let mut sum_mn = 0.0;
        let mut sum_n = 0usize;
        let mut all_samples = Vec::new();
        let mut all_traces = Vec::new();
        let first_m = parts[0].per_cand[ci].0;
        for part in &parts {
            let (m, n, _, ref sm, ref tr) = part.per_cand[ci];
            sum_mn += m * n as f64;
            sum_n += n;
            all_samples.extend_from_slice(sm);
            all_traces.extend(tr.iter().cloned());
        }
        let mean = if sum_n > 0 {
            sum_mn / sum_n as f64
        } else {
            first_m
        };
        let obj_val = variant_objective_value(mean, sum_n, &all_samples, cfg.objective);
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
    for (ai, &a) in acts.iter().enumerate() {
        let mut sum_mn = 0.0;
        let mut sum_n = 0usize;
        let mut sum_hits = 0usize;
        let mut all_samples = Vec::new();
        let mut all_traces = Vec::new();
        let first_m = parts[0].per_action[ai].0;
        for part in &parts {
            let (m, n, hits, top_opt) = part.per_action[ai];
            sum_mn += m * n as f64;
            sum_n += n;
            sum_hits += hits;
            if let Some(ci) = top_opt {
                all_samples.extend_from_slice(&part.per_cand[ci].3);
                all_traces.extend(part.per_cand[ci].4.iter().cloned());
            }
        }
        let mut mean = if sum_n > 0 {
            sum_mn / sum_n as f64
        } else {
            first_m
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
            Objective::Mean => mean,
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
        let w = cfg.weights.unwrap_or_else(|| weights_for(s));
        let pool_map = model.map(|m| m.map_pool(&s.pool));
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

// ───────────────────────────── coupled-deal deck evaluation ─────────────────────────────

#[inline]
fn splitmix64(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e3779b97f4a7c15);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d049bb133111eb);
    x ^ (x >> 31)
}

#[inline]
fn hash_card_key(seed: u64, cycle: u64, base_name: &str, copy_num: u32) -> u64 {
    // FNV-1a 64-bit mixed through SplitMix64 (fast, deterministic, zero allocation)
    let mut h = 0xcbf29ce484222325u64 ^ splitmix64(seed) ^ splitmix64(cycle.wrapping_mul(0x517cc1b727220a95));
    for &b in base_name.as_bytes() {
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
    cycle: u64,
    coupled: bool,
    /// Per card instance id in starting deck: `(base_name_without_plus, copy_num)`.
    ident: Vec<(String, u32)>,
}

impl KeyedRng {
    pub fn from_pool_ids(
        seed: u64,
        pool: &CardPool,
        deck_ids: &[crate::pool::CardId],
        coupled: bool,
    ) -> Self {
        let mut counts: HashMap<&str, u32> = HashMap::with_capacity(deck_ids.len());
        let mut ident = Vec::with_capacity(deck_ids.len());
        for &cid in deck_ids {
            let base = pool.get(cid).name.trim_end_matches('+');
            let cnt = counts.entry(base).or_insert(0);
            *cnt += 1;
            ident.push((base.to_string(), *cnt));
        }
        Self {
            inner: Rng::seed_from_u64(splitmix64(seed ^ 0x706c61795f6b6579)),
            salt: seed,
            cycle: 0,
            coupled,
            ident,
        }
    }

    pub fn new(seed: u64, cards: &[Card]) -> Self {
        let mut counts: HashMap<&str, u32> = HashMap::with_capacity(cards.len());
        let mut ident = Vec::with_capacity(cards.len());
        for c in cards {
            let base = c.name.trim_end_matches('+');
            let cnt = counts.entry(base).or_insert(0);
            *cnt += 1;
            ident.push((base.to_string(), *cnt));
        }
        Self {
            inner: Rng::seed_from_u64(splitmix64(seed ^ 0x706c61795f6b6579)),
            salt: seed,
            cycle: 0,
            coupled: true,
            ident,
        }
    }

    pub fn sort_key(&self, cycle: u64, inst: usize) -> u64 {
        if let Some((ref base, copy_num)) = self.ident.get(inst) {
            hash_card_key(self.salt, cycle, base, *copy_num)
        } else {
            splitmix64(self.salt ^ (cycle << 32) ^ (inst as u64))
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
        pile.sort_by_key(|&inst| self.sort_key(cyc, inst));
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

fn draw_seeded_turns(tc: [usize; 3], mult_by_type: [f64; 3], seed: u64) -> (Vec<f64>, Vec<TurnType>) {
    const KINDS: [TurnType; 3] = [TurnType::Vo, TurnType::Da, TurnType::Vi];
    let mut order = [0usize, 1, 2];
    order.sort_by(|&a, &b| {
        mult_by_type[b]
            .total_cmp(&mult_by_type[a])
            .then_with(|| a.cmp(&b))
    });
    let total = tc[0] + tc[1] + tc[2];
    let mut pool = Vec::with_capacity(total);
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
    let turn_types: Vec<TurnType> = pool.iter().map(|&idx| KINDS[idx]).collect();
    let mults: Vec<f64> = pool.iter().map(|&idx| mult_by_type[idx]).collect();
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
    let drawn = stage
        .type_counts
        .map(|tc| draw_seeded_turns(tc, stage.mult_by_type, seed));
    let (mults_slice, turn_types_slice): (&[f64], &[TurnType]) = match drawn.as_ref() {
        Some((m, tt)) => (m.as_slice(), tt.as_slice()),
        None => (stage.mults.as_slice(), stage.turn_types.as_slice()),
    };
    let mut init_rng = Rng::seed_from_u64(if coupled { 0 } else { seed });
    let mut s = new_state_with_pool(
        Arc::clone(&pool),
        deck_ids,
        mults_slice,
        stage.stamina,
        &mut init_rng,
        stage.max_stamina,
        false,
    );
    let mut keyed_rng = KeyedRng::from_pool_ids(seed, &pool, deck_ids, coupled);
    if coupled {
        let mut innate: SmallVec<[usize; 8]> = SmallVec::new();
        let mut rest: SmallVec<[usize; 32]> = SmallVec::new();
        for i in 0..s.cards.len() {
            if s.card(i).start_in_hand {
                innate.push(i);
            } else {
                rest.push(i);
            }
        }
        rest.sort_by_key(|&i| keyed_rng.sort_key(0, i));
        innate.sort_by_key(|&i| keyed_rng.sort_key(0, i));
        s.deck.clear();
        s.deck.extend(rest);
        s.deck.extend(innate);
    }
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
    if coupled {
        begin(&mut s, &mut keyed_rng);
    } else {
        begin(&mut s, &mut init_rng);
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
    let pool_map = model.map(|m| m.map_pool(&pool));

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
            let policy = match (model, pool_map.as_ref()) {
                (Some(m), Some(map)) => RolloutPolicy::Distilled {
                    model: m,
                    map,
                    eps: 0.0,
                    horizon: 0,
                },
                _ => RolloutPolicy::Heuristic {
                    weights: weights_for(&s),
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

    let workers = workers.max(1).min(decks.len());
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
