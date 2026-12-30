# Wave 72O — Fix post-produce finish summary `完了する` dialog misdetection

## 1. Goal
Resolve `dialog 「HANAMI SAKI」 has no 閉じる, OK or キャンセル` on the post-produce completion summary screen (`完了する` button) in both `home` (`actions.Run.home()`) and `produce-memory` (`memory_finish.run_auto_memory` / `_run_choose`) when the scene detector misclassifies the white lower half of the summary card as `kind="dialog"`.

## 2. Commit SHA
`pending` (branch `t3/wave-72o-produce-finish-summary`)

## 3. Key Changes
- **`server/gk/agent/actions.py`**:
  - Parameterized `_has_celebration_forbidden_cues(v, *, allow_dialog: bool = False)` so safety checks (Rust `classify_danger`, real-currency prices, `_RANKING_PT_FORBIDDEN_CUES`, cancel/back buttons) are reused DRY-ly.
  - Added strictly fail-closed `_produce_finish_summary_button(v)` requiring:
    - clean `_has_celebration_forbidden_cues(v, allow_dialog=True)` and zero blocked modal buttons (`キャンセル`, `いいえ`, `はい`, `決定`, `決定する`, `実行する`, `閉じる`, `リトライ`, `タイトルへ`, `再生成`, `再抽選`),
    - at least 2 of 3 structural post-produce summary cues (`プロデュース評価`/`プロデース評価`/`最終プロデュース評価`/`プロデュース完了`, `最終試験`/`オーディション`, and OCR-tolerant `プロデュース履歴` / `プロデース履歴`),
    - a unique bottom (`centre[1] >= 0.70`) `primary` `完了する` button (zero hardcoded idol names or pixel coordinates).
  - Wired `_produce_finish_summary_button(v)` into `Run.home()` immediately before `self.close_dialog(v)`.
- **`server/gk/agent/memory_finish.py`**:
  - Included `_actions._produce_finish_summary_button(v) is not None` in `is_post_choice_event_or_reward` in both `run_auto_memory()` and `_run_choose()` so a false `v.dialog` on the final summary card is never misrouted into `_is_memory_confirm_modal`.
  - Wired `_actions._produce_finish_summary_button(v)` before the unexpected-modal abort in both `run_auto_memory()` and `_run_choose()`, passing `allow_unknown_dialog=bool(v.dialog)` through `_guarded_tap()`.
- **`server/tests/agent/test_memory_finish.py`**:
  - Added `test_wave72o_produce_finish_summary_with_false_dialog_and_fail_closed` covering saved-frame replay of `/tmp/speedrun_paused13_scene.json` in `Run.home()`, `produce_memory(mode="finish"|"auto"|"choose")`, NIA/dialog-free variants, and 25+ fail-closed negative cases.

## 4. Verification
- Targeted tests: `pytest server/tests/agent/test_memory_finish.py -q` → `35 passed` (including `test_wave72o_produce_finish_summary_with_false_dialog_and_fail_closed`)
- Policy tag check: `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`
- Diff hygiene: `git diff --check` → clean

## 5. Next Steps
- Critic review and push to `origin/main`; continue live Speedrun Idols #2–#9.
