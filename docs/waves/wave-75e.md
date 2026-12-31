# Wave 75E — Extract three Produce screen planners

## Goal

Move event, weekly schedule and reward planning out of `scout_scene` while preserving the report, working state and live input checks.

## Commits

- `05aaccb1` moves `event_choice` and introduces the registry and planner contract.
- `73916f84` moves `week_schedule`.
- The commit adding this report moves `popup_reward`. Find its SHA with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75e.md`.

## Key changes

The planners live in [handlers](../../server/gk/agent/handlers/). Shared receipts still run before dispatch. Each planner resolves controller helpers at call time so patches on the controller still apply. The caller's state and the temporary scout state follow the same planning path. Only writes previously gated on supplied state use `ctx.persist`, including the direct one-use card grant. The controller remains importable from `server/gk/agent/produce.py`.

## Verification

- All seven [handler tests](../../server/tests/agent/test_handlers.py) passed with the release extension and archived data. Importing the registry first still resolves the controller to `produce.py`.
- Compared each planner's syntax tree with the corresponding branch at `4786aa46` after accounting for parameter names, helper qualification, deal count and persistence checks. All three matched, including nested returns. The surrounding decision order and `_scout_live_scene` also matched.
- Ran `test_event_review.py`, `test_reward_transitions.py` and `test_produce.py` under `server/tests/agent/` against the original Python package from `4786aa46`, then compared each extraction with its handler tests included. The baseline had 528 passes, followed by 531, 533 and 535 passes. All four runs had the same 19 failures (3 reward transitions and 16 Produce tests). Eighteen failed at identical test lines. The remaining battle handoff test hit the same missing `_DummyRun.args` attribute. The broader suite remains red.
- `python3 tools/check_policy_tags.py` matched all 81 policy IDs. `git diff --check` passed.

## Next steps

Use the [offline setup check](../setup.md) when adding a planner. Keep shared receipts ahead of screen dispatch and verify both state modes before moving more branches.
