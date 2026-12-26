# Wave 57A: Offline Rust SPSA Auto-Tuner for Logic `PlanWeights::logic()`

## 1. Goal

Build a reusable, zero-hardcoding offline Rust SPSA auto-tuner for Logic `PlanWeights::logic()` (`crates/gk-exam/src/search.rs`) modeled on Wave 51B's Sense SPSA breakthrough, jointly optimizing **both** Logic sub-archetypes (`好印象` `白線` and `やる気` `Ume`) without overfitting either sub-archetype or affecting Sense/Anomaly (bit-exact `0.0` delta).

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-57a.md` (committed on branch `t3/tune-logic-planweights-spsa`).

## 3. Key Changes

- **[crates/gk-exam/src/search.rs](../../crates/gk-exam/src/search.rs) & [crates/gk-exam/src/lib.rs](../../crates/gk-exam/src/lib.rs):**
  - Added race-free `set_logic_weights_override(Option<PlanWeights>)` guarded by an `AtomicBool` + `RwLock` (zero overhead when `None`, ONLY affects the `"ロジック" | "logic"` arm of `PlanWeights::for_plan()`, leaving Sense and Anomaly bit-exact).
  - Updated `weights_for(s)`'s `"ロジック"` arm to scale its deck-calculated weights (`imp`, `imp_rate`, `motivation`, `mot_genki`, `genki`, `no_genki`, `trig`) relative to the canonical pre-tuning Logic baselines (`1.3`, `0.5`, `10.0`, `1.0`, `1.0`, `1.0`, `0.8`) and preserve `w.imp_finisher` instead of hardcoding `0.90`, keeping baseline `PlanWeights::logic()` 100% bit-exact while allowing SPSA overrides and tuned constants to scale both `好印象` and `やる気` decks cleanly.
  - Promoted the `α = 0.50` log-space regularized Stage B weights into `PlanWeights::logic()` (all 16 active Logic scalars; zero Sense-only fields touched; zero hardcoded card/idol names).
- **[crates/gk-produce/examples/tune_logic_weights.rs](../../crates/gk-produce/examples/tune_logic_weights.rs):**
  - Reusable offline Rust SPSA optimizer in log-space (`θ_i = ln(w_i)`) with zero hardcoded card/idol names (loadouts passed via `--loadout-a` / `--loadout-b` or repeatable `--loadout`; idol names read from loadout JSON).
  - Optimizes a **balanced joint objective** across all supplied loadouts (`50/50` across `白線` and `Ume`, blending `0.25 * Midterm geom_pct + 0.75 * Final geom_pct` per archetype) through `weights_for(&s)` so `playout`, `race`, and `produce` modes evaluate the exact live deck-adaptive weight pipeline.
  - Supports `--mode {playout,race,produce}`, `--include-midterm`, `--init-json` warm-start, `--eval-only`, multi-alpha `--shrink-alpha`, Polyak-Ruppert averaging, disjoint train/val seeds (`1000+` / `2000+`), and JSON trajectory export (`--out`).

## 4. SPSA Tuning Trajectory & Tuned `PlanWeights::logic()`

1. **Stage A (`--mode playout`, 80 iters, 267.6s, 47 train / 48 held-out val Midterm+Final snapshots across `白線` + `Ume` × 12 coupled deals):**
   - Held-out `joint_geom = +9.20%` at `iter=35 (curr)` (`白線 +3.37%` [`fin +1.70%`, `mid +8.38%`]; `Ume +15.03%` [`fin +14.93%`, `mid +15.34%`]).
   - Confirmed playout-myopia when evaluated raw inside `race r=64`: `-2.29%` joint (`白線 -3.87%`, `Ume -0.70%`).
2. **Stage B (`--mode race --exam-rollouts 32`, warm-started from Stage A, 25 iters, 871.6s, 39 train / 40 held-out val snapshots at `r=64`):**
   - Reversed Stage A's `race` myopia from `-2.29%` to **`+6.98%` joint** at `iter=5 (curr)` (**`白線 +4.72%`** [`fin +4.77%`, `mid +4.57%`], **`Ume +9.24%`** [`fin +14.37%`, `mid -6.17%`]).
3. **Log-Space Geometric Shrinkage (`α ∈ {0.50, 0.70}` on full 50-run matched CRN, `deals=16`, `seed=42`, `workers=4`):**
   - **`α = 0.50` (Shipped):** Cleanly improved **both** `白線` (`+283.5`, `33W–17L`) and `Ume` (`+355.6`, `30W–20L`) with zero pass-rate regressions (`Mid 100%`, `白線 Fin 96%`, `Ume Fin 90% → 92%`), lifting pooled Logic (`n=100`) by **`+319.5 ± 211.0` Eval (`t = +1.51`, `63W–37L–0T`, `+18,761` Final Pt)**.
   - **`α = 0.70` (Rejected):** Lifted `白線` further (`+473.4`), but over-shrank `genki`/`finisher` (`0.617×`) and regressed `Ume` (`-142.5`, `24W–26L`, Final pass `90% → 82%`, `>=SS+ 30% → 22%`). `α = 1.00` shrinks `genki`/`finisher` further (`0.502×`) and was not promoted.

| Field | Pre-Wave 57A Base | Stage B (`α=1.0`) | **Wave 57A Shipped (`α=0.50`)** | Ratio vs Base |
|---|---|---|---|---|
| `imp` | `1.3000` | `1.9627` | **`1.5973`** | `1.229×` |
| `imp_finisher` | `0.9000` | `0.7929` | **`0.8448`** | `0.939×` |
| `imp_rate` | `0.5000` | `0.4076` | **`0.4514`** | `0.903×` |
| `motivation` | `10.0000` | `8.5796` | **`9.2626`** | `0.926×` |
| `mot_genki` | `1.0000` | `0.9874` | **`0.9937`** | `0.994×` |
| `genki` | `1.0000` | `0.5016` | **`0.7082`** | `0.708×` |
| `finisher` | `0.9500` | `0.4765` | **`0.6728`** | `0.708×` |
| `stamina` | `1.5000` | `1.2959` | **`1.3942`** | `0.929×` |
| `play` | `1.0000` | `0.6338` | **`0.7961`** | `0.796×` |
| `turn_val` | `40.0000` | `64.4601` | **`50.7780`** | `1.269×` |
| `buff` | `1.0000` | `0.6838` | **`0.8269`** | `0.827×` |
| `trig` | `0.8000` | `0.7842` | **`0.7921`** | `0.990×` |
| `delayed` | `0.8000` | `0.7103` | **`0.7538`** | `0.942×` |
| `debuff` | `20.0000` | `18.9656` | **`19.4759`** | `0.974×` |
| `trouble` | `14.0000` | `9.6752` | **`11.6384`** | `0.831×` |
| `no_genki` | `1.0000` | `1.5676` | **`1.2520`** | `1.252×` |

## 5. Verification / Matched 50-Run CRN Results

### Produce CRN (`--runs 50 --deals 16 --seed 42 --workers 4`, `exam_rollouts=128`, `offer_rerolls=5`)

| Archetype / Arm | Mean Eval | p50 / p90 | Paired Δ Eval ± SE (`t`, W–L–T) | Mid Pass | Final Pass | Mean Final Pt (Δ) | `>=SS+` | `>=SSS` |
|---|---|---|---|---|---|---|---|---|
| **`白線`** · Baseline `HEAD` | `17,686.8` | `17,179 / 20,728` | — | `100.0%` | `96.0%` | `282,338` | `46.0%` | `14.0%` |
| **`白線`** · Stage B (`α=0.70`, Rejected) | `18,160.3` | `18,267 / 20,860` | `+473.4 ± 290.9` (`t=+1.63`, `28W–22L–0T`) | `100.0%` | `96.0%` | `297,667` (`+15,328`) | `58.0%` | `18.0%` |
| **`白線`** · **Wave 57A (`α=0.50`, Shipped)** | **`17,970.3`** | **`18,221 / 20,785`** | **`+283.5 ± 211.7`** (`t=+1.34`, **`33W–17L–0T`**) | **`100.0%`** | **`96.0%`** | **`294,477`** (`+12,138`) | **`62.0%`** | `12.0%` |
| **`Ume`** · Baseline `HEAD` | `16,863.1` | `16,933 / 18,728` | — | `100.0%` | `90.0%` | `256,991` | `30.0%` | `8.0%` |
| **`Ume`** · Stage B (`α=0.70`, Rejected) | `16,720.6` | `16,802 / 18,894` | `-142.5 ± 371.1` (`t=-0.38`, `24W–26L–0T`) | `100.0%` | `82.0%` | `251,353` (`-5,639`) | `22.0%` | `8.0%` |
| **`Ume`** · **Wave 57A (`α=0.50`, Shipped)** | **`17,218.8`** | **`17,312 / 20,604`** | **`+355.6 ± 367.6`** (`t=+0.97`, **`30W–20L–0T`**) | **`100.0%`** | **`92.0%`** | **`282,376`** (`+25,384`) | **`36.0%`** | **`16.0%`** |
| **Pooled Logic (`n=100`)** · Baseline | `17,275.0` | — | — | `100.0%` | `93.0%` | `269,665` | `38.0%` | `11.0%` |
| **Pooled Logic (`n=100`)** · `α=0.70` | `17,440.5` | — | `+165.5 ± 236.6` (`t=+0.70`, `52W–48L–0T`) | `100.0%` | `89.0%` | `274,510` (`+4,845`) | `40.0%` | `13.0%` |
| **Pooled Logic (`n=100`)** · **Wave 57A (`α=0.50`, Shipped)** | **`17,594.5`** | — | **`+319.5 ± 211.0`** (`t=+1.51`, **`63W–37L–0T`**) | **`100.0%`** | **`94.0%`** | **`288,426`** (`+18,761`) | **`49.0%`** | **`14.0%`** |
| **`Agitato` (Sense isolation)** | Bit-exact | Bit-exact | **`0.0` (0W–0L–10T)** | Bit-exact | Bit-exact | **`0` (bit-exact)** | Bit-exact | Bit-exact |

### Tests & Checks

- `CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-exam -p gk-produce` — **all passed (`0` failures)** after updating pre-tuning Logic bounds/goldens in `crates/gk-exam/tests/logic_split_bench.rs`, `crates/gk-exam/tests/search_tests.rs`, and `crates/gk-produce/tests/wave10c_inner.rs` (plus new `set_logic_weights_override` Sense/Anomaly isolation test).
- `CARGO_BUILD_JOBS=4 cargo check --profile dev-release -p gk-py` — clean (`0` errors, `0` warnings).
- `python3 tools/check_policy_tags.py` — clean.
- `git diff --check` — clean.

## 6. Next Steps

- Rebuild `gk-py` on the live box when convenient so live Logic (`好印象` + `やる気`) runs pick up the Wave 57A `PlanWeights::logic()` weights.
- Consider reusing the same `set_*_weights_override` + 2-stage SPSA architecture for Anomaly `PlanWeights::anomaly()` (`timed = true`).
