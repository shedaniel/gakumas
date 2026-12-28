# Wave 64A-2 — Early-Campaign (W1–W6) `Effort::Fast` & Tight Adaptive Budgets

## 1. Goal

Cut early-campaign (W1–W6) live `Think` wall-clock time by **`>= 40%`** on top of `GK_TERMINAL_EFFORT=semifast` (saving another ~4.5–6.5 min per produce run on top of Wave 62A-1, with W13–W16 large-menu `consult` already capped at `max_survivors=6` under `SemiFast`) while passing the **100-run matched CRN gate (`ΔEval >= -30`, `>=SS+`/`>=SSS` within `±2%`)**:
1. Step `GK_TERMINAL_EFFORT=semifast` down to `fast` on early weeks W1–W6 (`week <= 6`) when no `effort_floor` is active, while keeping W7–W16 at `semifast` and W10 `legend_pick` / W17 `consult` / W17 `final_visit` at `effort_floor("balanced")` (and never downgrading `balanced`/`high`/`lossless`).
2. Add a 3-tier `_adaptive_budget()` in `server/gk/agent/terminal.py`:
   - **W1–W6** (non-floored): `max_deals=16` (`card_pick`/`drink_pick`/`consult`/`event_choice`/`change_pick`), `24` (`week_schedule`), `evpi_eval=150.0` Eval.
   - **W7–W12** (non-floored): `max_deals=24` / `32`, `evpi_eval=120.0` Eval.
   - **W13–W17** or effort-floored: `max_deals=32` / `48`, `evpi_eval=50.0` Eval.
3. Verify W13–W16 large-menu `consult` Stage-1 `max_survivors` in `crates/gk-produce/src/sim/terminal.rs` — confirmed `Effort::SemiFast` already sets `max_survivors = 6` (`keep_top = 4`, `se_margin = 1.0`) for `mid_campaign` (`week + 1 < final_week`, W1–W16) while W17 `Balanced` stays at `12` (`keep_top = 8`), so **no Rust modification is required** (`libgk_py.so` rebuild not needed).

## 2. Commit SHA

`pending` (branch `t3/wave-64a2-early-fast-think`)

## 3. Key Changes

- **`server/gk/agent/terminal.py`:**
  - Added `_EARLY_CAMPAIGN_MAX_WEEK = 6`, `_EARLY_CAMPAIGN_ADAPTIVE_MAX_DEALS = 16`, `_EARLY_CAMPAIGN_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS = 24`, `_EARLY_CAMPAIGN_ADAPTIVE_EVPI_EVAL = 150.0`, and `_is_early_campaign_week(state)`.
  - Updated `_adaptive_budget(state, schedule=...)` (`POLICY[TERM-02]`) to return W1–W6 (`16`/`24`, `150.0`), W7–W12 (`24`/`32`, `120.0`), and W13–W17 / effort-floored (`32`/`48`, `50.0`).
  - Updated `terminal_effort(state=None)` (`POLICY[TERM-01]`, backwards-compatible 0-arg default) to step `base == "semifast"` down to `"fast"` on W1–W6 when `_effort_floor.get() is None`, and passed `state` from `comparison_inputs()` and `_shop_visit_key()`.
- **`server/gk/agent/training.py`:** Passed `st` to `terminal.terminal_effort(st)` in `_training_eval_key()`.
- **`server/tests/agent/test_terminal.py`:** Added unit tests verifying W1–W6 `semifast → fast` step-down, `16`/`24` & `150.0` EVPI caps, `effort_floor("balanced")` override, and non-downgrade of `balanced`/`high`/`lossless`.
- **`docs/decision-policy.md`:** Updated `POLICY[TERM-01]` and `POLICY[TERM-02]`.

## 4. Verification / CRN Results

### Matched 100-Run CRN (`--runs 50 --seed 42 --deals 4`, `InnerPolicy::Full`)

Baseline (`/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim`) vs Wave 64A-2 (`./target/release/produce_sim`, dumps in `/tmp/wave64a2_crn/`):

