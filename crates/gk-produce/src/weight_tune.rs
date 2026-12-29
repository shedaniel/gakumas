//! Plan-generic per-loadout SPSA weight auto-tuning core (`weight_tune.rs`).
//!
//! Pure-Rust, `wasm32`-clean domain logic with zero hardcoded idol or card names and
//! zero global override mutexes: candidate [`PlanWeights`] are passed directly via
//! [`crate::sim::ProduceSimConfig::plan_weights`] and [`gk_exam::SearchConfig::weights`].

use gk_exam::{BattlePolicyMode, PlanWeights};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use thiserror::Error;

use crate::pick::paired_stats;

/// Minimum positive magnitude floor for log-space parameter transforms.
const LOG_MAG_FLOOR: f64 = 1e-6;

/// Errors returned by [`crate::weight_tune`].
#[derive(Debug, Error)]
pub enum WeightTuneError {
    #[error("unsupported produce plan for weight tuning: `{0}` (expected センス, ロジック, or アノマリー)")]
    UnsupportedPlan(String),
    #[error("parameter vector dimension mismatch: expected {expected}, got {actual}")]
    DimensionMismatch { expected: usize, actual: usize },
    #[error("non-finite parameter value at index {index}: {value}")]
    NonFiniteParam { index: usize, value: f64 },
    #[error("invalid shrink alpha `{0}` (expected finite value in [0.0, 1.0])")]
    InvalidShrinkAlpha(f64),
    #[error("invalid weight-tuner configuration: {0}")]
    InvalidConfig(String),
    #[error("loadout JSON merge failed: {0}")]
    Json(String),
}

/// One tunable continuous scalar parameter on [`PlanWeights`].
#[derive(Debug, Clone, Copy)]
pub struct WeightParam {
    pub name: &'static str,
    pub is_neg: bool,
    pub get: fn(&PlanWeights) -> f64,
    pub set: fn(&mut PlanWeights, f64),
}

/// 24 tunable scalar parameters for `"センス"` (matching `tune_sense_weights.rs`).
pub const SENSE_PARAMS: &[WeightParam] = &[
    WeightParam { name: "focus", is_neg: false, get: |w| w.focus, set: |w, v| w.focus = v },
    WeightParam { name: "good", is_neg: false, get: |w| w.good, set: |w, v| w.good = v },
    WeightParam { name: "perfect", is_neg: false, get: |w| w.perfect, set: |w, v| w.perfect = v },
    WeightParam { name: "good_focus", is_neg: false, get: |w| w.good_focus, set: |w, v| w.good_focus = v },
    WeightParam { name: "perfect_good", is_neg: false, get: |w| w.perfect_good, set: |w, v| w.perfect_good = v },
    WeightParam { name: "good_excess", is_neg: false, get: |w| w.good_excess, set: |w, v| w.good_excess = v },
    WeightParam { name: "boost", is_neg: false, get: |w| w.boost, set: |w, v| w.boost = v },
    WeightParam { name: "stamina", is_neg: false, get: |w| w.stamina, set: |w, v| w.stamina = v },
    WeightParam { name: "low", is_neg: true, get: |w| w.low, set: |w, v| w.low = v },
    WeightParam { name: "play", is_neg: false, get: |w| w.play, set: |w, v| w.play = v },
    WeightParam { name: "turn_val", is_neg: false, get: |w| w.turn_val, set: |w, v| w.turn_val = v },
    WeightParam { name: "buff", is_neg: false, get: |w| w.buff, set: |w, v| w.buff = v },
    WeightParam { name: "trig", is_neg: false, get: |w| w.trig, set: |w, v| w.trig = v },
    WeightParam { name: "delayed", is_neg: false, get: |w| w.delayed, set: |w, v| w.delayed = v },
    WeightParam { name: "trouble", is_neg: false, get: |w| w.trouble, set: |w, v| w.trouble = v },
    WeightParam { name: "genki", is_neg: false, get: |w| w.genki, set: |w, v| w.genki = v },
    WeightParam { name: "debuff", is_neg: false, get: |w| w.debuff, set: |w, v| w.debuff = v },
    WeightParam { name: "trig_extra_play", is_neg: false, get: |w| w.trig_extra_play, set: |w, v| w.trig_extra_play = v },
    WeightParam { name: "trig_draw", is_neg: false, get: |w| w.trig_draw, set: |w, v| w.trig_draw = v },
    WeightParam { name: "delayed_extra_play", is_neg: false, get: |w| w.delayed_extra_play, set: |w, v| w.delayed_extra_play = v },
    WeightParam { name: "delayed_gain_good", is_neg: false, get: |w| w.delayed_gain_good, set: |w, v| w.delayed_gain_good = v },
    WeightParam { name: "pct_add_good", is_neg: false, get: |w| w.pct_add_good, set: |w, v| w.pct_add_good = v },
    WeightParam { name: "pct_gain_good", is_neg: false, get: |w| w.pct_gain_good, set: |w, v| w.pct_gain_good = v },
    WeightParam { name: "pct_boost_sense", is_neg: false, get: |w| w.pct_boost_sense, set: |w, v| w.pct_boost_sense = v },
];

