//! Wave 47D: Exact / Near-Exact Expectimax Endgame Solver (`rem_turns <= 2..3`).
//!
//! On the final 1–3 turns of an exam, score multipliers (`絶好調×集中`, `好印象`, `やる気×元気`)
//! peak and the remaining draw pile is small or empty. This module solves those turns with:
//! - Exact deterministic DFS on `rem_turns == 1` (handling drinks, `ExtraPlay`, `RepeatNext`,
//!   `ExtraTurn`, `Rest`, choice points, and `BattleUtility`), with exact small-deck enumeration
//!   or CRN-paired draw worlds whenever an intra-turn action touches hidden deck order or RNG.
//! - Non-clairvoyant expectimax on `rem_turns == 2` and `rem_turns == 3`: exact subset
//!   enumeration when `deck.len() <= 5` (no reshuffle) and CRN-paired next-turn draw worlds
//!   otherwise, calling the exact solver on subsequent turns.
//! - Strict non-clairvoyance: the hidden portion of `s.deck` is canonicalized (sorted) at entry
//!   and after every draw so hidden deck order can never leak into decisions.
//! - Hard node-budget (`node_limit`) and depth (`max_depth`) fail-safes against pathological
//!   infinite-draw / `ExtraPlay` loops.

use std::collections::HashMap;
use std::hash::{Hash, Hasher};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use web_time::Instant;

use gk_rules::TriggerEvent;
use smallvec::SmallVec;

use crate::engine::{apply_with_pool, end_turn_with_pool, legal_actions, shuffle_pile};
use crate::pool::CardPool;
use crate::rng::{ExamRng, Rng};
use crate::search::{
    ActionStats, Objective, PlanWeights, SearchConfig, SearchResult, VariantStats, evaluate,
    lesson_outcome, quantile_sorted, terminal_utility, value, variants, weights_for,
    weights_for_with_base,
};
use crate::state::{Action, DRAW_PER_TURN, ForcedChoice, HAND_MAX, OptionKey, PctKind, State};

/// Configuration for the exact / near-exact endgame expectimax solver (`endgame_evaluate`).
// POLICY[BATTLE-20] Default endgame solver turn-horizon, world, top-k, and node-budget caps.
#[derive(Debug, Clone)]
pub struct EndgameConfig {
    /// Maximum `turns_left()` (inclusive) at which this solver is intended to run (default 2).
    pub max_rem_turns: usize,
    /// CRN-paired draw worlds across the `rem_turns == 2 -> 1` turn boundary (default 16).
    pub worlds_t2: usize,
    /// CRN-paired draw worlds across the `rem_turns == 3 -> 2` turn boundary (default 8).
    pub worlds_t3: usize,
    /// CRN-paired draw worlds across the nested `2 -> 1` boundary inside a `rem_turns == 3` solve (default 6).
    pub worlds_t2_nested: usize,
    /// CRN-paired draw worlds when an intra-turn action draws from a hidden deck or uses RNG (default 8).
    pub intra_draw_worlds: usize,
    /// Optional top-K action pruning at `rem_turns == 3` / nested `rem_turns == 2` (`0` = disabled, default `0`).
    pub top_k_t3: usize,
    /// Hard DFS node budget per root candidate to fail-safe cleanly on infinite-draw loops (default 50_000).
    pub node_limit: usize,
    /// Optional tighter DFS node budget per root candidate per `worlds_t3` round at `rem_turns >= 3`
    /// (`0` = use `node_limit`, default `0`).
    pub node_limit_t3: usize,
    /// Optional wall-time cap in milliseconds per `endgame_evaluate` decision
    /// (`0` = disabled for strictly bit-deterministic offline runs, default `0`).
    pub max_ms: u64,
    /// Maximum recursive action depth per solve (default 24).
    pub max_depth: usize,
    /// Ranking objective (`Mean`, `Target`, `Upside`, `Safe`, `Lesson`).
    pub objective: Objective,
    /// Optional target threshold to report `p_reach` even when `objective != Target`.
    pub target: Option<f64>,
    /// Expand card/drink choice points (`variants(s, a)`). Default `true`.
    pub expand: bool,
    /// Restrict root evaluation to a single action.
    pub only: Option<Action>,
    /// Worker threads for root candidate parallelism (default 1).
    pub workers: usize,
    /// Deterministic RNG seed.
    pub seed: u64,
    /// Optional `PlanWeights` used for `top_k_t3` screening and `node_limit` fallback.
    pub weights: Option<PlanWeights>,
    /// Whether to collect score traces (kept for `SearchResult` parity).
    pub collect_traces: bool,
}

impl Default for EndgameConfig {
    fn default() -> Self {
        Self {
            max_rem_turns: 2,
            worlds_t2: 16,
            worlds_t3: 8,
            worlds_t2_nested: 6,
            intra_draw_worlds: 8,
            top_k_t3: 0,
            node_limit: 50_000,
            node_limit_t3: 0,
            max_ms: 0,
            max_depth: 24,
            objective: Objective::Mean,
            target: None,
            expand: true,
            only: None,
            workers: 1,
            seed: 0,
            weights: None,
            collect_traces: false,
        }
    }
}

/// Returns `true` when `s` is within the endgame solver's active turn horizon.
#[inline]
pub fn can_use_endgame(s: &State, max_rem_turns: usize) -> bool {
    !s.done && s.turns_left() <= max_rem_turns
}

/// Wrapper around an [`ExamRng`] that tracks whether any non-trivial random decision or
/// discard-to-deck reshuffle occurred.
struct TrackingRng<R> {
    inner: R,
    used: bool,
    shuffled: bool,
}

impl<R: ExamRng> TrackingRng<R> {
    #[inline]
    fn new(inner: R) -> Self {
        Self {
            inner,
            used: false,
            shuffled: false,
        }
    }
}

impl<R: ExamRng> ExamRng for TrackingRng<R> {
    #[inline]
    fn next_u64(&mut self) -> u64 {
        self.used = true;
        self.inner.next_u64()
    }

    #[inline]
    fn next_f64(&mut self) -> f64 {
        self.used = true;
        self.inner.next_f64()
    }

    #[inline]
    fn gen_range(&mut self, upper: usize) -> usize {
        if upper > 1 {
            self.used = true;
        }
        self.inner.gen_range(upper)
    }

    #[inline]
    fn shuffle<T>(&mut self, slice: &mut [T]) {
        if slice.len() > 1 {
            self.used = true;
        }
        self.inner.shuffle(slice);
    }

    #[inline]
    fn shuffle_instances(&mut self, slice: &mut [usize]) {
        self.shuffled = true;
        if slice.len() > 1 {
            self.used = true;
        }
        self.inner.shuffle_instances(slice);
    }

    #[inline]
    fn support_roll(&mut self, turn: usize, inst: usize, key: u64) -> u32 {
        self.used = true;
        self.inner.support_roll(turn, inst, key)
    }
}

#[inline]
fn option_key_to_forced(k: &OptionKey) -> ForcedChoice {
    match k {
        OptionKey::None => ForcedChoice::None,
        OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
    }
}

/// Canonicalize the hidden portion of `s.deck` by sorting it in place.
///
/// Because `s.deck[..hidden]` is never inspected in its raw order before sorting,
/// any two states differing only in their hidden draw-pile permutation become
/// bit-for-bit identical — mathematically guaranteeing zero clairvoyance.
#[inline]
fn canonicalize_hidden_deck(s: &mut State) {
    let k = s.known.min(s.deck.len());
    let hidden = s.deck.len() - k;
    if hidden > 1 {
        s.deck[..hidden].sort_unstable();
    }
}

#[inline]
fn update_known_after_draw(s: &mut State, deck_before: usize, known_before: usize, reshuffled: bool) {
    if reshuffled {
        s.known = 0;
    } else if s.deck.len() < deck_before {
        let popped = deck_before - s.deck.len();
        s.known = known_before.saturating_sub(popped).min(s.deck.len());
    } else {
        s.known = known_before.min(s.deck.len());
    }
}

#[inline]
fn has_move_trigger(s: &State) -> bool {
    s.triggers
        .iter()
        .any(|t| t.trigger.event == TriggerEvent::Move)
}

#[inline]
fn owns_trigger(s: &State, inst: usize) -> bool {
    s.triggers.iter().any(|t| t.owner == Some(inst))
}

#[inline]
fn drink_slot_value(s: &State, slot: usize) -> Option<u64> {
    let u = s.utility()?;
    if let Some(v) = u
        .lesson_eval
        .as_ref()
        .and_then(|le| le.drink_exam_values.get(slot))
    {
        return Some(v.to_bits());
    }
    if let Some(v) = u.drink_values.as_ref().and_then(|dv| dv.get(slot)) {
        return Some(v.to_bits());
    }
    None
}

struct MixHasher {
    h1: u64,
    h2: u64,
}

impl MixHasher {
    #[inline]
    fn new() -> Self {
        Self {
            h1: 0x9e37_79b9_7f4a_7c15_u64,
            h2: 0xbf58_476d_1ce4_e5b9_u64,
        }
    }

    #[inline(always)]
    fn mix(&mut self, v: u64) {
        self.h1 = self
            .h1
            .wrapping_mul(0x517c_c1b7_2722_0a95)
            .wrapping_add(v ^ (self.h1 >> 32));
        self.h2 = (self.h2 ^ v)
            .wrapping_mul(0x94d0_49bb_1331_11eb)
            .rotate_left(27);
    }

    #[inline]
    fn mix_str(&mut self, s: &str) {
        self.mix(s.len() as u64);
        for chunk in s.as_bytes().chunks(8) {
            let mut buf = [0u8; 8];
            buf[..chunk.len()].copy_from_slice(chunk);
            self.mix(u64::from_le_bytes(buf));
        }
    }

    #[inline]
    fn mix_inst(&mut self, s: &State, inst: usize) {
        self.mix(inst as u64);
        self.mix(s.cards[inst].0 as u64);
        let m = s.mods[inst];
        self.mix(
            ((m.param as u64) << 48)
                ^ ((m.times as u64) << 32)
                ^ ((m.cost as u64) << 16)
                ^ (m.genki as u64),
        );
    }
}

impl Hasher for MixHasher {
    #[inline]
    fn finish(&self) -> u64 {
        self.h1 ^ self.h2
    }

    #[inline]
    fn write(&mut self, bytes: &[u8]) {
        self.mix(bytes.len() as u64);
        for chunk in bytes.chunks(8) {
            let mut buf = [0u8; 8];
            buf[..chunk.len()].copy_from_slice(chunk);
            self.mix(u64::from_le_bytes(buf));
        }
    }

    #[inline]
    fn write_u64(&mut self, i: u64) {
        self.mix(i);
    }
}

