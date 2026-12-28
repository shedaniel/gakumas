# Wave 61A — EVPI / Indifference-Zone Adaptive Pruning & Scoped `FastInner` Shop/Training Min Deals

## 1. Goal

Cut produce `Think` wall-clock time (`43.9m → ~15–20m`, targeting ~1h total active produce runs) with zero/negligible Eval loss by:
1. Replacing the rigid `_ADAPTIVE_Z = 2.0` adaptive stopping criterion in `crates/gk-produce/src/sim/terminal.rs` with a single-source-of-truth **normal expected-value-of-perfect-information (EVPI / expected-regret)** indifference-zone stop (`normal_expected_regret(gap, se) = se * phi(z) - gap * Phi(-z) <= 50.0` Eval) combined with `adaptive_z = 1.28`, pruning clearly-losing choices (including `base_rep` when dominated, while preserving strictly paired `delta_vs_base` / `paired_se_vs_base` reporting across Rust and Python), and tightening live adaptive caps (`card_pick`/`drink_pick`/`consult` `48 → 32`, `week_schedule` `96 → 48`, W17 `final_visit` `64 → 128`).
2. Scoping `SHOP_TRAINING_MIN_DEALS = 6` in `crates/gk-produce/src/sim.rs` (`shop_training_opts(week)`) to `InnerPolicy::Full` and W17 (`is_final_visit`), while using `SHOP_TRAINING_FAST_INNER_MIN_DEALS = 4` (still `>= 4` for `SHOP_TRAINING_LCB_Z = 0.5` LCB gating) inside mid-campaign `InnerPolicy::FastInner` rollouts.

## 2. Commit SHA

`pending` (branch `t3/wave-61a-evpi-speedup`)

## 3. Key Changes

- **`crates/gk-produce/src/sim/terminal.rs`:**
  - Added pure-Rust `erfc_nonneg()`, `normal_tail_cdf()`, and `normal_expected_regret(gap, se)` (Abramowitz & Stegun 7.1.26, `< 1.5e-7` error, zero external dependencies).
  - Updated `Request` with `adaptive_evpi_eval: Option<f64>`, lowered `ADAPTIVE_DEFAULT_Z` from `2.0` to `1.28`, and added `ADAPTIVE_DEFAULT_EVPI_EVAL = 50.0`.
  - Updated `adaptive_close_contenders()` to prune any contender with `z >= adaptive_z` OR `normal_expected_regret(gap, se) <= evpi_eval`, including clearly-losing `base_rep` (since `evaluate_inner` already computes `delta_vs_base` / `paired_se_vs_base` strictly paired over `min(len, base_len)` and ranks by `seeds_evaluated` descending).
  - Added unit tests for `normal_expected_regret` monotonicity and `se = 0` / non-finite edge cases, EVPI indifference-zone early stop, and `base_rep` pruning.
- **`crates/gk-produce/src/sim.rs` & `crates/gk-produce/src/campaign.rs`:**
  - Added `SHOP_TRAINING_FAST_INNER_MIN_DEALS = 4` and scoped `SimState::shop_training_opts(week)` to keep `SHOP_TRAINING_MIN_DEALS = 6` for `InnerPolicy::Full` and W17 `is_final_visit` (`week + 1 == final_week`), `4` for mid-campaign `InnerPolicy::FastInner`, and `0` (untouched) for `InnerPolicy::Screen`.
- **`server/gk/agent/terminal.py` & `server/gk/agent/final_visit.py`:**
  - Tightened live adaptive caps: `_ADAPTIVE_MAX_DEALS = 32`, `_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS = 48`, `_ADAPTIVE_Z = 1.28`, `_ADAPTIVE_EVPI_EVAL = 50.0`; W17 `final_visit` `_W17_BASE_DEALS = 64`, `_W17_ADAPTIVE_MAX_DEALS = 128`, `_W17_ADAPTIVE_Z = 1.28`.
  - Updated `terminal.shop()` to read Rust's strictly paired `rows[i]["delta_vs_base"]` instead of subtracting mismatched-seed `mean_grade`s when `base_rep` is pruned early, and aligned `final_visit.indexed_forecast()` sort order to `-len(grades)` before `-mean_grade`.
  - Updated `server/tests/agent/test_terminal.py` (including paired-delta `shop()` test) and `server/tests/agent/test_final_visit.py`.