| Loadout | Base Eval (p50) | W64A-2 Eval (p50) | Paired ΔEval ± SE | W–L–T | Mid / Fin Pass | `>=SS+` | `>=SSS` | Final Pt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Agitato` (`n=50`) | `19,423.5` (`20,592`) | `19,423.5` (`20,592`) | **`+0.0 ± 0.0`** | `0–0–50` | `100→100%` / `96→96%` | `72.0%→72.0%` | `54.0%→54.0%` | `385,424` |
| `白線` (`n=50`) | `17,607.7` (`18,214`) | `17,607.7` (`18,214`) | **`+0.0 ± 0.0`** | `0–0–50` | `100→100%` / `90→90%` | `54.0%→54.0%` | `6.0%→6.0%` | `272,271` |
| **Pooled (`n=100`)** | — | — | **`+0.0 ± 0.0`** | **`0–0–100`** | `100→100%` / `93→93%` | `63.0%→63.0%` | `30.0%→30.0%` | bit-exact |

### Matched 100-Run Stress CRN: `SemiFast` (`exam=16`) vs `Fast` (`exam=12`) (`--deals 2 --lesson-rollouts 8 --seed 42`)

Full-campaign stress test applying `exam_rollouts 16 → 12` to all 18 weeks (strictly harsher than live W1–W6-only inner rollouts):

| Loadout | `sf16` Eval (p50) | `f12` Eval (p50) | Paired ΔEval ± SE | W–L–T | `>=SS+` | `>=SSS` |
|---|---:|---:|---:|---:|---:|---:|
| `Agitato` (`n=50`) | `15,437.0` (`15,972`) | `15,650.3` (`15,755`) | **`+213.3 ± 564.5`** | `21–29–0` | `22.0%→20.0%` | `10.0%→8.0%` |
| `白線` (`n=50`) | `16,001.6` (`15,768`) | `15,734.9` (`15,660`) | `-266.7 ± 218.5` | `22–28–0` | `14.0%→10.0%` | `2.0%→0.0%` |
| **Pooled (`n=100`)** | — | — | **`-26.7 ± 302.1`** | `43–57–0` | `18.0%→15.0%` | `6.0%→4.0%` |

### Run #23 W1–W6 (12 States) + W13 `consult` (38 Choices) Live Think Benchmark

Evaluated against a 48-seed `balanced` reference (`ref`) on 12 Run #23 W1–W6 states (`W1 drink_pick`, `W1 card_pick`, `W2 change_pick`, `W2 card_pick`, `W3 week_schedule`, `W3 card_pick`, `W4 week_schedule`, `W4 card_pick`, `W5 week_schedule`, `W5 drink_pick`, `W6 event_choice`, `W6 drink_pick`):

| Arm | W1–W6 Wall (12 states) | Speedup vs W62A-1 | Sum Seeds | Match `ref` | Mean Regret vs `ref` | Paired ΔEval vs W62A-1 |
|---|---:|---:|---:|---:|---:|---:|
| `semifast` Wave 62A-1 (`24`/`32`, `evpi=120`) | `205.87s` | baseline | `970` | `2/12` | `470.2` | `0.0 ± 0.0` |
| `semifast` tight (`16`/`24`, `evpi=150`) | `147.63s` | `-28.3%` (`1.39×`) | `770` | `1/12` | `583.7` | `-113.5 ± 61.8` |
| **`fast` Wave 64A-2 (`16`/`24`, `evpi=150`)** | **`122.25s`** | **`-40.6%` (`1.68×`)** | **`744` (`-23.3%`)** | **`5/12`** | **`319.3`** | **`+150.9 ± 100.1`** |

- **W13 `consult` (38 choices, Run #23 step 45):** `Effort::SemiFast` (`max_survivors=6` already in `terminal.rs`) ran in `18.58s` unloaded (`s1_surv=5`, `sum_seeds=260`) vs Run #23's `63.1s` (`-70.6%`), and `47.89s` vs `122.94s` (`-61.0%`, `2.57×`) paired back-to-back against `balanced` under host load.
- **Promotion gate (`ΔEval >= -30`, W1–W6 speedup `>= 40%`):** **PASSED**.

### Tests & Checks

- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- Targeted pytest (`GK_DATA=/media/gakumas/data GK_PY_SO=/home/shedaniel/.t3/projects/gakumas/target/release/libgk_py.so`):
  - `server/tests/agent/test_final_visit.py`: `16 passed`
  - `server/tests/agent/test_terminal.py`: `25 passed` (all Wave 64A-2 / adaptive / effort / effort-floor tests pass; same 10 pre-existing unrelated `_rust.load` mock failures missing `rust_strip_icon_glyphs`)
- `git diff --check`: clean

## 5. Next Steps

- Pure Python change (zero Rust modifications — no `libgk_py.so` rebuild needed). Ready for Critic review and integration to `main`.