/// 16 tunable scalar parameters for `"ロジック"` (matching `tune_logic_weights.rs`).
pub const LOGIC_PARAMS: &[WeightParam] = &[
    WeightParam { name: "imp", is_neg: false, get: |w| w.imp, set: |w, v| w.imp = v },
    WeightParam { name: "imp_finisher", is_neg: false, get: |w| w.imp_finisher, set: |w, v| w.imp_finisher = v },
    WeightParam { name: "imp_rate", is_neg: false, get: |w| w.imp_rate, set: |w, v| w.imp_rate = v },
    WeightParam { name: "motivation", is_neg: false, get: |w| w.motivation, set: |w, v| w.motivation = v },
    WeightParam { name: "mot_genki", is_neg: false, get: |w| w.mot_genki, set: |w, v| w.mot_genki = v },
    WeightParam { name: "genki", is_neg: false, get: |w| w.genki, set: |w, v| w.genki = v },
    WeightParam { name: "finisher", is_neg: false, get: |w| w.finisher, set: |w, v| w.finisher = v },
    WeightParam { name: "stamina", is_neg: false, get: |w| w.stamina, set: |w, v| w.stamina = v },
    WeightParam { name: "play", is_neg: false, get: |w| w.play, set: |w, v| w.play = v },
    WeightParam { name: "turn_val", is_neg: false, get: |w| w.turn_val, set: |w, v| w.turn_val = v },
    WeightParam { name: "buff", is_neg: false, get: |w| w.buff, set: |w, v| w.buff = v },
    WeightParam { name: "trig", is_neg: false, get: |w| w.trig, set: |w, v| w.trig = v },
    WeightParam { name: "delayed", is_neg: false, get: |w| w.delayed, set: |w, v| w.delayed = v },
    WeightParam { name: "debuff", is_neg: false, get: |w| w.debuff, set: |w, v| w.debuff = v },
    WeightParam { name: "trouble", is_neg: false, get: |w| w.trouble, set: |w, v| w.trouble = v },
    WeightParam { name: "no_genki", is_neg: false, get: |w| w.no_genki, set: |w, v| w.no_genki = v },
];

/// 8 active positive scalar parameters for `"アノマリー"` (`PlanWeights::anomaly()`).
pub const ANOMALY_PARAMS: &[WeightParam] = &[
    WeightParam { name: "fullpower", is_neg: false, get: |w| w.fullpower, set: |w, v| w.fullpower = v },
    WeightParam { name: "stamina", is_neg: false, get: |w| w.stamina, set: |w, v| w.stamina = v },
    WeightParam { name: "genki", is_neg: false, get: |w| w.genki, set: |w, v| w.genki = v },
    WeightParam { name: "focus", is_neg: false, get: |w| w.focus, set: |w, v| w.focus = v },
    WeightParam { name: "good", is_neg: false, get: |w| w.good, set: |w, v| w.good = v },
    WeightParam { name: "perfect", is_neg: false, get: |w| w.perfect, set: |w, v| w.perfect = v },
    WeightParam { name: "motivation", is_neg: false, get: |w| w.motivation, set: |w, v| w.motivation = v },
    WeightParam { name: "imp", is_neg: false, get: |w| w.imp, set: |w, v| w.imp = v },
];

