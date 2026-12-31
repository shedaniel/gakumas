# Wave 73S — Fix merged `final_retry` button re-read on W18 `exam_ranking`

## 1. Goal

Root-cause and fix Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`, `20261231-000427-初-legend-有村麻央_Feel_Jewel_Dream_`) pausing safely on W18 Final Exam `exam_ranking` (`合格`, 3rd place, `174,561pt`) with `stop_final_retry: unverified retry button or payment` at step 166 despite showing an enabled `再挑戦` button with `あと3回` and zero jewel/billing cues.

## 2. Commit SHA

- Branch: `t3/wave-73s-final-retry-button`
- Commit: `Fix merged final_retry button reread on ranking` (amended with tests & wave docs)

## 3. Root Cause & Key Changes

- **Root cause:** On W18 `exam_ranking`, the dark semi-transparent 6th-place card sits immediately above the `あと3回` pill and the white `再挑戦` button. Frame-to-frame perception contour-fusion over the animated background intermittently merged all three into a single `dim` button (`"6th あと3回 再挑戦"`, `box=[0.0056, 0.7906, 0.2852, 0.1187]`, `state="dim"` in evidence `seq 4329`, `4330`, and `4334`), while adjacent frames (`seq 4331` 0.5s earlier and `/tmp/speedrun_paused44_scene.json`) cleanly separated them into `button("再挑戦", state="secondary")` + `text("あと3回")`. Because `final_retry.review()` held immediately on the single merged frame without re-reading a fresh scene, it exited with `stop_final_retry: unverified retry button or payment`.
- **`server/gk/agent/final_retry.py`:**
  - Added pure fail-closed predicate `_is_merged_retry_jitter(view)` returning `True` only on unmodalized ranking frames with zero dialog/blocked/modal words, no cleanly verified retry button+payment, and an element merging `"再挑戦"` with neighboring text (`"再挑戦" in t and t != "再挑戦"`).
  - Added shared `async _reread_unmodal_retry(r, guard, view, max_attempts=4, timeout=4.0)` that re-reads strictly newer scenes until `_control(cur, False)` and `_payment(cur)` both verify cleanly, stopping immediately on any dangerous/blocked frame or non-jitter frame and never relaxing button-state or payment/jewel guards.
  - Wired `_reread_unmodal_retry()` into `final_retry.review()` on both unmodalized entry and post-`_evaluate()` `fresh` verification.
- **`server/gk/agent/review_resume.py`:**
  - Extracted shared `_read_verified_resume_views()` (deduplicating `_passing_read` and `_archived_review_read`) to apply `_reread_unmodal_retry()` to both `first` and `later` resume frames while still requiring two distinct strictly-ordered verified scenes.
- **`server/tests/agent/test_final_retry.py`:**
  - Added `test_merged_retry_button_jitter_reread_and_fail_closed` covering `_is_merged_retry_jitter()` positives/negatives, `final_retry.review()` positive-EV (`retry_final` → `authorize == "allow"`) and negative-EV (`keep_final` → `次へ`, `ProduceGuard == "allow"`) recovery through merged entry & post-eval frames, fail-closed stops on persistent merged frames and dangerous/jewel frames, and `review_resume._read_verified_resume_views()` recovery & fail-closed rejection (fully `tmp_path`-isolated, zero `/tmp` runtime dependency).

## 4. Verification / Results

- **Saved-frame live replay:** Verified `campaign_state.restore(..., expected_id="20261231-000427-初-legend-有村麻央_Feel_Jewel_Dream_")` + evidence `seq 4334` merged scene + `/tmp/speedrun_paused44.{jpg,json}`: `review_resume.recover()` and `final_retry.review()` recover cleanly through merged frames, Rust 24-deal `_evaluate()` returns `keep_final` (`mean gain -1016.2, SE 116.3, lower net gain -1244.2`), `_ranking_next` locates the orange `次へ` pill at `[0.5, 0.8854]`, and `ProduceGuard().check_tap == "allow"`.
- **Unit & regression suite:** `pytest server/tests/agent/test_final_retry.py server/tests/agent/test_review_resume.py -q`, `python3 tools/check_policy_tags.py`, and `git diff --check` all pass.

## 5. Next Steps

- Resume Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`) through the guarded controller so `keep_final` taps `次へ` and finishes W18.
