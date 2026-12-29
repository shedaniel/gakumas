# Wave 67H — Fail-Closed `week_schedule` Week Advance on Missing Week-Digit OCR

## Goal
Fix Live Run #26 (`20261229-075037-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 101–110) Week 3 `week_schedule` stall (`invalid produce config: terminal: unavailable school venue` ×10) when OCR drops the stylized week digit in the top-left badge (`中間まで 週`), and prevent the same stall across both distinct-schedule and consecutive identical-schedule weeks (e.g. W1 `授業` → W2 `授業`). Pure Python only (`server/gk/agent/produce.py`, `server/gk/agent/campaign_state.py`, tests, docs; zero Rust changes, zero hardcoded coordinates/names).

## Commit SHA
`pending` (branch `t3/wave-67h-week-advance-missing-ocr`)

## Root Cause
After completing W2 `授業` (`steps 51–100`), Run #26 entered W3 `week_schedule` (`/tmp/run26_meta_paused4_scene.json`) showing `中間まで 7 週`, HP `20/30`, P-points `160`, stats `Vo 315 / Da 195 / Vi 235`, and legal buttons `おでかけ` + `活動支給`. PP-OCR dropped the `7` and emitted `"中間まで 週"`, so `parse_week_status()` returned `ws.week = None`. Because `st.week` was only updated when `ws.week is not None`, `st.week` stayed at `2`, and `terminal.activity()` was invoked with `week=2` (which only allows `授業`) and W3 options `["outing", "allowance"]`, failing closed with `invalid produce config: terminal: unavailable school venue` for 10 consecutive ticks.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Added durable `ProduceState.week_completed: int | None` (serialized in `to_dict()` / `from_dict()`) and `ProduceState.note_week_screen(screen)` (reused in `scout_scene()` and `produce_play()`) to record when a confirmed `week_schedule` action actually enters an in-week activity screen (`_WEEK_ACTIVITY_SCREENS`) or confirms `休み確認` (`休む`), and clear `week_completed` whenever `ws.week` is read directly or `st.week` advances.
  - Extracted shared DRY `_week_schedule_spec(week)` and `_week_options_match_spec(options, spec, require_complete=...)` (reused by both `_week_hud_fallback_info()` from Wave 67F and the new advancement helper), plus `_visible_week_phase(v, ws)` and `_has_completed_week_in_history(st, week)`.
  - Added strictly fail-closed `_infer_missing_week_advance(v, st, ws)` in `scout_scene()` `week_schedule` handling (before `_week_hud_fallback_info` and `terminal.activity`):
    - Only advances by `+1` (`next_week = st.week + 1`) when `ws.week is None`, `not ws.has_merged_option`, and `st.difficulty == "legend"` (`total_weeks == 18`).
    - Requires `ws.options` to strictly match `produce_master.week_schedule(next_week)` (including all 3 `Vo/Da/Vi` lessons on lesson weeks) and requires visible phase text (`中間まで` → `1 <= next_week < 10`, `最終まで` → `11 <= next_week < 18`) not to contradict `next_week` (or be ambiguous).
    - Requires either completed-week evidence (`st.week_completed == st.week` or `_has_completed_week_in_history(st, st.week)`) OR a schedule contradiction against `st.week` (`not (visible_kinds <= cur_allowed_kinds)`).
    - Consumes `st.week_completed = None` and clears `st.last_week_pick` / `st.week_confirm_pending` on advance so repeated `week_schedule` ticks never double-advance, and pairs seamlessly with Wave 67F when both week digit and 1 stat are missing.
- **`server/gk/agent/campaign_state.py`**:
  - Added `"week_completed"` to `DURABLE` so completed-week tracking survives `resume_campaign` segment boundaries.
- **`server/tests/agent/test_produce.py`**:
  - Added 3 focused Wave 67H tests covering direct + isolated `tmp_path` `resume_campaign` replay of `/tmp/run26_meta_paused4_scene.json` (W2 → W3, `おでかけ`, `ProduceGuard.check_tap == "allow"`), consecutive identical-schedule weeks (W1 `授業` → W2 `授業` advancing once only) + combined Wave 67H/67F missing-week + missing-stat fallback, and 5 fail-closed negative cases (phase contradiction, schedule contradiction, merged schedule box, uncompleted same-schedule week, and readable `ws.week`).

## Verification
- Isolated `tmp_path` replay of Run #26 (`20261229-075037-初-legend-氷渡香名江_メタモルフォーゼ_`) against `/tmp/run26_meta_paused4_scene.json`: `st.week` advances `2 -> 3` (`reason=week_completed+schedule_mismatch`, `phase=midterm`), `terminal.activity` ranks `おでかけ` (`17209.25`) over `活動支給` (`16297.75`), and `produce_play` taps `おでかけ` with `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`server/tests/agent/test_produce.py -k "wave67f or wave67h or incomplete_week or week_schedule"`): `14 passed, 320 deselected`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Resume live Run #26 on Week 3 `week_schedule` via the guarded controller.
