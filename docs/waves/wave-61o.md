# Wave 61O — Allow non-jewel `再挑戦` (`あと[1-9]回`) and `再挑戦確認` confirmation modal (0 or 1 retry per produce)

## 1. Goal

Implement the explicit user rule clarification for final-exam retries:
> **`再挑戦` is never jewel-spending; it is always allowed for each produce to use 0 or 1 retry.**

Unblock Live Run #21 (`20261228-143019-初-legend-葛城リーリヤ_Agitato_`), paused on W18 Final Exam `exam_ranking` with `あと3回` (no `本日あと1回無料` badge, zero jewel/blocked text), and ensure both `exam_ranking` and the subsequent `再挑戦確認` confirmation modal cleanly execute when EV-positive while preserving strict fail-closed guards on jewel/purchase/billing/shortage/0-left/multi-ticket screens and the 1-retry-per-produce cap.

## 2. Commit SHA

Pending local commit on branch `t3/allow-free-final-retry` (pure Python, zero Rust changes).

## 3. Key Changes

- **`server/gk/agent/final_retry.py`**:
  - Added `"課金"` to `BLOCK`, renamed `PAID_REMAINING` to `RETRY_REMAINING` (`^あと[1-9]回$`), and removed the obsolete `_unmodalized_paid_retry()` / `keep_only` hold path in `review()`.
  - Updated `_payment(view)` so an unmodalized `exam_ranking` with `あと[1-9]回` (zero blocked/jewel text and no conflicting `チケット`/`消費`/`無料` tokens) returns `{"currency": "retry_allowance", "amount": 1, "display": "あと3回"}` instead of `None`.
  - Added shared `_ticket_confirm_dialog(view)` (reused by both `_payment()` and `_control(view, modal=True)` — DRY) to verify non-free `再挑戦確認` confirmation modals (compact single-ticket modal, full in-game `再挑戦チケット` modal with `所持` before/after balance and `残り再挑戦回数` `X/Y`, or remaining-count modal with `あと[1-9]回`/`X/Y`) while strictly failing closed on any blocked/jewel/billing/shortage word, failed-exit warning/exit button, `0/N` or `あと0回`, `0` balance, `before - after not in (0, 1)`, or multi-ticket cues.
  - Updated `review()` modal verification to permit the verified `retry_allowance` (`exam_ranking` `あと3回`) → `item-produce_continue-1` (`再挑戦確認` `再挑戦チケット`) transition while keeping free-to-nonfree transitions strictly blocked and preserving the durable 1-retry-per-produce `_claim_path` + `final_retries_used` cap.
- **`server/gk/agent/review_resume.py`**:
  - Extracted shared `_verify_resume_views()` (DRY across `_passing_read()` and `_archived_review_read()`) to accept verified `"free"`, `"item-produce_continue-1"`, and `"retry_allowance"` payments with frame-to-frame consistency while still rejecting jewel/blocked/empty/mixed-term frames.
- **`server/tests/agent/test_final_retry.py` & `server/tests/agent/test_review_resume.py`**:
  - Updated pre-Wave-61O `あと3回` `keep_only` assertions and added `test_wave61o_retry_allowance_and_confirmation_modal_flow` covering `exam_ranking` (`あと3回`) → `retry_final` → in-game `再挑戦確認` ticket modal (`決定`) & remaining-count modal, chained-segment 1-retry cap via durable claim, and fail-closed jewel/purchase/billing/0-balance/0-left/multi-ticket checks.
- **`docs/decision-policy.md`**:
  - Updated `POLICY[RETRY-03]` to record the explicit user rule and validation scope.

## 4. Verification / Replay Results

- **Isolated `tmp_path` replay of `/tmp/run21_agitato_w18final_scene.json`** (real Rust 24-deal `_evaluate`, zero writes to `/media/gakumas/data`):
  - `review_resume.recover()` recovered Run #21's verified opening (`stamina=45`, 3 drinks, 30/30 deck, `restriction=None`).
  - `final_retry.review()` evaluated `delta=+2874.25`, `lower_gain=+2219.69` (`current_evaluation=15452`, `SS+ 67%–88%`, `SSS 21%–46%`, `worse 0%`) and planned `retry_final` tapping `再挑戦` (`[0.1556, 0.8839]`, `payment={"currency": "retry_allowance", "amount": 1, "display": "あと3回"}`).
  - `final_retry.authorize()` approved (`decision="allow"`, `phase="request"`, `final_retries_used=1`, `pending_ticket=True`).
- **Targeted pytest**: `tests/agent/test_final_retry.py tests/agent/test_review_resume.py tests/agent/test_produce_guard.py` — **117 passed, 2 skipped**.
- **Policy tags**: `python3 tools/check_policy_tags.py` — **81 policy IDs match the decision policy**.
- **Diff check**: `git diff --check` clean; Rust untouched (`crates/` clean).

## 5. Next Steps

Resume Live Run #21 through the guarded controller so it retries W18 Final Exam, confirms the `再挑戦確認` modal, and completes the produce run.
