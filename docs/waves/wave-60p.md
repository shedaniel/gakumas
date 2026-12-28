# Wave 60P — Fix `blind_confirm` false positive on `popup_reward` overlaid on `相談` (Run #20 W17)

## Goal

Fix the Run #20 (`20261227-234228-初-legend-葛城リーリヤ_Agitato_`) W17 step 235–236 `GUARD BLOCKED [blind_confirm]` (`unverified training payment or wrong confirmation`) false positive when dismissing a `popup_reward` (`drink_popup` P-drink acquisition reveal, `初星黒酢`) overlaid on the `相談` screen, without weakening any real `特別指導` / `カスタマイズ実行確認` / `購入確認` / `交換` confirmation guardrails.

## Commit SHA

`pending` (see `git log` on branch `t3/fix-blind-confirm-reward-overlay`)

## Root Cause

- On `/tmp/run20_agitato_final_scene.json` (`/tmp/run20_agitato_final_end.jpg`), the translucent P-drink acquisition reveal (`初星黒酢`, OCR'd `初星黑酢`) covers the lower half of the `相談` screen, obscuring both the shelf `tile`s and the bottom `交換する` / `リフレッシュ` buttons.
- In the top-left background, the previously bought upgraded card `祝福+` still displays its `相談` header (`[0.0444, 0.0187, 0.2222, 0.0917]`), its selected preview `tile` `祝福` (`[0.0667, 0.1385, 0.2056, 0.1146]`), and its lone `text` preview toggle `カスタマイズ確認` (`[0.0741, 0.2667, 0.1944, 0.024]`).
- In `crates/gk-produce-ui/src/guard.rs`, `check_tap_inner()` treats any `カスタマイズ確認` element that fails `is_consult_card_preview_toggle()` as an active `training` confirmation modal and hard-blocks all non-escape taps with `blind_confirm` (`unverified training payment or wrong confirmation`).
- Anchor 2 (`anchored_under_preview_tile`) inside `is_consult_card_preview_toggle()` required `has_lower_control` (either a shelf `tile` or `交換する`/`リフレッシュ` strictly below `カスタマイズ確認`), which evaluated to `false` because the P-drink reveal card occluded the lower half of `相談`.

## Key Changes

- **`crates/gk-produce-ui/src/guard.rs` (Rust modified — rebuild `libgk_py.so`):**
  - Extended Anchor 2 (`anchored_under_preview_tile`) in `is_consult_card_preview_toggle()` so that when `has_lower_control` is false because a non-modal reward/reveal overlay obscures the lower half of `相談`, a narrow (`iw <= 0.30` / `iw <= tw * 1.5`) `button`/`text` `カスタマイズ確認` toggle directly below a preview `tile` still qualifies **only** when `in_consult_shop && !has_cancel && no_dialogs` and the top-left `相談` header sits directly above that same preview `tile` in the same column (scale- and translation-invariant; zero hardcoded coordinates or drink/card names).
  - All existing modal disqualifiers (`dialog` containing `カスタマイズ`, `カスタマイズ実行確認`, `カスタマイズしますか`, `カスタマイズ`+`消費`, `特別指導`, `カスタマイズメニュー`, `実行する`, `カスタマイズする`, `決定`, `決定する`, `はい`, `OK`, `キャンセル`, any `dialog`, missing preview tile, wide modal headers, boxless text) remain strictly fail-closed.
- **`crates/gk-produce-ui/tests/guard_tests.rs` & `server/tests/agent/test_produce_guard.py`:**
  - Added multi-scale Rust tests and Python replay tests covering the exact Run #20 W17 scene plus negative fail-closed tests for `カスタマイズ実行確認`, `dialog "カスタマイズ確認"`, `キャンセル`, `特別指導`, missing preview tile, and unknown dialogs.

## Verification

- **Rust tests (`GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`):** `188 passed, 0 failed` (`23` lib + `55` guard_tests + `85` screen_tests + `25` training_receipt).
- **Live saved-frame replay (`/tmp/run20_agitato_final_scene.json` with rebuilt `dev-release` `libgk_py.so`):**
  - `inspect_produce_screen`: `popup_reward`, `cues=('drink_popup',)`, `dangerous=False`, `in_consult_shop=True`.
  - `campaign_state.restore(expected_id='20261227-234228-初-legend-葛城リーリヤ_Agitato_')`: OK (`W17`, `P=290`, `HP=45/45`, `drinks=['初星黒酢', '初星ブーストエナジー', 'スタミナ爆発ドリンク']`).
  - `scout_scene`: `screen='popup_reward'`, `action='dismiss_popup'`, `drink='初星黒酢'`, `planned_tap={'label': '初星黑酢', 'point': [0.50005, 0.6818], 'reason': 'dismiss P-drink acquisition reveal (初星黒酢)'}`.
  - `ProduceGuard.check_tap`: `allow` (`in_consult_shop=True`).
  - `produce_play(dry_run=True, resume_campaign='20261227-234228-初-legend-葛城リーリヤ_Agitato_')`: `'dry_run: matching campaign checkpoint'` (`opening='popup_reward'` is in `DIRECT_SCREENS`, `_campaign_week_matches == True`).
- **Python tests, policy tags & diff check:** `pytest server/tests/agent/test_produce_guard*.py`, `python3 tools/check_policy_tags.py`, `git diff --check`.

## Next Steps

- Rebuild `libgk_py.so` on the live host (note `gk-actions.service` profile `GK_PY_PROFILE`), restart `gk-actions.service`, and resume Run #20 with `resume_campaign="20261227-234228-初-legend-葛城リーリヤ_Agitato_"` (not `resume_shop`).
