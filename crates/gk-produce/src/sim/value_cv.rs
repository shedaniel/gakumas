//! Lightweight loader, pure-Rust inference, and unbiased paired control-variate
//! estimator for `produce_value.json` (trained via `tools/colab/train_produce_value.ipynb`).
use super::*;
use std::collections::HashMap;
use std::fs;
use std::path::Path;

pub const N_PRODUCE_DENSE: usize = 32;
const TOTAL_WEEKS_F: f64 = 18.0;
const MIDTERM_WEEK_U: u32 = 10;

pub const PRODUCE_DENSE_FEATURES: [&str; N_PRODUCE_DENSE] = [
    "week_norm",
    "weeks_left",
    "post_midterm",
    "vo",
    "da",
    "vi",
    "stat_sum",
    "stat_max",
    "stat_min",
    "growth_vo",
    "growth_da",
    "growth_vi",
    "stamina",
    "max_stamina",
    "stamina_ratio",
    "p_points",
    "deck_size",
    "upgraded_cards",
    "drinks_count",
    "items_count",
    "custom_cards",
    "custom_picks_total",
    "rests_used",
    "upgrade_count",
    "delete_count",
    "rerolls_left",
    "trig_cards_acquired",
    "trig_slot1",
    "trig_school_end",
    "trig_every3",
    "midterm_score_k",
    "midterm_rank",
];

#[derive(Debug, Clone, Deserialize)]
pub struct ProduceValueMetrics {
    #[serde(default)]
    pub val_r2: Option<f64>,
    #[serde(default)]
    pub val_rmse: Option<f64>,
    #[serde(default)]
    pub beta_star: Option<f64>,
    #[serde(default)]
    pub projected_vrf: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
struct RawProduceValueModel {
    schema_version: u32,
    model_kind: String,
    feature_names: Vec<String>,
    n_dense: usize,
    card_names: Vec<String>,
    card_emb_dim: usize,
    card_emb: Vec<f32>,
    drink_names: Vec<String>,
    drink_emb_dim: usize,
    drink_emb: Vec<f32>,
    item_names: Vec<String>,
    item_emb_dim: usize,
    item_emb: Vec<f32>,
    h1: usize,
    h2: usize,
    w1: Vec<f32>,
    b1: Vec<f32>,
    w2: Vec<f32>,
    b2: Vec<f32>,
    w3: Vec<f32>,
    b3: f32,
    mu: Vec<f32>,
    sd: Vec<f32>,
    ymu: f32,
    ysd: f32,
    #[serde(default)]
    metrics: Option<ProduceValueMetrics>,
}

/// Loaded Produce-level value MLP (`produce_value.json`).
#[derive(Debug, Clone)]
pub struct ProduceValueModel {
    card_idx: HashMap<String, usize>,
    card_emb_dim: usize,
    card_emb: Vec<f64>,
    drink_idx: HashMap<String, usize>,
    drink_emb_dim: usize,
    drink_emb: Vec<f64>,
    item_idx: HashMap<String, usize>,
    item_emb_dim: usize,
    item_emb: Vec<f64>,
    h1: usize,
    h2: usize,
    w1: Vec<f64>,
    b1: Vec<f64>,
    w2: Vec<f64>,
    b2: Vec<f64>,
    w3: Vec<f64>,
    b3: f64,
    mu: [f64; N_PRODUCE_DENSE],
    inv_sd: [f64; N_PRODUCE_DENSE],
    ymu: f64,
    ysd: f64,
    pub metrics: Option<ProduceValueMetrics>,
}

fn bad_model(msg: impl Into<String>) -> ProduceError {
    ProduceError::InvalidConfig(format!("produce_value: {}", msg.into()))
}

fn check_vocab(
    kind: &str,
    names: &[String],
    dim: usize,
    emb: &[f32],
) -> Result<HashMap<String, usize>, ProduceError> {
    if names.is_empty() {
        return Err(bad_model(format!("empty {kind} vocabulary")));
    }
    let expected = names
        .len()
        .checked_mul(dim)
        .ok_or_else(|| bad_model(format!("{kind} embedding size overflow")))?;
    if emb.len() != expected {
        return Err(bad_model(format!(
            "{kind}_emb length {} != {} * {}",
            emb.len(),
            names.len(),
            dim
        )));
    }
    let mut map = HashMap::with_capacity(names.len());
    for (i, name) in names.iter().enumerate() {
        map.insert(name.clone(), i);
    }
    Ok(map)
}

impl ProduceValueModel {
    pub fn from_file(path: impl AsRef<Path>) -> Result<Self, ProduceError> {
        let raw = fs::read_to_string(path.as_ref())
            .map_err(|e| bad_model(format!("failed to read {}: {e}", path.as_ref().display())))?;
        Self::from_json(&raw)
    }

