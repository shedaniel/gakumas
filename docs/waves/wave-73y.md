# Wave 73Y — Fix `Run.home()` Rental Follow Confirm (`フォロー確認`) Dismissal

## Goal
Resolve the Speedrun Idol #8 (`姫崎莉波【L.U.V】`, W18 Final Exam S+ / 14,992) post-produce pause when returning to Idle Home after `完了する`, where the game displayed the post-produce rental-follow confirmation dialog (`フォロー確認`) with an embedded `LOADING` preview spinner.

## Commit SHA
`pending` (branch `t3/wave-73y-follow-confirm-home`)

## Key Changes
1. **Interactive dialog priority over embedded `LOADING` (`server/gk/agent/actions.py`):**
   - Updated `_is_waiting_screen(v)` to check for interactive action buttons (`閉じる`, `OK`, `キャンセル`, `いいえ`, `タイトルへ`, tolerating leading `×`/`✕`/`X` OCR prefixes) before returning `True` on `LOADING` / `CONNECTING`.
   - True loading screens (including comic-panel frames read as `dialog` with no action buttons) remain classified as waiting screens, while dialogs with embedded profile/thumbnail `LOADING` spinners (such as `フォロー確認`) proceed immediately to dialog handling.
2. **Shared, strictly fail-closed `_follow_confirm_cancel_button(v)` (`server/gk/agent/actions.py`, `server/gk/agent/memory_finish.py`):**
   - Added `_follow_confirm_cancel_button(v)` to return ONLY a unique, non-dim `キャンセル` button on corroborated `フォロー確認` (`フォロー確認` or `フォローしますか` + `フォローする`) dialogs — never `フォローする`.
   - Strictly rejects any scene flagged by `produce_guard.classify_danger(v)`, any real-currency price, or any jewel/shop/AP/discard/abandon/reset cue.
   - Wired `_follow_confirm_cancel_button(v)` into `Run.home()` and `memory_finish.py` (`_run_auto` and `_run_choose`) so neither aborts on `フォロー確認`.
3. **Fail-closed danger guard in `Run.close_dialog()` and `Run.home()` (`server/gk/agent/actions.py`):**
   - Added `produce_guard.classify_danger(v).dangerous` fail-closed guards in `Run.close_dialog()` (preserving verified `_reward_received_close_button(v)` reward modals) and in `Run.home()`'s dialog-less `確認` fallback so dangerous jewel/shop/AP/discard/abandon confirmation dialogs raise `Failed` with zero taps.
4. **Tests (`server/tests/agent/test_actions_home.py`, `server/tests/agent/test_memory_finish.py`):**
   - Added `tmp_path`-isolated saved-frame replay of `speedrun_paused50_scene.json` (plus dialog-less `×キャンセル` variant), true-loading-comic preservation test, parametrized danger/jewel/shop/AP/discard/abandon fail-closed negative tests, missing/dim `キャンセル` fail-closed tests, and `memory_finish` `mode=choose` replay test.

## Verification / CRN Results
- **Saved-frame replay (`/tmp/speedrun_paused50_scene.json`):** `_is_waiting_screen(v) == False`, `_follow_confirm_cancel_button(v)` selects `キャンセル` (`box=(0.1259, 0.875, 0.3556, 0.0625)`), `ProduceGuard().check_tap == "allow"`, `Run.home()` taps `キャンセル` and reaches Home.
- **Unit & regression suite:** `pytest server/tests/agent/test_actions_home.py server/tests/agent/test_memory_finish.py server/tests/agent/test_stuck_screens.py -q` passed.
- **Policy & hygiene:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## Next Steps
- Integrate `t3/wave-73y-follow-confirm-home`, resume Idol #8 → Idle Home, and continue the speedrun.
