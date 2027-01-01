# Wave 77G — Post-`再挑戦` Battle Intro Transition & W18 Attempt 2 Resume

## Goal

Fix the W18 Final Attempt 2 safe stop (`Unknown screen limit reached (4/4) · unclassified scene (1st | 伝われ~~~っ！ | + | 残りターン | Znd)`) on `20270101-095402-初-legend-藤田ことね_ガラクタロード_` (steps 127–130, `/tmp/live_paused25.{jpg,json}`) where battle-intro and Turn-1 hand-deal frames right after a confirmed `再挑戦` → `決定` final retry burned the 4-frame strict `unknown screen` limit instead of Attempt 1's 54-frame `in-produce transition` budget, and verify clean `resume_campaign` entry into W18 Final Attempt 2 Turn 1.

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77g.md`.

## Root Cause

1. **`_pending_campaign_battle_entry` only recognized `week_schedule` entries:** Both `_is_battle_entry_transition(v, state, danger=danger)` (for the bounded 54-frame `in-produce transition` wait) and `_verify_pending_campaign_battle_entry(first_view, state, guard=guard)` (for `resume_campaign` on `lesson_or_exam`) delegate to `_pending_campaign_battle_entry`. Attempt 1 (steps 116–117) followed a confirmed `week_schedule` entry, so `_is_battle_entry_transition` returned `True` (`in-produce transition 1/54..2/54`). Attempt 2 (steps 127–130) followed `exam_ranking` (`retry_final` `再挑戦`) → `setup_modal` (`confirm_final_ticket` `決定`) → `exam_ranking` (`wait_exam_transition`) → loading → passive P-item toasts (`popup_reward`), which `_pending_campaign_battle_entry` did not recognize—dropping steps 127–130 into the 4-frame `unknown screen` counter 0.7 s before Turn-1 `SKIP` + hand finished dealing (`/tmp/live_paused25.{jpg,json}`).
2. **Passive P-item toast blue `N回発動済み` badge tripped primary-button guard:** On steps 125–126 (`scene-247.jpg`, `scene-248.jpg`), `初星名刺ケース（白）`'s `5回発動済み` pill was detected as `button(state="primary")`, causing `PopupRewardHandler`'s `not any(e.state == "primary" ...)` check to skip `wait_reward_transition` (`passive P-item trigger toast`) and fall through to `dismiss_popup` with `planned_tap=None` (burning `no_tap_streak`).
3. **Standalone `残りターン` cross-element ordinal grab in `parse_battle_hud`:** When `"残りターン"` is a standalone header element followed in list order by rival ordinal text (e.g., `"4th"`), Rust's flat text join could parse `turns_left=4` instead of the dial digit `"12"` directly below `"残りターン"`, falsely failing Turn-1 verification on `resume_campaign`.

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Added fail-closed `_pending_final_retry_entry(history, state)` (called from `_pending_campaign_battle_entry`) that walks backwards across passive pre-battle transitions (`_pre_lesson_transition` plus `exam_ranking` `wait_exam_transition` frames with `planned_tap=None`) on `state.week >= state.total_weeks` and returns `{"kind": "exam", "exam_kind": "final", "final_retry": True, "label": ...}` only for a verified live `confirm_final_ticket` (`setup_modal`, label in `final_retry._CONFIRM_LABELS`, `final_retry=True`) or direct one-step free `retry_final` (`amount == 0` / `currency == "free"`, label `"再挑戦"`, `final_retry=True`). Unconfirmed non-free retries, `keep_final`, post-handoff histories, `dry_run` entries, wrong weeks, dialogs, danger cues, and unrelated unknown screens stay strictly fail-closed (4-frame unknown stop).
  - Hardened `_verify_pending_campaign_battle_entry` to enforce `exam_kind == "final"` when `pending.get("final_retry")` is set, updated `_has_cleared_final_exam` to return `False` while a confirmed final retry is pending (preventing premature `post_final_mv_budget`), and set `state.final_retries_used = max(state.final_retries_used, 1)` when `resume_campaign` enters a verified pending final retry.
  - Added anchor-relative `_resolve_battle_turns_left(v, rust_val)` (reused by both `parse_battle_hud` and `inspect_produce_screen`, zero hardcoded coordinates) to resolve standalone `残りターン` labels strictly from the pure 1–2 digit dial text horizontally overlapping and immediately below the label (`turns_left=12` on `/tmp/live_paused25_scene.json`), preventing cross-element ordinal grabs (`4th` → `4`).
- **`server/gk/agent/handlers/popup_reward.py`:**
  - Extracted `_has_actionable_primary_button(view)` ignoring only exact `^\d+回発動済み$` passive trigger-count pills so `scene-247.jpg` / `scene-248.jpg` settle cleanly as `wait_reward_transition` (`passive P-item trigger toast`) while any actionable primary button (`OK`/`閉じる`/`次へ`) remains fail-closed.
- **`server/tests/agent/test_final_retry.py`:**
  - Added 4 hermetic Wave 77G regression tests (`test_wave77g_post_final_retry_battle_intro_transition_and_fail_closed`, `test_wave77g_passive_pitem_toast_primary_trigger_count_badge`, `test_wave77g_in_session_retry_battle_intro_reaches_attempt2_handoff`, `test_wave77g_resume_campaign_after_confirmed_final_retry_enters_attempt2`).
- **`docs/display.md`, `docs/waves/README.md`, `docs/waves/wave-77g.md`:** Documented post-retry intro transitions, `N回発動済み` passive badges, and standalone `残りターン` dial parsing.

## Verification

- **Offline replay on `20270101-095402-初-legend-藤田ことね_ガラクタロード_` (steps 124–130 + `/tmp/live_paused25.{jpg,json}`):**
  - In-session: `_pending_campaign_battle_entry(include_current_history=True)` → `{'kind': 'exam', 'exam_kind': 'final', 'final_retry': True, 'label': '決定'}`; `_has_cleared_final_exam` → `False`; `scene-246.jpg`, `scene-247.jpg`, `scene-248.jpg` → `popup_reward` (`wait_reward_transition`, `passive P-item trigger toast`); `scene-249.jpg`, `scene-250.jpg`, step 130 mid-deal → `_is_battle_entry_transition=True` (`in-produce transition`); `/tmp/live_paused25_scene.json` → `lesson_or_exam` (`battle_hud+skip`, `turns_left=12`).
  - `tmp_path`-isolated `produce_play(resume_campaign="20270101-095402-初-legend-藤田ことね_ガラクタロード_")` on `/tmp/live_paused25.{jpg,json}`:
    - `dry_run=1` → `dry_run: matching campaign checkpoint`.
    - `dry_run=0` → hands off directly to W18 Final Attempt 2 Turn 1 (`battle_spec.kind="final"`, `week=18`, `turns=12`, `target_score=420608`, live-recovered `drinks=['特製ハツボシエキス', 'ホットコーヒー', 'センブリソーダ']`, `final_retries_used=1`).
  - `resume_exam="20270101-095402-初-legend-藤田ことね_ガラクタロード_"` fails closed cleanly (`exam verification failed (no matching interrupted exam)`), confirming `resume_campaign` is the exact resume path.
- **Unit tests & checks:**
  - `pytest -q server/tests/agent/test_final_retry.py` (including all 4 new Wave 77G tests) — verified passing.
  - `pytest -q server/tests/agent/test_reward_transitions.py -k "pitem or passive"` — verified passing.
  - `python3 tools/check_policy_tags.py` and `git diff --check` — clean.

## Next Steps

Parent orchestrator to integrate `t3/wave-77g-retry-battle-intro-transition` and resume live W18 Final Attempt 2 Turn 1 via `produce-play` with `resume_campaign="20270101-095402-初-legend-藤田ことね_ガラクタロード_"`, `idol="藤田ことね【ガラクタロード】"`, `plan="ロジック"`, `dry_run="0"`.
