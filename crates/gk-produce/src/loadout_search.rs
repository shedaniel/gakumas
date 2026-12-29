//! Offline **loadout search** over the player's inventory (`produce_sim --search-loadout`).
//!
//! The CLI default races a bounded shortlist of complete formations (loadout_fast.rs).
//! In the original slow search, candidates are the inventory's support cards and memories that pass the hard plan filter
//! ([`plan_allows`]). Slots are filled by CRN-paired forward selection (each step races every
//! remaining candidate with successive halving on shared seeds and keeps the best), then
//! single-swap rounds race every neighbour of the incumbent. A memory take and a swap are only
//! accepted after the race's pick is re-raced against the incumbent on **fresh held-out seeds**
//! (the race's own seeds are the ones it was selected on, so its gain is biased upward). The winner and the current preset are then scored on fresh seeds
//! with the full simulator, and a card-acquisition table (what the produce offers on its own,
//! with the winner's support cards and no memory cards) justifies the memory choice.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use web_time::Instant;

use gk_exam::{BattlePolicyMode, DistillModel, PlanWeights, quantile_sorted};
use serde::{Deserialize, Serialize};

use crate::loadout::{
    AccountBonus, Inventory, LoadoutCatalogs, LoadoutSpec, MEMORY_SLOTS, OWN_SUPPORT_SLOTS,
    OwnedMemory, OwnedSupport, build_loadout_with_account, plan_allows,
    resolve_memory, resolve_support,
};
use crate::pick::ProduceError;
use crate::sim::{ProduceRunResult, ProduceSimConfig, ProduceSimEnv, SupportLoadout, simulate_produce_run};

#[path = "loadout_fast.rs"]
mod fast;

/// Search knobs.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct SearchOptions {
    /// Seeds per candidate in the first racing rung (the next rungs ×3 each).
    pub first_rung_runs: usize,
    /// Racing rungs (keep the top third after each).
    pub rungs: usize,
    /// Single-swap refinement rounds after forward selection.
    pub swap_rounds: usize,
    /// Accept a swap only when its paired gain on `confirm_runs` fresh seeds is > `z × SE`
    /// (one test per round on unselected seeds: 1.645 = one-sided 5 %).
    pub z_accept: f64,
    /// Take a memory only when its paired gain over the empty slot on fresh seeds is
    /// > `z_take × SE` (0: the unbiased estimate must be positive).
    pub z_take: f64,
    /// Fresh held-out seeds per confirmation (memory take or swap), never reused.
    pub confirm_runs: usize,
    /// Runs for the final winner-vs-preset comparison and the acquisition table.
    pub final_runs: usize,
    /// Seeds used by the search start here; the final comparison uses fresh seeds after them.
    pub seed0: u64,
    /// Worker threads (0 = all CPUs).
    pub workers: usize,
    /// Coupled deals per pick decision during the search (the final runs use the config's).
    pub search_deals: usize,
    /// Optional rental support card (the game's sixth, rental-only slot), always equipped.
    pub rental: Option<OwnedSupport>,
    /// Account-wide / idol-training bonuses applied to every candidate loadout.
    pub account_bonus: AccountBonus,
}

impl Default for SearchOptions {
    fn default() -> Self {
        Self {
            // POLICY[LOADOUT-04] Default race, holdout and acceptance settings.
            first_rung_runs: 6,
            rungs: 3,
            swap_rounds: 1,
            z_accept: 1.645,
            z_take: 0.0,
            confirm_runs: 48,
            final_runs: 64,
            seed0: 1_000,
            workers: 0,
            search_deals: 2,
            rental: None,
            account_bonus: AccountBonus::default(),
        }
    }
}

/// An inventory entry left out of the search, and why.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Rejected {
    pub kind: String,
    pub label: String,
    pub reason: String,
}

/// Plan-legal, resolved inventory.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Candidates {
    pub supports: Vec<OwnedSupport>,
    pub memories: Vec<OwnedMemory>,
    pub rejected: Vec<Rejected>,
    pub supports_total: usize,
    pub memories_total: usize,
}

fn memory_signature(m: &OwnedMemory) -> String {
    let card = m
        .card
        .as_ref()
        .map(|c| format!("{}|{:?}|{}", c.name, c.custom_picks, c.after_midterm))
        .unwrap_or_default();
    let mut ab = m.abilities.clone();
    ab.sort();
    format!("{card}#{}", ab.join(","))
}

