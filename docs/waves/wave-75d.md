# Wave 75D — Semantic offers, bounded recovery and diagnostic bundles

## Goal

Handle changing offers and stalled Produce decisions without repeating the same input or bypassing the guard. Keep a replay of unresolved decisions separate from campaign evidence.

## Commit SHA

Use `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75d.md` to find the introducing commit.

## Changes

- Rust compares offer slots by known fields. Missing evidence yields an unknown match unless another field proves a conflict. Python caches event evaluations by effects, refreshes labels and checks the fresh target independently. Drift yields a no-input wait. Stale and dangerous frames still fail closed.
- The [controller](../../server/gk/agent/produce.py) invokes the [ladder](../../server/gk/agent/recovery.py) at no-tap and loop limits. Fresh votes, focused OCR, tracked evidence, safe defaults, planner re-entry and in-memory rebuild each operate on a trial state. A seventh rung parks. There is no automatic restart or campaign restore. The [decision policy](../decision-policy.md#bounded-recovery-decisions) explains the one-per-decision and six-per-campaign limits.
- The [bundle writer](../../server/gk/agent/diagnostics.py) filters sensitive text and publishes complete replay directories atomically. It can reuse a matching perception frame without requesting a new capture. The [setup guide](../setup.md#verify-produce-recovery-offline) covers the kill switch, local build and replay commands.

## Offline verification

Replayed all 22 Wave 75A detector snapshots using fresh timestamps and a scratch Produce state, with no live input, account history, image recognition or external master catalog. The fixture labels in the OCR fuzz tests identify controls to perturb. They do not prescribe an optimal schedule. These are offline plans, with zero mismatched target labels or positions against the expected detector elements.

| Rung | Scenes | Result |
|---|---|---|
| 1 | 14, 47, 49 | Two reads agree on the visible Vo lesson with the scratch state. |
| 1 | 23, 31, 58 | The replacement announcement, passive next prompt and item banner match. |
| 4 | 59 | Exit the ordinary consult via the active 終了 control. No exchange. |
| 7 | 34, 38, 41, 48 | Insufficient resolved event evidence in the trimmed fixture. |
| 7 | 20, 46, 60 | No authorization for a purchase, replacement confirmation or training debit. |
| 7 | 17, 32, 45, 50, 53, 61, 62, 73r | Setup, ranking, result, rental, drink, memory, danger or card flow outside the recovery allowlist. |

The other rungs have separate controlled tests. No live scores or CRN estimates were collected. The Rust suite passed 194 tests with `GK_DATA=/media/gakumas/data`. Without that setting, seven existing training-receipt tests fail to find required catalog rows. The worktree-local release build succeeded. All 82 policy IDs matched.

The final requested Python command passed 676 tests in 170.79 seconds. A focused run including four additional controller loop and wait regressions passed 85 tests in 39.38 seconds. The terminal, Produce and evidence regression selection passed 13 tests in 16.89 seconds, with one skip for the unavailable December 12 Agitato archive and 454 deselected. The staged whitespace check passed.

## Files changed

| Directory | Files |
|---|---|
| `about` | [produce-agent.md](../../about/produce-agent.md) |
| `crates/gk-produce-ui/src` | [event.rs](../../crates/gk-produce-ui/src/event.rs), [lib.rs](../../crates/gk-produce-ui/src/lib.rs), [offer_key.rs](../../crates/gk-produce-ui/src/offer_key.rs) |
| `crates/gk-py/src` | [lib.rs](../../crates/gk-py/src/lib.rs), [produce.rs](../../crates/gk-py/src/produce.rs) |
| `docs` | [architecture.md](../../docs/architecture.md), [decision-policy.md](../../docs/decision-policy.md), [setup.md](../../docs/setup.md) |
| `docs/waves` | [README.md](../../docs/waves/README.md), [wave-75d.md](../../docs/waves/wave-75d.md) |
| `server/gk/agent` | [campaign_state.py](../../server/gk/agent/campaign_state.py), [diagnostics.py](../../server/gk/agent/diagnostics.py), [produce.py](../../server/gk/agent/produce.py), [produce_evidence.py](../../server/gk/agent/produce_evidence.py), [recovery.py](../../server/gk/agent/recovery.py), [terminal.py](../../server/gk/agent/terminal.py) |
| `server/gk/agent/handlers` | [base.py](../../server/gk/agent/handlers/base.py), [event_choice.py](../../server/gk/agent/handlers/event_choice.py), [popup_reward.py](../../server/gk/agent/handlers/popup_reward.py), [week_schedule.py](../../server/gk/agent/handlers/week_schedule.py) |
| `server/tests/agent` | [pause_replay.py](../../server/tests/agent/pause_replay.py), [test_diagnostics.py](../../server/tests/agent/test_diagnostics.py), [test_produce.py](../../server/tests/agent/test_produce.py), [test_recovery.py](../../server/tests/agent/test_recovery.py), [test_terminal.py](../../server/tests/agent/test_terminal.py) |

## Next steps

Compare future parked bundles with the matching decision history and catalog. Keep selection and payment evidence intact when adding new replay cases.
