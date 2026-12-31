# Wave 74B — Increase Post-Loading Non-Interactive Transition Patience

## Goal

Fix the transient W3→W4 week-schedule transition timeout in `server/gk/agent/produce.py` observed during Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`, `20261231-040527-初-legend-紫雲清夏_Tame-Lie-One-Step_.jsonl`, steps 118–125), where 5 consecutive buttonless classroom whiteboard frames (`日月日までに | 16:00 | 17:00`) spanning `10.82s` (`1798690248.845 → 1798690259.661`) immediately after `loading/transition` tripped the `8.0s` `UNKNOWN_POST_LOADING_MIN_ELAPSED_S` ceiling just before W4 `week_schedule` (`中間まで 6週`) settled.

## Commit SHA

`pending`

## Key Changes

- **`server/gk/agent/produce.py`**:
  - Raised `UNKNOWN_POST_LOADING_MIN_ELAPSED_S` from `8.0` to `15.0` seconds to absorb slow ~11–14s frame-gated 3D classroom/week transitions while staying strictly bounded well below `WAIT_PRODUCE_SCREEN_TIMEOUT_S` (`25.0s`) and `UNKNOWN_POST_LOADING_MAX_RETRIES` (`27`).
  - Enforced `and not has_interactive_controls` uniformly across all `post_transition_grace` paths (`loading_streak > 0`, `post_skip_transition`, `post_action_transition`, `hud_transition_streak > 0`), removing the narrower `post_buttonless_transition` special-case so any unexpected `button`, `tile`, or system-interrupt text right after `NOW LOADING..` or `SKIP` immediately loses grace and fails closed at `UNKNOWN_STRICT_MAX_RETRIES` (`4`).
  - Zero hardcoded idol names, zero hardcoded pixel coordinates, zero Rust changes, and all `danger.dangerous`, `v.dialog`, stale-timestamp, and `dry_run` guards preserved.
- **`server/tests/agent/test_produce.py`**:
  - Added `test_wave74b_slow_post_loading_classroom_transition_survives_and_keeps_fail_closed_guards` (`tmp_path`-isolated) replaying the exact incident timestamps (steps 119–125 + W4 `week_schedule` settle) plus 5 fail-closed negative cases (`>= 15.0s` prolonged stall, unexpected interactive `button` after `NOW LOADING..`, mid-transition `v.dialog`, `danger.dangerous` `GuardBlocked`, and `dry_run=1`).
  - Updated prolonged-stall timestamps in the 3 existing post-loading/post-skip/post-reward grace tests to cross the new `15.0s` threshold.

## Verification / CRN Results

- Targeted pytest (`server/tests/agent/test_produce.py -k "post_loading or post_skip or post_reward_classroom or wave65g or wave74b or loading_budgets"`): PASS.
- `python3 tools/check_policy_tags.py`: PASS.
- `git diff --check`: PASS.

## Next Steps

- Resume Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`) through the guarded controller on Week 4 `week_schedule`.
