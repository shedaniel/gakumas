# Wave 46B — R&D: Deeper Battle Search Roadmap & Automatic `PlanWeights` Pre-Tuning

1. **Goal**
   Research and design (docs/R&D only, zero production code changes):
   1. A **Deeper Battle Search Roadmap** building on Wave 45B's `nested2:worlds=16,rollouts=4` (`POLICY[BATTLE-19]`) so deeper search also beats `race r=256` on **Sense (`センス`)** within `~2–8 s/battle`.
   2. A complete **`PlanWeights` audit** across `Sense`, `Logic`, and `Anomaly` (including the top concrete Sense heuristic blind spots on `Agitato`) and a reproducible **offline auto-tuner architecture** with compute-cost estimates.

2. **Commit SHA**
   Recorded in git history on branch `t3/wave-46b-search-tuning-rd`.

3. **Key Findings & Design**

### A. Deeper Battle Search Roadmap (Beating `race r=256` on Sense within `2–8 s/battle`)

#### Why Wave 45B `nested2:W1=16,R2=4` beat `race` on Logic but trailed `race r=256` on Sense
Inspecting `crates/gk-exam/src/search.rs` (`nested2_evaluate`, lines 7865–8250):
1. **Heuristic-only leaf policy (`search.rs:7956–7961`)**: `nested2_evaluate` hardcodes `RolloutPolicy::Heuristic` and has no `model: Option<&DistillModel>` parameter. On Logic, `weights_for` already beats `q_v2.npz` (Wave 18D/37A/41A/42A), so Heuristic leaves are strictly better. On Sense (`Agitato`), `race r=256` uses `q_v2.npz` (`gakumas-bench` `0.5894` vs `0.5081`; `0.3618` vs `0.2444` 0s greedy), so forcing Heuristic leaves in `nested2` downgraded Sense's rollout quality enough to erase 2-ply lookahead gains (`+8,771 Pt` vs `+58,102 Pt`).
2. **Root-world variance at `W1=16` with zero pruning**: Sense `Agitato` has high right-tail variance from aligning `絶好調` + `集中` + `国民的アイドル+` (`RepeatNext`) + `ScoreBoost` drinks on `19.85×` Vi peak turns. `nested2` evaluates all `|C1| × W1 × |A2| × R2` rollouts without root or ply-2 pruning, spending `~2,000–4,500` rollouts/decision while only sampling `W1=16` root worlds (vs `256` in `race r=256`).
3. **Intra-turn vs cross-turn branching**: In Sense, high-impact 2-ply combos are often **same-turn** (`Drink` / `RepeatNext` / extra play → active finisher on a peak turn), which `race` can already expose deterministically via `intra_turn_expand` (`POLICY[BATTLE-18]`), whereas `nested2` currently expands single actions only.

#### Recommended Phased Roadmap (`4` workers, target `2–8 s/battle`)

| Phase | Design | Key Mechanism | Est. Latency (12-turn Final, 4w) | Target Plan |
|---|---|---|---|---|
| **Phase 1 (Wave 47A — highest ROI)** | **2-Stage `race → nested2` with `q_v2` leaves** | Stage 1: CRN `race r=64` across all root candidates; if 1 action wins cleanly (`z >= 2.5`), stop immediately (~40–50% of turns). Stage 2: on close turns, run non-clairvoyant `nested2` over only the top `K <= 3` survivors with **`W1=32–48, R2=4`**, wiring `DistillModel` + per-worker `DistillScratch` + shared `PoolVocabMap` into `nested2_evaluate` (and optional ply-2 pre-filter to top `M=4` actions via `model.value_from_base` when `|acts2| > 4`). | **`~2.5–3.5 s/battle`** (`~0.35 s` Stage 1 + `~2.2–3.1 s` Stage 2 at `~6,000 r/s` across 4 AVX2 threads) | Sense, Anomaly, Logic (Heuristic leaves for Logic) |
| **Phase 2 (Wave 47B — adaptive depth)** | **Intra-turn + leverage-gated `nested2`** | Enable `intra_turn_expand` in Stage 1 on multi-play / drink / `RepeatNext` turns so same-turn lines enter the top-`K` pool atomically; gate `W1` dynamically (`W1=48` on T1–T4 engine setup & T9–T12 peak turns or when Stage-1 gap `< 1.5 SE`, `race r=256` on flat turns). | **`~3.5–5.5 s/battle`** | Sense, Logic, Anomaly |
| **Phase 3 (R&D if Phase 1–2 plateau)** | **CRN-coupled Root Sequential Halving / Gumbel-PUCT** | Avoid naive open-loop MCTS (which breaks CRN pairing across root actions); instead allocate `W1` shared worlds via Sequential Halving / Gumbel-top-`K` using `q_v2` advantage priors `P(s,a)` and `nested2` ply-2 backups. | **`~4.0–7.5 s/battle`** | All plans |

---

### B. `PlanWeights` Audit Across `Sense`, `Logic`, and `Anomaly`

