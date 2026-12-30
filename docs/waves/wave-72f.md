# Wave 72F: Fix OCR-merged `SELECT` marker detection on lifted card confirmation

## Goal
Fix live pause `Failed: cannot confirm the selected card marker and detail panel` (`/tmp/speedrun_paused3.{jpg,json}`) when PP-OCR merges the orange `SELECT` marker with an adjacent card's title (e.g. `"ワクワクが止まらないSELECT"` or `"SELECT励まし"`), while staying strictly fail-closed on mismatched detail-panel titles, misaligned slots, non-`SELECT` text, and ambiguous markers.

## Commit SHA
`pending` (recorded locally on branch `t3/wave-72f-merged-select-marker`)

## Root Cause
1. In `server/gk/agent/road.py`, `selected_label(frame, view, x, meant)` matched the `SELECT` OCR element only via `re.fullmatch(r"SELE[A-Z0-9]{1,2}", norm(e.text).upper())` and then used the full bounding box center `labels[0].centre`.
2. On `/tmp/speedrun_paused3_scene.json` (`成長痛` lifted with detail panel open at `x≈270`), PP-OCR merged the adjacent left card's title with `SELECT` into a single box: `"ワクワクが止まらないSELECT"` (`box=[0.1926, 0.8573, 0.3648, 0.0292]`, `104..301px`, box center `202.5px`).
3. As a result, `selected_label()` rejected the merged box completely (and even a naive substring match would have placed the center at `202.5px`, over the adjacent card `ワクワクが止まらない` rather than at the `SELECT` end `~269px`), causing `_confirm_lift()` to raise `Failed("cannot confirm the selected card marker and detail panel")`.

## Key Changes
- **`server/gk/agent/road.py`** (pure Python, zero Rust changes, zero hardcoded coordinates or card/idol names):
  - Added `_select_marker_centre(el, w, h, panel_width)` with `_SELECT_STANDALONE_RE`, `_SELECT_SUFFIX_RE`, `_SELECT_PREFIX_RE`, and `_SELECT_MARKER_WIDTH_RATIO = 0.16`:
    - Preserves exact full-box centering for standalone `SELECT` / `SELEC1` / `SELECI` / `SELEC!` elements.
    - For adjacent-card-merged OCR boxes ending or starting with `SELEC[T1I!]` (strictly rejecting ASCII-letter word boundaries like `SELECTION`/`UNSELECT`, double-`SELECT`, and `tile` elements), computes the `SELECT` half center at the matched end of the merged box using `min(box_width_px, 0.16 * panel_width) / 2`.
  - Wired `_select_marker_centre()` into `selected_label()`, preserving all fail-closed checks: unique detail-panel title matching `_card_titles_match(e.text, meant)`, unique `SELECT` marker, horizontal slot alignment (`abs(cx_px - x) < 0.15 * panel_width`), and hand-band vertical bounds (`0.09 * width < bag[1] - cy_px < 0.22 * width` and `cy_px > top + height`).
- **`server/tests/agent/test_road.py`**:
  - Added `test_wave72f_merged_select_marker_replay_and_fail_closed` covering embedded + direct on-disk `/tmp/speedrun_paused3.{jpg,json}` replay (`(269, 733)`), prefix-merged `"SELECT励まし"` (`(268, 733)`), end-to-end `_confirm_lift()` fallback when HSV `selected_card()` misses, and fail-closed negatives (wrong detail panel title, upgrade mismatch, misaligned adjacent card slots, non-`SELECT` / `SELECTION` / `UNSELECT` / double-`SELECT` text, and ambiguous multiple markers).

## Verification / CRN Results
- Direct `/tmp/speedrun_paused3.{jpg,json}` replay (unstubbed `tooltip` and `inventory_button`): `selected_label(live_frame, live_view, 270.0, "成長痛") == (269, 733)`; `ワクワクが止まらない` and misaligned `x=170.0` rejected (`None`).
- `pytest server/tests/agent/test_road.py -k "wave72f or wave72e or lift_preview or selected_label or confirm_lift" -q`: `4 passed, 2 skipped`.
- `pytest server/tests/agent/test_battle_targets.py server/tests/agent/test_lift_similarity.py server/tests/agent/test_card_read_recovery.py server/tests/agent/test_trained_hand.py -q`: `39 passed, 4 skipped`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-72f-merged-select-marker` into main and resume the live run through the guarded controller.
