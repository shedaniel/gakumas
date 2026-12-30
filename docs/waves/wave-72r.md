# Wave 72R: Fix Failed-Exit `再挑戦確認` Modal Button Anchoring & Resume

## Goal

Fix the post-exam failed-exit `再挑戦確認` modal pause (`stopped safely: screen=setup_modal had no planned tap 4 times`) observed on Speedrun Idol #2 (`倉本千奈【Wonder Scale】`, `20261230-160907-初-legend-倉本千奈_Wonder_Scale_`, `/tmp/speedrun_paused16.{jpg,json}`) after W18 Final Exam retry finished `不合格` with `あと2回` remaining, and ensure `resume_campaign` from that parked modal recovers cleanly and fail-closed.

## Commit SHA

`pending` (amended on `t3/wave-72r-failed-exit-modal`)

## Root Cause

1. **Warning body text matched as `confirm_btn` (`server/gk/agent/produce.py`):** On the live `再挑戦確認` exit-confirmation modal (`"再挑戦が可能ですが本当に終了しますか? / プロデュース終了を選択した場合は失敗となります"`), PP-OCR read the two-line left footer button `[X プロデュース\n終了]` as `button("プロデュース")` (`[0.1259, 0.875, 0.3556, 0.0625]`, dropping the second line `終了`). In `scout_scene()`, the `is_retry_confirm_modal` fallback scanned `e.kind in ("button", "text")` with `e.centre[1] >= 0.75` and `any(tok in _clean(e.text) for tok in retry_end_labels)`, matching the body warning text `"プロデュース終了を選択した場合は失敗となります"` at `centre=(0.46485, 0.7787)` instead of the left-footer `button("プロデュース")` at `centre=(0.3037, 0.90625)`.
2. **`_anchored_tap()` label mismatch (`server/gk/agent/produce.py`):** `scout_scene()` also normalized `tap_label` to `"プロデュース終了"` even when `confirm_btn` was `button("プロデュース")`, causing `_anchored_tap()` in `_scout_live_scene()` to reject the tap (`_clean(e.text) != label`) and set `planned_tap = None` 4 times until safe stop.
3. **Resume routing on non-free failed-exit `再挑戦確認` (`server/gk/agent/campaign_state.py`, `server/gk/agent/review_resume.py`, `server/gk/agent/produce.py`):** `campaign_state._pending_failed_exit_modal()` only matched `keep_final` (missing `advance_exam_ranking` with `failed=True`) and required `final_retries_used == 0`; and `produce.py` resume entry routed non-free `再挑戦確認` modals straight to `review_resume.confirm_free()` (which expects the retry-ticket confirmation modal) instead of a dedicated failed-exit dismiss recovery.

## Key Changes

- **`server/gk/agent/final_retry.py`:** Extracted shared DRY helper `is_failed_exit_modal(view)` (requires non-dialog, `再挑戦確認`, `再挑戦が可能ですが本当に終了しますか`, and zero `合格` text) and delegated `failed_exit_free_modal(view)` to it.
- **`server/gk/agent/produce.py`:**
  - Excluded body warning copy (`"選択"`, `"失敗"`, `"場合"`) and restricted `is_retry_confirm_modal` text/button fallbacks to the footer band (`y >= 0.84`), preferring active left-footer `button` elements matching `retry_produce_tokens`.
  - Preserved `confirm_btn.text` as `tap_label` when `confirm_btn` is a real left-footer `button` matching `retry_produce_tokens` (e.g. `"プロデュース"`), so `_anchored_tap()` and `ProduceGuard.check_tap()` verify the exact on-screen button while preserving existing split-OCR behavior.
  - Routed non-free failed-exit `再挑戦確認` resume entries in `produce_play()` to `review_resume.recover_failed_exit_dismiss()`.
- **`server/gk/agent/campaign_state.py`:** Extended `_pending_failed_exit_modal()` to accept `advance_exam_ranking` with `failed is True` and `final_retries_used in (0, 1)`.
- **`server/gk/agent/review_resume.py`:** Added strictly fail-closed `recover_failed_exit_dismiss()` (corroborates two fresh non-dangerous frames with `is_failed_exit_modal`, `不合格`, and `失敗となります`, verifies `_pending_failed_exit_modal(saved)`, refuses to bypass an unspent free retry, and sets `post_produce=True`, `retry_context=None`).
- **`server/tests/agent/test_final_retry.py`:** Added `test_wave72r_failed_exit_modal_button_and_resume` covering left-footer `button("プロデュース")` planning, missing-button/passing-exam/dialog/jewel/free-retry fail-closed negatives, `_pending_failed_exit_modal`, `recover_failed_exit_dismiss`, and read-only saved-frame `/tmp/speedrun_paused16_scene.json` + live China run replay.

## Verification

- Saved-frame replay of `/tmp/speedrun_paused16_scene.json` + `campaign_state.restore` + `review_resume.recover_failed_exit_dismiss` + `produce._scout_live_scene` + `ProduceGuard.check_tap`: plans `dismiss_setup_modal` (`再挑戦確認`) → `プロデュース @ [0.3037, 0.90625]` (`decision="allow"`).
- `pytest server/tests/agent/test_final_retry.py server/tests/agent/test_review_resume.py` + `pytest server/tests/agent/test_produce.py -k retry_confirm_modal`: all pass.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps

- Parent cherry-picks fix, restarts `gk-actions.service`, and resumes China → Idols #3–#9.
- Critic review and push to `origin/main`.