`PlanWeights` (`crates/gk-exam/src/search.rs:43–101`) has 28 fields (`14` legacy + `timed: bool` + `13` extended `value_timed` scalars). Active tunable scalars per plan:

- **Sense (`PlanWeights::sense()`, `timed = true`) — 15 primary tunable scalars** (plus 3 auxiliary):
  - Core (15): `focus` (`10.6436`), `focus_h` (`18`, int `1..=18`), `good` (`80.0`), `perfect` (`19.2308`), `good_focus` (`0.88`), `perfect_good` (`1.5`), `good_excess` (`25.0`, dynamically zeroed by `weights_for` when `!has_perfect && !has_good_gimmick`), `boost` (`0.5`), `stamina` (`2.5`), `low` (`-12.48`), `play` (`1.2`), `turn_val` (`40.0`), `buff` (`0.625`), `trig` (`1.664`), `delayed` (`0.5312`).
  - Auxiliary (3): `genki` (`0.35`), `debuff` (`12.0`), `trouble` (`12.8`). (9 Logic/Anomaly fields stay `0`/unused.)
- **Logic (`PlanWeights::logic()`, `timed = true`) — 12 primary tunable scalars**:
  - Note: `weights_for(s)` (`search.rs:740–758`) dynamically overwrites `imp_rate`, `imp_finisher`, `imp`, `mot_genki`, `motivation`, `genki`, `no_genki` (and `trig = 1.0` when `imp_trig_pct > 0`) from `DeckProfile`.
  - Un-overwritten `PlanWeights` scalars (9): `mot_h` (`18`, int `1..=18`), `stamina` (`1.5`), `finisher` (`0.95`), `play` (`1.0`), `turn_val` (`40.0`), `buff` (`1.0`), `debuff` (`20.0`), `delayed` (`0.8`), `trouble` (`14.0`) + `trig` base (`0.8`).
  - Optional parametric `weights_for` multipliers (3–5) if tuning the deck-derived layer jointly: `imp_finisher` (`0.90`), `imp_amp` coeff (`0.35`), `imp_trig` coeff (`0.30`), `mot_payoff` coeff (`0.85`), `genki_payoff` coeff (`0.12`). Preserves Wave 17A's single zero-hardcoding path across both `好印象` and `やる気`.
- **Anomaly (`PlanWeights::anomaly()`, currently `default_plan()`, `timed = false`) — 12–15 tunable scalars**:
  - **Major finding**: `PlanWeights::anomaly()` uses untuned `default_plan()` with `timed = false`, bypassing `value_timed` completely! Consequently, Anomaly heuristics ignore the turn-multiplier schedule, `plays_left`, `extra_turn`, `buff`, `debuff`, `triggers`, `delayed`, `trouble`, AND never price `s.enthusiasm` (`熱意`), `s.stance`/`stance_level` (`強気`/`温存`/`全力`), or `s.held` (`保留`) — explaining why `rust-greedy` scores only `0.0770` vs `q_v2`'s `0.4559` on `gakumas-bench` Anomaly.
  - Immediate tunable set once `timed = true` (12): `fullpower`, `stamina`, `genki`, `low`, `boost`, `play`, `turn_val`, `buff`, `debuff`, `trig`, `delayed`, `trouble`.
  - Minimal structural additions (3 scalars in a follow-up wave): `enthusiasm` (`熱意 × sum_k(enth_h)`), `stance_val` (`温存` build vs `強気`/`全力` burst alignment), and `held_val` (banked `s.held` cards for `全力`).

---

### C. Top 4 Concrete Sense (`Agitato`) Heuristic Blind Spots in `value_timed`

Inspecting `crates/gk-exam/src/search.rs:1581–1930` against `crates/gk-exam/src/engine.rs:353–365`:

1. **`絶好調` × `集中` × `好調` triple synergy & late-turn timing (`search.rs:1707–1732`)**:
   - True damage scales as `(base + focus * focus_mult) * (1.5 + 0.1 * good)` when `perfect > 0`. Yet `perfect_good * sum_k(perfect.min(good)) * good` **omits `s.focus` completely**, and sums multipliers from *now* (`fut[0..k]`) rather than weighting late high-multiplier finisher turns (`T8, T12`). This over-rewards early low-`focus` `絶好調` and under-rewards preserving `絶好調` + high `good` stacks into peak Vi turns.
2. **`ScoreBoost` drink/buff timing & `turn_over` expiry bug (`search.rs:1619–1635`, `1715–1717`)**:
   - In `PctKind::ScoreBoost`, `sb_per` correctly applies `tick_off = if s.turn_over { 1 } else { 0 }`, but **`bsum` does NOT subtract `tick_off`**, so an already-expired 1-turn `ScoreBoost` drink still gets full credit `entry.value * sum_k(1)`.
   - Moreover, `w.boost * bsum / 100.0 * (10.0 + s.focus)` ignores `s.good`, `s.perfect`, and `s.plays_left`, while `W_DRINK_HOLD = 0.5 * avg_m` is ~20–40× smaller than the immediate `bsum` reward — causing the heuristic to pop `ScoreBoost` drinks prematurely on low-leverage turns instead of holding them for `絶好調` + `RepeatNext` bursts.
