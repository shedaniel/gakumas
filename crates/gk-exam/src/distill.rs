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
use smallvec::SmallVec;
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
///   (`[nv, 3, h1]`, interleaved by card so all 3 zones for a deck's ~20 active cards
///   stay hot in L1/L2 cache).
/// - Runtime-dispatched AVX2+FMA kernels accelerate the standard `(h1=128, h2=64)` layout
///   with register-resident Layer-2 accumulators fused into Layer-3 and parent-sibling
///   incremental Layer-1 updates (`prepare_base` / `value_from_base`).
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
    fast_128_64: bool,
    use_avx2: bool,
    /// `[n_dense, h1]` row-major, folded `w1[i, j] / sd[i]`.
    w1_dense: Vec<f32>,
    /// `[h1]`, folded `b1[j] - sum_i (mu[i] / sd[i]) * w1[i, j]`.
    b1_eff: Vec<f32>,
    /// `[nv, 3, h1]` row-major, pre-projected embeddings interleaved by card
    /// (`((v * 3) + z) * h1`, z: 0=deck, 1=hand, 2=discard+held).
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

/// Reusable scratch buffers for zero-allocation forward passes and parent-sibling
/// incremental Layer-1 evaluation (with 2-slot `turn_over` schedule cache) inside rollouts.
#[derive(Debug, Clone)]
pub struct DistillScratch {
    pub dense: [f32; N_DENSE],
    pub a1: Vec<f32>,
    pub a2: Vec<f32>,
    // 2-slot parent-sibling base cache (slot 0 = turn_over false, slot 1 = turn_over true)
    base_dense: [[f32; N_DENSE]; 2],
    base_turn: usize,
    base_max_turns: usize,
    base_mults_len: usize,
    base_left: [usize; 2],
    base_tot: [f64; 2],
    has_slot: [bool; 2],
    base_a1: [Vec<f32>; 2],
    // Reusable State buffers for zero-allocation playouts across rollouts
    pub(crate) cand_state: Option<Box<State>>,
    pub(crate) best_state: Option<Box<State>>,
}

impl DistillScratch {
    pub fn new(model: &DistillModel) -> Self {
        let h1 = model.h1;
        Self {
            dense: [0.0; N_DENSE],
            a1: vec![0.0; h1],
            a2: vec![0.0; model.h2],
            base_dense: [[0.0; N_DENSE]; 2],
            base_turn: 0,
            base_max_turns: 0,
            base_mults_len: 0,
            base_left: [0; 2],
            base_tot: [1.0; 2],
            has_slot: [false; 2],
            base_a1: [vec![0.0; h1], vec![0.0; h1]],
            cand_state: None,
            best_state: None,
        }
    }
}

#[repr(C, align(32))]
struct Aligned128([f32; 128]);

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
    if s.pct.is_empty() {
        out[57..77].fill(0.0);
    } else {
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
    }

    // 77..82: 5 STANCES ("", "strength", "preserve", "fullpower", "lazy")
    // Note: learned.py literally has "lazy" while sim.py uses "leisure", so slot 4 is always 0.0.
    out[77] = if s.stance.is_none() { 1.0 } else { 0.0 };
    out[78] = if s.stance == Some(StanceKind::Strength) { 1.0 } else { 0.0 };
    out[79] = if s.stance == Some(StanceKind::Preserve) { 1.0 } else { 0.0 };
    out[80] = if s.stance == Some(StanceKind::Fullpower) { 1.0 } else { 0.0 };
    out[81] = 0.0;
}