    pub fn from_json(json_str: &str) -> Result<Self, ProduceError> {
        let raw: RawProduceValueModel = serde_json::from_str(json_str)
            .map_err(|e| bad_model(format!("failed to parse JSON: {e}")))?;
        if raw.schema_version != 1 {
            return Err(bad_model(format!(
                "unsupported schema_version {} (expected 1)",
                raw.schema_version
            )));
        }
        if raw.model_kind != "produce_value_mlp" {
            return Err(bad_model(format!(
                "unsupported model_kind `{}` (expected `produce_value_mlp`)",
                raw.model_kind
            )));
        }
        if raw.n_dense != N_PRODUCE_DENSE {
            return Err(bad_model(format!(
                "n_dense {} != {}",
                raw.n_dense, N_PRODUCE_DENSE
            )));
        }
        if raw.feature_names.len() != N_PRODUCE_DENSE
            || raw
                .feature_names
                .iter()
                .zip(PRODUCE_DENSE_FEATURES)
                .any(|(a, b)| a != b)
        {
            return Err(bad_model("feature_names mismatch"));
        }
        if raw.mu.len() != N_PRODUCE_DENSE || raw.sd.len() != N_PRODUCE_DENSE {
            return Err(bad_model("mu/sd length mismatch"));
        }
        let card_idx = check_vocab("card", &raw.card_names, raw.card_emb_dim, &raw.card_emb)?;
        let drink_idx = check_vocab("drink", &raw.drink_names, raw.drink_emb_dim, &raw.drink_emb)?;
        let item_idx = check_vocab("item", &raw.item_names, raw.item_emb_dim, &raw.item_emb)?;

        let nin = N_PRODUCE_DENSE + raw.card_emb_dim + raw.drink_emb_dim + raw.item_emb_dim;
        if raw.h1 == 0 || raw.h2 == 0 {
            return Err(bad_model("hidden dimensions must be positive"));
        }
        if raw.w1.len() != nin * raw.h1 || raw.b1.len() != raw.h1 {
            return Err(bad_model("layer 1 weight/bias shape mismatch"));
        }
        if raw.w2.len() != raw.h1 * raw.h2 || raw.b2.len() != raw.h2 {
            return Err(bad_model("layer 2 weight/bias shape mismatch"));
        }
        if raw.w3.len() != raw.h2 {
            return Err(bad_model("layer 3 weight shape mismatch"));
        }
        let mut mu = [0.0; N_PRODUCE_DENSE];
        let mut inv_sd = [1.0; N_PRODUCE_DENSE];
        for i in 0..N_PRODUCE_DENSE {
            let m = f64::from(raw.mu[i]);
            let s = f64::from(raw.sd[i]);
            if !m.is_finite() || !s.is_finite() || s.abs() < 1e-12 {
                return Err(bad_model(format!("invalid mu/sd at index {i}")));
            }
            mu[i] = m;
            inv_sd[i] = 1.0 / s;
        }
        Ok(Self {
            card_idx,
            card_emb_dim: raw.card_emb_dim,
            card_emb: raw.card_emb.into_iter().map(f64::from).collect(),
            drink_idx,
            drink_emb_dim: raw.drink_emb_dim,
            drink_emb: raw.drink_emb.into_iter().map(f64::from).collect(),
            item_idx,
            item_emb_dim: raw.item_emb_dim,
            item_emb: raw.item_emb.into_iter().map(f64::from).collect(),
            h1: raw.h1,
            h2: raw.h2,
            w1: raw.w1.into_iter().map(f64::from).collect(),
            b1: raw.b1.into_iter().map(f64::from).collect(),
            w2: raw.w2.into_iter().map(f64::from).collect(),
            b2: raw.b2.into_iter().map(f64::from).collect(),
            w3: raw.w3.into_iter().map(f64::from).collect(),
            b3: f64::from(raw.b3),
            mu,
            inv_sd,
            ymu: f64::from(raw.ymu),
            ysd: f64::from(raw.ysd),
            metrics: raw.metrics,
        })
    }