/// Resolve the inventory and keep only entries an idol of `plan` may equip. Wrong-plan,
/// unresolvable, duplicate and effect-less entries go to `rejected` with the reason.
pub fn candidates(
    env: &ProduceSimEnv,
    cats: &LoadoutCatalogs,
    inv: &Inventory,
    plan: &str,
) -> Candidates {
    let mut out = Candidates {
        supports_total: inv.supports.supports.len(),
        memories_total: inv.memories.memories.len(),
        ..Default::default()
    };
    let mut best: BTreeMap<String, OwnedSupport> = BTreeMap::new();
    for s in &inv.supports.supports {
        let label = s
            .name
            .clone()
            .or_else(|| s.id.clone())
            .unwrap_or_else(|| "?".to_string());
        let Some(o) = resolve_support(cats, s) else {
            out.rejected.push(Rejected {
                kind: "support".into(),
                label,
                reason: "not in supports.json".into(),
            });
            continue;
        };
        if !plan_allows(plan, &o.plan) {
            out.rejected.push(Rejected {
                kind: "support".into(),
                label: format!("{} {}", o.id, o.name),
                reason: format!("plan {} ≠ {plan}", o.plan),
            });
            continue;
        }
        // POLICY[LOADOUT-02] Keep the highest-level representative per support ID.
        match best.get(&o.id) {
            Some(cur) if cur.level >= o.level => out.rejected.push(Rejected {
                kind: "support".into(),
                label: format!("{} {} Lv{}", o.id, o.name, o.level),
                reason: "duplicate (a higher-level copy is kept)".into(),
            }),
            _ => {
                if let Some(prev) = best.insert(o.id.clone(), o) {
                    out.rejected.push(Rejected {
                        kind: "support".into(),
                        label: format!("{} {} Lv{}", prev.id, prev.name, prev.level),
                        reason: "duplicate (a higher-level copy is kept)".into(),
                    });
                }
            }
        }
    }
    out.supports = best.into_values().collect();

    let mut seen: BTreeMap<String, u32> = BTreeMap::new();
    for (i, m) in inv.memories.memories.iter().enumerate() {
        let label = format!(
            "memory #{} {}",
            m.idx.unwrap_or(i as u32),
            m.idol_name.as_deref().unwrap_or("")
        );
        let Some(o) = resolve_memory(
            cats,
            env.customs.as_ref(),
            &env.cards,
            &env.master.idols,
            m,
            i as u32,
        )
        else {
            out.rejected.push(Rejected {
                kind: "memory".into(),
                label,
                reason: "plan unknown (no plan and no known idol card)".into(),
            });
            continue;
        };
        let label = format!(
            "memory #{} {}",
            o.idx,
            o.idol_name.as_deref().unwrap_or("")
        );
        if !plan_allows(plan, &o.plan) {
            out.rejected.push(Rejected {
                kind: "memory".into(),
                label,
                reason: format!("plan {} ≠ {plan}", o.plan),
            });
            continue;
        }
        if let Some(c) = &o.card {
            let card_plan = env.cards.get(&c.name).map(|x| x.plan.as_str()).unwrap_or("");
            if !plan_allows(plan, card_plan) {
                out.rejected.push(Rejected {
                    kind: "memory".into(),
                    label,
                    reason: format!("card {} is {card_plan}", c.name),
                });
                continue;
            }
        }
        if o.card.is_none() && o.abilities.is_empty() {
            out.rejected.push(Rejected {
                kind: "memory".into(),
                label,
                reason: "no card and no resolved ability".into(),
            });
            continue;
        }
        // POLICY[LOADOUT-02] Collapse memories with matching modeled effects.
        let sig = memory_signature(&o);
        if let Some(&kept) = seen.get(&sig) {
            out.rejected.push(Rejected {
                kind: "memory".into(),
                label,
                reason: format!("same card and abilities as memory #{kept}"),
            });
            continue;
        }
        seen.insert(sig, o.idx);
        out.memories.push(o);
    }
    out
}

impl Candidates {
    // Reserve the sixth slot before either search enumerates picks or swaps. An
    // owned copy can be a different level and must never displace the rental.
    fn reserve_rental(&mut self, rental: Option<&OwnedSupport>) {
        if let Some(r) = rental {
            if let Some(i) = self.supports.iter().position(|s| s.id == r.id) {
                let own = self.supports.remove(i);
                self.rejected.push(Rejected {
                    kind: "support".into(),
                    label: format!("{} {} Lv{}", own.id, own.name, own.level),
                    reason: "already equipped as rental".into(),
                });
            }
        }
    }

    fn spec(&self, combo: &Combo, rental: Option<&OwnedSupport>) -> LoadoutSpec {
        LoadoutSpec {
            supports: combo.sup.iter().map(|&i| &self.supports[i]).chain(rental).cloned().collect(),
            memories: combo.mem.iter().map(|&i| self.memories[i].clone()).collect(),
        }
    }

    /// Build a saved formation in the supplied slot order, using the same
    /// rental as the search. build_loadout rejects duplicate support IDs.
    pub fn comparison_loadout(
        &self,
        cats: &LoadoutCatalogs,
        plan: &str,
        ids: &[String],
        indices: &[u32],
        rental: Option<&OwnedSupport>,
    ) -> Result<SupportLoadout, ProduceError> {
        self.comparison_loadout_with_account(cats, plan, ids, indices, rental, AccountBonus::default())
    }

    /// Build a saved formation with an explicit [`AccountBonus`].
    pub fn comparison_loadout_with_account(
        &self,
        cats: &LoadoutCatalogs,
        plan: &str,
        ids: &[String],
        indices: &[u32],
        rental: Option<&OwnedSupport>,
        account: AccountBonus,
    ) -> Result<SupportLoadout, ProduceError> {
        let combo = formation_indices(self, (ids, indices))?;
        build_loadout_with_account(cats, &self.spec(&combo, rental), plan, account)
    }
}

/// A formation as candidate indices (sorted).
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Default, Serialize, Deserialize)]
pub struct Combo {
    pub sup: Vec<usize>,
    pub mem: Vec<usize>,
}

impl Combo {
    fn with_sup(&self, add: usize) -> Self {
        let mut c = self.clone();
        c.sup.push(add);
        c.sup.sort_unstable();
        c
    }
    fn with_mem(&self, add: usize) -> Self {
        let mut c = self.clone();
        c.mem.push(add);
        c.mem.sort_unstable();
        c
    }
}

/// Run `jobs` (loadout, seed) in parallel; returns the results in job order.
pub fn run_jobs(
    env: &ProduceSimEnv,
    base: &ProduceSimConfig,
    model: Option<&DistillModel>,
    jobs: &[(Arc<SupportLoadout>, u64)],
    workers: usize,
) -> Result<Vec<ProduceRunResult>, ProduceError> {
    let n = jobs.len();
    if n == 0 {
        return Ok(Vec::new());
    }
    let avail = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(1);
    let w = gk_exam::clamp_workers(if workers == 0 { avail } else { workers }).min(n);
    if w <= 1 {
        return jobs
            .iter()
            .map(|(lo, seed)| {
                let mut cfg = base.clone();
                cfg.support = Some((**lo).clone());
                cfg.inner_workers = 1;
                cfg.record_trace = false;
                simulate_produce_run(env, &cfg, model, *seed)
            })
            .collect();
    }
    let next = AtomicUsize::new(0);
    let slots: Mutex<Vec<Option<Result<ProduceRunResult, ProduceError>>>> =
        Mutex::new((0..n).map(|_| None).collect());
    std::thread::scope(|scope| {
        for _ in 0..w {
            scope.spawn(|| {
                loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= n {
                        break;
                    }
                    let (lo, seed) = &jobs[i];
                    let mut cfg = base.clone();
                    cfg.support = Some((**lo).clone());
                    cfg.inner_workers = 1;
                    cfg.record_trace = false;
                    let r = simulate_produce_run(env, &cfg, model, *seed);
                    slots.lock().unwrap()[i] = Some(r);
                }
            });
        }
    });
    slots
        .into_inner()
        .unwrap()
        .into_iter()
        .map(|r| r.expect("every job ran"))
        .collect()
}

