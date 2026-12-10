//! Pure-Rust inference and loader for the distilled paired-Q / learned state-value model
//! (`server/gk/exam/learned.py` & `tools/exam/distill.py`).
//!
//! Reads uncompressed NumPy `.npz` archives (e.g. `~/.cache/gk-research/q12.npz`) directly
//! without external zip/numpy crates, or JSON-exported weight files, and runs zero-allocation
//! forward passes inside the rollout loop using pre-folded standardization and per-zone
//! projected card embeddings.

use std::collections::HashMap;
use std::fs;
use std::path::Path;

use gk_rules::{Resource, StanceKind};
use serde::{Deserialize, Serialize};
use thiserror::Error;

use crate::pool::{CardId, CardPool};
use crate::state::{PctKind, State, TurnBuff};

/// Number of ahead turn multipliers encoded individually (`learned.AHEAD`).
pub const AHEAD: usize = 8;

/// Exact dense feature length produced by `encode_dense` (matches `learned.dense`).
pub const N_DENSE: usize = 82;

/// Exact order of turn buffs in `learned.TBUFFS` (note: `NoHeal` is intentionally omitted).
const LEARNED_TBUFFS: [TurnBuff; 13] = [
    TurnBuff::HalfCost,
    TurnBuff::DoubleCost,
    TurnBuff::NoGenki,
    TurnBuff::StanceLock,
    TurnBuff::Pride,
    TurnBuff::EnthusiasmExtend,
    TurnBuff::NoActive,
    TurnBuff::NoMental,
    TurnBuff::NoCard,
    TurnBuff::Bad,
    TurnBuff::Anxiety,
    TurnBuff::Whim,
    TurnBuff::Slump,
];

#[derive(Debug, Error)]
pub enum DistillError {
    #[error("failed to read model file {path}: {source}")]
    Io {
        path: String,
        #[source]
        source: std::io::Error,
    },
    #[error("invalid model format: {0}")]
    Format(String),
    #[error("missing required array `{0}` in model")]
    MissingArray(&'static str),
    #[error("unexpected array shape for `{name}`: expected {expected}, got {got:?}")]
    Shape {
        name: &'static str,
        expected: String,
        got: Vec<usize>,
    },
}

/// JSON-serializable raw model weights (alternative to `.npz` for mobile / UniFFI bundles).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DistillWeightsJson {
    pub names: Vec<String>,
    pub emb: Vec<f32>,
    pub emb_dim: usize,
    pub w1: Vec<f32>,
    pub b1: Vec<f32>,
    pub w2: Vec<f32>,
    pub b2: Vec<f32>,
    pub w3: Vec<f32>,
    pub b3: f32,
    pub mu: Vec<f32>,
    pub sd: Vec<f32>,
    pub ymu: f32,
    pub ysd: f32,
    #[serde(default)]
    pub qmode: bool,
}

/// Pre-processed inference-ready distilled / learned MLP model.
///
/// Mirrors `learned.Model._prep`:
/// - Input standardisation `(x - mu) / sd` is folded into `w1_dense` and `b1_eff`.
/// - Card embeddings are pre-projected through the zone slices of `w1` into `proj`
///   (`3 * nv * h1`), so each card in a zone costs a single contiguous vector add.
#[derive(Debug, Clone)]
pub struct DistillModel {
    vocab_names: Vec<String>,
    vocab_index: HashMap<String, u32>,
    nv: usize,
    n_dense: usize,
    emb_dim: usize,
    h1: usize,
    h2: usize,
    qmode: bool,
    /// `[n_dense, h1]` row-major, folded `w1[i, j] / sd[i]`.
    w1_dense: Vec<f32>,
    /// `[h1]`, folded `b1[j] - sum_i (mu[i] / sd[i]) * w1[i, j]`.
    b1_eff: Vec<f32>,
    /// `[3 * nv, h1]` row-major, pre-projected embeddings per zone (0=deck, 1=hand, 2=discard+held).
    proj: Vec<f32>,
    /// `[h1, h2]` row-major.
    w2: Vec<f32>,
    /// `[h2]`.
    b2: Vec<f32>,
    /// `[h2]`.
    w3: Vec<f32>,
    b3: f32,
    ymu: f32,
    ysd: f32,
}

/// Precomputed mapping from `CardPool`'s compact `CardId` to `DistillModel` vocab index.
/// Build once per battle/search so rollouts do O(1) array lookups with zero string hashing.
#[derive(Debug, Clone)]
pub struct PoolVocabMap {
    card_to_vocab: Vec<u32>,
}

