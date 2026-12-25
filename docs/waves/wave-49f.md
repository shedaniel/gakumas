# Wave 49F: Anchor-Derived Dismiss Target for `popup_reward` (`合格条件` Pre-Exam Criteria Overlay)

## 1. Goal

Unblock Run #13 W10 Midterm pre-exam criteria overlay (`20261225-145715-初-legend-花海佑芽_The_Rolling_Riceball_`), where the screen shows `審查基準`, `合格条件` / `3位以上`, Vo/Da/Vi stat multipliers, and `タップして次へ` at the bottom, but OCR dropped `タップして次へ` over the bright background, leaving `planned_tap = None` for 4 steps until safe stop.

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-49f.md` (committed on branch `t3/popup-reward-anchor-dismiss`).

## 3. Root Cause & Key Changes

- **Root Cause:**
  - `server/gk/agent/produce.py` (`_reward_line`) already had an anchor-derived fallback for `popup_reward` with `"合格条件" in cues` when `タップして次へ` is absent, returning the unique detected `"合格条件"` text element's anchor centre.
  - However, its rank-threshold guard only matched `r"\d+位以内"` (`3位以内`), missing Gakumas's Midterm/Final pre-exam criteria wording `3位以上` / `1位以上` (`r"\d+位以上"`).
- **[server/gk/agent/produce.py](../../server/gk/agent/produce.py):**
  - Updated `_reward_line`'s `合格条件` fallback to match `r"\d+位以[内上]"` (both `位以内` and `位以上`), require `e.state != "dim"` on the unique detected `合格条件` text element, and also exclude `"閉じる"` and `"ショップ"` alongside `"再挑戦"`, `"決定"`, `"挑戦する"`, `"キャンセル"` (on top of the existing `not v.dialog`, `not primary`, and `_is_blocked_reward_view(v)` fail-closed guards).
  - Zero hardcoded pixel coordinates: taps the detected `合格条件` OCR element's anchor centre on the current frame.
- **[server/tests/agent/test_result_evidence.py](../../server/tests/agent/test_result_evidence.py):**
  - Added `test_pass_criteria_above_rank_anchor_dismiss_when_tap_next_dropped` reproducing `/tmp/run13_ume_final_scene.json` (`popup_reward` with `合格条件` + `3位以上` + `審查基準`, no `タップして次へ`), verifying `planned_tap` targets the detected `合格条件` anchor centre, `_anchored_tap` is `True`, and `ProduceGuard.check_tap` returns `allow`.
  - Added `test_popup_reward_without_pass_criteria_or_tap_next_stays_fail_closed` verifying that a `popup_reward` without the `合格条件` cue (and without `タップして次へ` / dismiss button), as well as a `合格条件` overlay containing a `閉じる` button, stays `None` (fail-closed preserved).

## 4. Verification / CRN Results

- Read-only live-scene replay (`/tmp/run13_ume_final_scene.json` with Run #13 state `20261225-145715-初-legend-花海佑芽_The_Rolling_Riceball_.json` via `produce._scout_live_scene` + `ProduceGuard.check_tap`):
  - `screen`: `"popup_reward"`
  - `recommendation`: `{"action": "dismiss_popup", "cues": ["合格条件"]}`
  - `planned_tap`: `{"label": "合格条件", "point": [0.5981, 0.5614], "reason": "dismiss reward popup (合格条件)"}` (`_anchored_tap == True`)
  - `ProduceGuard.check_tap`: `allow`
- Targeted pytest (`/usr/bin/python3 -m pytest` with `GK_DATA=/media/gakumas/data`, `PYTHONPATH=<worktree>/server`, `GK_PY_SO=.../libgk_py.so`):
  - `test_result_evidence.py` + `test_produce_guard.py` + `test_postmidterm_receipts.py` + `test_produce_screen_rust.py`: `119 passed`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean.

## 5. Next Steps

- Orchestrator integrates `t3/popup-reward-anchor-dismiss` into the live checkout and resumes Run #13 through the guarded controller.
