# Wave 70L — Resume post-final landscape Live MV (`TAP TO START` / playing MV)

## Goal

Unblock Live Run #28 (`20261229-204707-初-legend-氷渡香名江_メタモルフォーゼ_`), which paused safely with `stopped safely: unverified receipt (missing matching reward transition)` when calling `produce_play(resume_campaign=...)` on `/tmp/run28_meta_paused12_scene.json` (`960×540` landscape Victory Live MV title card: `メタモルフォーゼ` / `TAP TO START`) after clearing W18 Final Exam (`exam_ranking` `keep_final`, rank 1, `week_completed == 18`).

## Commit SHA

`pending` (branch `t3/wave-70l-resume-post-final-mv`, local commit before integration)

## Root Cause

1. `/tmp/run28_meta_paused12_scene.json` is a `960×540` landscape Live MV title card (`メタモルフォーゼ`, `氷渡香名江`, credits, `TAP TO START`) without portrait live-camera markers, so `inspect_produce_screen(first_view, guard=guard)` classified it as `kind="unknown"`.
2. In `produce_play()`'s `resume_campaign` opening check (`if opening == "unknown":`), after `campaign_state.restore()`, only retryable network errors, 相談 purchase receipts, and reward receipts (`_matched_receipt`) were accepted — there was no check for a post-W18 landscape Live MV opening, so it raised `ValueError("missing matching reward transition")`.
3. Additionally, inside the main loop on `screen == "unknown"`, Wave 67T's `_is_landscape_mv_reveal_candidate()` intentionally excludes `TAPTOSTART` and frames with `> 2` OCR tokens, so a landscape `TAP TO START` title card had no handler to tap the OCR-anchored `TAP TO START` element; and substring-matching `"AP"` in `_LANDSCAPE_MV_FORBIDDEN_CUES` false-matched `"TAP"` in `"TAP TO START"`.

## Key Changes

- [server/gk/agent/produce.py](../../server/gk/agent/produce.py):
  - Extracted DRY `_has_cleared_final_exam(state)` (reused by both `post_final_mv_budget` initialization and resume verification): requires `week >= total_weeks`, no pending `retry_context`/`retry_entry`, and either `state.post_produce` or a passing W18 `exam_ranking` row in history (fails closed on pre-W18, uncleared W18, or failed W18).
  - Extracted DRY `_has_landscape_mv_forbidden_cue(text)` (word-boundary regex for ASCII alpha tokens like `AP`, substring check for CJK/currency cues), shared by `_landscape_mv_skip_control()` and `_landscape_mv_tap_to_start_el()`.
  - Added fail-closed `_landscape_mv_tap_to_start_el(v, r, danger=...)` and `_is_post_final_landscape_mv_opening(v, r, state, guard=...)` (requiring `_has_cleared_final_exam`, `not danger.dangerous`, `not danger.matches`, `v.dialog is None`, `_is_landscape_mv_scene`, and an explicit `TAP TO START` / reveal candidate / skip control match).
  - Wired `verified_post_final_mv` into `resume_campaign` `opening == "unknown"` (setting `state.post_produce = True` so `post_final_mv_active` is armed) and added bounded (`LANDSCAPE_MV_START_MAX_TAPS = 4`) OCR-anchored `TAP TO START` tapping via `guarded_tap()` in the main loop so Wave 67T's guarded MV reveal & `スキップ` follow seamlessly.
- [server/tests/agent/test_produce.py](../../server/tests/agent/test_produce.py): Added `test_wave70l_resume_campaign_adopts_post_final_landscape_mv_and_taps_start` (synthetic `TAP TO START`, playing landscape MV, `dry_run=1`, and isolated `tmp_path` replay of Live Run #28 `/tmp/run28_meta_paused12_scene.json`) and `test_wave70l_resume_campaign_landscape_mv_fail_closed_negatives` (portrait title screen `TAP TO START`, pre-W18, uncleared W18, failed W18, open dialog, and jewel/retire/AP cues).
- Pure Python, zero Rust changes, zero hardcoded pixel coordinates or song/idol names.

## Verification / CRN Results

- **Isolated Live Run #28 saved-frame replay** (`/tmp/run28_meta_paused12_scene.json` + `20261229-204707-初-legend-氷渡香名江_メタモルフォーゼ_.json` copied into `tmp_path`):
  - `ProduceGuard().check_tap(v, "TAP TO START", ...)` -> `"allow"`
  - `produce_play(resume_campaign=...)` adopts `verified_post_final_mv`, taps OCR-anchored `TAP TO START` at `(0.5005, 0.9102)`, then chains Wave 67T `MV画面` -> `スキップ` -> confirm `スキップ` -> `TAPで次へ` -> `完了` (`produce complete: rank SS+, score 20,772`).
- **Targeted pytest**: `pytest server/tests/agent/test_produce.py -k "wave70l or wave67t or victory_live or post_final_mv"` — `7 passed`.
- **Checks**: `python3 tools/check_policy_tags.py` (`81 policy IDs match`) and `git diff --check` clean.

## Next Steps

- Resume Live Run #28 via `resume_campaign="20261229-204707-初-legend-氷渡香名江_メタモルフォーゼ_"`.
