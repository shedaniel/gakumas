# Wave 58P — Fix `特別指導` In-Tile Stamina Cost Badge (`-4`) Debit Collision (Run #18 W9)

## 1. Goal

Diagnose and fix Live Run #18 (`20261227-055907-初-legend-葛城リーリヤ_白線_`) stopping safely at W9 step 12 on the 2nd stacked customization preview of `ファンシーチャーム+` (`[1, 0, 0]` → `[1, 0, 1]`, `好印象+` for `40P`, `P=290`, `好印象+5 → 好印象+6`) with `{"kind": "wait_training_grid", "reason": "training preview does not match the requested effect and debit"}`, and verify that the follow-up `カスタマイズ実行確認` modal also verifies cleanly via `training_debit.verify` + `ProduceGuard.check_training`. Pure-Python fix in `server/gk/agent/training.py` and `server/gk/agent/training_debit.py` (zero Rust changes, zero hardcoded card/idol names or pixel coordinates).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/fix-training-preview-stacking`).

## 3. Root Cause & Key Changes

- **Root cause:** On `/tmp/run18_hakusen_w9_scene.json` (and `/tmp/run18_hakusen_w9_end.jpg`), both `previews[0]` (`[1, 0, 0]`) and `previews[1]` (`[1, 0, 1]`) already passed `training._preview_matches` and `training._changed_preview`, and `step["record"] == ack["variant"]`. The sole failure was `fees == [40, 4] != [40]` in `training._picker()`:
  - PP-OCR read the green stamina-cost heart inside `previews[1]`'s bottom-right corner (`tile=[0.05, 0.3667, 0.2037, 0.1146]`) as an unstyled `text` element `{"kind":"text","box":[0.2037,0.4562,0.037,0.0156],"text":"-4","score":0.879}`.
  - `training._picker()` (and `training._return_to_grid()`) scanned all `[-−]\d+P?` tokens across `v.elements` without excluding a card tile's own bottom-right stamina cost heart, treating `-4` as a second P-point debit projection (`fees == [40, 4]`).
  - Furthermore, replaying the follow-up `カスタマイズ実行確認` modal for `ファンシーチャーム+` (`[1, 0, 0]` → `[1, 0, 1]`, `40P`, `290 → 250`) showed that the same in-tile `-4` OCR element would also break `training_debit.verify()` (`signed` had `["-40", "-4"]`), Rust `guard_check_training` (which expects unsigned `"4"` in `in_tile_cost_badge`), and `training_debit.collect()`.
- **`server/gk/agent/training.py`:**
  - Added fail-closed helpers `_entry_stamina_costs()`, `is_tile_stamina_cost_badge()`, and `_debit_projection_elements()`.
  - `is_tile_stamina_cost_badge(el, tile, allowed_costs)` matches **only** an unstyled `text` element matching `[-−]([1-9]\d*)` (no `P` suffix, no `0`/leading zero, never `button` or stateful text), whose positive integer is in the tile's master `stamina`/`force_stamina` `allowed_costs`, strictly inside the tile's bottom-right cost corner (`x > tx + 0.65*tw`, `y > ty + 0.65*th`, `x+w <= tx+tw`, `y+h <= ty+th`, `0.04 <= w/tw <= 0.25`, `0.06 <= h/th <= 0.28`).
  - `_debit_projection_elements()` excludes at most **one** matching stamina cost badge per card tile (if 2+ match on one tile, neither is excluded so it fails closed), and is wired into `_picker()` (exact `[current]` costs on `previews[0]`, exact `[step["variant"]]` costs on `previews[1]` when confirming) and `_return_to_grid()`.
- **`server/gk/agent/training_debit.py`:**
  - In `receipt_lines(view)`: when exactly one `is_tile_stamina_cost_badge` sits in `tile`'s bottom-right corner, strips only the leading `-`/`−` (`"-4"` → `"4"`), so `training_debit.verify()` sees only the top HUD debit projection and Rust `guard_check_training`'s `in_tile_cost_badge` still strictly verifies the exact target variant's stamina cost (and rejects wrong stamina costs, zero-cost tiles, duplicates, and out-of-tile tokens).
  - In `collect(view, state)`: excludes at most one verified in-tile stamina cost badge per card tile when computing `signed`.
- **`server/tests/agent/test_training.py` & `server/tests/agent/test_training_debit.py`:**
  - Added `test_run18_w9_stacked_preview_in_tile_stamina_cost_badge_and_resume` (unit checks, live-in-session + post-`campaign_state.restore` Run #18 W9 replays, and 8 fail-closed negative mutations).
  - Added `test_stacked_modal_and_collect_accept_in_tile_stamina_cost_badge_and_fail_closed` (positive `カスタマイズ実行確認` `verify()` + `ProduceGuard.check_training()` and `collect()`, plus fail-closed negative mutations).

## 4. Verification Results

- **Read-only Run #18 W9 replay** (`/tmp/run18_hakusen_w9_scene.json` + `/tmp/run18_hakusen_w9_end.jpg`, zero game taps):
  - **Before fix:** `{"kind": "wait_training_grid", "reason": "training preview does not match the requested effect and debit"}`, `planned_tap=None` (`fees == [40, 4]`).
  - **After fix (post-`campaign_state.restore("20261227-055907-初-legend-葛城リーリヤ_白線_")` AND live-in-session):** both plan `kind="tap_customize_confirm"`, `target="ファンシーチャーム+"`, `option="好印象+"`, `cost=40`, `planned_tap={"label": "実行する", "point": [0.6898500000000001, 0.8469], "reason": "review ファンシーチャーム+ 好印象+ for 40P"}`, and pass `ProduceGuard.check_tap == "allow"`.
  - **Follow-up `カスタマイズ実行確認` modal (`[1, 0, 0]` → `[1, 0, 1]`, `40P`, `290 → 250`):** passes both `training_debit.verify()` and `ProduceGuard.check_training() == "allow"` both without and with an in-tile `-4` stamina badge.
- **Tests & checks:**
  - `cd server && GK_DATA=/media/gakumas/data uv run --no-sync --with pytest pytest tests/agent/test_training.py tests/agent/test_training_debit.py tests/agent/test_training_guard.py -q`: **151 passed**.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 5. Next Steps

- Integrate branch `t3/fix-training-preview-stacking` into `main`, restart `gk-gateway` (pure Python; no Rust rebuild needed), and resume Live Run #18 from W9 `特別指導`.
