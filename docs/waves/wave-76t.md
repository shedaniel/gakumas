# Wave 76T — W17 `特別指導` strictly-dominating guard and live rollout budget

**PROMOTED** — Eliminates W17 `特別指導` strictly-dominating rejections caused by low-sample MC noise and unmodeled prior visit slots, cuts W17 stranded P-points (`−9.5 ± 2.8 P`, `t = −3.44`) and `exit without purchase` (`10 → 0`) across all 4 live loadouts, improves joint Eval (`+29.07 ± 18.46`, `t = +1.58`, `−3.9%` CPU), and flips Kotone Garakuta's exact live W17 `hist[314]` decision from rejected (`−413.56 ± 513.98`) to accepted (`+107.40 ± 147.12`, `80.2%` WR).

## Goal and commit

Fix `H2` from Kotone Garakuta's `19,064 SS+` live reflection (`20270101-010957-初-legend-auto` `hist[314]`): at W17 (`430 P` entered, `320 P` remaining after `ゆめみごこち+` and `ワクワクが止まらない+` `[1,0,0]`), `特別指導` rejected strictly-dominating `ワクワクが止まらない+` `やる気+5 → やる気+6` (`40 P`, zero downside, zero post-W17 P-point utility) because `semifast` `n=16` MC rollouts had `SE = 513.98` and returned `Δ = −413.56` — compounded by `terminal.py` omitting `training_used` (simulating a phantom 3rd customized card on the candidate branch only).

Base revision: `5c6a0384`. Find the Wave 76T commit with `git log -1 --format=%H -- docs/waves/wave-76t.md`.

## Key Changes

1. **Pure AST Dominance Predicate (`crates/gk-produce/src/training.rs`):**
   - Added `training::rule_strictly_dominates(from: &CardRule, to: &CardRule) -> bool` (zero hardcoded card/idol names or labels): checks identical card type/plan/rarity/upgrade/use conditions and flag set, non-increasing stamina/direct/resource costs, weakly dominating monotone-positive existing effects (`Score`, `ScorePct`, `Gain` on `{Genki, Impression, Focus, Motivation, Good, Perfect, Enthusiasm}`, `half_cost` turns, and recursive `If`/`Delayed`/`StageStart`), and strictly beneficial added effects (`Score`, `ScorePct`, monotone-positive `Gain`, `half_cost`, `ExtraPlay`, `ExtraTurn`, `Draw`, `upgrade_hand`).
   - Strictly excludes trade-offs (`InitialAdd` / `StartInHand`, `once` removal, `Stance`, `Fullpower` timing shifts, and any cost increase).
2. **Simulator W17 Dominance Guard (`crates/gk-produce/src/campaign.rs`, `crates/gk-produce/src/sim.rs`):**
   - In `SimState::finish_training(week, used)` at W17 (`is_final_visit`, when unspent P-points have zero continuation value):
     - Never reject all strictly-dominating edits due to `lcb <= 0` MC noise (falls back to highest paired `delta` among strictly-dominating candidates).
     - Promotes the chosen copy to a maximal zero-opportunity-cost strictly-dominating extension when remaining P still covers every other card slot's maximum edit cost.
     - Runs a post-loop top-off on already-`used` copies so leftover stranded P-points are spent on affordable strictly-dominating levels.
   - In `SimState::execute_final_visit` (`sim.rs`), never prefer `"exit without purchase"` over a strictly-dominating `特別指導` plan (`training_dominates_exit`), while keeping inner `produce_sim` deal counts unchanged (Candidate B vs Candidate A ablation below).
3. **Live Terminal W17 Rollout Budget, `training_used`, and Dominance Annotation (`crates/gk-produce/src/sim/terminal.rs`, `server/gk/agent/{terminal,training,produce}.py`):**
   - Added `Estimate.strictly_dominates_base: bool` in `sim/terminal.rs` (using `observed.priced_edits` + `training::rule_strictly_dominates`) and bumped `W17_TRAINING_SOLVE_MIN_DEALS` (`24 → 32`).
   - In `terminal.py::deck_actions`, W17 `kind="training"` raises `effort_floor("balanced")` (matching W17 `consult`), bumps base deals to `>= 32` with `48`-deal adaptive EVPI refinement (still capped by `farm_budget` under `POLICY[FARM-05]`), and passes `training_used` for other cards already customized earlier in the same visit so `Choice::Training` no longer simulates a phantom 3rd customized card.
   - Added shared DRY `training.rank_training_candidates()` in `server/gk/agent/training.py` (used by `produce._rank_training`, `produce._plan_tokubetsu_shido`, and `training._reuse_grid_history_eval`): enforces `training_lcb_score(delta, se) > 0` everywhere, and only at W17 falls back to `strictly_dominates_base` candidates ordered by `(delta, -cost)` when no candidate clears `lcb > 0`.

## Kotone Garakuta Live W17 Replay (`20270101-010957-初-legend-auto` `hist[314]`)

Reconstructed the exact `ProduceState` at W17 `hist[314]` (`p_points = 320`, `ゆめみごこち+` `[1,0]` + `ワクワクが止まらない+` `[1,0,0]` applied, `GK_TERMINAL_EFFORT=semifast`, `deals=16`, `GK_RUST_WORKERS=4`):