/// Normalize a supported plan name, failing closed on any unknown plan.
pub fn canonical_plan(plan: &str) -> Result<&'static str, WeightTuneError> {
    match plan.trim() {
        "センス" | "sense" => Ok("センス"),
        "ロジック" | "logic" => Ok("ロジック"),
        "アノマリー" | "anomaly" => Ok("アノマリー"),
        other => Err(WeightTuneError::UnsupportedPlan(other.to_string())),
    }
}

/// Look up the tunable scalar parameter table for `plan`, failing closed on unsupported plans.
pub fn plan_params(plan: &str) -> Result<&'static [WeightParam], WeightTuneError> {
    match canonical_plan(plan)? {
        "センス" => Ok(SENSE_PARAMS),
        "ロジック" => Ok(LOGIC_PARAMS),
        "アノマリー" => Ok(ANOMALY_PARAMS),
        other => Err(WeightTuneError::UnsupportedPlan(other.to_string())),
    }
}

/// Canonical untuned baseline [`PlanWeights`] for `plan` (bypasses any global override mutexes).
pub fn baseline_weights(plan: &str) -> Result<PlanWeights, WeightTuneError> {
    match canonical_plan(plan)? {
        "センス" => Ok(PlanWeights::sense()),
        "ロジック" => Ok(PlanWeights::logic()),
        "アノマリー" => Ok(PlanWeights::anomaly()),
        other => Err(WeightTuneError::UnsupportedPlan(other.to_string())),
    }
}

/// Convert `w`'s active scalar parameters for `plan` into log-space `theta`.
pub fn to_vec(plan: &str, w: &PlanWeights) -> Result<Vec<f64>, WeightTuneError> {
    let params = plan_params(plan)?;
    let mut theta = Vec::with_capacity(params.len());
    for (idx, p) in params.iter().enumerate() {
        let v = (p.get)(w);
        if !v.is_finite() {
            return Err(WeightTuneError::NonFiniteParam {
                index: idx,
                value: v,
            });
        }
        let mag = if p.is_neg {
            (-v).max(LOG_MAG_FLOOR)
        } else {
            v.max(LOG_MAG_FLOOR)
        };
        theta.push(mag.ln());
    }
    Ok(theta)
}

/// Reconstruct [`PlanWeights`] from `base` and log-space vector `theta`.
pub fn from_vec(
    plan: &str,
    base: &PlanWeights,
    theta: &[f64],
) -> Result<PlanWeights, WeightTuneError> {
    let params = plan_params(plan)?;
    if theta.len() != params.len() {
        return Err(WeightTuneError::DimensionMismatch {
            expected: params.len(),
            actual: theta.len(),
        });
    }
    let mut w = *base;
    for (idx, (p, &th)) in params.iter().zip(theta.iter()).enumerate() {
        if !th.is_finite() {
            return Err(WeightTuneError::NonFiniteParam {
                index: idx,
                value: th,
            });
        }
        let mag = th.exp();
        if !mag.is_finite() {
            return Err(WeightTuneError::NonFiniteParam {
                index: idx,
                value: mag,
            });
        }
        let val = if p.is_neg { -mag } else { mag };
        (p.set)(&mut w, val);
    }
    Ok(w)
}

#[inline]
fn round4(v: f64) -> f64 {
    (v * 10_000.0).round() / 10_000.0
}

/// Round all active scalar parameters of `w` for `plan` to 4 decimal places.
pub fn round_weights(plan: &str, mut w: PlanWeights) -> Result<PlanWeights, WeightTuneError> {
    let params = plan_params(plan)?;
    for p in params {
        let v = round4((p.get)(&w));
        (p.set)(&mut w, v);
    }
    Ok(w)
}

