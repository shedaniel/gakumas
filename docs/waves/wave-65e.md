# Wave 65E — Fix `特別指導` Post-Receipt Return-to-List Stall on Lingering Debit Toast (Run #25 W9)

## 1. Goal

Fix the Live Run #25 (`20261229-014327-初-legend-葛城リーリヤ_Agitato_`) W9 `特別指導` Step 8 stop (`stopped safely: screen=consult had no planned tap 4 times`) where the controller stalled in `wait_training_grid` (`await verified return to training list`) instead of tapping `一覧に戻る` after completing the 2nd customization on `静かな意志+` (`[1, 1, 0]`, `カスタマイズ上限`, `あと1枚`). Pure Python only (no Rust changes).

## 2. Commit SHA

`pending` (local commit on `t3/wave-65e-training-return-to-list`)

## 3. Root Cause & Key Changes

- **Root Cause:** Inspecting Run #25's recorded evidence (`events.jsonl` lines 30/34/37/40, `scene-011.jpg`–`scene-013.jpg`) revealed that after Step 4 tapped `静かな意志+をカスタマイズしました` (`ack_custom_receipt`, `cost=40`, `balance=270`), the game returned to the `静かな意志+` detail view with `P 270`, updated `1,1,0` card text, all 3 options at `カスタマイズ上限`, `メニューを選択してください`, dim `実行する`, and active `一覧に戻る` (`secondary`), **but left the `-40` HUD speech bubble visible next to `P 270` for several seconds**. In `server/gk/agent/training.py`, `_return_to_grid()` rejected any non-empty `_debit_projection_elements(v, tile_costs)` when `allow_fee=False`, causing Steps 6–8 (`0.5s` apart, `1.6s` total) to return `await verified return to training list` until the 4-tick `consult` no-tap limit fired.
- **Fix (`server/gk/agent/training.py`):**
  - Added fail-closed `_is_settled_receipt_debit(v, st, name, debit_els)` returning `True` strictly when `debit_els` is a single `-<cost>`/`-<cost>P` element whose value matches the immediately preceding same-week non-dry-run `ack_custom_receipt` for `name` at the current post-debit balance `st.p_points`, with `v.dialog is None`, `not training_debit.present(v)`, `tokubetsu_pending_cost is None`, `tokubetsu_pending_variant is None`, `confirmed_copy(st, name)`, `メニューを選択してください` present, and `実行する` not `primary`.
  - Wired `_is_settled_receipt_debit()` into `_return_to_grid()` and the two `_picker()` post-receipt `fees` checks (declining further customization and selecting the next option on a dim `実行する` screen). Zero hardcoded card names or coordinates; pure Python only.
- **Tests (`server/tests/agent/test_training.py`):**
  - Added `test_w9_post_receipt_settled_debit_toast_returns_to_list_and_fails_closed` covering the live Step 6 lingering `-40` toast, isolated `tmp_path` restore + `/tmp/run25_agitato_paused2_scene.json` replay, `ProduceGuard.check_tap == "allow"`, and fail-closed negatives (open dialog/receipt modal, mismatched/multiple debits, missing prompt, non-`ack_custom_receipt` history).
  - Updated `Negative 4` in `test_w9_post_receipt_max_custom_returns_to_list_and_fails_closed` to use a mismatched fee (`-40P` vs `ack.cost == 70`).

## 4. Verification Results

- **Isolated `tmp_path` replay (Run #25 `20261229-014327-初-legend-葛城リーリヤ_Agitato_`):**
  - `/tmp/run25_agitato_paused2_scene.json` + `.jpg`: `_restore_training_menu()` + `scout_scene()` → `cancel_custom_picker` (`verified maximum levels on this card`), taps `一覧に戻る` @ `[0.29725, 0.84795]`, `ProduceGuard.check_tap == "allow"`.
  - Live Step 6 evidence (`scene-011.jpg`, with lingering `-40` toast): `_restore_training_menu()` + `scout_scene()` → `cancel_custom_picker` (`verified maximum levels on this card`), taps `一覧に戻る` @ `[0.29725, 0.84795]`, `ProduceGuard.check_tap == "allow"`.
- **Targeted pytest:** `server/tests/agent/test_training.py` (`60 passed`).
- **Checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean; zero Rust files modified.

## 5. Next Steps

- Restart `gk-actions` (no `libgk_py.so` rebuild required) and resume Live Run #25 via `resume_campaign="20261229-014327-初-legend-葛城リーリヤ_Agitato_"`.