| Metric | Live Baseline (`hist[314]`) | Wave 76T Candidate |
|---|---:|---:|
| Effort / `exam_rollouts_used` | `semifast` / `16` | `balanced` / `24` |
| Paired deals (`seeds`) | `16` (`0` adaptive rounds) | `48` (`32` + `1` adaptive round) |
| `training_used` | `[]` (phantom 3rd card) | `[ゆめみごこち+]` |
| `strictly_dominates_base` | — | `true` |
| `delta_vs_base ± paired_se` | `−413.56 ± 513.98` | **`+107.40 ± 147.12`** (`3.49×` lower SE) |
| `win_rate_vs_base` | `50.0%` | **`80.2%`** |
| Wall time (4 workers) | `1.54s` | `4.54s` |
| Decision | **REJECTED** (`cancel_custom_picker`, `320 P` stranded) | **ACCEPTED** (`やる気+ Lv1`, `40 P`, `[1, 0, 1]`) |

## Held-Out 64-Seed 4-Loadout CRN Campaign Benchmark

All arms used `produce_sim` release builds, `--deals 8 --exam-rollouts 128 --lesson-rollouts 16 --workers 4` at `nice -n 10` (`RAYON_NUM_THREADS=4`), identical held-out seeds `76,200,000–76,200,063` across all 4 live loadouts (`256` runs per arm). Every run had bit-exact pre-W17 parity (`W1–W16`).

- **Candidate A (ablation — dominance guard + bumping inner `produce_sim` `finish_training` & `execute_final_visit` deals `8 → 32`):** W17 `exit without purchase` dropped `10 → 0` and W17 P stranded dropped `−14.3 ± 4.6 P`, but bumping 0-rollout heuristic inner deals `8 → 32` inside `produce_sim` flipped 66 W17 venue decisions (`garakuta` venue switches `−8,160`, wiping out `same_train +7,934`) and re-ranked 29 `metamorphose` training picks (`−18,038`), leaving joint Eval flat (`−3.18 ± 71.91`) at `+10.9%` CPU. Discarded inner `produce_sim` deal bump.
- **Candidate B (promoted — pure W17 dominance guard in `campaign.rs` / `sim.rs`, retaining `balanced` + `32..48` deals + `training_used` for live `produce_terminal` W17 `特別指導`):**

| Loadout | Mean Eval (Base → Cand B) | Paired Δ Eval ± SE (`t`) | SS+ | SSS | Final Pass | W17 P Stranded (All) | W17 Train P (Exits) | CPU Δ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ガラクタロード` | `15,370.11 → 15,397.50` | **`+27.39 ± 47.03`** (`+0.58`) | `8 → 8` | `2 → 2` | `45 → 45` | `97.9 → 84.0` (`−14.0 ± 6.7`) | `122.8 (4) → 99.6 (0)` | `−3.6%` |
| `世界一可愛い私` | `17,086.77 → 17,107.58` | **`+20.81 ± 22.43`** (`+0.93`) | `18 → 18` | `3 → 3` | `59 → 59` | `127.0 → 121.2` (`−5.8 ± 4.3`) | `153.2 (1) → 147.3 (0)` | `−3.3%` |
| `白線` | `17,436.53 → 17,426.25` | `−10.28 ± 10.28` (`−1.00`) | `27 → 27` | `6 → 6` | `57 → 57` | `102.2 → 99.4` (`−2.9 ± 2.9`) | `118.3 (1) → 106.3 (0)` | `−6.5%` |
| `メタモルフォーゼ` | `18,168.47 → 18,246.83` | **`+78.36 ± 47.30`** (`+1.66`) | `34 → 34` | **`12 → 13`** | **`58 → 59`** | `130.4 → 114.5` (`−15.9 ± 7.3`) | `150.4 (4) → 121.0 (0)` | `−2.1%` |
| **Joint (256 runs)** | **`17,015.47 → 17,044.54`** | **`+29.07 ± 18.46`** (`+1.58`) | **`87 → 87`** | **`23 → 24`** | **`219 → 220`** | **`114.4 → 104.8`** (**`−9.5 ± 2.8`**, `t=−3.44`) | **`10 → 0` exits** | **`−3.9%`** |

*Note: Joint SE is computed from the 64 per-seed mean differences across the 4 loadouts. Total CPU dropped `2,383.2s → 2,290.3s` (`−3.9%`); wall time (`847.7s → 997.8s`) reflected concurrent live-box load.*

## Verification

- `GK_DATA=/media/gakumas/data cargo test --release -p gk-produce --lib -- --test-threads=4`: **168 passed, 0 failed, 3 ignored** (including new `rule_strictly_dominates_distinguishes_pure_upgrades_from_tradeoffs`, `w17_finish_training_accepts_strictly_dominating_followup_and_spends_stranded_p`, and `training_choice_annotates_strictly_dominates_base`).
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `pytest` (`test_training.py`, `test_training_debit.py`, `test_training_guard.py`, `test_terminal.py`, `test_final_visit.py`, `test_farm_mode.py`): **281 passed, 0 failed**.
- `git diff --check`: clean.

## Next Steps

- Rebuild `gk-py` in the live checkout before the next live produce run so live W17 `特別指導` uses `strictly_dominates_base`, `training_used`, and the `balanced` / `32..48` deal budget.
- Monitor W17 `特別指導` audit logs (`strictly_dominates_base`, `seeds_evaluated`, remaining P) on upcoming live runs.