    pub fn beta_star(&self) -> Option<f64> {
        self.metrics
            .as_ref()
            .and_then(|m| m.beta_star)
            .filter(|b| b.is_finite())
    }

    /// Pure-Rust forward pass matching `train_produce_value.ipynb::numpy_produce_value_forward`.
    pub fn predict_features(
        &self,
        dense: &[f64; N_PRODUCE_DENSE],
        deck: &[String],
        drinks: &[String],
        items: &[String],
    ) -> f64 {
        let nin = N_PRODUCE_DENSE + self.card_emb_dim + self.drink_emb_dim + self.item_emb_dim;
        let mut h0 = vec![0.0f64; nin];
        for i in 0..N_PRODUCE_DENSE {
            h0[i] = (dense[i] - self.mu[i]) * self.inv_sd[i];
        }
        let mut off = N_PRODUCE_DENSE;
        sum_bag(
            deck,
            &self.card_idx,
            &self.card_emb,
            self.card_emb_dim,
            &mut h0[off..off + self.card_emb_dim],
        );
        off += self.card_emb_dim;
        sum_bag(
            drinks,
            &self.drink_idx,
            &self.drink_emb,
            self.drink_emb_dim,
            &mut h0[off..off + self.drink_emb_dim],
        );
        off += self.drink_emb_dim;
        sum_bag(
            items,
            &self.item_idx,
            &self.item_emb,
            self.item_emb_dim,
            &mut h0[off..off + self.item_emb_dim],
        );

        let mut r1 = self.b1.clone();
        for (i, &x) in h0.iter().enumerate() {
            if x == 0.0 {
                continue;
            }
            let row = &self.w1[i * self.h1..(i + 1) * self.h1];
            for (acc, &w) in r1.iter_mut().zip(row) {
                *acc += x * w;
            }
        }
        for v in &mut r1 {
            if *v < 0.0 {
                *v = 0.0;
            }
        }

        let mut r2 = self.b2.clone();
        for (j, &x) in r1.iter().enumerate() {
            if x == 0.0 {
                continue;
            }
            let row = &self.w2[j * self.h2..(j + 1) * self.h2];
            for (acc, &w) in r2.iter_mut().zip(row) {
                *acc += x * w;
            }
        }
        let mut out = self.b3;
        for (&v, &w) in r2.iter().zip(&self.w3) {
            if v > 0.0 {
                out += v * w;
            }
        }
        out * self.ysd + self.ymu
    }

