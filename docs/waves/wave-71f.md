# Wave 71F: Fix `setup_preset_protected` guard block on Challenge P-item slot 2 settle (Run #30)

## Goal

Fix the `GUARD BLOCKED [setup_preset_protected]` pause in Live Run #30 (`20261230-030018-初-legend-藤田ことね_ガラクタロード_`) where `slot20.Writer.equip_challenge()` attempted to tap `チャレンジPアイテム2` 1.2s after equipping Challenge slot 1 (`メイクアップミラー`) before the `20/20` preset counter settled on `2.サポート選択`.

## Commit SHA

`pending` (local branch `t3/wave-71f-slot20-challenge-settle`)

## Root Cause

- Saved frame `/tmp/run30_kotone_paused3.jpg` and `/tmp/run30_kotone_paused3_scene.json` show the game on `2.サポート選択` (preset `三20/20`, `通常・SPレッスン上限 合計+30`, slot 1 equipped with `メイクアップミラー`, slots 2–3 empty).
- In `server/gk/agent/slot20.py`, `Writer.equip_challenge()` only waited for `challenge_anchor(s) is not None` after tapping `決定` (both fast and normal paths) and after `_cancel_picker()`, and tapped `チャレンジPアイテム{k + 1}` without settling/verifying `preset_counter(s) == (20, 20)`.
- On the transient transition frame 1.2s after `決定` on slot 1 (`scene=8.0% | 90 | 90 | 24.5% | 22.5%`), `通常・SPレッスン上限 合計+30` and setup-preset screen cues were already visible while `三20/20` had not yet settled/OCR'd, so Rust `ProduceGuard` rightly blocked `チャレンジPアイテム2` with `setup_preset_protected` (`preset counter 20/20 not verified on screen`).

## Key Changes

Pure Python only (zero Rust changes, zero hardcoded pixel coordinates or item/idol/card names, `ProduceGuard` / `setup_preset_protected` untouched and strictly fail-closed):

- **`server/gk/agent/slot20.py`:**
  - Added `_is_setup_preset_screen(scene)` (matching Rust `SETUP_PRESET_SCREEN_CUES`) and DRY `_challenge_step_ready(scene, require_preset=...)`.
  - Added `Writer._settle_challenge_step(s, require_preset=...)` using `_settle_read(...)` to wait for both `challenge_anchor(sc)` and `preset_counter(sc)` on preset steps (steps 2–3), then strictly verifying `preset_counter(s) == (20, 20)` before tapping `チャレンジPアイテム{k + 1}` — failing closed immediately with `Stop` on wrong presets (e.g. `19/20`) with zero retries and zero taps, or after timeout if `20/20` never appears.
  - Updated all post-`決定` reads and `_cancel_picker(..., returned=...)` calls in `equip_challenge()` to use `_challenge_step_ready`.
- **`server/tests/agent/test_slot20.py`:**
  - Added `test_wave71f_equip_challenge_waits_for_preset_counter_settle_after_slot1` (replaying the exact transient-missing-`20/20` sequence after slot 1, verifying `ProduceGuard` still hard-blocks the transient frame, and verifying `/tmp/run30_kotone_paused3_scene.json` parses cleanly as `step2_support` / `write_slot20` / `20/20` / `total=30`).
  - Added `test_wave71f_equip_challenge_fails_closed_on_wrong_preset_and_missing_counter` (verifying immediate fail-closed `Stop` with 0 retries/taps on `19/20` at entry or after slot 1, timeout fail-closed on persistent missing counter, and `ProduceGuard` blocking `19/20`).

## Verification / CRN Results

- Targeted Wave 71F tests (`test_slot20.py -k wave71f`): **2 passed**.
- Full `server/tests/agent/test_slot20.py`: **79 passed, 1 pre-existing unrelated failure** (`test_live_hakusen_memories_resolve_to_logic_when_data_present`, which reads live `/media/gakumas/data/produce/loadout_hakusen.json`).
- `python3 tools/check_policy_tags.py`: **passed** (`81 policy IDs match the decision policy`).
- `git diff --check`: **clean**.
- Saved paused frame replay (`/tmp/run30_kotone_paused3_scene.json`): `preset_counter == (20, 20)`, `challenge_panel.total == 30` with 3 slots, `scout_scene` → `setup_wizard` / `step2_support` / `write_slot20` (`20/20`).

## Next Steps

- Resume fresh `produce-play` from the live paused `2.サポート選択` screen so `equip_challenge` verifies `20/20`, confirms slot 1 (`決定` dim → cancel), equips Challenge slots 2–3, writes preset 20 supports/memories, and enters Week 1.