impl PoolVocabMap {
    pub fn build(pool: &CardPool, model: &DistillModel) -> Self {
        let mut card_to_vocab = Vec::with_capacity(pool.len());
        for card in pool.cards() {
            card_to_vocab.push(model.vocab_idx(&card.name));
        }
        Self { card_to_vocab }
    }

    #[inline]
    pub fn get(&self, id: CardId) -> usize {
        self.card_to_vocab
            .get(id.0 as usize)
            .copied()
            .unwrap_or(0) as usize
    }
}

/// Reusable scratch buffers for zero-allocation forward passes inside rollouts.
#[derive(Debug, Clone)]
pub struct DistillScratch {
    pub dense: [f32; N_DENSE],
    pub a1: Vec<f32>,
    pub a2: Vec<f32>,
}

impl DistillScratch {
    pub fn new(model: &DistillModel) -> Self {
        Self {
            dense: [0.0; N_DENSE],
            a1: vec![0.0; model.h1],
            a2: vec![0.0; model.h2],
        }
    }
}

/// Sum of the multipliers of turns whose points are still to come (`learned.m_left`).
#[inline]
pub fn m_left(s: &State) -> f64 {
    let start = if s.turn_over {
        s.turn
    } else {
        s.turn.saturating_sub(1)
    };
    let end = s.max_turns.min(s.mults.len());
    if start >= end {
        return 1.0;
    }
    let sum: f64 = s.mults[start..end].iter().sum();
    sum.max(1.0)
}

/// Encode `State` into the exact 82-element dense feature vector matching `learned.dense(s)`.
#[inline]
pub fn encode_dense(s: &State, out: &mut [f32; N_DENSE]) {
    let start = if s.turn_over {
        s.turn
    } else {
        s.turn.saturating_sub(1)
    };
    let end = s.max_turns.min(s.mults.len());
    let fut = if start < end {
        &s.mults[start..end]
    } else {
        &[]
    };
    let left = fut.len();
    let raw_tot: f64 = fut.iter().sum();
    let tot = if raw_tot == 0.0 { 1.0 } else { raw_tot };
    let max_t = s.max_turns.max(1) as f64;

    // 0..18: scalar metadata & pile lengths
    out[0] = (s.turn as f64 / max_t) as f32;
    out[1] = left as f32;
    out[2] = (left as f64 / max_t) as f32;
    out[3] = if s.turn_over { 1.0 } else { 0.0 };
    out[4] = if s.done { 1.0 } else { 0.0 };
    out[5] = s.plays_left as f32;
    out[6] = s.stance_level as f32;
    out[7] = s.next_cost.map(|(v, _)| v as f32).unwrap_or(-1.0);
    out[8] = s.triggers.len() as f32;
    out[9] = s.delayed.len() as f32;
    out[10] = s.repeat.len() as f32;
    out[11] = s.deck.len() as f32;
    out[12] = s.hand.len() as f32;
    out[13] = s.discard.len() as f32;
    out[14] = s.removed.len() as f32;
    out[15] = s.held.len() as f32;
    out[16] = (s.score as f64 / tot) as f32;
    out[17] = (tot / left.max(1) as f64) as f32;

    // 18..26: AHEAD=8 normalised future turn multipliers
    let mut idx = 18;
    for i in 0..AHEAD {
        out[idx] = if i < left {
            (fut[i] / tot) as f32
        } else {
            0.0
        };
        idx += 1;
    }

    // 26..41: 15 RES values
    out[26] = s.stamina as f32;
    out[27] = s.max_stamina as f32;
    out[28] = s.genki as f32;
    out[29] = s.impression as f32;
    out[30] = s.focus as f32;
    out[31] = s.motivation as f32;
    out[32] = s.good as f32;
    out[33] = s.perfect as f32;
    out[34] = s.fullpower as f32;
    out[35] = s.enthusiasm as f32;
    out[36] = s.cost_cut as f32;
    out[37] = s.debuff_immune as f32;
    out[38] = s.consumed_genki as f32;
    out[39] = s.consumed_impression as f32;
    out[40] = s.consumed_stamina as f32;

    // 41..44: 3 interaction terms
    out[41] = (s.focus * (left.min(6) as i32)) as f32;
    out[42] = (s.good * s.focus) as f32;
    out[43] = s.impression.min(left as i32) as f32;

    // 44..57: 13 TBUFFS
    idx = 44;
    for tb in LEARNED_TBUFFS {
        out[idx] = s.tbuff[tb as usize] as f32;
        idx += 1;
    }

    // 57..77: 10 PCTS × (sum_val, sum_val_x_min_turns)
    let mut pct_sum = [0.0f64; 10];
    let mut pct_wt = [0.0f64; 10];
    for entry in &s.pct {
        let slot = match entry.kind {
            PctKind::ScoreBoost => 0,
            PctKind::Gain(Resource::Focus) => 1,
            PctKind::Gain(Resource::Impression) => 2,
            PctKind::Gain(Resource::Good) => 3,
            PctKind::Gain(Resource::Motivation) => 4,
            PctKind::Gain(Resource::Genki) => 5,
            PctKind::BoostImpression => 6,
            PctKind::Timid => 7,
            PctKind::HandDown => 8,
            PctKind::ScoreDown => 9,
            _ => continue,
        };
        pct_sum[slot] += entry.value;
        let t = match entry.turns {
            Some(t) if t > 0 => (t as usize).min(left),
            _ => left,
        };
        pct_wt[slot] += entry.value * t as f64;
    }
    idx = 57;
    for slot in 0..10 {
        out[idx] = pct_sum[slot] as f32;
        out[idx + 1] = pct_wt[slot] as f32;
        idx += 2;
    }

    // 77..82: 5 STANCES ("", "strength", "preserve", "fullpower", "lazy")
    // Note: learned.py literally has "lazy" while sim.py uses "leisure", so slot 4 is always 0.0.
    out[77] = if s.stance.is_none() { 1.0 } else { 0.0 };
    out[78] = if s.stance == Some(StanceKind::Strength) { 1.0 } else { 0.0 };
    out[79] = if s.stance == Some(StanceKind::Preserve) { 1.0 } else { 0.0 };
    out[80] = if s.stance == Some(StanceKind::Fullpower) { 1.0 } else { 0.0 };
    out[81] = 0.0;
}

