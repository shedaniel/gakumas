# Wave 57E: Allow Maxed-Out Same-Visit Grid Slot Shift in `ProduceGuard.check_training` (`魅惑の視線+`, Run #16 W9)

## Goal

Diagnose and fix Live Run #16 W9 `特別指導` (`カスタマイズ実行確認` modal for `魅惑の視線+`, `集中コスト値-`, `40P`, `110 → 70`) stopping with:
`GUARD BLOCKED [training]: training receipt conflicts with slot [tap='実行する']`.

## Commit SHA

Committed locally on branch `t3/fix-training-receipt-conflict` (see `git log -1`).

## Root Cause

Read-only replay of `campaign_state.restore("20261226-183809-初-legend-葛城リーリヤ_Agitato_")` + `_restore_training_menu` against `/tmp/run16_agitato_w9b_scene.json` and `/tmp/run16_agitato_w9b_end.jpg` pinpointed a pure-Python slot-occupancy check in `ProduceGuard.check_training` (no Rust changes needed; `training_debit.verify` and Rust `guard_check_training` already returned `decision == "allow"`):

1. Earlier in the same W9 `特別指導` visit, the controller customized `存在感+` (`max = 1`, `pick_counts = [1, 0]`, `好調コスト値-`, `40P`) at grid cell `[6, 6]`, recording `custom_card_slots["存在感+"] = [6, 6]` and a verified `custom_receipts["存在感+"]`.
2. Because `存在感+` reached its master customization limit (`sum(pick_counts) == 1 == max`), returning to the `特別指導` grid via `一覧に戻る` removed `存在感+` from the customizable top rows of the grid, shifting the next customizable card (`魅惑の視線+`) left into the vacated `[6, 6]` cell (`point = [0.6111, 0.55205]`).
3. `ProduceGuard.check_training` (`server/gk/agent/produce_guard.py`) treated every `state.custom_card_slots[k]` for `k in training.visit_targets(state)` as permanently occupied for the rest of the visit, rejecting `魅惑の視線+` at `[6, 6]` with `"training receipt conflicts with slot"` even though `存在感+` had a confirmed receipt at `max` customizations and could no longer occupy a customizable grid cell.

## Key Changes

- **[server/gk/agent/produce_guard.py](../../server/gk/agent/produce_guard.py):**
  - Added `_slot_still_occupied(card_name)` inside `ProduceGuard.check_training`: a previously customized card's recorded slot is considered vacated only when `training.confirmed_copy(state, card_name)` holds AND its master entry has an integer `max >= 1` with `sum(pick_counts) >= max`.
  - Unmaxed same-visit cards (`sum(pick_counts) < max`), unconfirmed or missing receipts, corrupted/non-integer `pick_counts`, unknown master entries, and any direct collision with `name in state.custom_receipts` or `name in state.custom_card_slots` remain strictly fail-closed (`"training receipt conflicts with slot"`).
- **[server/tests/agent/test_training_debit.py](../../server/tests/agent/test_training_debit.py):**
  - Added self-contained `test_run16_w9_miwaku_maxed_card_slot_shift_live_and_resume` covering positive live-in-session and post-`_restore_training_menu` flows (`魅惑の視線+` at `[6, 6]` after maxed `存在感+` at `[6, 6]`), plus fail-closed negative mutations (unmaxed same-visit card `楽観的+` at `[6, 6]`, missing receipt, wrong receipt `copies`, corrupted `pick_counts`, target already in `custom_card_slots`/`custom_receipts`, and receipt modal tampering).
- **Rust changes:** None (`crates/` untouched; no `libgk_py.so` rebuild required).

## Verification

- **Read-only Run #16 W9 replay (`/tmp/run16_agitato_w9b_scene.json` + `/tmp/run16_agitato_w9b_end.jpg`, zero game taps):**
  - Post-restore (`_restore_training_menu` + `training_debit.verify` + `_scout_live_scene` + `ProduceGuard.check_training`): `tap='実行する'`, `reason='confirm verified training at 40P 魅惑の視線+ 集中コスト値- 1,0'`, `decision == "allow"`.
  - Live-in-session (`training_debit.verify` + `_scout_live_scene` + `ProduceGuard.check_training`): `tap='実行する'`, `reason='confirm verified training at 40P 魅惑の視線+ 集中コスト値- 1,0'`, `decision == "allow"`.
- **Targeted pytests:** `tests/agent/test_training_debit.py`, `tests/agent/test_training_guard.py`, `tests/agent/test_training.py` (`143 passed`).
- **Policy & hygiene:** `python3 tools/check_policy_tags.py` (`81 policy IDs match the decision policy`), `git diff --check` clean.

## Next Steps

- Coordinator integrates branch `t3/fix-training-receipt-conflict`, restarts `gk-gateway` if needed, and resumes Live Run #16 through the guarded controller.
