# Wave 65A — `rental_picker` 3rd-row reward tiles, jitter-proof exhaustion & bounded `リスト更新`

## Goal

Fix three concrete `rental_picker` gaps observed in Live Run #24 (`20261228-215021-初-legend-葛城リーリヤ_Agitato_`, `scene-000.jpg`–`scene-014.jpg`) in pure Python without modifying Rust:

1. **Bottom-row reward tiles clipped at `y <= 0.79`:** 3rd-row reward tiles (`cy ≈ 0.805`) were dropped, bypassing `_row_contradicts_target` and causing 4 wasted inspect taps (`ゆずれもん`, `HikaChii`, `ラニッカ`, `もりぞう`).
2. **Viewport-exhaustion check defeated by OCR jitter:** At the bottom of the list (`scene-009.jpg`–`scene-014.jpg`), a clipped top-edge fragment (`y_min < 0.45`, no `PLv`) jittered (`45x螺00` / `45x螺20` / `45x螺80`) alongside `PLv66` / `PLV66` case flips, burning 5 redundant drags.
3. **Bounded friend-list refresh (`リスト更新`) on target miss:** Exhausting the initial 15-entry friend list fell back immediately instead of trying the free, instant circular-arrows list-refresh button (immediately left of `Lv` on the toolbar row).

## Commit SHA

- `pending` (branch `t3/wave-65a-rental-picker-refresh-and-cleanup`, pure Python — zero Rust modifications)

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Added DRY `_rental_footer_top(v)` (reusing `slot20.picker_footer_buttons`) to derive `tile_y_max = footer_top - 0.02` (fallback `0.84`, zero hardcoded coordinates) in `_extract_rental_rows()`, and associated eligible reward tiles (`0.08 <= w <= 0.22`, excluding below-footer tiles) with rows by vertical proximity to each row's `PLv`/name anchor.
  - Added `_normalize_plv_token()` (`PLv 66` / `PLV66` → `plv66`) and `_RentalRow.has_plv`; excluded clipped top-edge fragments (`not r.has_plv and r.y_min < 0.45`) from `viewport_sig`, inspect probing, and fallback row selection so bottom-of-list exhaustion detects a no-op scroll in 1 drag and never falls back to a clipped top fragment.
  - Added `RENTAL_PICKER_MAX_REFRESHES = 2`, `ProduceState.setup_rental_refreshes`, and fail-closed `_rental_refresh_point(v)` (strictly anchored from the detected `Lv` toolbar button, verified against `編成詳細` and `ProduceGuard.check_tap`, returning `None` when `v.dialog` is open or `Lv` is absent/ambiguous). On pass exhaustion with `setup_rental_refreshes < 2`, emits `refresh_rental_picker` (`リスト更新`), resets `setup_rental_scrolls`, `setup_rental_inspected_rows`, and `setup_rental_last_viewport`, and re-scans; wired `refresh_rental_picker` into `_scout_live_scene()`, `_MODERATE_SETTLE_ACTIONS`, and loop-detector disambiguation.
- **`server/tests/agent/test_rental_picker.py`:**
  - Added 4 focused unit/replay tests covering 3rd-row `y ≈ 0.805` reward tiles (contradict + match + below-footer exclusion), `PLv`/`PLV` + clipped-top-edge `viewport_sig` exhaustion, bounded `リスト更新` refresh (hit on refresh, 2× cap + fallback, dialog/missing-`Lv` fail-closed), and Run #24 saved scenes (`scene-000.jpg`, `scene-009.jpg`, `scene-010.jpg`) zero guard violations.

## Verification

- `server/tests/agent/test_rental_picker.py`: **14 passed** (`2.39s`).
- `server/tests/agent/test_produce.py -k rental`: **12 passed** (`7.18s`).
- Run #24 `scene-000.jpg`–`scene-014.jpg` replay: zero wasted inspect taps on 3rd-row tiles, immediate bottom-of-list exhaustion in 1 no-op scroll, `refresh_rental_picker` (`[0.5518, 0.8375]`) and `scroll_rental_picker` all `ProduceGuard.check_tap == "allow"`.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## Next Steps

- Monitor next live produce run's `rental_picker` trace to confirm `リスト更新` refreshes hit target `rental_support` (`s_card-3-0093`) cleanly with zero wasted inspect taps or redundant bottom drags.
