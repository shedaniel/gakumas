# Wave 67S: Strip cross-fragment inline stat icon in `training_debit.receipt_lines()` (Run #27 W17)

## Goal
Fix Live Run #27 (`20261229-122327-初-legend-氷渡香名江_メタモルフォーゼ_`, step 23) W17 `特別指導` `カスタマイズ実行確認` `GUARD BLOCKED [blind_confirm]: unverified training payment or wrong confirmation (matched='実行する')` on `深呼吸+` (`好調+`, `40P`, `420 -> 380`, `0,1,2`).

## Commit SHA
`pending` (branch `t3/wave-67s-training-receipt-icon-glyph`)

## Root Cause
Running `training_debit.receipt_lines(view)` and Rust `guard_check_training` directly on `/tmp/run27_meta_paused4_scene.json` isolated the exact mismatch between `training._preview_matches()` and `training_debit.receipt_lines()`:
- On the `深呼吸+` confirmation modal, PP-OCR read the inline blue `好調` diamond icon between `集中が3以上の場合、` and `好調` as a separate text box `{"kind": "text", "box": [0.7444, 0.4458, 0.0815, 0.0469], "text": "日"}`, with `5ターン` wrapped onto the next visual row.
- `training._preview_matches()` joined the wrapped rows (`集中が3以上の場合、日好調5ターン`) and called `training.strip_inline_stat_icons()` on the **joined** line (`集中が3以上の場合、日好調5ターン` → `集中が3以上の場合、好調5ターン`), so `debit.verify()` passed and planned `実行する`.
- `training_debit.receipt_lines()` only called `training.strip_inline_stat_icons()` **per fragment** when building `joined_clean` and never on the concatenated `joined_clean`. Because `"日"` alone is not followed by a stat keyword until concatenated with `"好調"`, `receipt_lines()` failed to merge the 4 fragments and left `"集中が3以上の場合、"` / `"日"` / `"好調"` / `"5ターン"` unmerged for Rust `guard_check_training`, which rejected with `GUARD BLOCKED [blind_confirm]`.

## Key Changes (Pure Python, Zero Rust Changes, Zero Hardcoded Coordinates/Names)
- **`server/gk/agent/training_debit.py` (`receipt_lines`):**
  - Extracted a DRY local `_match_effect(candidate)` helper inside `receipt_lines()` to replace duplicated `effects` / `ocr_norm.match_canonical` + `supply.effect_matches` checks.
  - Applied existing `training.strip_inline_stat_icons(joined_clean)` on the concatenated multi-fragment string when `joined` and `joined_clean` do not already match, bringing `receipt_lines()` into exact parity with `training._preview_matches()` while preserving all fail-closed protections (`_PROTECTED_STAT_PREFIXES` such as `絶好調`, digits, signs, currency `P`, multi-char Japanese tokens, and exact catalogued effect matching).
- **`server/tests/agent/test_training_debit.py`:**
  - Added `test_run27_w17_inline_icon_glyph_between_wrapped_effect_fragments` covering the exact Run #27 W17 positive replay (`深呼吸+`, `好調+`, `40P`, `420 -> 380`, `0,1,2`) and 12 fail-closed negative cases (protected prefix `絶`, multi-char Japanese `確認`, inline digit `3`, inline currency `P`, extra trailing Japanese box `追加`, wrong balance math, wrong cost, wrong card tile/title, jewel/shop cues, and missing prompt).

## Verification
- **Isolated `tmp_path` live-frame replay** of `20261229-122327-初-legend-氷渡香名江_メタモルフォーゼ_` (copied into `tempfile.TemporaryDirectory()`, zero writes to `/media/gakumas/data/produce/runs/`) against `/tmp/run27_meta_paused4_scene.json` + `/tmp/run27_meta_paused4.jpg`:
  - `debit.receipt_lines()` merges `['深呼吸+', '集中+4', '集中が3以上の場合、好調5ターン']`, `debit.automatic_preview()` is `True`, `debit.verify()` returns `実行する @ (0.6972, 0.90625)`, `debit.plan()` plans `confirm verified training at 40P 深呼吸+ 好調+ 0,1,2`, and `ProduceGuard.check_training()` returns `decision == "allow"`.
- **Tests & checks:**
  - Targeted `pytest server/tests/agent/test_training_debit.py -k "run27 or run26 or receipt_lines"` and `pytest server/tests/agent/test_produce_guard.py`
  - `python3 tools/check_policy_tags.py`
  - `git diff --check`

## Next Steps
- Restart `gk-actions.service` and resume Live Run #27 W17 through the guarded automated controller.
