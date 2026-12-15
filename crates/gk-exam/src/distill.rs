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
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use gk_rules::{Resource, StanceKind};
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;
use thiserror::Error;

use crate::pool::{CardId, CardPool};
use crate::state::{PctKind, State, TURN_BUFF_COUNT, TurnBuff};

static NEXT_MODEL_ID: AtomicU64 = AtomicU64::new(1);

/// Maximum card-pool size (or compact slot count) for which `PoolVocabMap` builds a packed,
/// 64-byte-aligned local copy of `DistillModel::proj` (256 cards × 3 zones × 128 f32 ≈ 384 KB).
const MAX_LOCAL_PROJ_CARDS: usize = 256;

/// Sentinel entry in `PoolVocabMap::card_to_local` indicating that a `CardId` is not packed in
/// the deck-compact `proj_local` table and should fall back to `DistillModel::proj[card_to_vocab]`.
const COMPACT_UNMAPPED: u16 = u16::MAX;

/// 64-byte-aligned 16-float cache-line block backing aligned weight/projection buffers.
#[repr(C, align(64))]
#[derive(Debug, Clone, Copy)]
struct CacheLine64([f32; 16]);

/// Contiguous `f32` vector guaranteed to be 64-byte aligned (zero AVX2 cache-line splits).
#[derive(Debug, Clone)]
struct AlignedF32Vec {
    blocks: Vec<CacheLine64>,
    len: usize,
}

impl AlignedF32Vec {
    fn empty() -> Self {
        Self {
            blocks: Vec::new(),
            len: 0,
        }
    }

    fn zeroed(len: usize) -> Self {
        let n_blocks = len.div_ceil(16);
        Self {
            blocks: vec![CacheLine64([0.0; 16]); n_blocks],
            len,
        }
    }

    fn from_slice(src: &[f32]) -> Self {
        let mut out = Self::zeroed(src.len());
        out.as_mut_slice().copy_from_slice(src);
        out
    }

    #[inline]
    fn as_ptr(&self) -> *const f32 {
        self.blocks.as_ptr() as *const f32
    }

    #[inline]
    fn as_mut_ptr(&mut self) -> *mut f32 {
        self.blocks.as_mut_ptr() as *mut f32
    }

    #[inline]
    fn as_slice(&self) -> &[f32] {
        // SAFETY: `CacheLine64` is `#[repr(C)]` wrapping `[f32; 16]` and `blocks.len() * 16 >= len`.
        unsafe { std::slice::from_raw_parts(self.as_ptr(), self.len) }
    }

    #[inline]
    fn as_mut_slice(&mut self) -> &mut [f32] {
        // SAFETY: `CacheLine64` is `#[repr(C)]` wrapping `[f32; 16]` and `blocks.len() * 16 >= len`.
        unsafe { std::slice::from_raw_parts_mut(self.as_mut_ptr(), self.len) }
    }
}

#[repr(C, align(64))]
#[derive(Debug, Clone)]
struct Aligned128([f32; 128]);

#[repr(C, align(32))]
#[derive(Debug, Clone)]
struct Aligned96([f32; 96]);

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
    model_id: u64,
    vocab_names: Vec<String>,
    vocab_index: HashMap<String, u32>,
    nv: usize,
    n_dense: usize,
    emb_dim: usize,
    h1: usize,
    h2: usize,
    qmode: bool,
    fast_128_64: bool,
    #[cfg_attr(not(any(target_arch = "x86", target_arch = "x86_64")), allow(dead_code))]
    use_avx2: bool,
    /// `[n_dense, h1]` row-major, folded `w1[i, j] / sd[i]`.
    w1_dense: AlignedF32Vec,
    /// Split-half `[n_dense, 64]` views of `w1_dense` for `fast_128_64` (20.5 KB each, L1-resident).
    w1_dense_lo: AlignedF32Vec,
    w1_dense_hi: AlignedF32Vec,
    /// `[h1]`, folded `b1[j] - sum_i (mu[i] / sd[i]) * w1[i, j]`.
    b1_eff: AlignedF32Vec,
    /// `[nv, 3, h1]` row-major, pre-projected embeddings interleaved by card
    /// (`((v * 3) + z) * h1`, z: 0=deck, 1=hand, 2=discard+held).
    proj: AlignedF32Vec,
    /// `[h1, h2]` row-major.
    w2: AlignedF32Vec,
    /// `[h2]`.
    b2: AlignedF32Vec,
    /// `[h2]`.
    w3: AlignedF32Vec,
    b3: f32,
    ymu: f32,
    ysd: f32,
}

/// Precomputed mapping from `CardPool`'s compact `CardId` to `DistillModel` vocab index.
/// Build once per battle/search so rollouts do O(1) array lookups with zero string hashing.
///
/// For `128×64` models:
/// - Small pools (`<= 256` cards) hold an `Arc`-shared, 64-byte-aligned local copy of the
///   pool's projected zone embeddings (`[pool.len() + 1, 3, 128]`), indexed directly by `CardId`.
/// - Large pools (`> 256` cards, e.g. the 1,046-card library) built via
///   [`PoolVocabMap::build_compact`] / [`PoolVocabMap::build_for_state`] /
///   [`PoolVocabMap::with_compact_for_state`] pack only the active deck cards (plus `眠気` and
///   upgrade targets) into an L2-hot contiguous `proj_local` table with a compact
///   `CardId -> local_slot` indirection array, falling back cleanly to `DistillModel::proj`
///   for any out-of-deck card while staying 100% bit-exact.
#[derive(Debug, Clone)]
pub struct PoolVocabMap {
    card_to_vocab: Arc<Vec<u32>>,
    model_id: u64,
    pool_id: u64,
    proj_local: Option<Arc<AlignedF32Vec>>,
    card_to_local: Option<Arc<Vec<u16>>>,
    oov_slot: usize,
}

impl PoolVocabMap {
    fn build_direct_proj_local(
        card_to_vocab: &[u32],
        model: &DistillModel,
    ) -> Option<Arc<AlignedF32Vec>> {
        if !model.fast_128_64 || model.nv == 0 || card_to_vocab.len() > MAX_LOCAL_PROJ_CARDS {
            return None;
        }
        const CARD_STRIDE: usize = 3 * 128;
        let src = model.proj.as_slice();
        let mut local = AlignedF32Vec::zeroed((card_to_vocab.len() + 1) * CARD_STRIDE);
        let dst = local.as_mut_slice();
        for (idx, &v) in card_to_vocab.iter().enumerate() {
            let v = if (v as usize) < model.nv { v as usize } else { 0 };
            let s_off = v * CARD_STRIDE;
            let d_off = idx * CARD_STRIDE;
            dst[d_off..d_off + CARD_STRIDE].copy_from_slice(&src[s_off..s_off + CARD_STRIDE]);
        }
        // Final OOV slot mirrors vocab 0 ("?") for any CardId added after map construction.
        let oov_off = card_to_vocab.len() * CARD_STRIDE;
        dst[oov_off..oov_off + CARD_STRIDE].copy_from_slice(&src[0..CARD_STRIDE]);
        Some(Arc::new(local))
    }

    fn build_compact_proj_local(
        card_to_vocab: &[u32],
        pool: &CardPool,
        active_cards: &[CardId],
        model: &DistillModel,
    ) -> (Option<Arc<AlignedF32Vec>>, Option<Arc<Vec<u16>>>) {
        if !model.fast_128_64 || model.nv == 0 || pool.is_empty() {
            return (None, None);
        }
        const CARD_STRIDE: usize = 3 * 128;
        let mut card_to_local = vec![COMPACT_UNMAPPED; card_to_vocab.len()];
        let mut packed_vocabs: Vec<u32> = Vec::with_capacity(64);
        let mut vocab_to_slot: HashMap<u32, u16> = HashMap::with_capacity(64);

        let mut register = |cid: CardId| {
            let idx = cid.0 as usize;
            if idx >= card_to_local.len() || card_to_local[idx] != COMPACT_UNMAPPED {
                return;
            }
            let raw_v = card_to_vocab[idx];
            let v = if (raw_v as usize) < model.nv { raw_v } else { 0 };
            if let Some(&slot) = vocab_to_slot.get(&v) {
                card_to_local[idx] = slot;
                return;
            }
            if packed_vocabs.len() >= MAX_LOCAL_PROJ_CARDS {
                return;
            }
            let slot = packed_vocabs.len() as u16;
            packed_vocabs.push(v);
            vocab_to_slot.insert(v, slot);
            card_to_local[idx] = slot;
        };

        register(pool.sleepy_id());
        for &cid in active_cards {
            register(cid);
            if (cid.0 as usize) < pool.len() {
                if let Some(upg) = pool.upgrade_of(cid) {
                    register(upg);
                }
            }
        }

        if packed_vocabs.is_empty() {
            return (None, None);
        }

        let src = model.proj.as_slice();
        let mut local = AlignedF32Vec::zeroed(packed_vocabs.len() * CARD_STRIDE);
        let dst = local.as_mut_slice();
        for (slot, &v) in packed_vocabs.iter().enumerate() {
            let s_off = (v as usize) * CARD_STRIDE;
            let d_off = slot * CARD_STRIDE;
            dst[d_off..d_off + CARD_STRIDE].copy_from_slice(&src[s_off..s_off + CARD_STRIDE]);
        }

        (Some(Arc::new(local)), Some(Arc::new(card_to_local)))
    }

    pub fn build(pool: &CardPool, model: &DistillModel) -> Self {
        let mut card_to_vocab = Vec::with_capacity(pool.len());
        for card in pool.iter_cards() {
            card_to_vocab.push(model.vocab_idx(&card.name));
        }
        let proj_local = Self::build_direct_proj_local(&card_to_vocab, model);
        Self {
            card_to_vocab: Arc::new(card_to_vocab),
            model_id: model.model_id,
            pool_id: pool.pool_id(),
            proj_local,
            card_to_local: None,
            oov_slot: pool.len(),
        }
    }

    /// Build a `PoolVocabMap` with L2-hot `proj_local` even for large (`> 256`-card) pools by
    /// packing only `active_cards` (plus `眠気` and their upgrade targets) into a compact local
    /// projection table, falling back cleanly to `model.proj` for any out-of-deck card.
    pub fn build_compact(pool: &CardPool, active_cards: &[CardId], model: &DistillModel) -> Self {
        if pool.len() <= MAX_LOCAL_PROJ_CARDS {
            return Self::build(pool, model);
        }
        let mut card_to_vocab = Vec::with_capacity(pool.len());
        for card in pool.iter_cards() {
            card_to_vocab.push(model.vocab_idx(&card.name));
        }
        let (proj_local, card_to_local) =
            Self::build_compact_proj_local(&card_to_vocab, pool, active_cards, model);
        Self {
            card_to_vocab: Arc::new(card_to_vocab),
            model_id: model.model_id,
            pool_id: pool.pool_id(),
            proj_local,
            card_to_local,
            oov_slot: pool.len(),
        }
    }

    /// Build a `PoolVocabMap` with a deck-compact L2-hot `proj_local` tailored to `s.cards`.
    pub fn build_for_state(s: &State, model: &DistillModel) -> Self {
        Self::build_compact(&s.pool, &s.cards, model)
    }

    /// Derive a deck-compact `PoolVocabMap` from an existing map, sharing `card_to_vocab` in O(1)
    /// (zero full-pool string hashing) when `self` matches `model` and `pool`.
    pub fn with_compact_for_cards(
        &self,
        pool: &CardPool,
        active_cards: &[CardId],
        model: &DistillModel,
    ) -> Self {
        if self.model_id != model.model_id
            || self.pool_id != pool.pool_id()
            || self.card_to_vocab.len() != pool.len()
        {
            return Self::build_compact(pool, active_cards, model);
        }
        if pool.len() <= MAX_LOCAL_PROJ_CARDS {
            if self.proj_local.is_some() && self.card_to_local.is_none() {
                return self.clone();
            }
            let proj_local = Self::build_direct_proj_local(&self.card_to_vocab, model);
            return Self {
                card_to_vocab: Arc::clone(&self.card_to_vocab),
                model_id: self.model_id,
                pool_id: self.pool_id,
                proj_local,
                card_to_local: None,
                oov_slot: pool.len(),
            };
        }
        let (proj_local, card_to_local) =
            Self::build_compact_proj_local(&self.card_to_vocab, pool, active_cards, model);
        Self {
            card_to_vocab: Arc::clone(&self.card_to_vocab),
            model_id: self.model_id,
            pool_id: self.pool_id,
            proj_local,
            card_to_local,
            oov_slot: pool.len(),
        }
    }

    /// Derive a deck-compact `PoolVocabMap` for `s` from an existing map without rehashing `pool`.
    pub fn with_compact_for_state(&self, s: &State, model: &DistillModel) -> Self {
        self.with_compact_for_cards(&s.pool, &s.cards, model)
    }

    fn build_vocab_only(pool: &CardPool, model: &DistillModel) -> Self {
        let mut card_to_vocab = Vec::with_capacity(pool.len());
        for card in pool.iter_cards() {
            card_to_vocab.push(model.vocab_idx(&card.name));
        }
        Self {
            card_to_vocab: Arc::new(card_to_vocab),
            model_id: model.model_id,
            pool_id: pool.pool_id(),
            proj_local: None,
            card_to_local: None,
            oov_slot: pool.len(),
        }
    }

    #[inline]
    pub fn get(&self, id: CardId) -> usize {
        self.card_to_vocab
            .get(id.0 as usize)
            .copied()
            .unwrap_or(0) as usize
    }

    /// True if this map carries a packed local projection table (either direct or deck-compact).
    #[inline]
    pub fn has_proj_local(&self) -> bool {
        self.proj_local.is_some()
    }

    /// Number of packed card projection slots in `proj_local` (`0` if uncached).
    #[inline]
    pub fn local_proj_slots(&self) -> usize {
        self.proj_local
            .as_ref()
            .map_or(0, |local| local.len / (3 * 128))
    }

    #[inline]
    pub(crate) fn matches_model_and_pool(&self, model: &DistillModel, pool: &CardPool) -> bool {
        self.model_id == model.model_id
            && self.pool_id == pool.pool_id()
            && self.card_to_vocab.len() == pool.len()
    }
}

/// Active projection table strategy for `128`-wide `DistillModel` lookups.
enum ProjTable128<'a> {
    /// Small pool (`<= 256`): direct `CardId -> proj_local[id.min(oov_slot)]`.
    Direct { base: *const f32, oov_slot: usize },
    /// Large pool (`> 256`): deck-compact `CardId -> card_to_local[id] -> proj_local[slot]`,
    /// falling back to `fallback_base` (`DistillModel::proj`) for any unmapped out-of-deck card.
    Compact {
        local_base: *const f32,
        card_to_local: &'a [u16],
        fallback_base: *const f32,
        nv: usize,
    },
    /// Uncached fallback: `CardId -> card_to_vocab[id] -> DistillModel::proj[v]`.
    Vocab { base: *const f32, nv: usize },
}

