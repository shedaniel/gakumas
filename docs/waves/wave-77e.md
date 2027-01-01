# Wave 77E — Fix 5-Row `Pドリンク所持上限` Overflow with Scroll-Clipped Sliver Row

## Goal

Fix the W14 `Pドリンク所持上限` (`screen=drink_pick`, step 85 of `20270101-081737-初-legend-藤田ことね_ガラクタロード_`, `/tmp/live_paused23.{jpg,json}`) safe stop (`stopped safely: screen=drink_pick had no planned tap 4 times`, `{"action": "wait_drink", "reason": "incomplete overflow identities"}`) where 2 of 3 held drinks (`センブリソーダ`, `ミックススムージー`) are visible on-screen and the 3rd held drink (`初星スペシャル青汁`, tracked in `state.drinks`) is scroll-clipped below the bottom fold of the modal.

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77e.md`.

## Root Cause

1. **Spurious `0.54` placeholder + clipped `"D"` sliver produced 5 overflow rows:** On `/tmp/live_paused23.{jpg,json}`, the tall 5-line received drink (`特製ハツボシエキス`, `y=0.293..0.431`) pushed `手持ちのドリンク` down to `y=0.468`, and the tall 6-line held Row 1 (`センブリソーダ`, `y=0.527..0.693`, midpoint `cy=0.610`) fell `0.070 >= 0.055` below Rust `parse_overflow_drink_rows`'s `0.54` fallback Y. Rust inserted a spurious empty placeholder row at `(0.54, "held", "")`, while the scroll-clipped top 12 px sliver of held Row 3 (`初星スペシャル青汁`) was detected as `button("D", box=[0.0741, 0.8208, 0.85, 0.0125], state="secondary")`, yielding 5 rows (`[recv, empty@0.54, センブリソーダ, ミックススムージー, "D"@0.827]`).
2. **Tile reconstruction only handled 4 visible tiles (`len(modal_tiles) == limit + 1`):** `_bind_overflow_rows` in `server/gk/agent/produce.py` only rebuilt rows from detected drink tiles when all 4 modal tiles were visible. With 3 visible tiles (`特製ハツボシエキス`, `センブリソーダ`, `ミックススムージー`) and 5 raw rows, `len(overflow_rows) != limit + 1` cleared `dp.overflow_rows = []`, causing `_overflow_plan` to return `wait_drink: incomplete overflow identities`.
3. **Multi-step swap (`あと1個選択` + `dim` `残す`) needed clipped-checkbox pigeonhole deduction:** Rust `terminal.rewards` ranks swapping out visible Row 1 (`センブリソーダ`) for incoming `特製ハツボシエキス` while keeping clipped Row 3 (`初星スペシャル青汁`, `delta = +1054.25`, `81.25%` WR). After unchecking Row 1 on Step 1, Step 2 shows `あと1個選択`, `残す` dimmed, and only Row 2 (`ミックススムージー`) visibly checked — previously `_bind_overflow_rows` only deduced `checked[-1] = True` for `remaining_select == 0`, which would have stalled Step 2 with `unverified overflow selection`.

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Added anchor-derived helpers `_is_clipped_overflow_sliver_button` (thin full-width button strictly below the last visible held tile with height `<= 0.55 * last_tile_h` and no Japanese effect text), `_inside_modal_tile_button` (excludes bottle-icon OCR noise like `"ğ"` inside detected drink tiles), and `_overflow_held_row_bands` (groups non-sliver held elements into vertical row bands).
  - Extended `_bind_overflow_rows` tile reconstruction to handle `len(recv_tiles) == 1 and len(held_tiles) == limit - 1` when `len(overflow_rows) != limit + 1`, a clipped trailing sliver button is present, or a single mid-list empty placeholder shifted the rows — strictly requiring 1-to-1 vertical overlap between non-sliver held row bands and `held_tiles` so untiled full visible rows and multi-blank scenes remain fail-closed. Rebuilds the 4 rows with Row 3 textless (`clipped_trailing=True`) and strips sliver buttons from `row_buttons` so `_resolve_overflow_names(..., held_drinks=st.drinks)` uniquely reconciles Row 3 (`初星スペシャル青汁`) while `_overflow_plan` and `_anchored_tap` continue to fail closed if off-screen Row 3 itself would need to be tapped.
  - Generalized the frame-verified clipped-bottom-checkbox pigeonhole deduction in `_bind_overflow_rows` to any consistent `(remaining_select, confirm_el primary/dim)` state (`sum(checked[:-1]) == (limit - rem_select) - 1`), enabling the full 3-step swap (`deselect センブリソーダ -> select 特製ハツボシエキス -> confirm 残す`) while keeping inconsistent `あとN個選択`/`残す` states and missing frames strictly fail-closed.
- **`server/tests/agent/test_produce.py`:**
  - Added `_wave77e_sliver_overflow_fixture`, `test_wave77e_overflow_5row_clipped_sliver_full_swap_and_confirm` (3-step swap + sliver-less mid-gap variant + `ProduceGuard`/`AccountGuard` checks), `test_wave77e_overflow_clipped_sliver_fail_closed_negatives` (unmatched `st.drinks`, `len(st.drinks) != 3`, missing 2 held tiles, off-screen Row 3 drop, untiled full Row 3, inconsistent `あとN個選択`/`残す`, `frame=None`), and `test_wave77e_live_paused23_saved_frame_replay` (`tmp_path`-isolated replay).
- **`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-77e.md`:** Documented the 5-row clipped-sliver finding and fix.

## Verification

- **Offline replay on `/tmp/live_paused23.{jpg,json}` (`20270101-081737-初-legend-藤田ことね_ガラクタロード_`):**
  - **Optimal Rust `terminal.rewards` (`deals=8`):** Keep `['特製ハツボシエキス', 'ミックススムージー', '初星スペシャル青汁']` (drop visible `センブリソーダ`, `mean=12893.75`, `delta=+1054.25`, `win_rate=81.25%`).
  - **In-session + `tmp_path`-isolated `produce_play` `resume_campaign` 3-step replay:**
    - Step 1 (`/tmp/live_paused23`): `select_overflow_drink` deselect `センブリソーダ` `@ [0.8749, 0.6114]` (`_anchored_tap=True`, `ProduceGuard=allow`, `AccountGuard(shadow)` allows with `danger.dangerous=False`; note `select_overflow_drink` remains a pre-existing Wave 76M shadow `target` denial in enforce mode).
    - Step 2 (after unchecking Row 1, `あと1個選択` + `dim` `残す`): `select_overflow_drink` select `特製ハツボシエキス` `@ [0.8749, 0.3625]` (`_anchored_tap=True`, `ProduceGuard=allow`).
    - Step 3 (after selecting Row 0, `あと0個選択` + `primary` `残す`): `confirm_overflow` `残す` `@ [0.5019, 0.9062]` (`_anchored_tap=True`, `ProduceGuard=allow`, `AccountGuard(enforce)=allowed`), saving updated checkpoint `drinks=['特製ハツボシエキス', 'ミックススムージー', '初星スペシャル青汁']`.
- **Unit tests & checks:**
  - `pytest -q server/tests/agent/test_produce.py -k "wave77e or wave73l or overflow"` — 17 passed.
  - `pytest -q server/tests/agent/test_terminal.py -k overflow` — 1 passed.
  - `pytest -q server/tests/agent/test_account_guard.py server/tests/agent/test_produce_guard.py` — 219 passed.
  - `python3 tools/check_policy_tags.py` — 89 policy IDs match.
  - `git diff --check HEAD~1..HEAD` — clean.

## Next Steps

Parent orchestrator to integrate `t3/wave-77e-drink-overflow-clipped-row`, resume live W14 `Pドリンク所持上限` via `resume_campaign=20270101-081737-初-legend-藤田ことね_ガラクタロード_`, and run Critic review before pushing.
