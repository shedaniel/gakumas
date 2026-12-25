# Wave 49B: DRY Cleanup 1D — Retire Dead `_py_*` Fallbacks in `ocr_norm.py` & Deduplicate `gk-py` Dict/Box Helpers

## 1. Goal

1. Retire legacy pure-Python `_py_*` fallback implementations in `server/gk/agent/ocr_norm.py` now that `gk_py` (`gk-produce-ui::ocr_norm`) is a required compiled dependency everywhere in the repo, while preserving `fold_latin_diacritics` (which has no Rust counterpart).
2. Consolidate duplicated Python dict / box / scene-element extraction boilerplate and `PyExam` search setup helpers across `crates/gk-py/src/{lib.rs,ocr_norm.rs,produce.rs}` with zero behavioral change.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-49b.md` (committed on branch `t3/retire-ocr-fallbacks`).

## 3. Key Changes

- **[server/gk/agent/ocr_norm.py](../../server/gk/agent/ocr_norm.py)** (`-248` net LOC; `+13 / -261`):
  - Removed `_rust_fn` and all 7 dead pure-Python fallback implementations (`_py_strip_icon_glyphs`, `_py_fold_dakuten`, `_py_collapse_double_plus`, `_py_fold_jp_ocr`, `_py_match_canonical`, `_py_is_aligned_icon_glyph`, `_py_parse_pct_with_icon`) along with their unused regexes/tables (`_EXPLICIT_ICON_GLYPHS`, `_PRESERVED_SYMBOLS`, `_JP_OCR_CONFUSABLES`, etc.).
  - Routed all 7 Rust-backed helpers directly through `_rust.load().rust_*`, matching `produce_guard.py` / `produce.py`.
  - Retained `fold_latin_diacritics` intact (pure Python; no Rust counterpart).
- **[server/tests/agent/test_ocr_norm.py](../../server/tests/agent/test_ocr_norm.py)** (`-112` net LOC; `+28 / -140`):
  - Removed `_py_*` parity calls and `_rust_fn` monkeypatching while retaining full behavioral coverage (all 12 `gk_py` symbols, full `U+3040..U+30FF` kana dakuten folding, NFKC edge cases, exact `f64` boundary checks, `frozenset` vs `str` exclude semantics, `特別指導` box parsers, `'别' -> '別'` parity with `scene.norm`/`scene.fix_ocr`, and idempotency across `>=500` real masterdata/rule catalog strings).
- **[crates/gk-py/src/lib.rs](../../crates/gk-py/src/lib.rs)**, **[crates/gk-py/src/ocr_norm.rs](../../crates/gk-py/src/ocr_norm.rs)**, **[crates/gk-py/src/produce.rs](../../crates/gk-py/src/produce.rs)** (`-214` net LOC across `crates/gk-py/src/`; `+247 / -461`):
  - Added shared crate-internal helpers in `crates/gk-py/src/lib.rs`: `dict_get_opt`, `dict_get_or`, `dict_get_str`, `attr_get_str`, `extract_box_opt_f64`, `box_f64_to_f32`, `RawPyElem`, and `extract_py_elem`.
  - Replaced the 3 duplicated 85–125-line Python element extractors (`ocr_norm.rs::{py_elem_to_ocr_box, py_elem_to_item}` and `produce.rs::py_elem_to_scene_item`) and duplicate box extractors with thin wrappers around `extract_py_elem`, preserving exact `f64` precision for `is_aligned_icon_glyph` and exact `dict`/`str` default-box semantics for `SceneItem`.
  - Simplified `parse_battle_utility_py` using `dict_get_opt` / `dict_get_or`, and deduplicated `PyExam::{resolve_objective, state_with_utility}` across all `PyExam` search entry points (`evaluate`, `beam_evaluate`, `nested2_evaluate`, `endgame_evaluate`, `evaluate_spread`, `evaluate_choices`, `play_game`).
- **Net code change:** `-574` LOC (`+288 / -862`; `-462` net impl LOC across `server/gk/agent/ocr_norm.py` and `crates/gk-py/src/`).

## 4. Verification / CRN Results

- `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib`: succeeded cleanly (`0 warnings`, `0 errors`).
- `GK_DATA=/media/gakumas/data PYTHONPATH=<worktree>/server GK_PY_SO=<worktree>/target/dev-release/libgk_py.so /usr/bin/python3 -m pytest -q`:
  - `server/tests/agent/test_ocr_norm.py`, `server/tests/agent/test_produce_guard.py`, `server/tests/agent/test_produce_screen_rust.py`: **160 passed, 0 failed**.
  - `server/tests/exam/test_rust_search.py`: **33 passed, 1 pre-existing failure** (`test_real_stage_snapshots_value_and_search`, which compares `exam.heuristic_value()` against `search.value(s, 'ロジック')` on live `GK_DATA/road/stages` snapshots; untouched by this wave).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/retire-ocr-fallbacks` into `main` alongside sibling DRY cleanup waves.
