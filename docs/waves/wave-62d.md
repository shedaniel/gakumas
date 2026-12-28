# Wave 62D — Allow Passive Ticket Milestone Rewards on Scenario Event Pt Summary

## Goal

Fix `Run.home()` (and `memory_finish.py`) aborting with `dialog 「シナリオイベントコミュ」 has no 閉じる, OK or キャンセル` on Live Run #22's post-produce Scenario Event Result screen (`/tmp/run22_agitato_complete_scene.json`), where the passive `225,000` milestone reward row (`再生成 メモリー再生成チケット 5`, `state="secondary"`, strictly below `イベント報酬進埗`) tripped `"チケット"` in `_EVENT_PT_SUMMARY_FORBIDDEN_CUES` and caused `_is_scenario_event_pt_summary()` to return `False`.

## Commit SHA

- Branch: `t3/wave-62d-event-result-next` (local commit; not pushed)
- Rust modified: **No** (pure Python; zero hardcoded coordinates or event names)

## Key Changes

- **`server/gk/agent/actions.py`**:
  - Added `_EVENT_PT_REWARD_TICKET_RE` (`^.+チケット(?:[×xX]?\d+)?$`), `_EVENT_PT_REWARD_TICKET_FORBIDDEN_CUES` (all `_EVENT_PT_SUMMARY_FORBIDDEN_CUES` except `"チケット"`, plus `"使用"`, `"使う"`, `"枚"`), `_is_below_reward_header()`, `_is_reward_ticket_item()`, and `_is_event_pt_reward_ticket_el()`.
  - Generalized `_safe_ignoring_reward_jewels()` into `_safe_ignoring_reward_items(v, reward_jewel_els, reward_ticket_els=())` (DRY across `_is_scenario_event_pt_summary()` and `_reward_received_close_button()`): verified passive ticket reward items remain fully inspected by `produce_guard.classify_danger(v)` and are excluded only from the post-danger forbidden-cue scan (`comp_up`), while primary buttons, above-header text, spend/purchase/shortage/gacha/confirm/usage cues, and uncorroborated screens remain strictly fail-closed.
  - Also permits `受取完了` reward popups awarding passive `...チケット` items (e.g. `メモリー再生成チケット ×5`) to close via `閉じる`.
- **Tests (`server/tests/agent/test_memory_finish.py`)**:
  - Added `_run22_scenario_event_pt_ticket_scene()`, `test_home_dismisses_run22_event_pt_summary_with_ticket_milestone` (replaying the inlined Run #22 scene + read-only `/tmp/run22_agitato_complete_scene.json` + follow-up `受取完了` ticket popup through both `Run.home()` and `memory_finish.produce_memory()`), and `test_event_pt_ticket_milestone_guards_fail_closed` (above-header ticket text, primary ticket button, spend/purchase/shortage/usage/gacha/confirm cues, and real confirmation/purchase dialogs raising `actions.Failed`).

## Verification

- `pytest tests/agent/test_memory_finish.py tests/agent/test_produce_memory.py tests/agent/test_actions_queue.py -q`: `68 passed, 1 skipped`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## Next Steps

- Integrate into `main`, restart `gk-actions`, and queue `POST /api/actions/queue` with `{"proc": "home"}` (or `{"proc": "produce-memory", "args": {"mode": "auto"}}`) to tap `次へ` and return Live Run #22 cleanly to Idle Home.