/// Fast 128-bit SplitMix/FxHash state fingerprint for within-turn / turn-boundary memoization.
fn state_fingerprint(s: &State) -> (u64, u64) {
    let mut h = MixHasher::new();

    h.mix(s.turn as u64);
    h.mix(s.max_turns as u64);
    h.mix(s.score as u64);
    h.mix(s.stamina as u64);
    h.mix(s.genki as u64);
    h.mix(s.impression as u64);
    h.mix(s.focus as u64);
    h.mix(s.motivation as u64);
    h.mix(s.good as u64);
    h.mix(s.perfect as u64);
    h.mix(s.fullpower as u64);
    h.mix(s.fullpower_total as u64);
    h.mix(s.enthusiasm as u64);
    h.mix(s.consumed_genki as u64);
    h.mix(s.consumed_impression as u64);
    h.mix(s.consumed_stamina as u64);
    h.mix(s.stance.map_or(0, |st| st as u64 + 1));
    h.mix(s.stance_level as u64);
    h.mix(s.stance_changes as u64);
    for &sc in &s.stance_counts {
        h.mix(sc as u64);
    }
    h.mix(s.cost_cut as u64);
    h.mix(s.debuff_immune as u64);
    h.mix(s.plays_left as u64);
    h.mix(s.cards_used as u64);
    h.mix(s.turn_uses as u64);
    h.mix(s.turn_active_uses as u64);
    h.mix(s.turn_mental_uses as u64);
    h.mix(((s.turn_over as u64) << 1) | (s.done as u64));
    h.mix(s.extra_draw as u64);
    h.mix(s.meta as u64);
    h.mix(s.fresh_res as u64);
    h.mix(s.fresh_tbuff as u64);
    h.mix(s.known as u64);
    h.mix(s.trouble as u64);
    h.mix(s.reshuffle_pos as u64);
    h.mix(((s.support_spent.0 as u64) << 32) ^ (s.support_spent.1 as u64));
    h.mix(s.last_type.map_or(0, |t| t as u64 + 1));
    if let Some((nc_val, nc_uses)) = s.next_cost {
        h.mix(1);
        h.mix(((nc_val as u64) << 32) ^ (nc_uses as u64));
    } else {
        h.mix(0);
    }
    h.mix_str(&s.next_cost_filter);
    for &tb in &s.tbuff {
        h.mix(tb as u64);
    }

    h.mix(s.no_tag_buffs.len() as u64);
    for (tag, turns) in &s.no_tag_buffs {
        h.mix_str(tag);
        h.mix(*turns as u64);
    }
    h.mix(s.fresh_no_tag.len() as u64);
    for tag in &s.fresh_no_tag {
        h.mix_str(tag);
    }
    h.mix(s.whim.len() as u64);
    for &(inst, cost) in &s.whim {
        h.mix(((inst as u64) << 32) ^ (cost as u32 as u64));
    }

    // Hand (order-independent, includes card id + mods)
    let mut hand_sorted: SmallVec<[usize; 8]> = s.hand.iter().copied().collect();
    hand_sorted.sort_unstable();
    h.mix(hand_sorted.len() as u64);
    for inst in hand_sorted {
        h.mix_inst(s, inst);
    }

    // Deck (hidden prefix is already sorted; known tail preserves order; includes card id + mods)
    h.mix(s.deck.len() as u64);
    for &inst in &s.deck {
        h.mix_inst(s, inst);
    }

    // Discard (order-independent, includes card id + mods)
    let mut disc_sorted: SmallVec<[usize; 32]> = s.discard.iter().copied().collect();
    disc_sorted.sort_unstable();
    h.mix(disc_sorted.len() as u64);
    for inst in disc_sorted {
        h.mix_inst(s, inst);
    }

    // Removed (order-independent, includes card id + mods)
    let mut rem_sorted: SmallVec<[usize; 32]> = s.removed.iter().copied().collect();
    rem_sorted.sort_unstable();
    h.mix(rem_sorted.len() as u64);
    for inst in rem_sorted {
        h.mix_inst(s, inst);
    }

    // Held (FIFO order-preserving, includes card id + mods)
    h.mix(s.held.len() as u64);
    for &inst in &s.held {
        h.mix_inst(s, inst);
    }

    // Drinks (slot-preserving)
    h.mix(s.drinks.len() as u64);
    for (slot, d) in s.drinks.iter().enumerate() {
        h.mix(((slot as u64) << 1) | u64::from(d.is_some()));
        if let Some(dr) = d {
            h.mix_str(&dr.name);
        }
    }

    // Active pct buffs (including PctKind discriminant & variant payload!)
    h.mix(s.pct.len() as u64);
    for p in &s.pct {
        p.kind.hash(&mut h);
        h.mix(p.value.to_bits());
        h.mix(p.turns.map_or(u64::MAX, |t| t as u64));
        h.mix(u64::from(p.fresh));
    }

    // Active RepeatNext entries (including turns and filter!)
    h.mix(s.repeat.len() as u64);
    for r in &s.repeat {
        h.mix(
            ((r.n as u64) << 32)
                ^ ((r.uses as u64) << 8)
                ^ (u64::from(r.active_only) << 1)
                ^ u64::from(r.fresh),
        );
        h.mix(r.turns.map_or(u64::MAX, |t| t as u64));
        h.mix_str(&r.filter);
    }

    // Delayed entries (full identity, timing, and effect batch pointer/length)
    h.mix(s.delayed.len() as u64);
    for d in &s.delayed {
        h.mix(d.at_turn as u64);
        h.mix(u64::from(d.at_end));
        h.mix(d.effects.len() as u64);
        h.mix(Arc::as_ptr(&d.effects) as *const () as usize as u64);
    }

    // Triggers (trigger Arc identity + full mutable/metadata fields, not monotonic id alone)
    h.mix(s.triggers.len() as u64);
    for tr in s.triggers.iter() {
        h.mix(Arc::as_ptr(&tr.trigger) as usize as u64);
        h.mix(tr.left.map_or(u64::MAX, |l| l as u64));
        h.mix(tr.expiry.map_or(u64::MAX, |e| e as u64));
        h.mix(tr.count as u64);
        h.mix(tr.owner.map_or(u64::MAX, |o| o as u64));
        h.mix(tr.per_turn.map_or(u64::MAX, |p| p as u64));
        h.mix(tr.fired_this_turn as u64);
        h.mix(u64::from(tr.replay_self));
    }

    (h.h1, h.h2)
}

/// Generate all `k`-element index combinations from `0..n` (used for exact small-deck draws, `n <= 5`).
fn combinations(n: usize, k: usize) -> Vec<SmallVec<[usize; 5]>> {
    let mut out = Vec::new();
    if k == 0 {
        out.push(SmallVec::new());
        return out;
    }
    if k > n {
        return out;
    }
    fn rec(start: usize, n: usize, k: usize, cur: &mut SmallVec<[usize; 5]>, out: &mut Vec<SmallVec<[usize; 5]>>) {
        if cur.len() == k {
            out.push(cur.clone());
            return;
        }
        let need = k - cur.len();
        for i in start..=(n - need) {
            cur.push(i);
            rec(i + 1, n, k, cur, out);
            cur.pop();
        }
    }
    let mut cur = SmallVec::new();
    rec(0, n, k, &mut cur, &mut out);
    out
}

#[derive(Clone, Copy)]
struct EvalVal {
    /// Raw exam/lesson utility (`terminal_utility(s)` or `s.score as f64` for lessons).
    raw: f64,
    /// Optimization objective scalar (`raw` for Mean, `lesson_outcome` for Lesson, hit+tiebreak for Target).
    obj: f64,
    /// Probability of hitting `report_target` (0.0..=1.0).
    hit_rate: f64,
}

impl EvalVal {
    const NEG_INF: Self = Self {
        raw: f64::NEG_INFINITY,
        obj: f64::NEG_INFINITY,
        hit_rate: 0.0,
    };

    #[inline]
    fn better_than(self, other: Self) -> bool {
        self.obj > other.obj || (self.obj == other.obj && self.raw > other.raw)
    }
}

struct SeedBank {
    /// `turn_seeds[rem_bucket][world_idx]`: shared CRN world seeds for turn-boundary draws.
    turn_seeds: Vec<Vec<u64>>,
    /// `intra_seeds[draw_depth][world_idx]`: shared CRN world seeds for intra-turn draws/RNG.
    intra_seeds: Vec<Vec<u64>>,
    probe_seed: u64,
}

impl SeedBank {
    fn new(seed: u64, max_turn_worlds: usize, max_intra_worlds: usize) -> Self {
        let mut rng = Rng::seed_from_u64(seed ^ 0x454e_4447_414d_4531);
        let probe_seed = rng.next_u64();
        let turn_buckets = 6; // covers rem_turns 0..=5 (including ExtraTurn extensions)
        let mut turn_seeds = Vec::with_capacity(turn_buckets);
        for _ in 0..turn_buckets {
            let mut row = Vec::with_capacity(max_turn_worlds);
            for _ in 0..max_turn_worlds {
                row.push(rng.next_u64());
            }
            turn_seeds.push(row);
        }
        let intra_buckets = 8;
        let mut intra_seeds = Vec::with_capacity(intra_buckets);
        for _ in 0..intra_buckets {
            let mut row = Vec::with_capacity(max_intra_worlds);
            for _ in 0..max_intra_worlds {
                row.push(rng.next_u64());
            }
            intra_seeds.push(row);
        }
        Self {
            turn_seeds,
            intra_seeds,
            probe_seed,
        }
    }

    #[inline]
    fn turn_world_seed(&self, next_rem: usize, wi: usize) -> u64 {
        let b = next_rem.min(self.turn_seeds.len() - 1);
        self.turn_seeds[b][wi % self.turn_seeds[b].len()]
    }

    #[inline]
    fn intra_world_seed(&self, draw_depth: usize, wi: usize) -> u64 {
        let b = draw_depth.min(self.intra_seeds.len() - 1);
        self.intra_seeds[b][wi % self.intra_seeds[b].len()]
    }
}

struct SolverCtx<'a> {
    pool: &'a CardPool,
    cfg: &'a EndgameConfig,
    weights: PlanWeights,
    seeds: &'a SeedBank,
    solver_target: Option<f64>,
    report_target: Option<f64>,
    lesson_mode: bool,
    effective_node_limit: usize,
    t3_world_slice: Option<usize>,
    used_t3_world: bool,
    deadline: Option<Instant>,
    cancel: Option<&'a AtomicBool>,
    nodes: usize,
    hit_limit: bool,
    timed_out: bool,
    memo: HashMap<(u64, u64, bool), EvalVal>,
}

impl<'a> SolverCtx<'a> {
    #[inline]
    fn check_deadline(&mut self) -> bool {
        if self.timed_out {
            return true;
        }
        if let Some(cancel) = self.cancel {
            if cancel.load(Ordering::Relaxed) {
                self.timed_out = true;
                self.hit_limit = true;
                return true;
            }
        }
        if let Some(dl) = self.deadline {
            if Instant::now() >= dl {
                self.timed_out = true;
                self.hit_limit = true;
                if let Some(cancel) = self.cancel {
                    cancel.store(true, Ordering::Relaxed);
                }
                return true;
            }
        }
        false
    }

    #[inline]
    fn terminal_val(&self, s: &State) -> EvalVal {
        let raw = if s.is_lesson {
            s.score as f64
        } else {
            terminal_utility(s)
        };
        let obj = match self.solver_target {
            Some(t) => {
                let hit = if raw >= t { 1.0 } else { 0.0 };
                hit + 1e-4 * raw / t.max(1.0)
            }
            None if self.lesson_mode => lesson_outcome(s),
            None => raw,
        };
        let hit_rate = match self.report_target {
            Some(t) if raw >= t => 1.0,
            _ => 0.0,
        };
        EvalVal { raw, obj, hit_rate }
    }

    #[inline]
    fn fallback_val(&self, s: &State) -> EvalVal {
        if s.done {
            return self.terminal_val(s);
        }
        let v = value(s, &self.weights);
        let obj = match self.solver_target {
            Some(t) => {
                let hit = if v >= t { 1.0 } else { 0.0 };
                hit + 1e-4 * v / t.max(1.0)
            }
            None if self.lesson_mode => v,
            None => v,
        };
        let hit_rate = match self.report_target {
            Some(t) if v >= t => 1.0,
            _ => 0.0,
        };
        EvalVal {
            raw: v,
            obj,
            hit_rate,
        }
    }

