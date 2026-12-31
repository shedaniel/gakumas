# Wave 75C — Capability-based AccountGuard

## Goal

Check that each guarded Produce tap is appropriate for the current phase and grounded in the observed UI. Keep existing account protections in effect during rollout.

## Commit

Resolve the implementation SHA with `git log -1 --format=%H --diff-filter=A -- crates/gk-produce-ui/src/account_guard.rs`.

## Changes

- Added a portable Rust decision and a PyO3 binding. The new gate reuses legacy danger, Home, dialog and preset checks. It accepts structured capabilities and has no reason field in its request.
- Added explicit modal tags and mapped controller actions to capabilities. Transient screens inherit recent history, including previous campaign segments. The new audit entry preserves the original retry reservation.
- Added a per-function raw-tap baseline across the agent package, including the separate abandon and non-Produce procedures. This wave does not migrate those paths.

## Verification

With `GK_DATA=/media/gakumas/data`, all 201 Rust tests passed. Without the full master catalog, seven existing training-receipt tests could not find cards in the fallback fixture. The worktree release build passed, as did 116 Python guard tests, 37 modal and reroll regressions, the policy check and the whitespace check. See [setup](../setup.md#7-check-it-works) for the build and test commands.

Additional day-reset and exam recovery tests passed 71 cases, including four rerun with saved captures. The remaining exam replay (`test_live_trace_1797917540_ev03_to_ev05_preserves_pct_buffs`) also failed with the Python source from `4786aa46` and the same local extension. It expected a timed `gain_impression` buff missing from the replay. No battle logic changed.

## Next steps

Review shadow denials before enabling enforcement. Mirrored buttons without a detected item, unbound setup gestures and untagged requests such as data downloads fail closed under enforcement. No live input, service changes or score experiments were performed.
