# Wave 72P — Fix merged adjacent `week_schedule` stat HUD boxes

## 1. Goal

Diagnose and fix the Speedrun Idol #2 (`倉本千奈【Wonder Scale】`, `20261230-145235-初-legend-倉本千奈_Wonder_Scale_`) W16 `week_schedule` pause (`screen=week_schedule had no planned tap 10 times`, `incomplete week_schedule HUD`, `/tmp/speedrun_paused14.{jpg,json}`), where PP-OCR merged adjacent 4-digit Da/Vi stat values into `"11631613"`.

## 2. Commit SHA

`pending` (branch `t3/wave-72p-merged-stat-hud`)

## 3. Root Cause & Key Changes

1. **Root cause:**
   - On W16 `week_schedule` (Vo `376`, Da `1163`, Vi `1613`), PP-OCR merged the adjacent 4-digit Da and Vi stat numbers into a single wide box (`"11631613"`, `box=[0.4352, 0.5281, 0.3722, 0.0354]`) and degraded Vo's growth rate `"11.4%"` on dark background to `"4%"`.
   - `_hud_stat_axis_anchors()` in `server/gk/agent/produce.py` required all 3 `%` elements to pass `parse_pct_with_icon()` (`DD.D%`), so it returned `[None, None, None]`.
   - Rust `parse_week_status` ignored 8-digit `"11631613"` (`da=None`) and fell back to the background whiteboard `timer` `"10:00"` for Vi (`vi=10`), which `_element_has_stat_value()` did not reject; after 3 frames `StatFilter` accepted `vi=10` and `incomplete_schedule_hud` looped `wait_activity` 10 times.
2. **Key changes (`server/gk/agent/produce.py`, pure Python, zero Rust changes, zero hardcoded pixel coords or idol names):**
   - Updated `_hud_stat_axis_anchors()` to accept 3 evenly-spaced horizontal-band `%` anchors when at least 2 parse via `parse_pct_with_icon()` and the 3rd matches `_HUD_STAT_PCT_LOOSE_RE` (tolerating a single degraded integer `%` like `"4%"`).
   - Added strictly fail-closed `_split_merged_stat_pair()` and `_split_hud_merged_stats()` in `parse_week_status()` (appending synthetic column-aligned `text` elements after `v.elements` to preserve original `UiTarget.element_index` lookups): requires all 3 column anchors, a wide `text`/`icon` box directly above the anchor row spanning exactly one adjacent column pair (`Vo/Da` or `Da/Vi`), and a unique valid in-range `(left, right)` split (`1 <= val <= cap`, no leading zeros, rejecting ambiguous splits like `"1201200"`).
   - Rejected `e.kind == "timer"` and `":"`-delimited clock strings in `_element_has_stat_value()` so background clocks (`10:00`, `16:00`) are never validated as stat values.

## 4. Verification

- **Saved-frame replay (`/tmp/speedrun_paused14_scene.json` + `campaign_state.restore`):** `parse_week_status` parses `week=16`, `stamina=18/28`, `p_points=90`, `stats={'vo': 376, 'da': 1163, 'vi': 1613}`; `scout_scene` clears `stats_suspect` after 5 agreeing frames and plans `Da.レッスン` (`11555.4`).
- **Unit & fail-closed tests (`server/tests/agent/test_produce.py`):**
  - `test_wave72p_split_merged_stat_pair_unit_and_fail_closed`
  - `test_wave72p_parse_week_status_merged_stats_and_fail_closed`
  - `test_wave72p_saved_paused14_scene_replay`
- **Checks:** Targeted `pytest`, `python3 tools/check_policy_tags.py`, and `git diff --check` all passed.

## 5. Next Steps

- Ready for Critic review and push to `origin/main`.