/// Mean / spread of 評価値 over a set of runs.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct EvalStats {
    pub runs: usize,
    pub mean: f64,
    pub se: f64,
    pub p10: f64,
    pub p50: f64,
    pub p90: f64,
    pub midterm_pass: f64,
    pub final_pass: f64,
    pub mean_stats: [f64; 3],
    pub mean_stat_sum: f64,
    pub mean_midterm_score: f64,
    pub mean_final_score: f64,
    pub mean_deck_size: f64,
}

pub fn eval_stats(rs: &[ProduceRunResult]) -> EvalStats {
    let n = rs.len();
    if n == 0 {
        return EvalStats::default();
    }
    let mut ev: Vec<f64> = rs.iter().map(|r| r.eval_score as f64).collect();
    let mean = ev.iter().sum::<f64>() / n as f64;
    let var = if n > 1 {
        ev.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (n - 1) as f64
    } else {
        0.0
    };
    ev.sort_by(|a, b| a.total_cmp(b));
    let mut st = [0.0; 3];
    for r in rs {
        for i in 0..3 {
            st[i] += r.stats[i] as f64 / n as f64;
        }
    }
    EvalStats {
        runs: n,
        mean,
        se: (var / n as f64).sqrt(),
        p10: quantile_sorted(&ev, 0.1),
        p50: quantile_sorted(&ev, 0.5),
        p90: quantile_sorted(&ev, 0.9),
        midterm_pass: rs.iter().filter(|r| (1..=3).contains(&r.midterm_rank)).count() as f64 / n as f64,
        final_pass: rs
            .iter()
            .filter(|r| r.failed_week.is_none() && (1..=3).contains(&r.final_rank))
            .count() as f64
            / n as f64,
        mean_stats: st,
        mean_stat_sum: st.iter().sum(),
        mean_midterm_score: rs.iter().map(|r| r.midterm_score as f64).sum::<f64>() / n as f64,
        mean_final_score: rs.iter().map(|r| r.final_score as f64).sum::<f64>() / n as f64,
        mean_deck_size: rs.iter().map(|r| r.deck_size as f64).sum::<f64>() / n as f64,
    }
}

/// Paired difference `a − b` on the same seeds.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct PairedDelta {
    pub runs: usize,
    pub mean: f64,
    pub se: f64,
    pub wins: usize,
    pub ties: usize,
    pub losses: usize,
}

pub fn paired_delta(a: &[f64], b: &[f64]) -> PairedDelta {
    let d: Vec<f64> = a.iter().zip(b).map(|(x, y)| x - y).collect();
    let n = d.len();
    if n == 0 {
        return PairedDelta::default();
    }
    let mean = d.iter().sum::<f64>() / n as f64;
    let var = if n > 1 {
        d.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (n - 1) as f64
    } else {
        0.0
    };
    PairedDelta {
        runs: n,
        mean,
        se: (var / n as f64).sqrt(),
        wins: d.iter().filter(|&&x| x > 0.0).count(),
        ties: d.iter().filter(|&&x| x == 0.0).count(),
        losses: d.iter().filter(|&&x| x < 0.0).count(),
    }
}

/// One racing step's outcome (forward selection or a swap round).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StepLog {
    pub step: String,
    pub candidates: usize,
    /// Top candidates: label, paired gain vs the incumbent, its SE, seeds used.
    pub top: Vec<(String, f64, f64, usize)>,
    pub chosen: Option<String>,
    /// The race's pick re-raced against the incumbent on fresh seeds (memory takes and swaps):
    /// the chosen one's, else the last tried.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub confirm: Option<PairedDelta>,
    /// Every held-out confirmation of this step (label, paired gain), in the order tried.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub confirms: Vec<(String, PairedDelta)>,
}

// POLICY[LOADOUT-03] Limit fresh-seed trials for each memory slot.
/// A memory slot tries the race's top candidates (last rung order) on held-out seeds until one
/// has a positive gain; with none of these, the slot and the rest stay empty.
pub const MEMORY_CONFIRM_TRIES: usize = 3;

struct Search<'a> {
    env: &'a ProduceSimEnv,
    cats: &'a LoadoutCatalogs,
    cands: &'a Candidates,
    plan: String,
    base: ProduceSimConfig,
    model: Option<&'a DistillModel>,
    opts: SearchOptions,
    cache: HashMap<(Combo, u64), f64>,
    loadouts: HashMap<Combo, Arc<SupportLoadout>>,
    runs: usize,
    /// Confirmations done so far (each takes its own block of held-out seeds).
    confirms: u64,
}

/// First held-out seed (offset from `seed0`): far past the race and final seeds.
const HOLDOUT_OFFSET: u64 = 1_000_000;

impl<'a> Search<'a> {
    fn spec(&self, c: &Combo) -> LoadoutSpec {
        self.cands.spec(c, self.opts.rental.as_ref())
    }

