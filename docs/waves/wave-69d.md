# Wave 69D — Fix Stale Produce & Terminal Test Fixtures

## 1. Goal

Eliminate 4 pre-existing test-suite drift failures spotted in recent Critic reviews without weakening any safety or correctness assertions, and with zero production code changes.

## 2. Commit SHA

- Branch: `t3/wave-69d-fix-stale-tests` (`pending` — local commit)

## 3. Root Causes & Key Changes

1. **`server/tests/agent/test_produce.py`** (`test_keep_final_arms_post_final_mv_budget_normal_and_review_resume`):
   - **Root cause:** Commit `48b17d58` (Wave 61D) raised `UNKNOWN_LOADING_MAX_RETRIES` from `85` to `188` (and `UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES` to `528`), leaving subtests 1–2 at `95` MV frames (no longer exceeding `UNKNOWN_LOADING_MAX_RETRIES`) and subtest 3 at `range(95)` / `max_steps="120"` (hitting `max_steps=120` before the expected `189 step(s)` stop).
   - **Fix:** Derived `over_loading_budget = produce.UNKNOWN_LOADING_MAX_RETRIES + 10` (`198`, strictly between `UNKNOWN_LOADING_MAX_RETRIES` and `UNKNOWN_POST_PRODUCE_LOADING_MAX_RETRIES`) and `mv_max_steps = str(over_loading_budget + 30)` across all three subtests, restoring full coverage of both positive post-final MV survival and negative bounded-retry stop.

2. **`server/tests/agent/test_terminal.py`** (12 failures across 2 root causes):
   - **Root cause (9 tests):** Bare `SimpleNamespace(produce_terminal=...)` / `SimpleNamespace(parse_event_choices=...)` stubs patched over `_rust.load()` lacked `rust_strip_icon_glyphs` and `rust_fold_jp_ocr` required by `ocr_norm`.
   - **Root cause (3 tests — `test_terminal_training_adlib_accepts_lesson_add_and_focus_add`, `test_terminal_setup_null_rental_support_and_missing_optional_fields`, `test_terminal_evaluate_allows_missing_or_disabled_model_with_heuristic_fallback`):** Hardcoded memory indices (`174`, `44`, `50`) in setups validated by `gk_produce::formation::restore_setup` drifted when live `$GK_DATA/inventory/memories.json` was updated with newly scanned memories.
   - **Fix:** Added DRY `_stub_rust(**overrides)` delegating non-overridden attributes to the real `gk_py` extension module and replaced all bare `NS(produce_terminal=...)` / `NS(parse_event_choices=...)` stubs; added `_live_plan_memories(plan)` to bind 4 valid plan-matching memories dynamically from `$GK_DATA/inventory/memories.json` in the 3 live-Rust tests.

3. **`crates/gk-produce/tests/wave10d_schedule.rs`** (plus DRY sharing via `crates/gk-produce/tests/common/mod.rs` and `crates/gk-produce/tests/wave10c_inner.rs`):
   - **Root cause (2 failures):**
     - `lossless_shared_caches_and_lpt_bit_exact_against_pre_wave10d_goldens` still carried pre-Wave-60A lossless golden tables for `W8 none` / `W13 none` / `W17 none` / `W17_GREEDY none` (whereas `wave10c_inner.rs` had already been updated in Wave 60A `5b60a8ea`).
     - `stage1_two_step_halving_wide_menu_and_fast_inner_wiring` still expected W17 `s1b_max` of `7` (`Balanced`) and `6` (`SemiFast`), whereas commit `b23d0af4` intentionally widened W17 (`!mid_campaign`) `max_survivors` in `crates/gk-produce/src/sim/terminal.rs` to `12` (`Balanced`) and `10` (`SemiFast`).
   - **Fix:** Extracted the 4 shared Wave 60A lossless golden constants (`GOLDEN_W8_NONE`, `GOLDEN_W13_NONE`, `GOLDEN_W17_NONE`, `GOLDEN_W17_GREEDY_NONE`) into `crates/gk-produce/tests/common/mod.rs` and reused them in both `wave10c_inner.rs` and `wave10d_schedule.rs` (preventing future drift); updated W17 `s1b_max` in `wave10d_schedule.rs` to `12` / `10`.

4. **`crates/gk-produce/tests/loadout_tests.rs`** (`live_inventory_recovers_logic_memories_without_false_positives`):
   - **Root cause:** Hardcoded raw array indices (`[0, 1, 3, 18, 37]` for `葛城リーリヤ【白線】` `もう怖くないから+`, `[112, 113]` for `藤田ことね` `アルバイター`) shifted when newly scanned `センス` / `アノマリー` memories were prepended to live `/media/gakumas/data/inventory/memories.json`.
   - **Fix:** Replaced hardcoded indices with dynamic signature-card selection over the entire live inventory (verifying every `もう怖くないから` memory resolves to `ロジック` / `葛城リーリヤ【白線】` with `>= 5` present, and every `アルバイター` memory resolves to `ロジック` / `藤田ことね*` with `>= 2` present, while keeping `logic_count >= 100` and zero-false-positive exclusive-card checks intact).

## 4. Verification / Results

- `pytest server/tests/agent/test_produce.py -k "test_keep_final_arms_post_final_mv_budget" -q`: **1 passed, 345 deselected**
- `pytest server/tests/agent/test_terminal.py -q`: **38 passed, 0 failed**
- `GK_DATA=/media/gakumas/data cargo test --profile dev-release -p gk-produce --test wave10d_schedule --test wave10c_inner --test loadout_tests`:
  - `loadout_tests`: **10 passed, 0 failed**
  - `wave10c_inner`: **4 passed, 0 failed**
  - `wave10d_schedule`: **3 passed, 0 failed, 2 ignored**
- `python3 tools/check_policy_tags.py`: **81 policy IDs match the decision policy**
- `git diff --check`: clean
- Rust production code modified: **No** (test-only + wave docs)

## 5. Next Steps

- Ready for Critic review and integration into `main`.
