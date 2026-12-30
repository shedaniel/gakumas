# Wave 73Q — Fix pre-exam briefing retry after early tap

## 1. Goal

Fix the Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`, W10 `中間試験` pre-exam briefing) live pause (`stopped safely: screen=popup_reward had no planned tap 10 times`, steps 124–135 in `20261230-233029-初-legend-有村麻央_Feel_Jewel_Dream_.jsonl`, saved frame `/tmp/speedrun_paused42.{jpg,json}`), where an early tap on `合格条件` during the briefing intro animation was permanently suppressed as `wait_reward_transition` on every subsequent frame and across resume.

## 2. Commit SHA

- Branch: `t3/wave-73q-exam-briefing-popup`
- Commit: amended on `t3/wave-73q-exam-briefing-popup` (unpushed; parent integrates)

## 3. Key Changes

- **`server/gk/agent/produce.py`:**
  - Extracted shared helper `_exam_pass_criteria_anchor(v, cues)` (with `_EXAM_BRIEFING_RETRY_COOLDOWN_S = 2.5`) reused by both `_reward_line()` and `_scout_live_scene()` (no DRY duplication, zero hardcoded idol names or coordinates). It matches only verified non-mutating pre-exam briefing overlays (`"合格条件" in cues`, no `v.dialog`, not `_is_blocked_reward_view(v)`, no `primary` button, unique non-dim `合格条件` text anchor, `\d+位以[内上]` rank threshold, and no competing action buttons `再挑戦`/`決定`/`挑戦する`/`キャンセル`/`閉じる`/`ショップ`).
  - In `_scout_live_scene()`'s lingering-receipt guard, allowed retrying `dismiss_popup` on a verified non-mutating pre-exam briefing (with zero reward-granting receipt fields) once a fresh frame arrives at least `_EXAM_BRIEFING_RETRY_COOLDOWN_S` (`2.5s`) after `prior["ts"]`. Lingering frames `< 2.5s`, missing/stale timestamps, and all normal reward receipts (`stat_gain`, `card_popup`, `pitem_popup`, `メモリー効果`, `獲得Pポイント`, upgrade/delete/acquire receipts, `confirm_card`) remain strictly suppressed (`wait_reward_transition`).
- **`server/tests/agent/test_result_evidence.py`:**
  - Added `test_wave73q_exam_briefing_retry_saved_frame_replay_and_cooldown` (`tmp_path`-isolated JSONL restore + exact W10 Midterm briefing OCR payload, verifying `< 2.5s` fail-closed wait and `>= 2.5s` / paused-frame retry with `_anchored_tap` and `ProduceGuard().check_tap == "allow"`).
  - Added `test_wave73q_exam_briefing_retry_fail_closed_negatives` (missing `prior["ts"]`, normal `stat_gain` receipt at `dt=60s`, competing `閉じる` button, and modal `v.dialog`).

## 4. Verification / CRN Results

- Live saved-frame replay (`/tmp/speedrun_paused42.{jpg,json}` + `campaign_state.restore()` on `20261230-233029-初-legend-有村麻央_Feel_Jewel_Dream_`): plans `dismiss_popup` on `合格条件 @ [0.6009, 0.562]`, `_anchored_tap == True`, `ProduceGuard().check_tap == "allow"`; `dt = 1.0s` stays `wait_reward_transition`.
- Targeted pytest (`test_result_evidence.py`, `test_exam_entry.py`, `test_reward_transitions.py -k "wait_reward_transition"`): all passed.
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## 5. Next Steps

- Parent merges `t3/wave-73q-exam-briefing-popup` and resumes Speedrun Idol #7 into the W10 Midterm Exam.