    fn loadout(&mut self, c: &Combo) -> Result<Arc<SupportLoadout>, ProduceError> {
        if let Some(l) = self.loadouts.get(c) {
            return Ok(l.clone());
        }
        let l = Arc::new(build_loadout_with_account(
            self.cats,
            &self.spec(c),
            &self.plan,
            self.opts.account_bonus,
        )?);
        self.loadouts.insert(c.clone(), l.clone());
        Ok(l)
    }

    fn label(&self, c: &Combo, changed: Option<(bool, usize)>) -> String {
        match changed {
            Some((true, i)) => {
                let s = &self.cands.supports[i];
                format!("support {} {} Lv{}", s.id, s.name, s.level)
            }
            Some((false, i)) => {
                let m = &self.cands.memories[i];
                format!(
                    "memory #{} {}",
                    m.idx,
                    m.card.as_ref().map(|c| c.name.as_str()).unwrap_or("(no card)")
                )
            }
            None => format!("{:?}", c),
        }
    }

    /// Evaluate every combo on `seeds` (cached), return per-combo score vectors.
    fn eval(&mut self, combos: &[Combo], seeds: &[u64]) -> Result<Vec<Vec<f64>>, ProduceError> {
        let mut jobs = Vec::new();
        let mut keys = Vec::new();
        for c in combos {
            for &s in seeds {
                let key = (c.clone(), s);
                if !self.cache.contains_key(&key) && !keys.contains(&key) {
                    jobs.push((self.loadout(c)?, s));
                    keys.push(key);
                }
            }
        }
        let mut cfg = self.base.clone();
        cfg.deals = self.opts.search_deals.max(1);
        let res = run_jobs(self.env, &cfg, self.model, &jobs, self.opts.workers)?;
        self.runs += res.len();
        for (k, r) in keys.into_iter().zip(res) {
            self.cache.insert(k, r.eval_score as f64);
        }
        Ok(combos
            .iter()
            .map(|c| seeds.iter().map(|&s| self.cache[&(c.clone(), s)]).collect())
            .collect())
    }

    /// Successive halving (keep the top third per rung) of `cands` against `incumbent`.
    /// Returns (best index, paired delta at the last rung, top list).
    fn race(
        &mut self,
        incumbent: &Combo,
        cands: &[(Combo, String)],
    ) -> Result<Option<(Vec<usize>, PairedDelta, Vec<(String, f64, f64, usize)>)>, ProduceError> {
        if cands.is_empty() {
            return Ok(None);
        }
        let mut alive: Vec<usize> = (0..cands.len()).collect();
        let mut r = self.opts.first_rung_runs.max(2);
        let mut last: Vec<(usize, PairedDelta)> = Vec::new();
        for rung in 0..self.opts.rungs.max(1) {
            let seeds: Vec<u64> = (0..r as u64).map(|i| self.opts.seed0 + i).collect();
            let mut combos: Vec<Combo> = alive.iter().map(|&i| cands[i].0.clone()).collect();
            combos.push(incumbent.clone());
            let scores = self.eval(&combos, &seeds)?;
            let base = scores.last().cloned().unwrap_or_default();
            let mut ranked: Vec<(usize, PairedDelta)> = alive
                .iter()
                .enumerate()
                .map(|(k, &i)| (i, paired_delta(&scores[k], &base)))
                .collect();
            ranked.sort_by(|a, b| b.1.mean.total_cmp(&a.1.mean));
            last = ranked.clone();
            // The last rung always runs, even for a lone survivor: its delta decides acceptance.
            if rung + 1 == self.opts.rungs.max(1) {
                break;
            }
            // POLICY[LOADOUT-04] Eliminate two thirds before tripling the sample count.
            let keep = ranked.len().div_ceil(3).max(1);
            alive = ranked.iter().take(keep).map(|x| x.0).collect();
            r *= 3;
        }
        let top = last
            .iter()
            .take(5)
            .map(|(i, d)| (cands[*i].1.clone(), d.mean, d.se, d.runs))
            .collect();
        let ranked: Vec<usize> = last.iter().map(|(i, _)| *i).collect();
        Ok(last.first().map(|(_, d)| (ranked, d.clone(), top)))
    }

    /// Paired `cand − incumbent` on a fresh block of `confirm_runs` held-out seeds.
    fn confirm(&mut self, incumbent: &Combo, cand: &Combo) -> Result<PairedDelta, ProduceError> {
        let n = self.opts.confirm_runs.max(2) as u64;
        let start = self.opts.seed0 + HOLDOUT_OFFSET + self.confirms * n;
        self.confirms += 1;
        let seeds: Vec<u64> = (start..start + n).collect();
        let scores = self.eval(&[cand.clone(), incumbent.clone()], &seeds)?;
        Ok(paired_delta(&scores[0], &scores[1]))
    }
}

/// Card availability under a loadout: per card, the fraction of runs in which it was offered /
/// acquired by each week.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AcquisitionRow {
    pub card: String,
    /// In the random offer pools (support-event and idol-own cards are not).
    pub offer_pool: bool,
    /// 「レッスン中1回」 (once per battle).
    pub once: bool,
    pub rarity: String,
    /// Week → P(offered by then).
    pub p_offered: BTreeMap<u32, f64>,
    /// Week → P(in the deck by then; upgraded or not).
    pub p_acquired: BTreeMap<u32, f64>,
    /// P(the `+` version is in the deck by the last week).
    pub p_acquired_upgraded: f64,
    /// Memory candidates carrying this card (idx).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub memory_candidates: Vec<u32>,
    #[serde(default)]
    pub in_winner_memories: bool,
}

