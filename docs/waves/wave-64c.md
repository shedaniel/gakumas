# Wave 64C — Schedule-Driven Pre-Exam No-Op Rest & Deterministic Single-Solve W17 `特別指導`

## 1. Goal

1. Eliminate mathematical no-op pre-exam `休む` selections (such as Run #23 W08 at `34/45` HP, where W09 is `special_guidance` and W10 `midterm_exam` auto-recovers `+31` HP) using a single schedule-driven Rust helper (`is_noop_pre_exam_rest`) shared across Rust and Python while preserving any active `MapEvent::Rest` (`start_refresh` / `休む選択`) trigger.
2. Eliminate 63× redundant inner training solves and cross-seed customization policy noise on W17 `特別指導` (`Choice::Activity { name: "training" }`) by pre-solving `finish_training` once at `>= 24` deals with a fixed deterministic seed and tightening W17 `final_visit` adaptive EVPI (`evpi_eval=20.0`).

## 2. Commit SHA

- Branch: `t3/wave-64c-noop-rest-and-w17-training` (`pending` — local commit)

## 3. Key Changes

- **Rust (`crates/gk-produce/src/activity.rs`, `crates/gk-produce/src/sim/memo.rs`):**
  - Added shared `pre_exam_stamina_after()` (reused by `memo::pre_exam_stamina`) and schedule-driven `is_noop_pre_exam_rest(week, stamina, max_stamina, master, has_rest_trigger)`: walks `w = week + 1 ..= total_weeks`, stops at the first `midterm_exam` / `final_exam`, rejects any intervening stamina-costing step (anything outside `special_guidance`, `consult`, `allowance`), and returns `true` iff `!has_rest_trigger` and `stamina + floor(max_stamina * before_audition_refresh_stamina_recovery_permil / 1000) >= max_stamina`.
  - Wired `is_noop_pre_exam_rest` into `activity::menu()` to omit `Venue::Rest` when a non-rest `Venue::Consult` is available and no `MapEvent::Rest` trigger is active.
- **Rust (`crates/gk-produce/src/sim/terminal.rs`):**
  - Kept explicit `Choice::Activity { name: "rest" }` legal on ordinary activity weeks when `s.stamina < s.max_stamina && s.rests_left() > 0`.
  - Added `PreSolvedW17Training` + `pre_solve_w17_training()`: when `week + 1 == final_week`, `special_guidance` is scheduled, `final_exam` is next, and `!has_active_trigger(CustomizeStart) && !has_active_trigger(Customize)`, pre-solves `finish_training(week)` once before the outer seed loop with fixed seed `mix_seed(0x5731_3754, week as u64, 1)` and `deals = max(24, inner_deals)` (`InnerPolicy::Full`), reusing the resulting `(p_points, trained, custom_count)` across all outer exam seeds and adaptive refinement rounds.
- **Rust PyO3 (`crates/gk-py/src/produce.rs`):**
  - Exposed `PyProduceMaster.is_noop_pre_exam_rest(week, stamina, max_stamina, has_rest_trigger=False)` so Rust is the single source of truth.
- **Python (`server/gk/exam/produce_master.py`, `server/gk/agent/final_visit.py`, `server/gk/agent/produce.py`):**
  - Added `produce_master.is_noop_pre_exam_rest()` and cached `produce_master.has_rest_trigger(supports=..., items=...)` (reading `supports.json` and `items.json` with zero hardcoded names).
  - Replaced W17-only `_is_noop_final_rest` in `final_visit.py` with `is_noop_pre_exam_rest(st, ...)` and lowered `_W17_ADAPTIVE_EVPI_EVAL = 20.0` in `indexed_forecast()`.
  - Filtered no-op `"rest"` in `produce.py` `week_schedule` when `consult`/`special_guidance` is active so W08 (`>= 14/45` HP) hits the existing `"sole_legal_option"` fast path immediately.

## 4. Verification / CRN Results

- **Rust unit & integration tests:**
  - `GK_DATA=/media/gakumas/data cargo test -p gk-produce --lib`: **148 passed, 0 failed, 3 ignored** (including new `noop_pre_exam_rest_schedule_and_triggers` and `w17_deterministic_training_single_solve_matches_direct_and_respects_triggers`).
  - `GK_DATA=/media/gakumas/data cargo test --release -p gk-produce --test wave10c_inner`: **4 passed, 0 failed** (all lossless snapshots bit-exact).
- **Python unit tests:**
  - `test_final_visit.py` + `test_produce.py -k "rest or final_visit or noop"`: **22 passed, 0 failed** (including W08 `14/45` `sole_legal_option`, W08 `13/45` MC, active `start_refresh` support preservation, and `evpi_eval=20.0`).
- **64-seed CRN (`produce_sim --loadout /media/gakumas/data/produce/loadout_agitato.json --runs 64 --seed 1000`):**
  - Baseline (`fe9ee8eb`): `mean=19,320.5`, `wall=179.47s`
  - Wave 64C: `mean=19,320.5`, `wall=172.52s` (`-3.9%`)
  - Paired CRN delta: **`+0.0 ± 0.0 SE` (`0/64` regressions)**.
- **Run #23 Saved-Frame Replays (release `libgk_py.so`, `GK_TERMINAL_EFFORT=semifast`):**
  - **W08 (`20261228-184321` step 247, `34/45` HP, `630 P`):** Live baseline spent `15.1s` in MC and mistakenly picked `rest`; Wave 64C selects **`consult`** via **`sole_legal_option`** (skipped terminal MC, `0` MC deals).
  - **W17 (`20261228-202431` step 135):**
    - Baseline release (`evpi_eval=50.0`): `21.40s`, `64` deals, `consult` `+195.7 ± 285.5 SE` (`z=0.69`), `special_guidance` mean `17,616.7`.
    - Wave 64C release (single-solve 24-deal training + `evpi_eval=20.0`): **`20.12s` (`-6.0%`)**, **`128` deals (`2×`)**, `consult` **`+273.0 ± 232.6 SE` (`-18.5%` SE, `z=1.17`)**, `special_guidance` mean `17,754.4` (`+137.7` Eval from higher-precision deterministic training solve).
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Rebuild and install release `libgk_py.so` before the next live run (`Rust modified: Yes`).
