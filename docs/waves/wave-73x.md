# Wave 73X — Fix drink recovery HUD OCR jitter in `terminal.scout`

## Goal
Eliminate the `Failed: campaign offer changed during calculation` failure on W16 `week_schedule` during Speedrun Idol #8 (`姫崎莉波【L.U.V】`, run `20261231-012544-初-legend-姫崎莉波_L_U_V_`, step 303, `/tmp/speedrun_paused49.{jpg,json}`).

## Commit SHA
`pending` (amended locally on `t3/wave-73x-w16-schedule-offer-jitter`)

## Root Cause
In `server/gk/agent/produce.py::_recover_visible_drinks`, the non-battle HUD gate required:
1. `"審査基準" in t or "審查基準" in t` (without `ocr_norm.fold_jp_ocr`), missing Simplified Chinese `審查基准` (`基准` → `基準`), and
2. `re.fullmatch(r"\d{1,2}/\d{1,2}", t)` (without falling back to `parse_week_status`), missing slash-dropped stamina `27133`.

Across the five consecutive W16 `week_schedule` scenes captured at step 303 (`events.jsonl` seq `5453, 5455, 5457, 5459, 5461`), PP-OCR jittered between:
- `seq 5453` (`replan=0` view): `審查基准` + `27/33` → `_recover_visible_drinks` returned early → `drinks` stayed stale `['フレッシュビネガー', 'ミックススムージー']` (cached under `key_A`).
- `seq 5455`, `5457` (`replan=0` post-sim checks): `審查基準` + `27/33` → `_recover_visible_drinks` ran → `drinks` updated from toolbar art to `['フレッシュビネガー', 'フレッシュビネガー']` (`key_B != key_A`) → 2 consecutive cache misses triggered `re-planning on fresh screen (1/2)` with `seq 5457` (`key_B`).
- `seq 5459`, `5461` (`replan=1` post-sim checks): `審查基準` + `27133` (`5459`) and `審查基准` + `27/33` (`5461`) → `_recover_visible_drinks` returned early again → `drinks` reverted to `['フレッシュビネガー', 'ミックススムージー']`, hitting `key_A` in `session["cache"]` instead of `key_B` → `_keys_equivalent(before, session["keys"])` failed twice → `Failed: campaign offer changed during calculation`.

## Key Changes
- **`server/gk/agent/produce.py` (`_recover_visible_drinks`)**:
  - Fold HUD element text via `ocr_norm.fold_jp_ocr(t)` when checking for `"審査基準"` (matching `growth.py` and `supply.py`).
  - When no raw `\d{1,2}/\d{1,2}` stamina text matches, fall back to the shared `parse_week_status(view, total_weeks=state.total_weeks, midterm_week=state.midterm_week)` parser and require both `ws.stamina is not None` and `ws.max_stamina is not None`.
  - Strictly fail-closed when `"審査基準"` is absent, `view.dialog` is active, or top-bar stamina cannot be parsed.
- **`server/tests/agent/test_drink_recovery.py`**:
  - Added parametrized unit tests for `審査基準`/`審查基準`/`審查基准`/`審査基准` and `27/33`/`27133` (`test_wave73x_recover_visible_drinks_hud_ocr_jitter`).
  - Added 4 fail-closed negative tests (missing criteria, missing stamina, off-HUD `27133`, active dialog) (`test_wave73x_recover_visible_drinks_fail_closed`).
  - Added `tmp_path`-isolated saved-frame replay across all 5 archived incident scenes (`seq 5453, 5455, 5457, 5459, 5461`) verifying consistent drink recovery and `ProduceGuard().check_tap == "allow"` (`test_wave73x_archived_w16_jitter_sequence_recovers_consistently`).

## Verification
- Saved-frame replay with `campaign_state.restore(..., expected_id="20261231-012544-初-legend-姫崎莉波_L_U_V_")` + real OCR reader + `service.cfg.data`: all 4 consecutive incident scene pairs (`5453→5455`, `5455→5457`, `5457→5459`, `5459→5461`) and `/tmp/speedrun_paused49.{jpg,json}` recover `drinks=['フレッシュビネガー', 'フレッシュビネガー']` with 0 replans, `screen=week_schedule`, `planned_tap=Vi.レッスン`, and `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`server/tests/agent/test_drink_recovery.py`, `server/tests/agent/test_terminal.py -k week_schedule`), `python3 tools/check_policy_tags.py`, and `git diff --check`: all passed.

## Next Steps
- Merge `t3/wave-73x-w16-schedule-offer-jitter` and resume Speedrun Idol #8 (`姫崎莉波【L.U.V】`) from W16.