/// Build the acquisition table from runs without memory cards.
pub fn acquisition_table(
    env: &ProduceSimEnv,
    runs: &[ProduceRunResult],
    weeks: &[u32],
    cards: &BTreeSet<String>,
) -> Vec<AcquisitionRow> {
    let n = runs.len().max(1) as f64;
    let mut out = Vec::new();
    for card in cards {
        let mut p_off = BTreeMap::new();
        let mut p_acq = BTreeMap::new();
        for &w in weeks {
            let off = runs
                .iter()
                .filter(|r| r.offers.iter().any(|o| &o.card == card && o.week <= w))
                .count() as f64;
            let acq = runs
                .iter()
                .filter(|r| r.acquisitions.iter().any(|a| &a.card == card && a.week <= w))
                .count() as f64;
            p_off.insert(w, off / n);
            p_acq.insert(w, acq / n);
        }
        let up = runs
            .iter()
            .filter(|r| r.acquisitions.iter().any(|a| &a.card == card && a.upgraded))
            .count() as f64;
        let c = env.cards.get(card.as_str());
        out.push(AcquisitionRow {
            card: card.clone(),
            offer_pool: env.offer_pool.as_ref().is_none_or(|p| p.contains(card)),
            once: c.is_some_and(|c| c.once),
            rarity: c.map(|c| c.rarity.clone()).unwrap_or_default(),
            p_offered: p_off,
            p_acquired: p_acq,
            p_acquired_upgraded: up / n,
            memory_candidates: Vec::new(),
            in_winner_memories: false,
        });
    }
    out
}

/// Checks against what human players field (docs/research/hiro-produce.md): a センス formation
/// usually has 2 main-stat + 1 sub-stat SP-rate cards, and memories with customised
/// 国民的アイドル, 至高のエンタメ, シュプレヒコール, 仕切り直し. Reported, not enforced.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Sanity {
    /// Winner support cards with an SP-rate skill for Vo / Da / Vi (an all-stat one counts in each).
    pub sp_rate_cards: [usize; 3],
    /// Winner SP lesson rate bonus per stat (percentage points).
    pub sp_rate_pct: [f64; 3],
    /// Human-typical memory cards: (card, among candidates, in the winner).
    pub human_memory_cards: Vec<(String, bool, bool)>,
}

/// The search's JSON report (`produce_sim --search-loadout`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SearchReport {
    pub idol: String,
    pub idol_id: String,
    pub plan: String,
    /// The saved formation the picker fills (the agent only edits slot 20).
    pub preset_slot: u32,
    pub supports: Vec<OwnedSupport>,
    pub rental_support: Option<OwnedSupport>,
    pub memories: Vec<OwnedMemory>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_weights: Option<PlanWeights>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub battle_policy: Option<BattlePolicyMode>,
    pub expected: EvalStats,
    pub preset_label: String,
    pub preset_expected: EvalStats,
    pub delta_vs_preset: PairedDelta,
    /// Swaps accepted after forward selection (empty: the winner is the forward pick).
    pub swaps: Vec<String>,
    /// The forward-selection formation (before swaps) on the same fresh seeds.
    pub pre_swap_expected: EvalStats,
    /// Winner − pre-swap formation (all zero when no swap was accepted).
    pub delta_vs_pre_swap: PairedDelta,
    /// Pre-swap formation − preset.
    pub pre_swap_delta_vs_preset: PairedDelta,
    pub steps: Vec<StepLog>,
    pub acquisition_weeks: Vec<u32>,
    /// Without memory cards (winner's support cards and memory abilities kept).
    pub acquisition: Vec<AcquisitionRow>,
    pub candidates: Candidates,
    pub sanity: Sanity,
    /// Effects of the winner the simulator does not model.
    pub unmodeled: Vec<String>,
    pub search_runs: usize,
    pub final_runs: usize,
    pub elapsed_secs: f64,
    pub options: SearchOptions,
}

/// Search the best formation for `base.idol` from `inv`, compare it with `preset`.
pub fn search_loadout(
    env: &ProduceSimEnv,
    inv: &Inventory,
    base: &ProduceSimConfig,
    model: Option<&DistillModel>,
    preset: (String, SupportLoadout),
    opts: SearchOptions,
) -> Result<SearchReport, ProduceError> {
    search_impl(env, inv, base, model, preset, opts, false)
}

/// Bounded whole-formation race with a lower battle budget before final evaluation.
pub fn fast_search_loadout(
    env: &ProduceSimEnv,
    inv: &Inventory,
    base: &ProduceSimConfig,
    model: Option<&DistillModel>,
    preset: (String, SupportLoadout),
    opts: SearchOptions,
) -> Result<SearchReport, ProduceError> {
    search_impl(env, inv, base, model, preset, opts, true)
}