impl DistillModel {
    /// Load a model from either an `.npz` file (NumPy uncompressed archive) or a `.json` file.
    pub fn load(path: impl AsRef<Path>) -> Result<Self, DistillError> {
        let path = path.as_ref();
        let bytes = fs::read(path).map_err(|source| DistillError::Io {
            path: path.display().to_string(),
            source,
        })?;
        if bytes.starts_with(b"PK\x03\x04")
            || path
                .extension()
                .and_then(|s| s.to_str())
                .is_some_and(|e| e.eq_ignore_ascii_case("npz"))
        {
            Self::from_npz_bytes(&bytes)
        } else {
            Self::from_json_bytes(&bytes)
        }
    }

    /// Construct from raw JSON bytes (`DistillWeightsJson`).
    pub fn from_json_bytes(bytes: &[u8]) -> Result<Self, DistillError> {
        let w: DistillWeightsJson =
            serde_json::from_slice(bytes).map_err(|e| DistillError::Format(e.to_string()))?;
        let nv = w.names.len();
        let n_dense = w.mu.len();
        let emb_dim = w.emb_dim;
        let h1 = w.b1.len();
        let h2 = w.b2.len();
        Self::from_raw_arrays(
            w.names, &w.emb, nv, emb_dim, &w.w1, &w.b1, &w.w2, &w.b2, &w.w3, w.b3, &w.mu, &w.sd,
            w.ymu, w.ysd, n_dense, h1, h2, w.qmode,
        )
    }

