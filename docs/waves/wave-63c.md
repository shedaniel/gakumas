# Wave 63C: Fix `upgrade_pick` Payment-Phase False Cancel & Skipped-Upgrade Stall (Run #23 W13)

1. **Goal**
   Eliminate Live Run #23 (`20261228-193304-初-legend-葛城リーリヤ_Agitato_`) W13 `相談` abort (`screen=upgrade_pick had no planned tap 4 times`) after Step 57 cancelled `ステップの基本` → `ステップの基本+` (`100 P`) as `unverified upgrade`, while keeping wrong-card and wrong-price upgrades strictly fail-closed and enabling immediate `resume_campaign` recovery from `/tmp/run23_agitato_final_scene.json`.

2. **Commit SHA**
   - `pending` (branch `t3/wave-63c-upgrade-confirm-fix`, local commit)

3. **Key Changes**
   - **Root Causes (Run #23 Steps 53–61 + `/tmp/run23_agitato_final_scene.json`):**
     - **(a) Spurious `cancel unverified upgrade` on Step 57 (`server/gk/agent/upgrade_receipt.py`):** Step 56 tapped `強化` (`preview_upgrade ステップの基本 (100 P)`) and advanced `consult_upgrade_request["phase"]` to `"payment"`. On Step 57 (1.14s later, while transitioning to the payment modal), `debit_prompt(view)` (`Pポイントを使用してスキルカードを強化しますか?`) was not yet present (`prompts == []`), and `upgrade_receipt.plan()` ran the `_preview_prices()` check BEFORE checking `phase == "payment"`. With the preview price pill occluded/dropped (`prices != [100]`), `phase == "payment"` fell past the `phase == "preview"` / `phase == "tile"` 1-frame wait guards and immediately called `cancel()` with `payment_layer=False`, dismissing the modal layer back onto the `upgrade_pick` preview screen (`ステップの基本` selected, `100 P`) while `record()` cleared `consult_upgrade_request` and added `"upgrade"` to `consult_skip_actions`.
     - **(b) `planned_tap: null` stall on Steps 58–61 (`server/gk/agent/produce.py`):** On the remaining `upgrade_pick` preview frames, `scout_scene()` hit `if "upgrade" in st.consult_skip_actions:` and unconditionally returned `{"action": "wait_upgrade"}` with `planned_tap=None` instead of tapping `キャンセル` to exit back to `consult`, aborting after 4 consecutive `no planned tap` frames.
     - **(c) Resume gap (`server/gk/agent/produce.py`):** `_recover_paid_upgrade_pick()` did not recognize the verified 4-tap sequence `consult(upgrade) → select_upgrade → preview_upgrade → cancel_upgrade(payment_layer=False)` with unchanged `p_points` when parked back on the verified 2-frame `upgrade_pick` preview screen.
   - **Fixes:**
     - `server/gk/agent/upgrade_receipt.py`: Handle `phase == "payment"` before `_preview_prices()` so missing `debit_prompt` waits cleanly (`wait_upgrade`, zero taps) until the strictly verified `Pポイントを使用してスキルカードを強化しますか?` modal opens; once `len(prompts) == 1`, `verified_payment_button()` enforces exact `[target, target + "+"]` ordering, `p_points → p_points - price`, and `produce_master.consult_cost("upgrade", count=...)`, cancelling with `payment_layer=True` on any mismatch.
     - `server/gk/agent/produce.py`: When `"upgrade" in st.consult_skip_actions` on `upgrade_pick`, tap `shop_cancel.cancel_button(v)` (`missing_upgrade_target=True`, fail-closed if `v.dialog` or no cancel button) instead of stalling on `wait_upgrade`.
     - `server/gk/agent/produce.py`: Extract DRY `_is_upgrade_step()` inside `_recover_paid_upgrade_pick()` and allow recovering the verified `consult → select_upgrade → preview_upgrade → cancel_upgrade(payment_layer=False)` sequence into `phase="preview"` (discarding only the spurious `"upgrade"` skip after strict 2-frame preview + price + card verification).
   - **Tests (`server/tests/agent/test_shop_journey.py`):**
     - Added `test_wave63c_upgrade_payment_phase_waits_for_prompt_and_fails_closed_on_mismatches` (inlined Run #23 `強化確認` fixture + payment modal + 4 negative fail-closed card/price mismatch cases).
     - Added `test_wave63c_skipped_upgrade_pick_backs_out_instead_of_stalling` (positive backout + dialog fail-closed).
     - Added `test_wave63c_resume_campaign_recovers_spurious_payment_cancel_and_rejects_mismatches` (positive `dry_run=1` / `dry_run=0` recovery + negative wrong-card / wrong-price rejection).

4. **Verification / CRN Results**
   - Isolated `tmp_path` replay of Run #23 lineage (`20261228-182039` → `20261228-184321` → `20261228-193304`) against `/tmp/run23_agitato_final_scene.json`: `dry_run=1` returns `"dry_run: matching campaign checkpoint"`, `dry_run=0, max_steps=1` taps `強化` (`preview_upgrade ステップの基本 (100 P)`), and `ProduceGuard.check_tap` returns `"allow"`.
   - Targeted pytest (`test_shop_journey.py`, `test_wave9c_controller.py`, `test_produce.py -k "upgrade or consult_skip"`): **`72 passed`**.
   - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
   - `git diff --check`: clean.
   - Pure Python — zero Rust changes, zero hardcoded card names/coordinates.

5. **Next Steps**
   - Integrate into `main`, restart `gk-actions`, and resume Run #23 via `resume_campaign="20261228-193304-初-legend-葛城リーリヤ_Agitato_"` (no `resume_shop` needed).