fn search_impl(
    env: &ProduceSimEnv,
    inv: &Inventory,
    base: &ProduceSimConfig,
    model: Option<&DistillModel>,
    preset: (String, SupportLoadout),
    opts: SearchOptions,
    fast: bool,
) -> Result<SearchReport, ProduceError> {
    let t0 = Instant::now();
    let mut opts = opts;
    if fast {
        // POLICY[LOADOUT-04] Fast search skips swaps and holdout confirmation of individual changes.
        opts.swap_rounds = 0;
        opts.confirm_runs = 0;
    }
    let cats = env.catalogs.as_ref().ok_or_else(|| {
        ProduceError::InvalidConfig(
            "supports.json / memories.json missing under the master dir (rerun tools/exam/masterdata.py)"
                .into(),
        )
    })?;
    let info = env
        .master
        .idol_plan(&base.idol)
        .ok_or_else(|| ProduceError::InvalidConfig(format!("unknown idol `{}`", base.idol)))?;
    let plan = info.plan.clone();
    if let Some(r) = &opts.rental {
        if !plan_allows(&plan, &r.plan) {
            return Err(ProduceError::InvalidConfig(format!(
                "rental {} {} is {} (idol plan {plan})",
                r.id, r.name, r.plan
            )));
        }
    }
    let mut cands = candidates(env, cats, inv, &plan);
    cands.reserve_rental(opts.rental.as_ref());
    let mut s = Search {
        env,
        cats,
        cands: &cands,
        plan: plan.clone(),
        base: base.clone(),
        model,
        opts: opts.clone(),
        cache: HashMap::new(),
        loadouts: HashMap::new(),
        runs: 0,
        confirms: 0,
    };
    let mut steps = Vec::new();
    let (mut cur, n_sup, n_mem) = if fast {
        // POLICY[LOADOUT-04] Cap battle effort during the fast race.
        s.base.exam_rollouts = Some(base.exam_rollouts.unwrap_or(24).min(24));
        s.base.lesson_rollouts = Some(base.lesson_rollouts.unwrap_or(8).min(8));
        let (winner, fast_steps) = s.fast_race(info)?;
        steps.extend(fast_steps);
        (winner, 0, 0)
    } else {
        (Combo::default(), OWN_SUPPORT_SLOTS.min(cands.supports.len()), MEMORY_SLOTS.min(cands.memories.len()))
    };

    // Forward selection: supports first (their stats set the context memories are judged in).
    // POLICY[LOADOUT-03] Set the support context before valuing memories.
    for k in 0..n_sup {
        let pool: Vec<(Combo, String)> = (0..cands.supports.len())
            .filter(|i| !cur.sup.contains(i))
            .map(|i| (cur.with_sup(i), s.label(&cur, Some((true, i)))))
            .collect();
        let Some((ranked, _d, top)) = s.race(&cur, &pool)? else {
            break;
        };
        let bi = ranked[0];
        let chosen = pool[bi].1.clone();
        cur = pool[bi].0.clone();
        steps.push(StepLog {
            step: format!("support slot {}", k + 1),
            candidates: pool.len(),
            top,
            chosen: Some(chosen),
            confirm: None,
            confirms: Vec::new(),
        });
    }
    for k in 0..n_mem {
        let pool: Vec<(Combo, String)> = (0..cands.memories.len())
            .filter(|i| !cur.mem.contains(i))
            .map(|i| (cur.with_mem(i), s.label(&cur, Some((false, i)))))
            .collect();
        let Some((ranked, _d, top)) = s.race(&cur, &pool)? else {
            break;
        };
        // The race's gain is measured on the seeds it was picked on (biased upward); the take is
        // decided on fresh seeds, where the paired gain over the empty slot is unbiased. A refused
        // pick hands over to the race's next best (a memory can hurt where another helps).
        let mut confirms = Vec::new();
        let mut taken = None;
        for &bi in ranked.iter().take(MEMORY_CONFIRM_TRIES) {
            let c = s.confirm(&cur, &pool[bi].0)?;
            let ok = c.mean > opts.z_take * c.se;
            confirms.push((pool[bi].1.clone(), c));
            if ok {
                taken = Some(bi);
                break;
            }
        }
        steps.push(StepLog {
            step: format!("memory slot {}", k + 1),
            candidates: pool.len(),
            top,
            chosen: taken.map(|bi| pool[bi].1.clone()),
            confirm: confirms.last().map(|x| x.1.clone()),
            confirms,
        });
        let Some(bi) = taken else {
            break;
        };
        cur = pool[bi].0.clone();
    }

    // Single-swap refinement.
    let pre_swap = cur.clone();
    let mut swaps: Vec<String> = Vec::new();
    // POLICY[LOADOUT-03] Refine one slot at a time.
    for round in 0..opts.swap_rounds {
        let mut pool: Vec<(Combo, String)> = Vec::new();
        for (slot, &old) in cur.sup.iter().enumerate() {
            for i in 0..cands.supports.len() {
                if cur.sup.contains(&i) {
                    continue;
                }
                let mut c = cur.clone();
                c.sup[slot] = i;
                c.sup.sort_unstable();
                pool.push((
                    c,
                    format!("{} → {}", s.label(&cur, Some((true, old))), s.label(&cur, Some((true, i)))),
                ));
            }
        }
        for (slot, &old) in cur.mem.iter().enumerate() {
            for i in 0..cands.memories.len() {
                if cur.mem.contains(&i) {
                    continue;
                }
                let mut c = cur.clone();
                c.mem[slot] = i;
                c.mem.sort_unstable();
                pool.push((
                    c,
                    format!("{} → {}", s.label(&cur, Some((false, old))), s.label(&cur, Some((false, i)))),
                ));
            }
        }
        let Some((ranked, d, top)) = s.race(&cur, &pool)? else {
            break;
        };
        let bi = ranked[0];
        // The best of ~60 neighbours on the seeds it was picked on looks better than the
        // incumbent almost always, even when nothing is: re-race it on fresh seeds and accept
        // only a one-sided z_accept (1.645, 5 %) gain there.
        let c = if d.mean > 0.0 { Some(s.confirm(&cur, &pool[bi].0)?) } else { None };
        let accept = c.as_ref().is_some_and(|c| c.mean > opts.z_accept * c.se && c.mean > 0.0);
        steps.push(StepLog {
            step: format!("swap round {}", round + 1),
            candidates: pool.len(),
            top,
            chosen: accept.then(|| pool[bi].1.clone()),
            confirms: c.iter().map(|c| (pool[bi].1.clone(), c.clone())).collect(),
            confirm: c,
        });
        if !accept {
            break;
        }
        swaps.push(pool[bi].1.clone());
        cur = pool[bi].0.clone();
    }

    // Final: winner vs preset on fresh seeds at full deals; acquisition runs without memory cards.
    let search_seeds = opts.first_rung_runs.max(2) * 3usize.pow(opts.rungs.max(1) as u32 - 1);
    // Keep the fast test set separate from the published slow search's test set too.
    let fseed = opts.seed0 + search_seeds as u64 + if fast { 100_000 } else { 10_000 };
    let seeds: Vec<u64> = (0..opts.final_runs.max(2) as u64).map(|i| fseed + i).collect();
    let winner = s.loadout(&cur)?;
    let pre_lo = s.loadout(&pre_swap)?;
    let swapped = pre_swap != cur;
    let mut no_cards = (*winner).clone();
    no_cards.memory_cards.clear();
    no_cards.memory_cards_after_midterm.clear();
    no_cards.memory_customs.clear();
    let preset_lo = Arc::new(preset.1.clone());
    let no_cards = Arc::new(no_cards);
    let mut jobs = Vec::new();
    let mut finals = vec![&winner, &preset_lo, &no_cards];
    if swapped {
        finals.push(&pre_lo);
    }
    for lo in finals {
        for &sd in &seeds {
            jobs.push((lo.clone(), sd));
        }
    }
    let res = run_jobs(env, base, model, &jobs, opts.workers)?;
    let n = seeds.len();
    let (w_runs, rest) = res.split_at(n);
    let (p_runs, rest) = rest.split_at(n);
    let (nc_runs, pre_runs) = rest.split_at(n);
    let pre_runs = if swapped { pre_runs } else { w_runs };
    let w_ev: Vec<f64> = w_runs.iter().map(|r| r.eval_score as f64).collect();
    let p_ev: Vec<f64> = p_runs.iter().map(|r| r.eval_score as f64).collect();
    let pre_ev: Vec<f64> = pre_runs.iter().map(|r| r.eval_score as f64).collect();

    // Acquisition table: every candidate memory card, the winner's support-event cards and the
    // most-offered cards.
    let spec = s.spec(&cur);
    let mut cards: BTreeSet<String> = BTreeSet::new();
    let mut mem_by_card: BTreeMap<String, Vec<u32>> = BTreeMap::new();
    for m in &cands.memories {
        if let Some(c) = &m.card {
            let b = c.name.trim_end_matches('+').to_string();
            cards.insert(b.clone());
            mem_by_card.entry(b).or_default().push(m.idx);
        }
    }
    for e in &winner.events {
        for eff in &e.effects {
            if let crate::loadout::EventEffect::Card { name } = eff {
                cards.insert(name.trim_end_matches('+').to_string());
            }
        }
    }
    let mut offered: BTreeMap<String, usize> = BTreeMap::new();
    for r in nc_runs {
        let set: BTreeSet<&String> = r.offers.iter().map(|o| &o.card).collect();
        for c in set {
            *offered.entry(c.clone()).or_default() += 1;
        }
    }
    let mut most: Vec<(String, usize)> = offered.into_iter().collect();
    most.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    for (c, _) in most.into_iter().take(12) {
        cards.insert(c);
    }
    let weeks = vec![4, 7, 9, 12, 14, 16, 17];
    let winner_cards: BTreeSet<String> = spec
        .memories
        .iter()
        .filter_map(|m| m.card.as_ref().map(|c| c.name.trim_end_matches('+').to_string()))
        .collect();
    let mut acquisition = acquisition_table(env, nc_runs, &weeks, &cards);
    for row in &mut acquisition {
        row.memory_candidates = mem_by_card.get(&row.card).cloned().unwrap_or_default();
        row.in_winner_memories = winner_cards.contains(&row.card);
    }
    acquisition.sort_by(|a, b| {
        b.in_winner_memories
            .cmp(&a.in_winner_memories)
            .then(a.memory_candidates.is_empty().cmp(&b.memory_candidates.is_empty()))
            .then(a.card.cmp(&b.card))
    });

    let mut sanity = Sanity::default();
    for sup in &spec.supports {
        if let Some(m) = cats.supports.get(&sup.id) {
            let mut hit = [false; 3];
            for sk in &m.skills {
                if let Some(lv) = sk.level_for(sup.level) {
                    let k = lv.effect.kind.as_str();
                    if k == "LessonSpChangeRatePermilAddition" {
                        hit = [true; 3];
                    } else if k.starts_with("Lesson") && k.ends_with("SpChangeRatePermilAddition") {
                        for (i, p) in ["LessonVocal", "LessonDance", "LessonVisual"].iter().enumerate() {
                            if k.starts_with(p) {
                                hit[i] = true;
                            }
                        }
                    }
                }
            }
            for i in 0..3 {
                sanity.sp_rate_cards[i] += hit[i] as usize;
            }
        }
    }
    if let Some(m) = winner.sp_rate_by_stat {
        sanity.sp_rate_pct = m.as_array();
    }
    for c in ["国民的アイドル", "至高のエンタメ", "シュプレヒコール", "仕切り直し"] {
        let has = |ms: &[OwnedMemory]| {
            ms.iter().any(|m| m.card.as_ref().is_some_and(|x| x.name.trim_end_matches('+') == c))
        };
        sanity
            .human_memory_cards
            .push((c.to_string(), has(&cands.memories), has(&spec.memories)));
    }
    let mut unmodeled = winner.notes.clone();
    unmodeled.sort();
    unmodeled.dedup();
    let mut supports = spec.supports.clone();
    if let Some(r) = &opts.rental {
        supports.retain(|x| x.id != r.id);
    }
    Ok(SearchReport {
        idol: info.full_name.clone(),
        idol_id: info.id.clone(),
        plan,
        preset_slot: 20,
        supports,
        rental_support: opts.rental.clone(),
        memories: spec.memories,
        plan_weights: base.plan_weights,
        battle_policy: base.battle_policy,
        expected: eval_stats(w_runs),
        preset_label: preset.0,
        preset_expected: eval_stats(p_runs),
        delta_vs_preset: paired_delta(&w_ev, &p_ev),
        swaps,
        pre_swap_expected: eval_stats(pre_runs),
        delta_vs_pre_swap: paired_delta(&w_ev, &pre_ev),
        pre_swap_delta_vs_preset: paired_delta(&pre_ev, &p_ev),
        steps,
        acquisition_weeks: weeks,
        acquisition,
        candidates: cands.clone(),
        sanity,
        unmodeled,
        search_runs: s.runs,
        final_runs: res.len(),
        elapsed_secs: t0.elapsed().as_secs_f64(),
        options: opts,
    })
}