    /// Parse an uncompressed `.npz` archive (as written by `np.savez` in `learned.Model.save`).
    pub fn from_npz_bytes(bytes: &[u8]) -> Result<Self, DistillError> {
        let entries = parse_zip_stored(bytes)?;

        let names_bytes = entries
            .get("names.npy")
            .ok_or(DistillError::MissingArray("names.npy"))?;
        let names = parse_npy_strings(names_bytes)?;
        let nv = names.len();

        let (emb, emb_shape) = parse_npy_f32(
            entries
                .get("emb.npy")
                .ok_or(DistillError::MissingArray("emb.npy"))?,
        )?;
        if emb_shape.len() != 2 || emb_shape[0] != nv {
            return Err(DistillError::Shape {
                name: "emb",
                expected: format!("({nv}, d)"),
                got: emb_shape,
            });
        }
        let emb_dim = emb_shape[1];

        let (mu, mu_shape) = parse_npy_f32(
            entries
                .get("mu.npy")
                .ok_or(DistillError::MissingArray("mu.npy"))?,
        )?;
        let n_dense = mu.len();
        if mu_shape.len() != 1 {
            return Err(DistillError::Shape {
                name: "mu",
                expected: "(n_dense,)".to_string(),
                got: mu_shape,
            });
        }

        let (sd, sd_shape) = parse_npy_f32(
            entries
                .get("sd.npy")
                .ok_or(DistillError::MissingArray("sd.npy"))?,
        )?;
        if sd_shape != [n_dense] {
            return Err(DistillError::Shape {
                name: "sd",
                expected: format!("({n_dense},)"),
                got: sd_shape,
            });
        }

        let (w1, w1_shape) = parse_npy_f32(
            entries
                .get("w1.npy")
                .ok_or(DistillError::MissingArray("w1.npy"))?,
        )?;
        let nin = n_dense + 3 * emb_dim;
        if w1_shape.len() != 2 || w1_shape[0] != nin {
            return Err(DistillError::Shape {
                name: "w1",
                expected: format!("({nin}, h1)"),
                got: w1_shape,
            });
        }
        let h1 = w1_shape[1];

        let (b1, b1_shape) = parse_npy_f32(
            entries
                .get("b1.npy")
                .ok_or(DistillError::MissingArray("b1.npy"))?,
        )?;
        if b1_shape != [h1] {
            return Err(DistillError::Shape {
                name: "b1",
                expected: format!("({h1},)"),
                got: b1_shape,
            });
        }

        let (w2, w2_shape) = parse_npy_f32(
            entries
                .get("w2.npy")
                .ok_or(DistillError::MissingArray("w2.npy"))?,
        )?;
        if w2_shape.len() != 2 || w2_shape[0] != h1 {
            return Err(DistillError::Shape {
                name: "w2",
                expected: format!("({h1}, h2)"),
                got: w2_shape,
            });
        }
        let h2 = w2_shape[1];

        let (b2, b2_shape) = parse_npy_f32(
            entries
                .get("b2.npy")
                .ok_or(DistillError::MissingArray("b2.npy"))?,
        )?;
        if b2_shape != [h2] {
            return Err(DistillError::Shape {
                name: "b2",
                expected: format!("({h2},)"),
                got: b2_shape,
            });
        }

        let (w3, w3_shape) = parse_npy_f32(
            entries
                .get("w3.npy")
                .ok_or(DistillError::MissingArray("w3.npy"))?,
        )?;
        if !(w3_shape == [h2, 1] || w3_shape == [h2]) {
            return Err(DistillError::Shape {
                name: "w3",
                expected: format!("({h2}, 1)"),
                got: w3_shape,
            });
        }

        let (b3_arr, _) = parse_npy_f32(
            entries
                .get("b3.npy")
                .ok_or(DistillError::MissingArray("b3.npy"))?,
        )?;
        let (ymu_arr, _) = parse_npy_f32(
            entries
                .get("ymu.npy")
                .ok_or(DistillError::MissingArray("ymu.npy"))?,
        )?;
        let (ysd_arr, _) = parse_npy_f32(
            entries
                .get("ysd.npy")
                .ok_or(DistillError::MissingArray("ysd.npy"))?,
        )?;
        let qmode = entries.contains_key("qmode.npy");

        Self::from_raw_arrays(
            names,
            &emb,
            nv,
            emb_dim,
            &w1,
            &b1,
            &w2,
            &b2,
            &w3,
            b3_arr[0],
            &mu,
            &sd,
            ymu_arr[0],
            ysd_arr[0],
            n_dense,
            h1,
            h2,
            qmode,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn from_raw_arrays(
        names: Vec<String>,
        emb: &[f32],
        nv: usize,
        emb_dim: usize,
        w1: &[f32],
        b1: &[f32],
        w2: &[f32],
        b2: &[f32],
        w3: &[f32],
        b3: f32,
        mu: &[f32],
        sd: &[f32],
        ymu: f32,
        ysd: f32,
        n_dense: usize,
        h1: usize,
        h2: usize,
        qmode: bool,
    ) -> Result<Self, DistillError> {
        if n_dense != N_DENSE {
            return Err(DistillError::Shape {
                name: "mu",
                expected: format!("({N_DENSE},)"),
                got: vec![n_dense],
            });
        }
        let nin = n_dense + 3 * emb_dim;
        if emb.len() != nv * emb_dim
            || w1.len() != nin * h1
            || b1.len() != h1
            || w2.len() != h1 * h2
            || b2.len() != h2
            || w3.len() != h2
            || mu.len() != n_dense
            || sd.len() != n_dense
        {
            return Err(DistillError::Format("inconsistent array lengths".to_string()));
        }

        // Fold standardisation into w1_dense and b1_eff in f64 for accuracy, then store f32.
        let mut w1_dense = vec![0.0f32; n_dense * h1];
        let mut b1_eff_f64: Vec<f64> = b1.iter().map(|&v| v as f64).collect();
        for i in 0..n_dense {
            let inv_sd = 1.0 / (sd[i] as f64);
            let mu_over_sd = (mu[i] as f64) * inv_sd;
            let src_off = i * h1;
            for j in 0..h1 {
                let wij = w1[src_off + j] as f64;
                w1_dense[src_off + j] = (wij * inv_sd) as f32;
                b1_eff_f64[j] -= mu_over_sd * wij;
            }
        }
        let b1_eff: Vec<f32> = b1_eff_f64.into_iter().map(|v| v as f32).collect();

        // Pre-project each zone's card embeddings: proj[(z * nv + v) * h1 + j] = sum_k emb[v, k] * w1[nd + z*d + k, j]
        let mut proj = vec![0.0f32; 3 * nv * h1];
        for z in 0..3 {
            let w_row_base = n_dense + z * emb_dim;
            for v in 0..nv {
                let dst_off = (z * nv + v) * h1;
                let emb_off = v * emb_dim;
                for k in 0..emb_dim {
                    let evk = emb[emb_off + k] as f64;
                    let w_off = (w_row_base + k) * h1;
                    for j in 0..h1 {
                        proj[dst_off + j] += (evk * (w1[w_off + j] as f64)) as f32;
                    }
                }
            }
        }

        let mut vocab_index = HashMap::with_capacity(nv);
        for (i, name) in names.iter().enumerate() {
            vocab_index.insert(name.clone(), i as u32);
        }

        Ok(Self {
            vocab_names: names,
            vocab_index,
            nv,
            n_dense,
            emb_dim,
            h1,
            h2,
            qmode,
            w1_dense,
            b1_eff,
            proj,
            w2: w2.to_vec(),
            b2: b2.to_vec(),
            w3: w3.to_vec(),
            b3,
            ymu,
            ysd,
        })
    }

    #[inline]
    pub fn is_qmode(&self) -> bool {
        self.qmode
    }

    #[inline]
    pub fn vocab_size(&self) -> usize {
        self.nv
    }

    #[inline]
    pub fn n_dense(&self) -> usize {
        self.n_dense
    }

    #[inline]
    pub fn hidden_dims(&self) -> (usize, usize) {
        (self.h1, self.h2)
    }

    #[inline]
    pub fn emb_dim(&self) -> usize {
        self.emb_dim
    }

    #[inline]
    pub fn vocab_names(&self) -> &[String] {
        &self.vocab_names
    }

    #[inline]
    pub fn vocab_idx(&self, name: &str) -> u32 {
        self.vocab_index.get(name).copied().unwrap_or(0)
    }

    /// Build a zero-overhead `CardId -> vocab_idx` map for `pool`.
    pub fn map_pool(&self, pool: &CardPool) -> PoolVocabMap {
        PoolVocabMap::build(pool, self)
    }

    /// Zero-allocation raw network output for one `State`.
    #[inline]
    pub fn raw_single(&self, s: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) -> f32 {
        encode_dense(s, &mut scratch.dense);
        let h1 = self.h1;
        let h2 = self.h2;
        let nv = self.nv;

        let a1 = &mut scratch.a1[..h1];
        a1.copy_from_slice(&self.b1_eff);

        // Layer 1 (dense): skip exact zeros (~55% of features are 0 in typical states)
        for (i, &x) in scratch.dense.iter().enumerate() {
            if x != 0.0 {
                let row = &self.w1_dense[i * h1..(i + 1) * h1];
                for j in 0..h1 {
                    a1[j] += x * row[j];
                }
            }
        }

        // Layer 1 (zone card embeddings: 0 = deck, 1 = hand, 2 = discard + held)
        for &inst in &s.deck {
            let v = map.get(s.cards[inst]);
            let row = &self.proj[v * h1..(v + 1) * h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }
        let z1_base = nv * h1;
        for &inst in &s.hand {
            let v = map.get(s.cards[inst]);
            let off = z1_base + v * h1;
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }
        let z2_base = 2 * nv * h1;
        for &inst in s.discard.iter().chain(s.held.iter()) {
            let v = map.get(s.cards[inst]);
            let off = z2_base + v * h1;
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }

        // Layer 2: ReLU(a1) @ w2 + b2 (skip non-positive activations)
        let a2 = &mut scratch.a2[..h2];
        a2.copy_from_slice(&self.b2);
        for (i, &val) in a1.iter().enumerate() {
            if val > 0.0 {
                let row = &self.w2[i * h2..(i + 1) * h2];
                for j in 0..h2 {
                    a2[j] += val * row[j];
                }
            }
        }

        // Layer 3: ReLU(a2) · w3 + b3, then denormalise
        let mut acc = self.b3;
        for j in 0..h2 {
            let v = a2[j];
            if v > 0.0 {
                acc += v * self.w3[j];
            }
        }
        acc * self.ysd + self.ymu
    }

    /// Zero-allocation value evaluation matching `learned.Model.value`.
    #[inline]
    pub fn value_single(&self, s: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) -> f64 {
        if self.qmode {
            return self.raw_single(s, map, scratch) as f64;
        }
        if s.done {
            return s.score as f64;
        }
        s.score as f64 + m_left(s) * (self.raw_single(s, map, scratch) as f64)
    }

    /// Convenience one-off raw evaluation (allocates a map & scratch; prefer `raw_single` in loops).
    pub fn raw(&self, s: &State) -> f64 {
        let map = self.map_pool(&s.pool);
        let mut scratch = DistillScratch::new(self);
        self.raw_single(s, &map, &mut scratch) as f64
    }

    /// Convenience one-off value evaluation (allocates a map & scratch; prefer `value_single` in loops).
    pub fn value(&self, s: &State) -> f64 {
        let map = self.map_pool(&s.pool);
        let mut scratch = DistillScratch::new(self);
        self.value_single(s, &map, &mut scratch)
    }
}

// ───────────────────────────── pure-Rust ZIP_STORED + NPY parser ─────────────────────────────

fn read_u16_le(b: &[u8], off: usize) -> Result<u16, DistillError> {
    let s: [u8; 2] = b
        .get(off..off + 2)
        .ok_or_else(|| DistillError::Format("unexpected EOF reading u16".to_string()))?
        .try_into()
        .unwrap();
    Ok(u16::from_le_bytes(s))
}

fn read_u32_le(b: &[u8], off: usize) -> Result<u32, DistillError> {
    let s: [u8; 4] = b
        .get(off..off + 4)
        .ok_or_else(|| DistillError::Format("unexpected EOF reading u32".to_string()))?
        .try_into()
        .unwrap();
    Ok(u32::from_le_bytes(s))
}

/// Extract uncompressed (method 0) entries from a ZIP archive via the Central Directory.
fn parse_zip_stored(bytes: &[u8]) -> Result<HashMap<String, &[u8]>, DistillError> {
    if bytes.len() < 22 {
        return Err(DistillError::Format("file too small to be a zip archive".to_string()));
    }
    // Locate End of Central Directory record (signature 0x06054b50) scanning backwards from EOF.
    let search_start = bytes.len().saturating_sub(22 + 65535);
    let mut eocd_pos = None;
    for pos in (search_start..=bytes.len() - 22).rev() {
        if &bytes[pos..pos + 4] == b"PK\x05\x06" {
            let comment_len = read_u16_le(bytes, pos + 20)? as usize;
            if pos + 22 + comment_len == bytes.len() {
                eocd_pos = Some(pos);
                break;
            }
        }
    }
    let eocd = eocd_pos.ok_or_else(|| DistillError::Format("zip EOCD signature not found".to_string()))?;
    let entry_count = read_u16_le(bytes, eocd + 10)? as usize;
    let cd_offset = read_u32_le(bytes, eocd + 16)? as usize;

    let mut out = HashMap::with_capacity(entry_count);
    let mut cur = cd_offset;
    for _ in 0..entry_count {
        if bytes.get(cur..cur + 4) != Some(b"PK\x01\x02") {
            return Err(DistillError::Format("invalid zip central directory header".to_string()));
        }
        let method = read_u16_le(bytes, cur + 10)?;
        if method != 0 {
            return Err(DistillError::Format(format!(
                "unsupported zip compression method {method} (only uncompressed np.savez is supported)"
            )));
        }
        let uncomp_size = read_u32_le(bytes, cur + 24)? as usize;
        let name_len = read_u16_le(bytes, cur + 28)? as usize;
        let extra_len = read_u16_le(bytes, cur + 30)? as usize;
        let comment_len = read_u16_le(bytes, cur + 32)? as usize;
        let local_off = read_u32_le(bytes, cur + 42)? as usize;

        let name_slice = bytes
            .get(cur + 46..cur + 46 + name_len)
            .ok_or_else(|| DistillError::Format("truncated zip entry name".to_string()))?;
        let name = String::from_utf8(name_slice.to_vec())
            .map_err(|e| DistillError::Format(format!("non-utf8 zip entry name: {e}")))?;

        // Read local file header to skip local name + local extra
        if bytes.get(local_off..local_off + 4) != Some(b"PK\x03\x04") {
            return Err(DistillError::Format("invalid zip local file header".to_string()));
        }
        let local_name_len = read_u16_le(bytes, local_off + 26)? as usize;
        let local_extra_len = read_u16_le(bytes, local_off + 28)? as usize;
        let data_start = local_off + 30 + local_name_len + local_extra_len;
        let data_end = data_start + uncomp_size;
        let data = bytes
            .get(data_start..data_end)
            .ok_or_else(|| DistillError::Format(format!("truncated zip data for `{name}`")))?;

        out.insert(name, data);
        cur += 46 + name_len + extra_len + comment_len;
    }
    Ok(out)
}

struct NpyHeader {
    descr: String,
    fortran_order: bool,
    shape: Vec<usize>,
    data_offset: usize,
}

fn parse_npy_header(bytes: &[u8]) -> Result<NpyHeader, DistillError> {
    if bytes.len() < 10 || &bytes[..6] != b"\x93NUMPY" {
        return Err(DistillError::Format("invalid npy magic".to_string()));
    }
    let major = bytes[6];
    let (hdr_len, hdr_start) = match major {
        1 => (read_u16_le(bytes, 8)? as usize, 10),
        2 | 3 => (read_u32_le(bytes, 8)? as usize, 12),
        v => return Err(DistillError::Format(format!("unsupported npy version {v}"))),
    };
    let data_offset = hdr_start + hdr_len;
    let hdr_bytes = bytes
        .get(hdr_start..data_offset)
        .ok_or_else(|| DistillError::Format("truncated npy header".to_string()))?;
    let hdr = std::str::from_utf8(hdr_bytes)
        .map_err(|e| DistillError::Format(format!("non-utf8 npy header: {e}")))?;

    let descr = extract_py_str(hdr, "descr")?;
    let fortran_order = hdr.contains("'fortran_order': True") || hdr.contains("\"fortran_order\": True");
    let shape = extract_py_shape(hdr)?;
    Ok(NpyHeader {
        descr,
        fortran_order,
        shape,
        data_offset,
    })
}

fn extract_py_str(hdr: &str, key: &str) -> Result<String, DistillError> {
    let pat_single = format!("'{key}'");
    let pat_double = format!("\"{key}\"");
    let pos = hdr
        .find(&pat_single)
        .or_else(|| hdr.find(&pat_double))
        .ok_or_else(|| DistillError::Format(format!("npy header missing `{key}`")))?;
    let rest = &hdr[pos + key.len() + 2..];
    let colon = rest
        .find(':')
        .ok_or_else(|| DistillError::Format(format!("npy header malformed `{key}`")))?;
    let val = rest[colon + 1..].trim_start();
    let quote = val
        .chars()
        .next()
        .filter(|&c| c == '\'' || c == '"')
        .ok_or_else(|| DistillError::Format(format!("npy header expected string for `{key}`")))?;
    let inner = &val[1..];
    let end = inner
        .find(quote)
        .ok_or_else(|| DistillError::Format(format!("unterminated string for `{key}`")))?;
    Ok(inner[..end].to_string())
}

fn extract_py_shape(hdr: &str) -> Result<Vec<usize>, DistillError> {
    let pos = hdr
        .find("'shape'")
        .or_else(|| hdr.find("\"shape\""))
        .ok_or_else(|| DistillError::Format("npy header missing `shape`".to_string()))?;
    let rest = &hdr[pos..];
    let lp = rest
        .find('(')
        .ok_or_else(|| DistillError::Format("npy header missing shape `(`".to_string()))?;
    let rp = rest[lp..]
        .find(')')
        .ok_or_else(|| DistillError::Format("npy header missing shape `)`".to_string()))?;
    let inner = rest[lp + 1..lp + rp].trim();
    if inner.is_empty() {
        return Ok(Vec::new());
    }
    let mut shape = Vec::new();
    for part in inner.split(',') {
        let p = part.trim();
        if p.is_empty() {
            continue;
        }
        let dim: usize = p
            .parse()
            .map_err(|_| DistillError::Format(format!("invalid shape dim `{p}`")))?;
        shape.push(dim);
    }
    Ok(shape)
}

fn parse_npy_f32(bytes: &[u8]) -> Result<(Vec<f32>, Vec<usize>), DistillError> {
    let hdr = parse_npy_header(bytes)?;
    if hdr.fortran_order {
        return Err(DistillError::Format(
            "fortran-order npy arrays are not supported".to_string(),
        ));
    }
    let count: usize = hdr.shape.iter().copied().product::<usize>().max(1);
    let data = &bytes[hdr.data_offset..];
    match hdr.descr.as_str() {
        "<f4" | "=f4" => {
            if data.len() < count * 4 {
                return Err(DistillError::Format("truncated f32 npy data".to_string()));
            }
            let mut out = Vec::with_capacity(count);
            for chunk in data[..count * 4].chunks_exact(4) {
                out.push(f32::from_le_bytes(chunk.try_into().unwrap()));
            }
            Ok((out, hdr.shape))
        }
        "<f8" | "=f8" => {
            if data.len() < count * 8 {
                return Err(DistillError::Format("truncated f64 npy data".to_string()));
            }
            let mut out = Vec::with_capacity(count);
            for chunk in data[..count * 8].chunks_exact(8) {
                out.push(f64::from_le_bytes(chunk.try_into().unwrap()) as f32);
            }
            Ok((out, hdr.shape))
        }
        other => Err(DistillError::Format(format!(
            "unsupported float npy descr `{other}`"
        ))),
    }
}

fn parse_npy_strings(bytes: &[u8]) -> Result<Vec<String>, DistillError> {
    let hdr = parse_npy_header(bytes)?;
    if hdr.shape.len() != 1 {
        return Err(DistillError::Shape {
            name: "names",
            expected: "(nv,)".to_string(),
            got: hdr.shape,
        });
    }
    let count = hdr.shape[0];
    let data = &bytes[hdr.data_offset..];
    if let Some(width_str) = hdr
        .descr
        .strip_prefix("<U")
        .or_else(|| hdr.descr.strip_prefix("=U"))
    {
        let width: usize = width_str
            .parse()
            .map_err(|_| DistillError::Format(format!("invalid unicode descr `{}`", hdr.descr)))?;
        let stride = width * 4;
        if data.len() < count * stride {
            return Err(DistillError::Format("truncated <U npy string array".to_string()));
        }
        let mut out = Vec::with_capacity(count);
        for i in 0..count {
            let item = &data[i * stride..(i + 1) * stride];
            let mut s = String::new();
            for ch_bytes in item.chunks_exact(4) {
                let cp = u32::from_le_bytes(ch_bytes.try_into().unwrap());
                if cp == 0 {
                    break;
                }
                if let Some(c) = char::from_u32(cp) {
                    s.push(c);
                }
            }
            out.push(s);
        }
        Ok(out)
    } else if let Some(width_str) = hdr
        .descr
        .strip_prefix("|S")
        .or_else(|| hdr.descr.strip_prefix("<S"))
    {
        let width: usize = width_str
            .parse()
            .map_err(|_| DistillError::Format(format!("invalid bytes descr `{}`", hdr.descr)))?;
        if data.len() < count * width {
            return Err(DistillError::Format("truncated |S npy string array".to_string()));
        }
        let mut out = Vec::with_capacity(count);
        for i in 0..count {
            let item = &data[i * width..(i + 1) * width];
            let len = item.iter().position(|&b| b == 0).unwrap_or(width);
            let s = String::from_utf8_lossy(&item[..len]).into_owned();
            out.push(s);
        }
        Ok(out)
    } else {
        Err(DistillError::Format(format!(
            "unsupported string npy descr `{}`",
            hdr.descr
        )))
    }
}