/// Geometric (log-space) shrinkage between `base` (`alpha = 0`) and `cand` (`alpha = 1`).
pub fn shrink_log_space(
    plan: &str,
    base: &PlanWeights,
    cand: &PlanWeights,
    alpha: f64,
) -> Result<PlanWeights, WeightTuneError> {
    if !alpha.is_finite() || !(0.0..=1.0).contains(&alpha) {
        return Err(WeightTuneError::InvalidShrinkAlpha(alpha));
    }
    let th_base = to_vec(plan, base)?;
    let th_cand = to_vec(plan, cand)?;
    let th_mix: Vec<f64> = th_base
        .iter()
        .zip(th_cand.iter())
        .map(|(&b, &c)| b * (1.0 - alpha) + c * alpha)
        .collect();
    let mixed = from_vec(plan, base, &th_mix)?;
    round_weights(plan, mixed)
}

/// Deterministic SplitMix64 PRNG for SPSA Rademacher perturbations.
#[derive(Debug, Clone)]
pub struct SplitMix64(u64);

impl SplitMix64 {
    pub const fn new(seed: u64) -> Self {
        Self(seed)
    }

    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        z ^ (z >> 31)
    }

    pub fn rademacher(&mut self) -> f64 {
        if (self.next_u64() & 1) == 0 {
            -1.0
        } else {
            1.0
        }
    }
}

/// Hyperparameters for log-space SPSA optimization.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct SpsaConfig {
    pub iters: usize,
    pub c0: f64,
    pub a0: f64,
    pub alpha: f64,
    pub gamma: f64,
    pub max_log_shift: f64,
    pub max_step: f64,
    pub eval_scale: f64,
    pub spsa_seed: u64,
}

impl Default for SpsaConfig {
    fn default() -> Self {
        Self {
            iters: 30,
            c0: 0.14,
            a0: 0.14,
            alpha: 0.602,
            gamma: 0.101,
            max_log_shift: 0.85,
            max_step: 0.10,
            eval_scale: 2.0,
            spsa_seed: 51_001,
        }
    }
}

/// One SPSA perturbation pair `(w_plus, w_minus)` for iteration `iter` (1-indexed).
#[derive(Debug, Clone)]
pub struct SpsaStep {
    pub iter: usize,
    pub c_k: f64,
    pub a_k: f64,
    pub delta: Vec<f64>,
    pub w_plus: PlanWeights,
    pub w_minus: PlanWeights,
}

/// Log-space SPSA optimizer with box bounds around baseline and Polyak-Ruppert averaging.
#[derive(Debug, Clone)]
pub struct SpsaOptimizer {
    plan: &'static str,
    base_weights: PlanWeights,
    theta0: Vec<f64>,
    theta: Vec<f64>,
    theta_sum: Vec<f64>,
    avg_count: usize,
    avg_start: usize,
    iter: usize,
    big_a: f64,
    cfg: SpsaConfig,
    rng: SplitMix64,
}

impl SpsaOptimizer {
    /// Create a new log-space SPSA optimizer for `plan`, optionally warm-starting from
    /// `init_weights` (falling back to [`baseline_weights`]).
    pub fn new(
        plan: &str,
        init_weights: Option<PlanWeights>,
        cfg: SpsaConfig,
    ) -> Result<Self, WeightTuneError> {
        let canon = canonical_plan(plan)?;
        if !cfg.c0.is_finite() || cfg.c0 <= 0.0 {
            return Err(WeightTuneError::InvalidConfig(format!("c0 must be > 0, got {}", cfg.c0)));
        }
        if !cfg.a0.is_finite() || cfg.a0 <= 0.0 {
            return Err(WeightTuneError::InvalidConfig(format!("a0 must be > 0, got {}", cfg.a0)));
        }
        if !cfg.max_log_shift.is_finite() || cfg.max_log_shift <= 0.0 {
            return Err(WeightTuneError::InvalidConfig(format!(
                "max_log_shift must be > 0, got {}",
                cfg.max_log_shift
            )));
        }
        if !cfg.max_step.is_finite() || cfg.max_step <= 0.0 {
            return Err(WeightTuneError::InvalidConfig(format!(
                "max_step must be > 0, got {}",
                cfg.max_step
            )));
        }
        if !cfg.eval_scale.is_finite() || cfg.eval_scale <= 0.0 {
            return Err(WeightTuneError::InvalidConfig(format!(
                "eval_scale must be > 0, got {}",
                cfg.eval_scale
            )));
        }
        let base_weights = baseline_weights(canon)?;
        let theta0 = to_vec(canon, &base_weights)?;
        let init = init_weights.unwrap_or(base_weights);
        let theta = to_vec(canon, &init)?;
        let dims = theta0.len();
        let big_a = (0.1 * cfg.iters as f64).max(1.0);
        let avg_start = cfg.iters / 3;
        Ok(Self {
            plan: canon,
            base_weights,
            theta0,
            theta,
            theta_sum: vec![0.0; dims],
            avg_count: 0,
            avg_start,
            iter: 0,
            big_a,
            rng: SplitMix64::new(cfg.spsa_seed),
            cfg,
        })
    }