    /// Solve a state `s` (whose hidden deck is already canonicalized) to terminal or horizon.
    fn solve_state(
        &mut self,
        s: &State,
        depth: usize,
        draw_depth: usize,
        nested_t3: bool,
    ) -> EvalVal {
        if s.done {
            return self.terminal_val(s);
        }
        if self.timed_out
            || self.nodes >= self.effective_node_limit
            || depth >= self.cfg.max_depth
        {
            self.hit_limit = true;
            return self.fallback_val(s);
        }
        if self.deadline.is_some() && (self.nodes & 0x3FF) == 0 && self.check_deadline() {
            return self.fallback_val(s);
        }
        self.nodes += 1;

        if s.turn_over {
            return self.solve_turn_boundary(s, depth, draw_depth, nested_t3, None);
        }

        let (h1, h2) = state_fingerprint(s);
        let memo_key = (h1, h2, nested_t3);
        if let Some(&cached) = self.memo.get(&memo_key) {
            return cached;
        }

        let acts = legal_actions(s);
        if acts.is_empty() {
            return self.terminal_val(s);
        }

        let prev_hit = self.hit_limit;
        let rem = s.turns_left();

        // Build deduplicated candidate list for interior nodes.
        let mut cands: SmallVec<[(Action, SmallVec<[ForcedChoice; 2]>); 12]> = SmallVec::new();
        let mut seen_cards: SmallVec<[(crate::pool::CardId, crate::state::CardMods); 6]> =
            SmallVec::new();
        let mut seen_drinks: SmallVec<[(&str, Option<u64>); 4]> = SmallVec::new();

        for &a in &acts {
            match a {
                Action::Play(inst) => {
                    if !owns_trigger(s, inst) {
                        let key = (s.cards[inst], s.mods[inst]);
                        if seen_cards.contains(&key) {
                            continue;
                        }
                        seen_cards.push(key);
                    }
                }
                Action::Drink(slot) => {
                    if let Some(Some(d)) = s.drinks.get(slot) {
                        let dkey = (d.name.as_str(), drink_slot_value(s, slot));
                        if seen_drinks.contains(&dkey) {
                            continue;
                        }
                        seen_drinks.push(dkey);
                    }
                }
                Action::Rest => {}
            }

            if self.cfg.expand {
                let vs = variants(s, a);
                for fk in vs {
                    let fc: SmallVec<[ForcedChoice; 2]> =
                        fk.iter().map(option_key_to_forced).collect();
                    cands.push((a, fc));
                }
            } else {
                cands.push((a, SmallVec::new()));
            }
        }

        // Optional top-K screening when solving rem_turns == 3 or nested rem_turns == 2.
        let apply_top_k = self.cfg.top_k_t3 > 0
            && (rem >= 3 || (nested_t3 && rem == 2))
            && cands.len() > self.cfg.top_k_t3;
        if apply_top_k {
            let mut scored: SmallVec<[(usize, f64); 16]> = SmallVec::with_capacity(cands.len());
            let mut tmp = s.clone();
            for (idx, (a, fc)) in cands.iter().enumerate() {
                tmp.clone_from_state(s);
                if !fc.is_empty() {
                    tmp.forced.clear();
                    tmp.forced.extend(fc.iter().cloned());
                }
                let mut r = Rng::seed_from_u64(self.seeds.probe_seed);
                apply_with_pool(&mut tmp, self.pool, *a, &mut r);
                if !tmp.forced.is_empty() {
                    tmp.forced.clear();
                }
                let sc = if tmp.done {
                    self.terminal_val(&tmp).obj
                } else {
                    value(&tmp, &self.weights)
                };
                scored.push((idx, sc));
            }
            scored.sort_unstable_by(|a, b| b.1.total_cmp(&a.1));
            let keep = self.cfg.top_k_t3.min(scored.len());
            let mut pruned = SmallVec::with_capacity(keep);
            for &(idx, _) in scored.iter().take(keep) {
                pruned.push(cands[idx].clone());
            }
            cands = pruned;
        }

        let mut best = EvalVal::NEG_INF;
        for (a, fc) in cands {
            if self.timed_out {
                break;
            }
            let v = self.eval_action_from(s, a, &fc, depth, draw_depth, nested_t3, None);
            if v.better_than(best) {
                best = v;
            }
        }
        if self.timed_out {
            return self.fallback_val(s);
        }

        if !self.hit_limit || prev_hit {
            // Only cache if this subtree did not freshly truncate due to node_limit.
            if !self.hit_limit {
                self.memo.insert(memo_key, best);
            }
        }
        best
    }

    /// Evaluate taking `(action, forced)` from canonicalized state `s`.
    /// If `out_samples` is `Some`, populates per-world raw utility samples when a root chance
    /// boundary is hit directly.
    #[allow(clippy::too_many_arguments)]
    fn eval_action_from(
        &mut self,
        s: &State,
        action: Action,
        forced: &[ForcedChoice],
        depth: usize,
        draw_depth: usize,
        nested_t3: bool,
        mut out_samples: Option<&mut Vec<f64>>,
    ) -> EvalVal {
        let deck_before = s.deck.len();
        let known_before = s.known.min(deck_before);
        let hidden_before = deck_before - known_before;

        // Probe step to determine whether this action is purely deterministic or crosses a chance boundary.
        let mut probe = s.clone();
        if !forced.is_empty() {
            probe.forced.clear();
            probe.forced.extend(forced.iter().cloned());
        }
        let mut trng = TrackingRng::new(Rng::seed_from_u64(self.seeds.probe_seed));
        apply_with_pool(&mut probe, self.pool, action, &mut trng);
        if !probe.forced.is_empty() {
            probe.forced.clear();
        }

        // If we are on the final turn and turn_over is already true (no ExtraTurn), close turn now.
        let closed_final_turn = probe.turn_over && !probe.done && probe.turn >= probe.max_turns;
        if closed_final_turn {
            end_turn_with_pool(&mut probe, self.pool, &mut trng);
        }

        let touched_hidden = hidden_before > 1
            && (probe.deck.len() < hidden_before
                || probe.deck[..hidden_before] != s.deck[..hidden_before]);
        let is_stochastic = trng.used || touched_hidden;

        if !is_stochastic {
            // 100% deterministic transition!
            update_known_after_draw(&mut probe, deck_before, known_before, trng.shuffled);
            canonicalize_hidden_deck(&mut probe);
            if probe.done {
                let v = self.terminal_val(&probe);
                if let Some(samples) = out_samples {
                    samples.push(v.raw);
                }
                return v;
            }
            if probe.turn_over {
                return self.solve_turn_boundary(
                    &probe,
                    depth + 1,
                    draw_depth,
                    nested_t3,
                    out_samples,
                );
            }
            let v = self.solve_state(&probe, depth + 1, draw_depth, nested_t3);
            if let Some(samples) = out_samples {
                samples.push(v.raw);
            }
            return v;
        }

        // Stochastic intra-turn transition (draws from hidden deck or uses RNG).
        // Case A: Exact small-deck enumeration when 1 card is drawn from <= 4 hidden cards with no RNG/reshuffle.
        let drawn = deck_before.saturating_sub(probe.deck.len());
        if !trng.used
            && !trng.shuffled
            && touched_hidden
            && drawn == 1
            && hidden_before <= 4
            && known_before == 0
            && deck_before >= 1
            && probe.deck.len() + 1 == deck_before
        {
            let mut sum_raw = 0.0_f64;
            let mut sum_obj = 0.0_f64;
            let mut sum_hr = 0.0_f64;
            let mut sw = s.clone();
            let mut used_unexpected = false;
            let mut local_samples: SmallVec<[f64; 4]> = SmallVec::new();
            for pick_idx in 0..hidden_before {
                if self.timed_out || (self.deadline.is_some() && self.check_deadline()) {
                    return self.fallback_val(s);
                }
                sw.clone_from_state(s);
                let top = sw.deck.len() - 1;
                sw.deck.swap(pick_idx, top);
                if !forced.is_empty() {
                    sw.forced.clear();
                    sw.forced.extend(forced.iter().cloned());
                }
                let mut r = TrackingRng::new(Rng::seed_from_u64(self.seeds.probe_seed));
                apply_with_pool(&mut sw, self.pool, action, &mut r);
                if !sw.forced.is_empty() {
                    sw.forced.clear();
                }
                if sw.turn_over && !sw.done && sw.turn >= sw.max_turns {
                    end_turn_with_pool(&mut sw, self.pool, &mut r);
                }
                if r.used || r.shuffled || sw.deck.len() + 1 != deck_before {
                    used_unexpected = true;
                    break;
                }
                sw.known = 0;
                canonicalize_hidden_deck(&mut sw);
                let v = if sw.done {
                    self.terminal_val(&sw)
                } else if sw.turn_over {
                    self.solve_turn_boundary(&sw, depth + 1, draw_depth + 1, nested_t3, None)
                } else {
                    self.solve_state(&sw, depth + 1, draw_depth + 1, nested_t3)
                };
                local_samples.push(v.raw);
                sum_raw += v.raw;
                sum_obj += v.obj;
                sum_hr += v.hit_rate;
            }
            if !used_unexpected {
                if let Some(samples) = out_samples {
                    samples.extend_from_slice(&local_samples);
                }
                let n = hidden_before as f64;
                return EvalVal {
                    raw: sum_raw / n,
                    obj: sum_obj / n,
                    hit_rate: sum_hr / n,
                };
            }
        }

        // Case B: CRN-paired intra-turn draw worlds (decaying fanout on nested intra-turn draws).
        let n_worlds = if draw_depth == 0 {
            self.cfg.intra_draw_worlds.max(1)
        } else if draw_depth == 1 {
            (self.cfg.intra_draw_worlds / 2).max(2)
        } else {
            1
        };

        let mut sum_raw = 0.0_f64;
        let mut sum_obj = 0.0_f64;
        let mut sum_hr = 0.0_f64;
        let mut sw = s.clone();
        for wi in 0..n_worlds {
            if self.timed_out || (self.deadline.is_some() && self.check_deadline()) {
                return self.fallback_val(s);
            }
            let wseed = self.seeds.intra_world_seed(draw_depth, wi);
            let mut raw_r = Rng::seed_from_u64(wseed);
            sw.clone_from_state(s);
            shuffle_pile(&mut sw, &mut raw_r);
            if !forced.is_empty() {
                sw.forced.clear();
                sw.forced.extend(forced.iter().cloned());
            }
            let mut tr = TrackingRng::new(raw_r);
            apply_with_pool(&mut sw, self.pool, action, &mut tr);
            if !sw.forced.is_empty() {
                sw.forced.clear();
            }
            if sw.turn_over && !sw.done && sw.turn >= sw.max_turns {
                end_turn_with_pool(&mut sw, self.pool, &mut tr);
            }
            let reshuffled =
                tr.shuffled || sw.deck.len() > deck_before || sw.discard.len() < s.discard.len();
            update_known_after_draw(&mut sw, deck_before, known_before, reshuffled);
            canonicalize_hidden_deck(&mut sw);
            let v = if sw.done {
                self.terminal_val(&sw)
            } else if sw.turn_over {
                self.solve_turn_boundary(&sw, depth + 1, draw_depth + 1, nested_t3, None)
            } else {
                self.solve_state(&sw, depth + 1, draw_depth + 1, nested_t3)
            };
            if let Some(ref mut samples) = out_samples {
                samples.push(v.raw);
            }
            sum_raw += v.raw;
            sum_obj += v.obj;
            sum_hr += v.hit_rate;
        }
        let n = n_worlds as f64;
        EvalVal {
            raw: sum_raw / n,
            obj: sum_obj / n,
            hit_rate: sum_hr / n,
        }
    }

