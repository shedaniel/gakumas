# Wave 67L: Fix `week_schedule` merged stat box crop re-OCR (Run #26 W16)

## Goal
Fix Live Run #26 (`20261229-094354-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 18–27) W16 `week_schedule` stall (`incomplete week_schedule HUD` ×10) where PP-OCR merged `Vo 1186` + the blue `Da` icon + `Da 957` into a single wide box `"11863957"` (`box: [0.2333, 0.5302, 0.3444, 0.0344]`) while white `"行動を選択してください"` text over the idol's white apron was dropped by OCR — preventing `growth.missing_map_stats()` from reading the true live `Vo=1186` / `Da=957` pixels (tracked `st.stats["da"]` was stale `757` pre-W15 `授業`).

## Commit SHA
`pending` (branch `t3/wave-67l-week-schedule-merged-stat-reocr`)

## Root Cause
1. `growth.missing_map_stats()` (`server/gk/agent/growth.py`) already derives anchor-based multi-scale/mask stat column crops from the 3 growth-percentage and `/3000` cap-label anchors (zero hardcoded coordinates), and reads `Vo=1186` (6/6) and `Da=957` (5/6) directly from `/tmp/run26_meta_paused9.jpg`.
2. However, `growth.missing_map_stats()` (along with `_schedule_sp_view()` and `_reread_week_banner()` in `server/gk/agent/produce.py`) gated entry on literal `"行動を選択"` text in `view.elements`. On Run #26 W16, the white `"行動を選択してください"` prompt over the idol's white apron was invisible to PP-OCR, so `missing_map_stats()` returned `{}` immediately despite `inspect_produce_screen(view).kind == "week_schedule"` and `P手帳`, `最終まで 2週`, all 3 growth rates, and all 3 `/3000` caps being present.
3. Additionally, `growth.apply_map_stats()` only dropped existing stat-row elements whose `centre[0]` fell inside a column's `[rx0, rx1]` band, which could leave a wide merged box (`"11863957"`) behind when its center landed in the gap between tight column `rates` boxes, and `missing_map_stats()` did not guard against `run.frame()` returning `None`.

## Key Changes (Pure Python, Zero Rust Changes, Zero Hardcoded Coordinates/Names)
- **`server/gk/agent/produce.py`:**
  - Extracted shared DRY helper `_is_week_schedule_view(v)` (true when `"行動を選択"` / `"選んでください"` is present OR `inspect_produce_screen(v).kind == "week_schedule"`).
  - Reused `_is_week_schedule_view(v)` in `_reread_week_banner()` and `_schedule_sp_view()`.
- **`server/gk/agent/growth.py`:**
  - Updated `missing_map_stats()` to use `produce._is_week_schedule_view(view)` (still requiring `not view.dialog`, `hasattr(run, "frame")`, `view.find("P手帳")`, valid 3 growth rates, 2–3 aligned cap labels, and week banner) and added a fail-closed `frame is None or getattr(frame, "ndim", 0) < 2` guard.
  - Updated `apply_map_stats()` to also drop wide merged out-of-cap stat-row boxes (`t.isdigit() and int(t) > cap` overlapping `[rx0, rx1]` in the stat-value band `top - 0.14 <= e.centre[1] < top + 0.01`).
- **`server/tests/agent/test_produce.py`:**
  - Added `_wave67l_run26_paused9_view()`, `test_wave67l_merged_stat_box_run26_paused9_replay()`, `test_wave67l_apply_map_stats_drops_wide_merged_box_between_columns()`, and `test_wave67l_merged_stat_box_negative_fail_closed()`.

## Verification
- **Isolated `tmp_path` live-frame replay** of `20261229-094354-初-legend-氷渡香名江_メタモルフォーゼ_` against `/tmp/run26_meta_paused9.jpg` + `/tmp/run26_meta_paused9_scene.json` with real `Reader()` + real Rust `terminal.activity` (`deals=16`):
  - Recovered `stats == {"vo": 1186, "da": 957, "vi": 1402}` (updating stale `da: 757 -> 957`).
  - Evaluated W16 lessons (`Vi.レッスン`: `18617.25`, `Vo.レッスン`: `17965.25`, `Da.レッスン`: `17285.125`) and planned legal tap `Vi.レッスン @ [0.7232, 0.8046]` with `ProduceGuard.check_tap == "allow"`.
- **Tests & checks:**
  - `pytest server/tests/agent/test_produce.py -k "wave67l or wave67j or wave67h or wave67f or week_schedule" -q`
  - `pytest server/tests/agent/test_growth_handoff.py -q`
  - `python3 tools/check_policy_tags.py`
  - `git diff --check`

## Next Steps
- Resume Live Run #26 W16 through the guarded automated controller.