    pub fn plan(&self) -> &'static str {
        self.plan
    }

    pub fn base_weights(&self) -> PlanWeights {
        self.base_weights
    }

    pub fn dims(&self) -> usize {
        self.theta.len()
    }

    /// Generate the next Rademacher perturbation pair `(w_plus, w_minus)`.
    pub fn next_perturbation(&mut self) -> SpsaStep {
        let k = self.iter;
        let kf = (k + 1) as f64;
        let c_k = self.cfg.c0 / kf.powf(self.cfg.gamma);
        let a_k = self.cfg.a0 / (kf + self.big_a).powf(self.cfg.alpha);
        let delta: Vec<f64> = (0..self.theta.len()).map(|_| self.rng.rademacher()).collect();
        let shift = self.cfg.max_log_shift;
        let theta_plus: Vec<f64> = self
            .theta
            .iter()
            .enumerate()
            .map(|(j, &th)| (th + c_k * delta[j]).clamp(self.theta0[j] - shift, self.theta0[j] + shift))
            .collect();
        let theta_minus: Vec<f64> = self
            .theta
            .iter()
            .enumerate()
            .map(|(j, &th)| (th - c_k * delta[j]).clamp(self.theta0[j] - shift, self.theta0[j] + shift))
            .collect();
        let w_plus = from_vec(self.plan, &self.base_weights, &theta_plus)
            .expect("clamped theta_plus is always valid");
        let w_minus = from_vec(self.plan, &self.base_weights, &theta_minus)
            .expect("clamped theta_minus is always valid");
        SpsaStep {
            iter: k + 1,
            c_k,
            a_k,
            delta,
            w_plus,
            w_minus,
        }
    }

    /// Apply the paired SPSA gradient estimate from `(y_plus, y_minus)` and update Polyak-Ruppert state.
    pub fn apply_update(&mut self, step: &SpsaStep, y_plus: f64, y_minus: f64) -> f64 {
        let dy = y_plus - y_minus;
        let g_norm = (dy / self.cfg.eval_scale) / (2.0 * step.c_k);
        let shift = self.cfg.max_log_shift;
        for j in 0..self.theta.len() {
            let step_j = (step.a_k * g_norm * step.delta[j]).clamp(-self.cfg.max_step, self.cfg.max_step);
            self.theta[j] = (self.theta[j] + step_j).clamp(self.theta0[j] - shift, self.theta0[j] + shift);
        }
        if self.iter >= self.avg_start {
            for j in 0..self.theta.len() {
                self.theta_sum[j] += self.theta[j];
            }
            self.avg_count += 1;
        }
        self.iter += 1;
        dy
    }

    /// Current iterate converted back to rounded [`PlanWeights`].
    pub fn current_weights(&self) -> PlanWeights {
        let w = from_vec(self.plan, &self.base_weights, &self.theta)
            .expect("internal theta is always valid");
        round_weights(self.plan, w).expect("valid plan")
    }

    /// Polyak-Ruppert averaged weights once at least 3 post-burn-in iterates are accumulated.
    pub fn polyak_weights(&self) -> Option<PlanWeights> {
        if self.avg_count < 3 {
            return None;
        }
        let avg: Vec<f64> = self
            .theta_sum
            .iter()
            .map(|&s| s / self.avg_count as f64)
            .collect();
        let w = from_vec(self.plan, &self.base_weights, &avg)
            .expect("internal polyak theta is always valid");
        Some(round_weights(self.plan, w).expect("valid plan"))
    }
}