    pub(super) fn predict_state(&self, s: &SimState<'_>) -> f64 {
        let items = collect_active_items(s);
        let dense = encode_state_dense(s, items.len());
        self.predict_features(&dense, &s.deck, &s.drinks, &items)
    }
}

fn sum_bag(
    names: &[String],
    vocab: &HashMap<String, usize>,
    emb: &[f64],
    dim: usize,
    dst: &mut [f64],
) {
    if dim == 0 {
        return;
    }
    for name in names {
        let idx = vocab.get(name).copied().unwrap_or(0);
        let row = &emb[idx * dim..(idx + 1) * dim];
        for (acc, &v) in dst.iter_mut().zip(row) {
            *acc += v;
        }
    }
}

fn collect_active_items(s: &SimState<'_>) -> Vec<String> {
    let mut items = Vec::with_capacity(
        1 + s.challenge.items.len() + s.support.support_items.len() + s.held_items.len(),
    );
    let sig = if s.signature_item_upgraded && !s.info.signature_item_upgraded_name.is_empty() {
        &s.info.signature_item_upgraded_name
    } else {
        &s.info.signature_item_name
    };
    if !sig.is_empty() {
        items.push(sig.clone());
    }
    if s.challenge.enabled {
        items.extend(s.challenge.items.iter().cloned());
    }
    items.extend(s.support.support_items.iter().cloned());
    items.extend(s.held_items.iter().cloned());
    items
}

pub(super) fn encode_state_dense(s: &SimState<'_>, items_count: usize) -> [f64; N_PRODUCE_DENSE] {
    let week = s.week;
    let vo = f64::from(s.stats[0]);
    let da = f64::from(s.stats[1]);
    let vi = f64::from(s.stats[2]);
    let gvo = f64::from(s.info.growth_rate_permil.vo) / 10.0 + s.support.para_bonus_pct.vo;
    let gda = f64::from(s.info.growth_rate_permil.da) / 10.0 + s.support.para_bonus_pct.da;
    let gvi = f64::from(s.info.growth_rate_permil.vi) / 10.0 + s.support.para_bonus_pct.vi;
    let stamina = f64::from(s.stamina);
    let max_stamina = f64::from(s.max_stamina).max(1.0);
    let upgraded = s.deck.iter().filter(|c| c.ends_with('+')).count();
    let (custom_cards, custom_picks_total) = if !s.trained.is_empty() {
        let picks: usize = s.trained.values().map(|(p, _)| p.len()).sum();
        (s.trained.len() as f64, picks as f64)
    } else {
        (s.custom_count as f64, s.custom_count as f64)
    };
    let (mid_score_k, mid_rank) = s
        .exam_log
        .iter()
        .find(|e| e.kind == "midterm")
        .map_or((0.0, 0.0), |e| (e.score as f64 / 1000.0, f64::from(e.rank)));

    [
        f64::from(week) / TOTAL_WEEKS_F,
        f64::from(18u32.saturating_sub(week)),
        if week >= MIDTERM_WEEK_U { 1.0 } else { 0.0 },
        vo,
        da,
        vi,
        vo + da + vi,
        vo.max(da).max(vi),
        vo.min(da).min(vi),
        gvo,
        gda,
        gvi,
        stamina,
        max_stamina,
        stamina / max_stamina,
        f64::from(s.p_points),
        s.deck.len() as f64,
        upgraded as f64,
        s.drinks.len() as f64,
        items_count as f64,
        custom_cards,
        custom_picks_total,
        f64::from(s.rests_used),
        f64::from(s.upgrade_count),
        f64::from(s.delete_count),
        f64::from(s.rerolls_left),
        f64::from(s.triggers.cards_acquired),
        f64::from(s.triggers.slot1),
        f64::from(s.triggers.school_end),
        f64::from(s.triggers.every3),
        mid_score_k,
        mid_rank,
    ]
}

// ───────────────────────────── unbiased control-variate estimator ─────────────────────────────

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CvEstimate {
    pub mean: f64,
    pub se: f64,
    pub beta: f64,
}

fn sample_mean_var(xs: &[f64]) -> (f64, f64) {
    let n = xs.len();
    if n == 0 {
        return (0.0, 0.0);
    }
    let nf = n as f64;
    let mean = xs.iter().sum::<f64>() / nf;
    if n < 2 {
        return (mean, 0.0);
    }
    let var = xs.iter().map(|&x| (x - mean).powi(2)).sum::<f64>() / (n - 1) as f64;
    (mean, var)
}

/// Strictly unbiased control-variate estimator for `E[Y]`.
///
/// Uses either:
/// - an exact known expectation `known_ev = E[V]`, OR
/// - an independent auxiliary sample `aux_v` drawn from the same distribution as `v`.
///
/// When `fixed_beta` is `Some(b)`, uses `beta = b * M / (M + K)` (independent of the sample).
/// When `fixed_beta` is `None`, uses cross-fitted leave-one-out `beta_{-k}` (each `beta_{-k}`
/// is independent of `(y[k], v[k])` and `aux_v`, keeping `E[z_k] = E[Y]` strictly unbiased in
/// finite samples for `K >= 4`).
pub fn control_variate_estimate(
    y: &[f64],
    v: &[f64],
    aux_v: Option<&[f64]>,
    known_ev: Option<f64>,
    fixed_beta: Option<f64>,
) -> CvEstimate {
    let k = y.len().min(v.len());
    if k == 0 {
        return CvEstimate {
            mean: 0.0,
            se: 0.0,
            beta: 0.0,
        };
    }
    let y = &y[..k];
    let v = &v[..k];
    let (y_bar, y_var) = sample_mean_var(y);
    let raw_se = if k >= 2 {
        (y_var / k as f64).sqrt()
    } else {
        0.0
    };

    let (ev, aux_var_over_m, scale) = if let Some(ev) = known_ev.filter(|x| x.is_finite()) {
        (ev, 0.0, 1.0)
    } else if let Some(av) = aux_v.filter(|a| a.len() >= 2) {
        let (m_mean, m_var) = sample_mean_var(av);
        let mf = av.len() as f64;
        let kf = k as f64;
        (m_mean, m_var / mf, mf / (mf + kf))
    } else {
        return CvEstimate {
            mean: y_bar,
            se: raw_se,
            beta: 0.0,
        };
    };

    if let Some(b_raw) = fixed_beta.filter(|b| b.is_finite()) {
        let beta = b_raw * scale;
        let adj: Vec<f64> = (0..k).map(|i| y[i] - beta * v[i]).collect();
        let (adj_mean, adj_var) = sample_mean_var(&adj);
        let mean = adj_mean + beta * ev;
        let se = if k >= 2 {
            (adj_var / k as f64 + beta * beta * aux_var_over_m)
                .max(0.0)
                .sqrt()
        } else {
            0.0
        };
        return CvEstimate { mean, se, beta };
    }

    let (v_bar, v_var) = sample_mean_var(v);
    if v_var <= 1e-12 || k < 4 {
        return CvEstimate {
            mean: y_bar,
            se: raw_se,
            beta: 0.0,
        };
    }

    let yc: Vec<f64> = y.iter().map(|&yi| yi - y_bar).collect();
    let vc: Vec<f64> = v.iter().map(|&vi| vi - v_bar).collect();
    let sum_yc: f64 = yc.iter().sum();
    let sum_vc: f64 = vc.iter().sum();
    let sum_yv: f64 = yc.iter().zip(&vc).map(|(&yi, &vi)| yi * vi).sum();
    let sum_vv: f64 = vc.iter().map(|&vi| vi * vi).sum();
    let n1 = (k - 1) as f64;

    let mut betas = Vec::with_capacity(k);
    let mut z = Vec::with_capacity(k);
    let mut adj = Vec::with_capacity(k);
    for i in 0..k {
        let sy = sum_yc - yc[i];
        let sv = sum_vc - vc[i];
        let syv = sum_yv - yc[i] * vc[i];
        let svv = sum_vv - vc[i] * vc[i];
        let my = sy / n1;
        let mv = sv / n1;
        let cov_num = syv - n1 * my * mv;
        let var_num = svv - n1 * mv * mv;
        let beta_i = if var_num > 1e-12 * n1 {
            scale * (cov_num / var_num)
        } else {
            0.0
        };
        betas.push(beta_i);
        adj.push(y[i] - beta_i * v[i]);
        z.push(y[i] - beta_i * (v[i] - ev));
    }
    let mean = z.iter().sum::<f64>() / k as f64;
    let beta_avg = betas.iter().sum::<f64>() / k as f64;
    let (_, adj_var) = sample_mean_var(&adj);
    let se = (adj_var / k as f64 + beta_avg * beta_avg * aux_var_over_m)
        .max(0.0)
        .sqrt();
    CvEstimate {
        mean,
        se,
        beta: beta_avg,
    }
}

/// Strictly unbiased paired control-variate estimator for `E[Y - Y_base]`.
pub fn paired_control_variate_estimate(
    y: &[f64],
    y_base: &[f64],
    v: &[f64],
    v_base: &[f64],
    aux_v: Option<&[f64]>,
    aux_v_base: Option<&[f64]>,
    known_edv: Option<f64>,
    fixed_beta: Option<f64>,
) -> CvEstimate {
    let k = y.len().min(y_base.len()).min(v.len()).min(v_base.len());
    if k == 0 {
        return CvEstimate {
            mean: 0.0,
            se: 0.0,
            beta: 0.0,
        };
    }
    let diffs: Vec<f64> = (0..k).map(|i| y[i] - y_base[i]).collect();
    let ctrl: Vec<f64> = (0..k).map(|i| v[i] - v_base[i]).collect();
    let aux_ctrl = match (aux_v, aux_v_base) {
        (Some(a), Some(b)) => {
            let m = a.len().min(b.len());
            (m >= 2).then(|| (0..m).map(|i| a[i] - b[i]).collect::<Vec<_>>())
        }
        _ => None,
    };
    control_variate_estimate(&diffs, &ctrl, aux_ctrl.as_deref(), known_edv, fixed_beta)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use gk_exam::ExamRng;
    use serde_json::json;

    /// Build a synthetic `produce_value.json` that predicts a linear function of
    /// `stat_sum` (dense feature 6) + card embedding sum + bias.
    pub(crate) fn synthetic_value_model_json(bias: f32, stat_weight: f32, card_bonus: f32) -> String {
        let card_names = vec!["?", "情熱ターン", "視線の基本"];
        let drink_names = vec!["?"];
        let item_names = vec!["?"];
        let card_emb_dim = 2usize;
        let drink_emb_dim = 1usize;
        let item_emb_dim = 1usize;
        let nin = N_PRODUCE_DENSE + card_emb_dim + drink_emb_dim + item_emb_dim;
        let h1 = 4usize;
        let h2 = 2usize;

        // Card embeddings: "?" -> [0, 0], "情熱ターン" -> [1, 0], "視線の基本" -> [0, 1]
        let card_emb = vec![0.0f32, 0.0, 1.0, 0.0, 0.0, 1.0];
        let drink_emb = vec![0.0f32];
        let item_emb = vec![0.0f32];

        // Layer 1: unit 0 copies standardized stat_sum (col 6), unit 1 copies card_emb[0] (col 32).
        // Add +1000 shift in b1 so ReLU is strictly linear in the operating range, then subtract in b3.
        let mut w1 = vec![0.0f32; nin * h1];
        w1[6 * h1 + 0] = stat_weight;
        w1[N_PRODUCE_DENSE * h1 + 1] = card_bonus;
        let b1 = vec![1000.0f32, 1000.0, 0.0, 0.0];

        // Layer 2: unit 0 sums r1[0] + r1[1]
        let mut w2 = vec![0.0f32; h1 * h2];
        w2[0 * h2 + 0] = 1.0;
        w2[1 * h2 + 0] = 1.0;
        let b2 = vec![0.0f32, 0.0];

        let w3 = vec![1.0f32, 0.0];
        let b3 = bias - 2000.0;

        let mu = vec![0.0f32; N_PRODUCE_DENSE];
        let sd = vec![1.0f32; N_PRODUCE_DENSE];

        json!({
            "schema_version": 1,
            "model_kind": "produce_value_mlp",
            "feature_names": PRODUCE_DENSE_FEATURES,
            "n_dense": N_PRODUCE_DENSE,
            "card_names": card_names,
            "card_emb_dim": card_emb_dim,
            "card_emb": card_emb,
            "drink_names": drink_names,
            "drink_emb_dim": drink_emb_dim,
            "drink_emb": drink_emb,
            "item_names": item_names,
            "item_emb_dim": item_emb_dim,
            "item_emb": item_emb,
            "h1": h1,
            "h2": h2,
            "w1": w1,
            "b1": b1,
            "w2": w2,
            "b2": b2,
            "w3": w3,
            "b3": b3,
            "mu": mu,
            "sd": sd,
            "ymu": 0.0,
            "ysd": 1.0,
            "metrics": {
                "val_r2": 0.85,
                "val_rmse": 250.0,
                "beta_star": 1.0,
                "projected_vrf": 6.67
            }
        })
        .to_string()
    }

    #[test]
    fn synthetic_produce_value_json_loads_and_matches_exact_forward() {
        let raw = synthetic_value_model_json(5000.0, 2.5, 300.0);
        let model = ProduceValueModel::from_json(&raw).unwrap();
        let mut dense = [0.0f64; N_PRODUCE_DENSE];
        dense[6] = 2000.0; // stat_sum
        let deck = vec!["情熱ターン".into(), "情熱ターン".into(), "unknown_card".into()];
        let pred = model.predict_features(&dense, &deck, &[], &[]);
        // 5000 + 2.5 * 2000 + 2 * 300 = 10600
        assert!((pred - 10600.0).abs() < 1e-6, "got {pred}");
    }

    #[test]
    fn control_variate_is_unbiased_and_reduces_se() {
        // Test BOTH fixed beta and LOO cross-fitted beta with a heavily biased value model (+4000 bias!).
        let model = ProduceValueModel::from_json(&synthetic_value_model_json(4000.0, 2.0, 250.0)).unwrap();
        let mut rng = Rng::seed_from_u64(0xC077_5747);
        let next_std_normal = |r: &mut Rng| -> f64 {
            // Box-Muller using deterministic Xoshiro256++
            let u1 = ((r.next_u64() >> 11) as f64 + 0.5) / ((1u64 << 53) as f64);
            let u2 = ((r.next_u64() >> 11) as f64 + 0.5) / ((1u64 << 53) as f64);
            (-2.0 * u1.ln()).sqrt() * (std::f64::consts::TAU * u2).cos()
        };

        let true_mean_base = 18_000.0;
        let true_delta = 420.0;
        let reps = 400usize;
        let k = 32usize;
        let m_aux = 256usize;

        let mut raw_means = Vec::with_capacity(reps);
        let mut cv_known_means = Vec::with_capacity(reps);
        let mut cv_loo_means = Vec::with_capacity(reps);
        let mut paired_raw_se_sum = 0.0;
        let mut paired_cv_se_sum = 0.0;
        let mut paired_cv_deltas = Vec::with_capacity(reps);

        for _ in 0..reps {
            let mut y0 = Vec::with_capacity(k);
            let mut y1 = Vec::with_capacity(k);
            let mut v0 = Vec::with_capacity(k);
            let mut v1 = Vec::with_capacity(k);
            for _ in 0..k {
                let z_stat = 1500.0 + 300.0 * next_std_normal(&mut rng);
                let z_choice_luck = 180.0 * next_std_normal(&mut rng);
                let mut d0 = [0.0; N_PRODUCE_DENSE];
                d0[6] = z_stat;
                let mut d1 = [0.0; N_PRODUCE_DENSE];
                d1[6] = z_stat + z_choice_luck;

                let pv0 = model.predict_features(&d0, &[], &[], &[]);
                let pv1 = model.predict_features(&d1, &["情熱ターン".into()], &[], &[]);
                // True outcome correlates strongly with predicted value (R^2 ~ 0.90) plus independent noise,
                // while model has a huge +4000 systematic offset and scaled slope!
                let shared_noise = 120.0 * next_std_normal(&mut rng);
                let idio_noise = 110.0 * next_std_normal(&mut rng);
                y0.push(true_mean_base + 1.0 * (pv0 - 7000.0) + shared_noise);
                y1.push(
                    true_mean_base + true_delta + 1.0 * (pv1 - 7250.0) + shared_noise + idio_noise,
                );
                v0.push(pv0);
                v1.push(pv1);
            }
            // Independent auxiliary sample for finite-M CV
            let mut aux0 = Vec::with_capacity(m_aux);
            let mut aux1 = Vec::with_capacity(m_aux);
            for _ in 0..m_aux {
                let z_stat = 1500.0 + 300.0 * next_std_normal(&mut rng);
                let z_choice_luck = 180.0 * next_std_normal(&mut rng);
                let mut d0 = [0.0; N_PRODUCE_DENSE];
                d0[6] = z_stat;
                let mut d1 = [0.0; N_PRODUCE_DENSE];
                d1[6] = z_stat + z_choice_luck;
                aux0.push(model.predict_features(&d0, &[], &[], &[]));
                aux1.push(model.predict_features(&d1, &["情熱ターン".into()], &[], &[]));
            }

            let raw_m = y0.iter().sum::<f64>() / k as f64;
            raw_means.push(raw_m);

            // Known E[v0] = 4000 + 2 * 1500 = 7000
            let est_known = control_variate_estimate(&y0, &v0, None, Some(7000.0), model.beta_star());
            cv_known_means.push(est_known.mean);

            // Finite-M LOO CV (no fixed_beta, no known_ev!)
            let est_loo = control_variate_estimate(&y0, &v0, Some(&aux0), None, None);
            cv_loo_means.push(est_loo.mean);

            // Paired CV on (y1 - y0) using paired controls (v1 - v0) and paired aux (aux1 - aux0)
            let (_, _, _, raw_pse) = crate::pick::paired_stats(&y1, &y0);
            let paired_cv = paired_control_variate_estimate(
                &y1,
                &y0,
                &v1,
                &v0,
                Some(&aux1),
                Some(&aux0),
                None,
                None,
            );
            paired_raw_se_sum += raw_pse;
            paired_cv_se_sum += paired_cv.se;
            paired_cv_deltas.push(paired_cv.mean);
        }

        let (m_raw, var_raw) = sample_mean_var(&raw_means);
        let (m_known, var_known) = sample_mean_var(&cv_known_means);
        let (m_loo, var_loo) = sample_mean_var(&cv_loo_means);
        let (m_pdelta, _) = sample_mean_var(&paired_cv_deltas);

        // Strict unbiasedness (even despite +4000 model bias!)
        assert!((m_raw - true_mean_base).abs() < 25.0, "raw mean {m_raw}");
        assert!(
            (m_known - true_mean_base).abs() < 5.0,
            "known-ev CV biased: {m_known}"
        );
        assert!(
            (m_loo - true_mean_base).abs() < 10.0,
            "LOO aux CV biased: {m_loo}"
        );
        assert!(
            (m_pdelta - true_delta).abs() < 6.0,
            "paired CV biased: {m_pdelta} vs {true_delta}"
        );

        // Real variance / SE reduction
        assert!(
            var_known < var_raw * 0.10,
            "known-ev CV should slash variance: {var_known} vs {var_raw}"
        );
        assert!(
            var_loo < var_raw * 0.25,
            "LOO aux CV should slash variance: {var_loo} vs {var_raw}"
        );
        let avg_raw_pse = paired_raw_se_sum / reps as f64;
        let avg_cv_pse = paired_cv_se_sum / reps as f64;
        assert!(
            avg_cv_pse < avg_raw_pse * 0.55,
            "paired CV SE should drop sharply: {avg_cv_pse:.2} vs {avg_raw_pse:.2}"
        );
    }

    #[test]
    fn control_variate_fixed_beta_handles_zero_sample_var_and_loo_is_shift_invariant() {
        let y = [10.0, 12.0, 14.0, 16.0];
        let v_const = [1.0, 1.0, 1.0, 1.0];
        let fixed = control_variate_estimate(&y, &v_const, None, Some(0.9), Some(1.0));
        assert!((fixed.mean - 12.9).abs() < 1e-12);
        assert!((fixed.beta - 1.0).abs() < 1e-12);

        let y0 = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0];
        let v0 = [0.001, 0.002, 0.004, 0.003, 0.006, 0.007];
        let shift = 20_000.0;
        let y_hi: Vec<f64> = y0.iter().map(|&x| x + shift).collect();
        let v_hi: Vec<f64> = v0.iter().map(|&x| x + shift).collect();
        let est0 = control_variate_estimate(&y0, &v0, None, Some(0.0035), None);
        let est_hi = control_variate_estimate(&y_hi, &v_hi, None, Some(shift + 0.0035), None);
        assert!((est0.beta - est_hi.beta).abs() < 1e-6);
        assert!(((est0.mean + shift) - est_hi.mean).abs() < 1e-6);
    }
}
