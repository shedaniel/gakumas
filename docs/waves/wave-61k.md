# Wave 61K — Fix W17 `相談` card acquisition receipt misclassified as `event_choice` (Run #21)

## Goal
Fix Run #21 (`20261228-132029-初-legend-葛城リーリヤ_Agitato_`) W17 steps 116–119 pause on `/tmp/run21_agitato_complete_scene.json` (`seq 28771`) / `/tmp/run21_agitato_complete_end.jpg`, where the `軌道修正+` card acquisition receipt popup over `相談` was misclassified as `event_choice` instead of `consult` / `popup_reward` (unlike step 110's `願いの力+` receipt, which acknowledged cleanly).

## Commit SHA
`pending` (branch `t3/wave-61k-consult-card-receipt`)

## Root Cause
- On step 116–119, `軌道修正+`'s receipt popup displayed a wide secondary banner button `"} 軌道修正+"` (`box=(0.1056, 0.6594, 0.7889, 0.0448)`) plus effect text containing `パラメータ+6` / `集中+3` / `パラメータ+3` while covering the `相談` hub action buttons (`強化`/`削除`/`交換する`).
- Rust `classify.rs` fell past `consult` and classified the scene as `event_choice` because `parse_event_choices` saw the wide secondary banner button `"} 軌道修正+"` and `matches_event_delta_re` matched the card's effect lines.
- Because `inspect_produce_screen()` returned `kind="event_choice"`, both `scout_scene()` (which only routed `consult` and `unknown` to `_consult_purchase_receipt_result()`) and `produce_play(resume_campaign=...)` (which expects `opening == "consult"` to enter the `_consult_purchase_receipt()` recovery path) missed the receipt.

## Key Changes
- **`server/gk/agent/produce.py`:**
  - Extracted shared `_consult_card_receipt_layout(v, *, cs=None, expected_name=None)` (DRY — reused by both `inspect_produce_screen()` and `_consult_purchase_receipt()`'s `buy_card` branch) with strictly fail-closed checks: no dialog, no `特別指導`/confirm/picker modals, no active `強化`/`削除`/`交換する` buttons, no forbidden modal words, top-left `相談` header present, single centered card `tile` resolving to `rulelang.card_db()`, single matching wide banner (via `resolve.rules_canonical` / `_matches_banner_title`) with no other primary button, no event controls (`skip_el`/`fast_forward_el`/`advance_el`) and no extra `parse_event_screen().choices`, and verified card effect lines below the banner.
  - In `inspect_produce_screen()`, promoted `not danger.dangerous and kind == "event_choice" and v.dialog is None and danger.in_consult_shop and _consult_card_receipt_layout(v) is not None` to `kind="consult"`, `cues=("相談", "card_receipt")`.
  - In `scout_scene()`'s `consult` branch, added a fail-closed `"card_receipt" in info.cues` guard right after `_consult_purchase_receipt_result()` so an unverified receipt overlay without matching `confirm_exchange` history returns `wait_shop` (`planned_tap=None`) and never falls through into the shop buyer.
- **`server/tests/agent/test_reward_transitions.py`:**
  - Added `test_run21_w17_consult_card_receipt_misclassified_as_event_choice` covering Run #21 W17 `軌道修正+` live replay (both post-confirm and active `consult_pending_confirm`), self-contained `resume_campaign` (`dry_run="1"` and `dry_run="0"`), `ProduceGuard.check_tap == "allow"`, and fail-closed negative cases (real `event_choice`, extra choice / `早送り`, missing `相談` header, missing effects, active `交換する`, danger dialog, and missing `confirm_exchange` history).
- Pure Python only; zero Rust changes, zero hardcoded coordinates or card names.

## Verification / CRN Results
- **Saved-scene replay (`/tmp/run21_agitato_complete_scene.json` + `/tmp/run21_agitato_complete_end.jpg`, run `20261228-132029-初-legend-葛城リーリヤ_Agitato_`):**
  - `inspect_produce_screen()`: `kind="consult"`, `cues=("相談", "card_receipt")`, `danger.in_consult_shop=True`.
  - Live step-116 `scout_scene()` (both cleared and active `consult_pending_confirm`): `screen="popup_reward"`, `recommendation={"action": "dismiss_popup", "receipt_only": True, "acquired_card": "軌道修正+"}`, `planned_tap={"label": "} 軌道修正+", "point": [0.50005, 0.6818], "reason": "acknowledge confirmed 相談 card 軌道修正+"}`, `ProduceGuard.check_tap == "allow"`.
  - `produce_play(resume_campaign="20261228-132029-初-legend-葛城リーリヤ_Agitato_", dry_run="1")`: `"dry_run: matching campaign checkpoint"`; `dry_run="0"` live-sim (`max_steps="1"`): taps `"} 軌道修正+"` at `(0.50005, 0.6818)`.
- **Tests & Checks:**
  - `pytest -q server/tests/agent/test_reward_transitions.py -k "consult or run21_w17"`: `12 passed`.
  - `pytest -q server/tests/agent/test_postmidterm_receipts.py server/tests/agent/test_shop_journey.py`: `53 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps
- Restart `gk-actions` (pure Python change; `gk-perception` and Rust `libgk_py.so` unchanged) and resume Run #21 (`20261228-132029-初-legend-葛城リーリヤ_Agitato_`).
