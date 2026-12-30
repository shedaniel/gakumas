# Wave 72Y: Fix P-point-anchored stamina reread on `week_schedule`

## 1. Goal

Root-cause and fix Speedrun Idol #3 (`篠澤広【光景】`) W13 `week_schedule` pause (`step 46: stopped safely: screen=week_schedule had no planned tap 10 times`, `incomplete week_schedule HUD`, `/tmp/speedrun_paused24.{jpg,json}`, `20261230-175729-初-legend-篠澤広_光景_.jsonl`) where full-frame PP-OCR completely dropped the top-HUD stamina text box (`27/27`) across 10 consecutive frames while detecting P-points (`80`), week (`最終まで 5週`), stats (`991/958/854`), and all three W13 activities (`おでかけ`, `相談`, `活動支給`).

## 2. Commit SHA

- Stage 1 code-fix commit: `6a8341ac8dc1b5a469e2b22039b955e1119ab2a1` (amended in Stage 2 with tests and wave docs on branch `t3/wave-72y-week-schedule-stamina`).

## 3. Key Changes

- **`server/gk/agent/produce.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or idol names):
  - Extracted `_week_stamina_crop_plan()` and `_apply_reread_stamina()` (mirroring `_week_p_points_crop_plan()` / `_apply_reread_p_points()`).
  - Preserved existing single-candidate partial/misread stamina re-read behavior while adding a strictly fail-closed **P-point-anchored crop** when zero partial stamina candidates exist and a unique top-HUD P-points element (`p_el`) is present.
  - Derived the stamina crop directly above `p_el`, sized proportionally to `p_el` and bounded by neighboring left/right top-bar elements (`left_limit`, `right_limit`), so it works for both wide pill `button` anchors and narrow `text` digit anchors.
  - Preserved all fail-closed guards: returns `None` when `p_el` is missing/ambiguous, when multiple stamina candidates exist, when a dialog is open, or when 2x/3x padded crop OCR fails to parse valid `stamina`/`max_stamina` via `parse_week_status()`.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave72y_week_stamina_crop_plan_p_anchor_and_negatives`, `test_wave72y_reread_week_stamina_async_recovers_and_holds_on_blank`, and `test_wave72y_paused24_saved_frame_replay` (`tmp_path`-isolated replay of `/tmp/speedrun_paused24.{jpg,json}` + `campaign_state.restore` + `ProduceGuard`).

## 4. Verification / CRN Results

- **Saved-frame replay (`/tmp/speedrun_paused24.{jpg,json}` + `campaign_state.restore`):**
  - Raw frame holds fail-closed (`incomplete week_schedule HUD`, `planned_tap=None`).
  - `_reread_week_stamina()` recovers live stamina `27/27` (`pp=80`, `week=13`, `stats={vo:991, da:958, vi:854}`).
  - `scout_scene(..., deals=2)` plans `活動支給` (`allowance`, `point=[0.725, 0.8427]`) and passes `ProduceGuard.check_tap == "allow"`.
- **Tests & checks:**
  - `pytest server/tests/agent/test_produce.py -k "wave72y or stamina" -q`
  - `python3 tools/check_policy_tags.py`
  - `git diff --check`

## 5. Next Steps

- Critic review and push of `t3/wave-72y-week-schedule-stamina` by the orchestrator.