/// Geometric mean percentage gain of `cand` over `base` (`+1000` shift for numerical safety).
pub fn geom_pct_gain(cand: &[f64], base: &[f64]) -> f64 {
    let n = cand.len().min(base.len());
    if n == 0 {
        return 0.0;
    }
    let sum: f64 = (0..n)
        .map(|i| ((cand[i].max(0.0) + 1000.0) / (base[i].max(0.0) + 1000.0)).ln())
        .sum();
    100.0 * sum / n as f64
}

/// Ensure training and held-out validation seed ranges are non-empty and strictly disjoint.
pub fn validate_disjoint_seed_ranges(
    train_seed0: u64,
    train_count: usize,
    val_seed0: u64,
    val_count: usize,
) -> Result<(), WeightTuneError> {
    if train_count == 0 {
        return Err(WeightTuneError::InvalidConfig(
            "train_seeds must be >= 1".to_string(),
        ));
    }
    if val_count == 0 {
        return Err(WeightTuneError::InvalidConfig(
            "val_seeds must be >= 1".to_string(),
        ));
    }
    let train_end = train_seed0
        .checked_add(train_count as u64)
        .ok_or_else(|| WeightTuneError::InvalidConfig("train seed range overflow".to_string()))?;
    let val_end = val_seed0
        .checked_add(val_count as u64)
        .ok_or_else(|| WeightTuneError::InvalidConfig("val seed range overflow".to_string()))?;
    let disjoint = train_end <= val_seed0 || val_end <= train_seed0;
    if !disjoint {
        return Err(WeightTuneError::InvalidConfig(format!(
            "training seeds [{train_seed0}..{train_end}) and validation seeds [{val_seed0}..{val_end}) must be disjoint"
        )));
    }
    Ok(())
}

/// Configuration for the strict held-out CRN promotion gate.
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct CrnGateConfig {
    /// Minimum `mean_delta / se` threshold required for promotion (default `1.0`).
    pub min_se_ratio: f64,
}

impl Default for CrnGateConfig {
    fn default() -> Self {
        Self { min_se_ratio: 1.0 }
    }
}

/// Paired held-out CRN comparison summary and promotion decision.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CrnGateResult {
    pub n: usize,
    pub base_mean: f64,
    pub cand_mean: f64,
    pub mean_delta: f64,
    pub se: f64,
    pub t_stat: f64,
    pub wins: usize,
    pub losses: usize,
    pub ties: usize,
    pub min_se_ratio: f64,
    pub passed: bool,
}

/// Evaluate paired held-out CRN scores (`cand` vs `base`) against `cfg`.
///
/// Fails closed (`passed = false`) when `n == 0`, `min_se_ratio` is invalid/negative,
/// `mean_delta <= 0`, or `mean_delta <= min_se_ratio * se`.
pub fn evaluate_crn_gate(cand: &[f64], base: &[f64], cfg: CrnGateConfig) -> CrnGateResult {
    let n = cand.len().min(base.len());
    if n == 0 {
        return CrnGateResult {
            n: 0,
            base_mean: 0.0,
            cand_mean: 0.0,
            mean_delta: 0.0,
            se: 0.0,
            t_stat: 0.0,
            wins: 0,
            losses: 0,
            ties: 0,
            min_se_ratio: cfg.min_se_ratio,
            passed: false,
        };
    }
    let (cand_mean, mean_delta, _win_rate, se) = paired_stats(&cand[..n], &base[..n]);
    let base_mean = base[..n].iter().sum::<f64>() / n as f64;
    let (mut wins, mut losses, mut ties) = (0usize, 0usize, 0usize);
    for i in 0..n {
        let d = cand[i] - base[i];
        if d > 1e-9 {
            wins += 1;
        } else if d < -1e-9 {
            losses += 1;
        } else {
            ties += 1;
        }
    }
    let t_stat = if se > 1e-12 { mean_delta / se } else { 0.0 };
    let ratio_ok = cfg.min_se_ratio.is_finite() && cfg.min_se_ratio >= 0.0;
    let passed = ratio_ok
        && mean_delta.is_finite()
        && se.is_finite()
        && mean_delta > 0.0
        && mean_delta > cfg.min_se_ratio * se;
    CrnGateResult {
        n,
        base_mean,
        cand_mean,
        mean_delta,
        se,
        t_stat,
        wins,
        losses,
        ties,
        min_se_ratio: cfg.min_se_ratio,
        passed,
    }
}

