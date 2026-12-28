# Wave 63B: Fix `reconcile_drink` Post-`使う` Settle Window on Last-Drink Consumption (Run #23 W12)

1. **Goal**
   Eliminate Live Run #23 (`20261228-184321-初-legend-葛城リーリヤ_Agitato_`) W12 Visual Lesson T1 abort (`初星黒酢: unresolved inventory after 使う`) when consuming the sole held P-drink (`["初星黒酢"]` → `[]`) and tutoring a card into hand, while keeping non-HUD, occluded-bar, and unconsumed-drink states strictly fail-closed and verifying `resume_lesson` continuity.

2. **Commit SHA**
   - `pending` (branch `t3/wave-63b-last-drink-empty-bar`, local commit)

3. **Key Changes**
   - **Root Cause (`server/gk/agent/road.py`):**
     - On `/tmp/run23_agitato_complete.jpg`, `read_battle_drinks(..., held_row=True)` already returns `[]`, `complete_drink_bar(frame, [])` returns `True` (all 3 empty-cup slots verified at `x=46, 110, 174`, `edge_masked=0.874–0.898`), and `read_hud()` returns `skip=True, turns_left=8, hp=43` with the expected 4-card hand (`静かな意志+`, `ひと呼吸+`, `ステップの基本`, `ステップの基本`).
     - In `gk-actions` logs (`04:16:47.078` `tap 「移動」` → `04:16:50.265` abort, `ocr 0.89/4`), `_confirm_selection()` returned as soon as `pile_picker_modal(v) is None` while the post-`移動` bottle-consume / card-to-hand / debuff animation was still playing, and `reconcile_drink()` only polled `for _ in range(3)` with `nap(0.25)` (~1.4s total) without logging diagnostic state — timing out before the animation settled onto the verified empty 3-slot drink bar.
   - **Fix (`server/gk/agent/road.py`):**
     - Replaced `reconcile_drink()`'s 3-attempt loop with a bounded deadline + attempt-capped poll (`_DRINK_RECONCILE_TIMEOUT = 8.0s`, `_DRINK_RECONCILE_POLL = 0.25s`, `_DRINK_RECONCILE_MAX_ATTEMPTS = 16`, configurable via `timeout` and `max_attempts`), keeping all fail-closed checks intact (`skip`, `not select`, `turns_left == hud["turns_left"]`, `complete_drink_bar(frame, icons)`, `observed_drinks == expected`, and `picked_to_hand` exact hand match).
     - Added diagnostic `WARNING` logging on unresolved inventory failure (`attempt`, `skip`, `select`, `turns_left`, `bar_complete`, `observed_drinks`, `expected_drinks`, `hand_partial`, `observed_hand`, `expected_hand`).
   - **Resume Verification (`resume_lesson="20261228-184321-初-legend-葛城リーリヤ_Agitato_"`):**
     - Verified read-only against `/tmp/run23_agitato_complete_scene.json` and `/tmp/run23_agitato_complete.jpg`: `classify_produce_screen == "lesson_or_exam"`, `_resume_stopped_lesson()` returns `True` (`week=12`, `stat="vi"`, `lesson_limit_up=90`), `battle_drink_read()` verifies `([], True)`, and `resume_from_trace()` restores `.state.json` (`1 triggers, 1 delayed effects`) while reconciling `m.s.drinks == []`, `hp == 43`, `tbuff["double_cost"] == 1`, and the 4-card hand.
   - **Tests (`server/tests/agent/test_road_drink_targets.py`):**
     - Added `test_reconcile_drink_last_held_drink_waits_for_animation_settle_to_empty_bar` (delayed settle past >3 animating frames to verified `[]` bar + 4-card hand).
     - Added parametrized `test_reconcile_drink_last_held_drink_fails_closed_when_unverified` (`non_hud_no_skip`, `occluded_bar`, `drink_still_present`).
     - Added `test_resume_lesson_w12_after_last_drink_consumed_isolated_replay` (`tmp_path` replay of W12 Lesson T1 `.state.json` + empty live drink bar).

4. **Verification / CRN Results**
   - Targeted pytest (`test_road_drink_targets.py`, `test_battle_targets.py`, `test_road_resume.py`): **`113 passed`** in `28.56s`.
   - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
   - `git diff --check`: clean.
   - Pure Python — zero Rust changes, zero hardcoded drink names/coordinates.

5. **Next Steps**
   - Integrate into `main`, restart `gk-actions`, and resume Run #23 via `resume_lesson="20261228-184321-初-legend-葛城リーリヤ_Agitato_"`.
