# Wave 72M — Fix wide in-tile stamina badge in `カスタマイズ実行確認`

## Goal

Fix the live pause on Speedrun Idol #1 (`花海咲季【Agitato】`) W17 `特別指導` (`step 80: stopped safely: screen=consult had no planned tap 4 times`, `20261230-140344-初-legend-花海咲季_Agitato_`, `/tmp/speedrun_paused10.{jpg,json}`) where `カスタマイズ実行確認` for `気まぐれハート+` (`元気追加`, `70P`, `205→135P`) looped `wait_training_grid: fresh training receipt required`.

## Commit SHA

`pending` (branch `t3/wave-72m-training-debit-consult`)

## Root Cause

On `カスタマイズ実行確認`, PP-OCR read the green bottom-right in-tile stamina cost heart on `気まぐれハート+` (`tile.box = [0.0778, 0.4031, 0.2, 0.1125]`) as `El("text", (0.2148, 0.4875, 0.0556, 0.0208), "-1")`. Because the OCR box included the leading `-` glyph, its width ratio was `w / tw = 0.278`, exceeding `training.is_tile_stamina_cost_badge()`'s `0.25` cap. As a result:

1. `training_debit.receipt_lines()` left `-1` unstripped.
2. `training_debit.verify()` saw two signed projections (`-70` and `-1`) and returned `None`, causing `continue_review()` to burn `tokubetsu_pending_confirm` and `plan()` to return `fresh training receipt required` 4×.
3. Even after matching `-1`, stripping `-` while keeping the original `0.278 * tw` box width exceeded Rust `guard_check_training`'s `(0.04..0.25).contains(&(w / tw))` bound on `in_tile_cost_badge`.

## Key Changes

- [server/gk/agent/training.py](../../server/gk/agent/training.py): Widened `is_tile_stamina_cost_badge()`'s width-ratio cap from `0.25` to `0.32` while preserving every fail-closed guard (unstyled `text`, positive non-zero `allowed_costs` match, strictly inside bottom-right `> 0.65` corner, `x + w <= tx + tw`, `y + h <= ty + th`, `0.06 <= h / th <= 0.28`, and uniqueness in callers).
- [server/gk/agent/training_debit.py](../../server/gk/agent/training_debit.py): In `receipt_lines()`, when stripping the leading `-`/`−` from the sole verified `tile_stamina` badge, proportionally trimmed the left edge of the box (`nw = max(bw * (len(digits) / len(raw_badge)), min(bw, 0.05 * tw))`, right edge preserved) so Rust `guard_check_training`'s `in_tile_cost_badge` still independently verifies the digit, variant cost, and corner geometry with zero Rust changes.
- [server/tests/agent/test_training.py](../../server/tests/agent/test_training.py): Added `test_wave72m_wide_in_tile_stamina_badge_debit_verify_and_resume` covering unit bounds, badge-box trimming, `tmp_path`-isolated `ProduceState` + `_restore_training_menu()` + `verify()` + `plan()` + Rust `ProduceGuard.check_training()`, fail-closed negatives (wrong cost, oversized badge, duplicate badge, stray `-1`), and optional on-box `/tmp/speedrun_paused10.{jpg,json}` replay.

## Verification

- Saved-frame replay on `/tmp/speedrun_paused10.{jpg,json}` + `20261230-140344-初-legend-花海咲季_Agitato_`: `_restore_training_menu()` + `verify()` + `authorize_async()` + `plan()` planned `confirm_customize` (`実行する @ [0.6972, 0.90625]`, `confirm verified training at 70P 気まぐれハート+ 元気追加 0,1`), and Rust `ProduceGuard.check_training()` returned `decision="allow"`.
- Targeted pytest (`test_training.py` + `test_training_menu.py`: `112 passed` existing + `test_wave72m_wide_in_tile_stamina_badge_debit_verify_and_resume` passed = `113 passed`), `python3 tools/check_policy_tags.py` (`81` IDs), and `git diff --check`.

## Next Steps

- Critic review and merge/push to `origin/main` after live resume confirms Saki W17→W18 progression.