    /// Solve across a turn boundary (`s.turn_over && !s.done`), transitioning from turn `t` to `t+1`.
    fn solve_turn_boundary(
        &mut self,
        s: &State,
        depth: usize,
        draw_depth: usize,
        nested_t3: bool,
        mut out_samples: Option<&mut Vec<f64>>,
    ) -> EvalVal {
        if s.done {
            let v = self.terminal_val(s);
            if let Some(samples) = out_samples {
                samples.push(v.raw);
            }
            return v;
        }

        // Fast-path: final turn closing (`s.turn >= s.max_turns`, no ExtraTurn pending).
        if s.turn >= s.max_turns {
            let mut probe = s.clone();
            let mut trng = TrackingRng::new(Rng::seed_from_u64(self.seeds.probe_seed));
            end_turn_with_pool(&mut probe, self.pool, &mut trng);
            if !trng.used || probe.done {
                let v = if probe.done {
                    self.terminal_val(&probe)
                } else {
                    canonicalize_hidden_deck(&mut probe);
                    self.solve_state(&probe, depth + 1, draw_depth, nested_t3)
                };
                if let Some(samples) = out_samples {
                    samples.push(v.raw);
                }
                return v;
            }
        }

        let next_rem = s.max_turns.saturating_sub(s.turn); // turns_left() on the upcoming turn
        let next_nested_t3 = nested_t3 || next_rem >= 2;

        // Check for exact deterministic or small-deck exact subset enumeration.
        // Account for `PctKind::HandDown` identically to `start_turn_with_pool` (`engine.rs:2852-2853`).
        let hand_down = s.pct_sum(&PctKind::HandDown) as i32;
        let draw_n = ((DRAW_PER_TURN as i32 - hand_down).max(0) + s.extra_draw).max(0) as usize;
        let deck_before = s.deck.len();
        let known_before = s.known.min(deck_before);
        let hidden_before = deck_before - known_before;
        let can_exact_no_reshuffle = s.support_upgrades.is_none()
            && s.reshuffle_u.is_none()
            && !has_move_trigger(s)
            && draw_n <= HAND_MAX;

        // Case 1: 100% deterministic next-turn draw (all remaining cards drawn with no reshuffle,
        // or <= 1 hidden card with no reshuffle needed).
        let all_drawn_no_reshuffle = can_exact_no_reshuffle
            && ((deck_before <= draw_n && s.discard.is_empty() && s.hand.is_empty())
                || (hidden_before <= 1 && deck_before >= draw_n));
        if all_drawn_no_reshuffle {
            let mut probe = s.clone();
            let mut trng = TrackingRng::new(Rng::seed_from_u64(self.seeds.probe_seed));
            end_turn_with_pool(&mut probe, self.pool, &mut trng);
            if !trng.used {
                let reshuffled =
                    trng.shuffled || deck_before < draw_n || probe.deck.len() > deck_before;
                update_known_after_draw(&mut probe, deck_before, known_before, reshuffled);
                canonicalize_hidden_deck(&mut probe);
                let v = self.solve_state(&probe, depth + 1, draw_depth, next_nested_t3);
                if let Some(samples) = out_samples {
                    samples.push(v.raw);
                }
                return v;
            }
        }

        // Case 2: Exact small-deck subset enumeration when `deck_before <= 5` and `deck_before > draw_n`
        // (at most C(5,3) = 10 possible hands, zero MC noise!).
        if can_exact_no_reshuffle
            && known_before == 0
            && deck_before > draw_n
            && deck_before <= 5
            && draw_n > 0
        {
            let combs = combinations(deck_before, draw_n);
            let mut sum_raw = 0.0_f64;
            let mut sum_obj = 0.0_f64;
            let mut sum_hr = 0.0_f64;
            let mut used_unexpected_rng = false;
            let mut sw = s.clone();
            let mut local_samples: SmallVec<[f64; 12]> = SmallVec::new();

            for comb in &combs {
                if self.timed_out || (self.deadline.is_some() && self.check_deadline()) {
                    return self.fallback_val(s);
                }
                sw.clone_from_state(s);
                // Place non-selected cards at the bottom (sorted) and selected cards at the top.
                let mut reordered = SmallVec::<[usize; 32]>::with_capacity(deck_before);
                for (i, &inst) in s.deck.iter().enumerate() {
                    if !comb.contains(&i) {
                        reordered.push(inst);
                    }
                }
                for &i in comb {
                    reordered.push(s.deck[i]);
                }
                sw.deck = reordered;

                let mut trng = TrackingRng::new(Rng::seed_from_u64(self.seeds.probe_seed));
                end_turn_with_pool(&mut sw, self.pool, &mut trng);
                if trng.used || trng.shuffled || sw.deck.len() + draw_n != deck_before {
                    used_unexpected_rng = true;
                    break;
                }
                sw.known = 0;
                canonicalize_hidden_deck(&mut sw);
                let v = self.solve_state(&sw, depth + 1, draw_depth, next_nested_t3);
                local_samples.push(v.raw);
                sum_raw += v.raw;
                sum_obj += v.obj;
                sum_hr += v.hit_rate;
            }

            if !used_unexpected_rng {
                if let Some(samples) = out_samples {
                    samples.extend_from_slice(&local_samples);
                }
                let n = combs.len() as f64;
                return EvalVal {
                    raw: sum_raw / n,
                    obj: sum_obj / n,
                    hit_rate: sum_hr / n,
                };
            }
        }

        // Case 3: CRN-paired next-turn draw worlds (decay fanout on deep ExtraTurn chains).
        // When solving `rem_turns >= 3` in iterative-world mode (`t3_world_slice = Some(wi)`),
        // evaluate only the single CRN world `wi` at the `3 -> 2` boundary; the outer root loop
        // averages across completed worlds `0..K` so `max_ms` truncation stays strictly paired.
        if next_rem >= 2 {
            if let Some(wi) = self.t3_world_slice {
                self.used_t3_world = true;
                if self.timed_out || (self.deadline.is_some() && self.check_deadline()) {
                    return self.fallback_val(s);
                }
                let wseed = self.seeds.turn_world_seed(next_rem, wi);
                let mut raw_r = Rng::seed_from_u64(wseed);
                let mut sw = s.clone();
                shuffle_pile(&mut sw, &mut raw_r);
                let mut tr = TrackingRng::new(raw_r);
                end_turn_with_pool(&mut sw, self.pool, &mut tr);
                let reshuffled = tr.shuffled
                    || deck_before < draw_n
                    || sw.deck.len() > deck_before
                    || sw.discard.len() < s.discard.len();
                update_known_after_draw(&mut sw, deck_before, known_before, reshuffled);
                canonicalize_hidden_deck(&mut sw);
                let v = self.solve_state(&sw, depth + 1, draw_depth, next_nested_t3);
                if let Some(samples) = out_samples {
                    samples.push(v.raw);
                }
                return v;
            }
        }

        let n_worlds = if depth >= 6 {
            1
        } else if next_rem >= 2 {
            self.cfg.worlds_t3.max(1)
        } else if nested_t3 {
            self.cfg.worlds_t2_nested.max(1)
        } else {
            self.cfg.worlds_t2.max(1)
        };

        let mut sum_raw = 0.0_f64;
        let mut sum_obj = 0.0_f64;
        let mut sum_hr = 0.0_f64;
        let mut sw = s.clone();
        for wi in 0..n_worlds {
            if self.timed_out || (self.deadline.is_some() && self.check_deadline()) {
                return self.fallback_val(s);
            }
            let wseed = self.seeds.turn_world_seed(next_rem, wi);
            let mut raw_r = Rng::seed_from_u64(wseed);
            sw.clone_from_state(s);
            shuffle_pile(&mut sw, &mut raw_r);
            let mut tr = TrackingRng::new(raw_r);
            end_turn_with_pool(&mut sw, self.pool, &mut tr);
            let reshuffled = tr.shuffled
                || deck_before < draw_n
                || sw.deck.len() > deck_before
                || sw.discard.len() < s.discard.len();
            update_known_after_draw(&mut sw, deck_before, known_before, reshuffled);
            canonicalize_hidden_deck(&mut sw);
            let v = self.solve_state(&sw, depth + 1, draw_depth, next_nested_t3);
            if let Some(ref mut samples) = out_samples {
                samples.push(v.raw);
            }
            sum_raw += v.raw;
            sum_obj += v.obj;
            sum_hr += v.hit_rate;
        }
        let n = n_worlds as f64;
        EvalVal {
            raw: sum_raw / n,
            obj: sum_obj / n,
            hit_rate: sum_hr / n,
        }
    }
}

#[inline]
fn variant_objective_value(mean: f64, samples: &[f64], objective: Objective) -> f64 {
    match objective.quantile() {
        Some(q) => {
            if samples.is_empty() {
                return f64::NEG_INFINITY;
            }
            let mut sorted = samples.to_vec();
            sorted.sort_unstable_by(|a, b| a.total_cmp(b));
            quantile_sorted(&sorted, q)
        }
        None => mean,
    }
}

struct RootCand {
    action: Action,
    forced_keys: Vec<OptionKey>,
    forced_choices: Vec<ForcedChoice>,
    /// Optional index of an earlier identical root candidate whose result can be reused.
    dup_of: Option<usize>,
}

/// Evaluate all legal root actions from `s` using the exact / near-exact expectimax endgame solver.
///
/// Returns the exact same [`SearchResult`] shape as [`crate::evaluate`] and [`crate::nested2_evaluate`].
/// Build the [`SearchConfig`] used when [`endgame_evaluate`] falls back to CRN racing on timeout.
/// Preserves raw `cfg.weights` so `evaluate` applies `weights_for_with_base` exactly once.
fn fallback_race_config(cfg: &EndgameConfig) -> SearchConfig {
    SearchConfig {
        budget_s: 0.0,
        max_rollouts: Some(256),
        objective: cfg.objective,
        target: cfg.target,
        expand: cfg.expand,
        only: cfg.only,
        workers: crate::clamp_workers(cfg.workers),
        seed: cfg.seed,
        weights: cfg.weights,
        collect_traces: cfg.collect_traces,
        ..Default::default()
    }
}

