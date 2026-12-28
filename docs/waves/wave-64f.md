# Wave 64F: Bounded CJK-Kanji OCR Matching for `特別指導` Option Labels (Run #24 W9)

## 1. Goal

Unblock Live Run #24 (`20261228-223832-初-legend-葛城リーリヤ_Agitato_`) W9 `特別指導` Steps 53–56 (`stopped safely: screen=consult had no planned tap 4 times`, `wait_training_grid`, `reason="fresh training receipt required"`), where the `カスタマイズ実行確認` modal for `立ち位置チェック+` (`パラメータ上昇回数+`, `300 → 200` / `-100P`) was rejected because PP-OCRv5 misread `上昇回数+` as `上鼻回数+`.

## 2. Commit SHA

`pending` (branch `t3/wave-64f-training-receipt-ocr`)

## 3. Key Changes

- **Root cause:** On Step 52 (`tap_customize_confirm`, `立ち位置チェック+` `パラメータ上昇回数+` `100P`), Step 53 opened `カスタマイズ実行確認` (`/tmp/run24_agitato_paused4_scene.json`) with option fragments `"パラメータ"` + `"上鼻回数+"`. Both Python `training_debit.receipt_lines()` (`_match_option_label`) and Rust `gk-produce-ui::training_receipt::verified()` only checked exact normalized match and `fold_jp_ocr()`, so `"パラメータ上鼻回数+"` failed to match `"パラメータ上昇回数+"`; `continue_review()` consumed `tokubetsu_pending_confirm` on `ValueError("unverified training debit or effect")` and Steps 53–56 looped on `fresh training receipt required`.
- **Shared Rust matcher (`crates/gk-produce-ui/src/training_receipt.rs`, re-exported via `crates/gk-produce-ui/src/lib.rs` and `crates/gk-py/src/ocr_norm.rs` / `crates/gk-py/src/lib.rs`):**
  - Added `tokubetsu_match_option_label(observed, candidates)` and PyO3 binding `rust_tokubetsu_match_option_label`:
    1. Unique exact normalized (`norm`) match.
    2. Unique `fold_jp_ocr` match.
    3. Unique 1-character **CJK-kanji-only** edit-distance match (`kanji_only_edit_distance_one`, `\u4E00..=\u9FFF`) on folded labels of length `>= 5` chars, preserving katakana, hiragana, digits, ASCII letters, signs (`+`, `-`, `−`, `%`), and punctuation verbatim, and failing closed on any ambiguity (`edit_hits.len() != 1`).
  - Wired `training_receipt::verified()` in Rust to use `tokubetsu_match_option_label()` directly against the card's masterdata `entry.options`, so `guard_check_training` natively verifies `"パラメータ"` + `"上鼻回数+"` even without Python rewriting.
- **DRY Python consumers (`server/gk/agent/training_debit.py`, `server/gk/agent/training.py`):**
  - Replaced duplicate `_match_option_label()` in `training_debit.receipt_lines()` and fold logic in `training._option_label_matches()` with `_rust.load().rust_tokubetsu_match_option_label(...)`, keeping the picker's unambiguous sign-stripped stem fallback intact.
- **Resume recovery on parked `カスタマイズ実行確認` modal:**
  - Confirmed `produce_play(resume_campaign="20261228-223832-初-legend-葛城リーリヤ_Agitato_")` already restores the parked modal via `_restore_training_menu()` and authorizes via `training_debit.authorize_async()` + `ProduceGuard.check_training()` once `tokubetsu_match_option_label` matches `"パラメータ上鼻回数+"` cleanly (no extra resume-path workaround needed).
- **Rust modified:** Yes (`crates/gk-produce-ui`, `crates/gk-py` — rebuild `libgk_py.so` before live resume).

## 4. Verification / Results

- **Rust tests:** `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui` — `191 passed, 0 failed` (`24` unit + `57` guard + `85` screen + `25` training_receipt).
- **Isolated `tmp_path` Run #24 replay:** `produce_play(resume_campaign="20261228-223832-初-legend-葛城リーリヤ_Agitato_")` on `/tmp/run24_agitato_paused4_scene.json` + `/tmp/run24_agitato_paused4.jpg` (lineage copied to `tmp_path`, zero writes to `/media/gakumas/data/produce/runs/`):
  - `dry_run=1` → `dry_run: matching campaign checkpoint`
  - `dry_run=0` → taps `「実行する」` @ `[0.6972, 0.90625]`, reason `confirm verified training at 100P 立ち位置チェック+ パラメータ上昇回数+ 0,1,0`, Rust `guard_check_training == "allow"`.
- **Python unit tests:** `test_training.py` (`59 passed`), `test_training_debit.py` (`80 passed`: 79 existing + new `test_training_debit_run24_single_kanji_ocr_misread_and_fail_closed` covering Run #24 modal, raw Rust `guard_check_training`, and negative fail-closed tests for wrong option, 2-char corruption, sign mismatch, dropped sign, wrong P-point balance `300→210`, wrong fee `110`, wrong debit `-110`).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs`) and `git diff --check` clean.

## 5. Next Steps

- Rebuild release `libgk_py.so` (`cargo build --release -p gk-py`) and resume Live Run #24 with `resume_campaign="20261228-223832-初-legend-葛城リーリヤ_Agitato_"`.
