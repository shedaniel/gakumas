# Wave 50E — Fix `不合格` Clipped-Score Bound & Handle `再挑戦確認` Free-Retry Modal (Run #13 W18)

## 1. Goal

Fix two Run #13 W18 (`20261225-165024-初-legend-花海佑芽_The_Rolling_Riceball_`) final-retry defects while preserving strict fail-closed safety and zero jewel spend (`POLICY[RETRY-03]`):

1. **Clipped `不合格` score bound inflation (`final_retry.py`):** Ume finished 6th (`不合格`) at `93,285 Pt` (clipped off `exam_ranking`), but a `0.002` (~2 px) UI-box touch between rows 4 and 5 caused `_sixth_below_rivals` to fall back to `rank = 4`, inflating `current_score_bound` to 3rd place's passing cutoff (`139,967 Pt`, `current_evaluation = 11,136`) and turning a strongly positive free retry into `-392.4` (`lower_gain = -545.9`).
2. **`再挑戦確認` failed-exit modal with verified free retry (`produce.py`, `final_retry.py`, `review_resume.py`, `produce_guard.py`):** After Attempt 1 tapped `次へ` on `不合格`, the game opened the `再挑戦確認` modal (*「再挑戦が可能ですが本当に終了しますか？」*) displaying `本日あと1回無料` and `再挑戦`, where `_scout_live_scene` parked with `planned_tap = None`.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-final-retry-modal`).

## 3. Key Changes

- **`server/gk/agent/final_retry.py`:**
  - Tolerated up to `0.01` box-padding touch in `_sixth_below_rivals` (still rejecting zero/negative row gaps and overlapping rows) so Run #13 W18's 5 rival rows verify as `rank = 6`.
  - Added `_bound_failed_observation(observation, trace_score=None)` and wired it into `_evaluate` and `_ranking`: when `rank >= 4` (`不合格`) and `score is None`, bounds `current_score_bound` (`score_max`) by `min(rivals)` (5th place `119,328`, never 3rd place `139,967`) and by the verified final battle trace score (`trace_score = 93,285` captured in `capture()` from `result["score"]`/`result["mirror"]`), raising `rank` coherently for Rust `FinalObservation::score_bound()` and ignoring contradictory passing trace scores.
  - Added fail-closed `failed_exit_free_modal(view)`, `retries_used(root, state)`, and `plan_failed_exit_free_retry(root, state, guard, view, report)` for the failed-exit `再挑戦確認` modal: requires `"再挑戦確認"` + `"再挑戦が可能ですが本当に終了しますか"`, `_payment(view) == {"currency": "free", "amount": 0, "display": "本日あと1回無料"}`, zero blocked/jewel/ticket tokens, `retries_used == 0`, `not guard.classify(view).dangerous`, and `lower_gain > 0` before planning `再挑戦` (`final_retry=True`).
  - Extended `review()` and `authorize()` to support `failed_exit_modal=True` while enforcing `final_retries_used == 0` and durable single-use claim reservation (`_claim_path`).
- **`server/gk/agent/review_resume.py`:**
  - Propagated `terminal.get("mirror")` into `retry.capture(...)` in `archived_review` and `recover`.
  - Added `recover_failed_exit_context(root, state)` and `recover_failed_exit(...)` to recover verified archived final context and `trace_score` when resuming a produce parked on `再挑戦確認`.
- **`server/gk/agent/produce.py`:**
  - Added `final_retries_used: int = 0` to `ProduceState` (`to_dict`/`from_dict`).
  - Hooked `final_retry.plan_failed_exit_free_retry` into `_scout_live_scene` on `setup_modal` (`再挑戦確認`) and routed `produce_play` resume on `再挑戦確認` to `review_resume.recover_failed_exit` when a verified free retry is available and unused.
- **`server/gk/agent/produce_guard.py`:**
  - Allowed `check_tap` for `label == "再挑戦"` **only** when `reason` carries the explicit `verified free final retry on 再挑戦確認` prefix, `classify_danger(scene).dangerous` is `False`, `final_retry.failed_exit_free_modal(view)` verifies the modal, and `final_retry._payment(view)` verifies `currency == "free", amount == 0` (`本日あと1回無料`). All generic `"再挑戦"` taps, paid/jewel retries, and retire/abort labels remain strictly blocked by Rust `guard_check_tap`.
- **`server/tests/agent/test_final_retry.py`:**
  - Added `test_clipped_failed_score_bound_uses_lowest_rival_and_trace_score` and `test_failed_exit_retry_confirm_modal_free_retry_and_fail_closed_guards`.

## 4. Verification Results

- **Live parked `/api/scene` replay (read-only) with `20261225-165024-初-legend-花海佑芽_The_Rolling_Riceball_.json` via `produce._scout_live_scene`:**
  - `screen = setup_modal`, `recommendation.action = retry_final`, `payment = {"currency": "free", "amount": 0, "display": "本日あと1回無料"}`
  - `observed`: `rank = 6`, `score = None`, `score_max = 93285`
  - `forecast`: `current_score_bound = 93285`, `current_evaluation = 10436`, `expected_evaluation = 10743.6`, `delta = +307.6`, `lower_gain = +154.1`, `retry = True`
  - `planned_tap`: `label = "再挑戦"`, `point = [0.6963, 0.90675]`, `final_retry = True`
  - `ProduceGuard.check_tap(v, tap["label"], tap["reason"])` → **`allow`**
- **Targeted pytests:**
  - `server/tests/agent/test_final_retry.py`: **44 passed, 2 skipped**
  - `server/tests/agent/test_final_retry.py` + `server/tests/agent/test_review_resume.py`: **59 passed, 2 skipped**
  - `server/tests/agent/test_produce.py -k retry_confirm_modal`: **2 passed**
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean

## 5. Next Steps

- Resume Run #13 W18 through the guarded controller so Ume takes the verified free retry (`本日あと1回無料`) from the parked `再挑戦確認` modal.