/// Look up a saved set of support IDs and memory indices under the same plan gate as search.
fn formation_indices(
    cands: &Candidates,
    base_spec: (&[String], &[u32]),
) -> Result<Combo, ProduceError> {
    if base_spec.0.len() > OWN_SUPPORT_SLOTS || base_spec.1.len() > MEMORY_SLOTS {
        return Err(ProduceError::InvalidConfig("too many owned supports or memories".into()));
    }
    let mut sup: Vec<usize> = Vec::new();
    for id in base_spec.0 {
        let i = cands.supports.iter().position(|s| &s.id == id).ok_or_else(|| {
            ProduceError::InvalidConfig(format!("support {id} is not a candidate"))
        })?;
        sup.push(i);
    }
    let mut mem: Vec<usize> = Vec::new();
    for idx in base_spec.1 {
        let i = cands.memories.iter().position(|m| m.idx == *idx).ok_or_else(|| {
            ProduceError::InvalidConfig(format!("memory #{idx} is not a candidate"))
        })?;
        if mem.contains(&i) {
            return Err(ProduceError::InvalidConfig(format!("memory #{idx} equipped twice")));
        }
        mem.push(i);
    }
    Ok(Combo { sup, mem })
}

/// One comparison of the CRN noise study.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NoiseRow {
    pub label: String,
    pub runs: usize,
    /// Mean of `variant − base` on common seeds.
    pub mean_delta: f64,
    /// SD of the per-seed `variant − base` on common seeds (what racing sees).
    pub paired_sd: f64,
    /// SD of `variant(seed + runs) − base(seed)`: the same comparison on independent seeds.
    pub unpaired_sd: f64,
}

