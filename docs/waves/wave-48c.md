# Wave 48C (DRY Cleanup 1A): Unify 4× NFKC + `fix_ocr_char` Loops in `gk-produce-ui` & Fix `'别' => '別'` Drift

## 1. Goal

Eliminate the active simplified-Chinese kanji OCR drift (`'别' => '別'` present in `guard.rs` but missing from `ocr_norm.rs` and `server/gk/agent/scene.py`) and collapse all 4 duplicated hand-rolled NFKC + OCR normalization loops across `crates/gk-produce-ui` (`guard.rs`, `ocr_norm.rs`, and `screen.rs`) into one parameterized normalizer in `crates/gk-produce-ui/src/ocr_norm.rs`.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-48c.md` (committed on branch `t3/unify-ocr-normalizers`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - `crates/gk-produce-ui/src/guard.rs` (`fix_ocr_char`) mapped 13 simplified-Chinese kanji including `'别' => '別'`, while `crates/gk-produce-ui/src/ocr_norm.rs` (`fix_scene_ocr_char`) and `server/gk/agent/scene.py` (`OCR_FIXES`) only mapped 12 (missing `'别' => '別'`).
  - Four separate hand-rolled NFKC character loops existed across `guard.rs` (`norm_guard_text_inner`), `ocr_norm.rs` (`nfkc_and_ocr_fixes` / `norm_ocr`), and `screen.rs` (`norm_scene_text` and `nfkc_preserve_spaces`), duplicating width/currency/kana/voiced-mark folding.
- **[crates/gk-produce-ui/src/ocr_norm.rs](../../crates/gk-produce-ui/src/ocr_norm.rs):**
  - Consolidated the single canonical 13-entry `fix_ocr_char` (including `'别' => '別'`), `halfwidth_kana_to_full`, `compose_dakuten`, and `compose_handakuten` helpers into `ocr_norm.rs`.
  - Added `TextNormOptions` (`apply_ocr_fixes`, `apply_kata_ta`, `fold_kana_and_currency`, `fold_extended_nfkc`, `strip_spaces`, `trim_spaces`) with named presets (`OCR_PRESERVE_SPACES`, `OCR_STRIP_SPACES`, `GUARD_STRIP_SPACES`, `GUARD_PRESERVE_SPACES`, `SCENE_STRIP_SPACES`, `NFKC_PRESERVE_SPACES`) and single-pass `normalize_text(text, opts)`.
  - Routed `norm_ocr` and `strip_icon_glyphs` through `normalize_text`.
  - Added `unified_normalizer_fixes_simplified_betsu_consistently_across_modules` verifying `'别' => '別'` consistency across `ocr_norm`, `guard`, and `screen`, plus preset semantic boundaries (`KATA_TA`, ellipsis/circled folding, `NFKC_PRESERVE_SPACES`).
- **[crates/gk-produce-ui/src/guard.rs](../../crates/gk-produce-ui/src/guard.rs):**
  - Deleted duplicate `fix_ocr_char`, `is_katakana`, `halfwidth_kana_to_full`, `compose_dakuten`, `compose_handakuten`, and `norm_guard_text_inner` (`-208` net LOC).
  - Routed `norm_guard_text` and `norm_guard_text_preserve_ws` through `crate::ocr_norm::normalize_text`.
- **[crates/gk-produce-ui/src/screen.rs](../../crates/gk-produce-ui/src/screen.rs):**
  - Deleted duplicate `norm_scene_text` and `nfkc_preserve_spaces` loops (`-58` net LOC) and routed both through `crate::ocr_norm::normalize_text`.
- **[server/gk/agent/scene.py](../../server/gk/agent/scene.py) & [server/tests/agent/test_ocr_norm.py](../../server/tests/agent/test_ocr_norm.py):**
  - Synced `OCR_FIXES` to all 13 entries (`"别": "別"`) and added `test_simplified_betsu_ocr_fix_parity` covering `scene.fix_ocr`, `scene.norm`, and Rust/Python `ocr_norm`.

## 4. Verification / CRN Results

- `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-produce-ui`:
  - `src/lib.rs`: `19 passed; 0 failed`
  - `tests/guard_tests.rs`: `52 passed; 0 failed`
  - `tests/screen_tests.rs`: `80 passed; 0 failed`
  - `tests/training_receipt.rs`: `24 passed; 0 failed`
  - Total: `175 passed; 0 failed`
- `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib`: built cleanly (`target/dev-release/libgk_py.so`).
- `GK_DATA=/media/gakumas/data PYTHONPATH=<worktree>/server GK_PY_SO=<worktree>/target/dev-release/libgk_py.so python3 -m pytest -q server/tests/agent/test_ocr_norm.py server/tests/agent/test_produce_guard.py server/tests/agent/test_produce_screen_rust.py`:
  - `160 passed in 21.97s` (including `test_rust_python_parity_over_masterdata_and_rule_catalog` and `test_simplified_betsu_ocr_fix_parity`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.
- Net code diff (excluding docs): `-14` LOC total (`+330/-344`; `-54` net implementation LOC before `+40` lines of new unit tests).

## 5. Next Steps

- Orchestrator integrates `t3/unify-ocr-normalizers` and proceeds with subsequent DRY Cleanup waves.
