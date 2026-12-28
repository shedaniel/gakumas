# Wave 63G — Fix `confirm_delete` modal settle & unreceipted `confirm_delete_payment` resume (Run #23 W17)

## 1. Goal

Fix Live Run #23 (`20261228-204407-初-legend-葛城リーリヤ_Agitato_`) W17 `相談` stall (`screen=delete_pick had no planned tap 4 times`, `wait_delete_confirm`) where Step 2 tapped a mid-slide `削除` button at `[0.69815, 0.95]` instead of the settled `[0.69815, 0.90625]`, and enable fail-closed `resume_campaign` recovery when parked on the settled `スキルカード削除` confirmation modal.

## 2. Commit SHA

`pending` (local branch `t3/wave-63g-delete-modal-settle-and-resume`)

## 3. Root Cause & Key Changes

### Root Cause
1. **Mid-slide tap on `confirm_delete_payment` (`y=0.95` vs settled `y=0.90625`):** Step 1 (`confirm_delete`, `sent_at=1798490653.353`) used `SETTLE_MODERATE_S = 0.45s` and left `r._pre_tap_thumb` set (allowing `Run._scene()` early exit). Step 2's scene was captured only `0.527s` later (`scene.ts=1798490653.881`) while the `スキルカード削除` bottom sheet was still sliding up (`削除` at `[0.5222, 0.9198, 0.3519, 0.0604]`, center `y=0.95`), so by the time Step 2 tapped (`sent_at=1798490656.459`), `y=0.95` landed below the settled button (`[0.5222, 0.8771, 0.3519, 0.0583]`, center `y=0.90625`).
2. **Stall on `wait_delete_confirm` & unrecoverable parked modal:** Step 2 optimistically updated `state` (`p_points: 235 → 110`, `consult_delete_count: 1 → 2`, removed `存在感` from `deck`) and cleared `pending_delete`. Steps 3–6 saw the settled modal still open, classified it as `delete_pick` with `_recent_delete_payment_confirm == True`, returned `wait_delete_confirm` 4 times, and stopped safely. On `resume_campaign`, `_match_paid_delete_payment_history()` only matched a 3-tap chain (`consult → select_delete → confirm_delete`) at pre-deduction `p_points` and could not reconcile a trailing unreceipted `confirm_delete_payment`.

### Changes (`server/gk/agent/produce.py`, pure Python, zero Rust changes, zero hardcoded coordinates/card names)
- **Forward settle (`_post_tap_settle_s`, `_MODERATE_SETTLE_ACTIONS`, `produce_play`):** Raised `confirm_delete` post-tap settle to `max(SETTLE_MODERATE_S, SETTLE_SETUP_TRANSITION_S)` (`0.85s`), cleared `r._pre_tap_thumb` after `confirm_delete` so `Run._scene()` waits the full settle window instead of early-exiting mid-slide, and added `confirm_delete_payment` to `_MODERATE_SETTLE_ACTIONS`.
- **DRY sealed-checkpoint verification (`_verify_unreceipted_consult_delete_checkpoint`):** Extracted the shared cryptographic `events.jsonl` checkpoint verifier from `_find_reconcilable_consult_delete()` and reused it across both `相談` hub reconciliation and `_match_paid_delete_payment_history()`.
- **Fail-closed parked-modal recovery (`_match_paid_delete_payment_history`, `_probe_paid_delete_payment_view`, `_recover_paid_delete_payment`):** Extended paid-delete payment recovery to verify a trailing unreceipted `confirm_delete_payment` against the sealed pre-tap checkpoint, two independent observations of `_verified_delete_receipt(view, target, state, "削除") == price`, and button-position stability between frames (`<= box[i+2] / 10`) before rolling back the optimistic state mutation and arming `pending_delete` for the freshly located `削除` button. Any card-name mismatch, P-point mismatch, moving button, or bad/missing `run_sha256` fails closed with zero taps.

## 4. Verification Results

- **Isolated Run #23 6-run lineage replay** (`/tmp/run23_agitato_idle_home_scene.json` against `tmp_path` copy of `20261228-204407-初-legend-葛城リーリヤ_Agitato_`): `produce_play(resume_campaign="20261228-204407-初-legend-葛城リーリヤ_Agitato_", dry_run="0", max_steps="1")` → `reached max_steps=1`, taps `削除` at `[0.69815, 0.90625]` (`confirm matched shop deletion 存在感`), `ProduceGuard.check_tap == "allow"`, saves `p_points=110`, `consult_delete_count=2`, `"存在感" not in deck`.
- **Unit tests:** `pytest server/tests/agent/test_produce.py -k "delete" -q` (`15 passed, 300 deselected`), `pytest server/tests/agent/test_reward_transitions.py -k "delete" -q` (`5 passed, 76 deselected`).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`OK`), `git diff --check` (clean).

## 5. Next Steps

Resume Live Run #23 via `resume_campaign="20261228-204407-初-legend-葛城リーリヤ_Agitato_"`.
