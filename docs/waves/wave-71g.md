# Wave 71G — Fix `rental_picker` Confirm-on-Re-Tap Guard on No-Op Inspect & `編成中` Rows (Run #30)

## Goal
Diagnose and fix Live Run #30 Step 79 (`20261230-030836-初-legend-藤田ことね_ガラクタロード_`, `/tmp/run30_kotone_paused4.{jpg,json}`) where `rental_picker` repeatedly tapped `mengyu` (`inspect friend rental card`) and returned to `step2_support` with required `rental_support` `s_card-3-0105` (`私を楽しませろ`) unverified (`stop_rental_unverified` after 2 reopens). Pure Python only (zero Rust changes, zero hardcoded coordinates or card/friend names).

## Commit SHA
`pending` (branch `t3/wave-71g-rental-picker-verify`)

## Root Cause
1. **What was in slot 6 on `/tmp/run30_kotone_paused4.jpg`:** `s_card-1-0010` (`わたしのペースで`, R, Vocal, Lv 1, 4 limit-breaks, 秦谷美鈴 art) offered by friend `mengyu` (`PLv 50`) — NOT `s_card-3-0105` (`私を楽しませろ`, SSR, Dance, Lv 60, reward `お手並み拝見`). `お手並み拝見` (card 438, `icons/card/0438.png`) IS present in the zukan template bank; `s_card-3-0105` simply had not appeared in the first 3 refreshes before the confirm-on-re-tap loop aborted the search.
2. **No-op `inspecting` tap clobbered `setup_rental_selected_row` (`produce.py`):** Step 28 probed `mengyu` and selected `わたしのペースで`, setting `setup_rental_selected_row` to `mengyu`. After refresh 3 cleared `setup_rental_inspected_rows`, Step 51 probed `たける` (`was_inspecting=True`), but the tap did not change the selection (header remained `わたしのペースで`, orange selection corners remained on `mengyu` in `scene-193.jpg`). Because `_plan_rental_picker()` updated `st.setup_rental_selected_row` on `if header_changed or was_inspecting:`, Step 52 blindly overwrote `mengyu` with `たける`. On Step 53 (`scene-194.jpg`), `_is_selected_rental_row(mengyu)` returned `False`, so Step 53 re-tapped already-selected `mengyu` — triggering Gakumas's confirm-on-re-tap, equipping `わたしのペースで` in slot 6, and exiting `rental_picker` to `step2_support`.
3. **`編成中` (currently equipped) row was not excluded from `inspecting=True` probes (`produce.py`):** When `step2_support` reopened `rental_picker` (Steps 55 & 68), `_reset_rental_search_state()` cleared `setup_rental_selected_row` and `rental_picker` opened with `mengyu` already equipped (`編成中` badge on the card thumbnail, `編成中 1x338` / `編成中 13388 ®` on Steps 67 & 78) and pre-selected in the header (`わたしのペースで`). Because `_extract_rental_rows()` / `_plan_rental_picker()` did not detect `編成中`, Steps 67 and 78 both probed `mengyu` again, triggering confirm-on-re-tap twice more and burning both reopens (`stop_rental_unverified` at Step 79).

## Key Changes
- **`server/gk/agent/produce.py`**:
  - Added `setup_rental_selected_rows: list[tuple[str, str, str, str]]` on `ProduceState` and DRY helpers `_record_rental_selected_row()`, `_prune_rental_selected_rows()`, and updated `_is_selected_rental_row()`:
    - When `header_changed` is `True`, replaces tracked selected rows with the tapped row.
    - When `header_changed` is `False` and `was_inspecting` is `True`, appends the tapped row WITHOUT evicting existing selected row(s) for the unchanged `header_sig` (protecting both the previously selected row on a missed tap and the tapped row if both friends offer the same card).
    - Prunes stale entries whenever `header_sig` changes to a different card.
  - Added `is_equipped: bool = False` on `_RentalRow`, populated in `_extract_rental_rows()` when any element on the row carries `編成中`.
  - Excluded `r.is_equipped` rows from `inspecting=True` probes in `_search_target_pass()` (when `header_matches_target` is `False`), and seeded `setup_rental_selected_rows` with any `is_equipped` row seen while `header_matches_target` is `False` so it remains guarded even if `編成中` OCR drops on a subsequent frame. (If the equipped card IS the target, `header_matches_target` is `True` on open and Step 1 still immediately confirms `決定`.)
  - Preserved `st.setup_rental_pending_tap` across the `step2_support` `_reset_rental_search_state()` reset when `not st.setup_rental_verified` as defense-in-depth on reopen, and removed the redundant second `_reset_rental_search_state()` inside the reopen branch.
- **`server/tests/agent/test_rental_picker.py`**:
  - Added `test_wave71g_noop_inspect_preserves_selected_row_and_skips_equipped_row` covering no-op inspect preservation, stale header pruning, `編成中` skip (negative fail-closed + positive target-match `決定`), and `step2_support` reopen defense-in-depth.
  - Added `test_wave71g_run30_saved_rental_picker_replay` replaying Run #30's saved `events.jsonl` scenes (Steps 28–29, 51–53, 67, 78) with zero re-taps on `mengyu`, `setup_rental_verified=False`, and zero `ProduceGuard` violations.

## Verification
- `GK_DATA=/home/shedaniel/.t3/projects/gakumas/data GK_PY_SO=/home/shedaniel/.t3/projects/gakumas/target/release/libgk_py.so PYTHONPATH="$PWD/server:/home/shedaniel/.t3/projects/gakumas/server/.venv/lib/python3.13/site-packages" uv run --no-project --python 3.13 --with pytest pytest server/tests/agent/test_rental_picker.py server/tests/agent/test_produce.py -k rental -q`: **`38 passed, 355 deselected`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.
- Rust modified: **No**.

## Next Steps
- Review and integrate Wave 71G into `main`, then resume Live Run #30 so `rental_picker` can complete refreshes 1–8 without confirm-on-re-tap exits on `mengyu`.