/// Reusable scratch buffers for zero-allocation forward passes and parent-sibling
/// incremental Layer-1 evaluation (with 2-slot `turn_over` schedule cache) inside rollouts.
#[derive(Debug, Clone)]
pub struct DistillScratch {
    pub dense: [f32; N_DENSE],
    pub a1: Vec<f32>,
    pub a2: Vec<f32>,
    // 2-slot parent-sibling base cache (slot 0 = turn_over false, slot 1 = turn_over true)
    base_dense: [Aligned96; 2],
    base_turn: usize,
    base_max_turns: usize,
    base_mults_len: usize,
    base_left: [usize; 2],
    base_tot: [f64; 2],
    has_slot: [bool; 2],
    /// Inline 64-byte-aligned base_a1 buffers for `fast_128_64` (zero pointer indirection).
    base_a1_128: [Aligned128; 2],
    /// Generic base_a1 buffers for arbitrary `h1 != 128`.
    base_a1: [Vec<f32>; 2],
    // Per-slot cached scalar state fields for direct delta collection
    base_done: [bool; 2],
    base_plays_left: [i32; 2],
    base_stance_level: [u8; 2],
    base_next_cost: [Option<i32>; 2],
    base_lens: [[u32; 8]; 2],
    base_score: [i64; 2],
    base_res: [[i32; 16]; 2],
    base_tbuff: [[i32; TURN_BUFF_COUNT]; 2],
    base_pct_empty: [bool; 2],
    base_pct_eq_parent: [bool; 2],
    base_stance: [Option<StanceKind>; 2],
    base_meta_left_matches_slot: [bool; 2],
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
            base_dense: [Aligned96([0.0; 96]), Aligned96([0.0; 96])],
            base_turn: 0,
            base_max_turns: 0,
            base_mults_len: 0,
            base_left: [0; 2],
            base_tot: [1.0; 2],
            has_slot: [false; 2],
            base_a1_128: [Aligned128([0.0; 128]), Aligned128([0.0; 128])],
            base_a1: [vec![0.0; h1], vec![0.0; h1]],
            base_done: [false; 2],
            base_plays_left: [0; 2],
            base_stance_level: [0; 2],
            base_next_cost: [None; 2],
            base_lens: [[0; 8]; 2],
            base_score: [0; 2],
            base_res: [[0; 16]; 2],
            base_tbuff: [[0; TURN_BUFF_COUNT]; 2],
            base_pct_empty: [true; 2],
            base_pct_eq_parent: [false; 2],
            base_stance: [None; 2],
            base_meta_left_matches_slot: [false; 2],
            cand_state: None,
            best_state: None,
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
    out[0..4].copy_from_slice(&scratch.base_dense[slot].0[0..4]);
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
    out[17..26].copy_from_slice(&scratch.base_dense[slot].0[17..26]);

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

/// Directly collect changed dense feature deltas `(idx * 64, child_val - base_dense[slot][idx])`
/// in exact ascending feature order `0..N_DENSE` into an uninitialized stack buffer without
/// writing or re-scanning a full 82-element dense vector. Bit-exact with `encode_dense(child) - base_dense[slot]`.
#[inline]
unsafe fn collect_dense_deltas_from_slot(
    parent: &State,
    child: &State,
    slot: usize,
    scratch: &DistillScratch,
    ops_ptr: *mut (u32, f32),
) -> usize {
    let bd = &scratch.base_dense[slot].0;
    let mut n = 0usize;

    macro_rules! push_op {
        ($idx:expr, $d:expr) => {{
            ops_ptr.add(n).write((($idx * 64) as u32, $d));
            n += 1;
        }};
    }

    if child.turn != scratch.base_turn
        || child.max_turns != scratch.base_max_turns
        || child.mults.len() != scratch.base_mults_len
        || (child.turn_over as usize) != slot
    {
        let mut tmp = [0.0f32; N_DENSE];
        encode_dense(child, &mut tmp);
        for idx in 0..N_DENSE {
            let d = tmp[idx] - bd[idx];
            if d != 0.0 {
                push_op!(idx, d);
            }
        }
        return n;
    }

    let left = scratch.base_left[slot];
    let tot = scratch.base_tot[slot];
    let left_matches = scratch.base_meta_left_matches_slot[slot];

    // 0..4 guaranteed unchanged (turn, left, left/max_t, turn_over)
    if child.done != scratch.base_done[slot] {
        let d = (if child.done { 1.0 } else { 0.0 }) - bd[4];
        if d != 0.0 {
            push_op!(4, d);
        }
    }
    if child.plays_left != scratch.base_plays_left[slot] {
        let d = (child.plays_left as f32) - bd[5];
        if d != 0.0 {
            push_op!(5, d);
        }
    }
    if child.stance_level != scratch.base_stance_level[slot] {
        let d = (child.stance_level as f32) - bd[6];
        if d != 0.0 {
            push_op!(6, d);
        }
    }
    let nc = child.next_cost.map(|(v, _)| v);
    if nc != scratch.base_next_cost[slot] {
        let cur = nc.map(|v| v as f32).unwrap_or(-1.0);
        let d = cur - bd[7];
        if d != 0.0 {
            push_op!(7, d);
        }
    }

    // 8..16: pile & queue lengths (grouped in 4s so unchanged groups skip in 1 check)
    let lens = [
        child.triggers.len() as u32,
        child.delayed.len() as u32,
        child.repeat.len() as u32,
        child.deck.len() as u32,
        child.hand.len() as u32,
        child.discard.len() as u32,
        child.removed.len() as u32,
        child.held.len() as u32,
    ];
    let blens = &scratch.base_lens[slot];
    if lens[0..4] != blens[0..4] {
        for k in 0..4 {
            if lens[k] != blens[k] {
                let idx = 8 + k;
                let d = (lens[k] as f32) - bd[idx];
                if d != 0.0 {
                    push_op!(idx, d);
                }
            }
        }
    }
    if lens[4..8] != blens[4..8] {
        for k in 4..8 {
            if lens[k] != blens[k] {
                let idx = 8 + k;
                let d = (lens[k] as f32) - bd[idx];
                if d != 0.0 {
                    push_op!(idx, d);
                }
            }
        }
    }

    // 16: score / tot
    if !left_matches || child.score != scratch.base_score[slot] {
        let d = (child.score as f64 / tot) as f32 - bd[16];
        if d != 0.0 {
            push_op!(16, d);
        }
    }

    // 17..26 guaranteed unchanged (tot/left, AHEAD multipliers)

    // 26..41: 15 RES values (grouped in 4s so rare/unchanged groups skip in 1 check)
    let res = [
        child.stamina,
        child.max_stamina,
        child.genki,
        child.impression,
        child.focus,
        child.motivation,
        child.good,
        child.perfect,
        child.fullpower,
        child.enthusiasm,
        child.cost_cut,
        child.debuff_immune,
        child.consumed_genki,
        child.consumed_impression,
        child.consumed_stamina,
        0,
    ];
    let bres = &scratch.base_res[slot];
    for g in 0..4 {
        let start = g * 4;
        if res[start..start + 4] != bres[start..start + 4] {
            let end = (start + 4).min(15);
            for k in start..end {
                if res[k] != bres[k] {
                    let idx = 26 + k;
                    let d = (res[k] as f32) - bd[idx];
                    if d != 0.0 {
                        push_op!(idx, d);
                    }
                }
            }
        }
    }

    // 41..44: 3 interaction terms
    if !left_matches || child.focus != bres[4] {
        let d = (child.focus * (left.min(6) as i32)) as f32 - bd[41];
        if d != 0.0 {
            push_op!(41, d);
        }
    }
    if child.good != bres[6] || child.focus != bres[4] {
        let d = (child.good * child.focus) as f32 - bd[42];
        if d != 0.0 {
            push_op!(42, d);
        }
    }
    if !left_matches || child.impression != bres[3] {
        let d = child.impression.min(left as i32) as f32 - bd[43];
        if d != 0.0 {
            push_op!(43, d);
        }
    }

    // 44..57: 13 TBUFFS (single slice comparison skips all 13 in common case)
    if child.tbuff != scratch.base_tbuff[slot] {
        let btb = &scratch.base_tbuff[slot];
        for (k, &tb) in LEARNED_TBUFFS.iter().enumerate() {
            let v = child.tbuff[tb as usize];
            if v != btb[tb as usize] {
                let idx = 44 + k;
                let d = (v as f32) - bd[idx];
                if d != 0.0 {
                    push_op!(idx, d);
                }
            }
        }
    }

    // 57..77: 10 PCTS × (sum_val, sum_val_x_min_turns)
    if child.pct.is_empty() {
        if !scratch.base_pct_empty[slot] {
            for idx in 57..77 {
                let prev = bd[idx];
                if prev != 0.0 {
                    push_op!(idx, -prev);
                }
            }
        }
    } else if !(left_matches
        && scratch.base_pct_eq_parent[slot]
        && child.pct.as_slice() == parent.pct.as_slice())
    {
        let mut pct_sum = [0.0f64; 10];
        let mut pct_wt = [0.0f64; 10];
        for entry in &child.pct {
            let pslot = match entry.kind {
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
            pct_sum[pslot] += entry.value;
            let t = match entry.turns {
                Some(t) if t > 0 => (t as usize).min(left),
                _ => left,
            };
            pct_wt[pslot] += entry.value * t as f64;
        }
        for pslot in 0..10 {
            let idx0 = 57 + pslot * 2;
            let d0 = (pct_sum[pslot] as f32) - bd[idx0];
            if d0 != 0.0 {
                push_op!(idx0, d0);
            }
            let idx1 = idx0 + 1;
            let d1 = (pct_wt[pslot] as f32) - bd[idx1];
            if d1 != 0.0 {
                push_op!(idx1, d1);
            }
        }
    }

    // 77..81: 4 active stance one-hots (81 is permanently 0.0)
    if child.stance != scratch.base_stance[slot] {
        let s_vals = [
            if child.stance.is_none() { 1.0f32 } else { 0.0 },
            if child.stance == Some(StanceKind::Strength) { 1.0 } else { 0.0 },
            if child.stance == Some(StanceKind::Preserve) { 1.0 } else { 0.0 },
            if child.stance == Some(StanceKind::Fullpower) { 1.0 } else { 0.0 },
        ];
        for k in 0..4 {
            let idx = 77 + k;
            let d = s_vals[k] - bd[idx];
            if d != 0.0 {
                push_op!(idx, d);
            }
        }
    }

    n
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
        if nv == 0 {
            return Err(DistillError::Format("vocab must be non-empty".to_string()));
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

        let fast_128_64 = h1 == 128 && h2 == 64;
        let (w1_dense_lo, w1_dense_hi) = if fast_128_64 {
            let mut lo = AlignedF32Vec::zeroed(n_dense * 64);
            let mut hi = AlignedF32Vec::zeroed(n_dense * 64);
            let lo_s = lo.as_mut_slice();
            let hi_s = hi.as_mut_slice();
            for i in 0..n_dense {
                lo_s[i * 64..(i + 1) * 64].copy_from_slice(&w1_dense[i * 128..i * 128 + 64]);
                hi_s[i * 64..(i + 1) * 64].copy_from_slice(&w1_dense[i * 128 + 64..(i + 1) * 128]);
            }
            (lo, hi)
        } else {
            (AlignedF32Vec::empty(), AlignedF32Vec::empty())
        };

        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        let use_avx2 =
            std::arch::is_x86_feature_detected!("avx2") && std::arch::is_x86_feature_detected!("fma");
        #[cfg(not(any(target_arch = "x86", target_arch = "x86_64")))]
        let use_avx2 = false;

        Ok(Self {
            model_id: NEXT_MODEL_ID.fetch_add(1, Ordering::Relaxed),
            vocab_names: names,
            vocab_index,
            nv,
            n_dense,
            emb_dim,
            h1,
            h2,
            qmode,
            fast_128_64,
            use_avx2,
            w1_dense: AlignedF32Vec::from_slice(&w1_dense),
            w1_dense_lo,
            w1_dense_hi,
            b1_eff: AlignedF32Vec::from_slice(&b1_eff),
            proj: AlignedF32Vec::from_slice(&proj),
            w2: AlignedF32Vec::from_slice(w2),
            b2: AlignedF32Vec::from_slice(b2),
            w3: AlignedF32Vec::from_slice(w3),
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

    /// Build a `PoolVocabMap` with an L2-hot deck-compact `proj_local` covering `active_cards`
    /// (plus `眠気` and their upgrades), even when `pool.len() > 256`.
    pub fn map_pool_compact(&self, pool: &CardPool, active_cards: &[CardId]) -> PoolVocabMap {
        PoolVocabMap::build_compact(pool, active_cards, self)
    }

    /// Build a `PoolVocabMap` with an L2-hot deck-compact `proj_local` tailored to `s.cards`.
    pub fn map_pool_for_state(&self, s: &State) -> PoolVocabMap {
        PoolVocabMap::build_for_state(s, self)
    }

    #[inline]
    fn proj_offset(&self, v: usize, z: usize) -> usize {
        let v = if v < self.nv { v } else { 0 };
        (v * 3 + z) * self.h1
    }

    /// Select the fastest bit-exact `128`-wide projection table available for `map`.
    #[inline]
    fn proj_table_128<'a>(&'a self, map: &'a PoolVocabMap) -> ProjTable128<'a> {
        if map.model_id == self.model_id {
            if let Some(local) = map.proj_local.as_deref() {
                if let Some(c2l) = map.card_to_local.as_deref() {
                    return ProjTable128::Compact {
                        local_base: local.as_ptr(),
                        card_to_local: c2l.as_slice(),
                        fallback_base: self.proj.as_ptr(),
                        nv: self.nv,
                    };
                }
                return ProjTable128::Direct {
                    base: local.as_ptr(),
                    oov_slot: map.oov_slot,
                };
            }
        }
        ProjTable128::Vocab {
            base: self.proj.as_ptr(),
            nv: self.nv,
        }
    }

    #[inline]
    unsafe fn proj_row_128(
        &self,
        table: &ProjTable128<'_>,
        map: &PoolVocabMap,
        card_id: CardId,
        zone: usize,
    ) -> *const f32 {
        match *table {
            ProjTable128::Direct { base, oov_slot } => {
                let slot = (card_id.0 as usize).min(oov_slot);
                base.add((slot * 3 + zone) * 128)
            }
            ProjTable128::Compact {
                local_base,
                card_to_local,
                fallback_base,
                nv,
            } => {
                let idx = card_id.0 as usize;
                if let Some(&slot) = card_to_local.get(idx) {
                    if slot != COMPACT_UNMAPPED {
                        return local_base.add((slot as usize * 3 + zone) * 128);
                    }
                }
                let v = map.get(card_id);
                let v = if v < nv { v } else { 0 };
                fallback_base.add((v * 3 + zone) * 128)
            }
            ProjTable128::Vocab { base, nv } => {
                let v = map.get(card_id);
                let v = if v < nv { v } else { 0 };
                base.add((v * 3 + zone) * 128)
            }
        }
    }

    /// Collect all active-zone projection row pointers for `s` without `SmallVec` push overhead
    /// in the common `<= 64`-card case, then invoke `f` with the resulting slice.
    #[inline]
    fn with_state_zone_ptrs_128<R>(
        &self,
        s: &State,
        map: &PoolVocabMap,
        f: impl FnOnce(&[*const f32]) -> R,
    ) -> R {
        let total = s.deck.len() + s.hand.len() + s.discard.len() + s.held.len();
        let table = self.proj_table_128(map);
        let cards = s.cards.as_slice();
        if total <= 64 {
            let mut buf = std::mem::MaybeUninit::<[*const f32; 64]>::uninit();
            let dst = buf.as_mut_ptr() as *mut *const f32;
            let mut n = 0usize;
            // SAFETY: `total <= 64`, `nv > 0`, and `table` addresses valid `[*, 3, 128]` slices.
            unsafe {
                match table {
                    ProjTable128::Direct { base, oov_slot } => {
                        for &inst in &s.deck {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            dst.add(n).write(base.add((slot * 3) * 128));
                            n += 1;
                        }
                        for &inst in &s.hand {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            dst.add(n).write(base.add((slot * 3 + 1) * 128));
                            n += 1;
                        }
                        for &inst in &s.discard {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            dst.add(n).write(base.add((slot * 3 + 2) * 128));
                            n += 1;
                        }
                        for &inst in &s.held {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            dst.add(n).write(base.add((slot * 3 + 2) * 128));
                            n += 1;
                        }
                    }
                    ProjTable128::Compact {
                        local_base,
                        card_to_local,
                        fallback_base,
                        nv,
                    } => {
                        let ptr_for = |cid: CardId, z: usize| -> *const f32 {
                            let idx = cid.0 as usize;
                            if let Some(&slot) = card_to_local.get(idx) {
                                if slot != COMPACT_UNMAPPED {
                                    return local_base.add((slot as usize * 3 + z) * 128);
                                }
                            }
                            let v = map.get(cid);
                            let v = if v < nv { v } else { 0 };
                            fallback_base.add((v * 3 + z) * 128)
                        };
                        for &inst in &s.deck {
                            dst.add(n).write(ptr_for(cards[inst], 0));
                            n += 1;
                        }
                        for &inst in &s.hand {
                            dst.add(n).write(ptr_for(cards[inst], 1));
                            n += 1;
                        }
                        for &inst in &s.discard {
                            dst.add(n).write(ptr_for(cards[inst], 2));
                            n += 1;
                        }
                        for &inst in &s.held {
                            dst.add(n).write(ptr_for(cards[inst], 2));
                            n += 1;
                        }
                    }
                    ProjTable128::Vocab { base, nv } => {
                        for &inst in &s.deck {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            dst.add(n).write(base.add((v * 3) * 128));
                            n += 1;
                        }
                        for &inst in &s.hand {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            dst.add(n).write(base.add((v * 3 + 1) * 128));
                            n += 1;
                        }
                        for &inst in &s.discard {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            dst.add(n).write(base.add((v * 3 + 2) * 128));
                            n += 1;
                        }
                        for &inst in &s.held {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            dst.add(n).write(base.add((v * 3 + 2) * 128));
                            n += 1;
                        }
                    }
                }
                f(std::slice::from_raw_parts(dst, n))
            }
        } else {
            let mut vec = Vec::with_capacity(total);
            unsafe {
                match table {
                    ProjTable128::Direct { base, oov_slot } => {
                        for &inst in &s.deck {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            vec.push(base.add((slot * 3) * 128));
                        }
                        for &inst in &s.hand {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            vec.push(base.add((slot * 3 + 1) * 128));
                        }
                        for &inst in s.discard.iter().chain(s.held.iter()) {
                            let slot = (cards[inst].0 as usize).min(oov_slot);
                            vec.push(base.add((slot * 3 + 2) * 128));
                        }
                    }
                    ProjTable128::Compact {
                        local_base,
                        card_to_local,
                        fallback_base,
                        nv,
                    } => {
                        let ptr_for = |cid: CardId, z: usize| -> *const f32 {
                            let idx = cid.0 as usize;
                            if let Some(&slot) = card_to_local.get(idx) {
                                if slot != COMPACT_UNMAPPED {
                                    return local_base.add((slot as usize * 3 + z) * 128);
                                }
                            }
                            let v = map.get(cid);
                            let v = if v < nv { v } else { 0 };
                            fallback_base.add((v * 3 + z) * 128)
                        };
                        for &inst in &s.deck {
                            vec.push(ptr_for(cards[inst], 0));
                        }
                        for &inst in &s.hand {
                            vec.push(ptr_for(cards[inst], 1));
                        }
                        for &inst in s.discard.iter().chain(s.held.iter()) {
                            vec.push(ptr_for(cards[inst], 2));
                        }
                    }
                    ProjTable128::Vocab { base, nv } => {
                        for &inst in &s.deck {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            vec.push(base.add((v * 3) * 128));
                        }
                        for &inst in &s.hand {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            vec.push(base.add((v * 3 + 1) * 128));
                        }
                        for &inst in s.discard.iter().chain(s.held.iter()) {
                            let v = map.get(cards[inst]);
                            let v = if v < nv { v } else { 0 };
                            vec.push(base.add((v * 3 + 2) * 128));
                        }
                    }
                }
            }
            f(&vec)
        }
    }

    /// Precompute `b1_eff + parent zone projections` once before scoring all sibling actions.
    /// Call `value_from_base(parent, child, map, scratch)` for each sibling child state.
    #[inline]
    pub fn prepare_base(&self, parent: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) {
        scratch.has_slot = [false, false];
        if self.fast_128_64 {
            #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
            if self.use_avx2 {
                self.with_state_zone_ptrs_128(parent, map, |ptrs| {
                    // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128.
                    unsafe {
                        simd_x86::init_base_zones_128_avx2(
                            self.b1_eff.as_ptr(),
                            ptrs,
                            scratch.base_a1_128[0].0.as_mut_ptr(),
                        );
                    }
                });
                return;
            }
            self.prepare_base_128_scalar(parent, map, scratch);
            return;
        }
        self.prepare_base_generic(parent, map, scratch);
    }

    fn prepare_base_128_scalar(
        &self,
        parent: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) {
        scratch.has_slot = [false, false];
        let base = &mut scratch.base_a1_128[0].0;
        base.copy_from_slice(&self.b1_eff.as_slice()[..128]);
        self.with_state_zone_ptrs_128(parent, map, |ptrs| {
            for &p in ptrs {
                // SAFETY: each ptr points to 128 valid f32s inside `proj` or `proj_local`.
                let row = unsafe { std::slice::from_raw_parts(p, 128) };
                for j in 0..128 {
                    base[j] += row[j];
                }
            }
        });
    }

    fn prepare_base_generic(&self, parent: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) {
        let h1 = self.h1;
        let proj = self.proj.as_slice();
        let base = &mut scratch.base_a1[0][..h1];
        base.copy_from_slice(self.b1_eff.as_slice());
        for &inst in &parent.deck {
            let off = self.proj_offset(map.get(parent.cards[inst]), 0);
            let row = &proj[off..off + h1];
            for j in 0..h1 {
                base[j] += row[j];
            }
        }
        for &inst in &parent.hand {
            let off = self.proj_offset(map.get(parent.cards[inst]), 1);
            let row = &proj[off..off + h1];
            for j in 0..h1 {
                base[j] += row[j];
            }
        }
        for &inst in parent.discard.iter().chain(parent.held.iter()) {
            let off = self.proj_offset(map.get(parent.cards[inst]), 2);
            let row = &proj[off..off + h1];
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
        let bd = &mut scratch.base_dense[slot].0;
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

    fn copy_slot_scalar_meta(from: usize, to: usize, scratch: &mut DistillScratch) {
        scratch.base_done[to] = scratch.base_done[from];
        scratch.base_plays_left[to] = scratch.base_plays_left[from];
        scratch.base_stance_level[to] = scratch.base_stance_level[from];
        scratch.base_next_cost[to] = scratch.base_next_cost[from];
        scratch.base_lens[to] = scratch.base_lens[from];
        scratch.base_score[to] = scratch.base_score[from];
        scratch.base_res[to] = scratch.base_res[from];
        scratch.base_tbuff[to] = scratch.base_tbuff[from];
        scratch.base_pct_empty[to] = scratch.base_pct_empty[from];
        scratch.base_pct_eq_parent[to] = scratch.base_pct_eq_parent[from];
        scratch.base_stance[to] = scratch.base_stance[from];
        scratch.base_meta_left_matches_slot[to] = scratch.base_left[to] == scratch.base_left[from]
            && scratch.base_tot[to] == scratch.base_tot[from];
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
        if self.fast_128_64 {
            #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
            if self.use_avx2 {
                return self.raw_from_base_128_64_avx2(parent, child, map, scratch);
            }
            return self.raw_from_base_128_64_scalar(parent, child, map, scratch);
        }
        self.raw_from_base_generic(parent, child, map, scratch)
    }

    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    #[inline]
    fn raw_from_base_128_64_avx2(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) -> f32 {
        let mut add_ptrs = SmallVec::<[*const f32; 32]>::new();
        let mut sub_ptrs = SmallVec::<[*const f32; 32]>::new();
        self.collect_zone_deltas_ptrs_128(parent, child, map, &mut add_ptrs, &mut sub_ptrs);

        let slot = child.turn_over as usize;
        let other = 1 - slot;

        // Case 1: Very first sibling for this parent
        if !scratch.has_slot[0] && !scratch.has_slot[1] {
            let bd: &mut [f32; N_DENSE] = (&mut scratch.base_dense[slot].0[..N_DENSE])
                .try_into()
                .unwrap();
            encode_dense(child, bd);
            Self::init_first_slot_meta(parent, child, slot, scratch);
            let (src_zones, dst_slot) = if slot == 0 {
                let p = scratch.base_a1_128[0].0.as_mut_ptr();
                (p as *const f32, p)
            } else {
                let (s0, s1) = scratch.base_a1_128.split_at_mut(1);
                (s0[0].0.as_ptr(), s1[0].0.as_mut_ptr())
            };
            // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
            return unsafe {
                simd_x86::eval_first_sibling_128_64_avx2(
                    src_zones,
                    dst_slot,
                    &scratch.base_dense[slot],
                    self.w1_dense_lo.as_ptr(),
                    self.w1_dense_hi.as_ptr(),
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
        if !scratch.has_slot[slot]
            && child.turn == scratch.base_turn
            && child.max_turns == scratch.base_max_turns
            && child.mults.len() == scratch.base_mults_len
        {
            scratch.base_dense[slot] = scratch.base_dense[other].clone();
            Self::fill_schedule_slot(child, slot, scratch);
            Self::copy_slot_scalar_meta(other, slot, scratch);
            scratch.has_slot[slot] = true;

            let mut sched_ops = SmallVec::<[(u32, f32); 16]>::new();
            for &idx in &[1usize, 2, 3, 17, 18, 19, 20, 21, 22, 23, 24, 25] {
                let d = scratch.base_dense[slot].0[idx] - scratch.base_dense[other].0[idx];
                if d != 0.0 {
                    sched_ops.push(((idx * 64) as u32, d));
                }
            }
            let mut dense_ops = std::mem::MaybeUninit::<[(u32, f32); N_DENSE]>::uninit();
            let ops_ptr = dense_ops.as_mut_ptr() as *mut (u32, f32);
            // SAFETY: `collect_dense_deltas_from_slot` writes at most `N_DENSE` initialized entries.
            let n_dense = unsafe {
                collect_dense_deltas_from_slot(parent, child, slot, scratch, ops_ptr)
            };
            let dense_slice = unsafe { std::slice::from_raw_parts(ops_ptr, n_dense) };
            let (s0, s1) = scratch.base_a1_128.split_at_mut(1);
            let (src_a1, dst_a1) = if other == 0 {
                (s0[0].0.as_ptr(), s1[0].0.as_mut_ptr())
            } else {
                (s1[0].0.as_ptr(), s0[0].0.as_mut_ptr())
            };
            // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
            return unsafe {
                simd_x86::eval_second_slot_sibling_128_64_avx2(
                    src_a1,
                    dst_a1,
                    &sched_ops,
                    dense_slice,
                    self.w1_dense_lo.as_ptr(),
                    self.w1_dense_hi.as_ptr(),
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

        // Case 3: Slot already populated (common path for siblings 2..K)
        let use_slot = if scratch.has_slot[slot] { slot } else { other };
        let mut dense_ops = std::mem::MaybeUninit::<[(u32, f32); N_DENSE]>::uninit();
        let ops_ptr = dense_ops.as_mut_ptr() as *mut (u32, f32);
        // SAFETY: `collect_dense_deltas_from_slot` writes at most `N_DENSE` initialized entries.
        let n_dense = unsafe {
            collect_dense_deltas_from_slot(parent, child, use_slot, scratch, ops_ptr)
        };
        let dense_slice = unsafe { std::slice::from_raw_parts(ops_ptr, n_dense) };
        // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
        unsafe {
            simd_x86::eval_next_sibling_ops_128_64_avx2(
                scratch.base_a1_128[use_slot].0.as_ptr(),
                dense_slice,
                self.w1_dense_lo.as_ptr(),
                self.w1_dense_hi.as_ptr(),
                &add_ptrs,
                &sub_ptrs,
                self.w2.as_ptr(),
                self.b2.as_ptr(),
                self.w3.as_ptr(),
                self.b3,
                self.ysd,
                self.ymu,
            )
        }
    }

    /// Exact scalar `128×64` incremental evaluator — bit-exact with `raw_from_base_128_64_avx2`.
    fn raw_from_base_128_64_scalar(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) -> f32 {
        if child.cards.as_slice() != parent.cards.as_slice() {
            return self.raw_single_128_64_scalar(child, map, scratch);
        }
        let mut add_ptrs = SmallVec::<[*const f32; 32]>::new();
        let mut sub_ptrs = SmallVec::<[*const f32; 32]>::new();
        self.collect_zone_deltas_ptrs_128(parent, child, map, &mut add_ptrs, &mut sub_ptrs);

        let w1_lo = self.w1_dense_lo.as_slice();
        let w1_hi = self.w1_dense_hi.as_slice();
        let slot = child.turn_over as usize;
        let other = 1 - slot;
        let mut a1 = [0.0f32; 128];

        if !scratch.has_slot[0] && !scratch.has_slot[1] {
            let bd: &mut [f32; N_DENSE] = (&mut scratch.base_dense[slot].0[..N_DENSE])
                .try_into()
                .unwrap();
            encode_dense(child, bd);
            Self::init_first_slot_meta(parent, child, slot, scratch);
            if slot == 1 {
                let (s0, s1) = scratch.base_a1_128.split_at_mut(1);
                s1[0].0.copy_from_slice(&s0[0].0);
            }
            let combined = &mut scratch.base_a1_128[slot].0;
            for idx in 0..N_DENSE {
                let x = scratch.base_dense[slot].0[idx];
                if x != 0.0 {
                    let off = idx * 64;
                    let r_lo = &w1_lo[off..off + 64];
                    let r_hi = &w1_hi[off..off + 64];
                    for j in 0..64 {
                        combined[j] = x.mul_add(r_lo[j], combined[j]);
                        combined[64 + j] = x.mul_add(r_hi[j], combined[64 + j]);
                    }
                }
            }
            a1.copy_from_slice(combined);
        } else {
            let use_slot = if scratch.has_slot[slot] {
                slot
            } else if child.turn == scratch.base_turn
                && child.max_turns == scratch.base_max_turns
                && child.mults.len() == scratch.base_mults_len
            {
                scratch.base_dense[slot] = scratch.base_dense[other].clone();
                Self::fill_schedule_slot(child, slot, scratch);
                Self::copy_slot_scalar_meta(other, slot, scratch);
                scratch.has_slot[slot] = true;
                let (s0, s1) = scratch.base_a1_128.split_at_mut(1);
                let (src, dst) = if other == 0 {
                    (&s0[0].0, &mut s1[0].0)
                } else {
                    (&s1[0].0, &mut s0[0].0)
                };
                dst.copy_from_slice(src);
                for &idx in &[1usize, 2, 3, 17, 18, 19, 20, 21, 22, 23, 24, 25] {
                    let d = scratch.base_dense[slot].0[idx] - scratch.base_dense[other].0[idx];
                    if d != 0.0 {
                        let off = idx * 64;
                        let r_lo = &w1_lo[off..off + 64];
                        let r_hi = &w1_hi[off..off + 64];
                        for j in 0..64 {
                            dst[j] = d.mul_add(r_lo[j], dst[j]);
                            dst[64 + j] = d.mul_add(r_hi[j], dst[64 + j]);
                        }
                    }
                }
                slot
            } else {
                other
            };

            a1.copy_from_slice(&scratch.base_a1_128[use_slot].0);
            let mut dense_ops = std::mem::MaybeUninit::<[(u32, f32); N_DENSE]>::uninit();
            let ops_ptr = dense_ops.as_mut_ptr() as *mut (u32, f32);
            let n_dense = unsafe {
                collect_dense_deltas_from_slot(parent, child, use_slot, scratch, ops_ptr)
            };
            let dense_slice = unsafe { std::slice::from_raw_parts(ops_ptr, n_dense) };
            for &(off, d) in dense_slice {
                let off = off as usize;
                let r_lo = &w1_lo[off..off + 64];
                let r_hi = &w1_hi[off..off + 64];
                for j in 0..64 {
                    a1[j] = d.mul_add(r_lo[j], a1[j]);
                    a1[64 + j] = d.mul_add(r_hi[j], a1[64 + j]);
                }
            }
        }

        for &p in &sub_ptrs {
            let row = unsafe { std::slice::from_raw_parts(p, 128) };
            for j in 0..128 {
                a1[j] -= row[j];
            }
        }
        for &p in &add_ptrs {
            let row = unsafe { std::slice::from_raw_parts(p, 128) };
            for j in 0..128 {
                a1[j] += row[j];
            }
        }

        relu_l2_l3_128_64_scalar(
            &a1,
            self.w2.as_slice(),
            self.b2.as_slice(),
            self.w3.as_slice(),
            self.b3,
            self.ysd,
            self.ymu,
        )
    }

    fn collect_zone_deltas_ptrs_128(
        &self,
        parent: &State,
        child: &State,
        map: &PoolVocabMap,
        add_ptrs: &mut SmallVec<[*const f32; 32]>,
        sub_ptrs: &mut SmallVec<[*const f32; 32]>,
    ) {
        let table = self.proj_table_128(map);
        let pcards = parent.cards.as_slice();
        let ccards = child.cards.as_slice();
        // SAFETY: `proj_row_128` clamps/maps into valid `[*, 3, 128]` projection table;
        // caller checked `child.cards == parent.cards`.
        unsafe {
            // Deck (zone 0)
            let pd = parent.deck.as_slice();
            let cd = child.deck.as_slice();
            if cd != pd {
                if cd.len() < pd.len() && &pd[..cd.len()] == cd {
                    for &inst in &pd[cd.len()..] {
                        sub_ptrs.push(self.proj_row_128(&table, map, pcards[inst], 0));
                    }
                } else if cd.len() > pd.len() && &cd[..pd.len()] == pd {
                    for &inst in &cd[pd.len()..] {
                        add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 0));
                    }
                } else {
                    for &inst in pd {
                        sub_ptrs.push(self.proj_row_128(&table, map, pcards[inst], 0));
                    }
                    for &inst in cd {
                        add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 0));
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
                            add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 1));
                        }
                        handled = true;
                    } else if &ph[pos + 1..] == &ch[pos..pl - 1] {
                        sub_ptrs.push(self.proj_row_128(&table, map, pcards[ph[pos]], 1));
                        for &inst in &ch[pl - 1..] {
                            add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 1));
                        }
                        handled = true;
                    }
                }
                if !handled {
                    for &inst in ph {
                        sub_ptrs.push(self.proj_row_128(&table, map, pcards[inst], 1));
                    }
                    for &inst in ch {
                        add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 1));
                    }
                }
            }

            // Discard + Held (zone 2)
            let pdis = parent.discard.as_slice();
            let cdis = child.discard.as_slice();
            if cdis != pdis {
                if cdis.len() > pdis.len() && &cdis[..pdis.len()] == pdis {
                    for &inst in &cdis[pdis.len()..] {
                        add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 2));
                    }
                } else if cdis.len() < pdis.len() && &pdis[..cdis.len()] == cdis {
                    for &inst in &pdis[cdis.len()..] {
                        sub_ptrs.push(self.proj_row_128(&table, map, pcards[inst], 2));
                    }
                } else {
                    for &inst in pdis {
                        sub_ptrs.push(self.proj_row_128(&table, map, pcards[inst], 2));
                    }
                    for &inst in cdis {
                        add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 2));
                    }
                }
            }
            let pheld = parent.held.as_slice();
            let cheld = child.held.as_slice();
            if cheld != pheld {
                for &inst in pheld {
                    sub_ptrs.push(self.proj_row_128(&table, map, pcards[inst], 2));
                }
                for &inst in cheld {
                    add_ptrs.push(self.proj_row_128(&table, map, ccards[inst], 2));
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

    /// Batch raw evaluation for sibling `children` of `parent`, precomputing the shared base once.
    pub fn raw_batch_from_base(
        &self,
        parent: &State,
        children: &[State],
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
        out: &mut [f32],
    ) {
        assert_eq!(out.len(), children.len());
        if children.is_empty() {
            return;
        }
        self.prepare_base(parent, map, scratch);
        for (dst, child) in out.iter_mut().zip(children.iter()) {
            *dst = self.raw_from_base(parent, child, map, scratch);
        }
    }

    /// Batch value evaluation for sibling `children` of `parent`, precomputing the shared base once.
    pub fn value_batch_from_base(
        &self,
        parent: &State,
        children: &[State],
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
        out: &mut [f64],
    ) {
        assert_eq!(out.len(), children.len());
        if children.is_empty() {
            return;
        }
        self.prepare_base(parent, map, scratch);
        for (dst, child) in out.iter_mut().zip(children.iter()) {
            *dst = self.value_from_base(parent, child, map, scratch);
        }
    }

    fn init_first_slot_meta(
        parent: &State,
        child: &State,
        slot: usize,
        scratch: &mut DistillScratch,
    ) {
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

        scratch.base_done[slot] = child.done;
        scratch.base_plays_left[slot] = child.plays_left;
        scratch.base_stance_level[slot] = child.stance_level;
        scratch.base_next_cost[slot] = child.next_cost.map(|(v, _)| v);
        scratch.base_lens[slot] = [
            child.triggers.len() as u32,
            child.delayed.len() as u32,
            child.repeat.len() as u32,
            child.deck.len() as u32,
            child.hand.len() as u32,
            child.discard.len() as u32,
            child.removed.len() as u32,
            child.held.len() as u32,
        ];
        scratch.base_score[slot] = child.score;
        scratch.base_res[slot] = [
            child.stamina,
            child.max_stamina,
            child.genki,
            child.impression,
            child.focus,
            child.motivation,
            child.good,
            child.perfect,
            child.fullpower,
            child.enthusiasm,
            child.cost_cut,
            child.debuff_immune,
            child.consumed_genki,
            child.consumed_impression,
            child.consumed_stamina,
            0,
        ];
        scratch.base_tbuff[slot] = child.tbuff;
        scratch.base_pct_empty[slot] = child.pct.is_empty();
        scratch.base_pct_eq_parent[slot] = child.pct.as_slice() == parent.pct.as_slice();
        scratch.base_stance[slot] = child.stance;
        scratch.base_meta_left_matches_slot[slot] = true;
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
        let w1_dense = self.w1_dense.as_slice();
        let proj = self.proj.as_slice();
        let w2 = self.w2.as_slice();
        let b2 = self.b2.as_slice();
        let w3 = self.w3.as_slice();
        let slot = child.turn_over as usize;
        let other = 1 - slot;

        if !scratch.has_slot[0] && !scratch.has_slot[1] {
            let bd: &mut [f32; N_DENSE] = (&mut scratch.base_dense[slot].0[..N_DENSE])
                .try_into()
                .unwrap();
            encode_dense(child, bd);
            Self::init_first_slot_meta(parent, child, slot, scratch);
            if slot == 1 {
                let (s0, s1) = scratch.base_a1.split_at_mut(1);
                s1[0][..h1].copy_from_slice(&s0[0][..h1]);
            }
            let combined = &mut scratch.base_a1[slot][..h1];
            for (i, &x) in scratch.base_dense[slot].0[..N_DENSE].iter().enumerate() {
                if x != 0.0 {
                    let row = &w1_dense[i * h1..(i + 1) * h1];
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
                scratch.base_dense[slot] = scratch.base_dense[other].clone();
                Self::fill_schedule_slot(child, slot, scratch);
                Self::copy_slot_scalar_meta(other, slot, scratch);
                scratch.has_slot[slot] = true;
                let (s0, s1) = scratch.base_a1.split_at_mut(1);
                let (src, dst) = if other == 0 {
                    (&s0[0][..h1], &mut s1[0][..h1])
                } else {
                    (&s1[0][..h1], &mut s0[0][..h1])
                };
                dst.copy_from_slice(src);
                for &idx in &[1usize, 2, 3, 17, 18, 19, 20, 21, 22, 23, 24, 25] {
                    let d = scratch.base_dense[slot].0[idx] - scratch.base_dense[other].0[idx];
                    if d != 0.0 {
                        let row = &w1_dense[idx * h1..(idx + 1) * h1];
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
                let d = scratch.dense[i] - scratch.base_dense[use_slot].0[i];
                if d != 0.0 {
                    let row = &w1_dense[i * h1..(i + 1) * h1];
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
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                } else if cd.len() > pd.len() && &cd[..pd.len()] == pd {
                    for &inst in &cd[pd.len()..] {
                        let off = self.proj_offset(map.get(child.cards[inst]), 0);
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                } else {
                    for &inst in pd {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 0);
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                    for &inst in cd {
                        let off = self.proj_offset(map.get(child.cards[inst]), 0);
                        let row = &proj[off..off + h1];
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
                            let row = &proj[off..off + h1];
                            for j in 0..h1 {
                                a1[j] += row[j];
                            }
                        }
                        handled = true;
                    } else if &ph[pos + 1..] == &ch[pos..pl - 1] {
                        let off = self.proj_offset(map.get(parent.cards[ph[pos]]), 1);
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                        for &inst in &ch[pl - 1..] {
                            let off = self.proj_offset(map.get(child.cards[inst]), 1);
                            let row = &proj[off..off + h1];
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
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                    for &inst in ch {
                        let off = self.proj_offset(map.get(child.cards[inst]), 1);
                        let row = &proj[off..off + h1];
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
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] += row[j];
                        }
                    }
                } else if cdis.len() < pdis.len() && &pdis[..cdis.len()] == cdis {
                    for &inst in &pdis[cdis.len()..] {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 2);
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                } else {
                    for &inst in pdis {
                        let off = self.proj_offset(map.get(parent.cards[inst]), 2);
                        let row = &proj[off..off + h1];
                        for j in 0..h1 {
                            a1[j] -= row[j];
                        }
                    }
                    for &inst in cdis {
                        let off = self.proj_offset(map.get(child.cards[inst]), 2);
                        let row = &proj[off..off + h1];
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
                    let row = &proj[off..off + h1];
                    for j in 0..h1 {
                        a1[j] -= row[j];
                    }
                }
                for &inst in cheld {
                    let off = self.proj_offset(map.get(child.cards[inst]), 2);
                    let row = &proj[off..off + h1];
                    for j in 0..h1 {
                        a1[j] += row[j];
                    }
                }
            }
        }

        // Layer 2 + Layer 3
        let a1 = &scratch.a1[..h1];
        let a2 = &mut scratch.a2[..h2];
        a2.copy_from_slice(b2);
        for (i, &val) in a1.iter().enumerate() {
            if val > 0.0 {
                let row = &w2[i * h2..(i + 1) * h2];
                for j in 0..h2 {
                    a2[j] += val * row[j];
                }
            }
        }
        let mut acc = self.b3;
        for j in 0..h2 {
            let v = a2[j];
            if v > 0.0 {
                acc += v * w3[j];
            }
        }
        acc * self.ysd + self.ymu
    }

    /// Exact scalar `128×64` full evaluator — bit-exact with `eval_single_128_64_avx2`.
    fn raw_single_128_64_scalar(
        &self,
        s: &State,
        map: &PoolVocabMap,
        scratch: &mut DistillScratch,
    ) -> f32 {
        encode_dense(s, &mut scratch.dense);
        let w1_lo = self.w1_dense_lo.as_slice();
        let w1_hi = self.w1_dense_hi.as_slice();
        let mut a1 = [0.0f32; 128];
        a1.copy_from_slice(&self.b1_eff.as_slice()[..128]);
        for (i, &x) in scratch.dense.iter().enumerate() {
            if x != 0.0 {
                let off = i * 64;
                let r_lo = &w1_lo[off..off + 64];
                let r_hi = &w1_hi[off..off + 64];
                for j in 0..64 {
                    a1[j] = x.mul_add(r_lo[j], a1[j]);
                    a1[64 + j] = x.mul_add(r_hi[j], a1[64 + j]);
                }
            }
        }
        self.with_state_zone_ptrs_128(s, map, |ptrs| {
            for &p in ptrs {
                let row = unsafe { std::slice::from_raw_parts(p, 128) };
                for j in 0..128 {
                    a1[j] += row[j];
                }
            }
        });
        relu_l2_l3_128_64_scalar(
            &a1,
            self.w2.as_slice(),
            self.b2.as_slice(),
            self.w3.as_slice(),
            self.b3,
            self.ysd,
            self.ymu,
        )
    }

    /// Zero-allocation raw network output for one `State`.
    #[inline]
    pub fn raw_single(&self, s: &State, map: &PoolVocabMap, scratch: &mut DistillScratch) -> f32 {
        if self.fast_128_64 {
            #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
            if self.use_avx2 {
                let mut dense_aligned = Aligned96([0.0; 96]);
                encode_dense(s, (&mut dense_aligned.0[..N_DENSE]).try_into().unwrap());
                return self.with_state_zone_ptrs_128(s, map, |add_ptrs| {
                    // SAFETY: `use_avx2` verified AVX2 + FMA, `fast_128_64` verified h1 == 128, h2 == 64.
                    unsafe {
                        simd_x86::eval_single_128_64_avx2(
                            self.b1_eff.as_ptr(),
                            &dense_aligned,
                            self.w1_dense_lo.as_ptr(),
                            self.w1_dense_hi.as_ptr(),
                            add_ptrs,
                            self.w2.as_ptr(),
                            self.b2.as_ptr(),
                            self.w3.as_ptr(),
                            self.b3,
                            self.ysd,
                            self.ymu,
                        )
                    }
                });
            }
            return self.raw_single_128_64_scalar(s, map, scratch);
        }

        encode_dense(s, &mut scratch.dense);
        let h1 = self.h1;
        let h2 = self.h2;
        let w1_dense = self.w1_dense.as_slice();
        let proj = self.proj.as_slice();
        let w2 = self.w2.as_slice();
        let b2 = self.b2.as_slice();
        let w3 = self.w3.as_slice();

        let a1 = &mut scratch.a1[..h1];
        a1.copy_from_slice(self.b1_eff.as_slice());

        // Layer 1 (dense): skip exact zeros (~55% of features are 0 in typical states)
        for (i, &x) in scratch.dense.iter().enumerate() {
            if x != 0.0 {
                let row = &w1_dense[i * h1..(i + 1) * h1];
                for j in 0..h1 {
                    a1[j] += x * row[j];
                }
            }
        }

        // Layer 1 (zone card embeddings: 0 = deck, 1 = hand, 2 = discard + held)
        for &inst in &s.deck {
            let off = self.proj_offset(map.get(s.cards[inst]), 0);
            let row = &proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }
        for &inst in &s.hand {
            let off = self.proj_offset(map.get(s.cards[inst]), 1);
            let row = &proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }
        for &inst in s.discard.iter().chain(s.held.iter()) {
            let off = self.proj_offset(map.get(s.cards[inst]), 2);
            let row = &proj[off..off + h1];
            for j in 0..h1 {
                a1[j] += row[j];
            }
        }

        // Layer 2: ReLU(a1) @ w2 + b2 (skip non-positive activations)
        let a2 = &mut scratch.a2[..h2];
        a2.copy_from_slice(b2);
        for (i, &val) in a1.iter().enumerate() {
            if val > 0.0 {
                let row = &w2[i * h2..(i + 1) * h2];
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
                acc += v * w3[j];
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
        let map = PoolVocabMap::build_vocab_only(&s.pool, self);
        let mut scratch = DistillScratch::new(self);
        self.raw_single(s, &map, &mut scratch) as f64
    }

    /// Convenience one-off value evaluation (allocates a map & scratch; prefer `value_single` in loops).
    pub fn value(&self, s: &State) -> f64 {
        let map = PoolVocabMap::build_vocab_only(&s.pool, self);
        let mut scratch = DistillScratch::new(self);
        self.value_single(s, &map, &mut scratch)
    }
}

/// Scalar `128×64` fused Layer 2 + Layer 3 matching the exact FMA and 16-lane reduction order
/// of `simd_x86::relu_l2_l3_128_64_masked` (bit-exact across x86 AVX2 and non-AVX2 CPUs).
#[inline]
fn relu_l2_l3_128_64_scalar(
    a1: &[f32; 128],
    w2: &[f32],
    b2: &[f32],
    w3: &[f32],
    b3: f32,
    ysd: f32,
    ymu: f32,
) -> f32 {
    let mut hidden = [0.0f32; 64];
    hidden.copy_from_slice(&b2[..64]);
    for (i, &x) in a1.iter().enumerate() {
        if x > 0.0 {
            let row = &w2[i * 64..(i + 1) * 64];
            for j in 0..64 {
                hidden[j] = x.mul_add(row[j], hidden[j]);
            }
        }
    }
    let mut sums = [0.0f32; 16];
    for i in 0..64 {
        let x = hidden[i].max(0.0);
        sums[i % 16] = if i < 16 {
            x * w3[i]
        } else {
            x.mul_add(w3[i], sums[i % 16])
        };
    }
    for i in 0..8 {
        sums[i] += sums[i + 8];
    }
    for i in 0..4 {
        sums[i] += sums[i + 4];
    }
    let dot = (sums[0] + sums[1]) + (sums[2] + sums[3]);
    (dot + b3) * ysd + ymu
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

    use super::{Aligned96, Aligned128, N_DENSE};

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

    /// Extract a 64-bit `> 0.0` ReLU activity mask directly from 8 live YMM registers.
    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn positive_mask_64(
        v0: __m256,
        v1: __m256,
        v2: __m256,
        v3: __m256,
        v4: __m256,
        v5: __m256,
        v6: __m256,
        v7: __m256,
    ) -> u64 {
        let zero = _mm256_setzero_ps();
        let m0 = _mm256_movemask_ps(_mm256_cmp_ps(v0, zero, _CMP_GT_OQ)) as u32 as u64;
        let m1 = _mm256_movemask_ps(_mm256_cmp_ps(v1, zero, _CMP_GT_OQ)) as u32 as u64;
        let m2 = _mm256_movemask_ps(_mm256_cmp_ps(v2, zero, _CMP_GT_OQ)) as u32 as u64;
        let m3 = _mm256_movemask_ps(_mm256_cmp_ps(v3, zero, _CMP_GT_OQ)) as u32 as u64;
        let m4 = _mm256_movemask_ps(_mm256_cmp_ps(v4, zero, _CMP_GT_OQ)) as u32 as u64;
        let m5 = _mm256_movemask_ps(_mm256_cmp_ps(v5, zero, _CMP_GT_OQ)) as u32 as u64;
        let m6 = _mm256_movemask_ps(_mm256_cmp_ps(v6, zero, _CMP_GT_OQ)) as u32 as u64;
        let m7 = _mm256_movemask_ps(_mm256_cmp_ps(v7, zero, _CMP_GT_OQ)) as u32 as u64;
        m0 | (m1 << 8)
            | (m2 << 16)
            | (m3 << 24)
            | (m4 << 32)
            | (m5 << 40)
            | (m6 << 48)
            | (m7 << 56)
    }

    /// Collect non-zero dense entries from an aligned 96-float buffer (`82..96` permanently `0.0`)
    /// using three grouped 32-bit AVX2 masks (zero scalar tail, 3 loop exits instead of 10).
    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn collect_nonzero_dense_ops(
        dense96: &Aligned96,
        ops_ptr: *mut (u32, f32),
    ) -> usize {
        let zero = _mm256_setzero_ps();
        let dp = dense96.0.as_ptr();
        let mut n_ops = 0usize;
        let mut chunk = 0usize;
        while chunk < 96 {
            let m0 = _mm256_movemask_ps(_mm256_cmp_ps(_mm256_load_ps(dp.add(chunk)), zero, _CMP_NEQ_UQ)) as u32;
            let m1 = _mm256_movemask_ps(_mm256_cmp_ps(_mm256_load_ps(dp.add(chunk + 8)), zero, _CMP_NEQ_UQ)) as u32;
            let m2 = _mm256_movemask_ps(_mm256_cmp_ps(_mm256_load_ps(dp.add(chunk + 16)), zero, _CMP_NEQ_UQ)) as u32;
            let m3 = _mm256_movemask_ps(_mm256_cmp_ps(_mm256_load_ps(dp.add(chunk + 24)), zero, _CMP_NEQ_UQ)) as u32;
            let mut mask = m0 | (m1 << 8) | (m2 << 16) | (m3 << 24);
            while mask != 0 {
                let b = mask.trailing_zeros() as usize;
                mask &= mask - 1;
                let idx = chunk + b;
                ops_ptr.add(n_ops).write(((idx * 64) as u32, *dp.add(idx)));
                n_ops += 1;
            }
            chunk += 32;
        }
        n_ops
    }

    /// Fused Layer 2 (`ReLU(a1) @ w2 + b2`) + Layer 3 (`ReLU(a2) · w3 + b3`) + denormalize,
    /// consuming pre-extracted 64-bit positive activity masks `(mask_lo, mask_hi)` without
    /// reloading `a1` into vector registers.
    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn relu_l2_l3_128_64_masked(
        a1: *const f32,
        mut mask_lo: u64,
        mut mask_hi: u64,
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

        while mask_lo != 0 {
            let i = mask_lo.trailing_zeros() as usize;
            mask_lo &= mask_lo - 1;
            let vv = _mm256_broadcast_ss(&*a1.add(i));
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
        while mask_hi != 0 {
            let i = 64 + mask_hi.trailing_zeros() as usize;
            mask_hi &= mask_hi - 1;
            let vv = _mm256_broadcast_ss(&*a1.add(i));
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

    /// Fused Layer 2 (`ReLU(a1) @ w2 + b2`) + Layer 3 (`ReLU(a2) · w3 + b3`) + denormalize.
    #[cfg(test)]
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
        let mask_lo = positive_mask_64(
            _mm256_loadu_ps(a1),
            _mm256_loadu_ps(a1.add(8)),
            _mm256_loadu_ps(a1.add(16)),
            _mm256_loadu_ps(a1.add(24)),
            _mm256_loadu_ps(a1.add(32)),
            _mm256_loadu_ps(a1.add(40)),
            _mm256_loadu_ps(a1.add(48)),
            _mm256_loadu_ps(a1.add(56)),
        );
        let mask_hi = positive_mask_64(
            _mm256_loadu_ps(a1.add(64)),
            _mm256_loadu_ps(a1.add(72)),
            _mm256_loadu_ps(a1.add(80)),
            _mm256_loadu_ps(a1.add(88)),
            _mm256_loadu_ps(a1.add(96)),
            _mm256_loadu_ps(a1.add(104)),
            _mm256_loadu_ps(a1.add(112)),
            _mm256_loadu_ps(a1.add(120)),
        );
        relu_l2_l3_128_64_masked(a1, mask_lo, mask_hi, w2, b2, w3, b3, ysd, ymu)
    }

    /// Register-resident 64-float Layer-1 half pass:
    /// loads `src[0..64]`, applies `pre_ops` (`w1_half`), optionally checkpoints into `save_mid`,
    /// applies `post_ops` (`w1_half`), subtracts `sub_ptrs` and adds `add_ptrs` at `proj_off`,
    /// stores `a1_dst[0..64]`, and returns the 64-bit `> 0.0` ReLU activity mask directly from YMMs.
    #[allow(clippy::too_many_arguments)]
    #[inline]
    #[target_feature(enable = "avx2,fma")]
    unsafe fn eval_half_64_avx2(
        src: *const f32,
        save_mid: Option<*mut f32>,
        pre_ops: &[(u32, f32)],
        post_ops: &[(u32, f32)],
        w1_half: *const f32,
        sub_ptrs: &[*const f32],
        add_ptrs: &[*const f32],
        proj_off: usize,
        a1_dst: *mut f32,
    ) -> u64 {
        let mut a0 = _mm256_load_ps(src);
        let mut a1 = _mm256_load_ps(src.add(8));
        let mut a2 = _mm256_load_ps(src.add(16));
        let mut a3 = _mm256_load_ps(src.add(24));
        let mut a4 = _mm256_load_ps(src.add(32));
        let mut a5 = _mm256_load_ps(src.add(40));
        let mut a6 = _mm256_load_ps(src.add(48));
        let mut a7 = _mm256_load_ps(src.add(56));
        for &(off, alpha) in pre_ops {
            let va = _mm256_set1_ps(alpha);
            let row = w1_half.add(off as usize);
            a0 = _mm256_fmadd_ps(va, _mm256_load_ps(row), a0);
            a1 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(8)), a1);
            a2 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(16)), a2);
            a3 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(24)), a3);
            a4 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(32)), a4);
            a5 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(40)), a5);
            a6 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(48)), a6);
            a7 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(56)), a7);
        }
        if let Some(mid) = save_mid {
            _mm256_store_ps(mid, a0);
            _mm256_store_ps(mid.add(8), a1);
            _mm256_store_ps(mid.add(16), a2);
            _mm256_store_ps(mid.add(24), a3);
            _mm256_store_ps(mid.add(32), a4);
            _mm256_store_ps(mid.add(40), a5);
            _mm256_store_ps(mid.add(48), a6);
            _mm256_store_ps(mid.add(56), a7);
        }
        for &(off, alpha) in post_ops {
            let va = _mm256_set1_ps(alpha);
            let row = w1_half.add(off as usize);
            a0 = _mm256_fmadd_ps(va, _mm256_load_ps(row), a0);
            a1 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(8)), a1);
            a2 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(16)), a2);
            a3 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(24)), a3);
            a4 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(32)), a4);
            a5 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(40)), a5);
            a6 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(48)), a6);
            a7 = _mm256_fmadd_ps(va, _mm256_load_ps(row.add(56)), a7);
        }
        for &p in sub_ptrs {
            let p = p.add(proj_off);
            a0 = _mm256_sub_ps(a0, _mm256_load_ps(p));
            a1 = _mm256_sub_ps(a1, _mm256_load_ps(p.add(8)));
            a2 = _mm256_sub_ps(a2, _mm256_load_ps(p.add(16)));
            a3 = _mm256_sub_ps(a3, _mm256_load_ps(p.add(24)));
            a4 = _mm256_sub_ps(a4, _mm256_load_ps(p.add(32)));
            a5 = _mm256_sub_ps(a5, _mm256_load_ps(p.add(40)));
            a6 = _mm256_sub_ps(a6, _mm256_load_ps(p.add(48)));
            a7 = _mm256_sub_ps(a7, _mm256_load_ps(p.add(56)));
        }
        for &p in add_ptrs {
            let p = p.add(proj_off);
            a0 = _mm256_add_ps(a0, _mm256_load_ps(p));
            a1 = _mm256_add_ps(a1, _mm256_load_ps(p.add(8)));
            a2 = _mm256_add_ps(a2, _mm256_load_ps(p.add(16)));
            a3 = _mm256_add_ps(a3, _mm256_load_ps(p.add(24)));
            a4 = _mm256_add_ps(a4, _mm256_load_ps(p.add(32)));
            a5 = _mm256_add_ps(a5, _mm256_load_ps(p.add(40)));
            a6 = _mm256_add_ps(a6, _mm256_load_ps(p.add(48)));
            a7 = _mm256_add_ps(a7, _mm256_load_ps(p.add(56)));
        }
        _mm256_store_ps(a1_dst, a0);
        _mm256_store_ps(a1_dst.add(8), a1);
        _mm256_store_ps(a1_dst.add(16), a2);
        _mm256_store_ps(a1_dst.add(24), a3);
        _mm256_store_ps(a1_dst.add(32), a4);
        _mm256_store_ps(a1_dst.add(40), a5);
        _mm256_store_ps(a1_dst.add(48), a6);
        _mm256_store_ps(a1_dst.add(56), a7);
        positive_mask_64(a0, a1, a2, a3, a4, a5, a6, a7)
    }

    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn init_base_zones_128_avx2(
        b1_eff: *const f32,
        ptrs: &[*const f32],
        base_out: *mut f32,
    ) {
        // Two 64-float register-resident passes: zero intermediate stores to `base_out`
        for half_off in [0usize, 64] {
            let mut a0 = _mm256_load_ps(b1_eff.add(half_off));
            let mut a1 = _mm256_load_ps(b1_eff.add(half_off + 8));
            let mut a2 = _mm256_load_ps(b1_eff.add(half_off + 16));
            let mut a3 = _mm256_load_ps(b1_eff.add(half_off + 24));
            let mut a4 = _mm256_load_ps(b1_eff.add(half_off + 32));
            let mut a5 = _mm256_load_ps(b1_eff.add(half_off + 40));
            let mut a6 = _mm256_load_ps(b1_eff.add(half_off + 48));
            let mut a7 = _mm256_load_ps(b1_eff.add(half_off + 56));
            for &p in ptrs {
                let p = p.add(half_off);
                a0 = _mm256_add_ps(a0, _mm256_load_ps(p));
                a1 = _mm256_add_ps(a1, _mm256_load_ps(p.add(8)));
                a2 = _mm256_add_ps(a2, _mm256_load_ps(p.add(16)));
                a3 = _mm256_add_ps(a3, _mm256_load_ps(p.add(24)));
                a4 = _mm256_add_ps(a4, _mm256_load_ps(p.add(32)));
                a5 = _mm256_add_ps(a5, _mm256_load_ps(p.add(40)));
                a6 = _mm256_add_ps(a6, _mm256_load_ps(p.add(48)));
                a7 = _mm256_add_ps(a7, _mm256_load_ps(p.add(56)));
            }
            let out = base_out.add(half_off);
            _mm256_store_ps(out, a0);
            _mm256_store_ps(out.add(8), a1);
            _mm256_store_ps(out.add(16), a2);
            _mm256_store_ps(out.add(24), a3);
            _mm256_store_ps(out.add(32), a4);
            _mm256_store_ps(out.add(40), a5);
            _mm256_store_ps(out.add(48), a6);
            _mm256_store_ps(out.add(56), a7);
        }
    }

    /// Fused first-sibling kernel: computes `dst_slot = src_zones + dense_ops * w1`, stores
    /// `dst_slot` for later siblings, then applies `sub_ptrs`/`add_ptrs` in registers, extracts
    /// `(mask_lo, mask_hi)` in registers, and evaluates L2+L3 with zero reload of `dst_slot`.
    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_first_sibling_128_64_avx2(
        src_zones: *const f32,
        dst_slot: *mut f32,
        base_dense: &Aligned96,
        w1_lo: *const f32,
        w1_hi: *const f32,
        add_ptrs: &[*const f32],
        sub_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        let mut dense_ops = MaybeUninit::<[(u32, f32); N_DENSE]>::uninit();
        let ops_ptr = dense_ops.as_mut_ptr() as *mut (u32, f32);
        let n_ops = collect_nonzero_dense_ops(base_dense, ops_ptr);
        let d_slice = std::slice::from_raw_parts(ops_ptr, n_ops);

        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        let mask_lo = eval_half_64_avx2(
            src_zones,
            Some(dst_slot),
            d_slice,
            &[],
            w1_lo,
            sub_ptrs,
            add_ptrs,
            0,
            a1p,
        );
        let mask_hi = eval_half_64_avx2(
            src_zones.add(64),
            Some(dst_slot.add(64)),
            d_slice,
            &[],
            w1_hi,
            sub_ptrs,
            add_ptrs,
            64,
            a1p.add(64),
        );
        relu_l2_l3_128_64_masked(a1p, mask_lo, mask_hi, w2, b2, w3, b3, ysd, ymu)
    }

    /// Fused Case-2 kernel: transitions `src_other -> dst_slot` via `sched_ops` and immediately
    /// applies `dense_ops`, `sub_ptrs`, `add_ptrs` in registers before L2+L3 (zero reload).
    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_second_slot_sibling_128_64_avx2(
        src_other: *const f32,
        dst_slot: *mut f32,
        sched_ops: &[(u32, f32)],
        dense_ops: &[(u32, f32)],
        w1_lo: *const f32,
        w1_hi: *const f32,
        add_ptrs: &[*const f32],
        sub_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        let mask_lo = eval_half_64_avx2(
            src_other,
            Some(dst_slot),
            sched_ops,
            dense_ops,
            w1_lo,
            sub_ptrs,
            add_ptrs,
            0,
            a1p,
        );
        let mask_hi = eval_half_64_avx2(
            src_other.add(64),
            Some(dst_slot.add(64)),
            sched_ops,
            dense_ops,
            w1_hi,
            sub_ptrs,
            add_ptrs,
            64,
            a1p.add(64),
        );
        relu_l2_l3_128_64_masked(a1p, mask_lo, mask_hi, w2, b2, w3, b3, ysd, ymu)
    }

    /// Fused subsequent-sibling kernel: starts from `base_a1`, applies pre-collected `dense_ops`
    /// plus `sub_ptrs`/`add_ptrs` in registers, extracts `(mask_lo, mask_hi)`, and evaluates L2+L3.
    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_next_sibling_ops_128_64_avx2(
        base_a1: *const f32,
        dense_ops: &[(u32, f32)],
        w1_lo: *const f32,
        w1_hi: *const f32,
        add_ptrs: &[*const f32],
        sub_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        let mask_lo = eval_half_64_avx2(
            base_a1,
            None,
            &[],
            dense_ops,
            w1_lo,
            sub_ptrs,
            add_ptrs,
            0,
            a1p,
        );
        let mask_hi = eval_half_64_avx2(
            base_a1.add(64),
            None,
            &[],
            dense_ops,
            w1_hi,
            sub_ptrs,
            add_ptrs,
            64,
            a1p.add(64),
        );
        relu_l2_l3_128_64_masked(a1p, mask_lo, mask_hi, w2, b2, w3, b3, ysd, ymu)
    }

    /// Fused full single-state kernel: grouped dense mask + split `w1_dense` + `add_ptrs` +
    /// in-register ReLU masks + L2+L3.
    #[allow(clippy::too_many_arguments)]
    #[target_feature(enable = "avx2,fma")]
    pub(super) unsafe fn eval_single_128_64_avx2(
        b1_eff: *const f32,
        dense: &Aligned96,
        w1_lo: *const f32,
        w1_hi: *const f32,
        add_ptrs: &[*const f32],
        w2: *const f32,
        b2: *const f32,
        w3: *const f32,
        b3: f32,
        ysd: f32,
        ymu: f32,
    ) -> f32 {
        let mut dense_ops = MaybeUninit::<[(u32, f32); N_DENSE]>::uninit();
        let ops_ptr = dense_ops.as_mut_ptr() as *mut (u32, f32);
        let n_ops = collect_nonzero_dense_ops(dense, ops_ptr);
        let d_slice = std::slice::from_raw_parts(ops_ptr, n_ops);

        let mut a1_uninit = MaybeUninit::<Aligned128>::uninit();
        let a1p = a1_uninit.as_mut_ptr() as *mut f32;
        let mask_lo = eval_half_64_avx2(b1_eff, None, &[], d_slice, w1_lo, &[], add_ptrs, 0, a1p);
        let mask_hi = eval_half_64_avx2(
            b1_eff.add(64),
            None,
            &[],
            d_slice,
            w1_hi,
            &[],
            add_ptrs,
            64,
            a1p.add(64),
        );
        relu_l2_l3_128_64_masked(a1p, mask_lo, mask_hi, w2, b2, w3, b3, ysd, ymu)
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

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;
    use std::path::PathBuf;

    use gk_rules::{Card, CardRule, CardType, Cost, Effect, Resource, StanceKind, load_cards};

    use super::*;
    use crate::engine::{apply, end_turn, legal_actions, new_state};
    use crate::rng::Rng;
    use crate::state::PctEntry;

    fn make_card(name: &str, cost: i32, effects: Vec<Effect>) -> Card {
        CardRule {
            plan: "センス".to_string(),
            card_type: CardType::Active,
            rarity: "R".to_string(),
            upgraded: name.ends_with('+'),
            cost: Cost {
                stamina: cost,
                direct: false,
                resources: BTreeMap::new(),
            },
            flags: Vec::new(),
            use_if: Vec::new(),
            rules: effects,
            ..Default::default()
        }
        .to_card(name)
    }

    fn score_eff(value: i32) -> Effect {
        Effect::Score {
            value,
            times: 1,
            focus_mult: 1.0,
            good_mult: 1.0,
            enth_mult: 1.0,
            fp_pct: 0,
            per_used: None,
        }
    }

    fn gain_eff(res: Resource, amount: f64) -> Effect {
        Effect::Gain {
            res,
            amount,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        }
    }

    fn make_synthetic_model_with_names(
        names: Vec<String>,
        h1: usize,
        h2: usize,
        emb_dim: usize,
        qmode: bool,
    ) -> DistillModel {
        let mut seed = 0x51a7_9e31u32;
        let mut next_f32 = |scale: f32| {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            ((seed as i32 as f32) / 2147483648.0) * scale
        };
        let nv = names.len();
        let nin = N_DENSE + 3 * emb_dim;
        let w = DistillWeightsJson {
            names,
            emb: (0..nv * emb_dim).map(|_| next_f32(0.4)).collect(),
            emb_dim,
            w1: (0..nin * h1).map(|_| next_f32(0.08)).collect(),
            b1: (0..h1).map(|_| next_f32(0.2)).collect(),
            w2: (0..h1 * h2).map(|_| next_f32(0.1)).collect(),
            b2: (0..h2).map(|_| next_f32(0.15)).collect(),
            w3: (0..h2).map(|_| next_f32(0.3)).collect(),
            b3: 0.125,
            mu: (0..N_DENSE).map(|i| (i as f32) * 0.05 - 1.0).collect(),
            sd: (0..N_DENSE).map(|i| 0.5 + ((i % 7) as f32) * 0.25).collect(),
            ymu: 1.75,
            ysd: 3.25,
            qmode,
        };
        DistillModel::from_json_bytes(&serde_json::to_vec(&w).unwrap()).unwrap()
    }

    fn make_synthetic_model(h1: usize, h2: usize, emb_dim: usize, qmode: bool) -> DistillModel {
        let names: Vec<String> = vec![
            "?", "hit", "draw_up", "buff_up", "stance_a", "stance_b", "filler", "extra",
        ]
        .into_iter()
        .map(String::from)
        .collect();
        make_synthetic_model_with_names(names, h1, h2, emb_dim, qmode)
    }

    fn find_qv2_path() -> Option<PathBuf> {
        let mut candidates = Vec::new();
        if let Ok(gk_data) = std::env::var("GK_DATA") {
            candidates.push(PathBuf::from(gk_data).join("models/q_v2.npz"));
        }
        candidates.push(PathBuf::from("/media/gakumas/data/models/q_v2.npz"));
        candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../data/models/q_v2.npz"));
        if let Ok(home) = std::env::var("HOME") {
            candidates.push(PathBuf::from(home).join(".cache/gk-research/q_v2.npz"));
        }
        candidates.into_iter().find(|p| p.is_file())
    }

    fn build_stress_parent_and_children(pool_cards: &[Card], seed: u64) -> (State, Vec<State>) {
        let mut rng = Rng::seed_from_u64(seed);
        let mut parent = new_state(
            pool_cards,
            &[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0],
            35,
            &mut rng,
            None,
            None,
            true,
        );
        parent.score = 1234;
        parent.focus = 3;
        parent.good = 2;
        parent.impression = 4;
        parent.genki = 7;
        parent.plays_left = 2;
        parent.pct.push(PctEntry {
            kind: PctKind::ScoreBoost,
            value: 50.0,
            turns: Some(3),
            fresh: false,
        });
        parent.pct.push(PctEntry {
            kind: PctKind::Gain(Resource::Focus),
            value: 25.0,
            turns: None,
            fresh: false,
        });

        let mut children = Vec::new();

        // 1. Sibling with turn_over = false, unchanged pct, changed score & stamina & hand/discard
        let mut c0 = parent.clone();
        c0.turn_over = false;
        c0.plays_left = 1;
        c0.score += 550;
        c0.stamina -= 3;
        if let Some(inst) = c0.hand.pop() {
            c0.discard.push(inst);
        }
        children.push(c0);

        // 2. Sibling with turn_over = true (triggers Case 2 schedule shift + left/tot change!)
        let mut c1 = parent.clone();
        c1.turn_over = true;
        c1.plays_left = 0;
        c1.score += 900;
        c1.focus += 2;
        c1.tbuff[TurnBuff::HalfCost as usize] = 2;
        if !c1.hand.is_empty() {
            let inst = c1.hand.remove(0);
            c1.discard.push(inst);
        }
        children.push(c1);

        // 3. Sibling on slot 1 with cleared pct, stance change, deck draw & held card
        let mut c2 = parent.clone();
        c2.turn_over = true;
        c2.plays_left = 0;
        c2.pct.clear();
        c2.stance = Some(StanceKind::Strength);
        c2.stance_level = 2;
        c2.next_cost = Some((0, 1));
        if let Some(d) = c2.deck.pop() {
            c2.hand.push(d);
        }
        if let Some(h) = c2.hand.pop() {
            c2.held.push(h);
        }
        children.push(c2);

        // 4. Sibling back on slot 0 with added pct, all-resource changes, tbuff changes, reshuffled deck
        let mut c3 = parent.clone();
        c3.turn_over = false;
        c3.plays_left = 1;
        c3.genki += 5;
        c3.motivation += 3;
        c3.perfect += 2;
        c3.fullpower += 4;
        c3.enthusiasm += 6;
        c3.cost_cut += 1;
        c3.debuff_immune += 2;
        c3.consumed_genki += 3;
        c3.consumed_impression += 1;
        c3.consumed_stamina += 4;
        c3.tbuff[TurnBuff::Bad as usize] = 1;
        c3.tbuff[TurnBuff::Pride as usize] = 3;
        c3.stance = Some(StanceKind::Fullpower);
        c3.stance_level = 1;
        c3.pct.push(PctEntry {
            kind: PctKind::Timid,
            value: 30.0,
            turns: Some(2),
            fresh: true,
        });
        c3.deck.reverse();
        children.push(c3);

        // 5. Sibling with turn_over = true and unchanged pct == parent.pct (tests Case-2 pct-left guard!)
        let mut c4 = parent.clone();
        c4.turn_over = true;
        c4.plays_left = 0;
        c4.score = parent.score;
        c4.impression = 9;
        children.push(c4);

        // 6. Sibling with `done = true` and `cards` mutated (tests fallback to `raw_single`)
        let mut c5 = parent.clone();
        c5.done = true;
        c5.turn_over = true;
        let first_id = c5.cards[0];
        c5.cards.push(first_id);
        let new_inst = c5.cards.len() - 1;
        c5.hand.push(new_inst);
        children.push(c5);

        // 7. Sibling with > 64 cards across zones + OOV CardId (exercises Vec fallback & OOV clamp)
        let mut c6 = parent.clone();
        c6.turn_over = false;
        let oov_id = CardId((c6.pool.len() + 3) as u16);
        for _ in 0..70 {
            let idx = c6.cards.len();
            c6.cards.push(oov_id);
            c6.discard.push(idx);
        }
        children.push(c6);

        (parent, children)
    }

    #[test]
    fn avx2_matches_scalar_bit_exact_on_synthetic_and_qv2() {
        let deck = vec![
            make_card("hit", 2, vec![score_eff(20)]),
            make_card("draw_up", 1, vec![Effect::Draw { n: 1 }]),
            make_card("buff_up", 2, vec![gain_eff(Resource::Focus, 2.0)]),
            make_card("stance_a", 1, vec![gain_eff(Resource::Genki, 5.0)]),
            make_card("stance_b", 1, vec![gain_eff(Resource::Good, 2.0)]),
            make_card("filler", 1, vec![score_eff(8)]),
            make_card("extra", 1, vec![score_eff(6)]),
        ];

        // 1. Synthetic 128×64 models (both qmode=true and qmode=false)
        for qmode in [true, false] {
            let model = make_synthetic_model(128, 64, 16, qmode);
            let (parent, children) = build_stress_parent_and_children(&deck, if qmode { 7 } else { 19 });
            let map_local = model.map_pool(&parent.pool);
            let map_uncached = PoolVocabMap::build_vocab_only(&parent.pool, &model);

            // Check both turn_over orderings (false-first and true-first)
            let reversed: Vec<State> = children.iter().rev().cloned().collect();
            for group in [&children, &reversed] {
                let mut sc_avx = DistillScratch::new(&model);
                let mut sc_sca = DistillScratch::new(&model);
                let mut sc_unc = DistillScratch::new(&model);
                let mut sc_batch = DistillScratch::new(&model);

                let mut batch_raw = vec![0.0f32; group.len()];
                let mut batch_val = vec![0.0f64; group.len()];
                model.raw_batch_from_base(&parent, group, &map_local, &mut sc_batch, &mut batch_raw);
                model.value_batch_from_base(&parent, group, &map_local, &mut sc_batch, &mut batch_val);

                model.prepare_base(&parent, &map_local, &mut sc_avx);
                model.prepare_base_128_scalar(&parent, &map_local, &mut sc_sca);
                model.prepare_base(&parent, &map_uncached, &mut sc_unc);

                for (i, c) in group.iter().enumerate() {
                    let s_avx = model.raw_single(c, &map_local, &mut sc_avx);
                    let s_sca = model.raw_single_128_64_scalar(c, &map_local, &mut sc_sca);
                    let s_unc = model.raw_single(c, &map_uncached, &mut sc_unc);
                    assert_eq!(
                        s_avx.to_bits(),
                        s_sca.to_bits(),
                        "raw_single AVX2 vs scalar mismatch on synthetic child {i} (qmode={qmode}): avx={s_avx} sca={s_sca}"
                    );
                    assert_eq!(
                        s_avx.to_bits(),
                        s_unc.to_bits(),
                        "raw_single proj_local vs uncached mismatch on child {i}"
                    );

                    let inc_avx = model.raw_from_base(&parent, c, &map_local, &mut sc_avx);
                    let inc_sca = model.raw_from_base_128_64_scalar(&parent, c, &map_local, &mut sc_sca);
                    let inc_unc = model.raw_from_base(&parent, c, &map_uncached, &mut sc_unc);
                    assert_eq!(
                        inc_avx.to_bits(),
                        inc_sca.to_bits(),
                        "raw_from_base AVX2 vs scalar mismatch on synthetic child {i} (qmode={qmode}): avx={inc_avx} sca={inc_sca}"
                    );
                    assert_eq!(
                        inc_avx.to_bits(),
                        inc_unc.to_bits(),
                        "raw_from_base proj_local vs uncached mismatch on child {i}"
                    );
                    assert_eq!(
                        inc_avx.to_bits(),
                        batch_raw[i].to_bits(),
                        "raw_batch_from_base mismatch on child {i}"
                    );
                    let val_expected = if qmode {
                        inc_avx as f64
                    } else if c.done {
                        c.score as f64
                    } else {
                        c.score as f64 + m_left(c) * (inc_avx as f64)
                    };
                    assert_eq!(batch_val[i].to_bits(), val_expected.to_bits());
                    assert!(
                        (inc_avx - s_avx).abs() < 1e-5,
                        "incremental vs full diverged on child {i}: diff={}",
                        (inc_avx - s_avx).abs()
                    );
                }
            }
        }

        // 2. Real q_v2.npz bit-exact verification across real 3-plan battles + randomized states
        let Some(qv2) = find_qv2_path() else {
            return;
        };
        let model = DistillModel::load(&qv2).expect("load q_v2.npz");
        assert_eq!(model.hidden_dims(), (128, 64));

        let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
        let lib = load_cards(&rules_dir).expect("load real rules");

        let decks: [&[&str]; 3] = [
            &[
                "国民的アイドル+",
                "魅惑の視線+",
                "存在感+",
                "シュプレヒコール+",
                "ハイタッチ+",
                "成就+",
                "静かな意志+",
                "アピールの基本",
                "ポーズの基本",
                "表現の基本",
            ],
            &[
                "200%スマイル+",
                "手書きのメッセージ+",
                "星屑センセーション+",
                "輝くキミへ+",
                "みんなの応援+",
                "ラブリーウインク+",
                "イメトレ+",
                "アピールの基本",
                "ポーズの基本",
                "表現の基本",
            ],
            &[
                "プライド+",
                "アイドル魂+",
                "積み重ね+",
                "全身全霊+",
                "頂点へ+",
                "総合芸術+",
                "カウントダウン+",
                "アピールの基本",
                "ポーズの基本",
                "表現の基本",
            ],
        ];

        let mut checked = 0usize;
        let mut decisions = 0usize;
        let mut max_inc_vs_full = 0.0f32;
        for (di, names) in decks.iter().enumerate() {
            let cards: Vec<Card> = names.iter().filter_map(|n| lib.get(*n).cloned()).collect();
            if cards.len() < 6 {
                continue;
            }
            let mut rng = Rng::seed_from_u64(300 + di as u64);
            let mut st = new_state(
                &cards,
                &[2.0, 2.0, 3.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0],
                40,
                &mut rng,
                None,
                Some(&lib),
                true,
            );
            let map = model.map_pool(&st.pool);
            let mut sc_avx = DistillScratch::new(&model);
            let mut sc_sca = DistillScratch::new(&model);
            let mut sc_ref = DistillScratch::new(&model);

            while !st.done {
                if st.turn_over {
                    end_turn(&mut st, &mut rng);
                    continue;
                }
                let acts = legal_actions(&st);
                let mut kids = Vec::with_capacity(acts.len());
                for a in acts {
                    let mut c = st.clone();
                    apply(&mut c, a, &mut rng);
                    c.chosen.clear();
                    kids.push(c);
                }

                model.prepare_base(&st, &map, &mut sc_avx);
                model.prepare_base_128_scalar(&st, &map, &mut sc_sca);

                let mut best_inc = (0usize, f32::NEG_INFINITY);
                let mut best_full = (0usize, f32::NEG_INFINITY);
                for (i, c) in kids.iter().enumerate() {
                    let full_avx = model.raw_single(c, &map, &mut sc_ref);
                    let full_sca = model.raw_single_128_64_scalar(c, &map, &mut sc_ref);
                    assert_eq!(
                        full_avx.to_bits(),
                        full_sca.to_bits(),
                        "q_v2 raw_single AVX2 vs scalar bit mismatch"
                    );

                    let inc_avx = model.raw_from_base(&st, c, &map, &mut sc_avx);
                    let inc_sca = model.raw_from_base_128_64_scalar(&st, c, &map, &mut sc_sca);
                    assert_eq!(
                        inc_avx.to_bits(),
                        inc_sca.to_bits(),
                        "q_v2 raw_from_base AVX2 vs scalar bit mismatch"
                    );

                    max_inc_vs_full = max_inc_vs_full.max((inc_avx - full_avx).abs());
                    if inc_avx > best_inc.1 {
                        best_inc = (i, inc_avx);
                    }
                    if full_avx > best_full.1 {
                        best_full = (i, full_avx);
                    }
                    checked += 1;
                }
                assert_eq!(
                    best_inc.0, best_full.0,
                    "q_v2 argmax action mismatch on deck {di} turn {}",
                    st.turn
                );
                decisions += 1;
                st = kids.swap_remove(best_inc.0);
            }
        }
        assert!(checked >= 50 && decisions >= 20);
        assert!(
            max_inc_vs_full < 1e-5,
            "q_v2 incremental vs full exceeded 1e-5: {max_inc_vs_full:.3e}"
        );
    }

    #[test]
    fn generic_non_128_64_incremental_matches_single() {
        let deck = vec![
            make_card("hit", 2, vec![score_eff(15)]),
            make_card("buff_up", 1, vec![gain_eff(Resource::Focus, 2.0)]),
            make_card("filler", 1, vec![gain_eff(Resource::Genki, 4.0)]),
            make_card("extra", 1, vec![Effect::Draw { n: 1 }]),
        ];
        let model = make_synthetic_model(40, 20, 8, false);
        let (parent, children) = build_stress_parent_and_children(&deck, 42);
        let map = model.map_pool(&parent.pool);
        let mut sc_inc = DistillScratch::new(&model);
        let mut sc_ref = DistillScratch::new(&model);
        let mut batch = vec![0.0f32; children.len()];
        model.raw_batch_from_base(&parent, &children, &map, &mut sc_inc, &mut batch);

        for (i, c) in children.iter().enumerate() {
            let full = model.raw_single(c, &map, &mut sc_ref);
            assert!(
                (batch[i] - full).abs() < 1e-4,
                "generic h1=40 h2=20 child {i} diverged: inc={} full={}",
                batch[i],
                full
            );
        }
    }

    #[test]
    fn nv_zero_rejected_and_mismatched_vocab_map_clamps_safely() {
        let emb_dim = 16;
        let h1 = 128;
        let h2 = 64;
        let nin = N_DENSE + 3 * emb_dim;
        let zero_vocab = DistillWeightsJson {
            names: Vec::new(),
            emb: Vec::new(),
            emb_dim,
            w1: vec![0.0; nin * h1],
            b1: vec![0.0; h1],
            w2: vec![0.0; h1 * h2],
            b2: vec![0.0; h2],
            w3: vec![0.0; h2],
            b3: 0.0,
            mu: vec![0.0; N_DENSE],
            sd: vec![1.0; N_DENSE],
            ymu: 0.0,
            ysd: 1.0,
            qmode: true,
        };
        assert!(DistillModel::from_json_bytes(&serde_json::to_vec(&zero_vocab).unwrap()).is_err());
        assert!(
            DistillModel::from_raw_arrays(
                Vec::new(),
                &[],
                0,
                emb_dim,
                &zero_vocab.w1,
                &zero_vocab.b1,
                &zero_vocab.w2,
                &zero_vocab.b2,
                &zero_vocab.w3,
                zero_vocab.b3,
                &zero_vocab.mu,
                &zero_vocab.sd,
                zero_vocab.ymu,
                zero_vocab.ysd,
                N_DENSE,
                h1,
                h2,
                true,
            )
            .is_err()
        );

        let deck = vec![
            make_card("hit", 2, vec![score_eff(20)]),
            make_card("draw_up", 1, vec![Effect::Draw { n: 1 }]),
            make_card("buff_up", 2, vec![gain_eff(Resource::Focus, 2.0)]),
            make_card("stance_a", 1, vec![gain_eff(Resource::Genki, 5.0)]),
        ];
        let small_model = make_synthetic_model_with_names(vec!["?".to_string()], h1, h2, emb_dim, true);
        let big_model = make_synthetic_model_with_names(
            vec![
                "?".to_string(),
                "hit".to_string(),
                "draw_up".to_string(),
                "buff_up".to_string(),
                "stance_a".to_string(),
            ],
            h1,
            h2,
            emb_dim,
            true,
        );
        let (parent, children) = build_stress_parent_and_children(&deck, 99);
        let big_map = big_model.map_pool(&parent.pool);
        assert!(big_map.get(parent.cards[0]) >= 1);
        let small_map = small_model.map_pool(&parent.pool);

        let mut sc_big = DistillScratch::new(&small_model);
        let mut sc_small = DistillScratch::new(&small_model);
        assert_eq!(
            small_model.raw_single(&parent, &big_map, &mut sc_big).to_bits(),
            small_model.raw_single(&parent, &small_map, &mut sc_small).to_bits()
        );

        small_model.prepare_base(&parent, &big_map, &mut sc_big);
        small_model.prepare_base(&parent, &small_map, &mut sc_small);
        for (ci, child) in children.iter().enumerate() {
            assert_eq!(
                small_model.raw_single(child, &big_map, &mut sc_big).to_bits(),
                small_model.raw_single(child, &small_map, &mut sc_small).to_bits(),
                "mismatched vocab map raw_single diverged on child {ci}"
            );
            assert_eq!(
                small_model.raw_from_base(&parent, child, &big_map, &mut sc_big).to_bits(),
                small_model.raw_from_base(&parent, child, &small_map, &mut sc_small).to_bits(),
                "mismatched vocab map raw_from_base diverged on child {ci}"
            );
        }
    }

    #[test]
    #[ignore = "run explicitly in release mode: cargo test --release -p gk-exam --lib microbench_qv2_distill_eval -- --ignored --nocapture"]
    fn microbench_qv2_distill_eval() {
        let qv2 = find_qv2_path().expect("q_v2.npz not found (set GK_DATA=/media/gakumas/data)");
        let model = DistillModel::load(&qv2).expect("load q_v2.npz");
        let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
        let lib = load_cards(&rules_dir).expect("load real rules");

        let decks: [&[&str]; 3] = [
            &[
                "国民的アイドル+",
                "魅惑の視線+",
                "存在感+",
                "シュプレヒコール+",
                "ハイタッチ+",
                "成就+",
                "静かな意志+",
                "アピールの基本",
                "ポーズの基本",
                "表現の基本",
            ],
            &[
                "200%スマイル+",
                "手書きのメッセージ+",
                "星屑センセーション+",
                "輝くキミへ+",
                "みんなの応援+",
                "ラブリーウインク+",
                "イメトレ+",
                "アピールの基本",
                "ポーズの基本",
                "表現の基本",
            ],
            &[
                "プライド+",
                "アイドル魂+",
                "積み重ね+",
                "全身全霊+",
                "頂点へ+",
                "総合芸術+",
                "カウントダウン+",
                "アピールの基本",
                "ポーズの基本",
                "表現の基本",
            ],
        ];

        let mut pairs: Vec<(PoolVocabMap, State, Vec<State>)> = Vec::new();
        for (di, names) in decks.iter().enumerate() {
            let cards: Vec<Card> = names.iter().filter_map(|n| lib.get(*n).cloned()).collect();
            let mut rng = Rng::seed_from_u64(100 + di as u64);
            let mut st = new_state(
                &cards,
                &[2.0, 2.0, 3.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0],
                40,
                &mut rng,
                None,
                Some(&lib),
                true,
            );
            let pmap = model.map_pool(&st.pool);
            let mut sc = DistillScratch::new(&model);
            while !st.done {
                if st.turn_over {
                    end_turn(&mut st, &mut rng);
                    continue;
                }
                let acts = legal_actions(&st);
                let mut kids = Vec::with_capacity(acts.len());
                let mut best_idx = 0usize;
                let mut best_v = f32::NEG_INFINITY;
                model.prepare_base(&st, &pmap, &mut sc);
                for (i, a) in acts.into_iter().enumerate() {
                    let mut c = st.clone();
                    apply(&mut c, a, &mut rng);
                    c.chosen.clear();
                    let v = model.raw_from_base(&st, &c, &pmap, &mut sc);
                    if v > best_v {
                        best_v = v;
                        best_idx = i;
                    }
                    kids.push(c);
                }
                let next_st = kids[best_idx].clone();
                if kids.len() >= 2 {
                    pairs.push((pmap.clone(), st.clone(), kids));
                }
                st = next_st;
            }
        }

        let n_evals_per_iter: usize = pairs.iter().map(|(_, _, ks)| ks.len()).sum();
        let iters_scalar = 80usize;
        let iters_avx = 400usize;
        let mut sc = DistillScratch::new(&model);

        // Warmup + exact bit-equality check
        let mut max_avx_vs_sca = 0.0f32;
        for (pmap, parent, kids) in &pairs {
            let mut sc_s = DistillScratch::new(&model);
            model.prepare_base(parent, pmap, &mut sc);
            model.prepare_base_128_scalar(parent, pmap, &mut sc_s);
            for c in kids {
                let a = model.raw_from_base(parent, c, pmap, &mut sc);
                let s = model.raw_from_base_128_64_scalar(parent, c, pmap, &mut sc_s);
                assert_eq!(a.to_bits(), s.to_bits());
                max_avx_vs_sca = max_avx_vs_sca.max((a - s).abs());
            }
        }

        let t0 = std::time::Instant::now();
        let mut sink0 = 0.0f64;
        for _ in 0..iters_scalar {
            for (pmap, _, kids) in &pairs {
                for c in kids {
                    sink0 += model.raw_single_128_64_scalar(c, pmap, &mut sc) as f64;
                }
            }
        }
        let ns_scalar_full =
            t0.elapsed().as_nanos() as f64 / (n_evals_per_iter * iters_scalar) as f64;

        let t1 = std::time::Instant::now();
        let mut sink1 = 0.0f64;
        for _ in 0..iters_scalar {
            for (pmap, parent, kids) in &pairs {
                model.prepare_base_128_scalar(parent, pmap, &mut sc);
                for c in kids {
                    sink1 += model.raw_from_base_128_64_scalar(parent, c, pmap, &mut sc) as f64;
                }
            }
        }
        let ns_scalar_inc =
            t1.elapsed().as_nanos() as f64 / (n_evals_per_iter * iters_scalar) as f64;

        let t2 = std::time::Instant::now();
        let mut sink2 = 0.0f64;
        for _ in 0..iters_avx {
            for (pmap, _, kids) in &pairs {
                for c in kids {
                    sink2 += model.raw_single(c, pmap, &mut sc) as f64;
                }
            }
        }
        let ns_avx_full = t2.elapsed().as_nanos() as f64 / (n_evals_per_iter * iters_avx) as f64;

        let t3 = std::time::Instant::now();
        let mut sink3 = 0.0f64;
        for _ in 0..iters_avx {
            for (pmap, parent, kids) in &pairs {
                model.prepare_base(parent, pmap, &mut sc);
                for c in kids {
                    sink3 += model.raw_from_base(parent, c, pmap, &mut sc) as f64;
                }
            }
        }
        let ns_avx_inc = t3.elapsed().as_nanos() as f64 / (n_evals_per_iter * iters_avx) as f64;

        let mut batch_buf = Vec::new();
        let t4 = std::time::Instant::now();
        let mut sink4 = 0.0f64;
        for _ in 0..iters_avx {
            for (pmap, parent, kids) in &pairs {
                batch_buf.resize(kids.len(), 0.0f32);
                model.raw_batch_from_base(parent, kids, pmap, &mut sc, &mut batch_buf);
                for &v in &batch_buf {
                    sink4 += v as f64;
                }
            }
        }
        let ns_avx_batch = t4.elapsed().as_nanos() as f64 / (n_evals_per_iter * iters_avx) as f64;

        assert_eq!(max_avx_vs_sca, 0.0);
        assert!((sink3 - sink4).abs() == 0.0);
        assert!(sink0.is_finite() && sink1.is_finite() && sink2.is_finite());
        eprintln!(
            "[distill q_v2 microbench] decisions={} evals/iter={} max_avx_vs_scalar={:.1e} | \
             scalar_full={:.0} ns | scalar_inc={:.0} ns | avx2_full={:.0} ns ({:.2}x vs scalar) | \
             avx2_inc={:.0} ns ({:.2}x vs scalar_full, {:.2}x vs avx2_full) | avx2_batch={:.0} ns",
            pairs.len(),
            n_evals_per_iter,
            max_avx_vs_sca,
            ns_scalar_full,
            ns_scalar_inc,
            ns_avx_full,
            ns_scalar_full / ns_avx_full.max(1e-9),
            ns_avx_inc,
            ns_scalar_full / ns_avx_inc.max(1e-9),
            ns_avx_full / ns_avx_inc.max(1e-9),
            ns_avx_batch,
        );
    }

    #[test]
    fn large_pool_compact_proj_local_is_bit_exact_including_out_of_deck_and_oov_cards() {
        use std::collections::BTreeMap;

        // Build a synthetic 1,050-card library (> MAX_LOCAL_PROJ_CARDS = 256)
        // with matching 128×64 model vocab covering most names and leaving some OOV.
        let mut lib: BTreeMap<String, Card> = BTreeMap::new();
        let mut vocab_names = vec!["?".to_string()];
        for i in 0..1050 {
            let name = format!("card_{i:04}");
            let card = make_card(&name, 1, vec![score_eff((i % 20 + 1) as i32)]);
            lib.insert(name.clone(), card);
            if i % 3 != 0 {
                vocab_names.push(name);
            }
        }
        // Add an upgrade target for card_0001 to verify upgrades are packed too.
        let upg_card = make_card("card_0001+", 1, vec![score_eff(30)]);
        lib.insert(upg_card.name.clone(), upg_card);
        vocab_names.push("card_0001+".to_string());

        let model = make_synthetic_model_with_names(vocab_names, 128, 64, 16, true);
        let deck_names = [
            "card_0001",
            "card_0002",
            "card_0003", // OOV in vocab -> maps to 0
            "card_0010",
            "card_0050",
            "card_0250",
            "card_0777",
            "card_1040",
        ];
        let deck: Vec<Card> = deck_names.iter().map(|n| lib[*n].clone()).collect();
        let mut rng = Rng::seed_from_u64(42);
        let mut parent = crate::engine::new_state(
            &deck,
            &[1.0, 1.2, 1.5, 2.0, 2.5],
            30,
            &mut rng,
            Some(30),
            Some(&lib),
            true,
        );
        assert!(
            parent.pool.len() > MAX_LOCAL_PROJ_CARDS,
            "expected large pool > {}, got {}",
            MAX_LOCAL_PROJ_CARDS,
            parent.pool.len()
        );

        let map_default = model.map_pool(&parent.pool);
        assert!(!map_default.has_proj_local(), "default map_pool stays uncached for >256 pools");

        let map_compact = model.map_pool_for_state(&parent);
        assert!(map_compact.has_proj_local(), "deck-compact map should populate proj_local");
        assert!(
            map_compact.local_proj_slots() <= 16,
            "expected compact slot count <= 16, got {}",
            map_compact.local_proj_slots()
        );

        // Derived compact map from base_map shares card_to_vocab without rehashing.
        let map_derived = map_default.with_compact_for_state(&parent, &model);
        assert!(map_derived.has_proj_local());
        assert!(Arc::ptr_eq(&map_default.card_to_vocab, &map_derived.card_to_vocab));
        assert_eq!(map_compact.local_proj_slots(), map_derived.local_proj_slots());

        let map_uncached = PoolVocabMap::build_vocab_only(&parent.pool, &model);

        // Build children exercising: normal legal plays, upgraded deck card, out-of-deck card
        // generated mid-battle (present in pool, NOT in compact proj_local -> fallback to model.proj),
        // and out-of-pool CardId (clamped to OOV vocab 0).
        let mut children = Vec::new();
        for a in crate::engine::legal_actions(&parent) {
            let mut c = parent.clone();
            let mut r = Rng::seed_from_u64(123);
            crate::engine::apply(&mut c, a, &mut r);
            children.push(c);
        }

        // Inject an out-of-deck card (exists in pool & vocab, NOT in compact table) into hand/discard/deck
        let out_of_deck_id = parent.pool.id_by_name("card_0998").unwrap();
        let mut c_out_of_deck = parent.clone();
        let new_inst = c_out_of_deck.cards.len();
        c_out_of_deck.cards.push(out_of_deck_id);
        c_out_of_deck.mods.push(crate::state::CardMods::default());
        c_out_of_deck.hand.push(new_inst);
        children.push(c_out_of_deck.clone());

        // Also test when parent itself already has an out-of-deck card and an out-of-pool OOV CardId
        let oov_cid = CardId((parent.pool.len() + 5) as u16);
        let oov_inst = parent.cards.len();
        parent.cards.push(out_of_deck_id);
        parent.mods.push(crate::state::CardMods::default());
        parent.discard.push(oov_inst);
        let oov_inst2 = parent.cards.len();
        parent.cards.push(oov_cid);
        parent.mods.push(crate::state::CardMods::default());
        parent.held.push(oov_inst2);

        let mut c_zone_delta = parent.clone();
        c_zone_delta.discard.pop();
        c_zone_delta.deck.push(oov_inst);
        children.push(c_zone_delta);

        let mut sc_cmp = DistillScratch::new(&model);
        let mut sc_drv = DistillScratch::new(&model);
        let mut sc_unc = DistillScratch::new(&model);
        let mut sc_sca = DistillScratch::new(&model);

        model.prepare_base(&parent, &map_compact, &mut sc_cmp);
        model.prepare_base(&parent, &map_derived, &mut sc_drv);
        model.prepare_base(&parent, &map_uncached, &mut sc_unc);
        model.prepare_base_128_scalar(&parent, &map_compact, &mut sc_sca);

        for (i, c) in children.iter().enumerate() {
            let s_cmp = model.raw_single(c, &map_compact, &mut sc_cmp);
            let s_drv = model.raw_single(c, &map_derived, &mut sc_drv);
            let s_unc = model.raw_single(c, &map_uncached, &mut sc_unc);
            let s_sca = model.raw_single_128_64_scalar(c, &map_compact, &mut sc_sca);
            assert_eq!(s_cmp.to_bits(), s_unc.to_bits(), "raw_single compact vs uncached mismatch at {i}");
            assert_eq!(s_drv.to_bits(), s_unc.to_bits(), "raw_single derived vs uncached mismatch at {i}");
            assert_eq!(s_sca.to_bits(), s_unc.to_bits(), "raw_single scalar compact vs uncached mismatch at {i}");

            let i_cmp = model.raw_from_base(&parent, c, &map_compact, &mut sc_cmp);
            let i_drv = model.raw_from_base(&parent, c, &map_derived, &mut sc_drv);
            let i_unc = model.raw_from_base(&parent, c, &map_uncached, &mut sc_unc);
            let i_sca = model.raw_from_base_128_64_scalar(&parent, c, &map_compact, &mut sc_sca);
            assert_eq!(i_cmp.to_bits(), i_unc.to_bits(), "raw_from_base compact vs uncached mismatch at {i}");
            assert_eq!(i_drv.to_bits(), i_unc.to_bits(), "raw_from_base derived vs uncached mismatch at {i}");
            assert_eq!(i_sca.to_bits(), i_unc.to_bits(), "raw_from_base scalar compact vs uncached mismatch at {i}");
        }

        // Also test with real 1,045-card rules + real q_v2.npz if available
        let Some(qv2) = find_qv2_path() else {
            return;
        };
        let real_model = DistillModel::load(&qv2).expect("load q_v2.npz");
        let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
        let real_lib = load_cards(&rules_dir).expect("load real rules");
        let real_deck: Vec<Card> = [
            "国民的アイドル+",
            "魅惑の視線+",
            "存在感+",
            "シュプレヒコール+",
            "ハイタッチ+",
            "アピールの基本",
            "ポーズの基本",
            "表現の基本",
        ]
        .iter()
        .filter_map(|n| real_lib.get(*n).cloned())
        .collect();
        let mut rrng = Rng::seed_from_u64(77);
        let st = crate::engine::new_state(
            &real_deck,
            &[1.0, 1.0, 1.5, 2.0, 2.5, 3.0],
            35,
            &mut rrng,
            Some(35),
            Some(&real_lib),
            true,
        );
        assert!(st.pool.len() > MAX_LOCAL_PROJ_CARDS);
        let rmap_cmp = real_model.map_pool_for_state(&st);
        let rmap_unc = PoolVocabMap::build_vocab_only(&st.pool, &real_model);
        assert!(rmap_cmp.has_proj_local());
        assert!(rmap_cmp.local_proj_slots() <= 32);

        let mut sc1 = DistillScratch::new(&real_model);
        let mut sc2 = DistillScratch::new(&real_model);
        real_model.prepare_base(&st, &rmap_cmp, &mut sc1);
        real_model.prepare_base(&st, &rmap_unc, &mut sc2);
        for a in crate::engine::legal_actions(&st) {
            let mut c = st.clone();
            let mut r = Rng::seed_from_u64(99);
            crate::engine::apply(&mut c, a, &mut r);
            assert_eq!(
                real_model.raw_single(&c, &rmap_cmp, &mut sc1).to_bits(),
                real_model.raw_single(&c, &rmap_unc, &mut sc2).to_bits(),
            );
            assert_eq!(
                real_model.value_from_base(&st, &c, &rmap_cmp, &mut sc1).to_bits(),
                real_model.value_from_base(&st, &c, &rmap_unc, &mut sc2).to_bits(),
            );
        }
    }
}
