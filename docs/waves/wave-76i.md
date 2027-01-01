# Wave 76I — Support Next after rental confirmation

## Goal and commit

Avoid rejecting the written support preset during the return from the rental picker. Find the commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76i.md`.

## Cause and fix

Run `20270101-002647` scrolled at step 19, selected at 20–21, confirmed at 22 and loaded at 23. Step 24 and the paused image both show six cards and a bright 次へ. Both scene records omit that button. The planner grouped missing and dim controls under `next_disabled` and stopped before the live reader could verify the orange button. Confirmation had already cleared `setup_rental_picked`.

On the written support preset, the controller checks the last dispatched rental confirmation and counts intervening support waits, allowing loading frames. It waits without input up to four times. Persistent failure returns `stop_no_matching_preset`. If the label is absent, the existing orange-button detector can verify 次へ and rerun the planner, including rental verification. A restored verified rental can use the same visual check without renewing the wait budget. A dim control blocks that check.

## Offline verification

- The [setup and rental tests](../setup.md) passed all 55 cases. Eight related Produce transition, support and preset tests passed. All 89 policy IDs matched.
- Replaying the step 23 checkpoint and action history against step 24 (`scene-053.jpg`) yielded a wait from scene data alone. Local OCR verified the pill, the planner bound `setup_next` to it and ProduceGuard allowed it. The same visual check passed on the paused frame with step 24 restored and no new history.
- No game input, service changes or strategy changes.

## Next step

Check the next guarded run for a single support advance followed by memory selection.