/// Encode `State` into `scratch.dense` while reusing turn-schedule features (`0..4`, `17..26`,
/// `left`, `tot`) from `base_dense[slot]` whenever `(turn, max_turns, mults.len(), turn_over)` match.
#[inline]
fn encode_dense_from_slot(s: &State, slot: usize, scratch: &mut DistillScratch) {
    if s.turn != scratch.base_turn
        || s.max_turns != scratch.base_max_turns
        || s.mults.len() != scratch.base_mults_len
        || (s.turn_over as usize) != slot
    {
        encode_dense(s, &mut scratch.dense);
        return;
    }

    let left = scratch.base_left[slot];
    let tot = scratch.base_tot[slot];
    let out = &mut scratch.dense;

    // 0..4 and 17..26 depend strictly on (turn, max_turns, mults, turn_over)
    out[0..4].copy_from_slice(&scratch.base_dense[slot][0..4]);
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
    out[17..26].copy_from_slice(&scratch.base_dense[slot][17..26]);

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
    let mut idx = 44;
    for tb in LEARNED_TBUFFS {
        out[idx] = s.tbuff[tb as usize] as f32;
        idx += 1;
    }

    // 57..77: 10 PCTS × (sum_val, sum_val_x_min_turns)
    if s.pct.is_empty() {
        out[57..77].fill(0.0);
    } else {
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
    }

    // 77..82: 5 STANCES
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

        // Pre-project each zone's card embeddings interleaved by card:
        // proj[((v * 3) + z) * h1 + j] = sum_k emb[v, k] * w1[nd + z*d + k, j]
        let mut proj = vec![0.0f32; nv * 3 * h1];
        let mut acc_f64 = vec![0.0f64; h1];
        for v in 0..nv {
            let emb_off = v * emb_dim;
            for z in 0..3 {
                acc_f64.fill(0.0);
                let w_row_base = n_dense + z * emb_dim;
                for k in 0..emb_dim {
                    let evk = emb[emb_off + k] as f64;
                    let w_off = (w_row_base + k) * h1;
                    for j in 0..h1 {
                        acc_f64[j] += evk * (w1[w_off + j] as f64);
                    }
                }
                let dst_off = (v * 3 + z) * h1;
                for j in 0..h1 {
                    proj[dst_off + j] = acc_f64[j] as f32;
                }
            }
        }

        let mut vocab_index = HashMap::with_capacity(nv);
        for (i, name) in names.iter().enumerate() {
            vocab_index.insert(name.clone(), i as u32);
        }

        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        let use_avx2 =
            std::arch::is_x86_feature_detected!("avx2") && std::arch::is_x86_feature_detected!("fma");
        #[cfg(not(any(target_arch = "x86", target_arch = "x86_64")))]
        let use_avx2 = false;

        Ok(Self {
            vocab_names: names,
            vocab_index,
            nv,
            n_dense,
            emb_dim,
            h1,
            h2,
            qmode,
            fast_128_64: h1 == 128 && h2 == 64,
            use_avx2,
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

    #[inline]
    fn proj_offset(&self, v: usize, z: usize) -> usize {
        (v * 3 + z) * self.h1
    }

    /// Precompute `b1_eff + parent zone projections` once before scoring all sibling actions.
    /// Call `value_from_base(parent, child, map, scratch)` for each sibling child state.
    #[inline]
    pub fn prepare_base(&self, parent: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) {
        scratch.has_slot = [false, false];
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        if self.fast_128_64 && self.use_avx2 {
            let proj = self.proj.as_ptr();
            let mut ptrs = SmallVec::<[*const f32; 64]>::new();
            for &inst in &parent.deck {
                let v = map.get(parent.cards[inst]);
                // SAFETY: `v < nv`, `proj.len() == nv * 3 * 128`.
                ptrs.push(unsafe { proj.add((v * 3) * 128) });
            }
            for &inst in &parent.hand {
                let v = map.get(parent.cards[inst]);
                ptrs.push(unsafe { proj.add((v * 3 + 1) * 128) });
            }
            for &inst in parent.discard.iter().chain(parent.held.iter()) {
                let v = map.get(parent.cards[inst]);
                ptrs.push(unsafe { proj.add((v * 3 + 2) * 128) });
            }
            // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128.
            unsafe {
                simd_x86::init_base_zones_128_avx2(
                    self.b1_eff.as_ptr(),
                    &ptrs,
                    scratch.base_a1[0].as_mut_ptr(),
                );
            }
            return;
        }
        self.prepare_base_generic(parent, map, scratch);
    }

    fn prepare_base_generic(&self, parent: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) {
        let h1 = self.h1;
        let base = &mut scratch.base_a1[0][..h1];
        base.copy_from_slice(&self.b1_eff);
        for &inst in &parent.deck {
            let off = self.proj_offset(map.get(parent.cards[inst]), 0);
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                base[j] += row[j];
            }
        }
        for &inst in &parent.hand {
            let off = self.proj_offset(map.get(parent.cards[inst]), 1);
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                base[j] += row[j];
            }
        }
        for &inst in parent.discard.iter().chain(parent.held.iter()) {
            let off = self.proj_offset(map.get(parent.cards[inst]), 2);
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                base[j] += row[j];
            }
        }
    }

    /// Populate schedule indices (`1, 2, 3, 17..26`) for `slot` (`turn_over = slot == 1`) from `child`.
    fn fill_schedule_slot(child: &State, slot: usize, scratch: &mut DistillScratch) {
        let start = if child.turn_over {
            child.turn
        } else {
            child.turn.saturating_sub(1)
        };
        let end = child.max_turns.min(child.mults.len());
        let fut = if start < end {
            &child.mults[start..end]
        } else {
            &[]
        };
        let left = fut.len();
        let raw_tot: f64 = fut.iter().sum();
        let tot = if raw_tot == 0.0 { 1.0 } else { raw_tot };
        let max_t = child.max_turns.max(1) as f64;

        scratch.base_left[slot] = left;
        scratch.base_tot[slot] = tot;
        let bd = &mut scratch.base_dense[slot];
        bd[1] = left as f32;
        bd[2] = (left as f64 / max_t) as f32;
        bd[3] = if child.turn_over { 1.0 } else { 0.0 };
        bd[17] = (tot / left.max(1) as f64) as f32;
        for i in 0..AHEAD {
            bd[18 + i] = if i < left {
                (fut[i] / tot) as f32
            } else {
                0.0
            };
        }
    }

    /// Zero-allocation raw network output for a child state `child` produced by applying one action
    /// to `parent` (after `prepare_base(parent, map, scratch)`).
    ///
    /// - Reuses `b1_eff + parent zone projections`, applying only the 1–2 card deltas for typical
    ///   plays (falling back cleanly to exact `raw_single` when `cards` was mutated in-place).
    /// - Maintains a 2-slot `turn_over` schedule cache (`slot 0 = false`, `slot 1 = true`) so
    ///   even turns mixing `ExtraPlay` (`turn_over=false`) and terminal plays (`turn_over=true`)
    ///   pay the 12-feature turn-schedule shift at most ONCE per turn, leaving ~5–7 dense deltas
    ///   per sibling.
    #[inline]
    pub fn raw_from_base(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) -> f32 {
        if child.cards.as_slice() != parent.cards.as_slice() {
            return self.raw_single(child, map, scratch);
        }
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        if self.fast_128_64 && self.use_avx2 {
            let mut add_ptrs = SmallVec::<[*const f32; 32]>::new();
            let mut sub_ptrs = SmallVec::<[*const f32; 32]>::new();
            self.collect_zone_deltas_ptrs(parent, child, map, &mut add_ptrs, &mut sub_ptrs);

            let slot = child.turn_over as usize;
            let other = 1 - slot;

            // Case 1: Very first sibling for this parent
            if !scratch.has_slot[0] && !scratch.has_slot[1] {
                encode_dense(child, &mut scratch.base_dense[slot]);
                Self::init_first_slot_meta(child, slot, scratch);
                let src_zones = scratch.base_a1[0].as_ptr();
                let dst_slot = scratch.base_a1[slot].as_mut_ptr();
                // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
                return unsafe {
                    simd_x86::eval_first_sibling_128_64_avx2(
                        src_zones,
                        dst_slot,
                        &scratch.base_dense[slot],
                        self.w1_dense.as_ptr(),
                        &add_ptrs,
                        &sub_ptrs,
                        self.w2.as_ptr(),
                        self.b2.as_ptr(),
                        self.w3.as_ptr(),
                        self.b3,
                        self.ysd,
                        self.ymu,
                    )
                };
            }

            // Case 2: Opposite `turn_over` slot seen for the first time on the same turn schedule
            let use_slot = if scratch.has_slot[slot] {
                slot
            } else if child.turn == scratch.base_turn
                && child.max_turns == scratch.base_max_turns
                && child.mults.len() == scratch.base_mults_len
            {
                scratch.base_dense[slot] = scratch.base_dense[other];
                Self::fill_schedule_slot(child, slot, scratch);
                scratch.has_slot[slot] = true;
                // Build `base_a1[slot]` from `base_a1[other]` using only the <=12 schedule deltas
                let w1p = self.w1_dense.as_ptr();
                let mut sched_ops = SmallVec::<[(*const f32, f32); 16]>::new();
                for &idx in &[1usize, 2, 3, 17, 18, 19, 20, 21, 22, 23, 24, 25] {
                    let d = scratch.base_dense[slot][idx] - scratch.base_dense[other][idx];
                    if d != 0.0 {
                        sched_ops.push((unsafe { w1p.add(idx * 128) }, d));
                    }
                }
                let (s0, s1) = scratch.base_a1.split_at_mut(1);
                let (src_a1, dst_a1) = if other == 0 {
                    (s0[0].as_ptr(), s1[0].as_mut_ptr())
                } else {
                    (s1[0].as_ptr(), s0[0].as_mut_ptr())
                };
                unsafe {
                    simd_x86::apply_ops_128_avx2(src_a1, dst_a1, &sched_ops);
                }
                slot
            } else {
                other
            };

            encode_dense_from_slot(child, use_slot, scratch);
            // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
            return unsafe {
                simd_x86::eval_next_sibling_128_64_avx2(
                    scratch.base_a1[use_slot].as_ptr(),
                    &scratch.dense,
                    &scratch.base_dense[use_slot],
                    self.w1_dense.as_ptr(),
                    &add_ptrs,
                    &sub_ptrs,
                    self.w2.as_ptr(),
                    self.b2.as_ptr(),
                    self.w3.as_ptr(),
                    self.b3,
                    self.ysd,
                    self.ymu,
                )
            };
        }
        self.raw_from_base_generic(parent, child, map, scratch)
    }

    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    fn collect_zone_deltas_ptrs(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        add_ptrs: &mut SmallVec<[*const f32; 32]>,
        sub_ptrs: &mut SmallVec<[*const f32; 32]>,
    ) {
        let proj = self.proj.as_ptr();
        let h1 = self.h1;
        // SAFETY: `v < nv`, `proj.len() == nv * 3 * h1`; caller checked `child.cards == parent.cards`.
        unsafe {
            // Deck (zone 0)
            let pd = parent.deck.as_slice();
            let cd = child.deck.as_slice();
            if cd != pd {
                if cd.len() < pd.len() && &pd[..cd.len()] == cd {
                    for &inst in &pd[cd.len()..] {
                        let v = map.get(parent.cards[inst]);
                        sub_ptrs.push(proj.add((v * 3) * h1));
                    }
                } else if cd.len() > pd.len() && &cd[..pd.len()] == pd {
                    for &inst in &cd[pd.len()..] {
                        let v = map.get(child.cards[inst]);
                        add_ptrs.push(proj.add((v * 3) * h1));
                    }
                } else {
                    for &inst in pd {
                        let v = map.get(parent.cards[inst]);
                        sub_ptrs.push(proj.add((v * 3) * h1));
                    }
                    for &inst in cd {
                        let v = map.get(child.cards[inst]);
                        add_ptrs.push(proj.add((v * 3) * h1));
                    }
                }
            }

            // Hand (zone 1)
            let ph = parent.hand.as_slice();
            let ch = child.hand.as_slice();
            if ch != ph {
                let pl = ph.len();
                let cl = ch.len();
                let mut handled = false;
                if pl > 0 && cl >= pl - 1 {
                    let mut pos = 0;
                    while pos < pl && pos < cl && ph[pos] == ch[pos] {
                        pos += 1;
                    }
                    if pos == pl {
                        for &inst in &ch[pl..] {
                            let v = map.get(child.cards[inst]);
                            add_ptrs.push(proj.add((v * 3 + 1) * h1));
                        }
                        handled = true;
                    } else if &ph[pos + 1..] == &ch[pos..pl - 1] {
                        let v = map.get(parent.cards[ph[pos]]);
                        sub_ptrs.push(proj.add((v * 3 + 1) * h1));
                        for &inst in &ch[pl - 1..] {
                            let v2 = map.get(child.cards[inst]);
                            add_ptrs.push(proj.add((v2 * 3 + 1) * h1));
                        }
                        handled = true;
                    }
                }
                if !handled {
                    for &inst in ph {
                        let v = map.get(parent.cards[inst]);
                        sub_ptrs.push(proj.add((v * 3 + 1) * h1));
                    }
                    for &inst in ch {
                        let v = map.get(child.cards[inst]);
                        add_ptrs.push(proj.add((v * 3 + 1) * h1));
                    }
                }
            }

            // Discard + Held (zone 2)
            let pdis = parent.discard.as_slice();
            let cdis = child.discard.as_slice();
            if cdis != pdis {
                if cdis.len() > pdis.len() && &cdis[..pdis.len()] == pdis {
                    for &inst in &cdis[pdis.len()..] {
                        let v = map.get(child.cards[inst]);
                        add_ptrs.push(proj.add((v * 3 + 2) * h1));
                    }
                } else if cdis.len() < pdis.len() && &pdis[..cdis.len()] == cdis {
                    for &inst in &pdis[cdis.len()..] {
                        let v = map.get(parent.cards[inst]);
                        sub_ptrs.push(proj.add((v * 3 + 2) * h1));
                    }
                } else {
                    for &inst in pdis {
                        let v = map.get(parent.cards[inst]);
                        sub_ptrs.push(proj.add((v * 3 + 2) * h1));
                    }
                    for &inst in cdis {
                        let v = map.get(child.cards[inst]);
                        add_ptrs.push(proj.add((v * 3 + 2) * h1));
                    }
                }
            }
            let pheld = parent.held.as_slice();
            let cheld = child.held.as_slice();
            if cheld != pheld {
                for &inst in pheld {
                    let v = map.get(parent.cards[inst]);
                    sub_ptrs.push(proj.add((v * 3 + 2) * h1));
                }
                for &inst in cheld {
                    let v = map.get(child.cards[inst]);
                    add_ptrs.push(proj.add((v * 3 + 2) * h1));
                }
            }
        }
    }

    /// Zero-allocation value evaluation for a sibling `child` of `parent` (after `prepare_base`).
    #[inline]
    pub fn value_from_base(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) -> f64 {
        if self.qmode {
            return self.raw_from_base(parent, child, map, scratch) as f64;
        }
        if child.done {
            return child.score as f64;
        }
        child.score as f64 + m_left(child) * (self.raw_from_base(parent, child, map, scratch) as f64)
    }

    fn init_first_slot_meta(child: &State, slot: usize, scratch: &mut DistillScratch) {
        let start = if child.turn_over {
            child.turn
        } else {
            child.turn.saturating_sub(1)
        };
        let end = child.max_turns.min(child.mults.len());
        let fut = if start < end {
            &child.mults[start..end]
        } else {
            &[]
        };
        let raw_tot: f64 = fut.iter().sum();
        scratch.base_turn = child.turn;
        scratch.base_max_turns = child.max_turns;
        scratch.base_mults_len = child.mults.len();
        scratch.base_left[slot] = fut.len();
        scratch.base_tot[slot] = if raw_tot == 0.0 { 1.0 } else { raw_tot };
        scratch.has_slot[slot] = true;
    }

    fn raw_from_base_generic(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) -> f32 {
        let h1 = self.h1;
        let h2 = self.h2;
        let slot = child.turn_over as usize;
        let other = 1 - slot;

        if !scratch.has_slot[0] && !scratch.has_slot[1] {
            encode_dense(child, &mut scratch.base_dense[slot]);
            Self::init_first_slot_meta(child, slot, scratch);
            if slot == 1 {
                let (s0, s1) = scratch.base_a1.split_at_mut(1);
                s1[0][..h1].copy_from_slice(&s0[0][..h1]);
            }
            let combined = &mut scratch.base_a1[slot][..h1];
            for (i, &x) in scratch.base_dense[slot].iter().enumerate() {
                if x != 0.0 {
                    let row = &self.w1_dense[i * h1..(i + 1) * h1];
                    for j in 0..h1 {
                        combined[j] += x * row[j];
                    }
                }
            }
            scratch.a1[..h1].copy_from_slice(combined);
        } else {
            let use_slot = if scratch.has_slot[slot] {
                slot
            } else if child.turn == scratch.base_turn
                && child.max_turns == scratch.base_max_turns
                && child.mults.len() == scratch.base_mults_len
            {
                scratch.base_dense[slot] = scratch.base_dense[other];
                Self::fill_schedule_slot(child, slot, scratch);
                scratch.has_slot[slot] = true;
                let (s0, s1) = scratch.base_a1.split_at_mut(1);
                let (src, dst) = if other == 0 {
                    (&s0[0][..h1], &mut s1[0][..h1])
                } else {
                    (&s1[0][..h1], &mut s0[0][..h1])
                };
                dst.copy_from_slice(src);
                for &idx in &[1usize, 2, 3, 17, 18, 19, 20, 21, 22, 23, 24, 25] {
                    let d = scratch.base_dense[slot][idx] - scratch.base_dense[other][idx];
                    if d != 0.0 {
                        let row = &self.w1_dense[idx * h1..(idx + 1) * h1];
                        for j in 0..h1 {
                            dst[j] += d * row[j];
                        }
                    }
                }
                slot
            } else {
                other
            };
            encode_dense_from_slot(child, use_slot, scratch);
            let a1 = &mut scratch.a1[..h1];
            a1.copy_from_slice(&scratch.base_a1[use_slot][..h1]);
            for i in 0..N_DENSE {
                let d = scratch.dense[i] - scratch.base_dense[use_slot][i];
                if d != 0.0 {
                    let row = &self.w1_dense[i * h1..(i + 1) * h1];
                    for j in 0..h1 {
                        a1[j] += d * row[j];
                    }
                }
            }
        }

        // Apply zone deltas relative to `parent` (caller verified `child.cards == parent.cards`)
        {
            let a1 = &mut scratch.a1[..h1];
            // Deck (zone 0)
            let pd = parent.deck.as_slice();
            let cd = child.deck.as_slice();
            if cd != pd {
                if cd.len() < pd.len() && &pd[..cd.len()] == cd {
                    for &inst in &pd[cd.len()..] {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 0);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                } else if cd.len() > pd.len() && &cd[..pd.len()] == pd {
                    for &inst in &cd[pd.len()..] {
                        let off = self.proj_offset(map.get(child.cards[inst]), 0);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                } else {
                    for &inst in pd {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 0);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                    for &inst in cd {
                        let off = self.proj_offset(map.get(child.cards[inst]), 0);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                }
            }

            // Hand (zone 1)
            let ph = parent.hand.as_slice();
            let ch = child.hand.as_slice();
            if ch != ph {
                let pl = ph.len();
                let cl = ch.len();
                let mut handled = false;
                if pl > 0 && cl >= pl - 1 {
                    let mut pos = 0;
                    while pos < pl && pos < cl && ph[pos] == ch[pos] {
                        pos += 1;
                    }
                    if pos == pl {
                        for &inst in &ch[pl..] {
                            let off = self.proj_offset(map.get(child.cards[inst]), 1);
                            let row = &self.proj[off..off + h1];
                            for j in 0..h1 {
                                a1[j] += row[j];
                            }
                        }
                        handled = true;
                    } else if &ph[pos + 1..] == &ch[pos..pl - 1] {
                        let off = self.proj_offset(map.get(parent.cards[ph[pos]]), 1);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                        for &inst in &ch[pl - 1..] {
                            let off = self.proj_offset(map.get(child.cards[inst]), 1);
                            let row = &self.proj[off..off + h1];
                            for j in 0..h1 {
                                a1[j] += row[j];
                            }
                        }
                        handled = true;
                    }
                }
                if !handled {
                    for &inst in ph {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 1);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                    for &inst in ch {
                        let off = self.proj_offset(map.get(child.cards[inst]), 1);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                }
            }

            // Discard + Held (zone 2)
            let pdis = parent.discard.as_slice();
            let cdis = child.discard.as_slice();
            if cdis != pdis {
                if cdis.len() > pdis.len() && &cdis[..pdis.len()] == pdis {
                    for &inst in &cdis[pdis.len()..] {
                        let off = self.proj_offset(map.get(child.cards[inst]), 2);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                } else if cdis.len() < pdis.len() && &pdis[..cdis.len()] == cdis {
                    for &inst in &pdis[cdis.len()..] {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 2);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                } else {
                    for &inst in pdis {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 2);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                    for &inst in cdis {
                        let off = self.proj_offset(map.get(child.cards[inst]), 2);
                        let row = &self.proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                }
            }
            let pheld = parent.held.as_slice();
            let cheld = child.held.as_slice();
            if cheld != pheld {
                for &inst in pheld {
                    let off = self.proj_offset(map.get(parent.cards[inst]), 2);
                    let row = &self.proj[off..off + h1];
                    for j in 0..h1 {
                        a1[j] -= row[j];
                    }
                }
                for &inst in cheld {
                    let off = self.proj_offset(map.get(child.cards[inst]), 2);
                    let row = &self.proj[off..off + h1];
                    for j in 0..h1 {
                        a1[j] += row[j];
                    }
                }
            }
        }

        // Layer 2 + Layer 3
        let a1 = &scratch.a1[..h1];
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
        let mut acc = self.b3;
        for j in 0..h2 {
            let v = a2[j];
            if v > 0.0 {
                acc += v * self.w3[j];
            }
        }
        acc * self.ysd + self.ymu
    }

    /// Zero-allocation raw network output for one `State`.
    #[inline]
    pub fn raw_single(&self, s: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) -> f32 {
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        if self.fast_128_64 && self.use_avx2 {
            encode_dense(s, &mut scratch.dense);
            let proj = self.proj.as_ptr();
            let mut add_ptrs = SmallVec::<[*const f32; 64]>::new();
            for &inst in &s.deck {
                let v = map.get(s.cards[inst]);
                add_ptrs.push(unsafe { proj.add((v * 3) * 128) });
            }
            for &inst in &s.hand {
                let v = map.get(s.cards[inst]);
                add_ptrs.push(unsafe { proj.add((v * 3 + 1) * 128) });
            }
            for &inst in s.discard.iter().chain(s.held.iter()) {
                let v = map.get(s.cards[inst]);
                add_ptrs.push(unsafe { proj.add((v * 3 + 2) * 128) });
            }
            // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
            return unsafe {
                simd_x86::eval_single_128_64_avx2(
                    self.b1_eff.as_ptr(),
                    &scratch.dense,
                    self.w1_dense.as_ptr(),
                    &add_ptrs,
                    self.w2.as_ptr(),
                    self.b2.as_ptr(),
                    self.w3.as_ptr(),
                    self.b3,
                    self.ysd,
                    self.ymu,
                )
            };
        }

        encode_dense(s, &mut scratch.dense);
        let h1 = self.h1;
        let h2 = self.h2;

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
            let off = self.proj_offset(map.get(s.cards[inst]), 0);
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }
        for &inst in &s.hand {
            let off = self.proj_offset(map.get(s.cards[inst]), 1);
            let row = &self.proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }
        for &inst in s.discard.iter().chain(s.held.iter()) {
            let off = self.proj_offset(map.get(s.cards[inst]), 2);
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

// ───────────────────────────── AVX2+FMA fast-path kernels (h1=128, h2=64) ─────────────────────────────
//
// Pure, zero-call, zero-`vzeroupper` compute kernels: all control logic (`encode_dense`,
// slice comparisons, `PoolVocabMap` lookups) executes in standard Rust outside these functions
// so LLVM keeps the AVX2 kernels tiny (~1 KB) with zero register spills or AVX/SSE transitions.

#[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
mod simd_x86 {
    #[cfg(target_arch = "x86")]
    use std::arch::x86::*;
    #[cfg(target_arch = "x86_64")]
    use std::arch::x86_64::*;
    use std::mem::MaybeUninit;

    use super::{Aligned128, N_DENSE};

    #[test]
    fn grouped_masks_match_ordered_logits_and_actions() {
        if !is_x86_feature_detected!("avx2") || !is_x86_feature_detected!("fma") {
            return;
        }
        // Independent scalar reference for the original eight-lane reduction.
        let mut seed = 41u32;
        let mut sample = || {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            (seed as i32 as f32) / 2147483648.0
        };
        let w2: [f32; 128 * 64] = std::array::from_fn(|_| sample());
        let b2: [f32; 64] = std::array::from_fn(|_| sample());
        let w3: [f32; 64] = std::array::from_fn(|_| sample());
        for round in 0..64 {
            let mut expected = (0, f32::NEG_INFINITY);
            let mut actual = expected;
            for action in 0..6 {
                let input: [f32; 128] = std::array::from_fn(|i| match round {
                    0 => 0.0, // all tied, first action wins
                    1 => 1.0,
                    2 => ((i + action) % 32 == 31) as u8 as f32,
                    _ => sample(),
                });
                let mut hidden = b2;
                for (&x, row) in input.iter().zip(w2.chunks_exact(64)) {
                    if x > 0.0 {
                        for (h, &w) in hidden.iter_mut().zip(row) {
                            *h = x.mul_add(w, *h);
                        }
                    }
                }
                let mut sums = [0.0; 16];
                for i in 0..64 {
                    let x = hidden[i].max(0.0);
                    sums[i % 16] = if i < 16 {
                        x * w3[i]
                    } else {
                        x.mul_add(w3[i], sums[i % 16])
                    };
                }
                for width in [8, 4] {
                    for i in 0..width {
                        sums[i] += sums[i + width];
                    }
                }
                let dot = (sums[0] + sums[1]) + (sums[2] + sums[3]);
                let reference = (dot + 0.31) * 1.23 - 0.73;
                // SAFETY: feature checks above and fixed-size input arrays.
                let logit = unsafe {
                    relu_l2_l3_128_64(
                        input.as_ptr(), w2.as_ptr(), b2.as_ptr(), w3.as_ptr(), 0.31, 1.23, -0.73,
                    )
                };
                assert_eq!(reference.to_bits(), logit.to_bits());
                if reference > expected.1 {
                    expected = (action, reference);
                }
                if logit > actual.1 {
                    actual = (action, logit);
                }
            }
            assert_eq!(actual.0, expected.0);
        }
    }

    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn copy_128_ptr(dst: *mut f32, src: *const f32) {
        let mut k = 0usize;
        while k < 128 {
            let v0 = _mm256_loadu_ps(src.add(k));
            let v1 = _mm256_loadu_ps(src.add(k + 8));
            let v2 = _mm256_loadu_ps(src.add(k + 16));
            let v3 = _mm256_loadu_ps(src.add(k + 24));
            _mm256_storeu_ps(dst.add(k), v0);
            _mm256_storeu_ps(dst.add(k + 8), v1);
            _mm256_storeu_ps(dst.add(k + 16), v2);
            _mm256_storeu_ps(dst.add(k + 24), v3);
            k += 32;
        }
    }

    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn add_128_ptr(dst: *mut f32, src: *const f32) {
        let mut k = 0usize;
        while k < 128 {
            let d0 = _mm256_loadu_ps(dst.add(k));
            let d1 = _mm256_loadu_ps(dst.add(k + 8));
            let d2 = _mm256_loadu_ps(dst.add(k + 16));
            let d3 = _mm256_loadu_ps(dst.add(k + 24));
            let s0 = _mm256_loadu_ps(src.add(k));
            let s1 = _mm256_loadu_ps(src.add(k + 8));
            let s2 = _mm256_loadu_ps(src.add(k + 16));
            let s3 = _mm256_loadu_ps(src.add(k + 24));
            _mm256_storeu_ps(dst.add(k), _mm256_add_ps(d0, s0));
            _mm256_storeu_ps(dst.add(k + 8), _mm256_add_ps(d1, s1));
            _mm256_storeu_ps(dst.add(k + 16), _mm256_add_ps(d2, s2));
            _mm256_storeu_ps(dst.add(k + 24), _mm256_add_ps(d3, s3));
            k += 32;
        }
    }

    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn sub_128_ptr(dst: *mut f32, src: *const f32) {
        let mut k = 0usize;
        while k < 128 {
            let d0 = _mm256_loadu_ps(dst.add(k));
            let d1 = _mm256_loadu_ps(dst.add(k + 8));
            let d2 = _mm256_loadu_ps(dst.add(k + 16));
            let d3 = _mm256_loadu_ps(dst.add(k + 24));
            let s0 = _mm256_loadu_ps(src.add(k));
            let s1 = _mm256_loadu_ps(src.add(k + 8));
            let s2 = _mm256_loadu_ps(src.add(k + 16));
            let s3 = _mm256_loadu_ps(src.add(k + 24));
            _mm256_storeu_ps(dst.add(k), _mm256_sub_ps(d0, s0));
            _mm256_storeu_ps(dst.add(k + 8), _mm256_sub_ps(d1, s1));
            _mm256_storeu_ps(dst.add(k + 16), _mm256_sub_ps(d2, s2));
            _mm256_storeu_ps(dst.add(k + 24), _mm256_sub_ps(d3, s3));
            k += 32;
        }
    }

    /// Fused Layer 2 (`ReLU(a1) @ w2 + b2`) + Layer 3 (`ReLU(a2) · w3 + b3`) + denormalize.
    /// Keeps all 64 `a2` accumulators in 8 AVX2 registers (`ymm0..ymm7`) for the entire pass.
    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn relu_l2_l3_128_64(
        a1: *const f32,
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        let zero = _mm256_setzero_ps();
        let mut acc0 = _mm256_loadu_ps(b2);
        let mut acc1 = _mm256_loadu_ps(b2.add(8));
        let mut acc2 = _mm256_loadu_ps(b2.add(16));
        let mut acc3 = _mm256_loadu_ps(b2.add(24));
        let mut acc4 = _mm256_loadu_ps(b2.add(32));
        let mut acc5 = _mm256_loadu_ps(b2.add(40));
        let mut acc6 = _mm256_loadu_ps(b2.add(48));
        let mut acc7 = _mm256_loadu_ps(b2.add(56));

        let mut chunk = 0usize;
        while chunk < 128 {
            // Combine four masks before walking the set bits. This removes
            // three unpredictable loop exits without regrouping any FMAs.
            let mut mask = 0u32;
            for offset in [0, 8, 16, 24] {
                let v = _mm256_loadu_ps(a1.add(chunk + offset));
                let positive = _mm256_cmp_ps(v, zero, _CMP_GT_OQ);
                mask |= (_mm256_movemask_ps(positive) as u32) << offset;
            }
            while mask != 0 {
                let b = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                let i = chunk + b;
                let vv = _mm256_set1_ps(*a1.add(i));
                let row = w2.add(i * 64);
                acc0 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row), acc0);
                acc1 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(8)), acc1);
                acc2 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(16)), acc2);
                acc3 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(24)), acc3);
                acc4 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(32)), acc4);
                acc5 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(40)), acc5);
                acc6 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(48)), acc6);
                acc7 = _mm256_fmadd_ps(vv, _mm256_loadu_ps(row.add(56)), acc7);
            }
            chunk += 32;
        }

        // Fused Layer 3: ReLU(a2) · w3 + b3
        let mut s0 = _mm256_mul_ps(_mm256_max_ps(acc0, zero), _mm256_loadu_ps(w3));
        let mut s1 = _mm256_mul_ps(_mm256_max_ps(acc1, zero), _mm256_loadu_ps(w3.add(8)));
        s0 = _mm256_fmadd_ps(_mm256_max_ps(acc2, zero), _mm256_loadu_ps(w3.add(16)), s0);
        s1 = _mm256_fmadd_ps(_mm256_max_ps(acc3, zero), _mm256_loadu_ps(w3.add(24)), s1);
        s0 = _mm256_fmadd_ps(_mm256_max_ps(acc4, zero), _mm256_loadu_ps(w3.add(32)), s0);
        s1 = _mm256_fmadd_ps(_mm256_max_ps(acc5, zero), _mm256_loadu_ps(w3.add(40)), s1);
        s0 = _mm256_fmadd_ps(_mm256_max_ps(acc6, zero), _mm256_loadu_ps(w3.add(48)), s0);
        s1 = _mm256_fmadd_ps(_mm256_max_ps(acc7, zero), _mm256_loadu_ps(w3.add(56)), s1);

        let sum8 = _mm256_add_ps(s0, s1);
        let hi = _mm256_extractf128_ps(sum8, 1);
        let lo = _mm256_castps256_ps128(sum8);
        let s4 = _mm_add_ps(lo, hi);
        let shuf = _mm_movehdup_ps(s4);
        let s2 = _mm_add_ps(s4, shuf);
        let shuf2 = _mm_movehl_ps(shuf, s2);
        let s1_scalar = _mm_add_ss(s2, shuf2);
        let dot = _mm_cvtss_f32(s1_scalar);
        (dot + b3) * ysd + ymu
    }

    /// Apply `ops` (`(row_128, alpha)`) onto `src` and store into `dst` using two 64-float
    /// register-resident passes (8 YMM accumulators, zero spills, zero intermediate memory traffic).
    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn apply_ops_128_inner(src: *const f32, dst: *mut f32, ops: &[(*const f32, f32)]) {
        // Half 0: 0..64 in 8 YMM registers
        let mut a0 = _mm256_loadu_ps(src);
        let mut a1 = _mm256_loadu_ps(src.add(8));
        let mut a2 = _mm256_loadu_ps(src.add(16));
        let mut a3 = _mm256_loadu_ps(src.add(24));
        let mut a4 = _mm256_loadu_ps(src.add(32));
        let mut a5 = _mm256_loadu_ps(src.add(40));
        let mut a6 = _mm256_loadu_ps(src.add(48));
        let mut a7 = _mm256_loadu_ps(src.add(56));
        for &(row, alpha) in ops {
            let va = _mm256_set1_ps(alpha);
            a0 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row), a0);
            a1 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(8)), a1);
            a2 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(16)), a2);
            a3 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(24)), a3);
            a4 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(32)), a4);
            a5 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(40)), a5);
            a6 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(48)), a6);
            a7 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(56)), a7);
        }
        _mm256_storeu_ps(dst, a0);
        _mm256_storeu_ps(dst.add(8), a1);
        _mm256_storeu_ps(dst.add(16), a2);
        _mm256_storeu_ps(dst.add(24), a3);
        _mm256_storeu_ps(dst.add(32), a4);
        _mm256_storeu_ps(dst.add(40), a5);
        _mm256_storeu_ps(dst.add(48), a6);
        _mm256_storeu_ps(dst.add(56), a7);

        // Half 1: 64..128 in 8 YMM registers
        let mut b0 = _mm256_loadu_ps(src.add(64));
        let mut b1 = _mm256_loadu_ps(src.add(72));
        let mut b2 = _mm256_loadu_ps(src.add(80));
        let mut b3 = _mm256_loadu_ps(src.add(88));
        let mut b4 = _mm256_loadu_ps(src.add(96));
        let mut b5 = _mm256_loadu_ps(src.add(104));
        let mut b6 = _mm256_loadu_ps(src.add(112));
        let mut b7 = _mm256_loadu_ps(src.add(120));
        for &(row, alpha) in ops {
            let va = _mm256_set1_ps(alpha);
            b0 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(64)), b0);
            b1 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(72)), b1);
            b2 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(80)), b2);
            b3 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(88)), b3);
            b4 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(96)), b4);
            b5 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(104)), b5);
            b6 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(112)), b6);
            b7 = _mm256_fmadd_ps(va, _mm256_loadu_ps(row.add(120)), b7);
        }
        _mm256_storeu_ps(dst.add(64), b0);
        _mm256_storeu_ps(dst.add(72), b1);
        _mm256_storeu_ps(dst.add(80), b2);
        _mm256_storeu_ps(dst.add(88), b3);
        _mm256_storeu_ps(dst.add(96), b4);
        _mm256_storeu_ps(dst.add(104), b5);
        _mm256_storeu_ps(dst.add(112), b6);
        _mm256_storeu_ps(dst.add(120), b7);
    }

    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn apply_ops_128_avx2(
        src: *const f32,
        dst: *mut f32,
        ops: &[(*const f32, f32)],
    ) {
        apply_ops_128_inner(src, dst, ops);
    }

    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn init_base_zones_128_avx2(
        b1_eff: *const f32,
        ptrs: &[*const f32],
        base_out: *mut f32,
    ) {
        // Two 64-float register-resident passes: zero intermediate stores to `base_out`
        let mut a0 = _mm256_loadu_ps(b1_eff);
        let mut a1 = _mm256_loadu_ps(b1_eff.add(8));
        let mut a2 = _mm256_loadu_ps(b1_eff.add(16));
        let mut a3 = _mm256_loadu_ps(b1_eff.add(24));
        let mut a4 = _mm256_loadu_ps(b1_eff.add(32));
        let mut a5 = _mm256_loadu_ps(b1_eff.add(40));
        let mut a6 = _mm256_loadu_ps(b1_eff.add(48));
        let mut a7 = _mm256_loadu_ps(b1_eff.add(56));
        for &p in ptrs {
            a0 = _mm256_add_ps(a0, _mm256_loadu_ps(p));
            a1 = _mm256_add_ps(a1, _mm256_loadu_ps(p.add(8)));
            a2 = _mm256_add_ps(a2, _mm256_loadu_ps(p.add(16)));
            a3 = _mm256_add_ps(a3, _mm256_loadu_ps(p.add(24)));
            a4 = _mm256_add_ps(a4, _mm256_loadu_ps(p.add(32)));
            a5 = _mm256_add_ps(a5, _mm256_loadu_ps(p.add(40)));
            a6 = _mm256_add_ps(a6, _mm256_loadu_ps(p.add(48)));
            a7 = _mm256_add_ps(a7, _mm256_loadu_ps(p.add(56)));
        }
        _mm256_storeu_ps(base_out, a0);
        _mm256_storeu_ps(base_out.add(8), a1);
        _mm256_storeu_ps(base_out.add(16), a2);
        _mm256_storeu_ps(base_out.add(24), a3);
        _mm256_storeu_ps(base_out.add(32), a4);
        _mm256_storeu_ps(base_out.add(40), a5);
        _mm256_storeu_ps(base_out.add(48), a6);
        _mm256_storeu_ps(base_out.add(56), a7);

        let mut b0 = _mm256_loadu_ps(b1_eff.add(64));
        let mut b1 = _mm256_loadu_ps(b1_eff.add(72));
        let mut b2 = _mm256_loadu_ps(b1_eff.add(80));
        let mut b3 = _mm256_loadu_ps(b1_eff.add(88));
        let mut b4 = _mm256_loadu_ps(b1_eff.add(96));
        let mut b5 = _mm256_loadu_ps(b1_eff.add(104));
        let mut b6 = _mm256_loadu_ps(b1_eff.add(112));
        let mut b7 = _mm256_loadu_ps(b1_eff.add(120));
        for &p in ptrs {
            b0 = _mm256_add_ps(b0, _mm256_loadu_ps(p.add(64)));
            b1 = _mm256_add_ps(b1, _mm256_loadu_ps(p.add(72)));
            b2 = _mm256_add_ps(b2, _mm256_loadu_ps(p.add(80)));
            b3 = _mm256_add_ps(b3, _mm256_loadu_ps(p.add(88)));
            b4 = _mm256_add_ps(b4, _mm256_loadu_ps(p.add(96)));
            b5 = _mm256_add_ps(b5, _mm256_loadu_ps(p.add(104)));
            b6 = _mm256_add_ps(b6, _mm256_loadu_ps(p.add(112)));
            b7 = _mm256_add_ps(b7, _mm256_loadu_ps(p.add(120)));
        }
        _mm256_storeu_ps(base_out.add(64), b0);
        _mm256_storeu_ps(base_out.add(72), b1);
        _mm256_storeu_ps(base_out.add(80), b2);
        _mm256_storeu_ps(base_out.add(88), b3);
        _mm256_storeu_ps(base_out.add(96), b4);
        _mm256_storeu_ps(base_out.add(104), b5);
        _mm256_storeu_ps(base_out.add(112), b6);
        _mm256_storeu_ps(base_out.add(120), b7);
    }

    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_first_sibling_128_64_avx2(
        src_zones: *const f32,
        dst_slot: *mut f32,
        base_dense: &[f32; N_DENSE],
        w1_dense: *const f32,
        add_ptrs: &[*const f32],
        sub_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        // Collect non-zero dense entries via 8-wide AVX2 mask into stack buffer
        let mut dense_ops = MaybeUninit::<[(*const f32, f32); N_DENSE]>::uninit();
        let ops_ptr = dense_ops.as_mut_ptr() as *mut (*const f32, f32);
        let mut n_ops = 0usize;
        let zero = _mm256_setzero_ps();
        let dp = base_dense.as_ptr();
        let mut base = 0usize;
        while base < 80 {
            let v = _mm256_loadu_ps(dp.add(base));
            let mut mask = _mm256_movemask_ps(_mm256_cmp_ps(v, zero, _CMP_NEQ_OQ)) as u32;
            while mask != 0 {
                let b = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                let idx = base + b;
                ops_ptr.add(n_ops).write((w1_dense.add(idx * 128), *dp.add(idx)));
                n_ops += 1;
            }
            base += 8;
        }
        for idx in 80..N_DENSE {
            let x = *dp.add(idx);
            if x != 0.0 {
                ops_ptr.add(n_ops).write((w1_dense.add(idx * 128), x));
                n_ops += 1;
            }
        }
        let d_slice = std::slice::from_raw_parts(ops_ptr, n_ops);
        apply_ops_128_inner(src_zones, dst_slot, d_slice);

        // Apply zone deltas into aligned stack a1 buffer
        let mut z_ops = MaybeUninit::<[(*const f32, f32); 64]>::uninit();
        let z_ptr = z_ops.as_mut_ptr() as *mut (*const f32, f32);
        let mut n_z = 0usize;
        for &p in sub_ptrs {
            if n_z < 64 {
                z_ptr.add(n_z).write((p, -1.0));
                n_z += 1;
            }
        }
        for &p in add_ptrs {
            if n_z < 64 {
                z_ptr.add(n_z).write((p, 1.0));
                n_z += 1;
            }
        }
        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        if sub_ptrs.len() + add_ptrs.len() <= 64 {
            apply_ops_128_inner(dst_slot, a1p, std::slice::from_raw_parts(z_ptr, n_z));
        } else {
            copy_128_ptr(a1p, dst_slot);
            for &p in sub_ptrs {
                sub_128_ptr(a1p, p);
            }
            for &p in add_ptrs {
                add_128_ptr(a1p, p);
            }
        }
        relu_l2_l3_128_64(a1p, w2, b2, w3, b3, ysd, ymu)
    }

    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_next_sibling_128_64_avx2(
        base_a1: *const f32,
        dense: &[f32; N_DENSE],
        base_dense: &[f32; N_DENSE],
        w1_dense: *const f32,
        add_ptrs: &[*const f32],
        sub_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        // Unified stack op list: dense deltas + zone subs (-1.0) + zone adds (+1.0)
        const MAX_OPS: usize = N_DENSE + 64;
        let mut ops_buf = MaybeUninit::<[(*const f32, f32); MAX_OPS]>::uninit();
        let ops_ptr = ops_buf.as_mut_ptr() as *mut (*const f32, f32);
        let mut n_ops = 0usize;

        let zero = _mm256_setzero_ps();
        let dp = dense.as_ptr();
        let bp = base_dense.as_ptr();
        let mut base = 0usize;
        while base < 80 {
            let cur = _mm256_loadu_ps(dp.add(base));
            let prev = _mm256_loadu_ps(bp.add(base));
            let diff = _mm256_sub_ps(cur, prev);
            let mut mask = _mm256_movemask_ps(_mm256_cmp_ps(diff, zero, _CMP_NEQ_OQ)) as u32;
            while mask != 0 {
                let b = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                let idx = base + b;
                let d = *dp.add(idx) - *bp.add(idx);
                ops_ptr.add(n_ops).write((w1_dense.add(idx * 128), d));
                n_ops += 1;
            }
            base += 8;
        }
        for idx in 80..N_DENSE {
            let d = *dp.add(idx) - *bp.add(idx);
            if d != 0.0 {
                ops_ptr.add(n_ops).write((w1_dense.add(idx * 128), d));
                n_ops += 1;
            }
        }

        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        if n_ops + sub_ptrs.len() + add_ptrs.len() <= MAX_OPS {
            for &p in sub_ptrs {
                ops_ptr.add(n_ops).write((p, -1.0));
                n_ops += 1;
            }
            for &p in add_ptrs {
                ops_ptr.add(n_ops).write((p, 1.0));
                n_ops += 1;
            }
            apply_ops_128_inner(base_a1, a1p, std::slice::from_raw_parts(ops_ptr, n_ops));
        } else {
            apply_ops_128_inner(base_a1, a1p, std::slice::from_raw_parts(ops_ptr, n_ops));
            for &p in sub_ptrs {
                sub_128_ptr(a1p, p);
            }
            for &p in add_ptrs {
                add_128_ptr(a1p, p);
            }
        }
        relu_l2_l3_128_64(a1p, w2, b2, w3, b3, ysd, ymu)
    }

    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_single_128_64_avx2(
        b1_eff: *const f32,
        dense: &[f32; N_DENSE],
        w1_dense: *const f32,
        add_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        const MAX_OPS: usize = N_DENSE + 64;
        let mut ops_buf = MaybeUninit::<[(*const f32, f32); MAX_OPS]>::uninit();
        let ops_ptr = ops_buf.as_mut_ptr() as *mut (*const f32, f32);
        let mut n_ops = 0usize;

        let zero = _mm256_setzero_ps();
        let dp = dense.as_ptr();
        let mut base = 0usize;
        while base < 80 {
            let v = _mm256_loadu_ps(dp.add(base));
            let mut mask = _mm256_movemask_ps(_mm256_cmp_ps(v, zero, _CMP_NEQ_OQ)) as u32;
            while mask != 0 {
                let b = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                let idx = base + b;
                ops_ptr.add(n_ops).write((w1_dense.add(idx * 128), *dp.add(idx)));
                n_ops += 1;
            }
            base += 8;
        }
        for idx in 80..N_DENSE {
            let x = *dp.add(idx);
            if x != 0.0 {
                ops_ptr.add(n_ops).write((w1_dense.add(idx * 128), x));
                n_ops += 1;
            }
        }

        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        if n_ops + add_ptrs.len() <= MAX_OPS {
            for &p in add_ptrs {
                ops_ptr.add(n_ops).write((p, 1.0));
                n_ops += 1;
            }
            apply_ops_128_inner(b1_eff, a1p, std::slice::from_raw_parts(ops_ptr, n_ops));
        } else {
            apply_ops_128_inner(b1_eff, a1p, std::slice::from_raw_parts(ops_ptr, n_ops));
            for &p in add_ptrs {
                add_128_ptr(a1p, p);
            }
        }
        relu_l2_l3_128_64(a1p, w2, b2, w3, b3, ysd, ymu)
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