/// Merge `plan_weights` (and optional `battle_policy`) into an existing saved loadout JSON
/// document, preserving all existing top-level keys (e.g. `SearchReport` metadata).
pub fn merge_loadout_json(
    raw_json: &str,
    plan_weights: &PlanWeights,
    battle_policy: Option<BattlePolicyMode>,
) -> Result<String, WeightTuneError> {
    let mut doc: Value =
        serde_json::from_str(raw_json).map_err(|e| WeightTuneError::Json(e.to_string()))?;
    let obj = doc.as_object_mut().ok_or_else(|| {
        WeightTuneError::Json("loadout JSON root must be an object".to_string())
    })?;
    let pw_val =
        serde_json::to_value(plan_weights).map_err(|e| WeightTuneError::Json(e.to_string()))?;
    obj.insert("plan_weights".to_string(), pw_val);
    if let Some(bp) = battle_policy {
        let bp_val = serde_json::to_value(bp).map_err(|e| WeightTuneError::Json(e.to_string()))?;
        obj.insert("battle_policy".to_string(), bp_val);
    }
    let mut out =
        serde_json::to_string_pretty(&doc).map_err(|e| WeightTuneError::Json(e.to_string()))?;
    out.push('\n');
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn assert_weights_close(plan: &str, a: &PlanWeights, b: &PlanWeights, tol: f64) {
        let params = plan_params(plan).unwrap();
        for p in params {
            let va = (p.get)(a);
            let vb = (p.get)(b);
            assert!(
                (va - vb).abs() <= tol,
                "plan={plan} param={} mismatch: {va} vs {vb}",
                p.name
            );
        }
        assert_eq!(a.timed, b.timed);
        assert_eq!(a.focus_h, b.focus_h);
        assert_eq!(a.mot_h, b.mot_h);
    }

    #[test]
    fn roundtrip_sense_logic_anomaly_params() {
        for (plan, expected_dims) in [
            ("センス", 24usize),
            ("ロジック", 16usize),
            ("アノマリー", 8usize),
        ] {
            let base = baseline_weights(plan).unwrap();
            let theta = to_vec(plan, &base).unwrap();
            assert_eq!(theta.len(), expected_dims, "plan={plan}");
            let restored = from_vec(plan, &base, &theta).unwrap();
            assert_weights_close(plan, &base, &restored, 1e-12);
        }
    }

    #[test]
    fn shrink_log_space_interpolates_geometrically() {
        let base = baseline_weights("センス").unwrap();
        let mut cand = base;
        cand.focus = base.focus * 4.0;
        cand.low = base.low * 4.0; // negative field stays negative

        let half = shrink_log_space("センス", &base, &cand, 0.5).unwrap();
        assert!(
            (half.focus - round4(base.focus * 2.0)).abs() <= 1e-4,
            "expected geometric midpoint 2x for focus, got {}",
            half.focus
        );
        assert!(
            (half.low - round4(base.low * 2.0)).abs() <= 1e-4,
            "expected geometric midpoint 2x for negative low, got {}",
            half.low
        );

        let zero = shrink_log_space("センス", &base, &cand, 0.0).unwrap();
        assert_weights_close("センス", &round_weights("センス", base).unwrap(), &zero, 1e-4);

        let one = shrink_log_space("センス", &base, &cand, 1.0).unwrap();
        assert_weights_close("センス", &round_weights("センス", cand).unwrap(), &one, 1e-4);

        assert!(shrink_log_space("センス", &base, &cand, -0.1).is_err());
        assert!(shrink_log_space("センス", &base, &cand, 1.1).is_err());
        assert!(shrink_log_space("センス", &base, &cand, f64::NAN).is_err());
    }

    #[test]
    fn rejects_unknown_plan_fail_closed() {
        for bad in ["", "フリー", "unknown", "Sense", "invalid"] {
            assert!(
                plan_params(bad).is_err(),
                "expected plan_params({bad:?}) to fail closed"
            );
            assert!(
                baseline_weights(bad).is_err(),
                "expected baseline_weights({bad:?}) to fail closed"
            );
            assert!(
                SpsaOptimizer::new(bad, None, SpsaConfig::default()).is_err(),
                "expected SpsaOptimizer::new({bad:?}) to fail closed"
            );
        }
    }

    #[test]
    fn merge_loadout_json_preserves_existing_search_report_keys() {
        let original = r#"{
  "idol": "Test Idol",
  "idol_id": "p_card-0001",
  "plan": "センス",
  "preset_slot": 20,
  "supports": [{"id": "s_card-3-0001", "name": "Support A", "level": 60}],
  "memories": [],
  "extra_search_report_meta": {
    "final_runs": 64,
    "winner_mean": 19500.5
  }
}"#;
        let mut tuned = PlanWeights::sense();
        tuned.focus = 8.1234;
        let merged =
            merge_loadout_json(original, &tuned, Some(BattlePolicyMode::Heuristic)).unwrap();
        let val: Value = serde_json::from_str(&merged).unwrap();
        assert_eq!(val["idol"], "Test Idol");
        assert_eq!(val["idol_id"], "p_card-0001");
        assert_eq!(val["plan"], "センス");
        assert_eq!(val["preset_slot"], 20);
        assert_eq!(val["supports"][0]["id"], "s_card-3-0001");
        assert_eq!(val["extra_search_report_meta"]["final_runs"], 64);
        assert_eq!(val["extra_search_report_meta"]["winner_mean"], 19500.5);
        assert_eq!(val["battle_policy"], "heuristic");

        let parsed_pw: PlanWeights = serde_json::from_value(val["plan_weights"].clone()).unwrap();
        assert!((parsed_pw.focus - 8.1234).abs() < 1e-9);
        assert!((parsed_pw.low - tuned.low).abs() < 1e-9);

        // Fail closed on non-object JSON
        assert!(merge_loadout_json("[1, 2, 3]", &tuned, None).is_err());
    }

    #[test]
    fn crn_gate_enforces_positive_delta_and_se_ratio() {
        let base = [18000.0, 18100.0, 17900.0, 18200.0];
        let good = [18300.0, 18400.0, 18250.0, 18500.0];
        let res_good = evaluate_crn_gate(&good, &base, CrnGateConfig { min_se_ratio: 1.0 });
        assert!(res_good.passed);
        assert!(res_good.mean_delta > 300.0);
        assert_eq!(res_good.wins, 4);
        assert_eq!(res_good.losses, 0);

        // Noisy tiny gain below 1.0 * SE must fail
        let noisy = [18500.0, 17700.0, 18300.0, 17950.0];
        let res_noisy = evaluate_crn_gate(&noisy, &base, CrnGateConfig { min_se_ratio: 1.0 });
        assert!(!res_noisy.passed);

        // Negative delta must fail even with min_se_ratio = 0.0
        let worse = [17900.0, 18000.0, 17800.0, 18100.0];
        let res_worse = evaluate_crn_gate(&worse, &base, CrnGateConfig { min_se_ratio: 0.0 });
        assert!(!res_worse.passed);

        // Disjoint seed range check
        assert!(validate_disjoint_seed_ranges(1000, 16, 1016, 16).is_ok());
        assert!(validate_disjoint_seed_ranges(1000, 16, 1015, 16).is_err());
    }
}
