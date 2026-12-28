# Wave 61L — Fix W17 `相談` post-receipt settling stall (`wait_shop` → `wait_shop_transition`) (Run #21)

## Goal
Fix Run #21 (`20261228-135507-初-legend-葛城リーリヤ_Agitato_`) W17 steps 2–5 stall (`stopped safely: screen=consult had no planned tap 4 times`, `{"action": "wait_shop", "reason": "awaiting 相談 overlay or transition"}`) immediately after acknowledging the `軌道修正+` card acquisition receipt on step 1.

## Commit SHA
`pending` (branch `t3/wave-61l-consult-post-receipt`)

## Root Cause
- Immediately after step 1 dismissed the confirmed `相談` card acquisition receipt (`screen="popup_reward"`, `recommendation={"action": "dismiss_popup", "receipt_only": True, "acquired_card": "軌道修正+"}`), the game played the post-receipt return-to-shop animation (overlay fade-out / `交換済` stamp), during which the underlying `相談` hub was visible with `終了` dimmed (`state="dim"`) or occluded (`exit_btn is None`).
- The parent segment (`20261228-132029-初-legend-葛城リーリヤ_Agitato_.jsonl`) already showed the same post-receipt transient on step 105 (+3.26s after delete receipt) and step 111 (+3.62s after `願いの力+` card receipt), where only 1 frame arrived during the transition. In `20261228-135507`, faster OCR produced 4 frames within 5.60s (+2.34s, +3.37s, +4.32s, +5.60s).
- In `server/gk/agent/produce.py` (`scout_scene()`), the `exit_btn is None or exit_btn.state == "dim"` guard only returned `action="wait_shop_transition"` for `is_recent_paid_debit` with stale P-points; after a `相談` receipt dismissal it fell through to `action="wait_shop"`, which counts against `NO_PLANNED_TAP_MAX_STREAK = 4` instead of the settling budget (`UNKNOWN_HUD_MAX_RETRIES = 10`).

## Key Changes
- **`server/gk/agent/produce.py`:**
  - Extracted shared `_is_consult_receipt_dismiss_tap(ev)` (DRY — reused by both `_is_settled_consult_tap()` and `scout_scene()`) to recognize verified `相談` receipt dismissals (`popup_reward` / `dismiss_popup` with `receipt_only` card/drink, `を削除しました` / `を強化しました`, or confirmed `相談` card/drink reveal).
  - In `scout_scene()`'s `consult` exit-button guard, added `is_recent_consult_receipt_dismiss` (same week, `0.0 <= v.ts - last["ts"] <= 8.0`, `_is_consult_receipt_dismiss_tap(last)`), returning `{"action": "wait_shop_transition", "reason": "awaiting 相談 post-receipt transition"}` while strictly keeping stale (`> 8.0s`), negative-dt, wrong-week, unrelated-popup, and no-prior-tap cases fail-closed as `wait_shop` (and bounded by `UNKNOWN_HUD_MAX_RETRIES = 10` in `produce_play`).
- **`server/tests/agent/test_shop_journey.py`:**
  - Added `test_consult_post_receipt_transition_waits_and_fails_closed` (positive card/delete receipt cases with dim/missing `終了` up to 8.0s + fail-closed negatives: `> 8.0s`, `< 0`, wrong week, generic popup, no prior tap).
  - Added `test_run21_w17_consult_post_receipt_survives_five_settling_frames_and_resumes` verifying Run #21 W17 `/tmp/run21_agitato_w18b_scene.json` replay (`planned_tap="終了"`, `ProduceGuard.check_tap == "allow"`), 5 consecutive dimmed post-receipt frames returning `wait_shop_transition`, and isolated `tmp_path` `produce_play(resume_campaign="20261228-135507-初-legend-葛城リーリヤ_Agitato_")` (`dry_run="1"` → `"dry_run: matching campaign checkpoint"`, `dry_run="0"` `max_steps="1"` → taps `終了`).
- Pure Python only; zero Rust changes, zero hardcoded coordinates or card/drink names.

## Verification / CRN Results
- **Saved-scene replay (`/tmp/run21_agitato_w18b_scene.json` + `/tmp/run21_agitato_w18b_end.jpg`, run `20261228-135507-初-legend-葛城リーリヤ_Agitato_`):**
  - `scout_scene()`: `screen="consult"`, `planned_tap={"label": "終了", "point": [0.8926, 0.84795], "reason": "exit 相談"}`, `ProduceGuard.check_tap == "allow"`.
  - Isolated `/tmp` `produce_play(resume_campaign="20261228-135507-初-legend-葛城リーリヤ_Agitato_")`: `dry_run="1"` → `"dry_run: matching campaign checkpoint"`; `dry_run="0"` (`max_steps="1"`) → taps `終了` at `(0.8926, 0.84795)`.
- **Tests & Checks:**
  - `pytest server/tests/agent/test_shop_journey.py server/tests/agent/test_shop_resume.py -q`: `51 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## Next Steps
- Restart `gk-actions` (pure Python change) and resume Run #21 with `resume_campaign=20261228-135507-初-legend-葛城リーリヤ_Agitato_`.
