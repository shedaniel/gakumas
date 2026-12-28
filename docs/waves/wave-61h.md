# Wave 61H — Fix W15 `change_pick` confirm deadlock on single-copy customized cards (Run #21)

## Goal
Fix Run #21 (`20261228-120337-初-legend-葛城リーリヤ_Agitato_`) W15 steps 334–337 safe stop (`screen=change_pick had no planned tap 4 times`) where single-copy customized `演出計画+` was selected and the orange primary `チェンジ` button was active, yet `_scout_live_scene()` returned `wait_change` (`missing matching change preview`) and `planned_tap: null`.

## Commit SHA
`pending` (branch `t3/wave-61h-change-pick-confirm`)

## Key Changes
- **Root cause:** `terminal.deck_actions` ranked single-copy customized `演出計画+` #1 (`delta_vs_base=+966.12`), so `_plan_delete_or_change_pick()` tapped its grid tile and planned `confirm_change` on the active orange `チェンジ` button. However, `card_change._source()` and `card_change.reselect_for_resume()` unconditionally rejected any card whose base name appeared in `state.custom_cards`, and `card_change.receipt()` did not retire `custom_cards` / `custom_card_slots` / `custom_receipts` on replacement.
- **`server/gk/agent/card_change.py`:**
  - Added shared helpers `_matching_custom_keys()`, `custom_change_blocked()`, and `_clear_replaced_custom_card()`.
  - Allowed single-copy exact-match customized cards (sole copy of the card family in `state.deck` with exact `custom_cards` key match) in `_source()` and `reselect_for_resume()`, while keeping multi-copy customized cards and base/`+` mismatches strictly fail-closed.
  - Disabled fuzzy base→`+` preview/receipt matching when the card has a `custom_cards` entry (`_preview_matches_old()`, `reselect_for_resume()`, `receipt()`).
  - Retired `custom_cards`, `custom_card_slots`, and `custom_receipts` for the replaced sole copy inside `receipt()` so `instances.config()` stays free of `custom_unresolved`.
- **`server/gk/agent/produce.py`:**
  - Filtered `card_change.custom_change_blocked()` cards out of `change_pick` selectable candidates in `_plan_delete_or_change_pick()` so the planner never selects an ambiguous multi-copy customized card that `card_change` would reject.
- **`server/tests/agent/test_change_receipt.py`:**
  - Added `test_w15_run21_single_copy_custom_card_resume_confirm_and_receipt_cleanup` (positive Run #21 W15 replay through resume re-select → confirm `チェンジ` → `ProduceGuard.check_tap == "allow"` → receipt cleanup with zero `custom_unresolved`) and `test_custom_change_fail_closed_for_multi_copy_and_upgrade_mismatch` (fail-closed negative tests).
- Pure Python only; zero Rust changes, zero hardcoded coordinates or card names.

## Verification / CRN Results
- **Saved-scene replay (`/tmp/run21_agitato_w7_scene.json` + `/tmp/run21_agitato_w7_end.jpg`, campaign `20261228-120337-初-legend-葛城リーリヤ_Agitato_`):**
  - Step 1 (resume, `pending_change=None`): `change_pick` → `select_change` `演出計画+`, tap `演出計画` grid tile `[0.1954, 0.8157]`, `ProduceGuard.check_tap == "allow"` (`in_consult_shop=False`).
  - Step 2 (`pending_change` set): `change_pick` → `confirm_change` `演出計画+`, tap orange `チェンジ` `[0.50185, 0.90625]`, `ProduceGuard.check_tap == "allow"` (`in_consult_shop=False`).
  - Step 3 (receipt): `popup_reward` → `dismiss_popup`, replaces `演出計画+` → `静かな意志+`, retires `演出計画+` from `custom_cards` / `custom_card_slots` / `custom_receipts`, `instances.config` has zero `custom_unresolved`.
  - `produce_play(dry_run=True, resume_campaign="20261228-120337-初-legend-葛城リーリヤ_Agitato_")`: `dry_run: matching campaign checkpoint`, zero taps.
- **Tests & Checks:**
  - `pytest server/tests/agent/test_change_receipt.py server/tests/agent/test_dec16_produce_fixes.py server/tests/agent/test_campaign_state.py -q`: `89 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps
- Restart `gk-actions` (pure Python change; `gk-perception` and Rust `libgk_py.so` unchanged) and resume Run #21.
