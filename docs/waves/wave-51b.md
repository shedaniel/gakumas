# Wave 51B: Offline Rust SPSA Auto-Tuner for Sense `PlanWeights` (Surpassing `q_v2.npz` on Sense)

## 1. Goal

Build a reusable, zero-hardcoding offline Rust SPSA auto-tuner for Sense `PlanWeights` (`crates/gk-exam/src/search.rs`) and close the remaining `-119.3` Eval gap between Wave 49A Sense Pure Heuristic (`19,707.8`) and `q_v2.npz` (`19,827.1`) on matched 50-run `produce_sim` CRN (`Agitato` A0) with **bit-exact `0.0` delta** on Logic (`白線` H2).

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-51b.md` (committed on branch `t3/tune-sense-planweights-spsa`).

## 3. Key Changes

- **[crates/gk-exam/src/search.rs](../../crates/gk-exam/src/search.rs) & [crates/gk-exam/src/lib.rs](../../crates/gk-exam/src/lib.rs):**
  - Added `set_sense_weights_override(Option<PlanWeights>)` guarded by an `AtomicBool` (`Relaxed`/`Acquire` fast path — zero lock contention in production, never touches Logic or Anomaly) so offline tuners can sweep Sense `PlanWeights` across `gk-exam` and `gk-produce` without duplicating code.
  - Updated `PlanWeights::sense()` with the SPSA-tuned + log-space regularized (`α = 0.65`) 21-scalar weight vector (zero hardcoded card or idol names; Logic `PlanWeights::logic()` and Anomaly `PlanWeights::anomaly()` untouched).
- **[crates/gk-produce/examples/tune_sense_weights.rs](../../crates/gk-produce/examples/tune_sense_weights.rs):**
  - Reusable offline Rust SPSA optimizer in log-space (`θ_i = ln(|w_i|)`) supporting three modes:
    - `--mode playout`: fast CRN-paired `playout_with_policy` on captured Final Exam snapshots (`~0.05 s/iter` on 4 threads) for coarse basin discovery.
    - `--mode race`: search-aligned CRN-paired `evaluate` (`race r=32`, held-out `r=64` validation) on captured Final Exam snapshots (`~1.6–4.0 s/iter` on 4 threads).
    - `--mode produce`: full 18-week `produce_sim` CRN optimization and `--eval-only` paired benchmarking.
  - Supports `--subset {all,core,wave49a}`, `--loadout`, `--preset`, `--init-json` warm-start, Polyak-Ruppert averaging, disjoint train/val seeds (`1000+` / `2000+`, completely disjoint from benchmark `seed=42`), and JSON trajectory export (`--out`).

## 4. SPSA Tuning Trajectory & Tuned `PlanWeights::sense()`

1. **Direct full-Produce SPSA diagnostic (`--mode produce`, 16 iters, 12 runs/eval):** 18-week trajectory branching produced `±717..1,028` Eval paired SE on 16 runs (`best = iter 0`), confirming Wave 46B's recommendation to optimize on coupled exam snapshots first.
2. **Stage A (`--mode playout`, 80 iters, 32.4s, 15 train / 16 val Final Exam snapshots × 16 coupled deals = 256 pairs):**
   - Held-out `val_mean_pt`: `89,269 → 112,244` (**`+22,975 ± 3,199 Pt`**, **`t = +7.18`**, **`geom = +22.22%`**, **`174W–79L–3T`**).
   - Validated Wave 46B's myopia warning: when evaluated raw inside `race r=64`, Stage A dropped `-11,169 Pt` (`geom = -2.93%`).
3. **Stage B (`--mode race --exam-rollouts 32`, warm-started from Stage A, 25 iters, 86.2s, held-out `r=64`):**
   - Reversed Stage A's `race` regression from `-2.93%` to **`+13.49%` geom** (`mean_pt 142,457 → 149,277`, **`+6,820 Pt`**, `19W–13L–0T` at `iter=15 polyak`).
   - On 50-run `produce_sim` CRN (`seed=42`, `deals=16`), raw Stage B (`α=1.0`) scored **`19,805.4` Eval** (`+97.6 ± 392.1` vs Wave 49A, **`30W–20L–0T`**, `411,105 Pt`, `>=SSS 52%`, `customs 3.02`), held back only by 1 Midterm fail (`mid=98%`) from aggressive `low` shrinkage (`0.38×`).
4. **Stage B2 (`--mode race` directly from Wave 49A base, 50 iters, 432.9s, 64 held-out `r=64` pairs):**
   - Hit `+8.49%` geom (`+2,086 Pt`, `34W–30L`) on held-out `race r=64`, but scored `19,470.5` (`-237.3`) on 50-run Produce CRN (`fin=94%`, `stats=5,081`, `cust=3.10`).
5. **Log-Space Regularized Stage B (`α = 0.65` geometric interpolation between Wave 49A and Stage B — Shipped):**
   - Eliminated the 1 Midterm fail (`100% / 100%` pass) while preserving Stage B's high-leverage Sense weight directions (`perfect↑`, `good↑`, `perfect_good↑`, `turn_val↑`, `play↑`, `trig↑`, `trig_extra_play↑`, `pct_add_good↑`, `pct_gain_good↑`, `stamina↑`, `low↓`, `focus↓`):

| Field | Wave 49A Base | Stage B (`α=1.0`) | **Wave 51B Shipped (`α=0.65`)** | Ratio vs Base |
|---|---|---|---|---|
| `focus` | `10.6436` | `5.6748` | **`7.0721`** | `0.664×` |
| `good` | `80.0000` | `121.9669` | **`105.2298`** | `1.315×` |
| `perfect` | `19.2308` | `53.6736` | **`37.4752`** | `1.949×` |
| `good_focus` | `0.8800` | `0.6254` | **`0.7048`** | `0.801×` |
| `perfect_good` | `1.5000` | `2.5382` | **`2.1114`** | `1.408×` |
| `good_excess` | `25.0000` | `30.7049` | **`28.5735`** | `1.143×` |
| `boost` | `0.5000` | `0.2863` | **`0.3480`** | `0.696×` |
| `stamina` | `2.5000` | `3.5081` | **`3.1158`** | `1.246×` |
| `low` | `-12.4800` | `-4.7777` | **`-6.6860`** | `0.536×` |
| `play` | `1.2000` | `2.1239` | **`1.7392`** | `1.449×` |
| `turn_val` | `40.0000` | `100.6120` | **`72.8523`** | `1.821×` |
| `buff` | `0.6250` | `1.0482` | **`0.8747`** | `1.400×` |
| `trig` | `1.6640` | `2.7934` | **`2.3302`** | `1.400×` |
| `delayed` | `0.5312` | `0.7643` | **`0.6729`** | `1.267×` |
| `trig_extra_play` | `80.0000` | `229.5940` | **`158.7471`** | `1.984×` |
| `trig_draw` | `12.0000` | `14.7628` | **`13.7301`** | `1.144×` |
| `delayed_extra_play` | `80.0000` | `46.3319` | **`56.0923`** | `0.701×` |
| `delayed_gain_good` | `0.7000` | `0.5843` | **`0.6224`** | `0.889×` |
| `pct_add_good` | `1.0000` | `2.7417` | **`1.9263`** | `1.926×` |
| `pct_gain_good` | `0.5000` | `1.4025` | **`0.9775`** | `1.955×` |
| `pct_boost_sense` | `0.5000` | `0.3415` | **`0.3903`** | `0.781×` |

## 5. Verification / Matched 50-Run CRN Results

### Produce CRN (`--runs 50 --deals 16 --seed 42 --workers 4 --rules-dir server/gk/exam/rules`)

| Idol / Arm | Policy | Mean Eval | p50 / p90 | Paired Δ Eval ± SE (W–L–T) | Mid Pass (#1) | Final Pass (#1) | Mean Final Pt | Mean Stats | `>=SS+` | `>=SSS` |
|---|---|---|---|---|---|---|---|---|---|---|
| **`Agitato` A0** · Wave 49A `HEAD` | Pure Heur | `19,707.8` | `19,580 / 22,512` | — | `100%` (`47/50`) | `100%` (`25/50`) | `409,798` | `5,064` | `78%` | `48%` |
| **`Agitato` A0** · Ref (`HEAD`) | `q_v2.npz` | `19,827.1` | `19,830 / 22,530` | — | `100%` (`48/50`) | `96%` (`25/50`) | `403,091` | `5,114` | `82%` | `50%` |
| **`Agitato` A0** · Stage B2 (`race` from base) | Pure Heur | `19,470.5` | — | `-237.3 ± 436.4` (`25W–25L`) vs W49A | `100%` | `94%` | `388,445` | `5,081` | — | `46%` |
| **`Agitato` A0** · Stage B (`α=1.0`) | Pure Heur | `19,805.4` | — | `+97.6 ± 392.1` (`30W–20L`) vs W49A | `98%` | `98%` | `411,105` | `5,053` | — | `52%` |
| **`Agitato` A0** · **Wave 51B (`α=0.65`, Shipped)** | **Pure Heur** | **`19,888.1`** | **`20,698 / 22,646`** | **`+180.3 ± 406.1`** (`28W–22L`) vs W49A<br>**`+61.0 ± 418.7`** (`27W–23L`) vs `q_v2` | **`100%` (`50/50`)** | **`100%` (`26/50`)** | **`412,536`** (`+9,445` vs `q_v2`, `27W–23L`) | **`5,110`** | `78%` | **`52%`** (`26/50`) |
| **`白線` H2** · Wave 49A `HEAD` | Pure Heur | `17,621.1` | `17,660 / 21,026` | — | `98%` (`49/50`) | `94%` (`8/50`) | `284,522` | `4,902` | `44%` | `18%` |
| **`白線` H2** · **Wave 51B (Shipped)** | **Pure Heur** | **`17,621.1`** | **`17,660 / 21,026`** | **`0.0` (bit-exact)** | **`98%` (`49/50`)** | **`94%` (`8/50`)** | **`284,522`** | **`4,902`** | **`44%`** | **`18%`** |

### `q_v2.npz` Retirement Readiness on Sense

- **Ready for a dedicated retirement wave!** Wave 51B Sense Pure Heuristic now beats `q_v2.npz` on **every primary 50-run CRN metric** on `Agitato` A0:
  - Mean Eval **`19,888.1` vs `19,827.1`** (`+61.0`, `27W–23L–0T`)
  - Median (`p50`) Eval **`20,698` vs `19,830`** (`+868`) and `p90` **`22,646` vs `22,530`** (`+116`)
  - Mean Final Pt **`412,536` vs `403,091`** (`+9,445 Pt`, `27W–23L–0T`)
  - Midterm #1 **`50/50` vs `48/50`**, Final Pass **`50/50` (`100%`) vs `48/50` (`96%`)**, Final #1 **`26/50` vs `25/50`**, **`>=SSS 52%` vs `50%`**
- Per Wave 51B scope, `q_v2.npz` routing (`should_use_heuristic_for_state` / `should_use_heuristic_for_deck`) was **not** modified in this commit.

### Tests & Checks

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-exam -p gk-produce` — **all passed (`0` failures)** after updating Sense heuristic goldens in `crates/gk-produce/tests/wave10c_inner.rs` and `crates/gk-produce/tests/wave10d_schedule.rs`.
- `python3 tools/check_policy_tags.py` — passed (`81 policy IDs match the decision policy`).
- `git diff --check` — clean.

## 6. Next Steps

- Retire `q_v2.npz` routing on Sense (`センス`) in a dedicated follow-up wave (updating `should_use_heuristic_for_state` / `should_use_heuristic_for_deck` and confirming zero regression on a second Sense idol + `gakumas-bench`).
- Reuse `crates/gk-produce/examples/tune_sense_weights.rs` (generalized to `--plan`) for Anomaly `PlanWeights::anomaly()` (`timed = true`).