/// CRN noise study (`produce_sim --noise-study`): how well common seeds pair `base` with
/// variants of it: Vi +1 at the start, the last support's in-battle upgrade removed (nothing
/// else changes), and `base` with its last support replaced by each of
/// up to `max_swaps` unused candidates. A low paired SD next to the unpaired one means the
/// shared seeds cancel the luck; a support change used to shift every battle's shuffle.
pub fn noise_study(
    env: &ProduceSimEnv,
    inv: &Inventory,
    base: &ProduceSimConfig,
    model: Option<&DistillModel>,
    base_spec: (&[String], &[u32]),
    runs: usize,
    max_swaps: usize,
    opts: &SearchOptions,
) -> Result<Vec<NoiseRow>, ProduceError> {
    let cats = env
        .catalogs
        .as_ref()
        .ok_or_else(|| ProduceError::InvalidConfig("supports.json / memories.json missing".into()))?;
    let info = env
        .master
        .idol_plan(&base.idol)
        .ok_or_else(|| ProduceError::InvalidConfig(format!("unknown idol `{}`", base.idol)))?;
    let mut cands = candidates(env, cats, inv, &info.plan);
    cands.reserve_rental(opts.rental.as_ref());
    let combo = formation_indices(&cands, base_spec)?;
    let sup = &combo.sup;
    let build = |combo: &Combo| {
        build_loadout_with_account(
            cats,
            &cands.spec(combo, opts.rental.as_ref()),
            &info.plan,
            opts.account_bonus,
        )
    };
    let base_lo = build(&combo)?;
    let mut variants: Vec<(String, SupportLoadout)> = Vec::new();
    let mut vi = base_lo.clone();
    vi.initial_stats.vi += 1;
    variants.push(("Vi +1".into(), vi));
    // Only the in-battle upgrade rolls change: isolates the battle RNG's pairing.
    let mut no_up = base_lo.clone();
    if let Some(u) = no_up.battle_upgrades.pop() {
        variants.push((format!("no スキルカードサポート from {}", u.source), no_up));
    }
    if let Some(&last) = sup.last() {
        for i in (0..cands.supports.len()).filter(|i| !sup.contains(i)).take(max_swaps) {
            let mut s2 = combo.clone();
            *s2.sup.last_mut().unwrap() = i;
            variants.push((
                format!(
                    "support {} → {}",
                    cands.supports[last].id, cands.supports[i].id
                ),
                build(&s2)?,
            ));
        }
    }
    let n = runs.max(2) as u64;
    let seeds: Vec<u64> = (opts.seed0..opts.seed0 + n).collect();
    let shifted: Vec<u64> = (opts.seed0 + n..opts.seed0 + 2 * n).collect();
    let mut los = vec![Arc::new(base_lo)];
    los.extend(variants.iter().map(|(_, l)| Arc::new(l.clone())));
    let mut jobs = Vec::new();
    for lo in &los {
        for &sd in seeds.iter().chain(&shifted) {
            jobs.push((lo.clone(), sd));
        }
    }
    let mut cfg = base.clone();
    cfg.deals = opts.search_deals.max(1);
    let res = run_jobs(env, &cfg, model, &jobs, opts.workers)?;
    let ev: Vec<f64> = res.iter().map(|r| r.eval_score as f64).collect();
    let block = 2 * n as usize;
    let base_ev = &ev[..n as usize];
    let base_shift = &ev[n as usize..block];
    let sd = |d: &PairedDelta| d.se * (d.runs as f64).sqrt();
    let mut out = vec![NoiseRow {
        label: "base (seed vs seed + runs)".into(),
        runs: n as usize,
        mean_delta: 0.0,
        paired_sd: 0.0,
        unpaired_sd: sd(&paired_delta(base_shift, base_ev)),
    }];
    for (k, (label, _)) in variants.iter().enumerate() {
        let v = &ev[(k + 1) * block..(k + 2) * block];
        let paired = paired_delta(&v[..n as usize], base_ev);
        let unpaired = paired_delta(&v[n as usize..], base_ev);
        out.push(NoiseRow {
            label: label.clone(),
            runs: n as usize,
            mean_delta: paired.mean,
            paired_sd: sd(&paired),
            unpaired_sd: sd(&unpaired),
        });
    }
    Ok(out)
}
