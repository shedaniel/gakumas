# Wave 75G — Repair stale battle mocks and reward replays

## Goal

Restore the offline Road and reward-transition suites, then separate stale Produce fixtures from behavior changes. No game input or service operations.

## Commit SHA

Use `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75g.md` for the introducing commit.

## Key changes

- Road uses a single autospecced `wait_ready` sequence with the real keyword constraints, including `expect_end`. The status popup stub accepts `notches`. The opening test still requires exactly three awaits.
- The W6 archive's blank tile has two agreeing titles, valid since [Wave 47E](wave-47e.md). Replay the original as a positive control and remove one title to test missing corroboration. Both cases check the deck.
- The W7 and W3 schedule replays failed Rust formation validation after inventory indices changed. Reuse the terminal tests' current-plan memory selector after normal setup validation. Only those two tests substitute the same number of slots. Original inventory, campaign files, history, balances and guards stay intact. Forecast values can differ.
- A passive acquisition description could become a gift target over a card popup. Use the existing verified card-title pair and confirmation history. Incomplete evidence leaves the controller waiting. A directly classified drink popup on resume must also agree with the recorded receive action.
- The supplied extension predates `offer_key_compare`. Recovery logs that omission and parks with diagnostics before attempting another read. There is no Python offer comparator.
- Produce uses the shared run stub for battle handoff and verifies tap points from the third tuple field. Training replays corroborate low balances with tile badges. Transition frames now span the current grace period, and the concert replay exceeds the normal loading limit while staying below the longer final-exam limit.

## Verification

See the [offline checks](../setup.md#verify-produce-recovery-offline). The supplied release extension and December archives reproduced 24 failures and 230 passes before edits. Road accounted for 19 unexpected `expect_end` arguments and one unexpected `notches` argument. The four reward failures included the missing Wave 75D binding.

The full `test_produce.py` baseline had 389 passes and 19 failures. [Wave 75E](wave-75e.md) counted 16 Produce failures plus three reward failures. This checkout also failed the AUTO-only dialogue case and two recovery calls without the native comparator. The battle handoff was the only missing run attribute. No Produce failure rejected a new keyword.

After the changes, Road and reward transitions passed all 255 tests (169 Road and 86 rewards). Rerunning the 19 failing Produce cases gave nine passes and ten failures. Only the baseline covered the entire Produce file. The supplied extension also logs that AccountGuard is unavailable. A separate check using the Wave 75D extension from `c674a0a3` passed all 78 recovery, handler and passive-toast tests with native offer comparison. No native code changed. All 82 policy IDs matched and the whitespace check passed.

## Next steps

Review the remaining Produce assertions separately against current behavior. These tests still fail visibly.

- The AUTO-only dialogue has no observed SKIP target. The Android shop has a receipt over the dim exit. The support toast is classified as a reward. The stuck result stops on a repeated screen before completion.
- Two tests assume permanent signature-card protection, retired in the [decision policy](../decision-policy.md). A third passes real Monte Carlo results through its spy and assumes the selected card ranks within one standard error. It now redirects to a different tile.
- The training warning offers cancellation. An aligned one-character event option can now start a preview ([Wave 72Z](wave-72z.md)). The ranking parser permits one missing non-player ordinal between corroborated rows. Keep the safety checks intact when reconciling these expectations.