3. **`RepeatNext` (`国民的アイドル+`) holding & expiry blindness (`search.rs:1861–1869`)**:
   - `s.repeat` is scored as `w.buff * s.repeat.len() * rep_scale * max_m`, ignoring `rep.turns`, `s.turn_over`, `s.plays_left`, `rep.n`, and `s.perfect`. A 1-turn `RepeatNext` played with `plays_left == 0` (wasted at turn end!) receives the exact same bonus as one played before a multi-hit finisher on a `19.85×` peak turn.
4. **Late-game `体力` (`low`) cliff over-penalty (`search.rs:1718–1727`)**:
   - `low = -12.48` multiplies `deficit = (8 - stamina - genki).max(0)` by `scale = 1 + 0.04 * (focus + good)` and `sum_k(4)`. Late in an `Agitato` exam (`focus + good ≈ 80`, `scale ≈ 4.2×`), dropping 3 HP below 8 incurs a `~-7,000` to `-10,000` phantom penalty on T9–T11, incentivizing timid `Rest`/defensive lines when burning remaining HP on finishers is optimal.

---

### D. Reproducible Offline Auto-Tuner Architecture & Compute Budget

- **Implementation**: Dedicated Rust CLI binary `crates/gk-exam/src/bin/tune_weights.rs` (zero Python/FFI overhead, deterministic `std::thread::scope` CRN evaluation, zero hardcoded card or idol names — reads stage JSON fixtures + `--plan {sense,logic,anomaly}` + `--mode {playout,race,nested2}` and outputs serde JSON `PlanWeights` + paired CRN stats).
- **Parameterization**:
  - Positive weights in log-space (`θ_i = ln w_i`, scale-invariant across `0.35..80.0`); signed weights (`low <= 0`) in linear space; integer horizons (`focus_h`, `mot_h` ∈ `[1, 18]`) via ±1 discrete neighborhood.
  - Multi-deck objective: geometric mean of `score(w) / score(w_0)` (or `BattleUtility` `評価値` delta) across ≥2–3 representative Final Exam fixtures per plan to prevent single-deck overfitting.
- **2-Stage Optimization Loop (Zero Hand-Tuning)**:
  1. **Stage A — Coarse Basin Discovery (`--mode playout`, `D = 64` CRN deals, SPSA or Coordinate Pattern Search)**: Rapidly moves untuned presets (especially `PlanWeights::anomaly()` with `timed = true`) into a strong basin.
  2. **Stage B — Search-Aligned Refinement (`--mode race --rollouts 32`, `D = 24` CRN deals, SPSA with 2 evals/iter regardless of `d = 12..15`)**: Directly optimizes `PlanWeights` *inside* CRN search so weights don't overfit 1-step greedy myopia.
  3. **Held-Out Gate (`D_val = 48` fresh deals, `race r=256` & `nested2:W1=16,R2=4`)**: Promote only on positive paired `t`-stat with zero regression on secondary decks.
- **Compute Cost Estimates (`4` workers, `--profile dev-release`, measured `gk-exam` throughput)**:
  - **Stage A (`playout`, `D = 64` deals)**: `~0.005–0.01 s/eval` (`~10,000–14,000 playouts/s` across 4 threads) → **100 SPSA iters (200 evals) ≈ `1.5–2.5 s` total**.
  - **Stage B (`race r=32`, `D = 24` deals)**: `~0.12–0.18 s/battle` on 4 threads (`~3.0–4.3 s/eval` for 24 deals) → **50 SPSA iters (100 evals) ≈ `5–7 min`**, **100 iters (200 evals) ≈ `10–14 min`** (or `~2.5–3.5 min` for 50 iters at `r=16`).
  - **Held-Out Confirmation (`D_val = 48` deals)**: `~1.6 min` paired at `race r=256`; `~6.4 min` paired at `nested2:W1=16,R2=4`.

4. **Verification / Checks**
   - Docs/R&D-only commit — zero Rust/Python production files modified, zero `:7000` contact, zero `/media/gakumas/data/` writes.
   - `python3 tools/check_policy_tags.py` — passed (`80 policy IDs match the decision policy`).
   - `git diff --check` — clean.

5. **Next Steps**
   - **Wave 47A**: Wire `Option<&DistillModel>` + Stage-1 `race r=64` pre-pruning (`K <= 3`) into `nested2_evaluate` (`W1=32–48, R2=4`) and run a matched 16–32 deal Final Exam CRN benchmark on Sense `Agitato` vs `race r=256`.
   - **Wave 47B**: Fix the 4 concrete Sense `value_timed` blind spots (`ScoreBoost` `tick_off`, `RepeatNext` `plays_left`/`turns` expiry, `perfect_good` × `focus` coupling, late-turn `low` taper) and implement `crates/gk-exam/src/bin/tune_weights.rs` to auto-tune `Anomaly` (`timed = true`), `Sense`, and `Logic` under matched CRN.