- **`docs/decision-policy.md`:** Updated `POLICY[WEEK-11]`, `POLICY[SHOP-05]`, and `POLICY[TERM-02]`.

## 4. Verification / CRN Results

### Matched 100-Run CRN (`--runs 50 --seed 42 --deals 4`, `InnerPolicy::Full`)

Baseline (`/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim`) vs Wave 61A (`./target/release/produce_sim`, dumps in `/tmp/wave61a_crn/`):

| Loadout | Base Eval (p50) | W61A Eval (p50) | Paired ΔEval ± SE | W–L–T | Mid / Fin Pass | `>=SS+` | `>=SSS` | Final Pt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Agitato` (`n=50`) | `19,424` (`20,592`) | `19,424` (`20,592`) | **`0.0 ± 0.0`** | `0–0–50` | `100→100%` / `96→96%` | `72%→72%` | `54%→54%` | `385,424` |
| `白線` (`n=50`) | `17,608` (`18,214`) | `17,608` (`18,214`) | **`0.0 ± 0.0`** | `0–0–50` | `100→100%` / `90→90%` | `54%→54%` | `6%→6%` | `272,271` |
| **Pooled (`n=100`)** | — | — | **`0.0 ± 0.0`** | **`0–0–100`** | `100→100%` / `93→93%` | `63%→63%` | `30%→30%` | bit-exact |

### Live Adaptive `produce_terminal` Wall-Clock Benchmark (Run #19 Saved States, `effort="balanced"`, `deals=16`)

Baseline (`libgk_py.so` Wave 60A: `z=2.0`, caps `96`/`48`, `FastInner min_deals=6`, `base_rep` retained) vs Wave 61A (`libgk_py.so`: `z=1.28`, `evpi_eval=50.0`, caps `48`/`32`, `FastInner min_deals=4`, `base_rep` pruned):

| Run #19 State | Base Wall | W61A Wall | Speedup | Base Seeds (Top / Sum) | W61A Seeds (Top / Sum) | Winner (`Base → W61A`) |
|---|---:|---:|---:|---:|---:|---|
| W4 `week_schedule` | `221.29s` | `85.37s` | **`-61.4%`** (`2.59×`) | `96` / `288` | `48` / `112` | `2 → 2` (match) |
| W4 `card_pick` | `161.59s` | `88.98s` | **`-44.9%`** (`1.82×`) | `48` / `192` | `32` / `112` | `0 → 3` (all 4 within `184` Eval / `<0.35 SE`) |
| W11 `week_schedule` | `44.92s` | `40.23s` | **`-10.4%`** (`1.12×`) | `16` / `48` | `16` / `48` | `1 → 0` (Run #19 96-seed gap `+9.5` Eval; W61A matches Run #19 `outing`) |
| W11 `card_pick` | `132.96s` | `83.20s` | **`-37.4%`** (`1.60×`) | `48` / `192` | `32` / `112` | `1 → 1` (match) |
| W16 `week_schedule` | `29.92s` | `30.13s` | `+0.7%` (W17 `is_final_visit` kept at 6) | `16` / `48` | `16` / `48` | `2 → 2` (bit-exact `18,158.2`) |
| **Total (5 states)** | **`590.67s`** | **`327.91s`** | **`-44.5%` (`1.80×`)** | **`768` sum** | **`432` sum (`-43.8%`)** | **Promotion gate (`>= 30%`) PASSED** |

### Tests & Checks

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce --release --lib --test formation --test wave10c_inner`:
  - `gk-produce --lib`: `145 passed; 0 failed; 3 ignored`
  - `formation`: `1 passed; 0 failed; 2 ignored`
  - `wave10c_inner`: `4 passed; 0 failed` (all bit-exact goldens & `FastInner` speedup passed)
- `pytest`:
  - `server/tests/agent/test_final_visit.py`: `16 passed`
  - `server/tests/agent/test_terminal.py`: `40 passed` (all Wave 61A / adaptive / paired-delta shop / W17 consult tests pass; same 10 pre-existing unrelated `_rust.load` mock failures noted in Wave 60A)
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## 5. Next Steps

- Rebuild `libgk_py.so` (`release` and `dev-release` if active) on integration to `main` so live `gk-actions` picks up the Wave 61A Rust EVPI pruning and scoped `FastInner` shop/training min deals.
