# Wave 67P — Allow bounded `レジェンドスキルカード獲得確認` retry without double-recording (Run #27 W10)

## 1. Goal

Fix the Live Run #27 (`20261229-105406-初-legend-氷渡香名江_メタモルフォーゼ_`, W10 steps 433–437) pause on the post-Midterm `レジェンドスキルカード獲得確認` modal in pure Python (zero Rust changes, zero hardcoded card names/coordinates), while keeping confirmation strictly fail-closed and preventing duplicate card booking in `state.deck`.

## 2. Commit SHA

`pending` (branch `t3/wave-67p-legend-card-confirm-modal`, unpushed)

## 3. Root Cause

- On W10 post-Midterm Legend card pick, step 432 tapped `獲得` (`action: "confirm_card", legend: True, pick: "天下無双"`).
- Step 433 (`setup_modal`, `レジェンドスキルカード獲得確認`) planned `receive_legend` and tapped `決定` at `[0.69815, 0.94895]` while the modal was still sliding upward (settled `決定` is at `[0.69815, 0.90625]`), so the tap did not dismiss the modal. Meanwhile `server/gk/agent/produce.py` already called `state.add_card("天下無双")` on step 433.
- Steps 434–437 saw the settled modal, but `legend_reward.confirm()` only accepted `_last(state)` having `action == "confirm_card"` and `legend == True`. Because `_last(state)` was now step 433 (`action == "receive_legend"`, without `legend: True`), `confirm()` returned `wait_legend` (`unverified Legend acquisition confirmation`) 4 times and paused the run (and `verify_pending_confirm()` failed identically on `resume_campaign`).
- `ProduceGuard.check_tap(v, "決定", ...)` already returned `"allow"` and `inspect_produce_screen(v)` already returned `setup_modal` / `レジェンドスキルカード獲得確認` with `danger.dangerous == False`, so no Rust changes were required.

## 4. Key Changes

- **`server/gk/agent/legend_reward.py`**:
  - Added DRY `_pending_legend_pick(state)` walking backwards through `prior_history + history` (same week, non-`dry_run`), skipping transparent `wait_legend`/`unknown` rows and consecutive matching `receive_legend` (`modal == MODAL`, same `pick`) retries, and requiring an originating `confirm_card` (`legend == True`, same `pick`).
  - Added `already_received(state, card)` reusing `_pending_legend_pick(state)` to detect when the active confirmation chain already booked the card.
  - Hardened `confirm(view, state, report)` with `produce_guard.classify_danger(view).dangerous` fail-closed gate, bounded retry cap (`MAX_CONFIRM_RETRIES = 3`), unique enabled `primary` `決定` button check, unique `レジェンドスキルカード獲得確認` title + `キャンセル` button check, and exact Legend card match in the modal body.
- **`server/gk/agent/produce.py`**:
  - Guarded `state.add_card(str(rec["pick"]))` on `receive_legend` with `if not legend_reward.already_received(state, str(rec["pick"])):` so retried `決定` taps never double-record the Legend card or increment `challenge_triggers["cards_acquired"]`.
- **`server/tests/agent/test_legend_reward.py`**:
  - Added `test_legend_confirm_retry_positive_and_no_double_record` (replaying `/tmp/run27_meta_paused_scene.json` and isolated `tmp_path` Run #27 `campaign_state.restore` with `ProduceGuard.check_tap == "allow"` and no double-booking) and `test_legend_confirm_retry_fail_closed_negatives` (mismatched card, jewel/shop/price cues, non-Legend modal, disabled/duplicate `決定`, retry cap, orphan `receive_legend`, and intervening non-transparent screen).

## 5. Verification

- **Isolated `tmp_path` Run #27 replay (`/tmp/run27_meta_paused_scene.json`)**:
  - `campaign_state.restore` restored W10 (`deck.count("天下無双") == 1`, `cards_acquired == 16`).
  - `legend_reward.verify_pending_confirm == True`, `legend_reward.already_received == True`.
  - `produce.scout_scene` planned `receive_legend` tapping `決定` at `[0.69815, 0.90625]`, `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest**:
  - `server/tests/agent/test_legend_reward.py`: `18 passed`
  - `server/tests/agent/test_produce.py -k "legend"`: `6 passed, 333 deselected`
- **Checks**:
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
  - `git diff --check`: clean
  - Rust modified: `No`

## 6. Next Steps

- Run Critic review, integrate to main, and resume Live Run #27 from W10 `レジェンドスキルカード獲得確認`.
