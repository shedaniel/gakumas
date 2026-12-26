# Wave 54D — Handle Post-Produce Scenario Event Pt Summary (`イベントPt` / `イベント報酬進捗` → `次へ`) & Record Live Run #14

## 1. Goal

1. Handle the post-produce Scenario Event Pt / reward progress summary screen (`イベントPt` / `イベント報酬進捗` / `イベントポイント` → `次へ`) and any follow-up `受取完了` / `閉じる` reward popup cleanly on return to Home in both `actions.py` (`Run.home()`) and `memory_finish.py` (`run_auto_memory`, `_run_choose`, `is_post_memory_completion`), with zero hardcoded coordinates or event names and strict fail-closed safety guards.
2. Record **Live Run #14 (`SSS / 21,763`, `466,851 Pt`, new all-time overall record)** in [docs/runs/README.md](../runs/README.md).

## 2. Commit

- Branch: `t3/dismiss-event-pt-summary` (local commit; not pushed)
- Rust modified: **No** (`server/gk/agent/actions.py`, `server/gk/agent/memory_finish.py`, `server/tests/agent/test_memory_finish.py`, `docs/runs/README.md`, `docs/waves/`)

## 3. Root Cause & Key Changes

- **Root Cause (Live Run #14 post-`完了する` pause):** On `/tmp/run14_agitato_w14_scene.json` + `/tmp/run14_agitato_w14_end.jpg`, perception parsed the yellow `シナリオイベントコミュ` banner card as `v.dialog` (`kind="dialog"`, `text="シナリオイベントコミュ"`) and OCR missed the bottom orange `→ 次へ` pill. Both `Run.close_dialog()` (`dialog 「シナリオイベントコミュ」 has no 閉じる, OK or キャンセル`) and `memory_finish.py`'s unexpected-dialog guard aborted instead of dismissing the non-transactional event Pt summary.
- **`server/gk/agent/actions.py`:**
  - Added fail-closed `_is_scenario_event_pt_summary(v)`: requires `not produce_guard.classify_danger(v).dangerous`, zero real-currency prices (`_EVENT_PT_PRICE_RE`), zero spend/jewel/purchase/gacha/retire/confirm/ticket cues (`_EVENT_PT_SUMMARY_FORBIDDEN_CUES`), zero modal/cancel/close/purchase buttons (`_EVENT_PT_SUMMARY_BLOCKED_BUTTONS`), allows `v.dialog` ONLY when its title is an event-Pt summary card header (`シナリオイベントコミュ` / `イベントPt` / `イベント報酬進...`, never unrelated dialogs), and requires generic system cues (`イベント報酬進` covering `イベント報酬進捗`/`イベント報酬進抄`, or `イベントPt`/`イベントポイント` paired with summary detail cues — zero hardcoded event names).
  - Added `_scenario_event_pt_next_button(v)` and `async _scenario_event_pt_target(run, v)`: resolves a unique non-dim OCR `次へ` button (or lower-band text), failing closed on duplicate/dim `次へ`, and falls back to `contest.orange_button(frame)` when OCR drops the vivid-orange bottom pill (zero hardcoded coordinates).
  - Added fail-closed `_reward_received_close_button(v)` for follow-up `受取完了` / `報酬獲得` popups (`閉じる`, or unique non-cancel `OK`).
  - Wired `_is_scenario_event_pt_summary(v)` into `Run.home()` before `close_dialog(v)` while keeping `close_dialog(v)` strictly fail-closed on generic modals.
- **`server/gk/agent/memory_finish.py`:**
  - Updated `is_post_memory_completion(v)` to recognize `_is_scenario_event_pt_summary(v)` (before the generic `v.dialog` early-out).
  - Wired `_is_scenario_event_pt_summary(v)` and `_reward_received_close_button(v)` into `run_auto_memory` and `_run_choose` ahead of the unexpected-modal abort so `produce-memory` (`mode="auto"`, `mode="finish"`, `mode="choose"`) advances cleanly to Idle Home.
- **`docs/runs/README.md`:**
  - Added **Live Run #14** (`2026-12-26`, `葛城リーリヤ【Agitato】`, `初` Legend, Sense, Arm C, **`SSS / 21,763`**, `Vo 1,285 / Da 1,680 / Vi 1,922`, Midterm 1st `77,714 Pt` with `0 Pt` drift, Final 1st `466,851 Pt` with `+0.137%` drift, Wave 48B `race:endgame=2` + Wave 51B SPSA Sense `PlanWeights`, Memory B ticket-only, `0` jewels spent) and updated Agitato's Personal Best Summary to **`SSS / 21,763`**.

## 4. Verification

- **Unit tests (`server/tests/agent/test_memory_finish.py`):**
  - `test_home_and_produce_memory_dismiss_run14_scenario_event_pt_summary`: replays exact `/tmp/run14_agitato_w14_scene.json` (plus `/tmp/run14_agitato_w14_end.jpg` orange-pill detector and OCR `→ 次へ`), follow-up `受取完了` / `閉じる` popups (dialog & overlay), and verifies both `Run.home()` and `produce_memory(mode="auto")` reach Idle Home.
  - `test_scenario_event_pt_summary_guards_fail_closed`: verifies spend/jewel/purchase/gacha/retire/price/cancel cues, unrelated dialogs, dim/duplicate `次へ`, generic dialogs without `イベントPt`/`イベント報酬進捗`, and unsafe/unrelated-dialog `受取完了` popups never tap `次へ` or `閉じる`.
  - `test_continuous_post_confirm_flow_dismisses_event_pt_and_reward_dialogs`: verifies continuous `メモリー確定確認` (`confirmed_choice=True`, `memory_confirm_tapped=True`) → Run #14 Scenario Event Pt summary (`v.dialog='シナリオイベントコミュ'`) → `受取完了` dialog → Idle Home across both `run_auto_memory` and `_run_choose`.
  - Targeted pytest suite (`test_memory_finish.py`, `test_produce_memory.py`, `test_actions_queue.py`): `64 passed`.
- **Policy tags & diff hygiene:** `python3 tools/check_policy_tags.py` clean; `git diff --check` clean.

## 5. Next Steps

- Integrate `t3/dismiss-event-pt-summary` into main and resume Idle Home cleanly on live box.
