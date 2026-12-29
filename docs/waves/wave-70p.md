# Wave 70P — Fix W9 `特別指導` Tall Inline Icon Row Grouping & Delayed Picker Pending Confirm

## Goal

Fix Live Run #29 (`20261229-220628-初-legend-氷渡香名江_メタモルフォーゼ_`) W9 `特別指導` pausing 4× with `stopped safely: screen=consult had no planned tap 4 times` (`wait_training_grid: fresh training receipt required`) after step 327 `tap_customize_confirm` (`深呼吸+ 好調+ Lv1` for `40P`, `660 → 620`).

## Commit SHA

`pending` (local branch `t3/wave-70p-training-fresh-receipt`)

## Root Cause

Inspecting Run #29 steps 324–331 alongside `/tmp/run29_meta_paused2_scene.json` and `/tmp/run29_meta_paused2.jpg` revealed two compounding pure-Python issues:

1. **Tall inline stat icon misgrouped onto the row above (`training.group_preview_rows` & `training_debit.receipt_lines`):**
   - `/tmp/run29_meta_paused2_scene.json` shows the live `カスタマイズ実行確認` modal for `深呼吸+` (`好調+`, `40P`, `660 → 620`) with preview fragments `集中+3` (`h=0.0292, cy=0.4417`), `集中が3以上の場合、` (`h=0.0271, cy=0.46975`), inline `好調` icon OCR'd as `日` (`h=0.0469, cy=0.46925`), `好調` (`h=0.0312, cy=0.46980`), and `4ターン` (`h=0.025, cy=0.4979`).
   - Because `日`'s height `0.0469` exceeded `1.6 * typ_h` (`1.6 * 0.0292 = 0.04672`), `rust_group_preview_rows` classified `日` as `tall` and attached it to row 0 (`[集中+3, 日]`) instead of row 1 (`[集中が3以上の場合、, 好調]`, whose baseline is `0.0005` away vs `0.02755`).
   - `receipt_lines()` then started its multi-fragment merge on `first = 日` (`kind="text"`) and inherited `日`'s tall right-side box `(0.7444, 0.4458, 0.0815, 0.0469)` for `'集中が3以上の場合、好調4ターン'`, causing both `training._preview_matches()` and Rust `guard_check_training` to merge `集中+3` and `集中が3以上の場合、好調4ターン` into a single visual row and fail verification.
2. **Delayed customize picker burning `tokubetsu_pending_confirm` (`training_debit.transition_wait`):**
   - At step 328 (`1.68s` after step 327 tapped `実行する`), the modal had not finished opening (`present(v)` was `False`). Because W9's customize picker OCR lacked the literal `"カスタマイズメニュー"` header, `transition_wait()` returned `None`, `scout_scene()` cleared `tokubetsu_pending_confirm = None` and returned `unresolved training dialog`, and when `カスタマイズ実行確認` appeared on steps 329–331 `continue_review()` never ran (`fresh training receipt required`).

## Key Changes

- [server/gk/agent/training.py](../../server/gk/agent/training.py): In `group_preview_rows()`, added a DRY post-pass (sharing `_heavy_x_overlap`) that reassigns tall fragments (`h > 1.6 * typ_h`) to their closest vertically overlapping non-overlapping row by normal-height row anchor `cy`.
- [server/gk/agent/training_debit.py](../../server/gk/agent/training_debit.py):
  - In `receipt_lines()`, when a multi-fragment merge starts on a stripped 1-char inline icon glyph (`leading_icon_glyph`), compute `merged_box` from the real text row's fragments rather than inheriting the tall icon box.
  - In `transition_wait()`, preserve `tokubetsu_pending_confirm` while a delayed customize picker (`parse_consult_screen(view).is_custom_picker` or `_only(view, "カスタマイズメニュー")`) or blank transition is shown without `view.dialog`, strictly bounded by the original `("tap_customize_confirm", action_ts, budget)` 30s and balance checks.
- [server/tests/agent/test_training_debit.py](../../server/tests/agent/test_training_debit.py): Added `test_run29_w9_tall_inline_icon_row_reassign_and_resume` covering exact Run #29 W9 scene replay, full `produce_play(resume_campaign=...)` recovery in `tmp_path`, `transition_wait` positive + stale/balance/dialog fail-closed checks, and 10 fail-closed negative modal mutations verified against both `debit.verify()` and Rust `guard_check_training`.

## Verification / CRN Results

- Isolated `tmp_path` replay of `/tmp/run29_meta_paused2_scene.json` + `/tmp/run29_meta_paused2.jpg` + Run #29 saved state: `receipt_lines` yields `['深呼吸+', '集中+3', '集中が3以上の場合、好調4ターン']` (normal box `[0.4222, 0.4562, 0.3148, 0.0271]`), `debit.verify()` + `authorize_async()` + `_scout_live_scene()` plan `confirm_customize` (`実行する @ [0.6972, 0.90625]`), and `ProduceGuard.check_training` returns `allow`.
- Targeted pytest:
  - `test_training_debit.py -k "test_run29_w9 or test_run27_w17 or test_run26_w17"`: `3 passed`
  - Full `test_training_debit.py`, `test_training.py`, `test_training_guard.py`, `test_training_evidence.py`: `178 passed`
- `python3 tools/check_policy_tags.py`: `PASS`
- `git diff --check`: `PASS` (pure Python, zero Rust changes, zero hardcoded coordinates or card/idol names)

## Next Steps

- Resume Live Run #29 via the guarded controller and run independent Critic review before pushing to `origin/main`.
