# Wave 71L: Fix W9 `特別指導` Dropped Menu Price OCR on `元気な挨拶+` (Run #30)

## Goal

Root-cause and fix Live Run #30 Step 139 (`20261230-043041-初-legend-藤田ことね_ガラクタロード_`, W9 `特別指導`, `/tmp/run30_kotone_paused10.jpg`, `/tmp/run30_kotone_paused10_scene.json`) stopping with `stopped safely: screen=consult had no planned tap 4 times` (`{"best":{"kind":"wait_training_grid","reason":"training menu effect or price differs from master"},"options":[]}`) after Step 135 selected `元気な挨拶+` (`やる気分パラメータ追加`, cost `70P`, balance `360P`).

## Root Cause

On `/tmp/run30_kotone_paused10_scene.json`, options 2 and 3 of `元気な挨拶+` matched masterdata cleanly (`やる気分パラメー 夕追加 70` → `やる気分パラメータ追加` `70P`; `体力消費コスト值 P 20` → `体力消費コスト値-` `20P`), but on option 1 (`元気分パラメータ+`, cost `40P`), PP-OCR emitted:

- `button primary "元気分パラメータ"` (`box=[0.0593, 0.3865, 0.2741, 0.0708]`)
- `text "+"` (`box=[0.1852, 0.4167, 0.0204, 0.0094]`, geometrically inside button 1)

and **completely dropped `40`** from the white P-coin price pill at the bottom of button 1 (even though `(P) 40` is clearly rendered in `/tmp/run30_kotone_paused10.jpg`). Because `plan_menu()` required `e.text` to end with `cost_str` (or a placeholder icon-only button for `_reconstruct_split_option_button`), option 1 found 0 matching controls and failed closed with `training menu effect or price differs from master`.

## Commit SHA

`pending` (branch `t3/wave-71l-training-menu-match`)

## Key Changes

- `server/gk/agent/training.py`:
  - Added strictly fail-closed `menu_button_price_from_frame(frame, box)` (pure Python, zero hardcoded coordinates/names) that locates the white price pill in the lower portion of a detected menu button, fills its rounded contour interior, verifies the yellow P-coin on the left, requires every interior ink component to the right of the coin to pass scale-relative digit geometry/baseline checks and `lesson_hud._match_digit()` against `cards.DIGITS`, and returns `None` on any missing, clipped, merged, or ambiguous glyph (reads `[40, 70, 20]` cleanly on `/tmp/run30_kotone_paused10.jpg` and returns `None` on dimmed/maxed pills).
  - Added `_match_menu_button_dropped_price()` wired into `plan_menu()`: only fires when a non-overlapping menu button has **zero digits** in `btn.text` (never overriding a conflicting OCR price), joins any geometrically contained non-digit text fragments (such as split `+`/`-`) before `_option_label_matches()`, and strictly verifies the exact `step["cost"]` via contained price text or `menu_button_price_from_frame()`.
- `server/tests/agent/test_training_menu.py`:
  - Added `test_wave71l_menu_button_price_from_frame_and_dropped_price_match` (synthetic pill tests for `20/40/70/120` + fail-closed negatives for missing P-coin, edge-clipped/corrupted blobs, wrong frame price, conflicting OCR price, conflicting contained price, wrong sign `-`, wrong label, and overlapping buttons).
  - Added `test_wave71l_run30_paused10_dropped_price_replay_and_fail_closed` (isolated Run #30 paused10 saved-frame replay + 4 live-frame fail-closed mutations).

## Verification

- **Unstubbed saved-frame replay (`/tmp/run30_kotone_paused10_scene.json` + `/tmp/run30_kotone_paused10.jpg`):**
  - `_restore_training_menu(..., expected_id="20261230-043041-初-legend-藤田ことね_ガラクタロード_")` + `scout_scene(..., deals=32, training_frame=frame)`
  - Result: `tap_customize` on `元気な挨拶+` (`option="やる気分パラメータ追加"`, `cost=70`, `delta_vs_base=444.31`), `planned_tap={"label": "カスタマイズ", "point": [0.5009, 0.84785], ...}`, `ProduceGuard.check_tap == "allow"`.
- **Tests & Checks:**
  - `pytest server/tests/agent/test_training_menu.py -q`: `50 passed` (and `test_training.py`: `60 passed`)
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean

## Next Steps

- Resume Live Run #30 W9 `特別指導` via `produce-play` with `resume_campaign="20261230-043041-初-legend-藤田ことね_ガラクタロード_"` (pure Python change; no `libgk_py.so` rebuild required).
