# Wave 77F — Bounded Anchor-Relative Scroll for Off-Screen `Pドリンク所持上限` Rows

## Goal

Fix the W14 `Pドリンク所持上限` (`screen=drink_pick`, `20270101-084951-初-legend-藤田ことね_ガラクタロード_`, `/tmp/live_paused24.{jpg,json}`) safe stop (`stopped safely: screen=drink_pick had no planned tap 4 times`, `{"action": "wait_drink", "reason": "unverified overflow selection"}`) when the campaign evaluator ranks swapping out a scroll-clipped held drink (slot 2 `初星スペシャル青汁`, `best_index=3`, `+494.19` Eval) for the incoming drink (`特製ハツボシエキス`).

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77f.md`.

## Root Cause

1. **Off-screen target row had no scroll-to-reveal path:** On `/tmp/live_paused24.{jpg,json}`, Wave 77E reconstructed all 4 rows cleanly and reconciled clipped Row 3 (`初星スペシャル青汁`, `text=""`, `clipped_trailing=True`) from `state.drinks`, but when `terminal.rewards` chose `best_index=3` (keep `特製ハツボシエキス`, `センブリソーダ`, `ミックススムージー`; drop clipped `初星スペシャル青汁`), `_overflow_plan` hit `if not change.text: return result` and stalled immediately with `wait_drink: unverified overflow selection`.
2. **Whole modal body scrolls together (`受け取ったドリンク` + `手持ちのドリンク`):** Inspection of `/tmp/live_paused24.jpg` shows the modal's right-side scrollbar spans the entire body between the top divider (`y ≈ 0.212`, below `保持しておくドリンクを選んでください。`) and the bottom margin above `残す` (`y ≈ 0.835`). Scrolling down to reveal held Row 3 pushes `受け取ったドリンク` (and partially or fully Row 0 `特製ハツボシエキス`) off the top fold (`recv_hdr is None`), which previously would have caused `_bind_overflow_rows` (`len(headers) == 2`) to wipe `dp.overflow_rows = []`.

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Extracted shared `_overflow_modal_anchors(v, dp)` (reused by both `_bind_overflow_rows` and `_overflow_list_swipe`, zero duplicate anchor logic) and added `_overflow_list_swipe(v, up=..., dp=...)` to derive a bounded vertical drag (`start_y`/`end_y` at `15%..85%` of `[held_hdr.bottom, min(footer.top, max_held_tile.bottom)]`, `drag_x = footer.cx` verified clear of bottle icons and checkboxes, zero hardcoded coordinates) strictly inside the verified `手持ちのドリンク` viewport; returns `None` on any dialog, missing anchor, or narrow band (`band_h < 0.12`).
  - Added `_is_clipped_leading_overflow_row` and extended `_bind_overflow_rows` (with shared `_collect_band_text` and orphan-row alignment checks) to reconstruct scrolled-down modals (`recv_hdr is None`, `held_hdr` visible, all `limit` held drink tiles visible below `held_hdr`, `<= 1` partial `recv_tile` above `held_hdr`) with Row 0 marked `clipped_leading` (`text=""`), generalized single-boundary-row pixel-verified pigeonhole deduction across indices `{0, limit}` with strict `dp.overflow_frame_verified` gating (`confirm_consistent` required whenever any boundary row is clipped), and updated `_anchored_tap` to verify visible rows `1..3` on `clipped_leading` while rejecting taps on off-screen Row 0 or Row 3.
  - Extended `_resolve_overflow_names(..., received_drink=...)` and added runtime `ProduceState` scroll tracking (`overflow_scroll_streak`, `overflow_scroll_total`, `overflow_context`, cleared on `confirm_overflow` or leaving `drink_pick`) plus `_plan_overflow_scroll` bounded to `OVERFLOW_DRINK_MAX_CONSECUTIVE_SCROLLS = 3` and `OVERFLOW_DRINK_MAX_TOTAL_SCROLLS = 6`.
  - Updated `_overflow_plan` to emit `scroll_overflow_drinks` (`down` when `clipped_trailing` Row 3 must toggle; `up` when `clipped_leading` Row 0 must toggle or on mid-scroll resume with unknown received drink), failing closed once the bounded cap is exhausted or when frame verification / inventory / danger checks fail.
  - Added independent swipe re-verification in `_scout_live_scene` for `scroll_overflow_drinks` (`not v.dialog`, `not dangerous`, `label == "手持ちのドリンク"`), `SETTLE_SETUP_TRANSITION_S` post-drag settle, `scroll:{tag}` progress tagging in `produce_play`'s repeat detector, and `state.drinks` write exclusion on `scroll_overflow_drinks`.
- **`server/gk/agent/account_guard.py`:**
  - Mapped `drink_pick` `"scroll_overflow_drinks": "select_offer"` in `_ACTIONS` so shadow-mode `AccountGuard` records the structured capability while keeping `account_danger` hard-blocked.
- **`server/tests/agent/test_produce.py`:**
  - Added `_wave77f_scrolled_down_overflow_fixture`, `test_wave77f_overflow_scroll_down_swap_up_and_confirm` (full 5-step `scroll down -> uncheck Row 3 -> scroll up -> select Row 0 -> confirm 残す`, partial `recv_tile` mid-scroll variant, `ProduceGuard` + `AccountGuard` checks), `test_wave77f_overflow_scroll_mid_scroll_resume_and_fail_closed` (mid-scroll resume cap, missing frame, inconsistent `あとN個選択`/`残す`, orphan 4th row, danger/dialog cues, mismatched `st.drinks`), and `test_wave77f_live_paused24_saved_frame_replay` (`tmp_path`-isolated in-session + `produce_play(resume_campaign=...)` 5-step swap + bounded scroll-cap stop). Updated Wave 73L / Wave 77E off-screen Row 3 assertions to verify bounded `<= 3` scroll followed by fail-closed `wait_drink` and `_anchored_tap == False`.
- **`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-77f.md`:** Documented the full-body scroll viewport and `clipped_leading` handling.

## Verification

- **Offline replay on `/tmp/live_paused24.{jpg,json}` (`20270101-084951-初-legend-藤田ことね_ガラクタロード_`, `best_index=3`, drop `初星スペシャル青汁` for `特製ハツボシエキス`):**
  - **In-session & `tmp_path`-isolated `produce_play(resume_campaign=...)` 5-step replay:**
    - Step 1 (`/tmp/live_paused24`): `scroll_overflow_drinks` down `(1/3)` `手持ちのドリンク` `[0.5019, 0.7491] → [0.5019, 0.5405]` (`ProduceGuard=allow`).
    - Step 2 (scrolled down, `受け取ったドリンク` clipped off top, `初星スペシャル青汁` visible): `select_overflow_drink` deselect `初星スペシャル青汁` `@ [0.8749, 0.7253]` (`overflow_row=3`, `_anchored_tap=True`, `ProduceGuard=allow`).
    - Step 3 (scrolled down, `あと1個選択`, `残す` dim): `scroll_overflow_drinks` up `(1/3)` `手持ちのドリンク` `[0.5019, 0.4162] → [0.5019, 0.6983]` (`ProduceGuard=allow`).
    - Step 4 (scrolled back up, `あと1個選択`, `残す` dim): `select_overflow_drink` select `特製ハツボシエキス` `@ [0.8749, 0.3626]` (`overflow_row=0`, `_anchored_tap=True`, `ProduceGuard=allow`).
    - Step 5 (top view, `あと0個選択`, `残す` primary): `confirm_overflow` `残す` `@ [0.5019, 0.90625]` (`_anchored_tap=True`, `ProduceGuard=allow`, `AccountGuard(enforce)=True`), saving updated checkpoint `drinks=['特製ハツボシエキス', 'センブリソーダ', 'ミックススムージー']`.
  - **Bounded scroll cap fail-closed:** When stuck on `/tmp/live_paused24`, emits exactly 3 drags (`1/3`, `2/3`, `3/3`), never taps off-screen Row 3, and stops cleanly (`stopped safely: screen=drink_pick had no planned tap 4 times`).
- **Unit tests & checks:**
  - `pytest -q server/tests/agent/test_produce.py -k "wave77f or wave77e or wave73l or overflow"` — 20 passed.
  - `pytest -q server/tests/agent/test_produce_guard.py server/tests/agent/test_account_guard.py` — 219 passed.
  - `pytest -q server/tests/agent/test_terminal.py -k overflow` — 1 passed.
  - `python3 tools/check_policy_tags.py` — 89 policy IDs match.
  - `git diff --check HEAD~1..HEAD` — clean.

## Next Steps

Parent orchestrator to integrate `t3/wave-77f-drink-overflow-scroll`, resume live W14 `Pドリンク所持上限` via `resume_campaign=20270101-084951-初-legend-藤田ことね_ガラクタロード_`, and run full tests + Critic review before pushing.
