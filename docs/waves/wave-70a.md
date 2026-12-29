# Wave 70A — Fix `slot20` Support-Picker Cancel Settle Timeout & Step-Return Guard (Run #28)

## Goal
Fix Live Run #28 Step 13 (`20261229-175707-初-legend-氷渡香名江_メタモルフォーゼ_`) stopping on `setup_wizard` (`2.サポート選択`) with `stopped safely: slot 20 setup: waited 4 s for the screen after leaving the support picker, saw 「3 ) 4」`. Pure Python only (zero Rust changes, zero hardcoded pixel coordinates or card/idol names).

## Commit SHA
`pending` (branch `t3/wave-70a-step2-support-return`)

## Root Cause
Inspected `/media/gakumas/data/produce/evidence/20261229-175707-初-legend-氷渡香名江_メタモルフォーゼ_/events.jsonl` (`seq=102..108`), `scene-029.jpg`, and `/tmp/run28_meta_paused1_scene.json`:
1. The settled `2.サポート選択` frame (`/tmp/run28_meta_paused1_scene.json`, with `次へ` dimmed because rental slot 6 is empty) was **already cleanly recognized** by `produce.inspect_produce_screen()` (`setup_step='step2_support'`), `slot20.preset_counter()` (`三 20/20`), and `slot20.setup_slot_grid()`.
2. The failure happened on the transient white-fade `NOW LOADING.` frame (`seq=104`, `scene-029.jpg`, `View.name == "「3 ) 4」"`) returned `0.37s` after tapping `キャンセル` in `Writer.write_supports()` (slot 2):
   - `PRESET_SETTLE_TIMEOUT_S` in `server/gk/agent/slot20.py` was only **`4.0s`** (vs **`12.0s`** in `HEADER_PAGE_TIMEOUT_S`, `Writer.read()`, and `actions.WAIT`), so `_settle_read()` passed `timeout ≈ 4.0s` into `self.read()`. When the `NOW LOADING.` fade + remote OCR round-trip exceeded `3.86s` (`seq=105..108`), `actions._scene()` raised `Failed("waited 4 s for the screen after leaving the support picker, saw 「3 ) 4」")`.
   - `_settle_read()` also computed `remaining` before `await asyncio.sleep(...)` and did not re-check `remaining <= 0` afterward, risking a dead-budget `1.0s` read after deadline expiry.
   - `write_supports()` / `write_memories()` inspection-loop `_cancel_picker()` calls used `returned=lambda sc: preset_counter(sc) is not None`, which could false-match a picker's left-half `1/2` page indicator (verified on `_X11_MEMORY_PICKER_20261218`) and did not distinguish `2.サポート選択` from `3.メモリー選択`.

## Key Changes
- **`server/gk/agent/slot20.py`**:
  - Raised `PRESET_SETTLE_TIMEOUT_S` from `4.0` to `12.0` (matching `HEADER_PAGE_TIMEOUT_S` and `actions.WAIT`).
  - Recomputed `remaining = deadline - time.monotonic()` after `asyncio.sleep(...)` in `Writer._settle_read()` so an expired budget returns cleanly without firing a stale `1.0s` read.
  - Added DRY, strictly fail-closed `is_setup_step_screen(scene, *, memory)` (reusing `_has_conflicting_non_setup_header()` and `setup_slot_grid()`, rejecting dialogs, `1.アイドル選択`, `4.開始確認`, pickers, mid-fade `NOW LOADING.`, and the opposite formation step, while accepting settled step 2/3 screens even if OCR drops the top step pill or `次へ` is dimmed) and wired it into all 4 `_cancel_picker(..., returned=...)` calls in `write_supports()` and `write_memories()`.
- **`server/tests/agent/test_slot20.py`**:
  - Added `test_wave70a_step2_support_return_recognizer_and_fail_closed_negatives` (including direct replay of `/tmp/run28_meta_paused1_scene.json`, dropped-header step 2, and fail-closed negatives for Run #28 `NOW LOADING.` `「3 ) 4」`, `1.アイドル選択`, `3.メモリー選択`, `4.開始確認`, support/memory pickers, and confirm dialogs).
  - Added `test_wave70a_cancel_picker_settle_budget_and_run28_replay` verifying the 12s settle budget on the exact Run #28 `NOW LOADING.` → `2.サポート選択` sequence and the post-sleep dead-budget guard.

## Verification
- Replayed `/tmp/run28_meta_paused1_scene.json`: `is_setup_step_screen(..., memory=False) == True`, `is_setup_step_screen(..., memory=True) == False`, `preset_counter == 20/20`, `setup_slot_grid` valid, `produce.inspect_produce_screen().setup_step == "step2_support"`.
- Targeted pytest (`server/tests/agent/test_slot20.py -k "wave70a or cancel_picker or open_slot or write_supports or write_memories"`): `8 passed, 70 deselected`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps
- Resume live Run #28 through the guarded controller and run independent Critic review before pushing to `origin/main`.
