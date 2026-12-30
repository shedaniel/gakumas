# Wave 73L — Fix Scroll-Clipped P-Drink Overflow Confirmation

## Goal

Fix the live pause on Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`, W12 post-`Da.レッスン` reward) where `produce-play` stopped safely on `Pドリンク所持上限` (`screen=drink_pick had no planned tap 4 times`, `wait_drink: incomplete overflow identities`, `/tmp/speedrun_paused37.{jpg,json}`, `20261230-212607-初-legend-秦谷美鈴_ENDLESS_DANCE_.jsonl` steps 472–475).

## Commit SHA

- Branch: `t3/wave-73l-drink-overflow-confirm` (local commit `pending`, not pushed)

## Root Cause

On `Pドリンク所持上限`, a tall 5-line held drink row (`センブリソーダ`) pushed the final held row (Row 3, `特製ハツボシエキス`, duplicate of Row 1) below the modal scroll viewport:

1. Rust `parse_drink_offers` returned 4 rows with Row 3 as a textless placeholder (`text=""`, synthetic `point=[0.875, 0.785]`, no in-modal drink tile; the 4th `drink` tile in the scene was the background HUD bar below the modal footer).
2. `_bind_overflow_rows()` in `server/gk/agent/produce.py` rejected the entire row list via `not all(row.text for row in overflow_rows)` and cleared `dp.overflow_rows = []`, preventing `_resolve_overflow_names(..., held_drinks=st.drinks)` and `_overflow_plan()` from reconciling Row 3 against tracked `st.drinks`.

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Added shared helper `_is_clipped_trailing_overflow_row(rows, limit)` matching only the exact case where `len(rows) == limit + 1`, all preceding rows have non-empty OCR text, and only the final `held` row is textless.
  - Updated `_bind_overflow_rows()` to preserve `overflow_rows` when `_is_clipped_trailing_overflow_row` holds, skipping 1-to-1 tile matching and pixel checkbox sampling at Row 3's synthetic placeholder Y and marking `fully_clipped[-1] = True` so the existing two-signal `あと0個選択` + primary `残す` deduction sets `checked[-1] = True` strictly when `sum(checked[:-1]) == limit - 1`.
  - Updated `_overflow_plan()` to prefer keeping clipped rows when satisfying `remaining` (so duplicate drink names toggle a visible, anchored row rather than the clipped row) and strictly fail closed (`wait_drink`, `planned_tap=None`) if a textless/clipped row itself would need to be tapped.
  - Updated `_anchored_tap()` and the non-terminal `unselected_rows` fallback to forbid tapping any textless row while allowing anchored taps on visible rows when a trailing held row is scroll-clipped.
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave73l_scroll_clipped_trailing_overflow_row_confirms_and_toggles` (confirm + visible duplicate toggle), `test_wave73l_scroll_clipped_overflow_fail_closed_negatives` (clipped-row tap rejection, mismatched `st.drinks`, dim `残す`, `あと1個選択`, `frame=None`, multiple textless rows), and `test_wave73l_paused37_saved_frame_replay` (`tmp_path`-isolated saved-frame replay with `campaign_state.restore()` and `ProduceGuard().check_tap == "allow"`).

## Verification

- `pytest server/tests/agent/test_produce.py -k "wave73l or pdrink_overflow"` — passed (including `tmp_path`-isolated saved-frame replay on `/tmp/speedrun_paused37.{jpg,json}` returning `confirm_overflow` -> `残す @ [0.50185, 0.90625]`, `ProduceGuard().check_tap == "allow"`).
- `pytest server/tests/agent/test_terminal.py -k overflow` — passed.
- `python3 tools/check_policy_tags.py` — passed.
- `git diff --check` — clean.

## Next Steps

- Parent orchestrator to integrate/cherry-pick `t3/wave-73l-drink-overflow-confirm`, resume live Speedrun Idol #6 (`秦谷美鈴【ENDLESS DANCE】`), and run Critic review before pushing.
