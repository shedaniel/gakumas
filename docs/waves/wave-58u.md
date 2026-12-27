# Wave 58U — Allow `Run.home()` to Dismiss `シナリオイベントコミュ` Event Pt Summary with `ジュエル` Milestone Row

## 1. Goal

Fix the Live Run #18 post-Final Exam pause where `Run.home()` tapped `次へ` on `シナリオイベントコミュ`, closed the `受取完了` reward modal (500 Jewels for crossing 115,000 event Pt), returned to `シナリオイベントコミュ`, and then failed with `Failed: dialog 「シナリオイベントコミュ」 has no 閉じる, OK or キャンセル`.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/wave-58u-event-pt-jewel-milestone`).

## 3. Root Cause

After closing the `受取完了` modal, the returning `シナリオイベントコミュ` screen scrolled to display the newly completed `115,000` milestone row (`button(secondary, "ジュエル")` at `[0.2593, 0.7312, 0.7037, 0.0917]` below the `イベント報酬進歩` header). Both `produce_guard.classify_danger(v)` (`category="jewel_spend", pattern="ジュエル"`) and `_EVENT_PT_SUMMARY_FORBIDDEN_CUES` (which inherits bare `"ジュエル"` from `_RANKING_PT_FORBIDDEN_CUES`) rejected the screen, causing `_is_scenario_event_pt_summary(v)` to return `False` and `Run.home()` to fall through to `close_dialog(v)` on `dialog 「シナリオイベントコミュ」` (which only has `次へ`).

## 4. Key Changes

- **`server/gk/agent/actions.py`:**
  - Added strictly fail-closed helpers `_event_pt_reward_header()`, `_is_reward_jewel_item()`, `_is_event_pt_reward_jewel_el()`, and `_safe_ignoring_reward_jewels()` (zero hardcoded coordinates): only a non-primary `button`/`text` element matching `^ジュエル(?:[×xX]?\d+)?$` strictly below the unique `イベント報酬進` header (and only when `イベントPt` + Pt detail headers are also corroborated) is excluded from the bare `jewel_spend`/`ジュエル` check, and only if `produce_guard.classify_danger()` reports zero remaining dangers on the rest of the screen and zero other `_EVENT_PT_SUMMARY_FORBIDDEN_CUES` / blocked buttons / real-currency prices / unrelated dialogs exist.
  - Applied the same fail-closed plain-reward-jewel helper in `_reward_received_close_button()` so `受取完了` popups awarding `ジュエル ×500` also close cleanly while still rejecting spend/confirm/purchase/paid cues.
  - Added bounded retry/wait caps (`_EVENT_PT_SUMMARY_MAX_TAPS = 4`) to the `_is_scenario_event_pt_summary` branch in `Run.home()` so a stuck `シナリオイベントコミュ` screen fails closed instead of looping up to 24 taps or 90 waits.
- **`server/tests/agent/test_memory_finish.py`:**
  - Added Run #18 regression tests (`test_home_dismisses_run18_event_pt_summary_with_jewel_milestone_after_reward_modal` and `test_event_pt_jewel_milestone_guards_and_retry_cap_fail_closed`) covering the exact saved `/tmp/run18_hakusen_w18_scene.json` replay, the full `シナリオイベントコミュ` → `受取完了` (`ジュエル ×500`) → `シナリオイベントコミュ` (`115,000` `ジュエル`) → Home sequence, fail-closed negative cases (above-header `ジュエル`, primary `ジュエル`, spend/paid cues, weak header), and the bounded tap/wait caps.

## 5. Verification Results

- **Read-only replay (`/tmp/run18_hakusen_w18_scene.json`):**
  - `actions._is_scenario_event_pt_summary(v) == True`
  - `actions._scenario_event_pt_next_button(v) == El(kind='button', box=(0.3259, 0.8562, 0.35, 0.0583), text='次へ', state='primary', score=0.994)`
- **Targeted pytests:**
  - `server/tests/agent/test_memory_finish.py` + `test_stuck_screens.py` + `test_actions_queue.py`: **44 passed, 1 skipped**.
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 6. Next Steps

- Integrate into `main` and resume `r.home()` / next produce run once verified.
