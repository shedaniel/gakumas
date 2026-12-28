# Wave 64D — Guard Merged Multi-Lesson OCR Boxes & Recover Missed `week_schedule` Confirm Wait

## 1. Goal

Fix the Live Run #24 (`20261228-215021-初-legend-葛城リーリヤ_Agitato_`) W7 `week_schedule` failure in pure Python (zero Rust changes) so `gk-actions` can restart immediately and resume Run #24:
1. Never collapse a merged multi-lesson/multi-activity OCR box (e.g. Step 274 `"Vo.レッスンDa.レッス:Vi.レッスン"`, `box=[0.1593, 0.8281, 0.687, 0.0521]`) into a single `"sole_legal_option"` whose center taps the wrong tile (`Da.レッスン`).
2. Recover cleanly when a 2nd-tap confirm merely moved selection instead of opening the activity (`week_confirm_pending` stuck on `week_schedule` with `SELECT` visible for 10 ticks in Steps 276–285).

## 2. Commit SHA

`pending` (branch `t3/wave-64d-merged-lesson-schedule`, pure Python, no Rust changes)

## 3. Key Changes

- **`server/gk/agent/produce.py`:**
  - Added `_is_merged_schedule_text()` and `_is_merged_schedule_option()` (rejecting `>= 2` lesson/oikomi suffixes, `>= 2` distinct stat tokens in a lesson/oikomi box, `>= 2` distinct schedule activity labels, or non-exam width `> _MAX_SINGLE_SCHEDULE_OPTION_WIDTH = 0.36`, while preserving valid single tiles like `追い込みレッスン` and excluding tooltip sentences).
  - Updated `parse_week_status()` to drop merged `WeekOption` boxes, scan lower-band elements for unemitted merged schedule labels, and set `WeekStatus.has_merged_option = True` (without altering `WeekStatus.to_dict()` parity).
  - Guarded `scout_scene()` on `week_schedule` so `ws.has_merged_option` fails closed to `{"kind": "wait_activity", "action": "wait_schedule_ocr", "reason": "merged schedule OCR box; reread"}` with `planned_tap=None` instead of collapsing into `"sole_legal_option"`.
  - Added `ProduceState.clear_week_confirm_pending(reset_recoveries=...)` (DRY across all clear sites) and bounded recovery on `week_confirm_pending`: when `week_schedule` still shows `SELECT` (or `state == "selected"`) for `>= 2` frames and `>= 2.0s` (`_WEEK_CONFIRM_SELECT_RECOVERY_S = 2.0`, `_WEEK_CONFIRM_SELECT_MIN_FRAMES = 2`, capped at `_WEEK_CONFIRM_MAX_RECOVERIES = 2` per week), clear the stale wait and re-plan cleanly on `week_schedule`. Closing schedule frames without `SELECT` remain strictly held in `wait_activity`.
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave64d_merged_lesson_schedule_box_fails_closed` (Step 274 3-lesson merge, 2-lesson partial merge, multi-activity merge, and valid `追い込みレッスン`).
  - Added `test_wave64d_wait_activity_recovers_from_missed_confirm_with_select` (closing frame without `SELECT` held, 2-frame + `>= 2.0s` recovery with `SELECT`, and bounded 2-recovery cap).
  - Added `test_wave64d_resume_run24_paused_w7_week_schedule` (Run #24 W7 paused scene with occluded `SP Vo.レッスン` + `SELECT` -> `locate_selected` -> `confirm_selected` with `ProduceGuard.check_tap == "allow"`).

## 4. Verification Results

- **Targeted pytest:**
  - `server/tests/agent/test_produce.py -k "schedule or wait_activity or lesson or merged"`: **34 passed**, 285 deselected.
  - `server/tests/agent/test_terminal.py -k "confirm or hold"`: **3 passed**, 32 deselected.
  - `server/tests/agent/test_produce_screen_rust.py -k "week_status"`: **1 passed**, 91 deselected.
- **Isolated Run #24 `resume_campaign` replay** on `/tmp/run24_agitato_paused_scene.json` + `/tmp/run24_agitato_paused.jpg` (`20261228-215021-初-legend-葛城リーリヤ_Agitato_`):
  - `dry_run=1`: `dry_run: matching campaign checkpoint`, `taps=[]`.
  - `dry_run=0`: `confirm_selected` tapping `SELECT` tile center `[0.2741, 0.7677]` (`SP Vo.レッスン`), `ProduceGuard.check_tap == "allow"`.
- **Checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean, Rust modified: **No**.

## 5. Next Steps

- Restart `gk-actions` and resume Live Run #24 (`resume_campaign="20261228-215021-初-legend-葛城リーリヤ_Agitato_"`).
- Optionally mirror the merged-schedule box guard into Rust `crates/gk-produce-ui/src/screen/week.rs` during the next planned Rust build.
