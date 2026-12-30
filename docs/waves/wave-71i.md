# Wave 71I — Dismiss Unexpected `ソート・フィルタ` Dialog with `キャンセル` & Fix Split `Lv` Funnel Refresh Target (Run #30)

## Goal
Fix Live Run #30 (`20261230-034710-初-legend-藤田ことね_ガラクタロード_`, `/tmp/run30_kotone_paused7.{jpg,json}`) where an unexpected `dialog 「ソート・フィルタ」` opened during `rental_picker` and `produce_play` attempted to confirm it with `決定`, triggering `GUARD BLOCKED [unexpected_popup]`. Ensure the controller dismisses unexpected `ソート・フィルタ` dialogs with `キャンセル` (`allow_cancel=True`), allows fresh `produce_play` (no `resume_campaign`) starting directly on `dialog 「ソート・フィルタ」` to dismiss it and return to `rental_picker`, and prevents `refresh_rental_picker` from opening `ソート・フィルタ` in the first place. Pure Python only (zero Rust changes, zero hardcoded pixel coordinates or idol/card names, `ProduceGuard` untouched).

## Commit SHA
`pending` (branch `t3/wave-71i-sort-filter-cancel`)

## Root Cause
1. **Why `ソート・フィルタ` opened (Step 3 `refresh_rental_picker`):** On `/tmp/run30_kotone_paused6_scene.json`, RapidOCR split the `[funnel] Lv` sort/filter toolbar pill into two flush, abutting `button` elements at `y=0.8208, h=0.0333`: `"Y"` (`[0.6296, 0.8208, 0.0796, 0.0333]`, the funnel icon, center `(0.6694, 0.8375)`) and `"LV"` (`[0.7093, 0.8208, 0.1204, 0.0333]`, gap `0.0001`). `_rental_refresh_point()` checked `left_pills` with `(e.box[0] + e.box[2]) <= lv.box[0] + 0.01`, mistaking the abutting funnel icon `"Y"` for the separate circular-arrows `[↻]` refresh pill (`x in [0.4963, 0.6056]`), and tapped `(0.6694, 0.8375)` — opening `dialog 「ソート・フィルタ」`.
2. **Why `dialog 「ソート・フィルタ」` hit `GUARD BLOCKED [unexpected_popup]`:** `inspect_produce_screen()` classified `/tmp/run30_kotone_paused7_scene.json` as `setup_modal` (`cues=('confirm_dialog',)`, `modal_title='confirm_dialog'`). `scout_scene()` did not recognize `ソート・フィルタ` from `v.dialog.text` / modal header, so it fell through to default confirm `modal_words` (`"決定"`) with `allow_cancel=False`, which `ProduceGuard.check_tap()` rightly blocked (`unexpected_popup`).
3. **Fresh `produce_play` entry while parked on `dialog 「ソート・フィルタ」`:** `produce_play()`'s `verify_entry` check rejected all `opening == "setup_modal"` screens as `"stopped safely: ambiguous entry, preserving the previous checkpoint"`, preventing a fresh run starting directly on `dialog 「ソート・フィルタ」` from dismissing it.

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Added `_SORT_FILTER_MODAL_TITLE` and `_is_sort_filter_modal(v, modal_title)` checking `modal_title`, `v.dialog.text`, and upper-modal header elements (`y < 0.45`) for `"ソート"` + `"フィルタ"`.
  - In `scout_scene()` (`info.kind == "setup_modal"`): when `is_sort_filter_modal`, override `modal_words` to `("キャンセル",)` (footer `min_btn_y = 0.75`, matching `×キャンセル`), set `recommendation = {"action": "dismiss_setup_modal", "modal": "ソート・フィルタ"}`, set `planned_tap["allow_cancel"] = True`, and exclude `is_sort_filter_modal` from the symmetric right-button fallback.
  - In `produce_play()` (`verify_entry` gate): allow fresh entry (`not campaign_id`) on `opening == "setup_modal"` strictly when `not guard.classify(first_view).dangerous and _is_sort_filter_modal(first_view)`, keeping all other `setup_modal`, `unknown`, `danger`, and `delete_pick` entries fail-closed.
  - In `_rental_refresh_point(v)`: merge any single abutting left-half element flush against `Lv` (`-0.01 <= gap <= 0.015`, e.g. OCR-split funnel icon `"Y"`) into `lv`'s horizontal span and require explicit `left_pills` to have a real inter-pill gap (`<= lv_x0 - 0.01`), so refresh taps land squarely on `[↻]` (`x ≈ 0.5450`, inside `[0.4963, 0.6056]`).
- **`server/tests/agent/test_rental_picker.py`**:
  - Added `test_wave71i_sort_filter_modal_cancels_and_fresh_entry_recovers` replaying `/tmp/run30_kotone_paused7_scene.json` through `scout_scene()`, `ProduceGuard`, and fresh `produce_play` (`verify_entry=True`, verifying step 1 taps `×キャンセル` with `allow_cancel=True` and step 2 enters `rental_picker`), plus negative fail-closed checks (`決定` on `ソート・フィルタ` still blocks `unexpected_popup`, jewel-spend dialog still blocks, unrelated `setup_modal` on fresh entry still stops as `ambiguous entry`).
  - Added `test_wave71i_run30_paused6_split_lv_funnel_refresh_point` replaying `/tmp/run30_kotone_paused6_scene.json` (split `Y` + `LV`) and verifying `_rental_refresh_point()` lands inside `[↻]` (`x in [0.4963, 0.6056]`) and passes `ProduceGuard`.

## Verification
- `pytest server/tests/agent/test_rental_picker.py server/tests/agent/test_produce_guard.py -q`: **`83 passed`**.
- `pytest server/tests/agent/test_produce.py -k "setup_modal or rental" -q`: **`21 passed`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.
- Rust modified: **No**.

## Next Steps
- Integrate Wave 71I and launch fresh `produce-play` directly on the parked `dialog 「ソート・フィルタ」` screen so it cancels back to `rental_picker` and continues Live Run #30.
