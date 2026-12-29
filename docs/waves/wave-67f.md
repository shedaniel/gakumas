# Wave 67F — Bounded `week_schedule` Incomplete-HUD Fallback (Sole-Option & Obscured Stat)

## Goal
Fix Live Run #26 (`20261229-072313-初-legend-氷渡香名江_メタモルフォーゼ_`) Week 1 `week_schedule` Steps 62–71 stall (`stopped safely: screen=week_schedule had no planned tap 10 times`, `wait_activity`, `reason="incomplete week_schedule HUD"`), and prevent W2–W17 stalls when a single stat is obscured over a bright outfit while HP, P-points, the other 2 stats, and all scheduled options are clearly readable. Pure Python only (`server/gk/agent/produce.py`, tests, docs; zero Rust changes, zero hardcoded idol names/coordinates).

## Commit SHA
`pending` (branch `t3/wave-67f-week-schedule-incomplete-hud`)

## Root Cause
On `/tmp/run26_meta_paused3_scene.json` (Week 1 `week_schedule`), OCR read `30/30` HP, `160` P-points, `Vo=204`, `Vi=231`, `growth_reading` (`21.1%` / `17.6%` / `33.5%`), and the sole legal activity button `授業`, while missing the week digit (`"中間まで • 週"`) and obscuring `Da=95` over the white apron (`ws.stats={"vo": 204, "da": None, "vi": 231}`). `scout_scene()` ran `growth.incomplete_schedule_hud(v, st, ws)` unconditionally before checking for a sole legal option and with no bounded retry fallback to tracked `st.week` / `st.stats`, burning 10 `wait_activity` ticks and aborting.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Added runtime-only `ProduceState._week_hud_incomplete_streak` (reset when leaving `week_schedule`, on `ws.has_merged_option`, or once HUD is complete/recovered).
  - Added pure, strictly fail-closed `_week_hud_fallback_info(st, ws, options)` backed by `_SCHEDULE_STEP_TO_WEEK_KIND` and `produce_master.week_schedule(st.week)`:
    - **Sole-option week fallback** (`_WEEK_HUD_SOLE_OPTION_RETRY_THRESHOLD = 1`): after 1 retry frame, when `len(options) == 1` matches a genuinely single-step week (excluding 3-lesson weeks so partial lesson OCR never qualifies), falls back to tracked `st.week` / `st.stats` and proceeds with the sole legal option.
    - **Multi-option missing-stat fallback** (`_WEEK_HUD_MULTI_OPTION_RETRY_THRESHOLD = 2`): after 2 consecutive retries, when all scheduled options for `st.week` (including all 3 `Vo/Da/Vi` lessons on lesson weeks) are visible, falls back to tracked `st.week` / `st.stats` for the single missing stat.
    - **Strict fail-closed guards**: always holds when `ws.has_merged_option` is True, HP or P-points are missing, `st.stats_suspect` is non-empty, `st.week` is unknown/invalid or disagrees with `ws.week`, `< 2` stats are readable, any readable stat disagrees with `st.stats`, or any missing stat lacks a positive tracked integer.
  - Wired `_week_hud_fallback_info()` into `scout_scene()` after computing legal `options`, logging a clear `WARNING` and recording `result["parsed"]["hud_fallback"]`.
- **`server/tests/agent/test_produce.py`**:
  - Added 3 focused Wave 67F unit tests covering direct + isolated `tmp_path` `resume_campaign` replay of `/tmp/run26_meta_paused3_scene.json` (`授業`, `ProduceGuard.check_tap == "allow"`), multi-option W4 obscured-stat recovery after 2 retries, and 7 negative fail-closed cases (merged box, missing HP, missing P-points, `< 2` readable stats, unknown week, partial 3-lesson row, pending `stats_suspect`).

## Verification
- Isolated `tmp_path` `resume_campaign="20261229-072313-初-legend-氷渡香名江_メタモルフォーゼ_"` replay against `/tmp/run26_meta_paused3_scene.json` + `/tmp/run26_meta_paused3.jpg`: Step 1 waits once, Step 2 falls back (`mode=sole_option`, `week=None->1`, `missing_stats=da`) and taps `授業` (`ProduceGuard.check_tap == "allow"`).
- Targeted pytest (`server/tests/agent/test_produce.py -k "wave67f or incomplete_week or week_schedule"`): `11 passed`.
- Regression pytest (`server/tests/agent/test_wave58e_ux_speed.py`): `6 passed`.
- `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`) and `git diff --check` (clean).

## Next Steps
- Resume live Run #26 on Week 1 `week_schedule` via the guarded controller.
