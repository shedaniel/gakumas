# Wave 70E — Offline SPSA Per-Loadout Weight Tuning (`氷渡香名江【メタモルフォーゼ】`)

## 1. Goal

Run an offline SPSA per-loadout `PlanWeights` tuning pass for `氷渡香名江【メタモルフォーゼ】` (`/media/gakumas/data/produce/loadout_metamorphose.json`, read-only) using the Wave 69J `tune_weights` CLI (`crates/gk-produce/src/bin/tune_weights.rs`) in `--mode race` with strict CPU capping (`RAYON_NUM_THREADS=4`, `--workers 4`) during Live Run #28, and evaluate promotion through the disjoint 64-seed full-produce CRN gate (`--val-seeds 64`, `--val-deals 16`, `--min-se-ratio 1.0`, `--out /tmp/loadout_metamorphose_tuned.json`).

## 2. Commit SHA

Pending local docs commit on `t3/wave-70e-tune-metamorphose-weights` (CRN gate **REJECTED** — `/tmp/loadout_metamorphose_tuned.json` not written; `/media/gakumas/data/produce/loadout_metamorphose.json` untouched).

## 3. Experiment Configuration

Command executed in isolated worktree (with live Run #28 active):

```bash
RAYON_NUM_THREADS=4 GK_DATA=/media/gakumas/data ./target/release/tune_weights \
  --loadout /media/gakumas/data/produce/loadout_metamorphose.json \
  --mode race \
  --train-seeds 16 \
  --iters 50 \
  --deals 4 \
  --exam-rollouts 32 \
  --val-seeds 64 \
  --val-deals 16 \
  --val-exam-rollouts 64 \
  --val-lesson-rollouts 16 \
  --shrink-alpha 0.5 \
  --min-se-ratio 1.0 \
  --workers 4 \
  --out /tmp/loadout_metamorphose_tuned.json \
  --report-out /tmp/wave70e_tune_report.json
```

- **Training phase (`seeds=1000..1016`):** Harvested `32` W10/W18 exam snapshots from `16` produce seeds in `40.2s`; ran `50` SPSA iterations (`24` Sense dims, `deals=4`, `exam_rollouts=32`, `c0=0.14`, `a0=0.14`, `spsa_seed=51001`).
- **Peak training candidate:** `iter=45 curr` (`comb=+4.71%`, `fin=+5.91%`, `mid=+1.10%` on the 32 training snapshots), then shrunk geometrically in log space toward `PlanWeights::sense()` with `--shrink-alpha 0.50`.
- **Total wall time:** `1518.9s` (`25m 19s`).

## 4. Verification / CRN Results

### Held-Out Disjoint Full-Produce CRN Promotion Gate (`n=64`, `seeds=10000..10064`, `val_deals=16`, `val_exam_rollouts=64`, `val_lesson_rollouts=16`, `min_se_ratio=1.00`)

| Metric | Baseline (`PlanWeights::sense()`) | Tuned (`iter=45 curr`, `shrink_alpha=0.50`) | Paired Δ (Tuned − Base) |
|---|---|---|---|
| Mean `評価値` | `18,109.8` | `17,918.3` | **`-191.6 ± 358.6 SE` (`t = -0.53`)** |
| W–L–T (`n=64`) | — | — | **`35W–29L–0T`** (`54.7%` win) |
| Median `p50` `評価値` | — *(not emitted by `tune_weights`)* | — *(not emitted by `tune_weights`)* | — |
| `>=SS+` (`>=18,000`) | `62.5%` (`40/64`) | `51.6%` (`33/64`) | `-10.9 pp` |
| `>=SSS` (`>=20,000`) | `15.6%` (`10/64`) | `17.2%` (`11/64`) | `+1.6 pp` |
| `>=SSS+` (`>=23,000`) | — *(not emitted by `tune_weights`)* | — *(not emitted by `tune_weights`)* | — |
| Midterm Pass | `100.0%` (`64/64`) | `98.4%` (`63/64`) | `-1.6 pp` |
| Final Pass | `93.8%` (`60/64`) | `92.2%` (`59/64`) | `-1.6 pp` |
| Mean Midterm Pt | — *(not emitted by `tune_weights`)* | — *(not emitted by `tune_weights`)* | — |
| Mean Final Pt | `304,051` | `299,156` | `-4,895 Pt` |
| **CRN Gate Verdict** | — | — | **REJECTED** (`-191.6 < 1.00 × 358.6`) |

### Top `センス` `PlanWeights` Shifts (`shrink_alpha=0.50`)

| Field | Base | Tuned | Ratio |
|---|---|---|---|
| `perfect` | `37.4752` | `57.3217` | `1.530x` |
| `genki` | `0.3500` | `0.5073` | `1.449x` |
| `delayed` | `0.6729` | `0.9306` | `1.383x` |
| `trig_draw` | `13.7301` | `18.3490` | `1.336x` |
| `turn_val` | `72.8523` | `95.9123` | `1.317x` |
| `play` | `1.7392` | `2.2291` | `1.282x` |
| `pct_gain_good` | `0.9775` | `1.2521` | `1.281x` |
| `pct_add_good` | `1.9263` | `2.3648` | `1.228x` |
| `debuff` | `12.0000` | `8.3793` | `0.698x` |
| `good_excess` | `28.5735` | `20.6452` | `0.723x` |
| `trig_extra_play` | `158.7471` | `114.8780` | `0.724x` |
| `good` | `105.2298` | `77.6589` | `0.738x` |
| `trouble` | `12.8000` | `9.8376` | `0.769x` |
| `boost` | `0.3480` | `0.2685` | `0.772x` |
| `trig` | `2.3302` | `1.8354` | `0.788x` |
| `focus` | `7.0721` | `5.8783` | `0.831x` |

### Diagnosis

- Although the tuned candidate won slightly more than half of individual paired seeds (`35W–29L–0T`) and nudged `>=SSS` (`15.6% → 17.2%`), it introduced tail-risk regressions: `>=SS+` fell `-10.9 pp` (`62.5% → 51.6%`), midterm pass dropped `100.0% → 98.4%`, final pass dropped `93.8% → 92.2%`, and Mean Final Pt dropped `-4,895 Pt` (`304,051 → 299,156`).
- During training, Polyak-Ruppert iterates swung widely (`+2.84%` at iter 20, `-4.97%` at iter 30, `+2.37%` at iter 50), indicating that `deals=4` across 32 snapshots is too noisy for 24-dim SPSA on `メタモルフォーゼ`; pushing `perfect` up `1.53x` while cutting `good` (`0.738x`), `focus` (`0.831x`), and `trig_extra_play` (`0.724x`) overfit the 16 training seeds at the expense of W10/W18 pass stability.
- The strict fail-closed CRN gate rejected the candidate and did not write `/tmp/loadout_metamorphose_tuned.json`.

### Automated Checks

- `python3 tools/check_policy_tags.py` — **PASS**
- `git diff --check` — **PASS**

## 5. Next Steps

- Keep `PlanWeights::sense()` for `氷渡香名江【メタモルフォーゼ】` (no `plan_weights` override promoted).
- For future Sense per-loadout SPSA passes, reduce gradient variance before re-testing: use more training snapshots/deals (`--train-seeds 32 --deals 8+`), smaller perturbation/step sizes (`--c0 0.08 --a0 0.06 --max-log-shift 0.40`), or lower-dimensional subspace tuning, and extend `tune_weights` reporting to also emit `p50`, `>=SSS+`, and Mean Midterm Pt.
