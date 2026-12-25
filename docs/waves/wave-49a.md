# Wave 49A: Plan-Parameterized Sense Heuristic Fixes (`eval_effect_value` + `value_timed`)

## 1. Goal

Promote the Wave 47A Sense (`Agitato`) Pure Heuristic improvements cleanly on top of Wave 48A's exhaustive `eval_effect_value` / `PctKind` matchers (`b1cccf90`) with **zero hardcoded card/idol names**, while resolving both Wave 47A blockers:
1. Isolate Sense-only trigger, delayed, and `PctKind` valuations via clean `PlanWeights` fields (keeping `0.0` on Logic so `白線` H2 has zero regression).
2. Price delayed `Effect::ExtraPlay` (and `Effect::Gain(Resource::Good)`) in `eval_effect_value` (`EffectEvalMode::Delayed`), and fix the `low` HP penalty so `rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection` passes alongside all `gk-exam` and `gk-produce` tests.
3. Calibrate `PctKind::Add(Resource::Good)` + delayed `Gain(Good)` so Sense Pure Heuristic closes the `なりきりデビル` drafting gap to `q_v2.npz`.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-49a.md` (committed on branch `t3/sense-plan-heuristic-fixes`).

## 3. Key Changes

- **[crates/gk-exam/src/search.rs](../../crates/gk-exam/src/search.rs):**
  - Added 7 `#[serde(default)]` `PlanWeights` fields (`0.0` on `default_plan`, `sense_timed`, `logic`, `anomaly`; calibrated on `sense()`):
    - `trig_extra_play: 80.0`, `trig_draw: 12.0` — wired into `eval_effect_value` (`EffectEvalMode::Trigger`) for `Effect::ExtraPlay` and `Effect::Draw`.
    - `delayed_extra_play: 80.0`, `delayed_gain_good: 0.7` — wired into `eval_effect_value` (`EffectEvalMode::Delayed`) for `Effect::ExtraPlay` and `Effect::Gain(Resource::Good)` (preserving Wave 48A's exhaustive `Effect`/`Resource` matchers with zero wildcards).
    - `pct_add_good: 1.0`, `pct_gain_good: 0.5`, `pct_boost_sense: 0.5` — wired into `value_timed` for `PctKind::Add(Resource::Good)`, `PctKind::Gain(Resource::Good)`, `PctKind::BoostFocus`, and `PctKind::BoostGood`.
  - Fixed `PctKind::ScoreBoost` and `PctKind::ScoreDown` expiry in `value_timed` to check `s.turn_over && !entry.fresh` (matching `engine.rs:3168`) for both `bsum` and `sb_per`/`sd_per`.
  - Fixed `RepeatEntry` (`s.repeat`) valuation in `value_timed` to use exact expiry (`s.turn_over && !rep.fresh` / `!s.turn_over && rep.fresh`), `plays_left == 0` active-window start (`win_start`), window-local `best_m`, and `rep.n * rep.uses`.
  - Disabled the `low` HP deficit penalty on the final turn (`future_turns > 0`) without the mid-exam `2.5` scale cap or redundant double-taper (diagnosing that the Wave 47A `future_turns.min(4) / 4.0` double-taper on top of `sum_k(4)` caused `rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection` to fail, while the `2.5` mid-exam cap cost `-17k` Final Pt).
- **[crates/gk-exam/tests/search_tests.rs](../../crates/gk-exam/tests/search_tests.rs):**
  - Added `wave49a_plan_parameterized_sense_heuristics_and_expiry_rules` unit test verifying Logic/Sense `PlanWeights` isolation, trigger/delayed/`PctKind` pricing, `ScoreBoost` `fresh` expiry, `RepeatNext` `plays_left == 0` expiry, and final-turn `low` zeroing.

## 4. Verification / Matched 50-Run CRN Results

### Produce CRN (`--runs 50 --deals 16 --seed 42 --workers 4 --rules-dir server/gk/exam/rules`)

| Idol / Arm | Policy | Mean Eval | p50 / p90 | Paired Δ vs Base Heur ± SE | t | W–L–T | Mid Pass (#1) | Final Pass (#1) | Mean Final Pt | `>=SS+` | `>=SSS` | `>=SSS+` |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **`Agitato` A0** · Base (`HEAD b1cccf90`) | Pure Heur | `19,202.7` | `19,029 / 21,764` | — | — | — | `100%` (`49/50`) | `96%` (`19/50`) | `359,456` | `78%` | `38%` | `0%` |
| **`Agitato` A0** · **Wave 49A (Cand 4)** | Pure Heur | **`19,707.8`** | **`19,580 / 22,512`** | **`+505.1 ± 351.1`** | **`+1.44`** | **`29W–21L–0T`** | **`100%`** (`47/50`) | **`100%` (`25/50`)** | **`409,798`** (`+50,342`, `t=+1.99`) | **`78%`** | **`48%`** | **`2%`** |
| **`Agitato` A0** · Ref (`HEAD`, Wave 46A) | `q_v2.npz` | `19,827.1` | — | `+624.4` vs Base Heur | — | — | `100%` (`48/50`) | — (`25/50`) | `403,091` | `82%` | `50%` | `0%` |
| **`白線` H2** · Base (`HEAD b1cccf90`) | Pure Heur | `17,597.8` | `17,306 / 20,878` | — | — | — | `100%` (`49/50`) | `90%` (`9/50`) | `275,307` | `42%` | `18%` | `0%` |
| **`白線` H2** · **Wave 49A (Cand 4)** | Pure Heur | **`17,621.1`** | **`17,895 / 21,645`** | **`+23.3 ± 324.1`** | **`+0.07`** | **`25W–22L–3T`** | `98%` (`49/50`) | **`94%`** (`8/50`) | **`284,522`** (`+9,215`, `t=+0.74`) | **`44%`** | **`18%`** | `0%` |

### Calibration Ablation Summary (`Agitato` A0, 50-Run CRN, `deals=16`, `seed=42`)

| Candidate | Key Settings | Mean Eval | Δ vs Base ± SE | Final Pt | Pass (Mid / Fin) | `最高傑作` | `なりきりデビル` | `rank_deletes` |
|---|---|---|---|---|---|---|---|---|
| **Cand 1** | `trig_ep=80, dgg=0.6, pag=0.9`, baseline `low` | `19,493.7` | `+291.0 ± 479.9` (`+621` ex-fail) | `395,859` | `98% / 94%` | `25/50` | `36/50` | PASS |
| **Cand 2** | Cand 1 + `low` `future_turns > 0` + `scale.min(2.5)` | `19,419.3` | `+216.6 ± 444.0` | `378,786` | `100% / 98%` | `27/50` | `33/50` | PASS |
| **Cand 3** | `trig_ep=70, dgg=0.0, pag=0.65`, `low` cap `2.5` | `19,226.6` | `+23.9 ± 439.0` | `393,819` | `100% / 94%` | `30/50` | `29/50` | PASS |
| **Cand 4 (Shipped)** | `trig_ep=80, dgg=0.7, pag=1.0`, `low` `future_turns > 0` (no `2.5` cap) | **`19,707.8`** | **`+505.1 ± 351.1`** (`t=+1.44`) | **`409,798`** | **`100% / 100%`** | **`30/50`** | **`38/50`** | **PASS** |

- **Promotion Gate:** Cleared all criteria (`Agitato` `+505.1 >= +350`, `白線` H2 `+23.3 >= -20`, all `gk-exam` & `gk-produce` tests pass).
- **Sense Pure Heuristic highlights:** Slashed the gap to `q_v2.npz` by **81%** (`-624.4 → -119.3` Eval), **surpassed `q_v2.npz` in Mean Final Pt** (`409,798` vs `403,091`, `+6,707 Pt`), hit **100% Midterm & 100% Final pass** (`50/50`), cut rests `0.46 → 0.28`, tripled `最高傑作` drafts (`10 → 30/50`), and lifted `なりきりデビル` drafts (`27 → 38/50`, vs `q_v2` `39/50`).
- **Tests & Checks:**
  - `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-exam -p gk-produce` — all passed (`0` failures, including `rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection` and new `wave49a_plan_parameterized_sense_heuristics_and_expiry_rules`).
  - `python3 tools/check_policy_tags.py` — passed.
  - `git diff --check` — clean.

## 5. Next Steps

- Run a dedicated SPSA / coordinate search on Sense `PlanWeights` (`crates/gk-exam/src/search.rs`) or test closing the remaining `-119` Eval gap (`stats 5,064 vs 5,114`, `customs 2.44 vs 3.12`) so Sense Pure Heuristic beats `q_v2.npz` outright in Mean Eval as well as Final Pt (`2×` faster) before evaluating Sense Pure Heuristic routing.
