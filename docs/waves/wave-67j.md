# Wave 67J — Bounded `week_schedule` Clipped-Stamina HUD Fallback

## Goal
Fix Live Run #26 (`20261229-083237-初-legend-氷渡香名江_メタモルフォーゼ_`, steps 427–436) Week 14 `week_schedule` stall (`incomplete week_schedule HUD` ×10) when PP-OCR clips the stamina numerator (`"/30"` instead of `"27/30"`) while week, P-points, all 3 stats, and all 3 lesson options are clearly readable. Pure Python only (`server/gk/agent/produce.py`, tests, docs; zero Rust changes, zero hardcoded coordinates/names).

## Commit SHA
`pending` (branch `t3/wave-67j-week-schedule-stamina-fallback`)

## Root Cause
On `/tmp/run26_meta_paused7_scene.json` (Week 14 `week_schedule`), PP-OCR read `最終まで 4週` (W14), P-points `65`, all 3 stats (`Vo=725`, `Da=652`, `Vi=1228`), and all 3 lesson buttons (`Vo.レッスン`, `Da.レッスン`, `Viレッスン`), but clipped the stamina numerator `"27"` leaving only `"/30"` (`box: [0.5111, 0.0437, 0.087, 0.0229]`). Because Wave 67F's `_week_hud_fallback_info()` unconditionally required `ws.stamina is not None and ws.max_stamina is not None`, the controller held fail-closed for 10 consecutive ticks (`incomplete week_schedule HUD`) even though tracked state already held `stamina=27, max_stamina=30` and the visible top-HUD denominator `"/30"` matched `st.max_stamina=30`.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Added pure helper `_visible_hud_stamina_denom(v, ws)` (backed by `_HUD_STAMINA_DENOM_RE = r"^/(\d{2,3})$"`) to extract a unique top-center HUD denominator (`y < 0.12`, `0.25 <= cx <= 0.75`) when `ws.max_stamina` is `None`.
  - Extended `_week_hud_fallback_info(st, ws, options, *, v=None)` with a strictly fail-closed `mode="tracked_stamina"` branch when `ws.stamina is None`:
    - Requires 2 consecutive retries (`retries_done >= _WEEK_HUD_MULTI_OPTION_RETRY_THRESHOLD`).
    - Requires `not ws.has_merged_option`, `not st.stats_suspect`, and `ws.p_points is not None and ws.p_points == st.p_points`.
    - Requires **all 3 stats** (`vo`, `da`, `vi`) readable and matching `st.stats` (never stacks missing-stamina fallback on top of missing-stat fallback).
    - Requires valid tracked positive ints `0 < st.stamina <= st.max_stamina` AND visible stamina HUD denominator equal to `st.max_stamina`.
    - Requires `ws.week == st.week` (or valid tracked `st.week`) and complete schedule-option match against `_week_schedule_spec(st.week)` (including all 3 `Vo/Da/Vi` lessons on lesson weeks).
  - Wired `v=v` into `scout_scene()`, populating `ws.stamina`/`ws.max_stamina` and `result["parsed"]["stamina"]`/`["max_stamina"]` when `mode == "tracked_stamina"` activates, logging a clear `WARNING`, and recording `result["parsed"]["hud_fallback"]`.
- **`server/tests/agent/test_produce.py`**:
  - Added `_wave67j_run26_paused7_view()`, `test_wave67j_clipped_stamina_hud_run26_paused7_replay` (direct + isolated `tmp_path` `resume_campaign` replay of `/tmp/run26_meta_paused7_scene.json`), and `test_wave67j_clipped_stamina_hud_negative_fail_closed` (mismatched `"/36"`, missing `"/30"`, missing stat alongside missing stamina, mismatched `ws.p_points != st.p_points`, `ws.has_merged_option`, `st.stats_suspect`, and invalid tracked stamina).

## Verification
- Isolated `tmp_path` replay of Run #26 (`20261229-083237-初-legend-氷渡香名江_メタモルフォーゼ_`) against `/tmp/run26_meta_paused7_scene.json` with real Rust `terminal.activity`: Steps 1–2 wait cleanly (`incomplete week_schedule HUD`); Step 3 recovers `27/30` (`mode="tracked_stamina"`), ranks `Vo.レッスン` (`18575.47`) > `Da.レッスン` (`18389.53`) > `Vi.レッスン` (`17445.50`), and plans `Vo.レッスン @ [0.2732, 0.8443]` with `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`server/tests/agent/test_produce.py -k "wave67f or wave67h or wave67j or incomplete_week or week_schedule"`): `16 passed, 320 deselected`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Resume live Run #26 on Week 14 `week_schedule` via the guarded controller.
