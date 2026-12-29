# Wave 67T: Guarded Post-Final Landscape MV Skip

## Goal
In `server/gk/agent/produce.py`, eliminate the passive ~2.5-minute (`528`-tick) wait during post-Final-Exam landscape Live MVs (`w > h`, e.g. `960x540`, after W18 Final Exam `exam_ranking` / `keep_final`) by adding a strictly fail-closed bounded reveal tap, OCR-matched `スキップ` / `SKIP` / `スキップする` button tap, and guarded confirmation dialog flow — falling back seamlessly to the existing passive wait on unskippable first-time MVs.

## Commit SHA
`pending` (branch `t3/wave-67t-landscape-mv-skip`)

## Key Changes (Pure Python, Zero Rust Changes, Zero Hardcoded Pixel Coordinates)
- **`server/gk/agent/produce.py`:**
  - Added bounded landscape MV constants: `LANDSCAPE_MV_REVEAL_MAX_TAPS = 2`, `LANDSCAPE_MV_REVEAL_MIN_FRAME_GAP = 3`, `LANDSCAPE_MV_REVEAL_MIN_ELAPSED_S = 5.0`, `LANDSCAPE_MV_SKIP_MAX_TAPS = 4`.
  - Extracted DRY `_view_size()` and `_is_landscape_frame()` helpers and reused them in `_is_landscape_mv_scene()`.
  - Added strictly fail-closed `_is_landscape_mv_reveal_candidate(v, r, *, danger=None)` requiring landscape (`w > h`), no dialog, no danger/caution (`classify_danger`), no loading/interrupt cues, zero buttons/tiles, and empty or minimal watermark-only OCR.
  - Added strictly fail-closed `_landscape_mv_skip_control(v, r, *, danger=None)` reusing `_is_skip_control_text()` to match a unique enabled `スキップ` / `SKIP` / `スキップする` button on landscape MV frames, or a strictly verified confirmation dialog (`ライブをスキップ` / `スキップしますか` with enabled `キャンセル` + unique `スキップ`/`スキップする`/`SKIP`/`はい`/`決定`/`決定する` and zero jewel/shop/billing/retire/destructive cues).
  - Wired both into `produce_play()` strictly gated on `post_final_mv_active` (`not dry_run`, `not state.retry_context`, `not state.retry_entry`, `state.week >= state.total_weeks`, and `post_final_mv_budget or state.post_produce`), routing every reveal tap (normalized frame center `(0.5, 0.5)`) and skip/confirm tap through `guarded_tap()` (`ProduceGuard.check_tap == "allow"`), resetting counters on repeated finals, and falling back seamlessly to the existing `528`-tick passive wait after 2 bounded reveal attempts.
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave67t_post_final_landscape_mv_bounded_reveal_and_passive_fallback`, `test_wave67t_post_final_landscape_mv_reveal_skip_and_confirm_dialog`, and `test_wave67t_landscape_mv_skip_fail_closed_negatives` covering bounded reveal taps (max 2, spaced `>= 3` frames and `>= 5s`) + passive fallback, `スキップ`/`SKIP`/`スキップする` + confirmation dialogs (`スキップ`/`はい`/`決定`), and fail-closed negatives (portrait frames, pre-W18 week, failed/uncleared W18, jewel/shop/billing/retire dialogs, dim/duplicate skip buttons, missing `キャンセル`, loading overlays).
  - Updated `test_keep_final_arms_post_final_mv_budget_normal_and_review_resume` tap assertions for the 2 bounded reveal taps on its 95-frame unskippable landscape MV fixture.

## Verification
- Targeted `pytest server/tests/agent/test_produce.py -k "wave67t or test_victory_live_mv_tap_to_start_post_produce"` (`4 passed`)
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## Next Steps
- Merge `t3/wave-67t-landscape-mv-skip` and validate on the next live post-Final Victory Live MV.