/// Strictly non-clairvoyant: hidden deck order in `s` is canonicalized before any inspection.
pub fn endgame_evaluate(s: &State, cfg: &EndgameConfig) -> SearchResult {
    let mut root = s.clone();
    canonicalize_hidden_deck(&mut root);

    let acts = legal_actions(&root);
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
        let mean = if root.is_lesson {
            root.score as f64
        } else {
            terminal_utility(&root)
        };
        let obj_val = match cfg.objective {
            Objective::Mean => mean,
            Objective::Lesson => lesson_outcome(&root),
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
                p_reach: report_target.map(|_| 0.0),
                objective_value: obj_val,
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            }],
            variants: Vec::new(),
        };
    }

    // Build root candidates and tag exact duplicates (identical hand cards / identical drinks).
    let mut cands: Vec<RootCand> = Vec::new();
    let mut card_first: HashMap<(crate::pool::CardId, crate::state::CardMods, Vec<OptionKey>), usize> =
        HashMap::new();
    let mut drink_first: HashMap<(String, Option<u64>, Vec<OptionKey>), usize> = HashMap::new();

    for &a in &acts {
        if let Some(only) = cfg.only {
            if a != only {
                continue;
            }
        }
        let vs = if cfg.expand {
            variants(&root, a)
        } else {
            vec![Vec::new()]
        };
        for fk in vs {
            let dup_of = match a {
                Action::Play(inst) if !owns_trigger(&root, inst) => {
                    let key = (root.cards[inst], root.mods[inst], fk.clone());
                    if let Some(&prev) = card_first.get(&key) {
                        Some(prev)
                    } else {
                        card_first.insert(key, cands.len());
                        None
                    }
                }
                Action::Drink(slot) => {
                    if let Some(Some(d)) = root.drinks.get(slot) {
                        let key = (d.name.clone(), drink_slot_value(&root, slot), fk.clone());
                        if let Some(&prev) = drink_first.get(&key) {
                            Some(prev)
                        } else {
                            drink_first.insert(key, cands.len());
                            None
                        }
                    } else {
                        None
                    }
                }
                _ => None,
            };
            let fc: Vec<ForcedChoice> = fk.iter().map(option_key_to_forced).collect();
            cands.push(RootCand {
                action: a,
                forced_keys: fk,
                forced_choices: fc,
                dup_of,
            });
        }
    }

    if cands.is_empty() || (cands.len() == 1 && cfg.only.is_none()) {
        let a = cands.first().map(|c| c.action).unwrap_or(acts[0]);
        let mean = if root.is_lesson {
            root.score as f64
        } else {
            terminal_utility(&root)
        };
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
                    objective_value: match cfg.objective {
                        Objective::Mean => mean,
                        Objective::Lesson => lesson_outcome(&root),
                        Objective::Target(_) => 0.0,
                        Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                    },
                    best_choices: Vec::new(),
                    samples: Vec::new(),
                    traces: Vec::new(),
                })
                .collect(),
            variants: Vec::new(),
        };
    }

    let solver_target = match cfg.objective {
        Objective::Target(t) => Some(t),
        _ => None,
    };
    let lesson_mode =
        cfg.objective == Objective::Lesson || (root.is_lesson && solver_target.is_none());
    let weights = cfg
        .weights
        .map(|b| weights_for_with_base(&root, b))
        .unwrap_or_else(|| weights_for(&root));
    let max_turn_worlds = cfg
        .worlds_t2
        .max(cfg.worlds_t3)
        .max(cfg.worlds_t2_nested)
        .max(1);
    let max_intra_worlds = cfg.intra_draw_worlds.max(1);
    let seeds = SeedBank::new(cfg.seed, max_turn_worlds, max_intra_worlds);
    let pool = Arc::clone(&root.pool);
    let root_nested_t3 = root.turns_left() >= 3;
    let effective_node_limit = if root_nested_t3 && cfg.node_limit_t3 > 0 {
        cfg.node_limit_t3.min(cfg.node_limit).max(1)
    } else {
        cfg.node_limit.max(1)
    };
    let deadline = if cfg.max_ms > 0 {
        Some(Instant::now() + Duration::from_millis(cfg.max_ms))
    } else {
        None
    };

    // Evaluate unique root candidates (parallelized across root candidates when cfg.workers > 1).
    let unique_indices: Vec<usize> = cands
        .iter()
        .enumerate()
        .filter_map(|(i, c)| c.dup_of.is_none().then_some(i))
        .collect();

    let fallback_race = || -> SearchResult { evaluate(&root, &fallback_race_config(cfg), None) };

    let mut per_cand: Vec<Option<(EvalVal, Vec<f64>, usize)>> = vec![None; cands.len()];
    let mut total_nodes = 0usize;

    if root_nested_t3 {
        // Iterative-world CRN evaluation across `0..worlds_t3`:
        // Every round `wi` evaluates all unique root candidates on the same `t3` CRN world `wi`.
        // If `max_ms` expires mid-round, the incomplete round is discarded so all candidates
        // remain strictly CRN-paired over the exact same `completed_rounds` worlds.
        let n_rounds = cfg.worlds_t3.max(1);
        let n_unique = unique_indices.len();
        let mut sum_raw = vec![0.0_f64; n_unique];
        let mut sum_obj = vec![0.0_f64; n_unique];
        let mut sum_hr = vec![0.0_f64; n_unique];
        let mut acc_samples: Vec<Vec<f64>> = vec![Vec::new(); n_unique];
        let mut acc_nodes = vec![0usize; n_unique];
        let mut world_indep: Vec<Option<(EvalVal, Vec<f64>)>> = vec![None; n_unique];
        let mut completed_rounds = 0usize;

        for wi in 0..n_rounds {
            if wi > 0 {
                if let Some(dl) = deadline {
                    if Instant::now() >= dl {
                        break;
                    }
                }
            }

            let active: Vec<usize> = (0..n_unique)
                .filter(|&u| world_indep[u].is_none())
                .collect();
            if active.is_empty() {
                break;
            }

            let round_cancel = AtomicBool::new(false);
            let cancel_ref = deadline.map(|_| &round_cancel);

            let eval_slice = |u: usize| -> (usize, EvalVal, Vec<f64>, usize, bool, bool) {
                let ci = unique_indices[u];
                let cand = &cands[ci];
                let mut ctx = SolverCtx {
                    pool: &pool,
                    cfg,
                    weights,
                    seeds: &seeds,
                    solver_target,
                    report_target,
                    lesson_mode,
                    effective_node_limit,
                    t3_world_slice: Some(wi),
                    used_t3_world: false,
                    deadline,
                    cancel: cancel_ref,
                    nodes: 0,
                    hit_limit: false,
                    timed_out: false,
                    memo: HashMap::new(),
                };
                let mut samples = Vec::new();
                let val = ctx.eval_action_from(
                    &root,
                    cand.action,
                    &cand.forced_choices,
                    0,
                    0,
                    true,
                    Some(&mut samples),
                );
                (
                    u,
                    val,
                    samples,
                    ctx.nodes.max(1),
                    ctx.used_t3_world,
                    ctx.timed_out,
                )
            };

            let workers = crate::clamp_workers(cfg.workers).min(active.len().max(1));
            let round_res: Vec<(usize, EvalVal, Vec<f64>, usize, bool, bool)> = if workers <= 1 {
                active.iter().map(|&u| eval_slice(u)).collect()
            } else {
                let chunk = active.len().div_ceil(workers);
                std::thread::scope(|scope| {
                    let mut handles = Vec::with_capacity(workers);
                    for ch in active.chunks(chunk) {
                        let eval_ref = &eval_slice;
                        handles.push(scope.spawn(move || {
                            ch.iter().map(|&u| eval_ref(u)).collect::<Vec<_>>()
                        }));
                    }
                    handles
                        .into_iter()
                        .flat_map(|h| h.join().unwrap())
                        .collect()
                })
            };

            let any_timed_out =
                round_cancel.load(Ordering::Relaxed) || round_res.iter().any(|r| r.5);
            if any_timed_out {
                break;
            }

            // Commit this completed round across all unique candidates.
            for (u, val, samples, nodes, used_t3, _) in round_res {
                if wi == 0 && !used_t3 {
                    world_indep[u] = Some((val, samples.clone()));
                }
                sum_raw[u] += val.raw;
                sum_obj[u] += val.obj;
                sum_hr[u] += val.hit_rate;
                acc_samples[u].extend_from_slice(&samples);
                acc_nodes[u] += nodes;
                total_nodes += nodes;
            }
            if wi > 0 {
                for u in 0..n_unique {
                    if let Some((val, ref cached_samples)) = world_indep[u] {
                        sum_raw[u] += val.raw;
                        sum_obj[u] += val.obj;
                        sum_hr[u] += val.hit_rate;
                        acc_samples[u].extend_from_slice(cached_samples);
                    }
                }
            }
            completed_rounds += 1;
        }

        if completed_rounds == 0 {
            return fallback_race();
        }

        let denom = completed_rounds as f64;
        for (u, &ci) in unique_indices.iter().enumerate() {
            let val = EvalVal {
                raw: sum_raw[u] / denom,
                obj: sum_obj[u] / denom,
                hit_rate: sum_hr[u] / denom,
            };
            per_cand[ci] = Some((val, std::mem::take(&mut acc_samples[u]), acc_nodes[u].max(1)));
        }
    } else {
        let round_cancel = AtomicBool::new(false);
        let cancel_ref = deadline.map(|_| &round_cancel);

        let eval_one = |ci: usize| -> (usize, EvalVal, Vec<f64>, usize, bool) {
            let cand = &cands[ci];
            let mut ctx = SolverCtx {
                pool: &pool,
                cfg,
                weights,
                seeds: &seeds,
                solver_target,
                report_target,
                lesson_mode,
                effective_node_limit,
                t3_world_slice: None,
                used_t3_world: false,
                deadline,
                cancel: cancel_ref,
                nodes: 0,
                hit_limit: false,
                timed_out: false,
                memo: HashMap::new(),
            };
            let mut samples = Vec::new();
            let val = ctx.eval_action_from(
                &root,
                cand.action,
                &cand.forced_choices,
                0,
                0,
                false,
                Some(&mut samples),
            );
            (ci, val, samples, ctx.nodes.max(1), ctx.timed_out)
        };

        let workers = crate::clamp_workers(cfg.workers).min(unique_indices.len().max(1));
        let evaluated: Vec<(usize, EvalVal, Vec<f64>, usize, bool)> = if workers <= 1 {
            unique_indices.iter().map(|&ci| eval_one(ci)).collect()
        } else {
            let chunk = unique_indices.len().div_ceil(workers);
            std::thread::scope(|scope| {
                let mut handles = Vec::with_capacity(workers);
                for ch in unique_indices.chunks(chunk) {
                    let eval_ref = &eval_one;
                    handles.push(scope.spawn(move || {
                        ch.iter().map(|&ci| eval_ref(ci)).collect::<Vec<_>>()
                    }));
                }
                handles
                    .into_iter()
                    .flat_map(|h| h.join().unwrap())
                    .collect()
            })
        };

        if round_cancel.load(Ordering::Relaxed) || evaluated.iter().any(|r| r.4) {
            return fallback_race();
        }

        for (ci, val, samples, nodes, _) in evaluated {
            total_nodes += nodes;
            per_cand[ci] = Some((val, samples, nodes));
        }
    }

    let has_variants = cands.iter().any(|c| !c.forced_keys.is_empty());
    let mut variant_rows = Vec::with_capacity(cands.len());
    let mut cand_hit_rates = Vec::with_capacity(cands.len());
    let mut min_mean = f64::INFINITY;

    for (ci, cand) in cands.iter().enumerate() {
        let src_idx = cand.dup_of.unwrap_or(ci);
        let (val, samples, nodes) = per_cand[src_idx]
            .as_ref()
            .expect("unique candidate must be evaluated");
        let mean = val.raw;
        if mean < min_mean {
            min_mean = mean;
        }
        let obj_val = if lesson_mode {
            val.obj
        } else if solver_target.is_some() {
            val.hit_rate
        } else {
            variant_objective_value(mean, samples, cfg.objective)
        };
        cand_hit_rates.push(val.hit_rate);
        variant_rows.push(VariantStats {
            action: cand.action,
            forced: cand.forced_keys.clone(),
            mean,
            rollouts: *nodes,
            objective_value: obj_val,
            samples: samples.clone(),
        });
    }

    if !min_mean.is_finite() {
        min_mean = if root.is_lesson {
            root.score as f64
        } else {
            terminal_utility(&root)
        };
    }

    let mut action_stats = Vec::with_capacity(acts.len());
    for &a in &acts {
        let mine: Vec<usize> = (0..cands.len()).filter(|&ci| cands[ci].action == a).collect();
        if mine.is_empty() {
            let m = min_mean - 1e-6;
            action_stats.push(ActionStats {
                action: a,
                mean: m,
                rollouts: 0,
                p_reach: report_target.map(|_| 0.0),
                objective_value: match cfg.objective {
                    Objective::Mean | Objective::Lesson => m,
                    Objective::Target(_) => 0.0,
                    Objective::Upside | Objective::Safe => f64::NEG_INFINITY,
                },
                best_choices: Vec::new(),
                samples: Vec::new(),
                traces: Vec::new(),
            });
            continue;
        }
        let top_ci = *mine
            .iter()
            .max_by(|&&i, &&j| {
                variant_rows[i]
                    .objective_value
                    .total_cmp(&variant_rows[j].objective_value)
                    .then_with(|| variant_rows[i].mean.total_cmp(&variant_rows[j].mean))
            })
            .unwrap();
        let top = &variant_rows[top_ci];
        let total_act_nodes: usize = mine.iter().map(|&ci| variant_rows[ci].rollouts).sum();
        action_stats.push(ActionStats {
            action: a,
            mean: top.mean,
            rollouts: total_act_nodes,
            p_reach: report_target.map(|_| cand_hit_rates[top_ci]),
            objective_value: top.objective_value,
            best_choices: top.forced.clone(),
            samples: top.samples.clone(),
            traces: Vec::new(),
        });
    }

    action_stats.sort_by(|a, b| {
        b.objective_value
            .total_cmp(&a.objective_value)
            .then_with(|| b.mean.total_cmp(&a.mean))
    });
    let best_action = action_stats
        .first()
        .map(|a| a.action)
        .unwrap_or(Action::Rest);

    SearchResult {
        objective: cfg.objective,
        best_action,
        total_rollouts: total_nodes,
        actions: action_stats,
        variants: if has_variants {
            variant_rows
        } else {
            Vec::new()
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::{new_state, step};
    use crate::state::BattleUtility;
    use gk_rules::{Card, CardType, Drink, Effect, Resource};
    use std::collections::BTreeSet;
    use std::sync::Arc;

    fn make_card(name: &str, card_type: CardType, cost: i32, effects: Vec<Effect>) -> Card {
        Card {
            name: name.to_string(),
            plan: String::new(),
            card_type,
            rarity: String::new(),
            upgraded: false,
            cost,
            direct: false,
            res_costs: Vec::new(),
            conds: Vec::new(),
            effects,
            once: false,
            unique: false,
            start_in_hand: false,
            lines: Vec::new(),
            unknown: Vec::new(),
            tags: BTreeSet::new(),
        }
    }

    fn make_drink(name: &str, effects: Vec<Effect>) -> Drink {
        Drink {
            name: name.to_string(),
            plan: String::new(),
            rarity: String::new(),
            effects,
            lines: Vec::new(),
            unknown: Vec::new(),
        }
    }

    fn score_eff(value: i32, times: i32) -> Effect {
        Effect::Score {
            value,
            times,
            focus_mult: 1.0,
            good_mult: 1.0,
            enth_mult: 1.0,
            fp_pct: 0,
            per_used: None,
        }
    }

    /// Verify exact 1-turn solver finds strictly optimal multi-card + drink finisher order:
    /// Drink (+6 Focus) -> RepeatNext + ExtraPlay card -> 2-hit Score card beats any wrong order.
    #[test]
    fn exact_final_turn_finds_optimal_drink_and_combo_order() {
        let repeat_extra = make_card(
            "RepeatExtra",
            CardType::Mental,
            0,
            vec![
                Effect::RepeatNext {
                    n: 1,
                    active_only: true,
                    uses: 1,
                    turns: None,
                    filter: String::new(),
                },
                Effect::ExtraPlay { n: 1 },
            ],
        );
        let buff_extra = make_card(
            "BuffExtra",
            CardType::Mental,
            0,
            vec![
                Effect::Gain {
                    res: Resource::Good,
                    amount: 2.0,
                    mot_mult: 1.0,
                    fixed: false,
                    per_used: None,
                    turns: None,
                },
                Effect::ExtraPlay { n: 1 },
            ],
        );
        let finisher = make_card("Finisher", CardType::Active, 0, vec![score_eff(10, 2)]);
        let focus_drink = make_drink(
            "FocusDrink",
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 6.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );

        let deck = vec![repeat_extra, buff_extra, finisher];
        let mut rng = Rng::seed_from_u64(1);
        let mut s = new_state(&deck, &[10.0], 30, &mut rng, Some(30), None, true);
        s.set_drinks(&[focus_drink]);
        assert_eq!(s.turns_left(), 1);
        assert!(s.deck.is_empty());

        let cfg = EndgameConfig::default();
        // Play out the full optimal sequence step by step using endgame_evaluate.
        let mut sim = s.clone();
        let mut srng = Rng::seed_from_u64(99);
        let mut played = Vec::new();
        while !sim.done {
            let res = endgame_evaluate(&sim, &cfg);
            played.push(res.best_action);
            step(&mut sim, res.best_action, &mut srng);
        }

        // Optimal sequence: FocusDrink (+6 Focus), BuffExtra (+Good 1.5x, +1 play),
        // RepeatExtra (repeat next active +1, +1 play), Finisher (2 hits × 2 repeats).
        // Each hit = ceil((10 + 6) * 1.5 * 10.0) = 240; 4 hits = 960 Pt!
        // Note: FocusDrink, BuffExtra, RepeatExtra commute among themselves before Finisher,
        // and Finisher MUST be played last after all three!
        assert_eq!(sim.score, 960, "played={played:?}, score={}", sim.score);
        assert_eq!(played.len(), 4);
        assert!(matches!(played[3], Action::Play(inst) if s.card(inst).name == "Finisher"));
    }

    /// Verify exact 2-turn solver maximizes 2-turn value across deterministic next-turn draw:
    /// Turn 1 has a setup card (+10 Focus) and a weak score card (10 Pt), Turn 2 draws a 3-hit
    /// finisher (10×3 at 20x mult). Setting up Focus on Turn 1 strictly beats scoring on Turn 1.
    #[test]
    fn exact_two_turn_solver_prefers_setup_for_next_turn_finisher() {
        let setup = make_card(
            "SetupFocus",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 10.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let weak_hit = make_card("WeakHit", CardType::Active, 0, vec![score_eff(15, 1)]);
        let filler = make_card("Filler", CardType::Mental, 0, vec![]);
        let big_finisher = make_card("BigFinisher", CardType::Active, 0, vec![score_eff(10, 3)]);

        let deck = vec![setup, weak_hit, filler, big_finisher];
        let mut rng = Rng::seed_from_u64(7);
        let mut s = new_state(&deck, &[10.0, 20.0], 30, &mut rng, Some(30), None, false);
        // Put SetupFocus, WeakHit, Filler in hand (Turn 1); BigFinisher alone in deck (Turn 2).
        s.hand = SmallVec::from_slice(&[0, 1, 2]);
        s.deck = SmallVec::from_slice(&[3]);
        s.turn = 1;
        s.max_turns = 2;
        s.plays_left = 1;

        let cfg = EndgameConfig {
            max_rem_turns: 2,
            ..Default::default()
        };
        let res = endgame_evaluate(&s, &cfg);
        assert_eq!(res.best_action, Action::Play(0), "should play SetupFocus on turn 1");
        // SetupFocus -> Turn 2 BigFinisher: 3 * (10 + 10) * 20 = 1200 Pt
        // WeakHit -> Turn 1 150 + Turn 2 BigFinisher 3 * 10 * 20 = 750 Pt
        let setup_mean = res.action(Action::Play(0)).unwrap().mean;
        let weak_mean = res.action(Action::Play(1)).unwrap().mean;
        assert!((setup_mean - 1200.0).abs() < 1e-6, "setup_mean={setup_mean}");
        assert!((weak_mean - 750.0).abs() < 1e-6, "weak_mean={weak_mean}");
    }

    /// Verify strict non-clairvoyance: permuting the hidden draw pile must produce bit-identical
    /// `SearchResult` values and action choice, even when a card in hand draws from the deck.
    #[test]
    fn non_clairvoyance_invariant_to_hidden_deck_order() {
        let draw_play = make_card(
            "DrawAndPlay",
            CardType::Mental,
            0,
            vec![Effect::Draw { n: 1 }, Effect::ExtraPlay { n: 1 }],
        );
        let safe_hit = make_card("SafeHit", CardType::Active, 0, vec![score_eff(20, 1)]);
        let jackpot = make_card("Jackpot", CardType::Active, 0, vec![score_eff(100, 1)]);
        let dud1 = make_card("Dud1", CardType::Mental, 0, vec![]);
        let dud2 = make_card("Dud2", CardType::Mental, 0, vec![]);
        let dud3 = make_card("Dud3", CardType::Mental, 0, vec![]);

        let deck = vec![draw_play, safe_hit, jackpot, dud1, dud2, dud3];
        let mut rng = Rng::seed_from_u64(11);
        let mut s_top = new_state(&deck, &[10.0], 30, &mut rng, Some(30), None, false);
        s_top.hand = SmallVec::from_slice(&[0, 1]);
        // Hidden deck order A: Jackpot on top of deck!
        s_top.deck = SmallVec::from_slice(&[3, 4, 5, 2]);
        s_top.known = 0;

        let mut s_bot = s_top.clone();
        // Hidden deck order B: Jackpot at bottom of deck!
        s_bot.deck = SmallVec::from_slice(&[2, 5, 4, 3]);

        let cfg = EndgameConfig {
            seed: 12345,
            ..Default::default()
        };
        let r_top = endgame_evaluate(&s_top, &cfg);
        let r_bot = endgame_evaluate(&s_bot, &cfg);

        assert_eq!(r_top.best_action, r_bot.best_action);
        for a in legal_actions(&s_top) {
            let m1 = r_top.action(a).unwrap().mean;
            let m2 = r_bot.action(a).unwrap().mean;
            assert_eq!(
                m1.to_bits(),
                m2.to_bits(),
                "action {a:?} leaked hidden deck order: {m1} vs {m2}"
            );
        }
        // With 4 hidden cards [Jackpot, Dud1, Dud2, Dud3], exact expectation of DrawAndPlay:
        // 1/4 draw Jackpot (1000 Pt) + 3/4 draw Dud then play SafeHit (200 Pt) = 400 Pt!
        let draw_mean = r_top.action(Action::Play(0)).unwrap().mean;
        assert!(
            (draw_mean - 400.0).abs() < 1e-6,
            "expected exact 400.0 Pt from 4-card exact draw enum, got {draw_mean}"
        );
    }

    /// Verify `ExtraTurn` continues exact DFS into the extra turn.
    #[test]
    fn extra_turn_continues_exact_dfs() {
        let mut extra_turn = make_card(
            "ExtraTurnCard",
            CardType::Mental,
            0,
            vec![Effect::ExtraTurn { n: 1 }],
        );
        extra_turn.once = true;
        let small_hit = make_card("SmallHit", CardType::Active, 0, vec![score_eff(15, 1)]);
        let next_finisher = make_card("NextFinisher", CardType::Active, 0, vec![score_eff(50, 1)]);

        let deck = vec![extra_turn, small_hit, next_finisher];
        let mut rng = Rng::seed_from_u64(3);
        let mut s = new_state(&deck, &[10.0], 30, &mut rng, Some(30), None, false);
        s.hand = SmallVec::from_slice(&[0, 1]);
        s.deck = SmallVec::from_slice(&[2]);
        s.turn = 1;
        s.max_turns = 1;
        s.plays_left = 1;

        let res = endgame_evaluate(&s, &EndgameConfig::default());
        assert_eq!(
            res.best_action,
            Action::Play(0),
            "ExtraTurnCard should beat SmallHit by unlocking NextFinisher on the extra turn"
        );
        let extra_mean = res.action(Action::Play(0)).unwrap().mean;
        assert!((extra_mean - 500.0).abs() < 1e-6, "extra_mean={extra_mean}");
    }

    /// Verify `BattleUtility` (drink conservation + HP weight) is respected.
    #[test]
    fn respects_battle_utility_drink_and_hp_weights() {
        let small_hit = make_card("SmallHit", CardType::Active, 5, vec![score_eff(5, 1)]);
        let tiny_drink = make_drink(
            "TinyDrink",
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 1.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );

        let deck = vec![small_hit];
        let mut rng = Rng::seed_from_u64(5);
        let mut s = new_state(&deck, &[1.0], 20, &mut rng, Some(30), None, true);
        s.set_drinks(&[tiny_drink]);
        // High HP weight & drink weight -> Rest (+2 HP, keeps drink) beats spending drink + 5 HP for 6 Pt!
        s.utility = Some(Arc::new(BattleUtility {
            hp_weight: 100.0,
            drink_weight: 500.0,
            ..Default::default()
        }));

        let res = endgame_evaluate(&s, &EndgameConfig::default());
        assert_eq!(res.best_action, Action::Rest);
    }

    /// Verify node-budget fail-safe terminates cleanly on pathological ExtraPlay + zero-cost loop.
    #[test]
    fn node_budget_failsafe_terminates_cleanly() {
        let loop_card = make_card(
            "LoopCard",
            CardType::Mental,
            0,
            vec![Effect::ExtraPlay { n: 1 }, Effect::Draw { n: 1 }],
        );
        // 4 cards in hand + 6 in deck so every play draws & grants ExtraPlay, creating a deep
        // exponential branching tree that exercises node_limit cleanly.
        let deck: Vec<Card> = (0..10)
            .map(|i| {
                let mut c = loop_card.clone();
                c.name = format!("LoopCard{i}");
                c
            })
            .collect();
        let mut rng = Rng::seed_from_u64(13);
        let s = new_state(&deck, &[10.0], 30, &mut rng, Some(30), None, true);

        let cfg = EndgameConfig {
            node_limit: 50,
            max_depth: 16,
            intra_draw_worlds: 4,
            ..Default::default()
        };
        let res = endgame_evaluate(&s, &cfg);
        assert!(res.total_rollouts <= 50 * 5 + 16, "total_rollouts={}", res.total_rollouts);
        assert!(!res.actions.is_empty());
    }

    /// Verify 3-turn endgame solver finds multi-turn setup -> buff -> finisher chain.
    #[test]
    fn exact_three_turn_solver_plans_three_turn_chain() {
        let focus_setup = make_card(
            "FocusSetup",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 10.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let weak_hit = make_card("WeakHit", CardType::Active, 0, vec![score_eff(10, 1)]);
        let good_buff = make_card(
            "GoodBuff",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Good,
                amount: 3.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let filler1 = make_card("Filler1", CardType::Mental, 0, vec![]);
        let filler2 = make_card("Filler2", CardType::Mental, 0, vec![]);
        let finisher = make_card("MegaFinisher", CardType::Active, 0, vec![score_eff(10, 4)]);

        let deck = vec![focus_setup, weak_hit, good_buff, filler1, filler2, finisher];
        let mut rng = Rng::seed_from_u64(19);
        let mut s = new_state(&deck, &[10.0, 10.0, 20.0], 30, &mut rng, Some(30), None, false);
        // Turn 1 hand: [FocusSetup(0), WeakHit(1)]
        // Known top-of-deck order: Turn 2 draws [GoodBuff(2), Filler1(3), Filler2(4)], Turn 3 draws [MegaFinisher(5)]
        s.hand = SmallVec::from_slice(&[0, 1]);
        s.deck = SmallVec::from_slice(&[5, 4, 3, 2]);
        s.known = 4;
        s.turn = 1;
        s.max_turns = 3;
        s.plays_left = 1;

        let cfg = EndgameConfig {
            max_rem_turns: 3,
            ..Default::default()
        };
        let res = endgame_evaluate(&s, &cfg);
        assert_eq!(res.best_action, Action::Play(0));
        // Turn 1 FocusSetup (+10 Focus) -> Turn 2 GoodBuff (+3 Good) -> Turn 3 MegaFinisher:
        // 4 hits × ceil((10 + 10) * 1.5 * 20) = 4 × 600 = 2400 Pt!
        let best_mean = res.action(Action::Play(0)).unwrap().mean;
        assert!((best_mean - 2400.0).abs() < 1e-6, "best_mean={best_mean}");
    }

    /// Verify determinism and worker-count invariance (`workers = 1` vs `workers = 2`).
    #[test]
    fn workers_determinism_invariant() {
        let draw_play = make_card(
            "DrawPlay",
            CardType::Mental,
            0,
            vec![Effect::Draw { n: 1 }, Effect::ExtraPlay { n: 1 }],
        );
        let hit_a = make_card("HitA", CardType::Active, 0, vec![score_eff(12, 2)]);
        let hit_b = make_card("HitB", CardType::Active, 0, vec![score_eff(25, 1)]);
        let buff = make_card(
            "Buff",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 5.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let deck = vec![draw_play, hit_a, hit_b, buff.clone(), buff.clone(), buff];
        let mut rng = Rng::seed_from_u64(23);
        let s = new_state(&deck, &[10.0, 20.0], 30, &mut rng, Some(30), None, true);

        let cfg1 = EndgameConfig {
            seed: 777,
            workers: 1,
            worlds_t2: 8,
            ..Default::default()
        };
        let cfg2 = EndgameConfig {
            workers: 2,
            ..cfg1.clone()
        };
        let r1 = endgame_evaluate(&s, &cfg1);
        let r2 = endgame_evaluate(&s, &cfg2);
        assert_eq!(r1.best_action, r2.best_action);
        for a in legal_actions(&s) {
            assert_eq!(
                r1.action(a).unwrap().mean.to_bits(),
                r2.action(a).unwrap().mean.to_bits(),
            );
        }
    }

    /// Regression (1): distinct `PctKind`, `repeat.turns`, `delayed` entries, and non-hand card
    /// mods must produce distinct `state_fingerprint` keys so memoization never collides.
    #[test]
    fn state_fingerprint_distinguishes_pct_kind_delayed_repeat_and_mods() {
        use crate::state::{DelayedEntry, PctEntry, RepeatEntry};

        let c0 = make_card("C0", CardType::Active, 0, vec![score_eff(10, 1)]);
        let c1 = make_card("C1", CardType::Mental, 0, vec![]);
        let mut rng = Rng::seed_from_u64(31);
        let base = new_state(&[c0, c1], &[10.0, 10.0], 30, &mut rng, Some(30), None, true);

        // Distinct PctKind (ScoreBoost vs ScoreDown, and distinct PctKind::Other strings)
        let mut s_pct_a = base.clone();
        s_pct_a.pct.push(PctEntry {
            kind: PctKind::ScoreBoost,
            value: 50.0,
            turns: Some(1),
            fresh: false,
        });
        let mut s_pct_b = base.clone();
        s_pct_b.pct.push(PctEntry {
            kind: PctKind::ScoreDown,
            value: 50.0,
            turns: Some(1),
            fresh: false,
        });
        assert_ne!(state_fingerprint(&s_pct_a), state_fingerprint(&s_pct_b));

        let mut s_other_a = base.clone();
        s_other_a.pct.push(PctEntry {
            kind: PctKind::Other("add_card_impression:0".to_string()),
            value: 3.0,
            turns: None,
            fresh: false,
        });
        let mut s_other_b = base.clone();
        s_other_b.pct.push(PctEntry {
            kind: PctKind::Other("add_card_impression:1".to_string()),
            value: 3.0,
            turns: None,
            fresh: false,
        });
        assert_ne!(state_fingerprint(&s_other_a), state_fingerprint(&s_other_b));

        // Distinct repeat.turns
        let mut s_rep_a = base.clone();
        s_rep_a.repeat.push(RepeatEntry {
            n: 1,
            active_only: true,
            uses: 1,
            turns: Some(1),
            fresh: false,
            filter: String::new(),
        });
        let mut s_rep_b = base.clone();
        s_rep_b.repeat.push(RepeatEntry {
            n: 1,
            active_only: true,
            uses: 1,
            turns: None,
            fresh: false,
            filter: String::new(),
        });
        assert_ne!(state_fingerprint(&s_rep_a), state_fingerprint(&s_rep_b));

        // Distinct delayed entries with equal length
        let mut s_del_a = base.clone();
        s_del_a.delayed.push(DelayedEntry {
            at_turn: 2,
            at_end: false,
            effects: Arc::from([score_eff(10, 1)]),
        });
        let mut s_del_b = base.clone();
        s_del_b.delayed.push(DelayedEntry {
            at_turn: 2,
            at_end: true,
            effects: Arc::from([score_eff(10, 1)]),
        });
        let mut s_del_c = base.clone();
        s_del_c.delayed.push(DelayedEntry {
            at_turn: 2,
            at_end: false,
            effects: Arc::from([score_eff(50, 1)]),
        });
        assert_ne!(state_fingerprint(&s_del_a), state_fingerprint(&s_del_b));
        assert_ne!(state_fingerprint(&s_del_a), state_fingerprint(&s_del_c));

        // Distinct card mods on a deck/discard card
        let mut s_mod_a = base.clone();
        s_mod_a.deck = SmallVec::from_slice(&[0]);
        s_mod_a.hand = SmallVec::from_slice(&[1]);
        let mut s_mod_b = s_mod_a.clone();
        s_mod_b.mods[0].param = 20;
        assert_ne!(state_fingerprint(&s_mod_a), state_fingerprint(&s_mod_b));
    }

    /// Regression (2): `PctKind::HandDown` exact enumeration + extra-draw fallback to CRN +
    /// hand-only reshuffle resetting `known` to 0.
    #[test]
    fn hand_down_exact_enum_extra_draw_fallback_and_hand_only_reshuffle() {
        use crate::state::{DelayedEntry, PctEntry};

        // Part A: HandDown = 1 on a 4-card deck (draw_n = 2 instead of 3).
        // Deck has [Jackpot(500), Weak(100), Dud1(0), Dud2(0)].
        // Exact C(4,2) = 6 hands: 3 contain Jackpot (500 Pt), 2 contain Weak without Jackpot (100 Pt),
        // 1 contains [Dud1, Dud2] (0 Pt) -> exact mean = (3*500 + 2*100 + 0) / 6 = 1700 / 6.
        let rest_filler = make_card("Filler0", CardType::Mental, 0, vec![]);
        let jackpot = make_card("Jackpot", CardType::Active, 0, vec![score_eff(50, 1)]);
        let weak = make_card("Weak", CardType::Active, 0, vec![score_eff(10, 1)]);
        let dud1 = make_card("Dud1", CardType::Mental, 0, vec![]);
        let dud2 = make_card("Dud2", CardType::Mental, 0, vec![]);
        let deck = vec![rest_filler, jackpot, weak, dud1, dud2];
        let mut rng = Rng::seed_from_u64(41);
        let mut s = new_state(&deck, &[10.0, 10.0], 30, &mut rng, Some(30), None, false);
        s.hand = SmallVec::from_slice(&[0]);
        s.deck = SmallVec::from_slice(&[1, 2, 3, 4]);
        s.turn = 1;
        s.max_turns = 2;
        s.plays_left = 1;
        // HandDown for 2 turns so it is still active at Turn 2 start (draw_n = 3 - 1 = 2).
        s.pct.push(PctEntry {
            kind: PctKind::HandDown,
            value: 1.0,
            turns: Some(2),
            fresh: false,
        });

        let cfg = EndgameConfig {
            max_rem_turns: 2,
            seed: 99,
            ..Default::default()
        };
        let res = endgame_evaluate(&s, &cfg);
        let rest_mean = res.action(Action::Rest).unwrap().mean;
        let expected = 1700.0 / 6.0;
        assert!(
            (rest_mean - expected).abs() < 1e-6,
            "HandDown=1 exact C(4,2) mean expected {expected}, got {rest_mean}"
        );

        // Part B: Add a Turn-2 start delayed Draw { n: 1 } so actual draws = 3 != draw_n (2);
        // Case 2 must detect `sw.deck.len() + draw_n != deck_before` and fall back to CRN worlds.
        let mut s_extra = s.clone();
        s_extra.delayed.push(DelayedEntry {
            at_turn: 2,
            at_end: false,
            effects: Arc::from([Effect::Draw { n: 1 }]),
        });
        let res_extra = endgame_evaluate(&s_extra, &cfg);
        // With 3 cards drawn out of 4, P(Jackpot) = 3/4 -> mean ~ 400 Pt, strictly > 1700/6 (283.3).
        let extra_mean = res_extra.action(Action::Rest).unwrap().mean;
        assert!(
            extra_mean > expected + 20.0,
            "extra-draw fallback should reflect 3-card draw, got {extra_mean}"
        );

        // Part C: Hand-only reshuffle with s.known = 2, s.discard empty, deck_before = 2 < draw_n = 3.
        // After Turn 1 ends, the 2 known cards are drawn, then hand cards reshuffle into deck and
        // 1 is drawn, leaving sw.deck.len() == 2 == deck_before. Verify `tr.shuffled` catches it
        // and resets `known = 0`!
        let mut s_shuf = new_state(&deck, &[10.0, 10.0, 10.0], 30, &mut rng, Some(30), None, false);
        s_shuf.hand = SmallVec::from_slice(&[0, 1, 2]);
        s_shuf.deck = SmallVec::from_slice(&[3, 4]);
        s_shuf.discard.clear();
        s_shuf.known = 2;
        s_shuf.turn = 1;
        s_shuf.max_turns = 3;
        s_shuf.plays_left = 1;
        s_shuf.turn_over = true;

        let mut tr = TrackingRng::new(Rng::seed_from_u64(7));
        let pool = Arc::clone(&s_shuf.pool);
        end_turn_with_pool(&mut s_shuf, &pool, &mut tr);
        assert!(tr.shuffled, "hand-only reshuffle must set TrackingRng::shuffled");
        assert_eq!(s_shuf.deck.len(), 2, "deck_after equals deck_before after hand-only reshuffle");
        update_known_after_draw(&mut s_shuf, 2, 2, tr.shuffled);
        assert_eq!(s_shuf.known, 0, "known must be reset to 0 after hand-only reshuffle");
    }

    /// Regression (3): `cfg.only = Some(a)` must evaluate `a` instead of short-circuiting to
    /// unplayed `terminal_utility(&root)` with `rollouts == 0`.
    #[test]
    fn cfg_only_evaluates_requested_action() {
        let hit = make_card("BigHit", CardType::Active, 0, vec![score_eff(50, 1)]);
        let filler = make_card("Filler", CardType::Mental, 0, vec![]);
        let mut rng = Rng::seed_from_u64(51);
        let mut s = new_state(&[hit, filler], &[10.0], 30, &mut rng, Some(30), None, false);
        s.hand = SmallVec::from_slice(&[0, 1]);
        s.deck.clear();
        s.turn = 1;
        s.max_turns = 1;
        s.plays_left = 1;

        let cfg = EndgameConfig {
            only: Some(Action::Play(0)),
            ..Default::default()
        };
        let res = endgame_evaluate(&s, &cfg);
        assert_eq!(res.best_action, Action::Play(0));
        let st = res.action(Action::Play(0)).unwrap();
        assert!(
            (st.mean - 500.0).abs() < 1e-6,
            "cfg.only=Some(Play(0)) must evaluate to 500.0, got {}",
            st.mean
        );
        assert!(st.rollouts >= 1, "expected rollouts >= 1, got {}", st.rollouts);
    }

    /// Wave 51C: `node_limit_t3` bounds per-round DFS nodes at `rem_turns == 3` deterministically
    /// across `workers=1` vs `workers=2`, while leaving `rem_turns <= 2` governed by `node_limit`.
    #[test]
    fn node_limit_t3_terminates_cleanly_and_is_deterministic() {
        let draw_play = make_card(
            "DrawPlay",
            CardType::Mental,
            0,
            vec![Effect::Draw { n: 1 }, Effect::ExtraPlay { n: 1 }],
        );
        let hit_a = make_card("HitA", CardType::Active, 0, vec![score_eff(15, 2)]);
        let hit_b = make_card("HitB", CardType::Active, 0, vec![score_eff(20, 1)]);
        let buff = make_card(
            "Buff",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 6.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let deck: Vec<Card> = vec![
            draw_play.clone(),
            hit_a.clone(),
            hit_b.clone(),
            buff.clone(),
            draw_play,
            hit_a,
            hit_b,
            buff.clone(),
            buff.clone(),
            buff,
        ];
        let mut rng = Rng::seed_from_u64(61);
        let s = new_state(&deck, &[10.0, 10.0, 20.0], 30, &mut rng, Some(30), None, true);
        assert_eq!(s.turns_left(), 3);

        let cfg1 = EndgameConfig {
            max_rem_turns: 3,
            worlds_t3: 4,
            worlds_t2_nested: 2,
            intra_draw_worlds: 4,
            node_limit: 50_000,
            node_limit_t3: 40,
            max_ms: 0,
            workers: 1,
            seed: 4242,
            ..Default::default()
        };
        let cfg2 = EndgameConfig {
            workers: 2,
            ..cfg1.clone()
        };
        let r1 = endgame_evaluate(&s, &cfg1);
        let r2 = endgame_evaluate(&s, &cfg2);

        assert_eq!(r1.best_action, r2.best_action);
        assert!(!r1.actions.is_empty());
        // Per-round node_limit_t3=40 across 4 rounds and at most 4 unique root cands.
        assert!(
            r1.total_rollouts <= 40 * 4 * 5 + 32,
            "total_rollouts={} exceeded bounded t3 budget",
            r1.total_rollouts
        );
        for a in legal_actions(&s) {
            let m1 = r1.action(a).unwrap().mean;
            let m2 = r2.action(a).unwrap().mean;
            assert!(m1.is_finite(), "action {a:?} produced non-finite mean {m1}");
            assert_eq!(
                m1.to_bits(),
                m2.to_bits(),
                "node_limit_t3 workers=1 vs 2 mismatch on {a:?}: {m1} vs {m2}"
            );
        }
    }

    /// Wave 51C: `max_ms = 0` is strictly bit-deterministic on stochastic `rem_turns == 3` states
    /// across repeated calls and `workers=1` vs `workers=2`.
    #[test]
    fn max_ms_zero_is_strictly_bit_deterministic_at_t3() {
        let buff = make_card(
            "FocusBuff",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 8.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let hit = make_card("BigHit", CardType::Active, 0, vec![score_eff(20, 2)]);
        let filler = make_card("Filler", CardType::Mental, 0, vec![]);
        let deck = vec![
            buff.clone(),
            hit.clone(),
            filler.clone(),
            buff,
            hit.clone(),
            hit,
            filler.clone(),
            filler.clone(),
            filler,
        ];
        let mut rng = Rng::seed_from_u64(71);
        let s = new_state(&deck, &[10.0, 15.0, 20.0], 30, &mut rng, Some(30), None, true);
        assert_eq!(s.turns_left(), 3);

        let cfg1 = EndgameConfig {
            max_rem_turns: 3,
            worlds_t3: 6,
            worlds_t2_nested: 3,
            node_limit_t3: 2_000,
            max_ms: 0,
            workers: 1,
            seed: 98765,
            ..Default::default()
        };
        let cfg2 = EndgameConfig {
            workers: 2,
            ..cfg1.clone()
        };
        let ra = endgame_evaluate(&s, &cfg1);
        let rb = endgame_evaluate(&s, &cfg1);
        let rc = endgame_evaluate(&s, &cfg2);

        assert_eq!(ra.best_action, rb.best_action);
        assert_eq!(ra.best_action, rc.best_action);
        for a in legal_actions(&s) {
            let ma = ra.action(a).unwrap().mean;
            let mb = rb.action(a).unwrap().mean;
            let mc = rc.action(a).unwrap().mean;
            assert_eq!(ma.to_bits(), mb.to_bits());
            assert_eq!(ma.to_bits(), mc.to_bits());
        }
    }

    /// Wave 51C: `max_ms > 0` terminates cleanly within wall-time budget and preserves strict
    /// paired CRN unbiasedness across symmetric root candidates (identical-effect cards with
    /// distinct names that are NOT deduplicated by `CardId` still get identical CRN-paired means).
    #[test]
    fn max_ms_clean_termination_and_paired_unbiasedness() {
        let sym_a = make_card(
            "SymA",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 5.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let sym_b = make_card(
            "SymB",
            CardType::Mental,
            0,
            vec![Effect::Gain {
                res: Resource::Focus,
                amount: 5.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        );
        let loop_draw = make_card(
            "LoopDraw",
            CardType::Mental,
            0,
            vec![Effect::ExtraPlay { n: 1 }, Effect::Draw { n: 1 }],
        );
        let finisher = make_card("Finisher", CardType::Active, 0, vec![score_eff(20, 2)]);
        let mut deck = vec![sym_a, sym_b, loop_draw.clone()];
        for i in 0..8 {
            let mut c = if i % 2 == 0 {
                loop_draw.clone()
            } else {
                finisher.clone()
            };
            c.name = format!("DeckCard{i}");
            deck.push(c);
        }
        let mut rng = Rng::seed_from_u64(83);
        let mut s = new_state(&deck, &[10.0, 15.0, 20.0], 30, &mut rng, Some(30), None, false);
        s.hand = SmallVec::from_slice(&[0, 1, 2]);
        s.deck = SmallVec::from_slice(&[3, 4, 5, 6, 7, 8, 9, 10]);
        s.turn = 1;
        s.max_turns = 3;
        s.plays_left = 1;

        // 1. Very tight deadline (`max_ms = 1`) must terminate quickly without hanging or returning garbage.
        let cfg_tight = EndgameConfig {
            max_rem_turns: 3,
            worlds_t3: 32,
            worlds_t2_nested: 8,
            intra_draw_worlds: 8,
            node_limit: 50_000,
            node_limit_t3: 50_000,
            max_ms: 1,
            workers: 1,
            seed: 5151,
            ..Default::default()
        };
        let t0 = Instant::now();
        let res_tight = endgame_evaluate(&s, &cfg_tight);
        let elapsed_ms = t0.elapsed().as_millis();
        assert!(
            elapsed_ms < 500,
            "tight max_ms=1 took {elapsed_ms} ms (expected prompt termination)"
        );
        assert!(!res_tight.actions.is_empty());
        for act in &res_tight.actions {
            assert!(
                act.mean.is_finite() && act.mean >= 0.0,
                "invalid mean {} for {:?}",
                act.mean,
                act.action
            );
        }
        // SymA (inst 0) and SymB (inst 1) have distinct CardIds (not deduplicated) but identical
        // effects; under CRN-paired completed worlds (or fallback race), their means must match.
        let ma = res_tight.action(Action::Play(0)).unwrap().mean;
        let mb = res_tight.action(Action::Play(1)).unwrap().mean;
        assert!(
            (ma - mb).abs() < 1e-6,
            "SymA vs SymB CRN bias under tight max_ms=1: {ma} vs {mb}"
        );

        // 2. Moderate deadline where multiple rounds can complete before truncation.
        let cfg_mid = EndgameConfig {
            worlds_t3: 64,
            worlds_t2_nested: 4,
            node_limit_t3: 2_000,
            max_ms: 15,
            ..cfg_tight
        };
        let t1 = Instant::now();
        let res_mid = endgame_evaluate(&s, &cfg_mid);
        let elapsed_mid = t1.elapsed().as_millis();
        assert!(
            elapsed_mid < 500,
            "max_ms=15 took {elapsed_mid} ms (expected prompt termination)"
        );
        let ma2 = res_mid.action(Action::Play(0)).unwrap().mean;
        let mb2 = res_mid.action(Action::Play(1)).unwrap().mean;
        assert!(
            (ma2 - mb2).abs() < 1e-6,
            "SymA vs SymB CRN bias under max_ms=15: {ma2} vs {mb2}"
        );
    }

    #[test]
    fn fallback_race_does_not_double_scale_weights() {
        // Use distinct Logic cards so there are no duplicate-copy tie-breaks and
        // weights_for_with_base scales imp/imp_rate non-trivially.
        let mut deck = Vec::new();
        for i in 0..4 {
            let mut imp_c = make_card(
                &format!("imp_card_{i}"),
                CardType::Mental,
                2,
                vec![
                    Effect::Gain {
                        res: Resource::Impression,
                        amount: 5.0 + i as f64,
                        mot_mult: 0.0,
                        fixed: false,
                        turns: None,
                        per_used: None,
                    },
                    Effect::ExtraPlay { n: 1 },
                ],
            );
            imp_c.plan = "ロジック".into();
            let mut hit_c = make_card(
                &format!("hit_card_{i}"),
                CardType::Active,
                2,
                vec![score_eff(14 + i, 1)],
            );
            hit_c.plan = "ロジック".into();
            deck.push(imp_c);
            deck.push(hit_c);
        }
        let mut rng = Rng::seed_from_u64(77);
        let s = new_state(&deck, &[2.0, 3.0], 30, &mut rng, None, None, true);
        let base = PlanWeights::logic();
        let once = weights_for_with_base(&s, base);
        let twice = weights_for_with_base(&s, once);
        assert_ne!(
            once, twice,
            "test setup requires weights_for_with_base to be non-idempotent on Logic deck"
        );

        let eg_cfg = EndgameConfig {
            max_rem_turns: 2,
            seed: 12345,
            workers: 1,
            weights: Some(base),
            ..Default::default()
        };
        // fallback_race_config must forward raw `cfg.weights` (not pre-scaled `once`)
        // so `evaluate()` applies `weights_for_with_base` exactly once.
        let rcfg = fallback_race_config(&eg_cfg);
        assert_eq!(rcfg.weights, Some(base));
        assert_ne!(rcfg.weights, Some(once));

        let mut canon = s.clone();
        canonicalize_hidden_deck(&mut canon);
        let fb_res = evaluate(&canon, &rcfg, None);
        let direct_res = evaluate(
            &canon,
            &SearchConfig {
                budget_s: 0.0,
                max_rollouts: Some(256),
                objective: eg_cfg.objective,
                target: eg_cfg.target,
                expand: eg_cfg.expand,
                only: eg_cfg.only,
                workers: 1,
                seed: eg_cfg.seed,
                weights: Some(base),
                collect_traces: eg_cfg.collect_traces,
                ..Default::default()
            },
            None,
        );
        assert_eq!(fb_res.best_action, direct_res.best_action);
        assert_eq!(fb_res.actions.len(), direct_res.actions.len());
        for (a, b) in fb_res.actions.iter().zip(direct_res.actions.iter()) {
            assert_eq!(a.action, b.action);
            assert_eq!(a.mean.to_bits(), b.mean.to_bits());
            assert_eq!(a.rollouts, b.rollouts);
        }
    }
}
