# Wave 49D — DRY Cleanup 1C: Delegate Duplicated `training_receipt.rs` Parsers via `gk-py`

## Goal

Eliminate duplicated pure `特別指導` receipt/debit parsers in Python (`server/gk/agent/training_debit.py` and `server/gk/agent/training.py`) by making `crates/gk-produce-ui/src/training_receipt.rs` the single source of truth via `crates/gk-py/src/produce.rs` (`extract_py_elem` / `py_any_to_scene`) while preserving 100% exact fail-closed guard behavior and all Python-only preprocessing (`strip_leading_stat_icon`, `receipt_lines` wrap-tail orphan button filtering, OpenCV `tile_evidence`/`zero_cost_glyph`).

## Commit SHA

Committed on branch `t3/delegate-training-receipt-parsers` (see `docs/waves/README.md` / git log).

## Key Changes

- **`crates/gk-produce-ui/src/training_receipt.rs` & `lib.rs`:**
  - Made `fold_blurred_hud_digits` `pub` and re-exported it.
  - Added `is_provable_transition(entry, prev_counts, next_picks, allow_zero_tile)` mirroring `training_debit.provable_option` (including `好調消費0ターン` zero-tile gate and variant-collision uniqueness checks).
  - Added `find_balance_row(elements, title_cy, execute_cy)` mirroring `training_debit._balance_row` (sole `→` row or arrowless adjacent numeric button pair with strict same-row count == 2).
  - Added `extract_training_success_matches(elements)` returning `(element_index, Option<joined_text>)` pairs so Python preserves exact `El` metadata/raw text on single-line hits and rewritten text on wrapped hits; routed `extract_training_success_lines` through it.
  - Added Rust unit tests covering `fold_blurred_hud_digits`, `find_balance_row`, `is_provable_transition`, and `extract_training_success_matches`.
- **`crates/gk-py/src/produce.rs` & `lib.rs`:**
  - Exposed `training_fold_blurred_hud_digits`, `training_provable_option`, `training_find_balance_row`, and `training_success_matches` (using Wave 49B's `py_any_to_scene` / `extract_py_elem`).
- **`server/gk/agent/training_debit.py` (`-141` net LOC; `+25 / -166`):**
  - Delegated `_fold_blurred_hud_digits`, `provable_option`, `_balance_row`, and `_success_lines` to `gk-py`.
  - Preserved all Python-only logic (`receipt_lines`, `strip_leading_stat_icon`, wrap-tail orphan button filtering, `TRAINING_ZERO_TILE` flag forwarding, and OpenCV checks).
- **`server/gk/agent/training.py` (`-51` net LOC; `+3 / -54`):**
  - Delegated `option_label` and `group_preview_rows` to existing `gk-py` bindings (`rust_tokubetsu_option_label`, `rust_group_preview_rows`).
- **Net LOC:** `-192` net Python LOC (`-141` in `training_debit.py`, `-51` in `training.py`); `+128` net total code LOC across 6 files (`+366 / -238`, including `+60` lines of new Rust unit tests and `+47` lines of PyO3 bindings).

## Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-produce-ui`: **177 passed, 0 failed** (`21` unit + `52` `guard_tests` + `80` `screen_tests` + `24` `training_receipt`).
- `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib`: **succeeded with 0 warnings**.
- `/usr/bin/python3 -m pytest -q server/tests/agent/test_training_guard.py server/tests/agent/test_training_debit.py server/tests/agent/test_ocr_norm.py server/tests/agent/test_training_zero.py`: **163 passed** (the 2 `websockets`-importing tests in `test_training_debit.py` failed only on system Python lacking `websockets` and passed **2/2** under `uv run --project server --with pytest`, giving **165/165 passed**).
- `uv run --project server --with pytest -- python -m pytest -q server/tests/agent/test_training_menu.py server/tests/agent/test_training_journey.py`: **53 passed, 0 failed**.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Continue DRY cleanup waves or port stabilized `receipt_lines` helpers into `gk-produce-ui` if needed.
