# Wave 61J — Fix wrapped `チェンジしま` + `icon("した")` receipt parsing & DRY `passive_receipt` custom-card handling (Run #21)

## Goal
Fix Run #21 (`20261228-130544-初-legend-葛城リーリヤ_Agitato_`) W15 card-change receipt pause on `/tmp/run21_agitato_done_scene.json` (`seq 28414`), where `"演出計画+を大胆不敵+にチェンジしま"` wrapped `"した"` onto the next line as `kind="icon"`, and DRY-refactor `passive_receipt()` to reuse `custom_change_blocked()` / `_clear_replaced_custom_card()` so resuming >60s later retires single-copy customized `演出計画+` cleanly.

## Commit SHA
`pending` (branch `t3/wave-61j-wrapped-change-receipt`)

## Key Changes
- **`server/gk/agent/card_change.py`:**
  - Extracted shared `_receipt_candidates(view, *, min_y=None)` (reused by both `receipt()` and `passive_receipt()`) that builds single-line `text`/`button` candidates, adjacent two-line `text`/`button` wraps, and wrapped verb-tail continuations (`_WRAPPED_CHANGE_SUFFIX_RE = r"(?:し?ました|した)[!。]?"`, allowing `kind in ("text", "button", "icon")` when left-aligned `abs(b.box[0] - a.box[0]) <= 0.12`, vertically adjacent `abs(b.centre[1] - a.centre[1]) <= 0.06`, and extending strictly below the first line `0 < b_bottom - a_bottom <= 0.06`, while anchoring `tap_el` on the primary `text`/`button` receipt line `a`).
  - Refactored `passive_receipt()` to reuse `custom_change_blocked(state, old)` and `_clear_replaced_custom_card(state, old)` instead of the inline `custom_cards` base-name rejection, matching `receipt()`'s single-copy exact-match retirement while keeping multi-copy customized cards and base/`+` mismatches strictly fail-closed.
- **`server/tests/agent/test_change_receipt.py`:**
  - Added positive tests for wrapped `"演出計画+を大胆不敵+にチェンジしま"` + `icon("した")` / `text("した")` across `receipt()`, `passive_receipt()`, and `scout_scene()` with single-copy custom-card metadata retirement (`custom_cards`/`custom_card_slots`/`custom_receipts`), plus fail-closed negative tests for missing/misaligned/above/far-below/question-cue suffixes and multi-copy / base-`+` mismatch custom cards in `passive_receipt()`.
- Pure Python only; zero Rust changes, zero hardcoded coordinates or card names.

## Verification / CRN Results
- **Saved-scene replay (`/tmp/run21_agitato_done_scene.json` + `/tmp/run21_agitato_done_end.jpg`, run state `20261228-130544-初-legend-葛城リーリヤ_Agitato_.json`):**
  - `card_change.receipt()` (with active `pending_change`): replaces `演出計画+` → `大胆不敵+`, retires `演出計画+` from `custom_cards`/`custom_card_slots`/`custom_receipts` (preserving `存在感+`), plans `dismiss_popup` tap on `text("演出計画+を大胆不敵+にチェンジしま")` `[0.4853, 0.7719]` (`ProduceGuard.check_tap == "allow"`).
  - `card_change.passive_receipt()` & `produce.scout_scene()` (resumed >60s later, `pending_change=None`): `screen="popup_reward"`, `dismiss_popup`, `outgoing="演出計画+"`, `replacement="大胆不敵+"`, `ProduceGuard.check_tap == "allow"`, `_anchored_tap == True`.
  - `produce.produce_play(dry_run=True, resume_campaign="20261228-130544-初-legend-葛城リーリヤ_Agitato_")`: `'dry_run: matching campaign checkpoint'`.
- **Tests & Checks:**
  - `pytest server/tests/agent/test_change_receipt.py server/tests/agent/test_dec16_produce_fixes.py -q`: `41 passed`.
  - `pytest server/tests/agent/test_reward_transitions.py -k "change or passive_receipt" -q`: `9 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps
- Restart `gk-actions` (pure Python change; `gk-perception` and Rust `libgk_py.so` unchanged) and resume Run #21.
