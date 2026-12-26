# Wave 55D: Fix W17 `特別指導` Preview Matching & Unpaid-Preview Resume (`Run #15`)

## Goal

Diagnose and fix Live Run #15 (`20261226-123655-初-legend-花海佑芽_The_Rolling_Riceball_`) W17 `特別指導` pausing on steps 223–226 with `{"kind": "wait_training_grid", "reason": "training preview does not match the requested effect and debit"}` even though the preview for `ワクワクが止まらない+` → `開始時手札に入る` (`-70P`, `'レッスン開始時手札に入る'`, `実行する` primary) is valid and ready, and ensure `campaign_state.restore()` cleanly resumes the unpaid preview.

## Commit SHA

`pending` (branch `t3/fix-training-preview-w17`)

## Root Cause

Four interacting issues caused the W17 pause and post-restore resume block on `/tmp/run15_ume_w11_scene.json`:

1. **Same-baseline slight horizontal overlap split & reversed row order in `group_preview_rows`:** On the bottom preview card, PP-OCR split `時、やる気+1` into `時、` (`x=[0.263, 0.3445], cy=0.4980`) and `今ゃる気+1` (`x=[0.3241, 0.5500], cy=0.4969`), overlapping horizontally by `0.0204` (`25.0%` of the narrow `時、` box) because the right box expanded left over the inline blue fist icon. `rust_group_preview_rows` used a `15%` horizontal-overlap split threshold, splitting the same baseline into two separate rows and emitting `['今ゃる気+1', '時、']` backwards (`0.4969 < 0.4980`).
2. **Per-fragment inline icon stripping missing before joining rows in `_preview_matches` & `training_debit.receipt_lines`:** `_preview_matches` joined all fragments on a row (`★以降、` + `Mメンタルスキルカード使用` → `★以降、Mメンタルスキルカード使用`, `時、` + `今ゃる気+1` → `時、今ゃる気+1`) before calling `strip_icon_glyphs` and `strip_leading_stat_icon`, leaving mid-line merged icons (`M`, `今`) unstripped and tripping `supply.effect_matches`'s strict uppercase-ASCII and kanji checks.
3. **Inline card-type badge icons (`M` / `A` / `T`) not in `_STAT_ICON_EFFECT_PREFIXES`:** `strip_leading_stat_icon` did not include `メンタルスキルカード`, `アクティブスキルカード`, or `トラブルカード`, so `Mメンタルスキルカード使用` retained the circular `(M)` badge letter `M`.
4. **Post-`restore()` resume lacked unpaid `select_custom_option` context recovery:** `campaign_state.restore()` intentionally clears ephemeral `tokubetsu_*` visit fields via `restore_inventory()`. `training.plan_menu` only recovered `tokubetsu_target_card` after `ack_custom_receipt`, not after an unpaid `select_custom_option` preview tap, causing resumed runs to pause with `"training picker lacks a matching prior selection"`.

## Key Changes

- **`server/gk/agent/training.py`:**
  - Updated `group_preview_rows` to merge adjacent same-baseline rows (`|row_cy - prev_cy| <= 0.5 * max(prev_h, row_h)`) unless they heavily overlap horizontally (`> 50%` of the narrower box width, matching `_order_option_parts`), sorting merged rows left-to-right.
  - Extended `_STAT_ICON_EFFECT_PREFIXES` with `"メンタルスキルカード"`, `"アクティブスキルカード"`, and `"トラブルカード"` and protected `"非メンタル"`, `"非アクティブ"`, and `"非トラブル"` in `_PROTECTED_STAT_PREFIXES` (digits, signs, currency `P`, and multi-char prefixes remain strictly rejected).
  - Updated `_preview_matches` to evaluate raw joined rows first and fall back to per-fragment icon-cleaned rows (`strip_leading_stat_icon(strip_icon_glyphs(frag, strip_p=False))`) while leaving `supply.effect_matches` strictly fail-closed on digits, signs, uppercase ASCII, and kanji.
  - Extended `plan_menu` post-restore recovery to restore `tokubetsu_target_card`, `tokubetsu_selected_slot`, `tokubetsu_target_option`, `tokubetsu_pending_cost`, and `tokubetsu_pending_variant` when the latest non-dry-run consult tap in `[*prior_history, *history]` is a same-week, same-`p_points` `select_custom_option` corroborated by a prior same-week, same-`p_points` `tap_customize` / `select_custom_card` slot (or confirmed custom slot) with no intervening mutating consult action.
- **`server/gk/agent/training_debit.py`:**
  - Updated `receipt_lines` wrapped-fragment merging to track per-fragment icon-cleaned `joined_clean` alongside raw `joined`, preventing a follow-on receipt stall on wrapped inline-icon lines like `★以降、` + `Mメンタルスキルカード使用` + `時、` + `今ゃる気+1`.
- **`server/tests/agent/test_training.py`:**
  - Added `test_run15_w17_wakuwaku_preview_matches_inline_icons_and_resumes_fail_closed` covering `group_preview_rows`, `strip_leading_stat_icon`, exact live Run #15 W17 preview + `ProduceGuard.check_tap` (`allow`), post-`campaign_state.restore()` resume, `training_debit.receipt_lines`, and fail-closed negative cases (wrong digit, wrong effect, extra uppercase ASCII, wrong/missing debit, missing slot provenance).

## Verification

- **Read-only Run #15 W17 resume verification** (`campaign_state.restore` + `_scout_live_scene` on `/tmp/run15_ume_w11_scene.json` + `/tmp/run15_ume_w11_end.jpg`, zero game taps):
  - Restored `week=17, p_points=710, terminal_version=1`.
  - `_scout_live_scene` returned `screen="consult"`, `kind="tap_customize_confirm"`, `target="ワクワクが止まらない+"`, `option="開始時手札に入る"`, `cost=70`, `planned_tap={"label": "実行する", "point": [0.68985, 0.8469]}`.
  - `ProduceGuard.check_tap` returned `decision == "allow"`.
- Targeted pytests (`test_training.py`, `test_training_debit.py`, `test_training_guard.py`, `test_ocr_norm.py`): **`191 passed`**.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

- Integrate branch `t3/fix-training-preview-w17`, restart `gk-gateway` (pure Python change; no Rust rebuild required), and resume Live Run #15 from W17.
