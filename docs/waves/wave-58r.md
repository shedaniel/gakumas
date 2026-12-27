# Wave 58R — Fix W9 `特別指導` Zero-Cost Omission Preview & Split Option Button OCR (`ゆめみごこち+`, Run #18)

## 1. Goal

Diagnose and fix Live Run #18 (`20261227-064514-初-legend-葛城リーリヤ_白線_`) W9 `特別指導` customize preview pause on `ゆめみごこち+` (`好印象コスト値-`, `40P`, `P=250`), which stopped safely with:
1. Steps 8–10: `wait_training_grid` — `"training preview does not match the requested effect and debit"`
2. Step 11: `wait_training_grid` — `"training price or label not corroborated"`

Also ensure the follow-up `カスタマイズ実行確認` debit modal (`実行する` → `250 → 210`, `好印象消費0` omitted with `0` tile glyph) passes `training_debit.verify()`, `authorize()`, `plan()`, and Rust `guard_check_training` cleanly when resumed. Zero hardcoded card/idol names or pixel coordinates.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-training-zero-cost-preview`).

## 3. Root Cause & Key Changes

- **Root cause #1 (Zero-cost omission preview & debit/guard hardcoded to `好調消費0ターン`):**
  - When a `特別指導` customization reduces a standalone resource cost to `0` (`好印象消費1 → 好印象消費0` on `ゆめみごこち+`), the game omits the `好印象消費` text line from the after-card preview and renders a `0` cost glyph on the bottom-right corner of the card tile.
  - Existing Wave 57C zero-cost handling (`server/gk/agent/training.py` `_changed_preview()` and `_verified_current()`, `server/gk/agent/training_debit.py` `_measured_cost()`, and `crates/gk-produce-ui/src/training_receipt.rs` `verified()` and `is_provable_transition()`) hardcoded `"好調消費1ターン"` / `"好調消費0ターン"` and `"ExamParameterBuff"`, rejecting `"好印象消費1"` → `"好印象消費0"` (`"ExamReview"`), `"やる気消費1"` → `"やる気消費0"` (`"ExamCardPlayAggressive"`), and `"全力値消費1"` → `"全力値消費0"` (`"ExamFullPowerPoint"`).
  - `training.zero_cost_glyph(frame, tile)` already matched the `0` glyph on `ゆめみごこち+`'s after-card tile (`tile 1`) and returned `None` on the before-card tile (`tile 0`).
- **Root cause #2 (Split option button OCR `'?'`):**
  - On `/tmp/run18_hakusen_w9c_scene.json`, the left option button (`box=[0.0593, 0.6281, 0.2741, 0.0708]`, `state="primary"`) OCR'd as `'?'`, while `'好印象コスト値-'` (`[0.0611, 0.6375, 0.2667, 0.0312]`) and `'40'` (`[0.1852, 0.6781, 0.0574, 0.024]`) appeared as separate `text` elements geometrically contained inside that button's box.
  - `_picker()` and `plan_menu()` did not reconstruct placeholder/icon-only option buttons from their contained text elements, and `_picker()`'s merged-button check skipped when a corroborating price text element was also present.
- **`server/gk/agent/training.py`:**
  - Added `_is_standalone_zero_cost_line()` and `_zero_cost_omission_remaining()` generalizing standalone resource-cost-to-zero omissions (`<res>消費N[ターン] → <res>消費0[ターン]`, rejecting conditional lines with trailing text, resource mismatches, non-zero targets, single-line cards, or remaining-line mutations) and wired them into `_changed_preview()` (still requiring exact `costs == ["0"]` on tile bottom-right + strict `_preview_matches` of all remaining lines) and `_verified_current()` (still requiring `zero_cost_glyph(frame, tile)`).
  - Added fail-closed `_reconstruct_split_option_button()` (strictly matching a sole non-overlapping placeholder/icon-only button whose bounding box contains the label and price text elements with no stray/conflicting column text) and wired it into `_picker()` (failing closed rather than falling back to uncontained bare text when a placeholder button is present) and `plan_menu()`, plus allowed merged-button matching when `values == [str(step["cost"])]`.
- **`server/gk/agent/training_debit.py`:**
  - Generalized `_measured_cost()` to use `_is_standalone_zero_cost_line()` and `_zero_cost_omission_remaining()` (supporting both initial and prior-variant transitions) while preserving `TRAINING_ZERO_TILE`, exact remaining lines, and `zero_cost_glyph(frame, tiles[0])`.
- **`crates/gk-produce-ui/src/training_receipt.rs`:**
  - Added `zero_cost_resource()` and `matches_positive_cost_line()` mapping standalone zero-cost lines (`好調消費0ターン`, `好印象消費0`, `やる気消費0`, `全力値消費0`, `絶好調消費0`) to their exact master resource IDs (`ExamParameterBuff`, `ExamReview`, `ExamCardPlayAggressive`, `ExamFullPowerPoint`, `ExamParameterBuffMultiplePerTurn`) and wired them into `verified()` and `is_provable_transition()` (**Rust modified — rebuild `libgk_py.so`**).
- **Tests:**
  - Added `is_provable_transition_generalizes_standalone_zero_cost_resources` in `crates/gk-produce-ui/src/training_receipt.rs`.
  - Added `test_run18_w9_yumemigokochi_zero_cost_omission_and_split_option_button` in `server/tests/agent/test_training.py`.
  - Added `test_run18_w9_yumemigokochi_zero_cost_debit_and_guard` in `server/tests/agent/test_training_debit.py`.

## 4. Verification Results

- **Read-only Run #18 W9 replay** (`/tmp/run18_hakusen_w9c_scene.json` + `/tmp/run18_hakusen_w9c_end.jpg`, zero game taps):
  - Both post-`campaign_state.restore("20261227-064514-初-legend-葛城リーリヤ_白線_")` (`scout_scene`) and live-in-session (`training.plan_menu`) cleanly plan tapping `実行する` (`tap_customize_confirm`, `"review ゆめみごこち+ 好印象コスト値- for 40P"`, `delta_vs_base=+880.0`) with `ProduceGuard.check_tap == "allow"`.
  - Follow-up `カスタマイズ実行確認` modal (`ゆめみごこち+`, `好印象コスト値-`, `40P`, `250 → 210`, `好印象消費0` omitted + `0` tile glyph) passes `provable_step`, `_measured_cost`, `verify`, `authorize`, `plan`, and Rust `ProduceGuard.check_training == "allow"`, while rejecting missing `重複不可` and mutated effects.
- **Rust tests & build:**
  - `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: **183 passed** (`22` unit + `52` guard + `84` catalog/screen + `25` training_receipt).
  - `cargo build --release -p gk-py --lib`: clean release build.
- **Python tests & checks:**
  - `pytest server/tests/agent/test_training.py server/tests/agent/test_training_guard.py server/tests/agent/test_training_debit.py server/tests/agent/test_training_zero.py -q`: **165 passed** (zero regressions on Wave 57C `存在感+` or Wave 58O/58P/58Q `ファンシーチャーム+`).
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** Yes (`crates/gk-produce-ui/src/training_receipt.rs` — rebuild `libgk_py.so` on main before restarting `gk-gateway`).

## 5. Next Steps

- Integrate branch `t3/fix-training-zero-cost-preview` into `main`, rebuild `target/release/libgk_py.so` (`cargo build --release -p gk-py --lib`), restart `gk-gateway`, and resume Live Run #18 from W9 `特別指導`.
