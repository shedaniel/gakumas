# Wave 63E: Surface Interrupted-Shop Restore Errors & Verify Run #23 `SALE`/`150` Card Receipt

1. **Goal**
   Root-cause why Live Run #23 (`20261228-195653-初-legend-葛城リーリヤ_Agitato_`) aborted on `resume_campaign` with `stopped safely: an interrupted shop requires an explicit receipt` on `/tmp/run23_agitato_finished_scene.json`, verify `/tmp/run23_agitato_finished_scene.json` against `_consult_card_receipt_layout()` and `produce_play()`, and stop `produce_play()` from masking `campaign_state.restore()` errors as missing receipts.

2. **Commit SHA**
   - `pending` (branch `t3/wave-63e-consult-receipt-sale-bg`, local commit)

3. **Key Changes**
   - **Root Cause (Live `gk-actions` journal `05:12:44` + `/media/gakumas/data/produce/runs/` + `/tmp/run23_agitato_finished_scene.json`):**
     - `/tmp/run23_agitato_finished_scene.json` was **already** classified accurately by Wave 63D: Rust `gk_produce::inspect_produce_screen` returns `event_choice`, `_consult_card_receipt_layout(v)` matches `(El("+ スタンドプレー+"), "スタンドプレー+")` cleanly despite background `SALE`/`150` elements, `inspect_produce_screen(v)` promotes it to `kind="consult", cues=("相談", "card_receipt")`, and `scout_scene()` returns `screen="popup_reward"` with `planned_tap="+ スタンドプレー+"`.
     - The actual `05:12:44` abort happened because an orphaned empty `status="running"` run file (`/media/gakumas/data/produce/runs/20261228-200732-初-legend-auto.json`, created at `05:07` with `campaign_parent="20261228-195653-初-legend-葛城リーリヤ_Agitato_"`, `dry_run=False`, `history=[]`) caused `campaign_state.restore(data_dir, state, expected_id="20261228-195653-初-legend-葛城リーリヤ_Agitato_")` to raise `ValueError("expected latest live campaign segment")`.
     - `server/gk/agent/produce.py` (`elif campaign_id and opening == "consult":` exception handler) swallowed `{exc}` whenever `exchange_btn is None` and returned the misleading static message `"stopped safely: an interrupted shop requires an explicit receipt"`, hiding the `campaign_state.restore()` failure.
   - **Fixes (`server/gk/agent/produce.py`):**
     - Preserved `"stopped safely: an interrupted shop requires an explicit receipt"` exclusively for `ValueError("missing 相談 receipt")` when `exchange_btn is None`, and surfaced `f"stopped safely: interrupted shop verification failed ({exc})"` for all other restore/verification exceptions.
   - **Tests (`server/tests/agent/test_reward_transitions.py`):**
     - Added `test_run23_w13_consult_card_receipt_sale_bg_and_restore_error` inlining `/tmp/run23_agitato_finished_scene.json` (with background `SALE`/`150`/`100 0`), verifying `inspect_produce_screen` (`consult`, `("相談", "card_receipt")`), `scout_scene` (`popup_reward`, `+ スタンドプレー+`, `ProduceGuard.check_tap == "allow"`), isolated `resume_campaign` (`dry_run="1"` & `dry_run="0"`), orphaned-child restore error surfacing (`expected latest live campaign segment`), and fail-closed rejection of live interactive `相談` shops with `SALE`/`150`/`交換する`.

4. **Verification / CRN Results**
   - Isolated `tmp_path` replay of Run #23's clean 4-run `campaign_parent` lineage (`20261228-182039` → `20261228-184321` → `20261228-193304` → `20261228-195653-初-legend-葛城リーリヤ_Agitato_`) against `/tmp/run23_agitato_finished_scene.json`: `dry_run=1` returns `"dry_run: matching campaign checkpoint"` (`0` taps), `dry_run=0, max_steps=1` taps `"+ スタンドプレー+"` (`acknowledge confirmed 相談 card スタンドプレー+`), and `ProduceGuard.check_tap == "allow"`.
   - Targeted pytest: `test_reward_transitions.py -k "consult_card_receipt or consult_purchase_receipt"` (`3 passed`) and `test_shop_journey.py` (all passing).
   - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
   - `git diff --check`: clean.
   - Pure Python — zero Rust changes, zero hardcoded card names/coordinates.

5. **Next Steps**
   - Quarantine/remove the orphaned `05:07` empty file `/media/gakumas/data/produce/runs/20261228-200732-初-legend-auto.json` on the live box, integrate Wave 63E, restart `gk-actions`, and immediately resume Run #23 with `resume_campaign="20261228-195653-初-legend-葛城リーリヤ_Agitato_"`.
