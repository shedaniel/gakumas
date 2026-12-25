# Wave 50F — Allow `campaign_state.restore()` to Resume Parked `再挑戦確認` Failed-Exit Modal (Run #13 W18)

## 1. Goal

Allow `campaign_state.restore()` to resume a stopped `post_produce=True` campaign parked on the failed-exit `再挑戦確認` modal (Run #13 W18, `20261225-165024-初-legend-花海佑芽_The_Rolling_Riceball_`), and ensure `review_resume.recover_failed_exit()` restores `state.last_battle_spec` so Wave 50E's `plan_failed_exit_free_retry` plans the verified free `再挑戦` tap end-to-end while keeping genuinely completed / memory-generation `post_produce=True` runs strictly rejected.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/restore-failed-exit-modal`).

## 3. Key Changes

- **`server/gk/agent/campaign_state.py`:**
  - Added tightly-bounded `_pending_failed_exit_modal(row)` returning `True` **only** when:
    - `status == "stopped"`, `post_produce` is truthy, `final_retries_used == 0`, no `memory_generated` / `final_rank` / `final_score`, and `last_battle_spec.kind` (if present) is `"final"`;
    - the trailing event is `screen == "setup_modal"` with no `planned_tap` and `"再挑戦確認"` in `recommendation.modal`;
    - a prior step in the same segment is `screen == "exam_ranking"` with `recommendation.action == "keep_final"` (or `rank >= 4` / `不合格`, never a passing `rank <= 3`), and every subsequent step is an untapped `exam_ranking` or `setup_modal` (`再挑戦確認`).
  - Wired `_pending_failed_exit_modal(row)` into `_ongoing(row)` alongside `_pending_free_review(row)` and `_confirmed_return(row)`.
- **`server/gk/agent/review_resume.py`:**
  - Propagated `saved["last_battle_spec"]` onto `state.last_battle_spec` (when cleared by `restore_inventory`) inside `recover_failed_exit_context()` so `final_retry.plan_failed_exit_free_retry()` sees `last_battle_spec["kind"] == "final"` on resumed failed-exit modals.
- **`server/tests/agent/test_campaign_state.py`:**
  - Added `test_restore_allows_parked_failed_exit_modal_post_produce` (positive Run #13 W18 shape) and 10-case parametrized `test_restore_rejects_completed_or_non_failed_exit_post_produce` (negative guards: `done`, `memory_generated`, `final_rank`, `final_score`, `final_retries_used == 1`, passing `rank <= 3`, wrong modal, tapped modal, `result` screen, no prior `exam_ranking`).

## 4. Verification Results

- **Live read-only verification against `GET http://127.0.0.1:7000/api/scene` (zero taps/enqueues):**
  - `campaign_state.restore(Path("/media/gakumas/data"), state, expected_id="20261225-165024-初-legend-花海佑芽_The_Rolling_Riceball_")` → restored cleanly (`post_produce=False`, `retries_used=0`).
  - `review_resume.recover_failed_exit(...)` → verified `再挑戦確認` free-retry modal (`failed_exit_modal=True`, `trace_score=93285`, `last_battle_spec.kind="final"`).
  - `produce._scout_live_scene(...)` → `screen="setup_modal"`, `recommendation.action="retry_final"`, `payment={"currency": "free", "amount": 0, "display": "本日あと1回無料"}`, `mean gain +307.6, SE 78.3, lower net gain +154.1`, `planned_tap={"label": "再挑戦", "point": [0.6963, 0.90675], "final_retry": True}`.
  - `ProduceGuard.check_tap(...)` → `allow`.
- **Targeted pytests:**
  - `server/tests/agent/test_campaign_state.py` + `server/tests/agent/test_final_retry.py` + `server/tests/agent/test_review_resume.py`: **116 passed, 2 skipped**.
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## 5. Next Steps

- Resume Run #13 W18 through the guarded controller so Ume takes the verified free retry (`本日あと1回無料`) from the parked `再挑戦確認` modal.
