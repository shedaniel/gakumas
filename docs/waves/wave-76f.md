# Wave 76F — Wait for the W9 training confirmation to settle

## Goal

Recover the unconfirmed 70P review in run `20261231-213404` without treating a partial screen as a receipt.

## Commit SHA

Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76f.md`.

## Cause and change

Steps 317–320 selected the card, opened customization, selected the option and requested review. At step 321 the panel was still sliding in. OCR merged a card title with the header in a primary button and the footer was off-screen. The strict receipt detector correctly rejected that view. It also missed the existing picker wait, so generic `scout_scene` consumed `tokubetsu_pending_confirm` on an unknown screen. Steps 322–325 had no pending review for `continue_review` to verify.

The new [wait-only check](../architecture.md) recognizes the ordered header suffix, prompt, selected option and result heading while the execute control is absent. It preserves only the original pending selection and its original balance and deadline. The receipt parser, reranking, execution token and payment guard are unchanged.

## Offline verification

- Replayed `scene-660.jpg` through `scene-662.jpg` with their archived scenes and step 320 input time. Step 321 waited without a tap. The two settled observations passed `continue_review`, terminal ranking, planning and `ProduceGuard.check_training`.
- Separately restored the stopped checkpoint with `campaign_state.restore` through `_restore_training_menu` in an isolated directory. Its history matched the JSONL through step 325. Used the previous archived read (`scene-664.jpg`) and the supplied paused scene and JPEG. Both paths planned `実行する` with reason `confirm verified training at 70P なりきりデビル+ 元気追加 0,1` and guard decision `allow` for 170 → 100P.
- The [isolated tests](../setup.md#replay-the-w9-training-confirmation) passed with an empty data directory. They cover missing anchors, absent or expired pending reviews, changed balances, wrong price, title, option or effect, stale scenes and token reuse.
- The requested suite exposed a stale stamina badge assertion, reproduced on untouched base `fa7166bf`. [Wave 72M](wave-72m.md) already trims the minus sign from a signed badge. The test now checks for exactly one digit in the right half of the original box and still exercises the original approval and rejection cases.
- All 227 tests in `test_training_debit.py`, `test_training_guard.py` and `test_produce_guard.py` passed. All 89 policy IDs matched.

## Next steps

Review before integration. The replay issued no input and established no completed purchase. A live resume still needs two fresh verified observations.
