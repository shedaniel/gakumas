# Wave 73A — Bare Stamina-Fragment HUD Reread on `week_schedule`

## 1. Goal

Root-cause and fix Speedrun Idol #3 (`篠澤広【光景】`) W14 `week_schedule` pause (`steps 24–33: stopped safely: screen=week_schedule had no planned tap 10 times`, `incomplete week_schedule HUD`, `/tmp/speedrun_paused26.{jpg,json}`, `20261230-182331-初-legend-篠澤広_光景_.jsonl`).

## 2. Commit SHA

`pending` (branch `t3/wave-73a-w14-schedule-hud`)

## 3. Key Changes

- **Root cause:** After W13 `おでかけ` (`Pポイント-80`), the W14 `week_schedule` HUD displayed `27/27` stamina and `0` P-points. Full-frame PP-OCR dropped both the leading `27/` of stamina (emitting only bare `"27"` at `box=[0.537, 0.0469, 0.05, 0.0156]`) and the single-digit `"0"` P-points. `_week_stamina_crop_plan()` only matched slashed/merged stamina strings (`\d{4,7}`, `\d{1,3}[/|｜lI!]\d{1,3}`, `[/|｜]\d{1,3}`) or fell back to a P-point anchor (`p_el`), so both `_reread_week_stamina()` and the downstream stamina-anchored `_reread_week_p_points()` returned unchanged, leaving `stamina=None`, `max_stamina=None`, `p_points=None`.
- **`server/gk/agent/produce.py`:**
  - Extracted shared DRY `_hud_horizontal_limits(v, x0, x1, y0, y1)` for top-HUD neighbor clamping across all crop branches in `_week_stamina_crop_plan()`.
  - Extended `_week_stamina_crop_plan()` with a strictly fail-closed bare stamina-row fragment branch (`0.28 <= cx <= 0.72`, `0.0 < cy < 0.075`, `e is not p_el`, `\d{1,3}`, unique candidate, capped above `p_el.box[1]` when `p_el` is present, and rejecting dialogs or ambiguous multiple fragments).
  - Recovering `27/27` via `_reread_week_stamina()` (2x crop) automatically unlocks `_reread_week_p_points()` (3x crop) to recover `p_points=0` with zero changes to `_reread_week_p_points()` or Rust.
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave73a_bare_stamina_fragment_crop_plan_and_fail_closed`, `test_wave73a_chained_stamina_and_ppoints_reread_async`, and isolated `tmp_path` saved-frame replay `test_wave73a_paused26_saved_frame_replay`.

## 4. Verification

- Isolated saved-frame replay (`/tmp/speedrun_paused26.{jpg,json}` + `campaign_state.restore`): raw view holds fail-closed (`incomplete week_schedule HUD`); reread recovers `(stamina=27, max_stamina=27, p_points=0, week=14)`, plans a legal W14 lesson (`Da.レッスン`), and passes `ProduceGuard.check_tap == "allow"`.
- Targeted `pytest` (`test_produce.py -k "wave73a or wave72y or stamina or p_points or hud_fallback"`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## 5. Next Steps

- Critic review and merge/push to `origin/main` while Hiro W14 continues live.
