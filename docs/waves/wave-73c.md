# Wave 73C — Fix failed-exit `再挑戦確認` `X プロデュース 終了` button anchoring & transition resume

## Goal

Fix `stopped safely: screen=setup_modal had no planned tap 4 times` on the failed-exit `再挑戦確認` modal (`あと3回`, `retries_used == 0`, no free daily retry badge) where the left footer button OCR'd as `"X プロデュース 終了"` on Idol #3 (`篠澤広【光景】`) W18 Final Exam (`/tmp/speedrun_paused28.{jpg,json}`, `20261230-185638-初-legend-篠澤広_光景_.jsonl`), and ensure `resume_campaign` restores the parked segment cleanly.

## Commit SHA

`pending` (branch `t3/wave-73c-failed-exit-x-button`)

## Root Cause

1. **Button label rewrite broke `_anchored_tap()` (`server/gk/agent/produce.py`)**: `scout_scene()` correctly matched the left-footer `button("X プロデュース 終了")` via `_find_exact_or_contains(v, retry_end_labels, ("button",))`, but then rewrote `tap_label` to `"プロデュース終了"` because `_clean(confirm_btn.text)` (`"Xプロデュース終了"`) neither equaled `"プロデュース終了"` nor belonged to `retry_produce_tokens`. `_scout_live_scene()`'s `_anchored_tap()` check then rejected the rewritten label (`target_unreadable=True`, `planned_tap=None`), stalling live play for 4 frames.
2. **Transition frame broke `campaign_state._pending_failed_exit_modal()` (`server/gk/agent/campaign_state.py`)**: Step 3 in `20261230-185638-初-legend-篠澤広_光景_.json` recorded a mid-transition `screen="setup_modal"` frame with `recommendation=None` and `planned_tap=None` before steps 4–6 recorded `modal="再挑戦確認"`. `_pending_failed_exit_modal()` required `"再挑戦確認"` on every `setup_modal` frame in `tail`, rejecting the segment on `resume_campaign`.

## Key Changes

- **`server/gk/agent/produce.py`**: Hoisted `retry_end_labels` alongside `retry_produce_tokens` (DRY) and preserved raw `confirm_btn.text` for `is_retry_confirm_modal` when `confirm_btn.kind == "button"` and `_clean(confirm_btn.text).lstrip("×xX✕✖メ") in retry_end_labels` (in addition to `retry_produce_tokens`), keeping `_anchored_tap()` exact-label verification and `ProduceGuard` checks intact while preserving `"プロデュース終了"` normalization for split-text OCR fallbacks.
- **`server/gk/agent/campaign_state.py`**: Allowed `h.get("recommendation") is None` on intermediate `setup_modal` transition frames in `_pending_failed_exit_modal()` while keeping `last` verified as `"再挑戦確認"` with zero `planned_tap`s in `tail` and still rejecting any non-`None` unrelated or empty modal recommendation.
- **`server/tests/agent/test_final_retry.py`**: Added `test_wave73c_failed_exit_x_button_and_transition_resume` covering leading-icon variants (`X プロデュース 終了`, `× プロデュース終了`, `メプロデース終了`), fail-closed negatives (jewel danger overlay, passing exam, unrelated modal in tail, empty `{}` recommendation in tail, unspent free retry), and an isolated `tmp_path` replay of `/tmp/speedrun_paused28_scene.json` + `20261230-185638-初-legend-篠澤広_光景_`.

## Verification / Results

- `test_final_retry.py` + `test_review_resume.py` + `test_produce.py -k "retry_confirm_modal or wave73c"` — all passing.
- `python3 tools/check_policy_tags.py` — clean.
- `git diff --check` — clean.

## Next Steps

- Critic review and merge/push to `origin/main`.
