# Wave 76H — Count only paid 相談 upgrades and deletions

## Goal and commit

Preserve the next service price after free card edits. Find the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76h.md`.

## Cause and fix

In segment `20261231-222500`, the W10 free upgrade advanced the paid count from one to two. W17 offered a 125 P upgrade, but the receipt verifier correctly rejected it against the inflated 150 P expectation.

Both success paths in `_reconcile_confirmed_upgrade` now update only the deck. Paid upgrades still advance the count in `upgrade_receipt.record`. Deletions had the same defect. A verified zero-cost modal removed a card and advanced the paid count. The controller now counts only a successful removal with a positive verified debit. Receipt verification, ProduceGuard, saved fields and resume logic are unchanged.

## Offline verification

- Four focused cases failed before the fix. Seven [fixture cases](../setup.md#replay-the-w5-and-w13-shop-decisions-offline) passed with only master data and no private run history. They cover missing and tracked upgrades, free and paid deletion, 100 → 125 → 150 P upgrade pricing and cancellation of a 150 P debit at the 125 P tier.
- With one prior paid upgrade and the recorded W10 choice reconciled, the saved W17 scene 471 returned `ok` from `verified_payment_button` and `allow` from ProduceGuard. Offline recording left 355 P from 480 P and a count of two.
- All 39 upgrade and deletion tests selected from Produce and reward transitions passed. All 89 policy IDs matched.
- Shop journey, shop target and ProduceGuard yielded 171 passes and one failure. The Run #21 W17 transition replay cannot match memory #130 in the current catalog. An additional campaign-state test expects a used retry to block restore. Both failures reproduced on base `5927469f`.

## Next steps

Check the next naturally occurring free edit against the subsequent shop price. Existing checkpoints keep their original counts. The replay made no live inputs.
